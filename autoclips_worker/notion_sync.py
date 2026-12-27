import json
import os
import re
import urllib.error
import urllib.request
from urllib.parse import quote

NOTION_TOKEN = os.getenv("NOTION_API_TOKEN", "").strip()
NOTION_VERSION = os.getenv("NOTION_API_VERSION", "2022-06-28").strip()
PAGE_ID_PATTERN = re.compile(r"^[0-9a-fA-F]{32}$")


def normalize_page_id(page_id: str) -> str:
    normalized = page_id.replace("-", "").strip()
    if not PAGE_ID_PATTERN.fullmatch(normalized):
        raise ValueError("Invalid Notion page ID.")
    return normalized


def update_notion_page(
    page_id: str,
    status: str,
    *,
    preview_url: str | None = None,
    note: str | None = None,
    rights_confirmed: bool = False,
) -> None:
    """Update only the AutoClips status, preview URL, and notes properties."""
    if not NOTION_TOKEN:
        return

    page_id = normalize_page_id(page_id)
    properties = {
        "الحالة": {"status": {"name": status}},
    }
    if rights_confirmed:
        properties["تأكيد الحقوق"] = {"checkbox": True}
    if preview_url is not None:
        properties["رابط المعاينة"] = {"url": preview_url}
    if note is not None:
        properties["ملاحظات / الخطأ"] = {
            "rich_text": [{"type": "text", "text": {"content": note[:1800]}}]
        }

    body = json.dumps({"properties": properties}).encode("utf-8")
    request = urllib.request.Request(
        f"https://api.notion.com/v1/pages/{quote(page_id)}",
        data=body,
        method="PATCH",
        headers={
            "Authorization": f"Bearer {NOTION_TOKEN}",
            "Notion-Version": NOTION_VERSION,
            "Content-Type": "application/json",
        },
    )
    try:
        with urllib.request.urlopen(request, timeout=15) as response:
            if response.status < 200 or response.status >= 300:
                raise RuntimeError(f"Notion returned HTTP {response.status}.")
    except urllib.error.HTTPError as exc:
        raise RuntimeError(f"Notion page update failed with HTTP {exc.code}.") from None
    except urllib.error.URLError:
        raise RuntimeError("Notion page update could not reach the API.") from None
