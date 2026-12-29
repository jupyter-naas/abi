import pytest

from naas_abi_core.services.work.runs.domain.models import SecretsUnopened, Unopened
from naas_abi_core.services.work.runs.domain.scan import added_lines, unscannable


def test_the_added_lines_of_a_patch_are_what_the_branch_brings():
    patch = "--- a/x\n+++ b/x\n@@ -1,2 +1,2 @@\n keep\n-gone\n+new one\n+++ two\n"

    assert added_lines(patch) == "new one\n++ two"


def test_a_patch_with_no_hunk_says_nothing_of_the_file():
    assert added_lines("Binary files a/key.bin and b/key.bin differ\n") is None
    assert added_lines("") is None


def test_a_hunk_that_adds_nothing_brings_nothing():
    assert added_lines("@@ -1,2 +1 @@\n keep\n-gone\n") == ""


def test_a_line_ends_only_at_a_newline_so_a_value_after_a_bare_carriage_return_or_a_line_separator_is_kept():
    value = (
        "x" * 8 + "-" + "y" * 8
    )  # a stand-in for a secret's value: built here, never one
    patch = f"@@ -0,0 +1,2 @@\n+key = \r{value}\n+other\u2028{value}\x0c{value}\r\n"
    assert added_lines(patch) == f"key = \r{value}\nother\u2028{value}\x0c{value}\r"


@pytest.mark.parametrize(
    "why, names, text",
    [
        (
            Unopened.REFUSED,
            ("A",),
            (
                "The secret service couldn't scan the branch for A: an admin of this secret checks that it exists and that "
                "the work service may scan it, then Retry. Nothing lands unchecked."
            ),
        ),
        (
            Unopened.REFUSED,
            ("A", "B"),
            (
                "The secret service couldn't scan the branch for A and B: an admin of these secrets checks that they exist "
                "and that the work service may scan them, then Retry. Nothing lands unchecked."
            ),
        ),
        (
            Unopened.NOT_YOURS,
            ("A",),
            (
                "It is not known whether an agent that worked on the branch got A, and the person who moved the task can't "
                "use it: a person who may use it and may land the task (a platform admin, for example) can Retry. Nothing "
                "lands unchecked."
            ),
        ),
        (
            Unopened.NOT_YOURS,
            ("A", "B"),
            (
                "It is not known whether an agent that worked on the branch got A and B, and the person who moved the task "
                "can't use them: a person who may use them and may land the task (a platform admin, for example) can Retry. "
                "Nothing lands unchecked."
            ),
        ),
        (
            Unopened.NOT_READ,
            ("the secrets of agent profile a",),
            (
                "The scan couldn't read the secrets of agent profile a, so it is not known what to scan the branch for: a "
                "person who may read this profile and may land the task can Retry. Nothing lands unchecked."
            ),
        ),
        (
            Unopened.NOT_READ,
            ("the secrets of agent profile a", "the secrets of agent profile b"),
            (
                "The scan couldn't read the secrets of agent profile a and the secrets of agent profile b, so it is not "
                "known what to scan the branch for: a person who may read these profiles and may land the task can Retry. "
                "Nothing lands unchecked."
            ),
        ),
    ],
)
def test_what_can_t_be_scanned_says_why_and_who_can_go_on(why, names, text):
    assert unscannable(SecretsUnopened(names, why).reasons) == text


def test_each_reason_has_its_own_text_and_the_end_is_said_once():
    text = unscannable({"A": Unopened.NOT_YOURS, "B": Unopened.REFUSED})

    assert "couldn't scan the branch for B: an admin of this secret" in text
    assert "worked on the branch got A, and the person" in text
    assert text.count("Nothing lands unchecked.") == 1
