# conga6090-ha

Add-on propio de Home Assistant para controlar una **Cecotec Conga 6090 Ultra** en 100 % local, sustituyendo a Clean Assistant.

## Qué hay en este repo ahora mismo

Solo la capa de protocolo copiada de `miguelsg29/clean-assistant` (licencia MIT, ver `LICENSE`):
- `conga_core/`: protocolo moderno 3irobotix (TLS 1.2 + WebSocket en puerto `9090`, comandos incluyendo `setOrder6090`, estado incluyendo `workMode=10`, mapas comprimidos). Sin `legacy`, `tuya` ni `robeye`.
- `cloud_stub.py`: servidor OTA (`8001`, el robot lo consulta al arrancar para saber dónde conectarse) e historial (`8002`/`8006`).

## Contexto de hardware y despliegue

- **Robot objetivo**: Cecotec Conga 6090 Ultra (`CECOTECCRL30S-1001`, firmware `S3.5.32.45.08R`, TinaLinux 3.4.39 ARMv7).
- **Host**: Raspberry Pi 4 (`aarch64`) corriendo **Home Assistant OS**.
- **Redirección en el robot**: ya aplicada en `/etc/hosts` del robot (copia original en `/etc/hosts.bak`), apuntando los 5 dominios (`tcp-cecotec.3irobotix.net`, `cecotec-ota.3irobotix.net`, `eu-ota.3irobotix.net`, `web-eu.3irobotix.net`, `web-cecotec.3irobotix.net`) a la IP de Home Assistant.
- **No guardar nunca** en este repo (es público) IPs/MACs personales, `device_sn`, `device_key` ni contraseñas.

## Objetivo en Orca

Construir sobre `conga_core/` + `cloud_stub.py` un add-on mínimo, limpio y bien estructurado para Home Assistant (`repository.yaml`, `config.yaml`, `Dockerfile`, integración MQTT/entidades y una interfaz móvil limpia para mapa, habitaciones, potencia, fregado y horarios).
