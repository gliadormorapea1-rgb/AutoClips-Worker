import json
import unittest
from unittest.mock import MagicMock, patch

from autoclips_worker import api
from autoclips_worker.notion_sync import get_notion_publish_approval


class NotionPublishApprovalTests(unittest.TestCase):
    def _mock_page(self, decision):
        job_id = "c" * 32
        with patch.object(api, "PREVIEW_SIGNING_KEY", "p" * 48), patch.object(
            api, "PUBLIC_API_BASE_URL", "https://clips.example"
        ):
            preview_url = api.make_preview_url(job_id)
            page = {
                "properties": {
                    "تأكيد الحقوق": {"checkbox": True},
                    "قرار النشر": {"select": {"name": decision}},
                    "رابط المعاينة": {"url": preview_url},
                }
            }
            response = MagicMock()
            response.__enter__.return_value.read.return_value = json.dumps(page).encode()
            with patch("autoclips_worker.notion_sync.NOTION_TOKEN", "secret"), patch(
                "autoclips_worker.notion_sync.urllib.request.urlopen",
                return_value=response,
            ):
                return get_notion_publish_approval(
                    "12345678123412341234123456789abc",
                    job_id,
                    api.verify_preview_token,
                )

    def test_requires_explicit_approval_for_exact_signed_preview(self):
        self.assertTrue(self._mock_page("موافقة صريحة"))

    def test_blocks_page_without_explicit_approval(self):
        self.assertFalse(self._mock_page("لم تتم المراجعة"))


if __name__ == "__main__":
    unittest.main()
