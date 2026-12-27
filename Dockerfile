FROM python:3.11-slim

ENV PYTHONDONTWRITEBYTECODE=1 \
    PYTHONUNBUFFERED=1 \
    AUTOCLIPS_WHISPER_MODEL=base

WORKDIR /opt/autoclips

RUN apt-get update \
    && apt-get install -y --no-install-recommends ffmpeg fonts-noto-core \
    && rm -rf /var/lib/apt/lists/*

COPY requirements.txt ./
RUN python -m pip install --no-cache-dir --upgrade pip \
    && python -m pip install --no-cache-dir -r requirements.txt

COPY autoclips_worker ./autoclips_worker

EXPOSE 8000
CMD ["uvicorn", "autoclips_worker.api:app", "--host", "0.0.0.0", "--port", "8000"]
