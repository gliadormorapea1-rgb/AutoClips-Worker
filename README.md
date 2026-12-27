# AutoClips Worker

A small, open-source worker that turns an **already-authorized local video file** into an Arabic-captioned vertical MP4 preview.

## Safety boundary

- This repository intentionally accepts a local file path only. It does not download from YouTube or accept remote URLs.
- Do not put source links, credentials, OAuth tokens, channel identifiers, private media, or personal data in this public repository or its issues.
- This worker creates a preview only. It does not upload or publish to YouTube.
- Publishing must remain in a separate private, authenticated component and must require explicit approval of the exact preview.
- Only process media you own or have permission to reuse.

## Requirements

- Python 3.11+
- FFmpeg and FFprobe
- Noto Arabic fonts (for example, `fonts-noto-core` on Debian/Ubuntu)
- Python dependencies from `requirements.txt`

## Run

Install system packages (Debian/Ubuntu):

```bash
sudo apt-get update
sudo apt-get install -y ffmpeg fonts-noto-core
```

Install Python packages:

```bash
python -m pip install -r requirements.txt
```

Create a preview from a local, authorized video:

```bash
python -m autoclips_worker.cli /absolute/path/to/authorized-video.mp4 --output-dir ./previews
```

The default maximum input duration is 15 minutes. The default speech model is Whisper `base`, which runs on CPU and may be slow. Set `AUTOCLIPS_WHISPER_MODEL` to another installed/downloadable faster-whisper model name if needed.

Output is an MP4 preview under the selected output directory. Review it manually before any further use.

## Tests

```bash
python -m unittest discover -s tests -v
```

Tests cover highlight-window selection and subtitle generation. They do not download, process, or publish any real video.
