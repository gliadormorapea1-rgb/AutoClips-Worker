"""Download one private AutoClips source object from Supabase Storage."""
from __future__ import annotations

import argparse
import os
import re
import sys
from pathlib import Path
from urllib.parse import quote

import requests

MAX_BYTES = 50 * 1024 * 1024
PATH_RE = re.compile(
    r"^incoming/[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}/source\.(mp4|mov|mkv|webm|m4v)$",
    re.IGNORECASE,
)


def main() -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("--output-dir", type=Path, default=Path("./input"))
    args = parser.parse_args()

    base = os.environ.get("SUPABASE_URL", "").rstrip("/")
    key = os.environ.get("SUPABASE_SERVICE_ROLE_KEY", "")
    object_path = os.environ.get("OBJECT_PATH", "")
    match = PATH_RE.fullmatch(object_path)
    if not base.startswith("https://") or not key or not match:
        print("Missing Supabase credentials or invalid private object path.", file=sys.stderr)
        return 2

    extension = match.group(1).lower()
    args.output_dir.mkdir(parents=True, exist_ok=True)
    destination = args.output_dir / f"authorized-source.{extension}"
    url = f"{base}/storage/v1/object/autoclips-incoming/{quote(object_path, safe='/')}"
    headers = {"apikey": key, "Authorization": f"Bearer {key}"}

    try:
        with requests.get(url, headers=headers, stream=True, timeout=(20, 120)) as response:
            response.raise_for_status()
            declared = response.headers.get("Content-Length")
            if declared and int(declared) > MAX_BYTES:
                raise ValueError("Source exceeds the 50 MB upload limit.")
            total = 0
            with destination.open("wb") as output:
                for chunk in response.iter_content(chunk_size=1024 * 1024):
                    if not chunk:
                        continue
                    total += len(chunk)
                    if total > MAX_BYTES:
                        raise ValueError("Source exceeds the 50 MB upload limit.")
                    output.write(chunk)
        if total == 0:
            raise ValueError("The uploaded source file is empty.")
        print(f"Private source downloaded to temporary runner storage ({total} bytes).")
        return 0
    except Exception as exc:
        destination.unlink(missing_ok=True)
        print(f"Could not download private source: {exc}", file=sys.stderr)
        return 1


if __name__ == "__main__":
    raise SystemExit(main())
