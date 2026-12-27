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

## One-command local startup

After this repository is pulled into `~/AutoClips-Worker`, and the Telegram
credentials are already configured in `~/ytdlbot/.env`, run:

```bash
bash scripts/start-local.sh
```

The script creates private local API/signing/Redis secrets when needed, sets
file permissions to 600, applies the source-checked ytdlbot patch with backups,
creates the shared Podman network, builds AutoClips, and starts only Redis, the
Telegram bot, and its worker (not Flower). It does not print secret values.

If ytdlbot is stored elsewhere, set `YTDLBOT_ROOT=/path/to/ytdlbot` before
running the script.

## Manual install alternative

The installer checks the expected source layout, creates one backup per changed
file (`*.autoclips-backup`), and refuses unexpected source versions:

```bash
python integrations/ytdlbot/install_autoclips_integration.py ~/ytdlbot
```

## Test

Use a direct HTTPS video-file URL from a source whose terms explicitly allow
downloading and reuse. In a private chat, send:

```
/clip-confirm https://example.org/path/authorized-video.mp4
```

The bot should report an AutoClips job ID. Open
`http://127.0.0.1:8000/portal` to inspect the job and review the preview.

AutoClips is reachable from ytdlbot over the private shared Podman network at
`http://autoclips:8000`; the portal is published only on host localhost. A
laptop-based setup works only while the laptop and services are running.

This repository does not include credentials or claim that a live Telegram,
download, processing, or end-to-end test has already succeeded. The local startup
script must run on the machine that contains the ytdlbot checkout.
