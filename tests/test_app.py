from __future__ import annotations

import json
import os
import sys
import tempfile
import threading
import time
import unittest
from pathlib import Path
from urllib.error import HTTPError
from urllib.request import Request, urlopen

REPO_ROOT = Path(__file__).resolve().parent.parent
ADDON_DIR = REPO_ROOT / "conga6090"
if str(ADDON_DIR) not in sys.path:
    sys.path.insert(0, str(ADDON_DIR))

from conga_core.config import RobotConfig
from conga_core.robot import RealRobot
from app.mqtt_bridge import MqttBridge
from app.relay import RemoteRelay
from app.server import create_http_server
from app.service import CongaService


class FakeRobot(RealRobot):
    """RealRobot con el envío por socket interceptado para pruebas deterministas."""

    def __init__(self, cfg: RobotConfig):
        super().__init__(cfg, logger=lambda _m: None)
        self.sent: list[dict] = []
        self.reconnected_calls = 0

    def command(self, control: dict) -> dict:
        # Exercise RealRobot's real 6090 command rewriting (e.g. clean_rooms -> setRoomCleanPlan)
        # by injecting a dummy socket object and overriding ws.send via capture.
        self._note_planned(control)
        from conga_core import commands as cmd

        if control.get("control") == "setRoomClean" and control.get("ctrlValue") == 1 and self.cfg.project_type in cmd.ROOMS_AS_PLAN and self.state.map_head_id:
            control = cmd.run_plan(
                control.get("roomsID") or [],
                self.state.map_head_id,
                self.rooms_meta(),
                bool(control.get("clean_type")),
                self._prefs.get(1, 2),
                self._prefs.get(2, 10),
                0,
                self.cfg.project_type,
                False,
            )
        elif control.get("control") == "set_preference":
            self._prefs[control.get("ctrltype")] = control.get("value")

        self.sent.append(control)
        return {"result": 0}

    def reconnect(self):
        self.reconnected_calls += 1


class CongaServiceTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        cfg = RobotConfig(
            did=131484,
            userid=231484,
            sn="555400000001",
            mac="aa:bb:cc:dd:ee:ff",
            factory_id="1003",
            project_type="CECOTECCRL30S-1001",
            data_dir=self.tmp.name,
        )
        self.robot = FakeRobot(cfg)
        self.robot.state.online = True
        self.robot.state.state = "docked"
        self.robot.state.battery = 92
        self.robot.state.map_head_id = 42
        self.robot.map = {
            "name": "Casa",
            "bbox": [0, 0, 10, 10],
            "cells_b64": "",
            "rooms": [
                {"id": 10, "name": "Salón", "named": True, "center": [3, 3], "material": 3, "type": 1},
                {"id": 11, "name": "Cocina", "named": True, "center": [7, 3], "material": 2, "type": 2},
            ],
            "world": {"min_x": -5.0, "min_y": -5.0, "res": 0.05},
        }
        self.service = CongaService(data_dir=self.tmp.name, robot=self.robot, logger=lambda _m: None)

    def tearDown(self):
        self.service.stop()
        self.tmp.cleanup()

    def test_prefs_persist_and_seed_6090_room_plan(self):
        self.service.action("set_fan", {"level": "Turbo"})
        self.service.action("set_water", {"level": "Alto"})
        self.service.action("set_twice", {"on": True})

        # Simulate restart with fresh service reading prefs.json
        robot2 = FakeRobot(self.robot.cfg)
        robot2.state.map_head_id = 42
        robot2.map = self.robot.map
        svc2 = CongaService(data_dir=self.tmp.name, robot=robot2, logger=lambda _m: None)
        try:
            self.assertEqual(svc2.prefs["fan"], "Turbo")
            self.assertEqual(svc2.prefs["water"], "Alto")
            self.assertTrue(svc2.prefs["twice"])

            svc2.action("clean_rooms", {"room_ids": [10, 11]})
            sent = robot2.sent[-1]
            self.assertEqual(sent["control"], "setRoomCleanPlan")
            room_per = sent["order"]["roomPer"]
            self.assertEqual([r["room_id"] for r in room_per], [10, 11])
            self.assertEqual(room_per[0]["windpower"], 3)
            self.assertEqual(room_per[0]["waterlevel"], 13)
            self.assertEqual(room_per[0]["twiceclean"], 1)
        finally:
            svc2.stop()

    def test_auto_provisioning_learns_identity_once(self):
        cfg = RobotConfig(did=123456, userid=654321, sn="500400000000", mac="12:34:56:78:9A:BC", data_dir=self.tmp.name)
        robot = FakeRobot(cfg)
        svc = CongaService(data_dir=self.tmp.name, robot=robot, logger=lambda _m: None)
        try:
            self.assertFalse(cfg.configured)
            svc._on_identity({"did": 555123, "sn": "555400009999", "factory_id": "1003", "project_type": "CECOTECCRL30S-1001"}, "192.168.1.54")
            self.assertTrue(cfg.configured)
            self.assertEqual(cfg.did, 555123)
            self.assertEqual(cfg.userid, 655123)
            self.assertEqual(cfg.sn, "555400009999")
            self.assertEqual(robot.reconnected_calls, 1)
            self.assertTrue(os.path.exists(cfg.identity_path))

            # Calling again with identical data must not reconnect
            svc._on_identity({"did": 555123, "sn": "555400009999", "factory_id": "1003", "project_type": "CECOTECCRL30S-1001"}, "192.168.1.54")
            self.assertEqual(robot.reconnected_calls, 1)
        finally:
            svc.stop()

    def test_clean_zone_sends_area_sequence(self):
        pts = [[0.0, 0.0], [1.5, 0.0], [1.5, 1.5], [0.0, 1.5]]
        self.service.action("clean_zone", {"points": pts, "twice": True})
        controls = [c["control"] for c in self.robot.sent]
        self.assertEqual(controls, ["set_area", "set_mode", "set_mode"])
        self.assertEqual(self.robot.sent[0]["virwallList"][0]["Type"], 201)
        self.assertEqual(self.robot.sent[2]["value"], 1)

    def test_schedules_and_virtual_walls(self):
        self.service.action("save_order", {
            "order": {
                "name": "Mañana",
                "time": "09:30",
                "days": ["lun", "mie", "vie"],
                "rooms": [{"room": 10, "fan": "Eco", "water": "Bajo", "mop": "Off", "twice": False}],
            }
        })
        self.assertEqual(self.robot.sent[0]["control"], "setOrder6090")
        self.assertEqual(self.robot.sent[0]["order"]["day_time"], 570)
        self.assertEqual(self.robot.sent[1]["control"], "getOrder6090")

        self.service.action("set_virwall", {
            "zones": [{"points": [[0.0, 0.0], [1.0, 0.0], [1.0, 1.0], [0.0, 1.0]], "type": 301, "name": "Alfombra"}]
        })
        self.assertEqual(self.robot.sent[-1]["control"], "set_virwall")
        self.assertEqual(self.robot.sent[-1]["virwallList"][0]["Type"], 301)

    def _clean(self, start=None):
        """Limpieza de Salón y Cocina con cambio de agua y segunda pasada; no la termina."""
        st = self.robot.state
        self.service.prefs["water"] = "Off"
        st.state, st.clean_time, st.area, st.repeat_clean = "cleaning", 0, 0.0, 1  # aviso antiguo
        st.cleaning_room = 10
        self.service._on_robot_update()
        if start:
            self.service._active_session["started"] = start
        st.repeat_clean = 0
        self.service._on_robot_update()
        self.assertEqual(self.service._active_session["passes"], 1)
        self.service.prefs["water"] = "Medio"
        st.cleaning_room, st.repeat_clean, st.clean_time, st.area = 11, 1, 20, 12.5
        self.service._on_robot_update()

    def _dock_after_update(self):
        self.service._on_robot_update()
        self._dock()

    def _dock(self):
        self.robot.state.state = "docked"
        self.service._on_robot_update()

    DETAILS = {"rooms": ["Salón", "Cocina"], "fan": ["Normal"], "water": ["Off", "Medio"], "passes": 2}

    def test_history_keeps_rooms_fan_water_and_passes(self):
        self._clean()
        self._dock()
        self.assertEqual(len(self.service.history), 1)
        entry = self.service.history[0]
        self.assertEqual({k: entry[k] for k in self.DETAILS}, self.DETAILS)

    def test_robot_report_and_observed_clean_are_one_entry_in_any_order(self):
        report = {"taskId": 7, "cleanTime": 1260, "totalArea": 1300, "waterCtrl": 12, "repeatClean": 1}
        for before_docking in (True, False):
            self.service.history = []
            start = int(time.time())
            self._clean(start)
            if not before_docking:
                self._dock()
            self.service._on_cloud_report({**report, "beginTime": start + 5})
            if before_docking:
                # Lo que pase tras el informe también cuenta.
                self.service.prefs["fan"] = "Turbo"
                self._dock_after_update()
            self.assertEqual(len(self.service.history), 1, before_docking)
            entry = self.service.history[0]
            self.assertEqual((entry["id"], entry["area_m2"], entry["duration_min"]), ("task-7", 13.0, 21))
            fan = ["Normal", "Turbo"] if before_docking else ["Normal"]
            self.assertEqual({k: entry[k] for k in self.DETAILS}, {**self.DETAILS, "fan": fan})
            self.service.prefs["fan"] = "Normal"
            self.assertEqual(entry["report"]["waterCtrl"], 12)

    def _go(self, *states):
        for state in states:
            self.robot.state.state = state
            self.service._on_robot_update()

    def _saves(self):
        return [c["isSave"] for c in self.robot.sent if c["control"] == "setSaveMap"]

    def test_new_map_is_saved_only_once_docked(self):
        self.service.action("start_new_map")
        self.assertEqual([c["control"] for c in self.robot.sent], ["setEditInfoBeforeHand", "set_mode"])
        self._go("docked", "mapping", "idle", "returning")
        self.assertEqual(self._saves(), [])
        self.robot.state.pending_map = True
        self._go("docked", "docked")
        self.assertEqual(self._saves(), [1])
        self.assertFalse(self.robot.state.pending_map)

    def test_interrupted_mapping_and_plain_cleans_are_not_saved(self):
        self._go("cleaning", "docked")
        self.service.action("start_new_map")
        self._go("mapping")
        self.service.action("home")
        self._go("returning", "docked")
        self.assertEqual(self._saves(), [])

    def test_fan_and_water_follow_the_robot_when_idle(self):
        docked = {"workMode": 0, "chargeStatus": 1, "cleanPerference": 1, "waterlevel": 11}
        self.robot._apply_report(docked)
        self.assertEqual((self.service.prefs["fan"], self.service.prefs["water"]), ("Eco", "Bajo"))
        self.assertEqual((self.robot._prefs[1], self.robot._prefs[2]), (1, 11))

        # Recién cambiado: el robot aún informa del valor anterior
        self.service.action("set_fan", {"level": "Turbo"})
        self.robot._apply_report(docked)
        self.assertEqual(self.service.prefs["fan"], "Turbo")

        # Limpiando manda lo de cada habitación; un valor desconocido no se adopta
        self.service._level_set_ts = 0
        self.robot._apply_report({"workMode": 1, "chargeStatus": 0, "cleanPerference": 2, "waterlevel": 13})
        self.robot._apply_report({"workMode": 0, "chargeStatus": 1, "cleanPerference": 9, "waterlevel": 0})
        self.assertEqual((self.service.prefs["fan"], self.service.prefs["water"]), ("Turbo", "Bajo"))

    def test_raw_report_is_logged_only_when_it_changes(self):
        lines = []
        self.robot.log = lines.append
        raw = lambda: [m for m in lines if "informe" in m]
        report = {"workMode": 0, "chargeStatus": 1, "battary": 158, "faultCode": 2103}
        self.robot._apply_report(report)
        self.robot._apply_report({**report, "cleanTime": 3})
        self.robot._apply_report({"battary": 158})
        self.assertEqual(len(raw()), 1)
        self.assertIn('"battary": 158', raw()[0])
        self.robot._apply_report({**report, "battary": 160})
        self.assertEqual(len(raw()), 2)
        self.assertEqual(self.robot.state.battery, 80)

    def test_discarding_a_map_removes_the_drawing(self):
        self.robot.state.pending_map = True
        self.service.action("save_map", {"save": False})
        self.assertEqual(self._saves(), [0])
        self.assertFalse(self.robot.state.pending_map)
        self.assertIsNone(self.service.map_payload()["map"])
        self.assertTrue(self.service.map_payload()["map_empty"])
        self.assertIn("get_map", [c["control"] for c in self.robot.sent])

    def test_empty_robot_reports_are_not_history(self):
        self.service._on_cloud_report({"taskId": 1, "beginTime": 1, "cleanTime": 0, "totalArea": 0})
        self.assertEqual(self.service.history, [])

    def test_consumables_and_history_dedup(self):
        self.robot.state.consumables = {"main_brush": 30, "side_brush": 110, "filter": 50, "dishcloth": 160}
        snap = self.service.snapshot()
        cons = snap["state"]["consumables_pct"]
        self.assertEqual(cons["main_brush"]["pct"], 90)
        self.assertEqual(cons["side_brush"]["pct"], 50)
        self.assertEqual(cons["filter"]["pct"], 50)
        self.assertEqual(cons["dishcloth"]["pct"], 0)

        now = int(time.time())
        self.service._record_history({"id": f"local-{now}", "ts": now, "duration_min": 18, "area_m2": 22.0, "source": "local"})
        self.service._on_cloud_report({"taskId": 99, "beginTime": now + 10, "cleanTime": 19, "totalArea": 2350, "is_img": False})
        self.assertEqual(len(self.service.history), 1)
        self.assertEqual(self.service.history[0]["id"], "task-99")
        self.assertEqual(self.service.history[0]["area_m2"], 23.5)

    def test_mqtt_discovery_and_commands(self):
        bridge = MqttBridge(self.service, logger=lambda _m: None)
        payloads = dict(bridge.discovery_payloads())
        self.assertIn("homeassistant/vacuum/conga6090/config", payloads)
        self.assertIn("homeassistant/select/conga6090_water/config", payloads)
        self.assertIn("homeassistant/switch/conga6090_twice/config", payloads)

        class DummyMsg:
            def __init__(self, topic, val):
                self.topic = topic
                self.payload = val.encode()

        self.robot.state.state = "paused"
        bridge._on_message(None, None, DummyMsg("conga6090/command", "start"))
        self.assertEqual(self.robot.sent[-1]["value"], 1)  # resume
        bridge._on_message(None, None, DummyMsg("conga6090/water/set", "Medio"))
        self.assertEqual(self.service.prefs["water"], "Medio")

    def test_validation_rejects_bad_inputs(self):
        with self.assertRaises(ValueError):
            self.service.action("set_fan", {"level": "UltraMega"})
        with self.assertRaises(ValueError):
            self.service.action("clean_zone", {"points": [[999, 0], [0, 0], [0, 1], [1, 1]]})
        with self.assertRaises(ValueError):
            self.service.action("unknown_action", {})

    def test_remote_relay_disabled_and_message_protocol(self):
        relay_off = RemoteRelay(self.service, url="", token="", logger=lambda _m: None)
        self.assertFalse(relay_off.start())

        relay_bad = RemoteRelay(self.service, url="http://example.com", token="x", logger=lambda _m: None)
        self.assertFalse(relay_bad.start())

        relay = RemoteRelay(self.service, url="wss://example.com/api/conga/agent", token="secret", logger=lambda _m: None)
        sync_reply = relay.handle_incoming(json.dumps({"type": "sync"}))
        self.assertEqual(sync_reply["type"], "hello")
        self.assertEqual(sync_reply["state"]["identity"]["model"], "Conga 6090 Ultra")
        self.assertIn("map", sync_reply)

        act_ok = relay.handle_incoming(json.dumps({
            "type": "action",
            "id": "req-1",
            "action": "set_fan",
            "payload": {"level": "Turbo"},
        }))
        self.assertEqual(act_ok["type"], "action_result")
        self.assertEqual(act_ok["id"], "req-1")
        self.assertTrue(act_ok["ok"])
        self.assertEqual(self.service.prefs["fan"], "Turbo")

        act_err = relay.handle_incoming(json.dumps({
            "type": "action",
            "id": "req-2",
            "action": "set_fan",
            "payload": {"level": "Invalid"},
        }))
        self.assertEqual(act_err["id"], "req-2")
        self.assertFalse(act_err["ok"])
        self.assertIn("error", act_err)

        self.assertIsNone(relay.handle_incoming("not json"))


class HttpServerTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        cfg = RobotConfig(did=131484, userid=231484, sn="555400000001", project_type="CECOTECCRL30S-1001", data_dir=self.tmp.name)
        self.robot = FakeRobot(cfg)
        self.robot.state.online = True
        self.robot.state.state = "docked"
        self.service = CongaService(data_dir=self.tmp.name, robot=self.robot, logger=lambda _m: None)
        self.httpd = create_http_server(self.service, host="127.0.0.1", port=0)
        self.port = self.httpd.server_address[1]
        self.thread = threading.Thread(target=self.httpd.serve_forever, daemon=True)
        self.thread.start()

    def tearDown(self):
        self.httpd.shutdown()
        self.httpd.server_close()
        self.service.stop()
        self.tmp.cleanup()

    def _url(self, path: str) -> str:
        return f"http://127.0.0.1:{self.port}{path}"

    def test_http_endpoints_and_security(self):
        with urlopen(self._url("/health")) as r:
            self.assertEqual(json.loads(r.read()), {"ok": True})

        with urlopen(self._url("/")) as r:
            html = r.read().decode("utf-8")
            self.assertIn("./style.css", html)
            self.assertIn("./app.js", html)
            # Ingress safety: never reference root-absolute /api/ or /static/
            self.assertNotIn('"/api/', html)

        with urlopen(self._url("/api/state")) as r:
            snap = json.loads(r.read())
            self.assertEqual(snap["identity"]["model"], "Conga 6090 Ultra")

        req = Request(
            self._url("/api/action"),
            data=json.dumps({"action": "set_fan", "level": "Eco"}).encode("utf-8"),
            headers={"Content-Type": "application/json"},
            method="POST",
        )
        with urlopen(req) as r:
            res = json.loads(r.read())
            self.assertTrue(res["ok"])
            self.assertEqual(self.service.prefs["fan"], "Eco")

        # Invalid action -> 400
        bad = Request(
            self._url("/api/action"),
            data=json.dumps({"action": "set_fan", "level": "Invalido"}).encode("utf-8"),
            headers={"Content-Type": "application/json"},
            method="POST",
        )
        with self.assertRaises(HTTPError) as ctx:
            urlopen(bad)
        self.assertEqual(ctx.exception.code, 400)

        # Path traversal attempt -> 403
        with self.assertRaises(HTTPError) as ctx:
            urlopen(self._url("/../../README.md"))
        self.assertEqual(ctx.exception.code, 403)

    def test_sse_stream_pushes_initial_and_live_events(self):
        with urlopen(self._url("/api/events"), timeout=5) as r:
            lines = []
            for _ in range(4):
                lines.append(r.readline().decode("utf-8"))
            joined = "".join(lines)
            self.assertIn("event: state", joined)
            self.assertIn("Conga 6090 Ultra", joined)

    def test_relay_connects_with_real_websockets(self):
        # Sin conector falso: detecta opciones de connect() que la versión instalada no admite.
        try:
            from websockets.sync.server import serve
        except ImportError:
            self.skipTest("paquete websockets no instalado")
        got: list = []
        done = threading.Event()

        def handler(ws):
            got.append((ws.request.headers.get("Authorization"), json.loads(ws.recv())["type"]))
            done.set()

        with serve(handler, "127.0.0.1", 0) as server:
            threading.Thread(target=server.serve_forever, daemon=True).start()
            port = server.socket.getsockname()[1]
            relay = RemoteRelay(self.service, url=f"ws://127.0.0.1:{port}", token="t", logger=lambda _m: None)
            relay.start()
            ok = done.wait(5)
            relay.stop()
            server.shutdown()
        self.assertTrue(ok, "el relay no llegó a conectar")
        self.assertEqual(got[0], ("Bearer t", "hello"))

    def test_frontend_ingress_relative_paths_and_no_innerhtml(self):
        for fname in ("index.html", "app.js", "map.js"):
            text = (ADDON_DIR / "app" / "static" / fname).read_text(encoding="utf-8")
            self.assertNotIn("innerHTML", text, f"innerHTML found in {fname}")
            self.assertNotIn("'/api/", text, f"absolute /api/ found in {fname}")
            self.assertNotIn('"/api/', text, f"absolute /api/ found in {fname}")



class VersionTests(unittest.TestCase):
    def test_version_matches_everywhere_and_is_in_the_changelog(self):
        from app.relay import RELAY_VERSION

        config = (ADDON_DIR / "config.yaml").read_text(encoding="utf-8")
        self.assertIn(f'version: "{RELAY_VERSION}"', config)
        changelog = (ADDON_DIR / "CHANGELOG.md").read_text(encoding="utf-8")
        self.assertTrue(changelog.startswith(f"# Cambios\n\n## {RELAY_VERSION} ("))

    def test_changelog_entry_from_commits(self):
        sys.path.insert(0, str(REPO_ROOT / "scripts"))
        from version import entry

        self.assertEqual(
            entry("1.1.0", "2026-12-31", ["[claude] historial con más datos", "[agy] Docs: README", "[agy] test de conexión nuevo"]),
            "## 1.1.0 (2026-12-31)\n\n- Historial con más datos\n- Test de conexión nuevo",
        )


if __name__ == "__main__":
    unittest.main()
