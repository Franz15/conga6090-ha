"""Puente WebSocket saliente opcional hacia un backend remoto (p. ej. Railway)."""
from __future__ import annotations

import json
import os
import queue
import threading
import time
from typing import Any

try:
    from websockets.sync.client import connect as ws_connect
except ImportError:
    ws_connect = None  # type: ignore[assignment]

RELAY_VERSION = "0.4.0"


class RemoteRelay:
    """Conecta por WebSocket saliente al backend remoto, empuja eventos y ejecuta acciones."""

    def __init__(
        self,
        service,
        url: str | None = None,
        token: str | None = None,
        logger=print,
        connector=None,
    ) -> None:
        self.service = service
        self.url = (url if url is not None else os.environ.get("REMOTE_WS_URL", "")).strip()
        self.token = (token if token is not None else os.environ.get("REMOTE_TOKEN", "")).strip()
        self.log = logger
        self._connector = connector or ws_connect
        self._stop = threading.Event()
        self._out: queue.Queue[str] = queue.Queue(maxsize=128)
        self._ws = None
        self._connected = False

    def start(self) -> bool:
        if not self.url:
            self.log("[relay] sin REMOTE_WS_URL; enlace remoto desactivado")
            return False
        if not (self.url.startswith("wss://") or self.url.startswith("ws://")):
            self.log("[relay] REMOTE_WS_URL debe empezar por wss:// o ws://; desactivado")
            return False
        if self._connector is None:
            self.log("[relay] paquete websockets no disponible; enlace remoto desactivado")
            return False

        self.service.bus.add_listener(self._on_event)
        threading.Thread(target=self._run_loop, daemon=True).start()
        self.log(f"[relay] enlace remoto activado hacia {self.url}")
        return True

    def stop(self) -> None:
        self._stop.set()
        ws = self._ws
        if ws is not None:
            try:
                ws.close()
            except Exception:
                pass

    def _enqueue(self, payload: dict) -> None:
        raw = json.dumps(payload, ensure_ascii=False)
        try:
            self._out.put_nowait(raw)
        except queue.Full:
            try:
                self._out.get_nowait()
                self._out.put_nowait(raw)
            except queue.Empty:
                pass

    def _on_event(self, event: str, data: Any) -> None:
        if not self._connected:
            return
        self._enqueue({"type": "event", "event": event, "data": data})

    def _hello_payload(self) -> dict:
        return {
            "type": "hello",
            "version": RELAY_VERSION,
            "state": self.service.snapshot(),
            "map": self.service.map_payload(),
        }

    def handle_incoming(self, raw: str) -> dict | None:
        """Procesa un mensaje JSON del backend remoto y devuelve respuesta opcional."""
        try:
            msg = json.loads(raw)
        except (ValueError, TypeError):
            return None
        if not isinstance(msg, dict):
            return None

        mtype = msg.get("type")
        if mtype == "sync":
            return self._hello_payload()

        if mtype == "action":
            req_id = msg.get("id")
            act = str(msg.get("action") or "")
            payload = msg.get("payload") if isinstance(msg.get("payload"), dict) else {}
            try:
                if not act:
                    raise ValueError("falta el campo 'action'")
                res = self.service.action(act, payload)
                ok = res.get("ok", True) is not False
                return {"type": "action_result", "id": req_id, "ok": ok, "result": res}
            except Exception as e:
                return {"type": "action_result", "id": req_id, "ok": False, "error": str(e)}

        return None

    def _sender(self, ws, done: threading.Event) -> None:
        while not done.is_set() and not self._stop.is_set():
            try:
                raw = self._out.get(timeout=0.5)
            except queue.Empty:
                continue
            try:
                ws.send(raw)
            except Exception:
                done.set()
                break

    def _run_loop(self) -> None:
        backoff = 2.0
        headers = {"Authorization": f"Bearer {self.token}"} if self.token else {}
        while not self._stop.is_set():
            try:
                with self._connector(
                    self.url,
                    additional_headers=headers,
                    open_timeout=10,
                    ping_interval=20,
                    ping_timeout=20,
                    max_size=4 * 1024 * 1024,
                ) as ws:
                    self._ws = ws
                    self._connected = True
                    backoff = 2.0
                    # Drain stale queued events before sending a fresh full snapshot.
                    while not self._out.empty():
                        try:
                            self._out.get_nowait()
                        except queue.Empty:
                            break
                    ws.send(json.dumps(self._hello_payload(), ensure_ascii=False))
                    self.log("[relay] conectado al backend remoto")

                    done = threading.Event()
                    t_send = threading.Thread(target=self._sender, args=(ws, done), daemon=True)
                    t_send.start()
                    try:
                        for raw in ws:
                            if self._stop.is_set():
                                break
                            if isinstance(raw, bytes):
                                raw = raw.decode("utf-8", "replace")
                            reply = self.handle_incoming(raw)
                            if reply is not None:
                                self._enqueue(reply)
                    finally:
                        done.set()
                        t_send.join(timeout=2)
            except Exception as e:
                if not self._stop.is_set():
                    self.log(f"[relay] desconectado ({e}); reintento en {int(backoff)} s")
            finally:
                self._connected = False
                self._ws = None

            if not self._stop.is_set():
                self._stop.wait(backoff)
                backoff = min(30.0, backoff * 1.7)
