"""Free Wikimedia Commons image search client for real-world technical photos."""

from __future__ import annotations

import html
import re
import time
from typing import Any

import httpx

WIKIMEDIA_API_URL = "https://commons.wikimedia.org/w/api.php"
WIKIPEDIA_API_URL = "https://en.wikipedia.org/w/api.php"
WIKIMEDIA_USER_AGENT = "StudyBuddyECE/1.0 (https://github.com/gpreethish08/ai-voice-assistant; educational-app)"
ALLOWED_MIMES = {"image/jpeg", "image/png", "image/webp"}
BITMAP_EXT_RE = re.compile(r"\.(jpe?g|png|webp)(?:$|[?#])", re.IGNORECASE)


def _strip_html(raw: str | None) -> str:
    if not raw:
        return ""
    text = re.sub(r"<[^>]+>", " ", str(raw))
    text = html.unescape(text)
    return re.sub(r"\s+", " ", text).strip()


def _query_commons(query: str, bitmap_only: bool) -> list[dict[str, Any]]:
    search_q = f"{query.strip()} filetype:bitmap" if bitmap_only else query.strip()
    params = {
        "action": "query",
        "generator": "search",
        "gsrsearch": search_q,
        "gsrnamespace": "6",
        "gsrlimit": "8",
        "prop": "imageinfo",
        "iiprop": "url|extmetadata|mime|size",
        "iiurlwidth": "960",
        "format": "json",
        "redirects": "1",
    }
    headers = {"User-Agent": WIKIMEDIA_USER_AGENT, "Accept": "application/json"}
    with httpx.Client(timeout=12.0, follow_redirects=True) as client:
        for attempt in range(3):
            resp = client.get(WIKIMEDIA_API_URL, params=params, headers=headers)
            resp.raise_for_status()
            data = resp.json()
            err = data.get("error") or {}
            if err.get("code") == "cirrussearch-too-busy-error" and attempt < 2:
                time.sleep(0.5 * (attempt + 1))
                continue
            pages = (data.get("query") or {}).get("pages") or {}
            return list(pages.values())
    return []


def _query_wikipedia_photo(query: str) -> dict[str, str] | None:
    """Fallback to English Wikipedia article pageimage when Commons CirrusSearch is busy."""
    params = {
        "action": "query",
        "generator": "search",
        "gsrsearch": query.strip(),
        "gsrlimit": "4",
        "prop": "pageimages|info",
        "piprop": "thumbnail|name",
        "pithumbsize": "960",
        "inprop": "url",
        "format": "json",
        "redirects": "1",
    }
    headers = {"User-Agent": WIKIMEDIA_USER_AGENT, "Accept": "application/json"}
    try:
        with httpx.Client(timeout=10.0, follow_redirects=True) as client:
            resp = client.get(WIKIPEDIA_API_URL, params=params, headers=headers)
            resp.raise_for_status()
            data = resp.json()
    except Exception:
        return None

    pages = list(((data.get("query") or {}).get("pages") or {}).values())
    pages.sort(key=lambda p: int(p.get("index") or 99))
    for page in pages:
        page_image_name = str(page.get("pageimage") or "").strip()
        low_name = page_image_name.lower()
        if low_name.endswith(".svg") or "logo" in low_name or "icon" in low_name:
            continue
        thumb = page.get("thumbnail") or {}
        img_url = str(thumb.get("source") or "").strip()
        if not img_url.startswith("https://") or not BITMAP_EXT_RE.search(img_url):
            continue
        w = int(thumb.get("width") or 0)
        h = int(thumb.get("height") or 0)
        if w < 180 or h < 120:
            continue
        src_url = (
            f"https://commons.wikimedia.org/wiki/File:{page_image_name.replace(' ', '_')}"
            if page_image_name
            else str(page.get("fullurl") or img_url)
        )
        title = str(page.get("title") or query).strip()
        return {
            "title": title,
            "url": img_url,
            "source_url": src_url,
            "credit": "Wikimedia Commons / Wikipedia",
            "license": "Open License (see source)",
            "license_url": src_url,
        }
    return None


def _score_candidate(page: dict[str, Any], info: dict[str, Any], tokens: list[str]) -> float:
    title = str(page.get("title") or "").lower()
    meta = info.get("extmetadata") or {}
    obj_name = _strip_html((meta.get("ObjectName") or {}).get("value")).lower()
    desc = _strip_html((meta.get("ImageDescription") or {}).get("value")).lower()
    haystack = f"{title} {obj_name} {desc}"

    score = 0.0
    for tok in tokens:
        if tok in title:
            score += 4.0
        elif tok in obj_name:
            score += 3.0
        elif tok in haystack:
            score += 1.0

    w = int(info.get("width") or 0)
    h = int(info.get("height") or 0)
    if w >= 400 and h >= 250:
        score += 2.0
    if "logo" in title or "icon" in title or "diagram" in title or "schematic" in title:
        score -= 2.5
    if info.get("mime") == "image/jpeg":
        score += 1.0
    return score


def search_wikimedia_image(query: str) -> dict[str, str] | None:
    """Return best Wikimedia Commons raster photo with title, credit, and license link."""
    q = (query or "").strip()
    if not q:
        return None

    pages = _query_commons(q, bitmap_only=True)
    if not pages:
        pages = _query_commons(q, bitmap_only=False)

    tokens = [t for t in re.findall(r"[a-z0-9]+", q.lower()) if len(t) >= 2]
    best_item: tuple[float, dict[str, str]] | None = None

    for page in pages:
        infos = page.get("imageinfo") or []
        if not infos:
            continue
        info = infos[0]
        mime = str(info.get("mime") or "").lower()
        if mime not in ALLOWED_MIMES:
            continue
        w = int(info.get("width") or 0)
        h = int(info.get("height") or 0)
        if w < 180 or h < 120:
            continue

        img_url = str(info.get("thumburl") or info.get("url") or "").strip()
        src_url = str(info.get("descriptionurl") or "").strip()
        if not img_url.startswith("https://") or not src_url.startswith("https://"):
            continue

        meta = info.get("extmetadata") or {}
        raw_title = str(page.get("title") or "").replace("File:", "", 1)
        clean_title = re.sub(r"\.[A-Za-z0-9]{2,5}$", "", raw_title).replace("_", " ").strip()
        obj_name = _strip_html((meta.get("ObjectName") or {}).get("value"))
        display_title = obj_name if obj_name and len(obj_name) <= 90 else clean_title

        artist = _strip_html((meta.get("Artist") or {}).get("value")) or "Wikimedia Commons contributor"
        if len(artist) > 70:
            artist = artist[:67].rstrip() + "..."
        lic = _strip_html((meta.get("LicenseShortName") or {}).get("value")) or "Wikimedia Commons"
        lic_url = str((meta.get("LicenseUrl") or {}).get("value") or "").strip()
        if not lic_url.startswith(("https://", "http://")):
            lic_url = src_url

        item = {
            "title": display_title or q,
            "url": img_url,
            "source_url": src_url,
            "credit": artist,
            "license": lic,
            "license_url": lic_url,
        }
        score = _score_candidate(page, info, tokens)
        if best_item is None or score > best_item[0]:
            best_item = (score, item)

    if best_item:
        return best_item[1]
    return _query_wikipedia_photo(q)
