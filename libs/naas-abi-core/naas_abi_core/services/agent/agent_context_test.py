"""Tests for services/agent/context.py.

Named agent_context_test.py, not context_test.py: pytest imports test modules
by basename here and engine/context_test.py already owns that name.
"""

from __future__ import annotations

from naas_abi_core.services.agent.context import (
    DOCUMENTS_RECURSION_LIMIT,
    SLIDES_RECURSION_LIMIT,
    documents_active_slug,
    documents_creation_intent,
    documents_research_queries,
    documents_step_limit_message,
    documents_turn_active,
    documents_writes_completed,
    note_documents_write,
    note_slides_write,
    slides_active_slug,
    slides_creation_intent,
    slides_research_queries,
    slides_step_limit_message,
    slides_turn_active,
    slides_writes_completed,
)


def test_slides_turn_active_for_an_open_deck() -> None:
    tokens = (slides_active_slug.set("my-deck"), slides_creation_intent.set(False))
    try:
        assert slides_turn_active() is True
    finally:
        slides_active_slug.reset(tokens[0])
        slides_creation_intent.reset(tokens[1])


def test_slides_turn_active_when_creating_from_main_chat() -> None:
    """No deck open yet, but the user asked for one. Still a slides turn."""
    tokens = (slides_active_slug.set(None), slides_creation_intent.set(True))
    try:
        assert slides_turn_active() is True
    finally:
        slides_active_slug.reset(tokens[0])
        slides_creation_intent.reset(tokens[1])


def test_slides_turn_inactive_for_an_ordinary_chat_turn() -> None:
    tokens = (slides_active_slug.set(None), slides_creation_intent.set(False))
    try:
        assert slides_turn_active() is False
    finally:
        slides_active_slug.reset(tokens[0])
        slides_creation_intent.reset(tokens[1])


def test_slides_turn_ignores_a_blank_slug() -> None:
    tokens = (slides_active_slug.set("   "), slides_creation_intent.set(False))
    try:
        assert slides_turn_active() is False
    finally:
        slides_active_slug.reset(tokens[0])
        slides_creation_intent.reset(tokens[1])


def test_slides_recursion_limit_is_160() -> None:
    assert SLIDES_RECURSION_LIMIT == 160


def test_documents_turn_active_for_an_open_document() -> None:
    tokens = (documents_active_slug.set("my-doc"), documents_creation_intent.set(False))
    try:
        assert documents_turn_active() is True
    finally:
        documents_active_slug.reset(tokens[0])
        documents_creation_intent.reset(tokens[1])


def test_documents_turn_active_when_creating_from_main_chat() -> None:
    tokens = (documents_active_slug.set(None), documents_creation_intent.set(True))
    try:
        assert documents_turn_active() is True
    finally:
        documents_active_slug.reset(tokens[0])
        documents_creation_intent.reset(tokens[1])


def test_documents_turn_inactive_for_an_ordinary_chat_turn() -> None:
    tokens = (documents_active_slug.set(None), documents_creation_intent.set(False))
    try:
        assert documents_turn_active() is False
    finally:
        documents_active_slug.reset(tokens[0])
        documents_creation_intent.reset(tokens[1])


def test_documents_recursion_limit_is_160() -> None:
    assert DOCUMENTS_RECURSION_LIMIT == 160


def test_documents_step_limit_message_names_what_finished() -> None:
    tokens = (
        documents_writes_completed.set(None),
        documents_research_queries.set(["q1"]),
    )
    try:
        note_documents_write("section 1")
        text = documents_step_limit_message()
        assert "160-step limit" in text
        assert "Finished: 1 web search; wrote section 1." in text
        assert "The remaining sections were not written." in text
        assert "send the brief again" not in text
    finally:
        documents_writes_completed.reset(tokens[0])
        documents_research_queries.reset(tokens[1])


def test_slides_step_limit_message_names_what_finished() -> None:
    tokens = (
        slides_writes_completed.set(None),
        slides_research_queries.set(["q1"]),
    )
    try:
        note_slides_write("slide 1")
        text = slides_step_limit_message()
        assert "160-step limit" in text
        assert "Finished: 1 web search; wrote slide 1." in text
        assert "The remaining slides were not written." in text
        assert "send the brief again" not in text
    finally:
        slides_writes_completed.reset(tokens[0])
        slides_research_queries.reset(tokens[1])


def test_the_slides_v1_read_budget_names_still_import() -> None:
    """A naas-abi from before Slides v2 imports them (it requires
    naas-abi-core>=3.0.0 only) and keeps its own budget with them (#2201)."""
    from naas_abi_core.services.agent import context

    assert context.slides_list_calls.get() == 0
    assert context.slides_section_read_indexes.get() is None
    token = context.slides_list_calls.set(context.slides_list_calls.get() + 1)
    try:
        assert context.slides_list_calls.get() == 1
        # Distinct from Slides v2's budget, whose values mean something else.
        assert context.slides_reads.get() is None
    finally:
        context.slides_list_calls.reset(token)
