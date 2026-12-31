"""Servicio principal: coordina RealRobot, LocalCloud, persistencia y eventos."""
from __future__ import annotations

import os
import queue
import threading
import time
from typing import Any

from conga_core import commands as cmd
from conga_core import jsonstore
from conga_core.config import RobotConfig, load_identity, save_identity
from conga_core.robot import RealRobot
from conga_core.server import RobotServer
from cloud_stub import LocalCloud

CONSUMABLE_LIFE_H = {
    "main_brush": 300.0,
    "side_brush": 220.0,
    "filter": 100.0,
    "dishcloth": 160.0,
}

# Falta la mopa o el depósito de agua, o están mal puestos.
NO_MOP_FAULTS = (521, 522, 529, 564, 566)

DEFAULT_PREFS = {
    "fan": "Normal",
    "water": "Off",
    "twice": False,
    "mode": "Auto",
}

MAX_HISTORY = 200
SAME_CLEAN_S = 180  # el informe del robot y lo observado aquí son la misma limpieza
SESSION_DETAILS = ("rooms", "fan", "water", "passes")
# Campos del informe cuyo significado aún no está comprobado en el 6090: se guardan tal cual.
REPORT_RAW = ("cleanType", "waterCtrl", "repeatClean", "taskStatus", "mapId")


class EventBus:
    """Broadcast thread-safe hacia clientes SSE y MQTT sin bloquear hilos del robot."""

    def __init__(self) -> None:
        self._lock = threading.Lock()
        self._subs: set[queue.Queue] = set()
        self._listeners: list = []

    def subscribe(self) -> queue.Queue:
        q: queue.Queue = queue.Queue(maxsize=64)
        with self._lock:
            self._subs.add(q)
        return q

    def unsubscribe(self, q: queue.Queue) -> None:
        with self._lock:
            self._subs.discard(q)

    def add_listener(self, fn) -> None:
        with self._lock:
            self._listeners.append(fn)

    def publish(self, event: str, payload: Any) -> None:
        with self._lock:
            subs = list(self._subs)
            listeners = list(self._listeners)
        for q in subs:
            try:
                q.put_nowait((event, payload))
            except queue.Full:
                # Drop oldest item so a slow tab never stalls robot I/O.
                try:
                    q.get_nowait()
                    q.put_nowait((event, payload))
                except queue.Empty:
                    pass
        for fn in listeners:
            try:
                fn(event, payload)
            except Exception:
                pass


def _valid_points(points: Any, min_pts: int = 2) -> list[tuple[float, float]]:
    if not isinstance(points, list) or len(points) < min_pts or len(points) > 16:
        raise ValueError("lista de puntos inválida")
    out: list[tuple[float, float]] = []
    for pt in points:
        if not isinstance(pt, (list, tuple)) or len(pt) != 2:
            raise ValueError("punto inválido")
        x, y = float(pt[0]), float(pt[1])
        if abs(x) > 100 or abs(y) > 100:
            raise ValueError("coordenadas fuera de rango")
        out.append((round(x, 3), round(y, 3)))
    return out


class CongaService:
    """Fachada única entre el protocolo 3irobotix y HTTP/SSE/MQTT."""

    def __init__(
        self,
        data_dir: str,
        robot: RealRobot | None = None,
        logger=print,
    ) -> None:
        self.data_dir = data_dir
        os.makedirs(self.data_dir, exist_ok=True)
        self.log = logger
        self.bus = EventBus()
        self._lock = threading.Lock()
        self._stop = threading.Event()
        self._active_session: dict | None = None
        self._level_set_ts = 0.0
        self._mapping: str | None = None  # "asked" -> "out" once the robot leaves the dock

        self._prefs_path = os.path.join(self.data_dir, "prefs.json")
        self._history_path = os.path.join(self.data_dir, "history.json")
        self.prefs = {**DEFAULT_PREFS, **jsonstore.load(self._prefs_path, {}, kind=dict, log=self.log)}
        self.history: list[dict] = jsonstore.load(self._history_path, [], kind=list, log=self.log)

        if robot is None:
            os.environ.setdefault("DATA_DIR", self.data_dir)
            cfg = RobotConfig.from_env(data_dir=self.data_dir)
            cfg.cert_path = os.path.join(self.data_dir, "cert.pem")
            cfg.key_path = os.path.join(self.data_dir, "key.pem")
            if not cfg.project_type or cfg.project_type == "CECOTECCRL350-1001":
                cfg.project_type = "CECOTECCRL30S-1001"
            self.robot = RealRobot(cfg, logger=self.log)
        else:
            self.robot = robot

        self.cfg = self.robot.cfg
        self._wire_robot()
        self.server: RobotServer | None = None
        self.cloud: LocalCloud | None = None

    def _wire_robot(self) -> None:
        self.robot.ota_enforce = 0
        self.robot.rooms_meta = self._rooms_meta
        self.robot.clean_prefs = lambda: dict(self.prefs)
        # Seed robot._prefs so Conga 6090 setRoomCleanPlan uses saved fan/water after restarts.
        self.robot._prefs[1] = cmd.FAN.get(self.prefs["fan"], 2)
        self.robot._prefs[2] = cmd.WATER.get(self.prefs["water"], 10)
        self.robot._prefs[3] = 1 if self.prefs["twice"] else 0

        self.robot.on_update = self._on_robot_update
        self.robot.on_map = self._on_robot_map
        self.robot.on_pose = self._on_robot_pose
        self.robot.on_orders = self._on_robot_orders

    def start(self) -> None:
        """Arranca servidor 9090, OTA/historial (8001/8002/8006) y bucle tick."""
        self.server = RobotServer([self.robot], logger=self.log, alone=True)
        self.server.start()
        self.cloud = LocalCloud(
            self.cfg.cert_path,
            self.cfg.key_path,
            [self.robot],
            on_report=self._on_cloud_report,
            on_identity=self._on_identity,
            logger=self.log,
            alone=True,
        )
        self.cloud.start()
        threading.Thread(target=self._tick_loop, daemon=True).start()

    def stop(self) -> None:
        self._stop.set()

    def _tick_loop(self) -> None:
        while not self._stop.wait(1.0):
            try:
                self.robot.tick()
            except Exception as e:
                self.log(f"[service] error en tick: {e}")

    # ---------------- auto-provisión local ----------------
    def _on_identity(self, ident: dict, peer_ip: str = "") -> None:
        did = ident.get("did")
        if not did:
            return
        with self._lock:
            saved = load_identity(self.cfg.identity_path)
            merged = dict(saved)
            changed = False
            for k in ("did", "sn", "factory_id", "project_type"):
                if ident.get(k) and merged.get(k) != ident[k]:
                    merged[k] = ident[k]
                    changed = True
            if not merged.get("userid"):
                merged["userid"] = int(did) + 100000
                changed = True
            if not changed and self.cfg.configured:
                return
            was_configured = self.cfg.configured
            save_identity(merged, self.cfg.identity_path)
            self.cfg.apply_identity(merged)
            self.log(f"[identity] identidad aprendida en local ({peer_ip}): SN={self.cfg.sn} tipo={self.cfg.project_type}")
        if not was_configured:
            self.robot.reconnect()
        self.bus.publish("state", self.snapshot())

    # ---------------- callbacks del robot ----------------
    def _on_robot_update(self) -> None:
        self._adopt_robot_levels()
        self._track_local_session()
        self._save_finished_map()
        self.bus.publish("state", self.snapshot())

    def _on_robot_map(self) -> None:
        self.bus.publish("map", self.map_payload())
        self.bus.publish("state", self.snapshot())

    def _on_robot_pose(self) -> None:
        self.bus.publish("pose", {
            "robot": self.robot.pose,
            "trail": self.robot.trail,
        })

    def _on_robot_orders(self) -> None:
        self.bus.publish("orders", self.robot.orders)

    def _adopt_robot_levels(self) -> None:
        """Succión y agua, las que tiene puestas el robot: se pueden cambiar desde otra app, y al reinstalar
        se pierden las guardadas. Solo en reposo (limpiando, cada habitación puede llevar las suyas) y
        no justo tras un cambio, que el robot aún informa del valor anterior."""
        st = self.robot.state
        if st.state not in ("docked", "idle") or time.time() - self._level_set_ts < 15:
            return
        changed = False
        for key, levels, value, ctrltype in (
            ("fan", cmd.FAN, st.reported_fan, 1),
            ("water", cmd.WATER, st.reported_water, 2),
        ):
            level = next((name for name, v in levels.items() if v == value), None)
            if level and level != self.prefs[key]:
                self.log(f"[ajustes] {key}: el robot tiene {level}, aquí ponía {self.prefs[key]}")
                self.prefs[key] = level
                self.robot._prefs[ctrltype] = value
                changed = True
        if changed:
            jsonstore.save(self._prefs_path, self.prefs, log=self.log)

    def _save_finished_map(self) -> None:
        """Guarda el mapa pedido con start_new_map cuando el robot ya está en la base: antes lo ignora."""
        st = self.robot.state
        if self._mapping == "asked" and st.state in ("mapping", "cleaning", "returning"):
            self._mapping = "out"
        elif self._mapping == "out" and st.state == "docked":
            self._mapping = None
            self.robot.command(cmd.save_map())
            st.pending_map = False
            self.log("[mapa] mapeo terminado: guardado")

    def _track_local_session(self) -> None:
        st = self.robot.state
        if st.state in ("cleaning", "mapping"):
            if self._active_session is None:
                self._active_session = {
                    "started": int(time.time()),
                    "area": st.area or 0.0,
                    "clean_time": st.clean_time or 0,
                    "kind": st.state,
                    "rooms": [],
                    "fan": [],
                    "water": [],
                    "passes": 1,
                    "first_pass_seen": False,
                }
            else:
                if (st.area or 0.0) > self._active_session["area"]:
                    self._active_session["area"] = st.area or 0.0
                if (st.clean_time or 0) > self._active_session["clean_time"]:
                    self._active_session["clean_time"] = st.clean_time or 0
            if st.state == "cleaning":
                self._note_session_details(self._active_session)
        elif st.state in ("docked", "idle") and self._active_session is not None:
            sess = self._active_session
            self._active_session = None
            if sess["clean_time"] >= 1 or sess["area"] >= 0.5:
                self._record_history({
                    "id": f"local-{sess['started']}",
                    "ts": sess["started"],
                    "duration_min": int(sess["clean_time"]),
                    "area_m2": round(float(sess["area"]), 2),
                    "source": "local",
                    **self._session_details(sess),
                })

    def _note_session_details(self, sess: dict) -> None:
        """Apunta habitaciones, succión, agua y pasadas según van pasando."""
        def note(key: str, value: str | None) -> None:
            if value and value not in sess[key]:
                sess[key].append(value)

        rid = self.robot.state.cleaning_room
        if rid:
            note("rooms", self.current_room_name() or f"#{rid}")
        note("fan", self.prefs["fan"])
        no_mop = self.robot.state.fault in NO_MOP_FAULTS
        note("water", "Off" if no_mop else self.prefs["water"])
        # El robot puede arrancar con el aviso de segunda pasada de la limpieza anterior.
        if self.robot.state.repeat_clean != 1:
            sess["first_pass_seen"] = True
        elif sess["first_pass_seen"]:
            sess["passes"] = 2

    @staticmethod
    def _session_details(sess: dict | None) -> dict:
        if not sess or sess["kind"] != "cleaning":
            return {}
        return {k: sess[k] for k in SESSION_DETAILS}

    def _on_cloud_report(self, report: dict, _robot=None) -> None:
        if report.get("is_img"):
            return
        ts = int(report.get("beginTime") or time.time())
        task_id = report.get("taskId") or ts
        entry = {
            "id": f"task-{task_id}",
            "ts": ts,
            "duration_min": max(0, int(report.get("cleanTime") or 0) // 60)
            if int(report.get("cleanTime") or 0) > 180
            else int(report.get("cleanTime") or 0),
            "area_m2": round(float(report.get("totalArea") or 0) / 100.0, 2),
            "source": "robot",
            "report": {k: report.get(k) for k in REPORT_RAW},
            **self._session_details(self._active_session),
        }
        self.log(f"[historial] informe del robot: {entry}")
        if not entry["duration_min"] and not entry["area_m2"]:
            return  # al arrancar manda informes vacíos
        self._record_history(entry)

    def _record_history(self, entry: dict) -> None:
        with self._lock:
            # The robot report is authoritative; what was observed here only adds the details it lacks.
            same = next(
                (h for h in self.history
                 if h.get("id") == entry["id"]
                 or (h.get("source") != entry.get("source")
                     and abs(int(h.get("ts", 0)) - entry["ts"]) < SAME_CLEAN_S)),
                None,
            )
            if same is not None:
                self.history.remove(same)
                main, observed = (entry, same) if entry.get("source") == "robot" else (same, entry)
                entry = {**main, **{k: observed[k] for k in SESSION_DETAILS if k in observed}}
            self.history.append(entry)
            self.history.sort(key=lambda h: int(h.get("ts", 0)), reverse=True)
            self.history = self.history[:MAX_HISTORY]
            jsonstore.save(self._history_path, self.history, log=self.log)
        self.bus.publish("history", self.history)

    # ---------------- estado para API / UI ----------------
    def _rooms_meta(self) -> dict[int, dict]:
        m = self.robot.map or {}
        out: dict[int, dict] = {}
        for r in m.get("rooms", []):
            rid = r.get("id")
            if rid is not None:
                out[int(rid)] = {
                    "name": r.get("name", ""),
                    "type": r.get("type") or 0,
                    "material": r.get("material") or 2,
                }
        return out

    def _consumables_view(self) -> dict | None:
        raw = self.robot.state.consumables
        if not raw:
            return None
        out = {}
        for key, life_h in CONSUMABLE_LIFE_H.items():
            used = raw.get(key)
            if used is None:
                continue
            used_f = float(used)
            pct = max(0, min(100, round((life_h - used_f) / life_h * 100)))
            out[key] = {"used_h": round(used_f, 1), "life_h": int(life_h), "pct": pct}
        return out or None

    def current_room_name(self) -> str | None:
        rid = self.robot.state.cleaning_room
        if rid is None:
            return None
        meta = self._rooms_meta().get(int(rid))
        return meta["name"] if meta else None

    def snapshot(self) -> dict:
        st = self.robot.state.to_dict()
        st["consumables_pct"] = self._consumables_view()
        st["current_room_name"] = self.current_room_name()
        return {
            "state": st,
            "prefs": dict(self.prefs),
            "identity": {
                "configured": self.cfg.configured,
                "sn": self.cfg.sn if self.cfg.configured else "",
                "project_type": self.cfg.project_type,
                "model": "Conga 6090 Ultra",
            },
            "orders": list(self.robot.orders),
            "history": list(self.history[:50]),
            "has_map": self.robot.map is not None,
            "map_empty": self.robot.map_empty,
        }

    def map_payload(self) -> dict:
        return {
            "map": self.robot.map,
            "pose": self.robot.pose,
            "trail": list(self.robot.trail),
            "map_empty": self.robot.map_empty,
        }

    def _save_prefs(self) -> None:
        jsonstore.save(self._prefs_path, self.prefs, log=self.log)
        self.bus.publish("state", self.snapshot())

    # ---------------- despacho de acciones ----------------
    def action(self, name: str, data: dict | None = None) -> dict:
        data = data or {}
        if name == "start":
            return self.robot.command(cmd.start())
        if name == "pause":
            return self.robot.command(cmd.pause())
        if name == "resume":
            return self.robot.command(cmd.resume())
        if name == "home":
            self._mapping = None  # mapeo cortado a medias: que decida el usuario si lo guarda
            return self.robot.command(cmd.home())
        if name == "cancel_home":
            return self.robot.command(cmd.cancel_home())
        if name == "locate":
            return self.robot.command(cmd.locate())
        if name == "dust_empty":
            return self.robot.command(cmd.dust_action())

        if name == "set_fan":
            level = str(data.get("level", ""))
            if level not in cmd.FAN:
                raise ValueError(f"nivel de succión inválido: {level}")
            self.prefs["fan"] = level
            self._level_set_ts = time.time()
            self._save_prefs()
            return self.robot.command(cmd.fan(level))

        if name == "set_water":
            level = str(data.get("level", ""))
            if level not in cmd.WATER:
                raise ValueError(f"nivel de agua inválido: {level}")
            self.prefs["water"] = level
            self._level_set_ts = time.time()
            self._save_prefs()
            return self.robot.command(cmd.water(level))

        if name == "set_twice":
            on = bool(data.get("on"))
            self.prefs["twice"] = on
            self._save_prefs()
            return self.robot.command(cmd.twice(on))

        if name == "set_mode":
            mode = str(data.get("mode", ""))
            if mode not in cmd.CLEAN_MODES:
                raise ValueError(f"modo inválido: {mode}")
            self.prefs["mode"] = mode
            self._save_prefs()
            return self.robot.command(cmd.select_mode(mode))

        if name == "set_dust_freq":
            val = int(data.get("value", 0))
            if val not in (-1, 0, 30, 60, 90, 120):
                raise ValueError("frecuencia de autovaciado inválida")
            return self.robot.command(cmd.dust_freq(val))

        if name == "clean_rooms":
            raw_ids = data.get("room_ids")
            if not isinstance(raw_ids, list) or not raw_ids:
                raise ValueError("selecciona al menos una habitación")
            room_ids = [int(r) for r in raw_ids]
            twice = bool(data.get("twice", self.prefs["twice"]))
            return self.robot.command(cmd.clean_rooms(room_ids, twice=twice))

        if name == "clean_zone":
            mid = self.robot.state.map_head_id
            if not mid:
                raise ValueError("no hay mapa activo todavía")
            pts = _valid_points(data.get("points"), min_pts=4)
            twice = bool(data.get("twice", self.prefs["twice"]))
            ztype = cmd.AREA_TWICE if twice else cmd.AREA_ONE
            zone = [{"points": pts, "type": ztype, "name": "Zona", "id": 1}]
            r1 = self.robot.command(cmd.set_area(zone, mid, top_area_type=3))
            if r1.get("ok") is False:
                return r1
            self.robot.command(cmd.select_area_mode())
            return self.robot.command(cmd.start_area())

        if name == "set_virwall":
            mid = self.robot.state.map_head_id
            if not mid:
                raise ValueError("no hay mapa activo todavía")
            zones_in = data.get("zones")
            if not isinstance(zones_in, list) or len(zones_in) > 30:
                raise ValueError("lista de zonas inválida")
            cleaned = []
            for idx, z in enumerate(zones_in, start=1):
                ztype = int(z.get("type", cmd.VIRWALL_NOGO))
                if ztype not in (cmd.VIRWALL_NOGO, cmd.VIRWALL_NOMOP):
                    raise ValueError("tipo de zona prohibida inválido")
                cleaned.append({
                    "points": _valid_points(z.get("points"), min_pts=2),
                    "type": ztype,
                    "name": str(z.get("name", ""))[:32],
                    "id": idx,
                })
            return self.robot.command(cmd.set_virwall(cleaned, mid))

        if name == "rename_rooms":
            mid = self.robot.state.map_head_id
            if not mid:
                raise ValueError("no hay mapa activo todavía")
            rooms_in = data.get("rooms")
            if not isinstance(rooms_in, list) or not rooms_in:
                raise ValueError("lista de habitaciones inválida")
            map_name = str(data.get("map_name") or self.robot.state.map_name or "Interior")[:32]
            return self.robot.command(cmd.set_plan_data(mid, rooms_in, map_name=map_name))

        if name == "merge_rooms":
            mid = self.robot.state.map_head_id
            if not mid:
                raise ValueError("no hay mapa activo todavía")
            ids = data.get("room_ids")
            if not isinstance(ids, list) or len(ids) < 2:
                raise ValueError("elige al menos 2 habitaciones para unir")
            return self.robot.command(cmd.merge_rooms(mid, [int(i) for i in ids]))

        if name == "split_room":
            mid = self.robot.state.map_head_id
            if not mid:
                raise ValueError("no hay mapa activo todavía")
            rid = int(data.get("room_id"))
            pts = _valid_points([data.get("start"), data.get("end")], min_pts=2)
            return self.robot.command(cmd.split_room(mid, rid, pts[0], pts[1]))

        if name == "select_map":
            return self.robot.command(cmd.select_map(int(data.get("map_id")), op=1))

        if name == "delete_map":
            return self.robot.command(cmd.delete_map(int(data.get("map_id"))))

        if name == "start_new_map":
            name = self.robot.state.map_name or "Casa"
            self.robot.command(cmd.edit_map_info(name, name))
            res = self.robot.command(cmd.start_new_map())
            if res.get("ok") is not False:
                self._mapping = "asked"
            return res

        if name == "save_map":
            save = bool(data.get("save", True))
            res = self.robot.command(cmd.save_map(0, is_save=save))
            if res.get("ok") is False:
                return res
            self.robot.state.pending_map = False
            if not save:
                # El robot no avisa de que ya no lo tiene: se quita y se le pide el que le quede
                self._mapping = None
                self.robot._set_no_map()
                self.action("refresh_map")
            self.bus.publish("state", self.snapshot())
            return res

        if name == "refresh_map":
            self.robot.command(cmd.lock_device(self.cfg.userid))
            res = self.robot.command(cmd.get_map())
            if self.robot.state.map_head_id:
                self.robot.command(cmd.get_map_all(self.robot.state.map_head_id))
            return res

        if name == "save_order":
            mid = self.robot.state.map_head_id
            if not mid:
                raise ValueError("no hay mapa activo todavía")
            plan = data.get("order")
            if not isinstance(plan, dict):
                raise ValueError("horario inválido")
            order_cmd = cmd.build_order(
                plan,
                mid,
                rooms_meta=self._rooms_meta(),
                project_type=self.cfg.project_type,
            )
            res = self.robot.command(order_cmd)
            self.robot.query_orders()
            return res

        if name == "delete_order":
            res = self.robot.command(cmd.delete_order(int(data.get("orderid"))))
            self.robot.query_orders()
            return res

        if name == "refresh_orders":
            self.robot.query_orders()
            return {"result": 0}

        if name == "set_quiet":
            is_open = bool(data.get("is_open"))
            begin_time = max(0, min(1439, int(data.get("begin_time", 1320))))
            end_time = max(0, min(1439, int(data.get("end_time", 420))))
            res = self.robot.command(cmd.set_quiet(is_open, begin_time, end_time))
            self.robot.state.quiet = {"is_open": 1 if is_open else 0, "begin_time": begin_time, "end_time": end_time}
            self.bus.publish("state", self.snapshot())
            return res

        if name == "set_voice":
            voice_on = bool(data.get("voice_on", True))
            volume = max(0, min(10, int(data.get("volume", 8))))
            res = self.robot.command(cmd.set_voice(voice_on, volume))
            self.robot.state.voice = {"voiceMode": 1 if voice_on else 0, "volume": volume}
            self.bus.publish("state", self.snapshot())
            return res

        if name == "reset_consumable":
            which = str(data.get("which", ""))
            if which not in cmd.CONSUMABLE_RESET:
                raise ValueError(f"consumible inválido: {which}")
            return self.robot.command(cmd.reset_consumable(which))

        raise ValueError(f"acción desconocida: {name}")
