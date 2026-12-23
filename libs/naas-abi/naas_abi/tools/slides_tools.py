"""SlidesAgent tools: operations on a deck's ``deck.json``, never its HTML.

A deck is a list of slides, each a layout and the values of its slots (the deck
contract, ``naas_abi.apps.nexus.slides``). The agent reads the layouts
(``list_layouts``), then writes values with one tool per operation: ``add_slide``,
``set_slots``, ``change_layout``, ``move_slide``, ``duplicate_slide``,
``delete_slide``. Every write goes through the deck's one write path
(``services/slides/workspace.py``): schema, structure and render checks, then one
commit on the version it read. A refused write returns the report, one line per
problem (``slide s4, slot body: 612 characters, capacity 480``), so the model can
shorten the value or pick a roomier layout.

The chat boundary binds a ``SlidesSession`` (``bind_slides_session``): the
workspace's decks for the signed-in user, resolved on the API's event loop. When a
deck is open in Nexus, ``slides_active_slug`` names it and the tools act on it; a
deck created in this conversation becomes the open one.

Tool arguments are strict (closed objects, every field required, optional ones
nullable): slot values travel as one JSON object in ``slots``.
"""

from __future__ import annotations

import json
import logging
from collections import OrderedDict
from collections.abc import Callable
from contextvars import ContextVar, Token
from typing import TYPE_CHECKING, Any, Literal, Protocol

from langchain_core.tools import BaseTool, StructuredTool
from naas_abi_core.services.agent.context import (
    agent_chat_id,
    agent_user_id,
    note_slides_write,
    slides_active_slug,
    slides_active_title,
    slides_brief,
)
from pydantic import BaseModel, ConfigDict, Field

from naas_abi.agents.slides import (
    derive_deck_title,
    is_placeholder_deck_title,
    note_slides_list,
    note_slides_section_read,
    reject_repeat_list_slides_sections,
    reject_slides_section_read,
    reject_unresearched_slides_write,
    resolve_deck_title,
)
from naas_abi.tools import slides_images

if TYPE_CHECKING:
    from naas_abi.apps.nexus.apps.api.app.services.slides.decks import Deck
    from naas_abi.apps.nexus.apps.api.app.services.slides.workspace import (
        Saved,
        SlidesWorkspace,
    )

logger = logging.getLogger(__name__)

FIX_HINT = (
    "Fix each line and write again: shorten a value that is too long or pick a "
    "roomier layout (list_layouts). Never shrink text."
)


class SlidesSession(Protocol):
    """What the tools need from the chat boundary: the workspace's decks for the
    signed-in user, and a place for pictures."""

    workspace_id: str
    actor: object

    def workspace(self) -> SlidesWorkspace: ...

    def save_image(self, slug: str, filename: str, payload: bytes) -> str:
        """Store a picture in the deck's drive folder; return its drive path."""
        ...


slides_session: ContextVar[SlidesSession | None] = ContextVar(
    "slides_session", default=None
)


def bind_slides_session(session: SlidesSession | None) -> Token:
    """Bind the session the tools of this request use (the chat boundary)."""
    return slides_session.set(session)


# LangChain runs each tool in an isolated context, so a ContextVar set inside
# create_deck is invisible to the next tool call. Remember the deck created per
# (user, conversation) instead, bounded so a long-lived process cannot grow.
_ACTIVE_SLUG_MEMO: OrderedDict[str, str] = OrderedDict()
_ACTIVE_SLUG_MEMO_MAX = 256


def _memo_key() -> str:
    user = (agent_user_id.get() or "").strip()
    if not user:
        return ""
    chat = (agent_chat_id.get() or "").strip() or "no-chat"
    return f"{user}:{chat}"


def _remember_active_slug(slug: str) -> None:
    key = _memo_key()
    if not key or not slug:
        return
    _ACTIVE_SLUG_MEMO[key] = slug
    _ACTIVE_SLUG_MEMO.move_to_end(key)
    while len(_ACTIVE_SLUG_MEMO) > _ACTIVE_SLUG_MEMO_MAX:
        _ACTIVE_SLUG_MEMO.popitem(last=False)


def _recalled_active_slug() -> str:
    key = _memo_key()
    return _ACTIVE_SLUG_MEMO.get(key, "") if key else ""


def _forget_active_slugs() -> None:
    _ACTIVE_SLUG_MEMO.clear()


# --- errors, as the model reads them -----------------------------------------------------


class _ToolError(Exception):
    def __init__(self, payload: dict[str, Any]) -> None:
        super().__init__(payload.get("error"))
        self.payload = payload


def _fail(message: str, **extra: Any) -> dict[str, Any]:
    return {"ok": False, "error": message, **extra}


def _error(exc: BaseException) -> dict[str, Any]:
    """A failure as the model reads it: what happened, and the report when there is one."""
    from fastapi import HTTPException

    from naas_abi.apps.nexus.apps.api.app.services.slides.deck_check import (
        RENDER_UNAVAILABLE,
    )
    from naas_abi.apps.nexus.apps.api.app.services.slides.decks import (
        DeckConflictError,
        DeckError,
    )
    from naas_abi.apps.nexus.apps.api.app.services.slides.workspace import DeckRejected
    from naas_abi.apps.nexus.slides.browser import BrowserUnavailable
    from naas_abi.apps.nexus.slides.export_port import ExportUnavailable
    from naas_abi.apps.nexus.slides.operations import DeckOperationError

    if isinstance(exc, _ToolError):
        return exc.payload
    if isinstance(exc, DeckRejected):
        return _fail(
            exc.detail()["message"],
            violations=[v.message for v in exc.report.violations],
            fix=FIX_HINT,
        )
    if isinstance(exc, DeckConflictError):
        return _fail(str(exc), conflict=True, current=exc.current)
    if isinstance(exc, (DeckOperationError, DeckError, ExportUnavailable)):
        return _fail(str(exc))
    if isinstance(exc, BrowserUnavailable):
        return _fail(RENDER_UNAVAILABLE.format(reason=exc))
    if isinstance(exc, HTTPException):
        return _fail(str(exc.detail))
    logger.warning("Slides tool failed", exc_info=exc)
    return _fail(f"{type(exc).__name__}: {exc}")


def _session() -> SlidesSession:
    session = slides_session.get()
    if session is None or not agent_user_id.get():
        raise _ToolError(
            _fail("Slides is not available here: this chat has no workspace and user.")
        )
    return session


def _open_slug() -> str:
    slug = (slides_active_slug.get() or "").strip() or _recalled_active_slug()
    if not slug:
        raise _ToolError(
            _fail(
                "No deck is open. Call create_deck for a new one, or open_deck with a "
                "slug from list_decks."
            )
        )
    return slug


def with_article(noun: str) -> str:
    """``noun`` after "a" or "an", by its first sound: "an agenda", "an org-chart",
    "a one-column", "a cover" (the layout ids of a commit message)."""
    word = noun.strip().lower()
    vowel = word[:1] in ("a", "e", "i", "o", "u") and not word.startswith(
        ("one", "once", "uni", "use", "usu", "eu")
    )
    return f"{'an' if vowel else 'a'} {noun}"


def _slots(raw: str | None) -> dict[str, Any]:
    if raw is None or not str(raw).strip():
        return {}
    try:
        value = json.loads(raw)
    except json.JSONDecodeError as exc:
        raise _ToolError(
            _fail(
                f"slots is not valid JSON ({exc.msg}): pass one JSON object of slot values"
            )
        ) from exc
    if not isinstance(value, dict):
        raise _ToolError(
            _fail('slots is a JSON object, e.g. {"title": "…", "body": "…"}')
        )
    return value


def _title(deck: Deck) -> str:
    return str(deck.meta.get("title") or deck.slug.replace("-", " ").title())


def _written(session: SlidesSession, saved: Saved, **extra: Any) -> dict[str, Any]:
    deck = saved.deck
    return {
        "ok": True,
        "slug": deck.slug,
        "title": _title(deck),
        "workspace_id": session.workspace_id,
        "commit_sha": saved.commit_sha,
        "slide_count": len(saved.document.get("slides") or []),
        **extra,
    }


def _run(call: Callable[[], dict[str, Any]]) -> dict[str, Any]:
    try:
        return call()
    except Exception as exc:  # noqa: BLE001 - every failure goes back to the model
        return _error(exc)


def _gated(call: Callable[[], dict[str, Any]]) -> dict[str, Any]:
    """A content write: refused until the research the brief needs has run."""
    blocked = reject_unresearched_slides_write()
    if blocked:
        return {"ok": False, **blocked}
    return _run(call)


# --- strict argument schemas -----------------------------------------------------------


class _Args(BaseModel):
    model_config = ConfigDict(extra="forbid")


class NoArgs(_Args):
    pass


SLOTS_HELP = (
    "One JSON object of slot values, by slot name (see list_layouts). Text slots take a "
    "string of inline Markdown (**bold**, *italic*, [link](https://…)); a text body "
    'paragraphs and "- " bullets; bullets a list of strings; an image '
    '{"src": <drive path from save_image>, "alt": <text>}; items a list of objects with '
    "the slot's fields; a tree an object with its fields and children; a choice one of "
    "its choices. null clears an optional slot. Never HTML."
)


class CreateDeckArgs(_Args):
    title: str = Field(
        description="Short title of the topic, 3 to 8 words, in the user's language."
    )
    theme: str | None = Field(
        description="A template id (e.g. abi/default); null for the workspace's default."
    )


class OpenDeckArgs(_Args):
    slug: str = Field(description="The deck's slug, from list_decks.")


class RenameDeckArgs(_Args):
    title: str = Field(description="The deck's new title (its name in Nexus).")


class SlideArgs(_Args):
    slide_id: str = Field(description="The slide's id (s1, s2…), from read_deck.")


class AddSlideArgs(_Args):
    layout: str = Field(description="A layout id from list_layouts.")
    after: str | None = Field(
        description="The id of the slide it follows; null to append."
    )
    slots: str = Field(description=SLOTS_HELP)
    notes: str | None = Field(description="Speaker notes, or null.")


class SetSlotsArgs(_Args):
    slide_id: str = Field(description="The slide's id, from read_deck.")
    slots: str = Field(description=SLOTS_HELP + " Slots not named keep their value.")
    notes: str | None = Field(
        description='New speaker notes; null keeps them, "" clears them.'
    )


class ChangeLayoutArgs(_Args):
    slide_id: str = Field(description="The slide's id, from read_deck.")
    layout: str = Field(description="The new layout id, from list_layouts.")
    slots: str | None = Field(
        description="Values the new layout needs (JSON object, e.g. a picture), written in "
        "the same save; null for none."
    )


class MoveSlideArgs(_Args):
    slide_id: str = Field(description="The slide to move.")
    after: str | None = Field(
        description="The id of the slide it goes after; null for the end."
    )


class DuplicateSlideArgs(_Args):
    slide_id: str = Field(
        description="The slide to copy; the copy goes right after it."
    )
    slots: str | None = Field(
        description="Values for the copy (JSON object); its title must differ. null keeps them."
    )


class ExportDeckArgs(_Args):
    format: Literal["html", "pptx", "pdf"] = Field(description="html, pptx or pdf.")


class FindImagesArgs(_Args):
    query: str = Field(description="What the picture shows, in a few words.")


class SaveImageArgs(_Args):
    url: str = Field(
        description="A direct https URL of a picture (find_images, resolve_person_portrait)."
    )


class PortraitArgs(_Args):
    person_name: str = Field(description="The person's full name.")
    profile_url: str | None = Field(
        description="Their public profile page from web_search."
    )


def _tool(
    name: str, args: type[_Args], func: Callable[..., dict[str, Any]], description: str
) -> BaseTool:
    return StructuredTool.from_function(
        func=func, name=name, description=description, args_schema=args
    )


# --- the operations --------------------------------------------------------------------


def _deck_view(
    workspace: SlidesWorkspace, deck: Deck, document: dict[str, Any]
) -> dict[str, Any]:
    return {
        "ok": True,
        "slug": deck.slug,
        "title": _title(deck),
        "workspace_id": workspace.workspace_id,
        "commit_sha": deck.head,
        "theme": document.get("theme"),
        "slides": workspace.outline(deck, document),
    }


def create_deck(title: str, theme: str | None) -> dict[str, Any]:
    def call() -> dict[str, Any]:
        session = _session()
        clean = resolve_deck_title(title, slides_brief.get() or "")
        saved = session.workspace().create(clean, template_id=theme)
        slides_active_slug.set(saved.deck.slug)
        slides_active_title.set(clean)
        _remember_active_slug(saved.deck.slug)
        note_slides_write("the cover")
        return {
            **_written(session, saved),
            "created": True,
            "template_id": saved.deck.meta.get("template_id"),
            "slides": [{"id": "s1", "layout": "cover", "title": clean}],
            "note": (
                f"Created '{clean}'; it is now the open deck, its cover s1 holds the "
                "title. Research the topic, call list_layouts once, then add the slides."
            ),
        }

    return _run(call)


def list_decks() -> dict[str, Any]:
    def call() -> dict[str, Any]:
        workspace = _session().workspace()
        open_slug = (slides_active_slug.get() or "").strip() or _recalled_active_slug()
        decks = [
            {
                "slug": deck.slug,
                "title": _title(deck),
                "read_only": deck.read_only,
                "is_open": deck.slug == open_slug,
            }
            for deck in workspace.list()
        ]
        return {"ok": True, "decks": decks, "open_slug": open_slug or None}

    return _run(call)


def open_deck(slug: str) -> dict[str, Any]:
    def call() -> dict[str, Any]:
        workspace = _session().workspace()
        deck = workspace.get(slug.strip())
        slides_active_slug.set(deck.slug)
        _remember_active_slug(deck.slug)
        return {
            "ok": True,
            "slug": deck.slug,
            "title": _title(deck),
            "read_only": deck.read_only,
        }

    return _run(call)


def rename_deck(title: str) -> dict[str, Any]:
    def call() -> dict[str, Any]:
        session = _session()
        clean = resolve_deck_title(title, "")
        deck = session.workspace().rename(_open_slug(), clean)
        slides_active_title.set(clean)
        return {
            "ok": True,
            "slug": deck.slug,
            "title": clean,
            "workspace_id": session.workspace_id,
        }

    return _run(call)


def list_layouts() -> dict[str, Any]:
    def call() -> dict[str, Any]:
        workspace = _session().workspace()
        slug = (slides_active_slug.get() or "").strip() or _recalled_active_slug()
        deck = workspace.get(slug) if slug else None
        return {
            "ok": True,
            "read": "slot: kind, ! when required, then the characters it holds (what a "
            "reader sees; per item for a list, per field for items and trees)",
            "layouts": workspace.layout_brief(deck),
        }

    return _run(call)


def read_deck() -> dict[str, Any]:
    def call() -> dict[str, Any]:
        blocked = reject_repeat_list_slides_sections()
        if blocked:
            return {"ok": False, **blocked}
        workspace = _session().workspace()
        deck = workspace.get(_open_slug())
        document = workspace.document(deck)
        note_slides_list()
        return _deck_view(workspace, deck, document)

    return _run(call)


def read_slide(slide_id: str) -> dict[str, Any]:
    def call() -> dict[str, Any]:
        from naas_abi.apps.nexus.slides.operations import find_slide

        blocked = reject_slides_section_read(slide_id)
        if blocked:
            return {"ok": False, **blocked}
        workspace = _session().workspace()
        deck = workspace.get(_open_slug())
        slide = find_slide(workspace.document(deck), slide_id)
        layout = next(
            (
                row
                for row in workspace.layouts(deck)
                if row["id"] == slide.get("layout")
            ),
            None,
        )
        note_slides_section_read(slide_id)
        return {
            "ok": True,
            "slide": slide,
            "layout_slots": (layout or {}).get("slots", {}),
        }

    return _run(call)


Operation = Callable[[dict[str, Any], Any], tuple[dict[str, Any], dict[str, Any]]]


def _apply(operation: Operation, *, message: str, label: str) -> dict[str, Any]:
    session = _session()
    saved = session.workspace().apply(_open_slug(), operation, message=message)
    note_slides_write(label.format(**saved.extra))
    return _written(session, saved, **saved.extra)


def add_slide(
    layout: str, after: str | None, slots: str, notes: str | None
) -> dict[str, Any]:
    def call() -> dict[str, Any]:
        from naas_abi.apps.nexus.slides.operations import add_slide as add

        values = _slots(slots)

        def operation(document: dict[str, Any], contract: Any) -> Any:
            updated, new_id = add(
                document,
                contract.catalog,
                layout,
                after=after,
                slots=values,
                notes=notes,
            )
            return updated, {"slide_id": new_id}

        return _apply(
            operation,
            message=f"feat(slides): add {with_article(layout)} slide",
            label="slide {slide_id}",
        )

    return _gated(call)


def set_slots(slide_id: str, slots: str, notes: str | None) -> dict[str, Any]:
    def call() -> dict[str, Any]:
        from naas_abi.apps.nexus.slides.operations import set_slots as write

        values = _slots(slots)

        def operation(document: dict[str, Any], contract: Any) -> Any:
            del contract
            return write(document, slide_id, values, notes=notes), {
                "slide_id": slide_id
            }

        return _apply(
            operation,
            message=f"fix(slides): edit slide {slide_id}",
            label="slide {slide_id}",
        )

    return _gated(call)


def change_layout(slide_id: str, layout: str, slots: str | None) -> dict[str, Any]:
    def call() -> dict[str, Any]:
        from naas_abi.apps.nexus.slides.operations import change_layout as change
        from naas_abi.apps.nexus.slides.operations import set_slots as write

        values = _slots(slots)

        def operation(document: dict[str, Any], contract: Any) -> Any:
            updated, moved = change(document, contract.catalog, slide_id, layout)
            if values:
                updated = write(updated, slide_id, values)
            return updated, {"slide_id": slide_id, "layout": layout, **moved.to_dict()}

        result = _apply(
            operation,
            message=f"refactor(slides): slide {slide_id} on {layout}",
            label="slide {slide_id}",
        )
        if result.get("ok") and result.get("dropped"):
            result["note"] = (
                "These slots had no place in the new layout and were dropped: "
                + ", ".join(result["dropped"])
                + ". Put what matters back with set_slots."
            )
        return result

    return _gated(call)


def move_slide(slide_id: str, after: str | None) -> dict[str, Any]:
    def call() -> dict[str, Any]:
        from naas_abi.apps.nexus.slides.operations import move_slide as move

        def operation(document: dict[str, Any], contract: Any) -> Any:
            del contract
            return move(document, slide_id, after), {"slide_id": slide_id}

        return _apply(
            operation,
            message=f"style(slides): move slide {slide_id}",
            label="slide {slide_id}",
        )

    return _run(call)


def duplicate_slide(slide_id: str, slots: str | None) -> dict[str, Any]:
    def call() -> dict[str, Any]:
        from naas_abi.apps.nexus.slides.operations import duplicate_slide as duplicate

        values = _slots(slots)

        def operation(document: dict[str, Any], contract: Any) -> Any:
            del contract
            updated, new_id = duplicate(document, slide_id, slots=values)
            return updated, {"slide_id": new_id, "copy_of": slide_id}

        return _apply(
            operation,
            message=f"feat(slides): duplicate slide {slide_id}",
            label="slide {slide_id}",
        )

    return _gated(call)


def delete_slide(slide_id: str) -> dict[str, Any]:
    def call() -> dict[str, Any]:
        from naas_abi.apps.nexus.slides.operations import delete_slide as delete

        def operation(document: dict[str, Any], contract: Any) -> Any:
            del contract
            return delete(document, slide_id), {"deleted": slide_id}

        return _apply(
            operation,
            message=f"refactor(slides): delete slide {slide_id}",
            label="deleted {deleted}",
        )

    return _run(call)


def validate_deck() -> dict[str, Any]:
    def call() -> dict[str, Any]:
        workspace = _session().workspace()
        deck = workspace.get(_open_slug())
        report = workspace.check(deck, workspace.document(deck))
        if report.ok:
            return {"ok": True, "slug": deck.slug, "violations": []}
        return _fail(
            f"{len(report.violations)} problem(s) to fix.",
            slug=deck.slug,
            violations=[v.message for v in report.violations],
            fix=FIX_HINT,
        )

    return _run(call)


def export_deck(format: str) -> dict[str, Any]:
    def call() -> dict[str, Any]:
        from naas_abi.apps.nexus.slides.export_port import DeckRef, deck_exporter

        session = _session()
        deck = session.workspace().get(_open_slug())
        path = deck_exporter().export(
            DeckRef(session.workspace_id, deck.slug, deck.head, actor=session.actor),
            format,  # type: ignore[arg-type]
        )
        return {"ok": True, "slug": deck.slug, "format": format, "path": path}

    return _run(call)


def publish_deck() -> dict[str, Any]:
    def call() -> dict[str, Any]:
        session = _session()
        slug = _open_slug()
        sha = session.workspace().publish(slug)
        return {
            "ok": True,
            "slug": slug,
            "published": sha,
            "note": "The deck as saved is on the workspace repository's default branch.",
        }

    return _run(call)


def find_images(query: str) -> dict[str, Any]:
    found = slides_images._search_remote_images(query, max_results=8)
    if isinstance(found, dict):
        return {"ok": False, **found}
    return {"ok": True, "images": found, "next": "save_image(url) the one that fits."}


def save_image(url: str) -> dict[str, Any]:
    def call() -> dict[str, Any]:
        session = _session()
        slug = _open_slug()
        downloaded = slides_images._download_remote_image(url)
        if downloaded.get("error"):
            return _fail(downloaded["error"])
        src = session.save_image(slug, downloaded["filename"], downloaded["bytes"])
        return {
            "ok": True,
            "src": src,
            "width": downloaded.get("width"),
            "height": downloaded.get("height"),
            "next": 'Use it in an image slot: {"src": "'
            + src
            + '", "alt": "<what it shows>"}',
        }

    return _run(call)


def resolve_person_portrait(
    person_name: str, profile_url: str | None
) -> dict[str, Any]:
    return slides_images._resolve_person_portrait(person_name, profile_url or "")


def maybe_auto_title_open_deck(brief: str, slug: str = "") -> str | None:
    """Name a still-untitled open deck after the first prompt, like Chat; the new
    title, or None when the deck keeps its name."""
    session = slides_session.get()
    target = (slug or slides_active_slug.get() or "").strip()
    if session is None or not target:
        return None
    try:
        workspace = session.workspace()
        deck = workspace.get(target)
        if deck.read_only or not is_placeholder_deck_title(_title(deck)):
            return None
        derived = derive_deck_title(brief or "")
        if not derived:
            return None
        workspace.rename(target, derived)
        return derived
    except Exception:
        logger.warning("Could not name the open deck %s", target, exc_info=True)
        return None


def slides_tools() -> list[BaseTool]:
    """The Slides toolset: operations on deck.json, and pictures."""
    return [
        _tool(
            "create_deck",
            CreateDeckArgs,
            create_deck,
            "Create a new deck (its cover holds the title) and make it the open deck. Use "
            "it when the user asks for a deck and none is open. The cover's title must fit "
            "(about 40 characters); a refusal says so.",
        ),
        _tool(
            "list_decks",
            NoArgs,
            list_decks,
            "List the workspace's decks (slug, title).",
        ),
        _tool(
            "open_deck",
            OpenDeckArgs,
            open_deck,
            "Make a deck from list_decks the open deck.",
        ),
        _tool(
            "rename_deck",
            RenameDeckArgs,
            rename_deck,
            "Rename the open deck (its name in Nexus). The cover's title is a slot: set_slots.",
        ),
        _tool(
            "list_layouts",
            NoArgs,
            list_layouts,
            "The layouts a slide can take: their slots (kind, required, items, choices, "
            "fields, presets) and capacities in characters for the workspace's theme. Call "
            "it once before writing.",
        ),
        _tool(
            "read_deck",
            NoArgs,
            read_deck,
            "The open deck's outline: each slide's id, layout, role and title. Once per turn.",
        ),
        _tool(
            "read_slide",
            SlideArgs,
            read_slide,
            "One slide's values and its layout's slots and capacities. At most 3 per turn.",
        ),
        _tool(
            "add_slide",
            AddSlideArgs,
            add_slide,
            "Add a slide on a layout with its slot values, after a slide (null: at the "
            "end). Returns its id. A refusal lists each problem: fix the values and retry.",
        ),
        _tool(
            "set_slots",
            SetSlotsArgs,
            set_slots,
            "Write slot values into a slide (others are kept; null clears one). A refusal "
            "lists each problem, e.g. 'slide s4, slot body: 612 characters, capacity 480'.",
        ),
        _tool(
            "change_layout",
            ChangeLayoutArgs,
            change_layout,
            "Put a slide on another layout, with the values it needs: its values move to "
            "the matching slots, and the result says which were dropped.",
        ),
        _tool(
            "move_slide", MoveSlideArgs, move_slide, "Move a slide after another one."
        ),
        _tool(
            "duplicate_slide",
            DuplicateSlideArgs,
            duplicate_slide,
            "Copy a slide right after itself, with new values for the copy (its title must "
            "differ).",
        ),
        _tool(
            "delete_slide",
            SlideArgs,
            delete_slide,
            "Delete a slide (never the last one).",
        ),
        _tool(
            "validate_deck",
            NoArgs,
            validate_deck,
            "Check the saved deck (schema, structure, render) and list its problems.",
        ),
        _tool(
            "export_deck",
            ExportDeckArgs,
            export_deck,
            "Export the deck as html, pptx or pdf into the workspace drive; returns its path.",
        ),
        _tool(
            "publish_deck",
            NoArgs,
            publish_deck,
            "Publish the deck as saved onto the workspace repository's default branch "
            "(what its GitHub link sends for review).",
        ),
        _tool(
            "find_images",
            FindImagesArgs,
            find_images,
            "Search the web for pictures; returns direct image URLs to pass to save_image.",
        ),
        _tool(
            "save_image",
            SaveImageArgs,
            save_image,
            "Download a picture, check it is large enough for a slide, store it in the "
            "deck's drive folder and return its src for an image slot.",
        ),
        _tool(
            "resolve_person_portrait",
            PortraitArgs,
            resolve_person_portrait,
            "A named person's portrait URL from their public profile page (from "
            "web_search). Pass image_url to save_image.",
        ),
    ]


__all__ = [
    "SlidesSession",
    "bind_slides_session",
    "maybe_auto_title_open_deck",
    "slides_session",
    "slides_tools",
]
