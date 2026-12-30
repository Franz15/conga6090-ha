"""Servidor HTTP + SSE para Home Assistant Ingress y acceso local."""
from __future__ import annotations

import json
import mimetypes
import os
import queue
import signal
import sys
from http import HTTPStatus
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from urllib.parse import urlparse

from app.mqtt_bridge import MqttBridge
from app.relay import RemoteRelay
from app.service import CongaService

STATIC_DIR = os.path.realpath(os.path.join(os.path.dirname(__file__), "static"))
MAX_BODY_BYTES = 65536
SSE_HEARTBEAT_S = 20.0


def make_handler(service: CongaService):
    class Handler(BaseHTTPRequestHandler):
        protocol_version = "HTTP/1.1"

        def log_message(self, fmt, *args):
            # Keep logs quiet for polling/static assets; errors still go through stderr.
            pass

        def _send_json(self, code: int, obj: dict) -> None:
            raw = json.dumps(obj, ensure_ascii=False).encode("utf-8")
            self.send_response(code)
            self.send_header("Content-Type", "application/json; charset=utf-8")
            self.send_header("Content-Length", str(len(raw)))
            self.send_header("Cache-Control", "no-store")
            self.end_headers()
            self.wfile.write(raw)

        def _serve_static(self, rel_path: str) -> None:
            rel = rel_path.lstrip("/") or "index.html"
            full = os.path.realpath(os.path.join(STATIC_DIR, rel))
            if not (full == STATIC_DIR or full.startswith(STATIC_DIR + os.sep)):
                self._send_json(HTTPStatus.FORBIDDEN, {"ok": False, "error": "ruta no permitida"})
                return
            if not os.path.isfile(full):
                self._send_json(HTTPStatus.NOT_FOUND, {"ok": False, "error": "no encontrado"})
                return
            ctype, _ = mimetypes.guess_type(full)
            ctype = ctype or "application/octet-stream"
            if ctype.startswith("text/") or ctype in ("application/javascript", "text/javascript"):
                ctype += "; charset=utf-8"
            with open(full, "rb") as f:
                data = f.read()
            self.send_response(HTTPStatus.OK)
            self.send_header("Content-Type", ctype)
            self.send_header("Content-Length", str(len(data)))
            self.send_header("Cache-Control", "no-cache")
            self.end_headers()
            self.wfile.write(data)

        def _serve_sse(self) -> None:
            self.send_response(HTTPStatus.OK)
            self.send_header("Content-Type", "text/event-stream; charset=utf-8")
            self.send_header("Cache-Control", "no-cache")
            self.send_header("Connection", "keep-alive")
            self.send_header("X-Accel-Buffering", "no")
            self.end_headers()

            q = service.bus.subscribe()
            try:
                self._write_sse("state", service.snapshot())
                self._write_sse("map", service.map_payload())
                while True:
                    try:
                        event, payload = q.get(timeout=SSE_HEARTBEAT_S)
                        self._write_sse(event, payload)
                    except queue.Empty:
                        self.wfile.write(b": keepalive\n\n")
                        self.wfile.flush()
            except (BrokenPipeError, ConnectionResetError, OSError):
                pass
            finally:
                service.bus.unsubscribe(q)

        def _write_sse(self, event: str, payload) -> None:
            chunk = f"event: {event}\ndata: {json.dumps(payload, ensure_ascii=False)}\n\n".encode("utf-8")
            self.wfile.write(chunk)
            self.wfile.flush()

        def do_GET(self) -> None:
            path = urlparse(self.path).path
            if path == "/health":
                self._send_json(HTTPStatus.OK, {"ok": True})
                return
            if path == "/api/state":
                self._send_json(HTTPStatus.OK, service.snapshot())
                return
            if path == "/api/map":
                self._send_json(HTTPStatus.OK, service.map_payload())
                return
            if path == "/api/events":
                self._serve_sse()
                return
            self._serve_static(path)

        def do_POST(self) -> None:
            path = urlparse(self.path).path
            if path != "/api/action":
                self._send_json(HTTPStatus.NOT_FOUND, {"ok": False, "error": "endpoint no encontrado"})
                return
            try:
                length = int(self.headers.get("Content-Length", "0"))
            except ValueError:
                self._send_json(HTTPStatus.BAD_REQUEST, {"ok": False, "error": "Content-Length inválido"})
                return
            if length <= 0 or length > MAX_BODY_BYTES:
                self._send_json(HTTPStatus.REQUEST_ENTITY_TOO_LARGE, {"ok": False, "error": "cuerpo inválido"})
                return
            try:
                body = json.loads(self.rfile.read(length).decode("utf-8"))
                if not isinstance(body, dict) or not body.get("action"):
                    raise ValueError("falta el campo 'action'")
                act = str(body["action"])
                res = service.action(act, body)
                ok = res.get("ok", True) is not False
                self._send_json(HTTPStatus.OK if ok else HTTPStatus.CONFLICT, {"ok": ok, "result": res})
            except ValueError as e:
                self._send_json(HTTPStatus.BAD_REQUEST, {"ok": False, "error": str(e)})
            except Exception as e:
                self._send_json(HTTPStatus.INTERNAL_SERVER_ERROR, {"ok": False, "error": str(e)})

    return Handler


def create_http_server(service: CongaService, host: str = "0.0.0.0", port: int = 8099) -> ThreadingHTTPServer:
    srv = ThreadingHTTPServer((host, port), make_handler(service))
    srv.daemon_threads = True
    return srv


def main() -> None:
    data_dir = os.environ.get("DATA_DIR", "/data")
    port = int(os.environ.get("INGRESS_PORT", "8099"))

    def log(msg: str) -> None:
        print(msg, flush=True)

    service = CongaService(data_dir=data_dir, logger=log)
    service.start()
    bridge = MqttBridge(service, logger=log)
    bridge.start()
    relay = RemoteRelay(service, logger=log)
    relay.start()
    httpd = create_http_server(service, host="0.0.0.0", port=port)
    log(f"[web] interfaz escuchando en 0.0.0.0:{port}")

    def shutdown(*_args):
        log("[web] deteniendo servidor...")
        relay.stop()
        bridge.stop()
        service.stop()
        httpd.shutdown()
        sys.exit(0)

    signal.signal(signal.SIGTERM, shutdown)
    signal.signal(signal.SIGINT, shutdown)
    try:
        httpd.serve_forever()
    except KeyboardInterrupt:
        shutdown()


if __name__ == "__main__":
    main()
