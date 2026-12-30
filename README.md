# conga6090-ha

Add-on 100 % local de Home Assistant para **Cecotec Conga 6090 Ultra** (`CECOTECCRL30S-1001`), sin nube de Cecotec.

## Qué incluye

- **Interfaz móvil propia** (vía Home Assistant Ingress): mapa interactivo en vivo con selección de habitaciones por toque, dibujo de zonas de limpieza, zonas prohibidas / sin fregona, renombrar/dividir/unir habitaciones, potencia de succión, nivel de agua, doble pasada, horarios reales en el robot (`setOrder6090`), consumibles e historial.
- **Auto-descubrimiento MQTT para Home Assistant** (opcional): detecta automáticamente Mosquitto si está instalado y expone `vacuum.conga_6090`, sensores y controles nativos (listos también para Apple Home / Alexa).
- **Cero nube ni cuentas**: auto-aprende la identidad de la Conga en el primer arranque y bloquea actualizaciones OTA automáticas.

## Instalación en Home Assistant

1. **Ajustes → Aplicaciones (o Complementos) → Tienda → `⋮` → Repositorios** y añade:
   `https://github.com/Franz15/conga6090-ha`
2. Detén Clean Assistant si estaba usando los puertos `9090`, `8001`, `8002` y `8006`.
3. Instala **Conga 6090**, activa **Iniciar al arrancar** y **Mostrar en la barra lateral**, e inicia el add-on.
4. En `/etc/hosts` de la Conga 6090, los 5 dominios (`tcp-cecotec`, `cecotec-ota`, `eu-ota`, `web-eu`, `web-cecotec` `.3irobotix.net`) deben apuntar a la IP de tu Home Assistant.

## Créditos y licencia

La capa de protocolo 3irobotix (`conga6090/conga_core/` y `conga6090/cloud_stub.py`) procede de [miguelsg29/clean-assistant](https://github.com/miguelsg29/clean-assistant) bajo licencia MIT (ver `LICENSE`).
