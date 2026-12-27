# AutoClips Worker

A small, open-source worker that turns an **already-authorized video file** into an Arabic-captioned vertical MP4 preview.

## Safety boundary

- The worker accepts an uploaded file or a local file path. It never downloads a YouTube page or fetches arbitrary remote URLs.
- Do not put source links, credentials, OAuth tokens, channel identifiers, private media, or personal data in this public repository or its issues.
- This component creates previews only. It does not upload or publish to YouTube.
- Publishing must remain in a separate private, authenticated component and must require explicit approval of the exact preview.
- Only process media you own or have permission to reuse.

## API service

The container runs an authenticated FastAPI service with a SQLite job ledger. Uploads are limited to 200 MB by default; source videos are limited to 15 minutes and the target preview is 60 seconds.

Generate a strong API key (at least 32 characters) and start the service:

```bash
export AUTOCLIPS_API_KEY="$(python -c 'import secrets; print(secrets.token_urlsafe(48))')"
mkdir -p data
docker build -t autoclips-worker .
docker run --rm -p 8000:8000 \
  -e AUTOCLIPS_API_KEY="$AUTOCLIPS_API_KEY" \
  -v "$PWD/data:/opt/autoclips/data" \
  autoclips-worker
```

Upload an authorized source file:

```bash
curl -X POST http://localhost:8000/api/v1/jobs \
  -H "X-API-Key: $AUTOCLIPS_API_KEY" \
  -F "file=@authorized-video.mp4"
```

The response includes a `job_id` and `status_url`. Poll the status endpoint:

```bash
curl http://localhost:8000/api/v1/jobs/JOB_ID \
  -H "X-API-Key: $AUTOCLIPS_API_KEY"
```

When the status is `preview_ready`, fetch the preview URL from the response:

```bash
curl http://localhost:8000/api/v1/jobs/JOB_ID/preview \
  -H "X-API-Key: $AUTOCLIPS_API_KEY" \
  --output preview.mp4
```

Keep the API key private and expose the service only behind HTTPS and an appropriate access-control layer. Set `AUTOCLIPS_DATA_DIR` to a persistent mounted volume in hosted deployments. On startup, the API requeues unfinished jobs whose source files still exist and marks jobs with missing source files as failed. SQLite uses WAL mode and a busy timeout.

**Important limitations:** this is restart recovery, not a durable distributed queue. A single API process is assumed; do not run multiple replicas against the same SQLite database. Jobs can still be interrupted again, and previews are only durable if the output directory is on persistent storage. Use a persistent, supervised host. The first processing run may download the Whisper model. Review each preview manually.

## CLI alternative

Install Python 3.11+, FFmpeg, FFprobe, Noto Arabic fonts, and the Python dependencies:

```bash
sudo apt-get update
sudo apt-get install -y ffmpeg fonts-noto-core
python -m pip install -r requirements.txt
```

Then create a preview from an authorized local file:

```bash
python -m autoclips_worker.cli /absolute/path/to/authorized-video.mp4 --output-dir ./previews
```

## What is not connected yet

This repository is a processing component, not a deployed cloud service. It does not yet connect to Notion, fetch source videos from YouTube, maintain a durable distributed queue, or publish to YouTube. Those capabilities require a separate private gateway, hosting, credentials, and explicit approval workflow.

## Continuous integration

The public repository runs Python compilation and unit tests on pushes, pull requests, and manual workflow dispatch. Standard GitHub-hosted runners for public repositories are free under GitHub's current Actions billing rules.

## Tests

```bash
python -m unittest discover -s tests -v
```

Tests cover highlight-window selection, subtitle generation, API key enforcement, safe error handling, source cleanup, and recovery of interrupted jobs. They do not download, process, or publish any real video.
