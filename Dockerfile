FROM python:3.11-slim

ENV PYTHONDONTWRITEBYTECODE=1 \
    PYTHONUNBUFFERED=1 \
    AUTOCLIPS_WHISPER_MODEL=base \\\n    AUTOCLIPS_YTDLBOT_SRC=/opt/ytdlbot/src

WORKDIR /opt/autoclips

ARG YTDLBOT_COMMIT=a0867ad8a14163d581da9396cf6ab7d0a5e2d70d\n\nRUN apt-get update \\\n    && apt-get install -y --no-install-recommends ffmpeg fonts-noto-core git ca-certificates \\\n    && git clone https://github.com/tgbot-collection/ytdlbot.git /opt/ytdlbot \\\n    && git -C /opt/ytdlbot checkout --detach ${YTDLBOT_COMMIT} \\\n    && rm -rf /opt/ytdlbot/.git \\\n    && apt-get purge -y --auto-remove git \\\n    && rm -rf /var/lib/apt/lists/*

COPY requirements.txt ./
RUN python -m pip install --no-cache-dir --upgrade pip \
    && python -m pip install --no-cache-dir -r requirements.txt

COPY autoclips_worker ./autoclips_worker

EXPOSE 8000
CMD ["uvicorn", "autoclips_worker.api:app", "--host", "0.0.0.0", "--port", "8000"]
