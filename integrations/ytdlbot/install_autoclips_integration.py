#!/usr/bin/env python3
"""Install the AutoClips forwarding path into a local ytdlbot checkout.

Usage:
  python install_autoclips_integration.py /path/to/ytdlbot

The installer makes timestamp-free .autoclips-backup copies once and refuses
unexpected source layouts rather than silently applying a partial patch.
"""
from __future__ import annotations

import argparse
import shutil
from pathlib import Path


def replace_once(path: Path, old: str, new: str) -> None:
    source = path.read_text(encoding="utf-8")
    count = source.count(old)
    if count == 0:
        if new in source:
            return
        raise RuntimeError(f"Expected source block not found in {path}")
    if count != 1:
        raise RuntimeError(f"Expected one source block in {path}; found {count}")
    backup = path.with_name(path.name + ".autoclips-backup")
    if not backup.exists():
        shutil.copy2(path, backup)
    path.write_text(source.replace(old, new, 1), encoding="utf-8")


def main() -> None:
    parser = argparse.ArgumentParser()
    parser.add_argument("ytdlbot", type=Path)
    root = parser.parse_args().ytdlbot.expanduser().resolve()
    src = root / "src"
    required = [
        src / "download.py",
        src / "engine" / "__init__.py",
        src / "main.py",
        src / "worker_runtime.py",
        root / "docker-compose.yml",
    ]
    missing = [str(path) for path in required if not path.is_file()]
    if missing:
        raise SystemExit("Not a supported ytdlbot checkout; missing: " + ", ".join(missing))

    bridge = Path(__file__).with_name("autoclips_bridge.py")
    shutil.copy2(bridge, src / "autoclips_bridge.py")

    replace_once(
        src / "download.py",
        'if task.engine not in {"generic", "direct", "special"} or task.format not in {"video", "audio", "document"}:',
        'if task.engine not in {"generic", "direct", "special", "autoclips"} or task.format not in {"video", "audio", "document"}:',
    )
    replace_once(
        src / "engine" / "__init__.py",
        'def special_download_entrance(client, bot_message, url):\n    from queue_tasks import submit\n\n    return submit(bot_message, url, "special")\n',
        'def special_download_entrance(client, bot_message, url):\n    from queue_tasks import submit\n\n    return submit(bot_message, url, "special")\n\n\ndef autoclips_entrance(client, bot_message, url):\n    from queue_tasks import submit\n\n    return submit(bot_message, url, "autoclips")\n',
    )
    replace_once(
        src / "main.py",
        'from engine import direct_entrance, youtube_entrance, special_download_entrance',
        'from engine import direct_entrance, youtube_entrance, special_download_entrance, autoclips_entrance',
    )
    replace_once(
        src / "main.py",
        '            ("/ytdl", "/direct", "/spdl")',
        '            ("/ytdl", "/direct", "/spdl", "/clip-confirm")',
    )
    handler = '''
@private_use
def clip_confirm_handler(client: Client, message: types.Message):
    """The command itself is the user's explicit rights confirmation."""
    if message.chat.type != enums.ChatType.PRIVATE or not message.from_user:
        message.reply_text("Use /clip-confirm in a private chat with this bot.")
        return
    url, _new_name = extract_url_and_name(message.text)
    if url is None or not re.findall(r"^https?://", url.lower()):
        message.reply_text("Usage: /clip-confirm https://direct-authorized-video-url/file.mp4")
        return
    try:
        check_link(url)
        from urllib.parse import urlsplit
        host = (urlsplit(url).hostname or "").lower().rstrip(".")
        if (host == "youtu.be" or host == "youtube.com" or host.endswith(".youtube.com")
                or host == "youtube-nocookie.com" or host.endswith(".youtube-nocookie.com")
                or host == "googlevideo.com" or host.endswith(".googlevideo.com")):
            raise ValueError("YouTube links are not accepted by this bridge.")
    except ValueError as exc:
        message.reply_text(str(exc))
        return
    bot_msg = message.reply_text("Rights confirmed. Sending the authorized video to AutoClips…")
    bot_msg.request_user_id = message.from_user.id
    autoclips_entrance(client, bot_msg, url)


'''
    replace_once(
        src / "main.py",
        '\ndef check_link(url: str):\n',
        '\n' + handler + 'def check_link(url: str):\n',
    )
    replace_once(
        src / "main.py",
        '        types.BotCommand("direct", "Download a direct file URL"),',
        '        types.BotCommand("direct", "Download a direct file URL"),\n        types.BotCommand("clip-confirm", "Confirm rights and send an authorized video to AutoClips"),',
    )
    replace_once(
        src / "main.py",
        '    app.on_message(filters.command(["direct"]))(direct_download)\n',
        '    app.on_message(filters.command(["direct"]))(direct_download)\n    app.on_message(filters.command(["clip-confirm"]))(clip_confirm_handler)\n',
    )
    replace_once(
        src / "worker_runtime.py",
        '        cls = DirectDownload if task.engine == "direct" else YoutubeDownload\n'
        '        downloader = cls(client, message, task.url)\n'
        '        downloader._from_user = task.user_id\n'
        '        downloader._quality, downloader._format = task.quality, task.format\n'
        '        downloader.start()\n',
        '        if task.engine == "autoclips":\n'
        '            from autoclips_bridge import submit_local_clip\n'
        '            downloader = DirectDownload(client, message, task.url)\n'
        '            downloader._from_user = task.user_id\n'
        '            downloader._format = "video"\n'
        '            files = downloader._download()\n'
        '            if len(files) != 1:\n'
        '                raise ValueError("AutoClips expects exactly one downloaded video file.")\n'
        '            job = submit_local_clip(files[0], task.url)\n'
        '            message.edit_text(f"AutoClips accepted job {job[\'job_id\']}. Open the AutoClips portal to review its preview.")\n'
        '            return {"autoclips_job_id": job["job_id"], "status": job.get("status", "queued")}\n'
        '        cls = DirectDownload if task.engine == "direct" else YoutubeDownload\n'
        '        downloader = cls(client, message, task.url)\n'
        '        downloader._from_user = task.user_id\n'
        '        downloader._quality, downloader._format = task.quality, task.format\n'
        '        downloader.start()\n',
    )
    compose = root / "docker-compose.yml"
    replace_once(
        compose,
        '      MODE: worker\n      WORKER_SESSION_DIR: /sessions\n',
        '      MODE: worker\n      WORKER_SESSION_DIR: /sessions\n'
        '      AUTOCLIPS_API_URL: ${AUTOCLIPS_API_URL:-http://autoclips:8000}\n'
        '      AUTOCLIPS_API_KEY: ${AUTOCLIPS_API_KEY:?Set AUTOCLIPS_API_KEY in .env}\n',
    )
    replace_once(
        compose,
        '      - redis\n\n  flower:',
        '      - redis\n    networks:\n      - default\n      - autoclips-net\n\n  flower:',
    )
    replace_once(
        compose,
        'volumes:\n  redis-data:\n  worker-sessions:\n',
        'volumes:\n  redis-data:\n  worker-sessions:\n\nnetworks:\n  autoclips-net:\n    external: true\n    name: autoclips-net\n',
    )
    print("AutoClips integration installed.")
    print("Add AUTOCLIPS_API_KEY (32+ random characters) to ytdlbot/.env.")
    print("Use /clip-confirm only for a source you own or are explicitly licensed to download and reuse.")
    print("Original files were backed up as *.autoclips-backup.")


if __name__ == "__main__":
    main()
