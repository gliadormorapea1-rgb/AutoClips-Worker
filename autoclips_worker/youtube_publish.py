import os
import sqlite3
from pathlib import Path

from google.oauth2.credentials import Credentials
from googleapiclient.discovery import build
from googleapiclient.http import MediaFileUpload
from google.auth.transport.requests import Request

from .oauth_security import decrypt_refresh_token

UPLOAD_SCOPE = "https://www.googleapis.com/auth/youtube.upload"
CHANNEL_READ_SCOPE = "https://www.googleapis.com/auth/youtube.readonly"


def get_refresh_token() -> str:
    # Prefer the encrypted token obtained through the OAuth callback.
    data_dir = Path(os.getenv("AUTOCLIPS_DATA_DIR", "./data")).expanduser().resolve()
    database = data_dir / "jobs.sqlite3"
    expected_channel = os.getenv("YOUTUBE_CHANNEL_ID", "").strip()
    if database.is_file():
        try:
            with sqlite3.connect(database, timeout=5) as connection:
                row = connection.execute(
                    "SELECT encrypted_refresh_token, channel_id FROM oauth_credentials WHERE provider='youtube'"
                ).fetchone()
            if row and row[1] == expected_channel:
                return decrypt_refresh_token(row[0])
        except (sqlite3.Error, RuntimeError):
            pass
    # Backward-compatible fallback for existing private deployments.
    return os.getenv("YOUTUBE_OAUTH_REFRESH_TOKEN", "").strip()


def is_configured() -> bool:
    required = (
        "YOUTUBE_OAUTH_CLIENT_ID",
        "YOUTUBE_OAUTH_CLIENT_SECRET",
        "YOUTUBE_CHANNEL_ID",
    )
    return all(os.getenv(name, "").strip() for name in required) and bool(get_refresh_token())


def publish_video(
    video_path: Path,
    *,
    title: str,
    description: str,
    tags: list[str] | None = None,
) -> str:
    """Publish a video only after the caller has independently verified approval."""
    if not is_configured():
        raise RuntimeError("YouTube OAuth is not configured.")

    video_path = video_path.expanduser().resolve()
    if not video_path.is_file() or video_path.suffix.lower() != ".mp4":
        raise ValueError("A finished MP4 preview file is required.")
    if not title.strip() or len(title) > 100:
        raise ValueError("YouTube title must contain 1 to 100 characters.")
    if len(description) > 5000:
        raise ValueError("YouTube description must not exceed 5000 characters.")

    credentials = Credentials(
        token=None,
        refresh_token=get_refresh_token(),
        token_uri="https://oauth2.googleapis.com/token",
        client_id=os.environ["YOUTUBE_OAUTH_CLIENT_ID"].strip(),
        client_secret=os.environ["YOUTUBE_OAUTH_CLIENT_SECRET"].strip(),
        scopes=[UPLOAD_SCOPE, CHANNEL_READ_SCOPE],
    )
    credentials.refresh(Request())

    youtube = build(
        "youtube",
        "v3",
        credentials=credentials,
        cache_discovery=False,
    )

    expected_channel = os.environ["YOUTUBE_CHANNEL_ID"].strip()
    channel_response = youtube.channels().list(part="id", mine=True).execute()
    channel_ids = {
        item.get("id") for item in channel_response.get("items", [])
    }
    if expected_channel not in channel_ids:
        raise RuntimeError(
            "The authenticated Google account does not match the configured destination channel."
        )

    clean_tags = []
    for tag in tags or []:
        value = tag.strip()
        if value and value not in clean_tags:
            clean_tags.append(value[:100])

    body = {
        "snippet": {
            "title": title.strip(),
            "description": description.strip(),
            "categoryId": "27",
            "tags": clean_tags[:30],
        },
        "status": {
            "privacyStatus": "public",
        },
    }
    media = MediaFileUpload(
        str(video_path),
        mimetype="video/mp4",
        chunksize=8 * 1024 * 1024,
        resumable=True,
    )
    request = youtube.videos().insert(
        part="snippet,status",
        body=body,
        media_body=media,
    )

    response = None
    while response is None:
        _progress, response = request.next_chunk()

    video_id = response.get("id") if response else None
    if not video_id:
        raise RuntimeError("YouTube did not return a video ID after upload.")
    return video_id
