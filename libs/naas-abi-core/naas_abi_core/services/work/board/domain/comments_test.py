import pytest

from naas_abi_core.services.work.board.domain.comments import (
    MAX_COMMENTS,
    clean_path,
    line_comment,
    line_comments,
    parse_anchor,
    place,
    written,
)
from naas_abi_core.services.work.board.domain.models import (
    CommentSide,
    InvalidTask,
    LineComment,
)

GOOD = {
    "path": "src/a.py",
    "side": "new",
    "line": 12,
    "end_line": 13,
    "commit": "ABC1234",
    "text": "a\nb",
    "body": " Rename. ",
}


@pytest.mark.parametrize(
    ("spec", "parsed"),
    [
        ("src/a.py:12", ("src/a.py", 12, 12)),
        ("src/a.py:12-14", ("src/a.py", 12, 14)),
        (" a:b/c.py:3-3 ", ("a:b/c.py", 3, 3)),
    ],
)
def test_an_anchor_names_a_path_and_its_lines(spec, parsed):
    assert parse_anchor(spec) == parsed


@pytest.mark.parametrize(
    ("spec", "says"),
    [
        ("src/a.py", "<path>:<line>"),
        ("src/a.py:x", "<path>:<line>"),
        ("src/a.py:0", "start at 1"),
        ("src/a.py:14-12", "ends before it starts"),
    ],
)
def test_a_bad_anchor_says_what_to_fix(spec, says):
    with pytest.raises(InvalidTask, match=says):
        parse_anchor(spec)


def test_a_path_stays_inside_the_repository():
    assert clean_path("./src//a.py") == "src/a.py"
    for outside in (
        "/etc/passwd",
        "../a.py",
        "src/../../a.py",
        "C:/a.py",
        "a\\..\\b",
        "",
        "a\x00b",
    ):
        with pytest.raises(InvalidTask):
            clean_path(outside)


def test_a_comment_keeps_what_it_is_given_cleaned():
    assert line_comment(**GOOD) == LineComment(
        "src/a.py", CommentSide.NEW, 12, 13, "abc1234", "a\nb", "Rename."
    )


@pytest.mark.parametrize(
    ("change", "says"),
    [
        ({"side": "left"}, "new or old"),
        ({"line": 0}, "from 1"),
        ({"end_line": 11}, "from 1"),
        ({"line": True}, "from 1"),
        ({"end_line": 900}, "at most 500 lines"),
        ({"commit": "HEAD"}, "hexadecimal"),
        ({"commit": ""}, "hexadecimal"),
        ({"text": "only one line"}, "one text line for each"),
        ({"body": "  "}, "1 to 20000 characters"),
        ({"path": "../x"}, "outside the repository"),
    ],
)
def test_a_comment_that_cannot_be_read_back_is_refused(change, says):
    with pytest.raises(InvalidTask, match=says):
        line_comment(**{**GOOD, **change})


def test_comments_come_from_the_dicts_the_api_and_the_node_send():
    comments = line_comments(
        [GOOD, {**GOOD, "side": "old", "end_line": 12, "text": "x", "body": "Why?"}]
    )

    assert [(c.side, c.line, c.end_line) for c in comments] == [
        (CommentSide.NEW, 12, 13),
        (CommentSide.OLD, 12, 12),
    ]
    assert line_comments([]) == ()
    with pytest.raises(InvalidTask, match="object"):
        line_comments(["src/a.py:1"])
    with pytest.raises(InvalidTask, match=f"at most {MAX_COMMENTS}"):
        line_comments([{**GOOD, "end_line": 12, "text": "x"}] * (MAX_COMMENTS + 1))


def test_a_comment_prints_as_path_line_with_the_quoted_code_and_its_body():
    one = {**GOOD, "end_line": 12, "text": "x = 1"}

    assert place("src/a.py", "new", 12, 12) == "src/a.py:12"
    assert place("src/a.py", "old", 12, 14) == "src/a.py:12-14 (old)"
    assert written(one) == "src/a.py:12\n    > x = 1\nRename."
    assert (
        written({**GOOD, "side": "old"})
        == "src/a.py:12-13 (old)\n    > a\n    > b\nRename."
    )


@pytest.mark.parametrize("path", [None, 5, ["src/a.py"], {}])
def test_a_path_that_is_not_text_is_refused_not_a_crash(path):
    with pytest.raises(InvalidTask, match="path of the file"):
        line_comment(**{**GOOD, "path": path})
    with pytest.raises(InvalidTask, match="path of the file"):
        line_comments([{**GOOD, "path": path}])


def test_line_numbers_have_an_upper_bound():
    with pytest.raises(InvalidTask, match="up to 10,000,000"):
        line_comment(**{**GOOD, "line": 10**30, "end_line": 10**30, "text": "x"})
    assert (
        line_comment(
            **{**GOOD, "line": 10_000_000, "end_line": 10_000_000, "text": "x"}
        ).line
        == 10_000_000
    )
