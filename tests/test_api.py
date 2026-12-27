import asyncio
import os
import sqlite3
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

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

    def test_processing_failure_hides_internal_error_and_cleans_source(self):
        job_id = "failure-test"
        source = api.SOURCE_DIR / f"{job_id}.mp4"
        source.write_bytes(b"test-video")
        with api.connect() as connection:
            connection.execute(
                "INSERT OR REPLACE INTO jobs(id, status, source_name) VALUES (?, ?, ?)",
                (job_id, "queued", source.name),
            )

        with patch.object(api, "create_vertical_clip", side_effect=RuntimeError("/private/path/secret")):
            api.process_job(job_id, source)

        with api.connect() as connection:
            row = connection.execute(
                "SELECT status, error FROM jobs WHERE id=?", (job_id,)
            ).fetchone()

        self.assertEqual(row["status"], "failed")
        self.assertIn("private server log", row["error"])
        self.assertNotIn("/private/path/secret", row["error"])
        self.assertFalse(source.exists())


if __name__ == "__main__":
    unittest.main()
