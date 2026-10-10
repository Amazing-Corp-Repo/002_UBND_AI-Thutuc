FROM python:3.12-slim AS data-builder
WORKDIR /build
COPY run_server.py ./
COPY data ./data
COPY retrieval ./retrieval
ENV S3_DATA_DB=/build/procedures.db
RUN python run_server.py -m system3.data.build

FROM python:3.12-slim
ENV PYTHONDONTWRITEBYTECODE=1 PYTHONUNBUFFERED=1 APP_HOST=0.0.0.0 \
    SOS_RUNTIME_DIR=/var/lib/sos-ai S3_DATA_DB=/opt/data/procedures.db
WORKDIR /app
COPY requirements.txt ./
RUN pip install --no-cache-dir -r requirements.txt && useradd --uid 10001 --create-home app \
    && mkdir -p /var/lib/sos-ai && chown app:app /var/lib/sos-ai
COPY run_server.py ./
COPY data/*.py ./data/
COPY retrieval/*.py ./retrieval/
COPY server/config.py server/orchestrator.py ./server/
COPY server/answer ./server/answer
COPY server/planner ./server/planner
COPY server/policy ./server/policy
COPY server/core ./server/core
COPY server/db ./server/db
COPY sos_api ./sos_api
COPY --from=data-builder /build/procedures.db /opt/data/procedures.db
USER app
EXPOSE 8300
HEALTHCHECK --interval=30s --timeout=5s CMD python -c "import urllib.request; urllib.request.urlopen('http://127.0.0.1:8300/health/live', timeout=3)"
CMD ["python", "-m", "sos_api"]
