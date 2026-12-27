import asyncio
import logging
import os
import secrets
import sqlite3
import uuid
from pathlib import Path

from fastapi import BackgroundTasks, Depends, FastAPI, File, Header, HTTPException, UploadFile
from fastapi.responses import FileResponse

from .processor import create_vertical_clip

logger = logging.getLogger("autoclips.worker")

BASE_DIR = Path(os.getenv("AUTOCLIPS_DATA_DIR", "./data")).expanduser().resolve()
SOURCE_DIR = BASE_DIR / "sources"
OUTPUT_DIR = BASE_DIR / "previews"
DB_PATH = BASE_DIR / "jobs.sqlite3"
API_KEY = os.getenv("AUTOCLIPS_API_KEY", "").strip()
MAX_UPLOAD_MB = int(os.getenv("AUTOCLIPS_MAX_UPLOAD_MB", "200"))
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


init_db()
app = FastAPI(title="AutoClips Worker API", version="1.1.0")


async def require_api_key(x_api_key: str = Header(default="")) -> None:
    if len(API_KEY) < 32 or not secrets.compare_digest(x_api_key, API_KEY):
        raise HTTPException(status_code=401, detail="Invalid or missing X-API-Key")


def validate_upload_name(filename: str | None) -> str:
    suffix = Path(filename or "").suffix.lower()
    if suffix not in ALLOWED_SUFFIXES:
        raise HTTPException(
            status_code=400,
            detail="Upload a supported video file: mp4, mov, mkv, webm, or m4v.",
        )
    return suffix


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


def update_job(job_id: str, status: str, clip_name: str | None = None, error: str | None = None) -> None:
    with connect() as connection:
        connection.execute(
            """
            UPDATE jobs
            SET status=?, clip_name=?, error=?, updated_at=CURRENT_TIMESTAMP
            WHERE id=?
            """,
            (status, clip_name, error, job_id),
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


def recover_interrupted_jobs() -> list[tuple[str, Path]]:
    """Requeue unfinished jobs after restart when their source files still exist."""
    recovered: list[tuple[str, Path]] = []
    with connect() as connection:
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
    return recovered


@app.on_event("startup")
async def resume_interrupted_jobs() -> None:
    for job_id, source_path in recover_interrupted_jobs():
        asyncio.create_task(asyncio.to_thread(process_job, job_id, source_path))


@app.get("/health")
def health() -> dict:
    return {"ok": True, "service": "AutoClips Worker API"}


@app.post("/api/v1/jobs", status_code=202, dependencies=[Depends(require_api_key)])
async def create_job(
    background_tasks: BackgroundTasks,
    file: UploadFile = File(...),
) -> dict:
    suffix = validate_upload_name(file.filename)
    job_id = uuid.uuid4().hex
    source_path = SOURCE_DIR / f"{job_id}{suffix}"
    size = await save_upload(file, source_path)

    with connect() as connection:
        connection.execute(
            "INSERT INTO jobs(id, status, source_name) VALUES (?, ?, ?)",
            (job_id, "queued", source_path.name),
        )

    background_tasks.add_task(process_job, job_id, source_path)
    return {
        "job_id": job_id,
        "status": "queued",
        "size_bytes": size,
        "status_url": f"/api/v1/jobs/{job_id}",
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
    if result["status"] == "preview_ready":
        result["preview_url"] = f"/api/v1/jobs/{job_id}/preview"
    return result


@app.get("/api/v1/jobs/{job_id}/preview", dependencies=[Depends(require_api_key)])
def get_preview(job_id: str) -> FileResponse:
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
