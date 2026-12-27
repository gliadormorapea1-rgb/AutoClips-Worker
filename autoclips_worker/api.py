import asyncio
import hashlib
import hmac
import logging
import os
import secrets
import sqlite3
import time
import uuid
from pathlib import Path
from urllib.parse import urlencode

from fastapi import BackgroundTasks, Depends, FastAPI, File, Form, Header, HTTPException, UploadFile
from fastapi.responses import FileResponse, RedirectResponse

from .notion_sync import (
    get_notion_publish_approval,
    normalize_page_id,
    update_notion_page,
)
from .processor import create_vertical_clip
from .downloader_adapter import DownloadSourceError, download_video, validate_source_url
from .youtube_publish import is_configured as youtube_is_configured
from .youtube_publish import publish_video
from .oauth_security import (
    YOUTUBE_SCOPES,
    build_oauth_flow,
    encrypt_refresh_token,
    oauth_client_configured,
    verify_destination_channel,
)

logger = logging.getLogger("autoclips.worker")

BASE_DIR = Path(os.getenv("AUTOCLIPS_DATA_DIR", "./data")).expanduser().resolve()
SOURCE_DIR = BASE_DIR / "sources"
OUTPUT_DIR = BASE_DIR / "previews"
DB_PATH = BASE_DIR / "jobs.sqlite3"
API_KEY = os.getenv("AUTOCLIPS_API_KEY", "").strip()
PREVIEW_SIGNING_KEY = os.getenv("AUTOCLIPS_PREVIEW_SIGNING_KEY", "").strip()
PUBLIC_API_BASE_URL = os.getenv("AUTOCLIPS_PUBLIC_API_BASE_URL", "").strip().rstrip("/")
PREVIEW_TOKEN_TTL_SECONDS = int(os.getenv("AUTOCLIPS_PREVIEW_TOKEN_TTL_SECONDS", "604800"))
MAX_UPLOAD_MB = int(os.getenv("AUTOCLIPS_MAX_UPLOAD_MB", "200"))
MAX_DOWNLOAD_MB = int(os.getenv("AUTOCLIPS_MAX_DOWNLOAD_MB", "1500"))
MAX_SOURCE_SECONDS = float(os.getenv("AUTOCLIPS_MAX_SOURCE_SECONDS", "900"))
TARGET_SECONDS = float(os.getenv("AUTOCLIPS_TARGET_SECONDS", "60"))
ALLOWED_SUFFIXES = {".mp4", ".mov", ".mkv", ".webm", ".m4v"}

for directory in (SOURCE_DIR, OUTPUT_DIR):
    directory.mkdir(parents=True, exist_ok=True)


def connect() -> sqlite3.Connection:
    connection = sqlite3.connect(DB_PATH, timeout=30)
    connection.row_factory = sqlite3.Row
    connection.execute("PRAGMA busy_timeout = 30000")
    connection.execute("PRAGMA journal_mode = WAL")
    return connection


def init_db() -> None:
    with connect() as connection:
        connection.execute(
            """
            CREATE TABLE IF NOT EXISTS jobs (
                id TEXT PRIMARY KEY,
                status TEXT NOT NULL,
                source_name TEXT NOT NULL,
                clip_name TEXT,
                error TEXT,
                created_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP,
                updated_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP
            )
            """
        )
        columns = {
            row["name"] for row in connection.execute("PRAGMA table_info(jobs)")
        }
        if "notion_page_id" not in columns:
            connection.execute("ALTER TABLE jobs ADD COLUMN notion_page_id TEXT")
        if "youtube_video_id" not in columns:
            connection.execute("ALTER TABLE jobs ADD COLUMN youtube_video_id TEXT")
        connection.execute(
            """
            CREATE TABLE IF NOT EXISTS youtube_oauth_states (
                state_hash TEXT PRIMARY KEY,
                expires_at INTEGER NOT NULL
            )
            """
        )
        connection.execute(
            """
            CREATE TABLE IF NOT EXISTS oauth_credentials (
                provider TEXT PRIMARY KEY,
                encrypted_refresh_token TEXT NOT NULL,
                channel_id TEXT NOT NULL,
                updated_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP
            )
            """
        )


init_db()
app = FastAPI(title="AutoClips Worker API", version="1.4.0")


async def require_api_key(x_api_key: str = Header(default="")) -> None:
    if len(API_KEY) < 32 or not secrets.compare_digest(x_api_key, API_KEY):
        raise HTTPException(status_code=401, detail="Invalid or missing X-API-Key")


def require_rights_confirmation(confirmed: bool) -> None:
    if not confirmed:
        raise HTTPException(
            status_code=400,
            detail="Confirm that you own this video or have explicit permission to reuse it.",
        )


def validate_upload_name(filename: str | None) -> str:
    suffix = Path(filename or "").suffix.lower()
    if suffix not in ALLOWED_SUFFIXES:
        raise HTTPException(
            status_code=400,
            detail="Upload a supported video file: mp4, mov, mkv, webm, or m4v.",
        )
    return suffix


def create_preview_token(job_id: str, expires_at: int) -> str:
    if len(PREVIEW_SIGNING_KEY) < 32:
        raise RuntimeError("Preview signing is not configured.")
    payload = f"{job_id}.{expires_at}"
    signature = hmac.new(
        PREVIEW_SIGNING_KEY.encode("utf-8"), payload.encode("utf-8"), hashlib.sha256
    ).hexdigest()
    return f"{expires_at}.{signature}"


def verify_preview_token(job_id: str, token: str | None) -> bool:
    if len(PREVIEW_SIGNING_KEY) < 32 or not token:
        return False
    try:
        expiry_text, supplied_signature = token.split(".", 1)
        expires_at = int(expiry_text)
    except (ValueError, TypeError):
        return False
    if expires_at < int(time.time()) or expires_at > int(time.time()) + PREVIEW_TOKEN_TTL_SECONDS + 60:
        return False
    expected = create_preview_token(job_id, expires_at).split(".", 1)[1]
    return secrets.compare_digest(supplied_signature, expected)


def make_preview_url(job_id: str) -> str | None:
    if not PUBLIC_API_BASE_URL or len(PREVIEW_SIGNING_KEY) < 32:
        return None
    expires_at = int(time.time()) + PREVIEW_TOKEN_TTL_SECONDS
    token = create_preview_token(job_id, expires_at)
    return f"{PUBLIC_API_BASE_URL}/api/v1/jobs/{job_id}/preview?{urlencode({'token': token})}"


async def save_upload(upload: UploadFile, destination: Path) -> int:
    total = 0
    limit = MAX_UPLOAD_MB * 1024 * 1024
    try:
        with destination.open("xb") as output:
            while chunk := await upload.read(1024 * 1024):
                total += len(chunk)
                if total > limit:
                    raise HTTPException(
                        status_code=413,
                        detail=f"Video exceeds the {MAX_UPLOAD_MB} MB upload limit.",
                    )
                output.write(chunk)
    except Exception:
        destination.unlink(missing_ok=True)
        raise
    finally:
        await upload.close()

    if total == 0:
        destination.unlink(missing_ok=True)
        raise HTTPException(status_code=400, detail="The uploaded video is empty.")
    return total


def sync_notion_safely(
    page_id: str | None,
    status: str,
    *,
    preview_url: str | None = None,
    note: str | None = None,
    rights_confirmed: bool = False,
    reset_publish_decision: bool = False,
    youtube_url: str | None = None,
) -> None:
    if not page_id:
        return
    try:
        update_notion_page(
            page_id, status, preview_url=preview_url, note=note,
            rights_confirmed=rights_confirmed,
            reset_publish_decision=reset_publish_decision,
            youtube_url=youtube_url,
        )
    except Exception:
        logger.exception("Notion synchronization failed for page %s", page_id)


def update_job(
    job_id: str,
    status: str,
    clip_name: str | None = None,
    error: str | None = None,
    youtube_video_id: str | None = None,
) -> None:
    with connect() as connection:
        connection.execute(
            """
            UPDATE jobs
            SET status=?, clip_name=COALESCE(?, clip_name),
                youtube_video_id=COALESCE(?, youtube_video_id),
                error=?, updated_at=CURRENT_TIMESTAMP
            WHERE id=?
            """,
            (status, clip_name, youtube_video_id, error, job_id),
        )
        row = connection.execute(
            "SELECT notion_page_id FROM jobs WHERE id=?", (job_id,)
        ).fetchone()

    if row and row["notion_page_id"]:
        notion_status = {
            "queued": "في الانتظار",
            "downloading": "جارٍ تنزيل المصدر", 
            "processing": "قيد المعالجة",
            "preview_ready": "المعاينة جاهزة",
            "publishing": "موافق للنشر",
            "published": "تم النشر",
            "failed": "فشل",
        }.get(status)
        if notion_status:
            preview_url = make_preview_url(job_id) if status == "preview_ready" else None
            note = error
            if status == "preview_ready" and not preview_url:
                note = "اكتملت المعاينة، لكن رابط المشاهدة الآمن غير مفعّل. اضبط AUTOCLIPS_PUBLIC_API_BASE_URL وAUTOCLIPS_PREVIEW_SIGNING_KEY."
            youtube_url = (
                f"https://www.youtube.com/watch?v={youtube_video_id}"
                if status == "published" and youtube_video_id else None
            )
            sync_notion_safely(
                row["notion_page_id"], notion_status,
                preview_url=preview_url, note=note,
                reset_publish_decision=(status == "preview_ready"),
                youtube_url=youtube_url,
            )


def process_job(job_id: str, source_path: Path) -> None:
    update_job(job_id, "processing")
    try:
        clip = create_vertical_clip(
            source_path,
            OUTPUT_DIR,
            target_seconds=TARGET_SECONDS,
            max_source_seconds=MAX_SOURCE_SECONDS,
        )
        update_job(job_id, "preview_ready", clip_name=clip.name)
    except Exception:
        logger.exception("Processing failed for job %s", job_id)
        update_job(
            job_id,
            "failed",
            error="Processing failed. Check the private server log using the job ID.",
        )
    finally:
        source_path.unlink(missing_ok=True)


def process_url_job(job_id: str, url: str) -> None:
    """Download with the unmodified upstream engine, then use the normal clip pipeline."""
    update_job(job_id, "downloading")
    source_path = None
    try:
        source_path = download_video(url, SOURCE_DIR, job_id, max_mb=MAX_DOWNLOAD_MB)
        with connect() as connection:
            connection.execute(
                "UPDATE jobs SET source_name=?, updated_at=CURRENT_TIMESTAMP WHERE id=?",
                (source_path.name, job_id),
            )
        process_job(job_id, source_path)
    except Exception as exc:
        logger.exception("URL download failed for job %s", job_id)
        if source_path:
            source_path.unlink(missing_ok=True)
        update_job(job_id, "failed", error=str(exc)[:350] or "Source download failed.")


def recover_interrupted_jobs() -> list[tuple[str, Path]]:
    """Requeue unfinished jobs after restart when their source files still exist."""
    recovered: list[tuple[str, Path]] = []
    interrupted_pages: list[str] = []
    with connect() as connection:
        interrupted_publishing = connection.execute(
            "SELECT id, notion_page_id FROM jobs WHERE status='publishing'"
        ).fetchall()
        for row in interrupted_publishing:
            connection.execute(
                """
                UPDATE jobs
                SET status='failed',
                    error='Publishing was interrupted. Check the destination YouTube channel before attempting another upload.',
                    updated_at=CURRENT_TIMESTAMP
                WHERE id=?
                """,
                (row["id"],),
            )
            if row["notion_page_id"]:
                interrupted_pages.append(row["notion_page_id"])

        rows = connection.execute(
            "SELECT id, source_name FROM jobs WHERE status IN ('queued', 'processing')"
        ).fetchall()

        for row in rows:
            source_name = Path(row["source_name"]).name
            source_path = (SOURCE_DIR / source_name).resolve()
            if source_path.parent != SOURCE_DIR.resolve() or not source_path.is_file():
                connection.execute(
                    """
                    UPDATE jobs
                    SET status='failed',
                        error='Source file is missing after server restart.',
                        updated_at=CURRENT_TIMESTAMP
                    WHERE id=?
                    """,
                    (row["id"],),
                )
                continue

            connection.execute(
                """
                UPDATE jobs
                SET status='queued', error=NULL, updated_at=CURRENT_TIMESTAMP
                WHERE id=?
                """,
                (row["id"],),
            )
            recovered.append((row["id"], source_path))

    for page_id in interrupted_pages:
        sync_notion_safely(
            page_id, "فشل",
            note="توقف رفع YouTube أثناء إعادة تشغيل الخادم. افحص القناة المستهدفة قبل إعادة المحاولة لتجنب نشر نسخة مكررة.",
        )
    return recovered


@app.on_event("startup")
async def resume_interrupted_jobs() -> None:
    for job_id, source_path in recover_interrupted_jobs():
        asyncio.create_task(asyncio.to_thread(process_job, job_id, source_path))


@app.get("/portal", include_in_schema=False)
def portal() -> FileResponse:
    return FileResponse(Path(__file__).with_name("portal.html"), media_type="text/html")




@app.get("/api/v1/youtube/oauth/start", dependencies=[Depends(require_api_key)])
def start_youtube_oauth() -> dict:
    if not oauth_client_configured():
        raise HTTPException(
            status_code=503,
            detail="Google OAuth client, HTTPS callback, destination channel, and token encryption key must be configured first.",
        )
    redirect_uri = os.getenv("YOUTUBE_OAUTH_REDIRECT_URI", "").strip()
    if not redirect_uri.startswith("https://") and not redirect_uri.startswith("http://localhost"):
        raise HTTPException(status_code=503, detail="The Google OAuth callback must use HTTPS.")
    state = secrets.token_urlsafe(32)
    expires_at = int(time.time()) + 600
    state_hash = hashlib.sha256(state.encode("utf-8")).hexdigest()
    with connect() as connection:
        connection.execute("DELETE FROM youtube_oauth_states WHERE expires_at < ?", (int(time.time()),))
        connection.execute(
            "INSERT INTO youtube_oauth_states(state_hash, expires_at) VALUES (?, ?)",
            (state_hash, expires_at),
        )
    try:
        flow = build_oauth_flow(redirect_uri, state=state)
        authorization_url, _ = flow.authorization_url(
            access_type="offline",
            include_granted_scopes="true",
            prompt="consent",
        )
    except Exception:
        logger.exception("Could not start YouTube OAuth")
        raise HTTPException(status_code=503, detail="Could not start Google authorization.") from None
    return {"authorization_url": authorization_url}


@app.get("/api/v1/youtube/oauth/callback", include_in_schema=False)
def youtube_oauth_callback(
    code: str = "",
    state: str = "",
    error: str = "",
):
    if error or not code or not state:
        return RedirectResponse("/portal?youtube=denied", status_code=303)

    state_hash = hashlib.sha256(state.encode("utf-8")).hexdigest()
    with connect() as connection:
        row = connection.execute(
            "SELECT expires_at FROM youtube_oauth_states WHERE state_hash=?",
            (state_hash,),
        ).fetchone()
        connection.execute(
            "DELETE FROM youtube_oauth_states WHERE state_hash=?",
            (state_hash,),
        )
    if row is None or int(row["expires_at"]) < int(time.time()):
        return RedirectResponse("/portal?youtube=invalid_state", status_code=303)

    redirect_uri = os.getenv("YOUTUBE_OAUTH_REDIRECT_URI", "").strip()
    expected_channel = os.getenv("YOUTUBE_CHANNEL_ID", "").strip()
    try:
        flow = build_oauth_flow(redirect_uri, state=state)
        flow.fetch_token(code=code)
        credentials = flow.credentials
        granted_scopes = set(credentials.granted_scopes or [])
        if not set(YOUTUBE_SCOPES).issubset(granted_scopes):
            raise RuntimeError("Google did not confirm all required YouTube permissions.")
        if not credentials.refresh_token:
            raise RuntimeError("Google did not return an offline refresh token. Reconnect and approve offline access.")
        if not expected_channel:
            raise RuntimeError("The destination YouTube channel is not configured.")
        verify_destination_channel(credentials, expected_channel)
        encrypted_token = encrypt_refresh_token(credentials.refresh_token)
        with connect() as connection:
            connection.execute(
                """
                INSERT INTO oauth_credentials(provider, encrypted_refresh_token, channel_id, updated_at)
                VALUES ('youtube', ?, ?, CURRENT_TIMESTAMP)
                ON CONFLICT(provider) DO UPDATE SET
                    encrypted_refresh_token=excluded.encrypted_refresh_token,
                    channel_id=excluded.channel_id,
                    updated_at=CURRENT_TIMESTAMP
                """,
                (encrypted_token, expected_channel),
            )
    except Exception:
        logger.exception("YouTube OAuth callback failed; authorization was not stored")
        return RedirectResponse("/portal?youtube=failed", status_code=303)

    return RedirectResponse("/portal?youtube=connected", status_code=303)

@app.get("/health")
def health() -> dict:
    return {"ok": True, "service": "AutoClips Worker API"}


@app.post("/api/v1/jobs", status_code=202, dependencies=[Depends(require_api_key)])
async def create_job(
    background_tasks: BackgroundTasks,
    file: UploadFile = File(...),
    notion_page_id: str = Form(default=""),
    rights_confirmed: bool = Form(default=False),
) -> dict:
    require_rights_confirmation(rights_confirmed)
    suffix = validate_upload_name(file.filename)
    if notion_page_id.strip():
        try:
            notion_page_id = normalize_page_id(notion_page_id)
        except ValueError:
            raise HTTPException(status_code=400, detail="Invalid Notion page ID.") from None
    else:
        notion_page_id = ""

    job_id = uuid.uuid4().hex
    source_path = SOURCE_DIR / f"{job_id}{suffix}"
    size = await save_upload(file, source_path)

    with connect() as connection:
        connection.execute(
            """
            INSERT INTO jobs(id, status, source_name, notion_page_id)
            VALUES (?, ?, ?, ?)
            """,
            (job_id, "queued", source_path.name, notion_page_id or None),
        )

    if notion_page_id:
        sync_notion_safely(
            notion_page_id, "في الانتظار",
            note=f"تم استلام الملف. رقم المهمة: {job_id}",
            rights_confirmed=True,
        )

    background_tasks.add_task(process_job, job_id, source_path)
    return {
        "job_id": job_id,
        "status": "queued",
        "size_bytes": size,
        "status_url": f"/api/v1/jobs/{job_id}",
    }


@app.post("/api/v1/jobs/from-url", status_code=202, dependencies=[Depends(require_api_key)])
def create_job_from_url(
    background_tasks: BackgroundTasks,
    url: str = Form(...),
    notion_page_id: str = Form(default=""),
    rights_confirmed: bool = Form(default=False),
) -> dict:
    require_rights_confirmation(rights_confirmed)
    try:
        source_url = validate_source_url(url)
    except DownloadSourceError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from None
    if notion_page_id.strip():
        try:
            notion_page_id = normalize_page_id(notion_page_id)
        except ValueError:
            raise HTTPException(status_code=400, detail="Invalid Notion page ID.") from None
    else:
        notion_page_id = ""

    job_id = uuid.uuid4().hex
    with connect() as connection:
        connection.execute(
            "INSERT INTO jobs(id, status, source_name, notion_page_id) VALUES (?, ?, ?, ?)",
            (job_id, "queued", "download-pending", notion_page_id or None),
        )
    if notion_page_id:
        sync_notion_safely(
            notion_page_id, "في الانتظار",
            note=f"تم استلام رابط المصدر. رقم المهمة: {job_id}",
            rights_confirmed=True,
        )
    background_tasks.add_task(process_url_job, job_id, source_url)
    return {
        "job_id": job_id,
        "status": "queued",
        "status_url": f"/api/v1/jobs/{job_id}",
        "source": "url",
    }


@app.get("/api/v1/jobs/{job_id}", dependencies=[Depends(require_api_key)])
def get_job(job_id: str) -> dict:
    with connect() as connection:
        row = connection.execute(
            "SELECT * FROM jobs WHERE id=?", (job_id,)
        ).fetchone()
    if row is None:
        raise HTTPException(status_code=404, detail="Job not found.")
    result = dict(row)
    result.pop("notion_page_id", None)
    if result["status"] == "preview_ready":
        result["preview_url"] = make_preview_url(job_id) or f"/api/v1/jobs/{job_id}/preview"
    return result


def publish_job(
    job_id: str,
    title: str,
    description: str,
    tags: list[str],
) -> None:
    """Re-check the exact Notion approval immediately before public upload."""
    with connect() as connection:
        row = connection.execute(
            "SELECT status, clip_name, notion_page_id, youtube_video_id FROM jobs WHERE id=?",
            (job_id,),
        ).fetchone()

    if row is None or row["status"] != "publishing" or row["youtube_video_id"]:
        return

    try:
        if not row["notion_page_id"]:
            raise RuntimeError("This job is not linked to a Notion approval page.")
        approved = get_notion_publish_approval(
            row["notion_page_id"], job_id, verify_preview_token
        )
        if not approved:
            raise RuntimeError("The exact preview no longer has explicit Notion approval.")

        clip_name = Path(row["clip_name"] or "").name
        clip_path = (OUTPUT_DIR / clip_name).resolve()
        if clip_path.parent != OUTPUT_DIR.resolve() or not clip_path.is_file():
            raise RuntimeError("The approved preview file is no longer available.")

        video_id = publish_video(
            clip_path,
            title=title,
            description=description,
            tags=tags,
        )
        update_job(job_id, "published", youtube_video_id=video_id)
    except Exception:
        logger.exception("YouTube publishing failed for job %s", job_id)
        update_job(
            job_id,
            "preview_ready",
            error="YouTube publishing failed. Review the Notion approval and server log, then approve again before retrying.",
        )


@app.post(
    "/api/v1/jobs/{job_id}/publish",
    status_code=202,
    dependencies=[Depends(require_api_key)],
)
def request_publish(
    job_id: str,
    background_tasks: BackgroundTasks,
    title: str = Form(...),
    description: str = Form(default=""),
    tags: str = Form(default=""),
) -> dict:
    if not youtube_is_configured():
        raise HTTPException(
            status_code=503,
            detail="YouTube OAuth is not configured on this worker.",
        )
    if not title.strip() or len(title.strip()) > 100:
        raise HTTPException(status_code=400, detail="Title must contain 1 to 100 characters.")
    if len(description) > 5000:
        raise HTTPException(status_code=400, detail="Description must not exceed 5000 characters.")
    if len(tags) > 500:
        raise HTTPException(status_code=400, detail="Tags must not exceed 500 characters.")

    with connect() as connection:
        row = connection.execute(
            "SELECT status, notion_page_id, youtube_video_id FROM jobs WHERE id=?",
            (job_id,),
        ).fetchone()

    if row is None:
        raise HTTPException(status_code=404, detail="Job not found.")
    if row["status"] != "preview_ready" or row["youtube_video_id"]:
        raise HTTPException(status_code=409, detail="Only an unpublished ready preview can be submitted.")
    if not row["notion_page_id"]:
        raise HTTPException(status_code=409, detail="Link this job to its Notion approval page first.")

    try:
        approved = get_notion_publish_approval(
            row["notion_page_id"], job_id, verify_preview_token
        )
    except RuntimeError:
        raise HTTPException(
            status_code=503,
            detail="Notion approval verification is unavailable. Publishing is blocked.",
        ) from None
    if not approved:
        raise HTTPException(
            status_code=409,
            detail="Publishing requires rights confirmation and explicit approval of this exact preview in Notion.",
        )

    with connect() as connection:
        cursor = connection.execute(
            """
            UPDATE jobs
            SET status='publishing', error=NULL, updated_at=CURRENT_TIMESTAMP
            WHERE id=? AND status='preview_ready' AND youtube_video_id IS NULL
            """,
            (job_id,),
        )
        if cursor.rowcount != 1:
            raise HTTPException(status_code=409, detail="This job is already being published or has changed.")

    sync_notion_safely(row["notion_page_id"], "موافق للنشر", note="بدأ رفع المعاينة بعد التحقق من الموافقة الصريحة.")
    clean_tags = [tag.strip() for tag in tags.split(",") if tag.strip()]
    background_tasks.add_task(
        publish_job, job_id, title.strip(), description.strip(), clean_tags
    )
    return {"job_id": job_id, "status": "publishing"}


@app.get("/api/v1/jobs/{job_id}/preview")
async def get_preview(
    job_id: str,
    token: str | None = None,
    x_api_key: str = Header(default=""),
) -> FileResponse:
    if not verify_preview_token(job_id, token):
        await require_api_key(x_api_key)
    with connect() as connection:
        row = connection.execute(
            "SELECT status, clip_name FROM jobs WHERE id=?", (job_id,)
        ).fetchone()
    if row is None:
        raise HTTPException(status_code=404, detail="Job not found.")
    if row["status"] != "preview_ready" or not row["clip_name"]:
        raise HTTPException(status_code=409, detail="Preview is not ready.")
    filename = Path(row["clip_name"]).name
    path = (OUTPUT_DIR / filename).resolve()
    if path.parent != OUTPUT_DIR.resolve() or not path.is_file():
        raise HTTPException(status_code=404, detail="Preview file not found.")
    return FileResponse(path, media_type="video/mp4", filename=filename)
