"""Adapter for the unmodified ytdlbot DownloadEngine.

The upstream repository is cloned as-is at build time. AutoClips calls its
Telegram-independent DownloadEngine directly; this adapter does not import or
start the Telegram bot. YouTube watch pages and Googlevideo URLs are rejected.
"""
from __future__ import annotations

import ipaddress
import os
import shutil
import socket
import sys
from pathlib import Path
from urllib.parse import urlsplit
from uuid import uuid4


YTDLBOT_SRC = Path(os.getenv("AUTOCLIPS_YTDLBOT_SRC", "/opt/ytdlbot/src")).resolve()
MAX_URL_LENGTH = 2048
ALLOWED_SUFFIXES = {".mp4", ".mov", ".mkv", ".webm", ".m4v"}


class DownloadSourceError(ValueError):
    pass


def validate_source_url(url: str) -> str:
    if not isinstance(url, str) or not url.strip() or len(url) > MAX_URL_LENGTH:
        raise DownloadSourceError("أدخل رابط فيديو صالحًا.")
    try:
        parsed = urlsplit(url.strip())
        port = parsed.port
    except ValueError as exc:
        raise DownloadSourceError("صيغة الرابط غير صحيحة.") from exc
    host = (parsed.hostname or "").lower().rstrip(".")
    if parsed.scheme.lower() != "https" or not host or parsed.username or parsed.password or parsed.fragment:
        raise DownloadSourceError("يُقبل رابط HTTPS عام فقط، دون بيانات دخول أو أجزاء إضافية.")
    if port not in (None, 443):
        raise DownloadSourceError("يجب استخدام منفذ HTTPS القياسي.")
    blocked = ("youtube.com", "youtu.be", "googlevideo.com", "youtube-nocookie.com")
    if any(host == item or host.endswith("." + item) for item in blocked):
        raise DownloadSourceError(
            "روابط صفحات YouTube غير مدعومة عبر أداة التنزيل. استخدم ملفًا تملكه أو رابط تنزيل مباشرًا مصرحًا به."
        )
    allowed = {
        item.strip().lower().lstrip(".").rstrip(".")
        for item in os.getenv("AUTOCLIPS_ALLOWED_SOURCE_HOSTS", "").split(",")
        if item.strip()
    }
    if not allowed or not any(host == item or host.endswith("." + item) for item in allowed):
        raise DownloadSourceError(
            "هذا النطاق غير مضاف إلى AUTOCLIPS_ALLOWED_SOURCE_HOSTS في إعدادات الخادم."
        )
    try:
        records = socket.getaddrinfo(host, 443, type=socket.SOCK_STREAM)
        addresses = {record[4][0] for record in records}
        if not addresses or any(not ipaddress.ip_address(item).is_global for item in addresses):
            raise DownloadSourceError("الرابط يشير إلى عنوان شبكة غير عام.")
    except OSError as exc:
        raise DownloadSourceError("تعذر التحقق من نطاق الرابط.") from exc
    return url.strip()


def download_video(url: str, output_dir: Path, job_id: str, max_mb: int = 1500) -> Path:
    """Run the upstream generic engine and copy its result out of its tempdir."""
    safe_url = validate_source_url(url)
    if not 1 <= max_mb <= 1900:
        raise DownloadSourceError("حد حجم التنزيل يجب أن يكون بين 1 و1900 ميجابايت.")
    if not YTDLBOT_SRC.is_dir():
        raise DownloadSourceError("ملفات محرك ytdlbot غير موجودة على الخادم.")
    if str(YTDLBOT_SRC) not in sys.path:
        sys.path.insert(0, str(YTDLBOT_SRC))

    try:
        from download import DownloadEngine, DownloadTask
    except Exception as exc:
        raise DownloadSourceError("تعذر تحميل محرك ytdlbot. راجع تثبيت اعتماداته.") from exc

    task = DownloadTask(
        task_id=uuid4().hex,
        chat_id=0,
        message_id=0,
        user_id=0,
        url=safe_url,
        engine="generic",
        quality="high",
        format="video",
    )
    engine = DownloadEngine(task)
    try:
        result = engine.run(engine="generic")
        candidates = [Path(item) for item in result.files]
        candidates = [item for item in candidates if item.is_file() and item.suffix.lower() in ALLOWED_SUFFIXES]
        if not candidates:
            raise DownloadSourceError("محرك التنزيل لم يُنتج ملف فيديو مدعومًا.")
        source = max(candidates, key=lambda item: item.stat().st_size)
        size = source.stat().st_size
        if size <= 0 or size > max_mb * 1024 * 1024:
            raise DownloadSourceError(f"حجم الفيديو فارغ أو يتجاوز الحد المحدد ({max_mb} MB).")
        output_dir.mkdir(parents=True, exist_ok=True)
        destination = (output_dir / f"{job_id}{source.suffix.lower()}").resolve()
        if destination.parent != output_dir.resolve():
            raise DownloadSourceError("مسار حفظ الملف غير صالح.")
        shutil.copyfile(source, destination)
        if not destination.is_file() or destination.stat().st_size != size:
            destination.unlink(missing_ok=True)
            raise DownloadSourceError("لم يكتمل نسخ ملف الفيديو إلى AutoClips.")
        return destination
    finally:
        engine.close()
