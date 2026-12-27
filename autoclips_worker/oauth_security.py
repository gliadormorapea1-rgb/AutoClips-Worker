import os

from cryptography.fernet import Fernet, InvalidToken
from google_auth_oauthlib.flow import Flow
from googleapiclient.discovery import build

UPLOAD_SCOPE = "https://www.googleapis.com/auth/youtube.upload"
CHANNEL_READ_SCOPE = "https://www.googleapis.com/auth/youtube.readonly"
YOUTUBE_SCOPES = [UPLOAD_SCOPE, CHANNEL_READ_SCOPE]


def oauth_client_configured() -> bool:
    return all(os.getenv(name, "").strip() for name in (
        "YOUTUBE_OAUTH_CLIENT_ID",
        "YOUTUBE_OAUTH_CLIENT_SECRET",
        "YOUTUBE_OAUTH_REDIRECT_URI",
        "YOUTUBE_CHANNEL_ID",
        "AUTOCLIPS_TOKEN_ENCRYPTION_KEY",
    ))


def build_oauth_flow(redirect_uri: str, state: str | None = None) -> Flow:
    client_id = os.getenv("YOUTUBE_OAUTH_CLIENT_ID", "").strip()
    client_secret = os.getenv("YOUTUBE_OAUTH_CLIENT_SECRET", "").strip()
    if not client_id or not client_secret:
        raise RuntimeError("Google OAuth client credentials are not configured.")
    client_config = {
        "web": {
            "client_id": client_id,
            "client_secret": client_secret,
            "auth_uri": "https://accounts.google.com/o/oauth2/auth",
            "token_uri": "https://oauth2.googleapis.com/token",
            "redirect_uris": [redirect_uri],
        }
    }
    return Flow.from_client_config(
        client_config,
        scopes=YOUTUBE_SCOPES,
        state=state,
        redirect_uri=redirect_uri,
    )


def encrypt_refresh_token(refresh_token: str) -> str:
    key = os.getenv("AUTOCLIPS_TOKEN_ENCRYPTION_KEY", "").strip()
    if not key:
        raise RuntimeError("YouTube token encryption key is not configured.")
    try:
        cipher = Fernet(key.encode("ascii"))
    except (ValueError, UnicodeEncodeError):
        raise RuntimeError("YouTube token encryption key is invalid.") from None
    return cipher.encrypt(refresh_token.encode("utf-8")).decode("ascii")


def decrypt_refresh_token(encrypted_token: str) -> str:
    key = os.getenv("AUTOCLIPS_TOKEN_ENCRYPTION_KEY", "").strip()
    if not key:
        raise RuntimeError("YouTube token encryption key is not configured.")
    try:
        cipher = Fernet(key.encode("ascii"))
        return cipher.decrypt(encrypted_token.encode("ascii")).decode("utf-8")
    except (ValueError, UnicodeEncodeError, InvalidToken):
        raise RuntimeError("Stored YouTube authorization cannot be decrypted. Reconnect the channel.") from None


def verify_destination_channel(credentials, expected_channel_id: str) -> None:
    youtube = build("youtube", "v3", credentials=credentials, cache_discovery=False)
    response = youtube.channels().list(part="id", mine=True).execute()
    channel_ids = {item.get("id") for item in response.get("items", [])}
    if expected_channel_id not in channel_ids:
        raise RuntimeError("The authorized Google account does not own the configured destination channel.")
