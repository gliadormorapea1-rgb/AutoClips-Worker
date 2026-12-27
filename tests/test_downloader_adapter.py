import os
import unittest
from unittest.mock import patch

from autoclips_worker.downloader_adapter import DownloadSourceError, validate_source_url


class SourceUrlValidationTests(unittest.TestCase):
    def setUp(self):
        self.env = patch.dict(os.environ, {"AUTOCLIPS_ALLOWED_SOURCE_HOSTS": "example.org"}, clear=False)
        self.env.start()

    def tearDown(self):
        self.env.stop()

    @patch("autoclips_worker.downloader_adapter.socket.getaddrinfo")
    def test_accepts_allowlisted_public_https_host(self, resolve):
        resolve.return_value = [(None, None, None, None, ("93.184.216.34", 443))]
        self.assertEqual(
            validate_source_url("https://media.example.org/video.mp4"),
            "https://media.example.org/video.mp4",
        )

    @patch("autoclips_worker.downloader_adapter.socket.getaddrinfo")
    def test_rejects_non_public_resolution(self, resolve):
        resolve.return_value = [(None, None, None, None, ("127.0.0.1", 443))]
        with self.assertRaises(DownloadSourceError):
            validate_source_url("https://media.example.org/video.mp4")

    def test_rejects_youtube_even_if_domain_is_allowlisted(self):
        with patch.dict(os.environ, {"AUTOCLIPS_ALLOWED_SOURCE_HOSTS": "youtube.com"}):
            with self.assertRaises(DownloadSourceError):
                validate_source_url("https://www.youtube.com/watch?v=example")

    @patch("autoclips_worker.downloader_adapter.socket.getaddrinfo")
    def test_rejects_unlisted_host(self, resolve):
        with self.assertRaises(DownloadSourceError):
            validate_source_url("https://not-allowed.invalid/video.mp4")
        resolve.assert_not_called()

    def test_rejects_http_and_credentials(self):
        with self.assertRaises(DownloadSourceError):
            validate_source_url("http://media.example.org/video.mp4")
        with self.assertRaises(DownloadSourceError):
            validate_source_url("https://user:pass@media.example.org/video.mp4")


if __name__ == "__main__":
    unittest.main()
