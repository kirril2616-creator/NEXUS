FROM node:22-bookworm-slim

ENV PYTHONDONTWRITEBYTECODE=1 \
    PYTHONUNBUFFERED=1 \
    PIP_NO_CACHE_DIR=1

RUN apt-get update && apt-get install -y --no-install-recommends \
    python3 python3-pip python3-venv git ca-certificates passwd util-linux bubblewrap \
    && bwrap --version \
    && rm -rf /var/lib/apt/lists/*

WORKDIR /service

RUN npm install --global @openai/codex@0.180.0 \
    && command -v codex \
    && codex --version
COPY codex_worker/requirements.txt .
RUN python3 -m venv /opt/venv \
    && /opt/venv/bin/pip install -r requirements.txt
ENV PATH="/opt/venv/bin:$PATH"

COPY codex_worker/worker.py .
RUN mkdir -p /data/workspaces /data/nexus-codex

CMD ["sh", "-c", "uvicorn worker:app --host 0.0.0.0 --port ${PORT:-10000}"]
