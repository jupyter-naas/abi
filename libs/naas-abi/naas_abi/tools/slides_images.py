"""Pictures for Nexus Slides decks: found on the web, checked, saved to the drive.

The Slides agent's picture tools (``find_images``, ``save_image``,
``resolve_person_portrait``) use these helpers. Every request goes through
``naas_abi_core.utils.outbound`` (public addresses only, redirects included), a
download is checked to decode as a picture of slide size, and nothing here touches a
deck: a saved picture is a drive path the agent writes into an image slot.
"""

from __future__ import annotations

import hashlib
import html as html_lib
import json
import mimetypes
import re
import struct
import unicodedata
from typing import Any
from urllib.parse import urljoin, urlparse

from naas_abi_core.utils import outbound

_REMOTE_IMAGE_MAX_BYTES = 5 * 1024 * 1024
_REMOTE_IMAGE_TIMEOUT_SECONDS = 20
_MIN_IMAGE_LONG_SIDE = 800
_MIN_IMAGE_AREA = 350_000
_IMAGE_EXTENSIONS = {
    "image/jpeg": ".jpg",
    "image/png": ".png",
    "image/webp": ".webp",
    "image/gif": ".gif",
    "image/svg+xml": ".svg",
}
_PROFILE_FETCH_MAX_BYTES = 200_000
_PROFILE_FETCH_TIMEOUT_SECONDS = 15
_HTML_ATTR_RE = re.compile(
    r"""([:\w-]+)\s*=\s*([\"'])(.*?)\2""", re.IGNORECASE | re.DOTALL
)
_PROFILE_META_RE = re.compile(r"<meta\b[^>]*>", re.IGNORECASE | re.DOTALL)
_PROFILE_IMAGE_RE = re.compile(r"<img\b[^>]*>", re.IGNORECASE | re.DOTALL)
_PROFILE_JSONLD_RE = re.compile(
    r"<script\b[^>]*type\s*=\s*[\"']application/ld\+json[\"'][^>]*>(.*?)</script>",
    re.IGNORECASE | re.DOTALL,
)
_PORTRAIT_TERMS = (
    "portrait",
    "profile",
    "headshot",
    "contact",
    "people",
    "person",
    "team",
    "photograph",
    "photo",
)
_NON_PORTRAIT_TERMS = ("logo", "icon", "banner", "hero", "og-image", "social")


def _normalise_person_name(value: str) -> str:
    decomposed = unicodedata.normalize("NFKD", value or "")
    ascii_name = decomposed.encode("ascii", "ignore").decode("ascii")
    return re.sub(r"[^a-z0-9]+", " ", ascii_name.casefold()).strip()


def _html_attrs(tag: str) -> dict[str, str]:
    return {
        name.casefold(): html_lib.unescape(value).strip()
        for name, _quote, value in _HTML_ATTR_RE.findall(tag)
    }


def _add_profile_image_candidate(
    candidates: list[tuple[int, str, str]],
    seen: set[str],
    raw_url: str,
    base_url: str,
    score: int,
    source: str,
    person_name: str,
) -> None:
    candidate = urljoin(base_url, html_lib.unescape((raw_url or "").strip()))
    parsed = urlparse(candidate)
    if parsed.scheme.lower() not in {"http", "https"} or not parsed.netloc:
        return
    if candidate in seen:
        return
    lowered = candidate.casefold()
    if any(term in lowered for term in _NON_PORTRAIT_TERMS):
        score -= 35
    if any(term in lowered for term in _PORTRAIT_TERMS):
        score += 20
    name_tokens = [
        token for token in _normalise_person_name(person_name).split() if token
    ]
    if name_tokens and sum(token in lowered for token in name_tokens) >= 2:
        score += 30
    seen.add(candidate)
    candidates.append((score, candidate, source))


def _extract_profile_portrait_candidates(
    html: str, profile_url: str, person_name: str
) -> list[dict[str, str]]:
    """Extract ranked image URLs from profile metadata without guessing CDN paths."""
    candidates: list[tuple[int, str, str]] = []
    seen: set[str] = set()
    for tag in _PROFILE_META_RE.findall(html or ""):
        attrs = _html_attrs(tag)
        marker = (attrs.get("property") or attrs.get("name") or "").casefold()
        if marker in {"og:image", "og:image:url"}:
            _add_profile_image_candidate(
                candidates,
                seen,
                attrs.get("content", ""),
                profile_url,
                100,
                marker,
                person_name,
            )
        elif marker == "twitter:image":
            _add_profile_image_candidate(
                candidates,
                seen,
                attrs.get("content", ""),
                profile_url,
                90,
                marker,
                person_name,
            )

    for tag in _PROFILE_IMAGE_RE.findall(html or ""):
        attrs = _html_attrs(tag)
        alt = attrs.get("alt", "").casefold()
        for attr_name, score in (
            ("src", 55),
            ("data-src", 52),
            ("data-lazy-src", 50),
        ):
            raw_url = attrs.get(attr_name, "")
            if raw_url:
                _add_profile_image_candidate(
                    candidates,
                    seen,
                    raw_url,
                    profile_url,
                    score + (20 if any(term in alt for term in _PORTRAIT_TERMS) else 0),
                    f"img:{attr_name}",
                    person_name,
                )
        srcset = attrs.get("srcset", "")
        if srcset:
            first_url = srcset.split(",", 1)[0].strip().split(" ", 1)[0]
            _add_profile_image_candidate(
                candidates, seen, first_url, profile_url, 48, "img:srcset", person_name
            )

    def collect_json_images(value: Any) -> list[str]:
        if isinstance(value, dict):
            found: list[str] = []
            for key, nested in value.items():
                if str(key).casefold() == "image":
                    if isinstance(nested, str):
                        found.append(nested)
                    elif isinstance(nested, dict):
                        found.extend(collect_json_images(nested))
                    elif isinstance(nested, list):
                        found.extend(item for item in nested if isinstance(item, str))
                else:
                    found.extend(collect_json_images(nested))
            return found
        if isinstance(value, list):
            found = []
            for nested in value:
                found.extend(collect_json_images(nested))
            return found
        return []

    for block in _PROFILE_JSONLD_RE.findall(html or ""):
        try:
            payload = json.loads(html_lib.unescape(block.strip()))
        except (json.JSONDecodeError, TypeError):
            continue
        for image_url in collect_json_images(payload):
            _add_profile_image_candidate(
                candidates,
                seen,
                image_url,
                profile_url,
                80,
                "json-ld:image",
                person_name,
            )

    candidates.sort(key=lambda item: item[0], reverse=True)
    return [
        {"image_url": image_url, "source": source, "score": str(score)}
        for score, image_url, source in candidates
        if score > 0
    ]


def _fetch_public_profile_page(url: str) -> dict[str, str]:
    """Fetch raw public HTML for image metadata through the guarded client."""
    parsed = urlparse((url or "").strip())
    if parsed.scheme.lower() not in {"http", "https"} or not parsed.netloc:
        return {"error": "Profile URL must be an absolute http(s) URL."}
    try:
        response = outbound.fetch(
            url,
            headers={
                "Accept": "text/html,application/xhtml+xml",
                "User-Agent": "Nexus Slides portrait resolver/1.0",
            },
            max_bytes=_PROFILE_FETCH_MAX_BYTES,
            timeout=_PROFILE_FETCH_TIMEOUT_SECONDS,
        )
    except outbound.OutboundRefused as exc:
        return {"error": f"Profile URL is not public: {exc}."}
    except outbound.OutboundError as exc:
        return {"error": f"Unable to fetch profile page: {exc}"}
    if response.status_code >= 400:
        return {"error": f"Unable to fetch profile page: HTTP {response.status_code}"}
    if response.truncated:
        return {"error": "Profile page exceeds the 200 KB safety limit."}
    raw = response.content
    content_type = response.headers.get("content-type", "")
    final_url = response.url
    if "html" not in content_type.casefold() and not raw.lstrip().startswith(b"<"):
        return {"error": "Profile URL did not return an HTML page."}
    charset_match = re.search(r"charset\s*=\s*([\w.-]+)", content_type, re.IGNORECASE)
    charset = charset_match.group(1) if charset_match else "utf-8"
    try:
        text = raw.decode(charset, errors="replace")
    except (LookupError, UnicodeDecodeError):
        text = raw.decode("utf-8", errors="replace")
    return {"html": text, "final_url": final_url}


def _resolve_person_portrait(person_name: str, profile_url: str = "") -> dict[str, Any]:
    """Resolve a named person's direct public portrait URL."""
    name = (person_name or "").strip()
    if not name:
        return {"error": "person_name must be a non-empty full name."}
    source_url = (profile_url or "").strip()
    if not source_url:
        return {
            "error": (
                f"No profile URL was provided for {name}. Provide the public profile URL "
                "returned by web_search, not a direct image URL."
            )
        }
    page = _fetch_public_profile_page(source_url)
    if page.get("error"):
        return page
    options = _extract_profile_portrait_candidates(
        page.get("html", ""), page.get("final_url", source_url), name
    )
    if not options:
        return {
            "error": (
                f"No direct portrait image metadata was found on the public profile page for {name}. "
                "Use an approved direct image URL or attach the photo."
            )
        }
    best = options[0]
    return {
        "person_name": name,
        "image_url": best["image_url"],
        "profile_url": page.get("final_url", source_url),
        "source": best["source"],
        "candidates": options[:5],
        "next": "Pass image_url to save_image: it downloads and checks the picture.",
    }


def _image_payload_is_valid(payload: bytes, media_type: str) -> bool:
    """Reject successful HTML/error pages masquerading as image responses."""
    if not payload or not media_type.startswith("image/"):
        return False
    if media_type == "image/jpeg":
        return payload.startswith(b"\xff\xd8\xff")
    if media_type == "image/png":
        return payload.startswith(b"\x89PNG\r\n\x1a\n")
    if media_type == "image/gif":
        return payload.startswith((b"GIF87a", b"GIF89a"))
    if media_type == "image/webp":
        return payload[:4] == b"RIFF" and payload[8:12] == b"WEBP"
    if media_type == "image/svg+xml":
        head = payload[:4096].decode("utf-8", "ignore").lstrip("\ufeff \t\r\n")
        return bool(re.match(r"(?is)<(?:\?xml[^>]*>\s*)?<svg\b", head))
    return False


def _image_dimensions(payload: bytes, media_type: str) -> tuple[int, int] | None:
    """Read pixel dimensions from common image formats without Pillow."""
    try:
        if media_type == "image/png" and len(payload) >= 24:
            return struct.unpack(">II", payload[16:24])
        if media_type == "image/gif" and len(payload) >= 10:
            return struct.unpack("<HH", payload[6:10])
        if media_type == "image/webp" and len(payload) >= 30:
            chunk = payload[12:16]
            if chunk == b"VP8X":
                width = 1 + int.from_bytes(payload[24:27], "little")
                height = 1 + int.from_bytes(payload[27:30], "little")
                return width, height
        if media_type == "image/jpeg" and payload.startswith(b"\xff\xd8\xff"):
            offset = 2
            sof_markers = (
                set(range(0xC0, 0xC4))
                | set(range(0xC5, 0xC8))
                | set(range(0xC9, 0xCC))
                | set(range(0xCD, 0xD0))
            )
            while offset + 9 <= len(payload):
                if payload[offset] != 0xFF:
                    offset += 1
                    continue
                while offset < len(payload) and payload[offset] == 0xFF:
                    offset += 1
                if offset >= len(payload):
                    break
                marker = payload[offset]
                offset += 1
                if marker in {0xD8, 0xD9}:
                    continue
                if marker == 0xDA or offset + 2 > len(payload):
                    break
                segment_length = struct.unpack(">H", payload[offset : offset + 2])[0]
                if segment_length < 2 or offset + segment_length > len(payload):
                    break
                if marker in sof_markers and segment_length >= 7:
                    height, width = struct.unpack(
                        ">HH", payload[offset + 3 : offset + 7]
                    )
                    return width, height
                offset += segment_length
        if media_type == "image/svg+xml":
            head = payload[:4096].decode("utf-8", "ignore")
            viewbox = re.search(
                r"\bviewBox\s*=\s*[\"']\s*[-\d.]+\s+[-\d.]+\s+([\d.]+)\s+([\d.]+)",
                head,
                re.IGNORECASE,
            )
            if viewbox:
                return round(float(viewbox.group(1))), round(float(viewbox.group(2)))
            width = re.search(r"\bwidth\s*=\s*[\"']\s*([\d.]+)", head, re.IGNORECASE)
            height = re.search(r"\bheight\s*=\s*[\"']\s*([\d.]+)", head, re.IGNORECASE)
            if width and height:
                return round(float(width.group(1))), round(float(height.group(1)))
    except (IndexError, struct.error, ValueError, OverflowError):
        return None
    return None


def _image_quality_score(
    image: dict[str, Any], expected_aspect_ratio: float | None = None
) -> float:
    """Score a validated image for deck use, rewarding size and crop fit."""
    width = int(image.get("width") or 0)
    height = int(image.get("height") or 0)
    if not width or not height:
        return 1.0 if image.get("media_type") == "image/svg+xml" else -1.0
    area = width * height
    if max(width, height) < _MIN_IMAGE_LONG_SIDE or area < _MIN_IMAGE_AREA:
        return -1.0
    score = min(area / 1_000_000, 12.0) + min(max(width, height) / 1600, 4.0)
    if expected_aspect_ratio and expected_aspect_ratio > 0:
        actual = width / height
        score -= min(abs(actual - expected_aspect_ratio) * 3.0, 6.0)
    return score


def _download_remote_image(url: str) -> dict[str, Any]:
    """Download one remote image and return validated bytes plus a stable name."""
    parsed = urlparse((url or "").strip())
    if parsed.scheme.lower() not in {"http", "https"} or not parsed.netloc:
        return {"error": "Image URL must be an absolute http(s) URL."}
    try:
        response = outbound.fetch(
            url,
            headers={
                "Accept": "image/avif,image/webp,image/apng,image/svg+xml,image/*;q=0.8",
                "User-Agent": "Nexus Slides image asset fetcher/1.0",
            },
            max_bytes=_REMOTE_IMAGE_MAX_BYTES,
            timeout=_REMOTE_IMAGE_TIMEOUT_SECONDS,
        )
    except outbound.OutboundRefused as exc:
        return {"error": f"Image URL is not public: {exc}."}
    except outbound.OutboundError as exc:
        return {"error": f"Unable to download image URL: {exc}"}
    if response.status_code >= 400:
        return {"error": f"Unable to download image URL: HTTP {response.status_code}"}
    if response.truncated:
        return {"error": "Remote image exceeds the 5 MB safety limit."}
    declared = response.content_type
    final_url = response.url
    payload = response.content
    media_type = declared
    if media_type not in _IMAGE_EXTENSIONS:
        guessed = mimetypes.guess_type(urlparse(final_url).path)[0] or ""
        media_type = guessed.lower()
    if not _image_payload_is_valid(payload, media_type):
        return {
            "error": (
                "Remote URL did not return a supported, decodable image. "
                f"Received content type {declared or 'unknown'} after redirect."
            )
        }
    dimensions = _image_dimensions(payload, media_type)
    if dimensions:
        width, height = dimensions
        if (
            max(width, height) < _MIN_IMAGE_LONG_SIDE
            or width * height < _MIN_IMAGE_AREA
        ):
            return {
                "error": (
                    "Remote image is too small for a slide: "
                    f"{width}x{height}px; minimum is {_MIN_IMAGE_LONG_SIDE}px on the long side."
                )
            }
    else:
        width, height = 0, 0
    digest = hashlib.sha256(payload).hexdigest()[:16]
    return {
        "bytes": payload,
        "media_type": media_type,
        "filename": f"ai-{digest}{_IMAGE_EXTENSIONS[media_type]}",
        "final_url": final_url,
        "width": width,
        "height": height,
    }


def _search_remote_images(
    query: str, max_results: int = 8
) -> list[dict[str, str]] | dict[str, str]:
    """Search for direct image URLs using the installed DuckDuckGo backend."""
    search_query = (query or "").strip()
    if not search_query:
        return {"error": "Image search query must be non-empty."}
    limit = min(max(1, int(max_results)), 12)
    rows: list[dict[str, Any]] = []
    try:
        from ddgs import DDGS

        rows = list(DDGS().images(search_query, max_results=limit))
    except ImportError:
        try:
            from duckduckgo_search import DDGS as LegacyDDGS

            rows = list(LegacyDDGS().images(keywords=search_query, max_results=limit))
        except ImportError:
            return {"error": "Image search requires the 'ddgs' package."}
        except Exception as exc:  # noqa: BLE001
            return {"error": f"Image search failed: {exc}"}
    except Exception as exc:  # noqa: BLE001
        return {"error": f"Image search failed: {exc}"}

    candidates: list[dict[str, str]] = []
    seen: set[str] = set()
    for row in rows:
        if not isinstance(row, dict):
            continue
        # Thumbnails are often low-resolution proxy files. The image search
        # backend's original ``image`` URL is the only acceptable candidate.
        image_url = row.get("image") or ""
        if not isinstance(image_url, str) or image_url in seen:
            continue
        parsed = urlparse(image_url)
        if parsed.scheme.lower() not in {"http", "https"} or not parsed.netloc:
            continue
        seen.add(image_url)
        candidates.append(
            {
                "image_url": image_url,
                "title": str(row.get("title") or ""),
                "source_url": str(row.get("url") or row.get("source") or ""),
                "width": str(row.get("width") or ""),
                "height": str(row.get("height") or ""),
            }
        )
    return candidates
