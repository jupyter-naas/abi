from naas_abi.apps.nexus.slides.export.runs import (
    Run,
    block_paragraphs,
    inline_runs,
    line_starts,
    list_paragraphs,
    runs_xml,
)


def _link(url: str) -> str:
    return f"rId-{url[-3:]}"


def test_inline_markdown_becomes_bold_italic_and_linked_runs() -> None:
    runs = inline_runs("A **bold** and *quiet* [link](https://example.org/abc) & more")
    assert runs == (
        Run("A "),
        Run("bold", bold=True),
        Run(" and "),
        Run("quiet", italic=True),
        Run(" "),
        Run("link", href="https://example.org/abc"),
        Run(" & more"),
    )
    xml = runs_xml(runs, _link)
    assert '<a:rPr lang="en-US" b="1" dirty="0"/><a:t>bold</a:t>' in xml
    assert '<a:rPr lang="en-US" i="1" dirty="0"/><a:t>quiet</a:t>' in xml
    assert '<a:hlinkClick r:id="rId-abc"/>' in xml
    assert "<a:t> &amp; more</a:t>" in xml
    # A run names no font and no colour: it inherits its placeholder's.
    assert "latin" not in xml and "Clr" not in xml


def test_a_text_slot_is_paragraphs_and_bullets() -> None:
    paragraphs = block_paragraphs("First line\njoined.\n\n- one\n- **two**\n\nAfter.")
    assert [
        (p.level, p.after, "".join(r.text for r in p.runs)) for p in paragraphs
    ] == [
        (0, "start", "First line joined."),
        (1, "block", "one"),
        (1, "item", "two"),
        (0, "block", "After."),
    ]
    assert paragraphs[2].runs == (Run("two", bold=True),)


def test_a_list_slot_is_one_bullet_per_item() -> None:
    assert [(p.level, p.after) for p in list_paragraphs(["a", "b", "c"])] == [
        (0, "start"),
        (0, "item"),
        (0, "item"),
    ]


def test_soft_breaks_go_where_the_render_broke_the_lines() -> None:
    runs = inline_runs("one two **three four** five")
    xml = runs_xml(runs, _link, breaks=line_starts([2, 2, 1]))
    # one two | three four | five: the space before a break is dropped.
    assert xml.count("<a:br>") == 2
    assert "<a:t>one two</a:t></a:r><a:br>" in xml
    assert "<a:t>three four</a:t></a:r><a:br>" in xml
    assert line_starts([5]) == frozenset()
