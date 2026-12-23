FROM python:3.12-slim

ENV PYTHONDONTWRITEBYTECODE=1 \
    PYTHONUNBUFFERED=1 \
    KOTOBA_SPAWN_LLM=0

WORKDIR /app

RUN apt-get update \
    && apt-get install -y --no-install-recommends \
        ffmpeg \
        libsndfile1 \
        curl \
    && rm -rf /var/lib/apt/lists/*

COPY requirements-server.txt /app/requirements-server.txt
RUN pip install --no-cache-dir -r /app/requirements-server.txt

COPY prompts.py /app/prompts.py
COPY server/ /app/server/
COPY data/scenarios.json /app/data/scenarios.json
COPY data/vocab.json /app/data/vocab.json

RUN mkdir -p /app/data /app/models /app/logs

EXPOSE 18472

HEALTHCHECK --interval=30s --timeout=5s --start-period=20s --retries=3 \
    CMD curl -fsS http://127.0.0.1:18472/health || exit 1

CMD ["uvicorn", "server.main:app", "--host", "0.0.0.0", "--port", "18472"]
