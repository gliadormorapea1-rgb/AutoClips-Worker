import json
import os
import re
import urllib.error
import urllib.request
from urllib.parse import quote, urlparse, parse_qs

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
    reset_publish_decision: bool = False,
    youtube_url: str | None = None,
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
    if reset_publish_decision:
        properties["قرار النشر"] = {"select": {"name": "لم تتم المراجعة"}}
    if youtube_url is not None:
        properties["رابط YouTube"] = {"url": youtube_url}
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



def get_notion_publish_approval(
    page_id: str,
    job_id: str,
    verify_preview_token,
) -> bool:
    """Require explicit rights and approval for the exact preview URL on this job."""
    if not NOTION_TOKEN:
        raise RuntimeError("Notion integration is not configured.")

    page_id = normalize_page_id(page_id)
    request = urllib.request.Request(
        f"https://api.notion.com/v1/pages/{quote(page_id)}",
        method="GET",
        headers={
            "Authorization": f"Bearer {NOTION_TOKEN}",
            "Notion-Version": NOTION_VERSION,
        },
    )
    try:
        with urllib.request.urlopen(request, timeout=15) as response:
            page = json.loads(response.read().decode("utf-8"))
    except urllib.error.HTTPError as exc:
        raise RuntimeError(f"Notion approval check failed with HTTP {exc.code}.") from None
    except urllib.error.URLError:
        raise RuntimeError("Notion approval check could not reach the API.") from None

    properties = page.get("properties", {})
    rights = properties.get("تأكيد الحقوق", {}).get("checkbox") is True
    decision = (
        properties.get("قرار النشر", {}).get("select") or {}
    ).get("name")
    preview_url = properties.get("رابط المعاينة", {}).get("url") or ""

    parsed = urlparse(preview_url)
    query = parse_qs(parsed.query)
    token = (query.get("token") or [""])[0]
    expected_path = f"/api/v1/jobs/{job_id}/preview"

    if not rights or decision != "موافقة صريحة":
        return False
    if parsed.path.rstrip("/") != expected_path:
        return False
    if not verify_preview_token(job_id, token):
        return False
    return True
