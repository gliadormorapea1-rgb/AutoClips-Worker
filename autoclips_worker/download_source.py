"""Download one public, direct HTTPS video file for an on-demand GitHub Actions run.

This deliberately rejects YouTube/watch pages, redirects, query strings, credentials,
non-public IPs, and non-video file extensions. It is not a general-purpose URL fetcher.
"""
from __future__ import annotations

import argparse
import http.client
import ipaddress
import socket
import ssl
from pathlib import Path
from urllib.parse import urlsplit

ALLOWED_SUFFIXES = {".mp4", ".mov", ".mkv", ".webm", ".m4v"}
CHUNK_SIZE = 1024 * 1024


class DownloadError(ValueError):
    pass


def validate_and_resolve(url: str) -> tuple[str, str, str]:
    if len(url) > 2048:
        raise DownloadError("The source URL is too long.")
    try:
        parsed = urlsplit(url)
        port = parsed.port
    except ValueError as exc:
        raise DownloadError("The source URL is malformed.") from exc

    if parsed.scheme != "https" or not parsed.hostname:
        raise DownloadError("Only direct HTTPS video-file URLs are accepted.")
    if parsed.username or parsed.password or parsed.fragment:
        raise DownloadError("Credentials and URL fragments are not accepted.")
    if parsed.query:
        raise DownloadError("URLs with query parameters or signed tokens are not accepted.")
    if port not in (None, 443):
        raise DownloadError("Only the standard HTTPS port is accepted.")
    suffix = Path(parsed.path).suffix.lower()
    if suffix not in ALLOWED_SUFFIXES:
        raise DownloadError("The URL path must end in mp4, mov, mkv, webm, or m4v.")

    host = parsed.hostname.encode("idna").decode("ascii")
    try:
        records = socket.getaddrinfo(host, 443, type=socket.SOCK_STREAM)
    except OSError as exc:
        raise DownloadError("The source host could not be resolved.") from exc
    addresses = sorted({record[4][0] for record in records})
    if not addresses:
        raise DownloadError("The source host has no usable address.")
    for address in addresses:
        try:
            if not ipaddress.ip_address(address).is_global:
                raise DownloadError("The source host resolves to a non-public network.")
        except ValueError as exc:
            raise DownloadError("The source host returned an invalid network address.") from exc

    # Pin the TLS connection to the validated IP to avoid a second DNS lookup.
    return host, addresses[0], suffix


class _PinnedHTTPSConnection(http.client.HTTPSConnection):
    def __init__(self, host: str, ip: str, timeout: int = 30):
        super().__init__(host, port=443, timeout=timeout, context=ssl.create_default_context())
        self._pinned_ip = ip

    def connect(self) -> None:
        raw = socket.create_connection((self._pinned_ip, 443), self.timeout)
        self.sock = self._context.wrap_socket(raw, server_hostname=self.host)


def download_public_video(url: str, output_dir: Path, max_mb: int = 200) -> Path:
    if max_mb < 1 or max_mb > 200:
        raise DownloadError("The download limit must be between 1 and 200 MB.")
    host, ip, suffix = validate_and_resolve(url)
    parsed = urlsplit(url)
    path = parsed.path or "/"
    connection = _PinnedHTTPSConnection(host, ip)
    destination_dir = output_dir.expanduser().resolve()
    destination_dir.mkdir(parents=True, exist_ok=True)
    destination = destination_dir / f"authorized-source{suffix}"
    total = 0
    try:
        connection.request("GET", path, headers={"Host": host, "User-Agent": "AutoClips-Worker/1.0"})
        response = connection.getresponse()
        if response.status != 200:
            raise DownloadError("The server did not return the video directly (HTTP status must be 200; redirects are not followed).")
        content_type = response.getheader("Content-Type", "").split(";", 1)[0].strip().lower()
        if not (content_type.startswith("video/") or content_type in {"application/octet-stream", "binary/octet-stream"}):
            raise DownloadError("The direct link did not return a video content type.")
        declared = response.getheader("Content-Length")
        if declared:
            try:
                declared_size = int(declared)
            except ValueError as exc:
                raise DownloadError("The server returned an invalid content length.") from exc
            if declared_size > max_mb * 1024 * 1024:
                raise DownloadError("The source video exceeds the configured size limit.")
        with destination.open("wb") as output:
            while True:
                chunk = response.read(CHUNK_SIZE)
                if not chunk:
                    break
                total += len(chunk)
                if total > max_mb * 1024 * 1024:
                    raise DownloadError("The source video exceeds the configured size limit.")
                output.write(chunk)
        if total == 0:
            raise DownloadError("The downloaded video file is empty.")
        return destination
    except Exception:
        destination.unlink(missing_ok=True)
        raise
    finally:
        connection.close()


def main() -> int:
    parser = argparse.ArgumentParser(description="Download a public direct HTTPS video file (no YouTube pages or signed URLs).")
    parser.add_argument("url")
    parser.add_argument("--output-dir", type=Path, default=Path("./input"))
    parser.add_argument("--max-mb", type=int, default=200)
    args = parser.parse_args()
    try:
        output = download_public_video(args.url, args.output_dir, args.max_mb)
    except DownloadError as exc:
        parser.error(str(exc))
    print(f"Downloaded authorized video file: {output.name} ({output.stat().st_size} bytes)")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
