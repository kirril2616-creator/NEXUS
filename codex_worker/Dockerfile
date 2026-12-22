FROM python:3.12-slim

ENV PYTHONDONTWRITEBYTECODE=1 \
    PYTHONUNBUFFERED=1 \
    PIP_NO_CACHE_DIR=1

RUN apt-get update && apt-get install -y --no-install-recommends \
    git ca-certificates nodejs npm \
    && rm -rf /var/lib/apt/lists/*

WORKDIR /service
COPY codex_worker/requirements.txt .
RUN pip install --no-cache-dir -r requirements.txt

COPY codex_worker/worker.py .
RUN mkdir -p /data/workspaces /data/nexus-codex

CMD ["sh", "-c", "uvicorn worker:app --host 0.0.0.0 --port ${PORT:-10000}"]
