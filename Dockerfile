FROM python:3.11-slim

ENV PYTHONDONTWRITEBYTECODE=1 \
    PYTHONUNBUFFERED=1 \
    PIP_NO_CACHE_DIR=1

WORKDIR /app

# ffmpeg enables AI bot video/audio processing; all Python dependencies are pinned by requirements ranges.
RUN apt-get update \
    && apt-get install -y --no-install-recommends ffmpeg \
    && rm -rf /var/lib/apt/lists/*

COPY requirements.txt ./requirements.txt
COPY ai_bot/requirements.txt ./ai_bot/requirements.txt
RUN python -m pip install --upgrade pip \
    && python -m pip install -r requirements.txt -r ai_bot/requirements.txt

COPY . .
RUN mkdir -p /app/data /app/data/backups \
    && useradd --create-home --uid 10001 botuser \
    && chown -R botuser:botuser /app

ENV NEXORA_DB=/app/data/nexora.db \
    NEXORA_PAY_DB=/app/data/nexora_pay.db \
    NEXORA_BACKUP_DIR=/app/data/backups \
    AI_DB=/app/data/ai_bot.db

USER botuser
CMD ["python", "bot.py"]
