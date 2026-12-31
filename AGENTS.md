# conga6090-ha

Add-on propio de Home Assistant para controlar una **Cecotec Conga 6090 Ultra** (`CECOTECCRL30S-1001`) en 100 % local.

## Estructura

- `repository.yaml`: manifiesto del repositorio de add-ons de Home Assistant.
- `conga6090/`: contexto de build Docker del add-on (`config.yaml`, `Dockerfile`, `run.sh`, `icon.png`, `logo.png`, `translations/`).
  - `conga_core/` y `cloud_stub.py`: capa de protocolo 3irobotix (MIT, de `miguelsg29/clean-assistant`).
  - `app/service.py`: fachada `CongaService` (auto-provisión de identidad, preferencias, historial, comandos, bus de eventos).
  - `app/mqtt_bridge.py`: puente opcional MQTT Auto-Discovery para Home Assistant.
  - `app/relay.py`: cliente WebSocket saliente opcional (`REMOTE_WS_URL` + `Authorization: Bearer <REMOTE_TOKEN>`) para control remoto desde backend externo.
  - `app/server.py`: servidor HTTP + SSE (`ThreadingHTTPServer`, Ingress-safe en puerto `8099`).
  - `app/static/`: interfaz web modular (`index.html`, `style.css`, `map.js`, `app.js`), todas las rutas relativas para HA Ingress.
- `tests/test_app.py`: suite de pruebas unitarias y de integración HTTP/SSE/MQTT.

## Notas clave

- **Firmware S3.5.32+ en 6090**: `RealRobot.command(cmd.clean_rooms(...))` traduce automáticamente a `setRoomCleanPlan` usando `robot._prefs` y `rooms_meta`.
- **Puertos compartidos**: este add-on usa `9090`, `8001`, `8002` y `8006` (los mismos que Clean Assistant); no pueden correr a la vez.
- **Repo público**: nunca commitear IPs/MACs personales, `device_sn`, `device_key`, certificados ni contraseñas.

## Versiones

`python scripts/version.py X.Y.Z` cambia el número y escribe `conga6090/CHANGELOG.md` con los commits. El segundo número sube con funciones nuevas y el tercero con arreglos. En `main`, etiqueta `vX.Y.Z`. Home Assistant solo ofrece la actualización si el número cambia.

## Tests

```bash
uv run --no-project pytest -v
```
