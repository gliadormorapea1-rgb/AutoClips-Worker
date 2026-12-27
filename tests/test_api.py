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

    def test_recovery_requeues_queued_and_interrupted_processing_jobs(self):
        cases = (
            ("queued-test", "queued"),
            ("processing-test", "processing"),
        )
        for job_id, status in cases:
            source = api.SOURCE_DIR / f"{job_id}.mp4"
            source.write_bytes(b"recoverable")
            with api.connect() as connection:
                connection.execute(
                    "INSERT OR REPLACE INTO jobs(id, status, source_name) VALUES (?, ?, ?)",
                    (job_id, status, source.name),
                )

        recovered = api.recover_interrupted_jobs()
        recovered_ids = {job_id for job_id, _ in recovered}
        self.assertTrue({"queued-test", "processing-test"}.issubset(recovered_ids))

        with api.connect() as connection:
            statuses = {
                row["id"]: row["status"]
                for row in connection.execute(
                    "SELECT id, status FROM jobs WHERE id IN (?, ?)",
                    ("queued-test", "processing-test"),
                )
            }
        self.assertEqual(statuses["queued-test"], "queued")
        self.assertEqual(statuses["processing-test"], "queued")

    def test_recovery_marks_missing_source_as_failed(self):
        job_id = "missing-source-test"
        with api.connect() as connection:
            connection.execute(
                "INSERT OR REPLACE INTO jobs(id, status, source_name) VALUES (?, ?, ?)",
                (job_id, "processing", f"{job_id}.mp4"),
            )

        recovered = api.recover_interrupted_jobs()
        self.assertNotIn(job_id, {item[0] for item in recovered})
        with api.connect() as connection:
            row = connection.execute(
                "SELECT status, error FROM jobs WHERE id=?", (job_id,)
            ).fetchone()
        self.assertEqual(row["status"], "failed")
        self.assertIn("Source file is missing", row["error"])


if __name__ == "__main__":
    unittest.main()
