from __future__ import annotations

from datetime import UTC, datetime
from types import SimpleNamespace
from unittest.mock import MagicMock

import pytest

from naas_abi_core.services.agent_session.paste_files import (
    DEFAULT_MAX_FILE_BYTES,
    clean_name,
    content_type_ok,
    file_uri,
    link_in_folder,
    max_file_bytes_of,
    new_file_id,
    resource_link,
)

NOW = datetime(2026, 12, 7, 10, 30, 5, tzinfo=UTC)
FOLDER = "/sandbox/.pastes/s-1"


@pytest.mark.parametrize(
    ("name", "content_type", "clean"),
    [
        ("report.pdf", "application/pdf", "report.pdf"),
        ("My Report (final).pdf", None, "My-Report--final-.pdf"),
        ("../../etc/passwd", None, "etc-passwd"),
        (".bashrc", "text/plain", "bashrc"),
        ("-rf", None, "rf"),
        ("café 100%.md", "text/markdown", "caf--100-.md"),
        ("a$(id)`x`.sh", None, "a--id--x-.sh"),
        ("", None, "file"),
        ("...", None, "file"),
        (".", None, "file"),
        ("x" * 200 + ".txt", None, "x" * 80 + ".txt"),
        ("a." + "b" * 20, None, "a." + "b" * 12),
        ("no-extension", None, "no-extension"),
        ("Screenshot 2026.PNG", "image/png", "pasted-20261207-103005.png"),
        ("image", "image/jpeg", "pasted-20261207-103005.jpg"),
        ("logo.svg", "image/svg+xml", "pasted-20261207-103005.svg"),
        ("shot.webp", "IMAGE/WEBP; q=1", "pasted-20261207-103005.webp"),
        ("odd.heic", "image/x.odd-type", "pasted-20261207-103005.heic"),
        ("", "image/x.odd-type", "pasted-20261207-103005.img"),
    ],
)
def test_clean_name(name, content_type, clean):
    assert clean_name(name, content_type, NOW) == clean


def test_content_type_is_bounded():
    assert content_type_ok("Text/Plain; charset=utf-8") == "text/plain"
    for bad in (None, "", "text", "text/", "a b/c", "x/" + "y" * 200, "text/pl ain"):
        assert content_type_ok(bad) is None


def test_a_link_is_kept_only_in_its_folder():
    file_id = new_file_id()
    assert len(file_id) == 12 and int(file_id, 16) >= 0
    link = resource_link(
        f"{FOLDER}/{file_id}/a+b@c=d,e.txt", "a+b@c=d,e.txt", "text/plain", 3
    )
    assert link["uri"] == f"file://{FOLDER}/{file_id}/a+b@c=d,e.txt"
    assert link_in_folder(link, FOLDER, 10) == link
    assert link_in_folder(link, FOLDER + "/", 10) == link
    assert link_in_folder(link, None, 10) is None
    assert link_in_folder(link, "/sandbox/.pastes/s-2", 10) is None
    assert link_in_folder({**link, "size": 11}, FOLDER, 10) is None
    assert link_in_folder({**link, "size": True}, FOLDER, 10) is None
    assert link_in_folder({**link, "size": -1}, FOLDER, 10) is None
    assert link_in_folder({**link, "name": "b.txt"}, FOLDER, 10) is None
    assert link_in_folder({**link, "mimeType": "Text/Plain"}, FOLDER, 10) is None
    assert link_in_folder({**link, "annotations": {}}, FOLDER, 10) is None
    newline = {**link, "uri": link["uri"] + "\n", "name": link["name"] + "\n"}
    assert link_in_folder(newline, FOLDER, 10) is None
    no_size = {k: v for k, v in link.items() if k not in ("size", "mimeType")}
    assert link_in_folder(no_size, FOLDER, 10) == no_size
    for uri in (
        f"file://{FOLDER}/{file_id}/../a.txt",
        f"file://{FOLDER}/{file_id[:-1]}/a+b@c=d,e.txt",
        f"file://{FOLDER}/{file_id}/x/a+b@c=d,e.txt",
        f"file://{FOLDER}/{file_id}/a%2Bb@c=d,e.txt",
        f"file://host{FOLDER}/{file_id}/a+b@c=d,e.txt",
    ):
        assert link_in_folder({**link, "uri": uri}, FOLDER, 10) is None, uri


def test_a_folder_with_a_character_to_escape():
    assert file_uri("/srv/a b/.pastes") == "file:///srv/a%20b/.pastes"
    link = resource_link("/srv/a b/.pastes/0123456789ab/x.txt", "x.txt", None, 1)
    assert "mimeType" not in link
    assert link_in_folder(link, "/srv/a b/.pastes", 10) == link


def test_the_file_limit_of_a_service():
    assert max_file_bytes_of(SimpleNamespace(max_file_bytes=1024)) == 1024
    for odd in (
        SimpleNamespace(),
        SimpleNamespace(max_file_bytes=True),
        SimpleNamespace(max_file_bytes=0),
        MagicMock(),
    ):
        assert max_file_bytes_of(odd) == DEFAULT_MAX_FILE_BYTES
