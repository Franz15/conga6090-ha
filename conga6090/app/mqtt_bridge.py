"""Puente opcional MQTT Auto-Discovery para Home Assistant."""
from __future__ import annotations

import json
import os
from typing import Any

from conga_core import commands as cmd

try:
    import paho.mqtt.client as mqtt
except ImportError:
    mqtt = None  # type: ignore[assignment]

BASE_TOPIC = "conga6090"

HA_VACUUM_STATE = {
    "docked": "docked",
    "cleaning": "cleaning",
    "mapping": "cleaning",
    "paused": "paused",
    "returning": "returning",
    "idle": "idle",
    "error": "error",
}


class MqttBridge:
    """Publica la Conga 6090 en Home Assistant si hay broker MQTT configurado."""

    def __init__(self, service, logger=print) -> None:
        self.service = service
        self.log = logger
        self.host = os.environ.get("MQTT_HOST", "").strip()
        self.port = int(os.environ.get("MQTT_PORT", "1883") or "1883")
        self.user = os.environ.get("MQTT_USER", "").strip()
        self.password = os.environ.get("MQTT_PASS", "")
        self.prefix = os.environ.get("MQTT_DISCOVERY_PREFIX", "homeassistant").strip() or "homeassistant"
        self._client = None
        self._connected = False

    def start(self) -> bool:
        if not self.host:
            self.log("[mqtt] sin broker configurado; solo interfaz web")
            return False
        if mqtt is None:
            self.log("[mqtt] paho-mqtt no disponible; puente MQTT desactivado")
            return False

        client = mqtt.Client(mqtt.CallbackAPIVersion.VERSION2, client_id="conga6090-ha")
        if self.user:
            client.username_pw_set(self.user, self.password)
        client.will_set(f"{BASE_TOPIC}/availability", "offline", retain=True)
        client.on_connect = self._on_connect
        client.on_disconnect = self._on_disconnect
        client.on_message = self._on_message
        self._client = client

        try:
            client.connect_async(self.host, self.port, keepalive=60)
            client.loop_start()
        except Exception as e:
            self.log(f"[mqtt] error conectando a {self.host}:{self.port}: {e}")
            return False

        self.service.bus.add_listener(self._on_event)
        self.log(f"[mqtt] conectando a {self.host}:{self.port}")
        return True

    def stop(self) -> None:
        if self._client:
            try:
                self._client.publish(f"{BASE_TOPIC}/availability", "offline", retain=True)
                self._client.loop_stop()
                self._client.disconnect()
            except Exception:
                pass

    def _device_info(self) -> dict:
        sn = self.service.cfg.sn if self.service.cfg.configured else "conga6090"
        return {
            "identifiers": ["conga6090_local"],
            "name": "Conga 6090 Ultra",
            "manufacturer": "Cecotec",
            "model": "Conga 6090 Ultra (local)",
            "serial_number": sn,
        }

    def discovery_payloads(self) -> list[tuple[str, dict]]:
        dev = self._device_info()
        avail = f"{BASE_TOPIC}/availability"
        items: list[tuple[str, dict]] = [
            (
                f"{self.prefix}/vacuum/conga6090/config",
                {
                    "name": None,
                    "unique_id": "conga6090_vacuum",
                    "device": dev,
                    "availability_topic": avail,
                    "schema": "state",
                    "state_topic": f"{BASE_TOPIC}/state",
                    "command_topic": f"{BASE_TOPIC}/command",
                    "set_fan_speed_topic": f"{BASE_TOPIC}/fan/set",
                    "fan_speed_list": list(cmd.FAN.keys()),
                    "supported_features": [
                        "start",
                        "pause",
                        "stop",
                        "return_home",
                        "fan_speed",
                        "locate",
                        "status",
                        "battery",
                    ],
                },
            ),
            (
                f"{self.prefix}/sensor/conga6090_battery/config",
                {
                    "name": "Batería",
                    "unique_id": "conga6090_battery",
                    "device": dev,
                    "availability_topic": avail,
                    "state_topic": f"{BASE_TOPIC}/sensor/battery",
                    "device_class": "battery",
                    "unit_of_measurement": "%",
                },
            ),
            (
                f"{self.prefix}/sensor/conga6090_area/config",
                {
                    "name": "Área limpiada",
                    "unique_id": "conga6090_area",
                    "device": dev,
                    "availability_topic": avail,
                    "state_topic": f"{BASE_TOPIC}/sensor/area",
                    "unit_of_measurement": "m²",
                    "icon": "mdi:texture-box",
                },
            ),
            (
                f"{self.prefix}/sensor/conga6090_time/config",
                {
                    "name": "Tiempo de limpieza",
                    "unique_id": "conga6090_time",
                    "device": dev,
                    "availability_topic": avail,
                    "state_topic": f"{BASE_TOPIC}/sensor/clean_time",
                    "unit_of_measurement": "min",
                    "icon": "mdi:timer-outline",
                },
            ),
            (
                f"{self.prefix}/sensor/conga6090_room/config",
                {
                    "name": "Habitación actual",
                    "unique_id": "conga6090_room",
                    "device": dev,
                    "availability_topic": avail,
                    "state_topic": f"{BASE_TOPIC}/sensor/room",
                    "icon": "mdi:floor-plan",
                },
            ),
            (
                f"{self.prefix}/select/conga6090_water/config",
                {
                    "name": "Nivel de agua",
                    "unique_id": "conga6090_water",
                    "device": dev,
                    "availability_topic": avail,
                    "state_topic": f"{BASE_TOPIC}/water/state",
                    "command_topic": f"{BASE_TOPIC}/water/set",
                    "options": list(cmd.WATER.keys()),
                    "icon": "mdi:water",
                },
            ),
            (
                f"{self.prefix}/switch/conga6090_twice/config",
                {
                    "name": "Doble pasada",
                    "unique_id": "conga6090_twice",
                    "device": dev,
                    "availability_topic": avail,
                    "state_topic": f"{BASE_TOPIC}/twice/state",
                    "command_topic": f"{BASE_TOPIC}/twice/set",
                    "payload_on": "ON",
                    "payload_off": "OFF",
                    "icon": "mdi:repeat",
                },
            ),
        ]
        for key, label in (
            ("main_brush", "Cepillo central"),
            ("side_brush", "Cepillo lateral"),
            ("filter", "Filtro HEPA"),
            ("dishcloth", "Mopa"),
        ):
            items.append((
                f"{self.prefix}/sensor/conga6090_{key}/config",
                {
                    "name": label,
                    "unique_id": f"conga6090_{key}",
                    "device": dev,
                    "availability_topic": avail,
                    "state_topic": f"{BASE_TOPIC}/consumable/{key}",
                    "unit_of_measurement": "%",
                    "entity_category": "diagnostic",
                    "icon": "mdi:wrench-outline",
                },
            ))
        return items

    def _on_connect(self, client, _userdata, _flags, reason_code, _props=None) -> None:
        if reason_code != 0:
            self.log(f"[mqtt] conexión rechazada: {reason_code}")
            return
        self._connected = True
        self.log("[mqtt] conectado; publicando descubrimiento de Home Assistant")
        for topic, payload in self.discovery_payloads():
            client.publish(topic, json.dumps(payload), retain=True)
        for sub in (
            f"{BASE_TOPIC}/command",
            f"{BASE_TOPIC}/fan/set",
            f"{BASE_TOPIC}/water/set",
            f"{BASE_TOPIC}/twice/set",
        ):
            client.subscribe(sub)
        self.publish_state(self.service.snapshot())

    def _on_disconnect(self, _client, _userdata, _flags, _reason, _props=None) -> None:
        self._connected = False

    def _on_event(self, event: str, payload: Any) -> None:
        if event == "state" and self._connected:
            self.publish_state(payload)

    def publish_state(self, snap: dict) -> None:
        if not self._client or not self._connected:
            return
        st = snap["state"]
        prefs = snap["prefs"]
        self._client.publish(
            f"{BASE_TOPIC}/availability",
            "online" if st.get("online") else "offline",
            retain=True,
        )
        vac_payload = {
            "state": HA_VACUUM_STATE.get(st.get("state", ""), "idle"),
            "fan_speed": prefs.get("fan", "Normal"),
        }
        if st.get("battery") is not None:
            vac_payload["battery_level"] = st["battery"]
            self._client.publish(f"{BASE_TOPIC}/sensor/battery", str(st["battery"]), retain=True)
        self._client.publish(f"{BASE_TOPIC}/state", json.dumps(vac_payload), retain=True)
        if st.get("area") is not None:
            self._client.publish(f"{BASE_TOPIC}/sensor/area", str(st["area"]), retain=True)
        if st.get("clean_time") is not None:
            self._client.publish(f"{BASE_TOPIC}/sensor/clean_time", str(st["clean_time"]), retain=True)
        self._client.publish(
            f"{BASE_TOPIC}/sensor/room",
            st.get("current_room_name") or "Ninguna",
            retain=True,
        )
        self._client.publish(f"{BASE_TOPIC}/water/state", prefs.get("water", "Off"), retain=True)
        self._client.publish(
            f"{BASE_TOPIC}/twice/state",
            "ON" if prefs.get("twice") else "OFF",
            retain=True,
        )
        cons = st.get("consumables_pct") or {}
        for key, info in cons.items():
            self._client.publish(f"{BASE_TOPIC}/consumable/{key}", str(info["pct"]), retain=True)

    def _on_message(self, _client, _userdata, msg) -> None:
        topic = msg.topic
        val = msg.payload.decode("utf-8", "replace").strip()
        try:
            if topic == f"{BASE_TOPIC}/command":
                mapping = {
                    "start": "start",
                    "pause": "pause",
                    "stop": "pause",
                    "return_to_base": "home",
                    "locate": "locate",
                }
                act = mapping.get(val)
                if act:
                    if act == "start" and self.service.robot.state.state == "paused":
                        act = "resume"
                    self.service.action(act)
            elif topic == f"{BASE_TOPIC}/fan/set":
                self.service.action("set_fan", {"level": val})
            elif topic == f"{BASE_TOPIC}/water/set":
                self.service.action("set_water", {"level": val})
            elif topic == f"{BASE_TOPIC}/twice/set":
                self.service.action("set_twice", {"on": val.upper() == "ON"})
        except Exception as e:
            self.log(f"[mqtt] error procesando {topic}={val}: {e}")
