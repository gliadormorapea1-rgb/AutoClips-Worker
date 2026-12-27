# ytdlbot → AutoClips bridge

This integration adds a separate Telegram command that sends one already-downloaded
video file from ytdlbot to the existing AutoClips Worker API. Existing ytdlbot
download-to-Telegram commands remain unchanged.

## Scope

- The new command is `/clip-confirm URL`.
- Sending that command is the explicit assertion that the sender owns the source
  or has permission to download and reuse it.
- The bridge uploads the downloaded local file to `POST /api/v1/jobs`, using
  `X-API-Key` and `rights_confirmed=true`.
- It does not upload to YouTube. The existing Notion approval and manual publishing
  controls remain separate.
- YouTube watch links, youtu.be links, googlevideo URLs, and YouTube embed hosts
  are rejected by this integration. This is deliberate; a creator's permission
  does not itself change YouTube's platform download terms.
- The AutoClips API's existing source-duration and upload-size safeguards remain
  active. There is no hard-coded daily task counter added by this bridge.

## Install into an existing checkout

Copy this integration folder into the ytdlbot checkout, or download these two
files from this repository into a local folder. Then run:

```bash
python integrations/ytdlbot/install_autoclips_integration.py ~/ytdlbot
```

The installer checks the expected source layout, creates one backup per changed
file (`*.autoclips-backup`), and refuses unexpected source versions. Do not run it
against a different ytdlbot fork without reviewing the source changes.

## Configure

Add these values to the ytdlbot `.env` file (never commit it):

```dotenv
AUTOCLIPS_API_URL=http://host.containers.internal:8000
AUTOCLIPS_API_KEY=REPLACE_WITH_A_RANDOM_SECRET_AT_LEAST_32_CHARACTERS
```

Generate the key locally, for example:

```bash
python -c 'import secrets; print(secrets.token_urlsafe(48))'
```

The AutoClips service must be running on the host and listening on
`127.0.0.1:8000`. The ytdlbot worker container can reach that host endpoint through
Podman's `host.containers.internal` name. Keep the key private and do not paste it
into chat, GitHub, or Notion.

## Start with Podman

In the AutoClips-Worker checkout, create a local `.env` from `.env.example`,
set independent API and preview-signing secrets, and keep the public base URL
blank for local-only use. Then:

```bash
podman-compose up -d --build
podman-compose ps
```

In the ytdlbot checkout, start only the required services (not Flower):

```bash
podman-compose up -d --build redis ytdl worker
```

Run both projects on the same host. AutoClips is exposed only on localhost; it is
not a public internet endpoint. A laptop-based setup works only while the laptop
and services are running.

## Test

Use a direct HTTPS video-file URL from a source whose terms explicitly allow
downloading and reuse. In a private chat, send:

```
/clip-confirm https://example.org/path/authorized-video.mp4
```

The bot should report an AutoClips job ID. Open
`http://127.0.0.1:8000/portal` to inspect the job and review the preview.

This repository does not include credentials or claim that a live Telegram,
download, or end-to-end test has already succeeded. The installer must be run
on the machine that contains the local ytdlbot checkout.
