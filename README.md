# AutoClips Worker

A small worker that turns an **already-authorized video file** into an Arabic-captioned vertical MP4 preview and can optionally sync job state to a Notion request page.

## Safety boundary

- The worker accepts an uploaded file or a URL from an explicitly allowlisted public source host. URL downloads call the unmodified, pinned upstream ytdlbot `DownloadEngine` directly; its Telegram bot is not started. YouTube watch pages, youtu.be, and googlevideo hosts are rejected. The allowlist is configured with `AUTOCLIPS_ALLOWED_SOURCE_HOSTS`.
- Do not put source links, credentials, OAuth tokens, channel identifiers, private media, or personal data in this public repository or its issues.
- The worker can publish a finished preview through the official YouTube Data API, but only after checking the linked Notion page for rights confirmation, explicit approval, and a valid signed URL for that exact job preview.
- Publishing is never automatic: a user must press the publish control in the portal after reviewing the preview and setting `قرار النشر` to `موافقة صريحة` in Notion.
- Only process media you own or have permission to reuse.

## API service

After deployment, open `https://YOUR-HTTPS-HOST/portal` to use the private upload-and-preview page. Enter the API key for that session, then either paste an authorized source URL or select a video file. Optionally enter the Notion request page UUID. The key is held only in page memory and is not saved to browser storage. The portal requires the uploader to confirm that they own the video or have explicit reuse permission. It shows the YouTube publishing form only for a job linked to Notion; the publish API independently verifies the exact preview approval before upload.

The container runs an authenticated FastAPI service with a SQLite job ledger. Uploads are limited to 200 MB by default; URL downloads are limited to 1500 MB by default and only accept allowlisted HTTPS hosts; source videos are limited to 15 minutes and the target preview is 60 seconds.

Copy `.env.example` to `.env`, replace the placeholders locally, and keep `.env` out of Git. Generate independent secrets locally; never commit them:

```bash
export AUTOCLIPS_API_KEY="$(python -c 'import secrets; print(secrets.token_urlsafe(48))')"
export AUTOCLIPS_PREVIEW_SIGNING_KEY="$(python -c 'import secrets; print(secrets.token_urlsafe(48))')"
export AUTOCLIPS_PUBLIC_API_BASE_URL="https://YOUR-HTTPS-HOST"
mkdir -p data
podman build -t autoclips-worker .
podman run --rm -p 127.0.0.1:8000:8000 \
  -e AUTOCLIPS_API_KEY="$AUTOCLIPS_API_KEY" \
  -e AUTOCLIPS_PREVIEW_SIGNING_KEY="$AUTOCLIPS_PREVIEW_SIGNING_KEY" \
  -e AUTOCLIPS_PUBLIC_API_BASE_URL="$AUTOCLIPS_PUBLIC_API_BASE_URL" \
  -e AUTOCLIPS_DATA_DIR=/opt/autoclips/data \
  -v "$PWD/data:/opt/autoclips/data" \
  autoclips-worker
```

### URL ingestion through the unchanged ytdlbot engine

The portal includes a **رابط الفيديو** field. The backend calls the upstream project's Telegram-independent `DownloadEngine` from its original `src/download.py`; no files in the upstream ytdlbot repository are patched. The container build checks out the pinned upstream commit `a0867ad8a14163d581da9396cf6ab7d0a5e2d70d` into `/opt/ytdlbot` and installs only the runtime dependencies needed to import that engine. AutoClips then moves the downloaded file into its normal source queue and runs the existing Arabic-captioned vertical-clip pipeline.

Set `AUTOCLIPS_ALLOWED_SOURCE_HOSTS` to comma-separated source domains you are authorized to use (for example, `media.example.org,cdn.example.net`). The host and its resolved addresses are checked before the upstream engine is called. Keep this list limited to providers that permit downloading. YouTube watch pages and googlevideo delivery hosts are deliberately not accepted by this URL endpoint; use an authorized source file upload for those cases. The upstream ytdlbot repository remains unchanged.

URL submission endpoint: `POST /api/v1/jobs/from-url` with multipart fields `url`, `rights_confirmed=true`, and optional `notion_page_id`, plus the normal `X-API-Key` header. Jobs show `downloading` before entering the existing processing stage.

For Podman, the same image can be run without Docker:

```bash
podman build -t autoclips-worker .
podman run --rm -p 127.0.0.1:8000:8000 --env-file .env \
  -v "$PWD/data:/opt/autoclips/data:Z" autoclips-worker
```

### Optional Notion status synchronization

Create a Notion internal integration, share the AutoClips request database with it, and store its secret only as the server environment variable `NOTION_API_TOKEN`. Never put this token in GitHub source, a public repository, or a Notion text field. The integration needs permission to update pages in the request database.

When a file is uploaded, include the Notion request page ID as a multipart field:

```bash
curl -X POST "$AUTOCLIPS_PUBLIC_API_BASE_URL/api/v1/jobs" \
  -H "X-API-Key: $AUTOCLIPS_API_KEY" \
  -F "file=@authorized-video.mp4" \
  -F "notion_page_id=NOTION_PAGE_UUID" \\
  -F "rights_confirmed=true"
```

The upload portal requires an explicit rights confirmation before accepting any source file. When a Notion page ID is supplied, the worker also checks the confirmation in the upload form and sets the `تأكيد الحقوق` checkbox on that Notion page. This is an accountability step, not a legal verification of ownership or license.

The worker updates these exact Notion properties:
- `تأكيد الحقوق`: checked after the user explicitly confirms rights in the upload portal.
- `الحالة`: في الانتظار → قيد المعالجة → المعاينة جاهزة → موافق للنشر → تم النشر (or فشل).
- `قرار النشر`: reset to `لم تتم المراجعة` whenever a new preview is ready; must be set manually to `موافقة صريحة` before publishing.
- `رابط YouTube`: set after a successful upload.
- `رابط المعاينة`: a signed preview link, only when both the public HTTPS base URL and a signing key are configured.
- `ملاحظات / الخطأ`: a short job reference or safe error message.

Preview links are bearer links signed with HMAC-SHA256 and expire after 7 days by default. Change `AUTOCLIPS_PREVIEW_TOKEN_TTL_SECONDS` to adjust the lifetime. Anyone who receives a valid link can view that preview until it expires, so treat it as private. If signed preview access is not configured, the preview endpoint remains API-key protected and Notion will not receive a public preview URL.

The Notion sync is best-effort: a Notion API outage does not cancel video processing. Check the private server log if the Notion status does not update. The Notion integration must be explicitly shared with the target database; a ChatGPT Notion connection alone is not an API token for this worker.

### YouTube publishing (manual approval only)

Configure these server-side values on the worker host, never in Git:
- `YOUTUBE_OAUTH_CLIENT_ID` and `YOUTUBE_OAUTH_CLIENT_SECRET` from a Google OAuth **Web application** client.
- `YOUTUBE_OAUTH_REDIRECT_URI`: exactly `https://YOUR-HTTPS-HOST/api/v1/youtube/oauth/callback`; register this exact URI in Google Cloud.
- `YOUTUBE_CHANNEL_ID`: the destination channel ID. The worker verifies this before storing authorization and again before every upload.
- `AUTOCLIPS_TOKEN_ENCRYPTION_KEY`: generate a Fernet key with `python -c "from cryptography.fernet import Fernet; print(Fernet.generate_key().decode())"`. Keep this key private and back it up securely; losing it means the stored refresh token cannot be decrypted.

After the worker is deployed behind HTTPS and these values are configured, open `/portal`, enter the worker API key, and press **ربط حساب Google / YouTube**. Google handles sign-in and consent; the worker receives the callback, validates a one-time state value, checks that the authorized account owns the configured destination channel, and stores only an encrypted refresh token in its persistent SQLite database. The browser never receives the refresh token. The authorization requests `youtube.upload` and `youtube.readonly` so the worker can upload and verify the channel identity. Do not send Google passwords or verification codes to anyone.

The OAuth callback must be reachable over HTTPS (except local development on localhost). If Google does not return an offline refresh token or the channel identity does not match, the connection fails closed. Google says refresh tokens issued while an external OAuth app is in Testing expire after 7 days for these non-basic scopes; unattended use therefore requires an appropriate production publishing state and any verification Google requires. [Google web-server OAuth flow](https://developers.google.com/identity/protocols/oauth2/web-server) · [Google token-expiration rules](https://developers.google.com/identity/protocols/oauth2).

The refresh token must be authorized for both `https://www.googleapis.com/auth/youtube.upload` and `https://www.googleapis.com/auth/youtube.readonly`. The worker checks `channels.list(mine=true)` and refuses to upload if the authenticated account does not own the configured destination channel. Google OAuth credentials and tokens must remain private; the user authorizes through Google's OAuth consent screen, not by sharing a Google password. Important: Google states that refresh tokens issued while an external OAuth app is in Testing expire after 7 days for these non-basic scopes. For unattended use, the OAuth app must be moved to an appropriate production state; an unverified external app may show warnings and is subject to user limits, while verification requirements depend on the requested scopes. If the token expires or is revoked, uploads fail closed until the user reauthorizes. [Google token-expiration rules](https://developers.google.com/identity/protocols/oauth2).

Publishing requires all of the following:
1. The job is linked to a Notion request page.
2. `تأكيد الحقوق` is checked.
3. `قرار النشر` is manually set to `موافقة صريحة` after the exact preview is reviewed.
4. The Notion `رابط المعاينة` contains a valid signed token for this exact job.
5. The user presses the publish button in the portal and supplies a title (up to 100 characters), description, and optional tags.
6. The worker re-checks approval immediately before uploading, verifies the destination channel, and then uploads publicly.

The portal keeps the API key only in page memory for the current tab. Do not share the tab or the signed preview link. If a new preview is generated, the approval decision is reset. If the server restarts while a YouTube upload is in progress, the job is marked failed and is not automatically retried, because the upload may already have reached YouTube; check the destination channel before any retry to avoid duplicates.

The YouTube upload uses the official `videos.insert` API. Google's current documentation lists a separate default bucket of 100 video uploads per day and 1 quota unit per upload; this is API quota, not a paid video-processing credit. [Quota details](https://developers.google.com/youtube/data/determine_quota_cost) · [OAuth scopes](https://developers.google.com/youtube/data/guides/authentication) · [Upload API](https://developers.google.com/youtube/data/reference/rest/v3/videos/insert).

The publishing code is implemented but not connected to real OAuth credentials or tested against the user's channel yet. No video has been uploaded by this worker.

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

This repository is not a deployed cloud service. It does not fetch source videos from YouTube. The user must upload an authorized source file through the portal. Notion sync and the approval-gated YouTube publisher are implemented but require server-side Notion and Google OAuth secrets. Notion database rows do not automatically transfer large video files to the worker. A durable queue, persistent hosting, OAuth setup, and an end-to-end live test remain outstanding.

## Continuous integration

The public repository runs Python compilation and unit tests on pushes, pull requests, and manual workflow dispatch. Standard GitHub-hosted runners for public repositories are free under GitHub's current Actions billing rules.

## Tests

```bash
python -m unittest discover -s tests -v
```

Tests cover highlight-window selection, subtitle generation, API key enforcement, explicit rights confirmation, safe error handling, source cleanup, interrupted-job recovery (including safe handling of interrupted YouTube uploads), Notion page ID validation, signed preview tokens, the exact-preview approval gate, OAuth state rejection, offline-consent URL generation, and encrypted refresh-token storage. They do not connect to a real Google account, download, process, or publish any real video.


## GitHub Pages control dashboard

A public, static Arabic project dashboard is available in `site/index.html`. It contains links to the repository, Actions history, and the Notion request queue. It does not accept video uploads, store credentials, run Python, or process media.

The deployment workflow is `.github/workflows/pages.yml`. To activate it once, open **Settings → Pages** in this repository and set **Build and deployment → Source** to **GitHub Actions**. Then open the Actions tab and run **Deploy AutoClips control page** (or push a change under `site/`). The workflow uses standard GitHub-hosted runners in this public repository. The site URL will be `https://gliadormorapea1-rgb.github.io/AutoClips-Worker/` after GitHub reports a successful deployment.

**Important:** GitHub Pages is only the static dashboard. The video worker, private upload endpoint, persistent media storage, Notion API integration secrets, and YouTube OAuth callback are not hosted by Pages. No automatic video processing or daily publishing is active. Do not put video files, private download links, OAuth credentials, API keys, or Notion tokens in this public repository.


## Manual one-off processing through GitHub Actions

The public repository now includes a **manual, one-video-at-a-time** workflow named **Process one authorized video (manual)**. It uses a standard GitHub-hosted runner to download one public direct HTTPS video file, run the existing FFmpeg/Whisper processor, and attach the MP4 preview as a short-lived workflow artifact.

Important limitations and privacy rules:

- This is an on-demand processing run, not an always-on API, queue, or daily scheduler.
- The source must be a direct HTTPS file URL whose path ends in `.mp4`, `.mov`, `.mkv`, `.webm`, or `.m4v`. YouTube watch URLs are rejected; the workflow does not use yt-dlp or bypass YouTube access controls.
- The downloader rejects redirects, URL query strings, signed links, embedded credentials, non-public IP addresses, and files larger than 200 MB. Use a direct public link without a token or query string.
- **This repository is public.** Workflow input values, run logs, and generated artifacts may be visible to anyone who can read the repository. Only use media that is already public and non-sensitive. Never submit private, confidential, or tokenized media links.
- The preview artifact is retained for one day. Download it from the completed workflow run's Artifacts section.
- This workflow does not update Notion, does not connect Google OAuth, and does not publish to YouTube. Publishing remains a separate approval-gated operation that requires the private API service.
- A public Actions runner is suitable only for temporary processing. It does not provide persistent storage, a durable queue, or a permanent HTTPS API.

To run it: open **Actions** → **Process one authorized video (manual)** → **Run workflow**, enter the direct public video-file URL, and start the run. Review the workflow input and artifact visibility warning before proceeding.
