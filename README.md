# conga6090-ha

Add-on local de Home Assistant para **Cecotec Conga 6090 Ultra** (`CECOTECCRL30S-1001`), sin nube de Cecotec.

## Contenido actual

Commit inicial con únicamente la capa de protocolo 3irobotix (sin interfaz ni backends de otros modelos), tomada de [miguelsg29/clean-assistant](https://github.com/miguelsg29/clean-assistant) bajo licencia MIT:

- `conga_core/`: servidor TLS/WebSocket (`9090`), sesión e identidad del robot, comandos (`commands.py`), estado (`state.py`) y decodificación de mapas (`map.py`). Solo biblioteca estándar de Python.
- `cloud_stub.py`: endpoints locales de OTA (`8001`, imprescindible en el arranque) e historial (`8002`, `8006`).
- `LICENSE`: licencia MIT original.
