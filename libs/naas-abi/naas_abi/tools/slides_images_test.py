"""Pictures for decks: downloaded and checked, searched, a person's portrait."""

from __future__ import annotations

import sys
from types import SimpleNamespace

from naas_abi.tools.slides_images import (
    _download_remote_image,
    _extract_profile_portrait_candidates,
    _image_dimensions,
    _resolve_person_portrait,
    _search_remote_images,
)


def _fetched(url: str, content_type: str, body: bytes):
    from naas_abi_core.utils.outbound import FetchedResponse

    return FetchedResponse(
        url=url,
        status_code=200,
        headers={"content-type": content_type},
        content=body,
        truncated=False,
    )


def test_download_remote_image_rejects_html_returned_with_http_200(monkeypatch):
    monkeypatch.setattr(
        "naas_abi_core.utils.outbound.fetch",
        lambda *_args, **_kwargs: _fetched(
            "https://images.example/photo", "text/html", b"<html>blocked</html>"
        ),
    )
    result = _download_remote_image("https://images.example/photo")
    assert "error" in result
    assert "supported" in result["error"]


def test_download_remote_image_returns_stable_local_asset_name(monkeypatch):
    payload = b"\x89PNG\r\n\x1a\nvalid-png"
    monkeypatch.setattr(
        "naas_abi_core.utils.outbound.fetch",
        lambda *_args, **_kwargs: _fetched(
            "https://images.example/photo.png", "image/png", payload
        ),
    )
    result = _download_remote_image("https://images.example/photo.png")
    assert result["bytes"] == payload
    assert result["media_type"] == "image/png"
    assert result["filename"].startswith("ai-")
    assert result["filename"].endswith(".png")


def test_a_picture_too_small_for_a_slide_is_refused(monkeypatch):
    payload = (
        b"\x89PNG\r\n\x1a\n"
        + b"\x00\x00\x00\rIHDR"
        + (320).to_bytes(4, "big")
        + (200).to_bytes(4, "big")
    )
    monkeypatch.setattr(
        "naas_abi_core.utils.outbound.fetch",
        lambda *_args, **_kwargs: _fetched(
            "https://images.example/s.png", "image/png", payload
        ),
    )
    result = _download_remote_image("https://images.example/s.png")
    assert "too small" in result["error"]


def test_image_dimensions_reads_png_header():
    payload = (
        b"\x89PNG\r\n\x1a\n"
        + b"\x00\x00\x00\rIHDR"
        + (1600).to_bytes(4, "big")
        + (900).to_bytes(4, "big")
    )
    assert _image_dimensions(payload, "image/png") == (1600, 900)


def test_search_remote_images_ignores_thumbnail_only_results(monkeypatch):
    class FakeDDGS:
        def images(self, _query, **_kwargs):
            return [
                {"thumbnail": "https://images.example/low.jpg"},
                {
                    "image": "https://images.example/original.jpg",
                    "title": "Original photo",
                },
            ]

    monkeypatch.setitem(sys.modules, "ddgs", SimpleNamespace(DDGS=FakeDDGS))
    result = _search_remote_images("electric mobility")
    assert result == [
        {
            "image_url": "https://images.example/original.jpg",
            "title": "Original photo",
            "source_url": "",
            "width": "",
            "height": "",
        }
    ]


def test_extract_profile_portrait_candidates_prefers_og_image():
    html = """
    <html><head>
      <meta property="og:image" content="/media/alex-morgan.jpg">
      <meta name="twitter:image" content="/media/social-card.jpg">
    </head><body>
      <img alt="Alex Morgan portrait" src="/media/portrait-thumb.jpg">
    </body></html>
    """
    candidates = _extract_profile_portrait_candidates(
        html, "https://profiles.example/people/alex-morgan", "Alex Morgan"
    )
    assert candidates
    assert (
        candidates[0]["image_url"] == "https://profiles.example/media/alex-morgan.jpg"
    )
    assert candidates[0]["source"] == "og:image"


def test_resolve_person_portrait_extracts_public_profile_image(monkeypatch):
    monkeypatch.setattr(
        "naas_abi.tools.slides_images._fetch_public_profile_page",
        lambda url: {
            "final_url": url,
            "html": '<meta property="og:image" content="/people/alex-morgan.jpg">',
        },
    )
    result = _resolve_person_portrait(
        "Alex Morgan", "https://profiles.example/people/alex-morgan"
    )
    assert result["image_url"] == "https://profiles.example/people/alex-morgan.jpg"
    assert result["source"] == "og:image"
    assert "save_image" in result["next"]


def test_resolve_person_portrait_does_not_guess_when_person_is_unknown():
    result = _resolve_person_portrait("Unknown Person")
    assert "error" in result
    assert "profile URL" in result["error"]
