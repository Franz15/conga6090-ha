FROM python:3.12-alpine

# openssl: SAN cert generation for 9090/8001/8002; tzdata: local clock sync for schedules.
RUN apk add --no-cache openssl tzdata curl jq \
    && pip install --no-cache-dir "paho-mqtt>=2.1,<3" "websockets>=13,<15"

WORKDIR /app
COPY conga_core /app/conga_core
COPY cloud_stub.py /app/cloud_stub.py
COPY app /app/app
COPY run.sh /app/run.sh
RUN chmod +x /app/run.sh

ENV PYTHONUNBUFFERED=1 \
    PYTHONPATH=/app \
    DATA_DIR=/data \
    INGRESS_PORT=8099

CMD ["/app/run.sh"]
