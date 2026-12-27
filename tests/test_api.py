import asyncio
import os
import tempfile
import time
import unittest
from unittest.mock import patch

_TEST_DATA_DIR = tempfile.mkdtemp(prefix="autoclips-api-tests-")
os.environ["AUTOCLIPS_DATA_DIR"] = _TEST_DATA_DIR
os.environ.pop("AUTOCLIPS_API_KEY", None)

from fastapi import HTTPException

from autoclips_worker import api
from autoclips_worker.notion_sync import normalize_page_id


class WorkerApiTests(unittest.TestCase):
    def test_accepts_supported_video_extensions(self):
        for filename, expected in (
            ("source.mp4", ".mp4"),
            ("SOURCE.MOV", ".mov"),
            ("clip.webm", ".webm"),
        ):
            with self.subTest(filename=filename):
                self.assertEqual(api.validate_upload_name(filename), expected)

    def test_upload_requires_explicit_rights_confirmation(self):
        api.require_rights_confirmation(True)
        with self.assertRaises(HTTPException) as error:
            api.require_rights_confirmation(False)
        self.assertEqual(error.exception.status_code, 400)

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

    def test_upload_portal_asset_is_packaged(self):
        self.assertTrue((api.Path(__file__).resolve().parents[1] / "autoclips_worker" / "portal.html").is_file())

    def test_notion_page_id_normalization_and_validation(self):
        self.assertEqual(
            normalize_page_id("12345678-1234-1234-1234-123456789abc"),
            "12345678123412341234123456789abc",
        )
        with self.assertRaises(ValueError):
            normalize_page_id("not-a-page-id")

    def test_job_status_updates_are_forwarded_to_linked_notion_page(self):
        job_id = "notion-sync-test"
        with api.connect() as connection:
            connection.execute(
                "INSERT OR REPLACE INTO jobs(id, status, source_name, notion_page_id) VALUES (?, ?, ?, ?)",
                (job_id, "queued", "source.mp4", "12345678123412341234123456789abc"),
            )
        with patch.object(api, "sync_notion_safely") as sync:
            api.update_job(job_id, "processing")
        sync.assert_called_once_with("12345678123412341234123456789abc", "قيد المعالجة", preview_url=None, note=None, reset_publish_decision=False, youtube_url=None)

    def test_youtube_oauth_callback_rejects_unknown_state(self):
        response = api.youtube_oauth_callback(code="one-time-code", state="unknown-state")
        self.assertEqual(response.status_code, 303)
        self.assertIn("youtube=invalid_state", response.headers["location"])

    def test_preview_token_is_valid_and_expires(self):
        job_id = "a" * 32
        with patch.object(api, "PREVIEW_SIGNING_KEY", "s" * 48):
            expiry = int(time.time()) + 300
            token = api.create_preview_token(job_id, expiry)
            self.assertTrue(api.verify_preview_token(job_id, token))
            self.assertFalse(api.verify_preview_token("b" * 32, token))
            expired = api.create_preview_token(job_id, int(time.time()) - 10)
            self.assertFalse(api.verify_preview_token(job_id, expired))

    def test_preview_url_requires_public_base_and_signing_key(self):
        with patch.object(api, "PREVIEW_SIGNING_KEY", ""), patch.object(
            api, "PUBLIC_API_BASE_URL", "https://clips.example"
        ):
            self.assertIsNone(api.make_preview_url("a" * 32))
        with patch.object(api, "PREVIEW_SIGNING_KEY", "s" * 48), patch.object(
            api, "PUBLIC_API_BASE_URL", "https://clips.example"
        ):
            self.assertIn("/api/v1/jobs/", api.make_preview_url("a" * 32))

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

    def test_interrupted_youtube_publish_is_not_automatically_retried(self):
        job_id = "interrupted-publish-test"
        with api.connect() as connection:
            connection.execute(
                "INSERT OR REPLACE INTO jobs(id, status, source_name, notion_page_id) VALUES (?, ?, ?, ?)",
                (job_id, "publishing", "ready.mp4", "12345678123412341234123456789abc"),
            )

        with patch.object(api, "sync_notion_safely") as sync:
            recovered = api.recover_interrupted_jobs()

        self.assertNotIn(job_id, {item[0] for item in recovered})
        with api.connect() as connection:
            row = connection.execute(
                "SELECT status, error FROM jobs WHERE id=?", (job_id,)
            ).fetchone()
        self.assertEqual(row["status"], "failed")
        self.assertIn("Check the destination YouTube channel", row["error"])
        sync.assert_called_once()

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
