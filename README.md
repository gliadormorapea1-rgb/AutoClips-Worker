# AutoClips Worker

A small worker that turns an **already-authorized video file** into an Arabic-captioned vertical MP4 preview and can optionally sync job state to a Notion request page.

## Safety boundary

- The worker accepts an uploaded file or a local file path. It never downloads a YouTube page or fetches arbitrary remote URLs.
- Do not put source links, credentials, OAuth tokens, channel identifiers, private media, or personal data in this public repository or its issues.
- This component creates previews only. It does not upload or publish to YouTube.
- Publishing must remain in a separate private, authenticated component and must require explicit approval of the exact preview.
- Only process media you own or have permission to reuse.

## API service

After deployment, open `https://YOUR-HTTPS-HOST/portal` to use the private upload-and-preview page. Enter the API key for that session, select an authorized video file, and optionally enter the Notion request page UUID. The key is held only in page memory and is not saved to browser storage. The portal requires the uploader to confirm that they own the video or have explicit reuse permission. The portal does not publish to YouTube.

The container runs an authenticated FastAPI service with a SQLite job ledger. Uploads are limited to 200 MB by default; source videos are limited to 15 minutes and the target preview is 60 seconds.

Copy `.env.example` to `.env`, replace the placeholders locally, and keep `.env` out of Git. Generate independent secrets locally; never commit them:

```bash
export AUTOCLIPS_API_KEY="$(python -c 'import secrets; print(secrets.token_urlsafe(48))')"
export AUTOCLIPS_PREVIEW_SIGNING_KEY="$(python -c 'import secrets; print(secrets.token_urlsafe(48))')"
export AUTOCLIPS_PUBLIC_API_BASE_URL="https://YOUR-HTTPS-HOST"
mkdir -p data
docker build -t autoclips-worker .
docker run --rm -p 8000:8000 \
  -e AUTOCLIPS_API_KEY="$AUTOCLIPS_API_KEY" \
  -e AUTOCLIPS_PREVIEW_SIGNING_KEY="$AUTOCLIPS_PREVIEW_SIGNING_KEY" \
  -e AUTOCLIPS_PUBLIC_API_BASE_URL="$AUTOCLIPS_PUBLIC_API_BASE_URL" \
  -e AUTOCLIPS_DATA_DIR=/opt/autoclips/data \
  -v "$PWD/data:/opt/autoclips/data" \
  autoclips-worker
```

### Optional Notion status synchronization

Create a Notion internal integration, share the AutoClips request database with it, and store its secret only as the server environment variable `NOTION_API_TOKEN`. Never put this token in GitHub source, a public repository, or a Notion text field. The integration needs permission to update pages in the request database.

When a file is uploaded, include the Notion request page ID as a multipart field:

```bash
curl -X POST "$AUTOCLIPS_PUBLIC_API_BASE_URL/api/v1/jobs" \
  -H "X-API-Key: $AUTOCLIPS_API_KEY" \
  -F "file=@authorized-video.mp4" \
  -F "notion_page_id=NOTION_PAGE_UUID"
```

The upload portal requires an explicit rights confirmation before accepting any source file. When a Notion page ID is supplied, the worker also checks the confirmation in the upload form and sets the `تأكيد الحقوق` checkbox on that Notion page. This is an accountability step, not a legal verification of ownership or license.

The worker updates these exact Notion properties:
- `تأكيد الحقوق`: checked after the user explicitly confirms rights in the upload portal.
- `الحالة`: في الانتظار → قيد المعالجة → المعاينة جاهزة (or فشل).
- `رابط المعاينة`: a signed preview link, only when both the public HTTPS base URL and a signing key are configured.
- `ملاحظات / الخطأ`: a short job reference or safe error message.

Preview links are bearer links signed with HMAC-SHA256 and expire after 7 days by default. Change `AUTOCLIPS_PREVIEW_TOKEN_TTL_SECONDS` to adjust the lifetime. Anyone who receives a valid link can view that preview until it expires, so treat it as private. If signed preview access is not configured, the preview endpoint remains API-key protected and Notion will not receive a public preview URL.

The Notion sync is best-effort: a Notion API outage does not cancel video processing. Check the private server log if the Notion status does not update. The Notion integration must be explicitly shared with the target database; a ChatGPT Notion connection alone is not an API token for this worker.

### Upload and inspect jobs

You can upload through the `/portal` page above or through the API directly. Upload an authorized source file:

```bash
curl -X POST "$AUTOCLIPS_PUBLIC_API_BASE_URL/api/v1/jobs" \
  -H "X-API-Key: $AUTOCLIPS_API_KEY" \
  -F "file=@authorized-video.mp4"
```

The response includes a `job_id` and `status_url`. Poll the status endpoint:

```bash
curl "$AUTOCLIPS_PUBLIC_API_BASE_URL/api/v1/jobs/JOB_ID" \
  -H "X-API-Key: $AUTOCLIPS_API_KEY"
```

When the status is `preview_ready`, use the signed `preview_url` when configured. Otherwise, fetch the preview endpoint with the API key:

```bash
curl "$AUTOCLIPS_PUBLIC_API_BASE_URL/api/v1/jobs/JOB_ID/preview" \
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

This repository is a processing component, not a deployed cloud service. It does not fetch source videos from YouTube or publish to YouTube. The Notion sync is optional and only runs after a client uploads a video file and supplies the corresponding Notion page ID. A Notion database automation or a separate authenticated client is still needed to initiate uploads from the Notion queue. YouTube OAuth publishing, manual approval enforcement, a durable queue, and hosting remain separate tasks.

## Continuous integration

The public repository runs Python compilation and unit tests on pushes, pull requests, and manual workflow dispatch. Standard GitHub-hosted runners for public repositories are free under GitHub's current Actions billing rules.

## Tests

```bash
python -m unittest discover -s tests -v
```

Tests cover highlight-window selection, subtitle generation, API key enforcement, explicit rights confirmation, safe error handling, source cleanup, interrupted-job recovery, Notion page ID validation, and signed preview tokens. They do not download, process, or publish any real video.
