"""Forward an already-downloaded local video from ytdlbot to AutoClips.

This module intentionally accepts local files only. The Telegram command that
invokes it must require an explicit rights-confirmation command.
"""
from __future__ import annotations

import mimetypes
import os
from pathlib import Path
from urllib.parse import urlsplit

import requests


def _is_youtube_host(host: str) -> bool:
    host = (host or "").lower().rstrip(".")
    return (
        host == "youtu.be"
        or host == "youtube.com"
        or host.endswith(".youtube.com")
        or host == "youtube-nocookie.com"
        or host.endswith(".youtube-nocookie.com")
        or host == "googlevideo.com"
        or host.endswith(".googlevideo.com")
    )


def submit_local_clip(path: str | Path, source_url: str) -> dict:
    """Upload one local, authorized source file to AutoClips and return its job."""
    parsed = urlsplit(source_url)
    if parsed.scheme not in {"http", "https"} or not parsed.hostname:
        raise ValueError("Only valid HTTP(S) source URLs are accepted.")
    if _is_youtube_host(parsed.hostname):
        raise ValueError("YouTube URLs are not accepted by this integration.")

    source = Path(path).expanduser().resolve()
    if not source.is_file():
        raise ValueError("Downloaded source file is missing.")
    if source.suffix.lower() not in {".mp4", ".mov", ".mkv", ".webm", ".m4v"}:
        raise ValueError("AutoClips accepts video files only.")

    base_url = os.environ.get("AUTOCLIPS_API_URL", "http://127.0.0.1:8000").rstrip("/")
    api_key = os.environ.get("AUTOCLIPS_API_KEY", "")
    if len(api_key) < 32:
        raise RuntimeError("AUTOCLIPS_API_KEY is missing or too short.")

    mime = mimetypes.guess_type(source.name)[0] or "application/octet-stream"
    form = {"rights_confirmed": "true"}
    notion_page_id = os.environ.get("AUTOCLIPS_NOTION_PAGE_ID", "").strip()
    if notion_page_id:
        form["notion_page_id"] = notion_page_id

    # Do not log the source URL, API key, or server response body on failure.
    with source.open("rb") as video:
        response = requests.post(
            f"{base_url}/api/v1/jobs",
            headers={"X-API-Key": api_key},
            files={"file": (source.name, video, mime)},
            data=form,
            timeout=(15, 1800),
        )
    if response.status_code != 202:
        raise RuntimeError(f"AutoClips rejected the upload (HTTP {response.status_code}).")
    try:
        result = response.json()
    except ValueError as exc:
        raise RuntimeError("AutoClips returned an invalid response.") from exc
    if not result.get("job_id"):
        raise RuntimeError("AutoClips did not return a job ID.")
    return result
