FROM python:3.11-slim

ARG YTDLBOT_COMMIT=a0867ad8a14163d581da9396cf6ab7d0a5e2d70d

ENV PYTHONDONTWRITEBYTECODE=1 \
    PYTHONUNBUFFERED=1 \
    AUTOCLIPS_WHISPER_MODEL=base \
    AUTOCLIPS_YTDLBOT_SRC=/opt/ytdlbot/src

WORKDIR /opt/autoclips

RUN apt-get update \
    && apt-get install -y --no-install-recommends ffmpeg fonts-noto-core git ca-certificates \
    && git clone https://github.com/tgbot-collection/ytdlbot.git /opt/ytdlbot \
    && git -C /opt/ytdlbot checkout --detach ${YTDLBOT_COMMIT} \
    && rm -rf /opt/ytdlbot/.git \
    && apt-get purge -y --auto-remove git \
    && rm -rf /var/lib/apt/lists/*

COPY requirements.txt ./
RUN python -m pip install --no-cache-dir --upgrade pip \
    && python -m pip install --no-cache-dir -r requirements.txt

COPY autoclips_worker ./autoclips_worker

EXPOSE 8000
CMD ["uvicorn", "autoclips_worker.api:app", "--host", "0.0.0.0", "--port", "8000"]
