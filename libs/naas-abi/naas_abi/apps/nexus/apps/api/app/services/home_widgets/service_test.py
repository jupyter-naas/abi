"""A workspace's Home widgets: checked, filtered by feature, kept when hidden."""

from __future__ import annotations

from types import SimpleNamespace

import pytest
from naas_abi.apps.nexus.apps.api.app.services.home_widgets.adapters.secondary.memory import (
    FixedFeatures,
    InMemoryHomeWidgetsStore,
)
from naas_abi.apps.nexus.apps.api.app.services.home_widgets.catalog import MAX_WIDGETS
from naas_abi.apps.nexus.apps.api.app.services.home_widgets.port import InvalidLayout
from naas_abi.apps.nexus.apps.api.app.services.home_widgets.service import HomeWidgetsService

ADMIN = SimpleNamespace(id="admin")
NO_CHAT = SimpleNamespace(id="no-chat")


@pytest.fixture
def service() -> HomeWidgetsService:
    features = FixedFeatures({"admin": {"chat", "files", "apps"}, "no-chat": {"files"}})
    return HomeWidgetsService(InMemoryHomeWidgetsStore(), features)


def w(widget_id: str, kind: str, **extra) -> dict:
    return {"id": widget_id, "type": kind, **extra}


async def test_no_layout_reads_as_no_widget(service) -> None:
    assert await service.read(ADMIN, "ws-1") == []


async def test_a_saved_layout_reads_back_in_order_with_defaults(service) -> None:
    await service.replace(
        ADMIN,
        "ws-1",
        [
            w("a", "note", size="medium", config={"text": "Hello", "title": " Team "}),
            w("b", "clock"),
        ],
    )
    widgets = await service.read(ADMIN, "ws-1")
    assert [(x.id, x.type, x.size) for x in widgets] == [
        ("a", "note", "medium"),
        ("b", "clock", "small"),
    ]
    assert widgets[0].config == {"title": "Team", "text": "Hello"}


async def test_each_reader_sees_the_widgets_of_the_features_they_may_use(service) -> None:
    await service.replace(
        ADMIN, "ws-1", [w("c", "conversations"), w("s", "starred"), w("k", "clock")]
    )
    assert [x.id for x in await service.read(NO_CHAT, "ws-1")] == ["s", "k"]


async def test_a_save_keeps_the_widgets_the_editor_cannot_see(service) -> None:
    await service.replace(ADMIN, "ws-1", [w("c", "conversations"), w("k", "clock")])
    await service.replace(NO_CHAT, "ws-1", [w("n", "note", config={"text": "Hi"})])
    assert [x.id for x in await service.read(ADMIN, "ws-1")] == ["n", "c"]


async def test_a_widget_of_a_feature_the_editor_cannot_use_is_refused(service) -> None:
    with pytest.raises(InvalidLayout, match="conversations"):
        await service.replace(NO_CHAT, "ws-1", [w("c", "conversations")])


@pytest.mark.parametrize(
    "layout",
    [
        "not a list",
        [w("a", "weather")],
        [w("a", "clock", size="huge")],
        [w("bad id!", "clock")],
        [w("a", "clock"), w("a", "note")],
        [w("a", "note", config={"text": "x" * 2001})],
        [w("a", "links", config={"links": [{"label": "x", "url": "javascript:alert(1)"}]})],
        [w("a", "links", config={"links": [{"url": "https://a.example"}] * 9})],
        [w(f"w{i}", "clock") for i in range(MAX_WIDGETS + 1)],
    ],
)
async def test_a_bad_layout_is_refused(service, layout) -> None:
    with pytest.raises(InvalidLayout):
        await service.replace(ADMIN, "ws-1", layout)


async def test_a_widget_keeps_the_cell_it_was_dragged_to(service) -> None:
    await service.replace(ADMIN, "ws-1", [w("k", "clock", x=5, y=2), w("n", "note")])
    widgets = await service.read(ADMIN, "ws-1")
    assert [(x.id, x.x, x.y) for x in widgets] == [("k", 5, 2), ("n", None, None)]
    assert "x" not in widgets[1].as_dict()


@pytest.mark.parametrize(
    "cell",
    [{"x": -1, "y": 0}, {"x": 0, "y": 64}, {"x": "1", "y": 0}, {"x": True, "y": 0}, {"x": 1}],
)
async def test_a_cell_off_the_grid_is_refused(service, cell) -> None:
    with pytest.raises(InvalidLayout):
        await service.replace(ADMIN, "ws-1", [w("k", "clock", **cell)])


async def test_links_keep_their_label_and_url(service) -> None:
    links = [{"label": "Site", "url": "https://frv.example/a"}]
    await service.replace(ADMIN, "ws-1", [w("l", "links", config={"links": links})])
    assert (await service.read(ADMIN, "ws-1"))[0].config == {"links": links}


async def test_a_stored_widget_this_version_cannot_read_is_skipped(service) -> None:
    await service.store.put("ws-1", [w("x", "weather"), w("k", "clock")], by=None)
    assert [x.id for x in await service.read(ADMIN, "ws-1")] == ["k"]
