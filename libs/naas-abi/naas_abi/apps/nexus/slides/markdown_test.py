import pytest
from naas_abi.apps.nexus.slides.markdown import (
    MarkdownError,
    check_block,
    check_inline,
    plain_text,
)


@pytest.mark.parametrize(
    "text",
    [
        "Plain words",
        "A **bold** and *italic* and _italic_ word",
        "See [the report](https://example.org/q3) or [mail us](mailto:team@example.org)",
        "5 * 3 = 15, snake_case_name, 3 < 4",
        r"An escaped \*star\*",
    ],
)
def test_inline_accepts_the_subset(text: str) -> None:
    check_inline(text)


@pytest.mark.parametrize(
    ("text", "reason"),
    [
        ("Two\nlines", "line breaks are not allowed in this slot"),
        ("- a bullet", "bullets are not allowed in this slot"),
        ("# Heading", "headings are not allowed"),
        ("> quote", "quotes are not allowed"),
        ("1. first", "numbered lists are not allowed, use bullets"),
        ("Some `code`", "code is not allowed"),
        (
            "![logo](https://example.org/a.png)",
            "images go in an image slot, not in text",
        ),
        ("~~old~~", "strikethrough is not allowed"),
        ("<b>bold</b>", "HTML is not allowed"),
        (
            "[click](javascript:void)",
            "link target 'javascript:void' is not an http, https or mailto address",
        ),
    ],
)
def test_inline_refuses_the_rest(text: str, reason: str) -> None:
    with pytest.raises(MarkdownError) as error:
        check_inline(text)
    assert str(error.value) == reason


def test_block_accepts_paragraphs_and_bullets() -> None:
    check_block(
        "Three drivers:\n\n- renewals up *12 %*\n* two new partners\n\nThe end."
    )


@pytest.mark.parametrize(
    ("text", "reason"),
    [
        ("Intro\n## Heading", "headings are not allowed"),
        ("- item\n  - nested", "indented lines and nested lists are not allowed"),
        ("- - -", "horizontal rules are not allowed"),
        ("| a | b |", "tables are not allowed"),
        ("- # heading in a bullet", "headings are not allowed"),
        ("```\ncode\n```", "code is not allowed"),
    ],
)
def test_block_refuses_the_rest(text: str, reason: str) -> None:
    with pytest.raises(MarkdownError) as error:
        check_block(text)
    assert str(error.value) == reason


def test_plain_text_is_what_a_reader_sees() -> None:
    assert plain_text(
        "A **strong** quarter, see [the  dashboard](https://example.org)"
    ) == ("A strong quarter, see the dashboard")
    assert plain_text("Drivers:\n\n- renewals up *12 %*\n- _two_ partners") == (
        "Drivers:\nrenewals up 12 %\ntwo partners"
    )
    assert plain_text(r"snake_case_name and \*stars\*") == "snake_case_name and *stars*"


def test_inline_html() -> None:
    from naas_abi.apps.nexus.slides.markdown import inline_html

    assert inline_html("A **bold** and *soft* [link](https://x.org/?a=1&b=2)") == (
        'A <strong>bold</strong> and <em>soft</em> <a href="https://x.org/?a=1&amp;b=2">link</a>'
    )
    assert (
        inline_html("<script>x</script> \\*not\\*")
        == "&lt;script&gt;x&lt;/script&gt; *not*"
    )
    assert inline_html("[bad](javascript:alert(1))") == "bad)"


def test_block_html() -> None:
    from naas_abi.apps.nexus.slides.markdown import block_html

    assert block_html("One\nline\n\n- a\n- *b*\nAfter") == (
        "<p>One line</p><ul><li>a</li><li><em>b</em></li></ul><p>After</p>"
    )
