import socket
import unittest
from unittest.mock import patch

from autoclips_worker.download_source import DownloadError, validate_and_resolve


class DownloadSourceTests(unittest.TestCase):
    @patch("autoclips_worker.download_source.socket.getaddrinfo")
    def test_accepts_public_direct_https_video_url(self, resolver):
        resolver.return_value = [(socket.AF_INET, socket.SOCK_STREAM, 6, "", ("93.184.216.34", 443))]
        host, ip, suffix = validate_and_resolve("https://media.example/video.mp4")
        self.assertEqual((host, ip, suffix), ("media.example", "93.184.216.34", ".mp4"))

    def test_rejects_youtube_watch_page(self):
        with self.assertRaises(DownloadError):
            validate_and_resolve("https://www.youtube.com/watch?v=abc")

    def test_rejects_signed_or_query_url(self):
        with self.assertRaises(DownloadError):
            validate_and_resolve("https://media.example/video.mp4?token=secret")

    def test_rejects_http_and_non_video_extensions(self):
        with self.assertRaises(DownloadError):
            validate_and_resolve("http://media.example/video.mp4")
        with self.assertRaises(DownloadError):
            validate_and_resolve("https://media.example/page.html")

    @patch("autoclips_worker.download_source.socket.getaddrinfo")
    def test_rejects_private_network_resolution(self, resolver):
        resolver.return_value = [(socket.AF_INET, socket.SOCK_STREAM, 6, "", ("127.0.0.1", 443))]
        with self.assertRaises(DownloadError):
            validate_and_resolve("https://media.example/video.mp4")


if __name__ == "__main__":
    unittest.main()
