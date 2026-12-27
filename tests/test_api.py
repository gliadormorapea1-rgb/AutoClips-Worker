import asyncio
import os
import tempfile
import unittest

_TEST_DATA_DIR = tempfile.mkdtemp(prefix="autoclips-api-tests-")
os.environ["AUTOCLIPS_DATA_DIR"] = _TEST_DATA_DIR
os.environ.pop("AUTOCLIPS_API_KEY", None)

from fastapi import HTTPException

from autoclips_worker import api


class WorkerApiTests(unittest.TestCase):
    def test_accepts_supported_video_extensions(self):
        for filename, expected in (
            ("source.mp4", ".mp4"),
            ("SOURCE.MOV", ".mov"),
            ("clip.webm", ".webm"),
        ):
            with self.subTest(filename=filename):
                self.assertEqual(api.validate_upload_name(filename), expected)

    def test_rejects_unsupported_or_missing_extension(self):
        for filename in ("video.exe", "video", None):
            with self.subTest(filename=filename):
                with self.assertRaises(HTTPException) as error:
                    api.validate_upload_name(filename)
                self.assertEqual(error.exception.status_code, 400)

    def test_api_key_fails_closed_when_not_configured(self):
        with self.assertRaises(HTTPException) as error:
            asyncio.run(api.require_api_key("anything"))
        self.assertEqual(error.exception.status_code, 401)


if __name__ == "__main__":
    unittest.main()
