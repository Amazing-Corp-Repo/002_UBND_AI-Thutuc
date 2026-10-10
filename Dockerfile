FROM python:3.12-slim
ENV PYTHONDONTWRITEBYTECODE=1 PYTHONUNBUFFERED=1 APP_HOST=0.0.0.0 \
    SOS_RUNTIME_DIR=/var/lib/sos-ai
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
USER app
EXPOSE 8300
HEALTHCHECK --interval=30s --timeout=5s CMD python -c "import urllib.request; urllib.request.urlopen('http://127.0.0.1:8300/health/live', timeout=3)"
CMD ["python", "-m", "sos_api"]
