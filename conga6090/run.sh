#!/bin/sh
set -eu

OPTIONS="/data/options.json"
if [ -f "$OPTIONS" ]; then
  TZ_OPT="$(jq -r '.timezone // empty' "$OPTIONS")"
  [ -n "$TZ_OPT" ] && export TZ="$TZ_OPT"
  export MQTT_HOST="$(jq -r '.mqtt_host // empty' "$OPTIONS")"
  export MQTT_PORT="$(jq -r '.mqtt_port // 1883' "$OPTIONS")"
  export MQTT_USER="$(jq -r '.mqtt_user // empty' "$OPTIONS")"
  export MQTT_PASS="$(jq -r '.mqtt_pass // empty' "$OPTIONS")"
  export REMOTE_WS_URL="$(jq -r '.remote_ws_url // empty' "$OPTIONS")"
  export REMOTE_TOKEN="$(jq -r '.remote_token // empty' "$OPTIONS")"
fi

# Auto-discover Home Assistant Mosquitto service if no manual MQTT host was set.
if [ -z "${MQTT_HOST:-}" ] && [ -n "${SUPERVISOR_TOKEN:-}" ]; then
  MQTT_JSON="$(curl -sf -H "Authorization: Bearer ${SUPERVISOR_TOKEN}" http://supervisor/services/mqtt 2>/dev/null || true)"
  if [ -n "$MQTT_JSON" ]; then
    export MQTT_HOST="$(printf '%s' "$MQTT_JSON" | jq -r '.data.host // empty')"
    export MQTT_PORT="$(printf '%s' "$MQTT_JSON" | jq -r '.data.port // 1883')"
    export MQTT_USER="$(printf '%s' "$MQTT_JSON" | jq -r '.data.username // empty')"
    export MQTT_PASS="$(printf '%s' "$MQTT_JSON" | jq -r '.data.password // empty')"
  fi
fi

export DATA_DIR="${DATA_DIR:-/data}"
export INGRESS_PORT="${INGRESS_PORT:-8099}"
export PYTHONPATH="/app"

exec python3 -m app.server
