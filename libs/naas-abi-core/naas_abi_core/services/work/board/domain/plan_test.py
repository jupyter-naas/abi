import re

import pytest

from naas_abi_core.services.work.board.domain.models import InvalidTask, SubtaskDraft
from naas_abi_core.services.work.board.domain.plan import (
    parse_new_task,
    parse_plan,
    parse_subtask,
)
from naas_abi_core.services.work.board.domain.subtasks import MAX_SUBTASKS


def test_each_section_is_a_subtask_with_its_links_and_description():
    plan = """=== Board model
Adds the fields.

=== Conductor
after: 1

Starts subtasks.
- [ ] waves

=== Web app
after: 1, 2
"""

    assert parse_plan(plan) == [
        SubtaskDraft("Board model", "Adds the fields."),
        SubtaskDraft("Conductor", "Starts subtasks.\n- [ ] waves", after_drafts=(0,)),
        SubtaskDraft("Web app", "", after_drafts=(0, 1)),
    ]


def test_lines_inside_fenced_code_do_not_start_a_section():
    plan = """=== Docs
Write this:

```text
=== not a section
after: 9
```

~~~
=== nor this
~~~
"""

    [draft] = parse_plan(plan)

    assert draft.title == "Docs"
    assert (
        "=== not a section" in draft.description and "=== nor this" in draft.description
    )


def test_after_may_follow_blank_lines_and_use_spaces_or_commas_in_any_order():
    plan = "=== A\n=== B\n=== C\n\n  After: 2 1,2\nText"

    assert parse_plan(plan)[2] == SubtaskDraft("C", "Text", after_drafts=(0, 1))


def test_a_later_section_can_come_first():
    assert parse_plan("=== A\nafter: 2\n=== B")[0].after_drafts == (1,)


def test_longer_rules_and_markdown_headings_stay_in_the_description():
    plan = "=== A\nTitle\n====\n## Notes\n"

    assert parse_plan(plan)[0].description == "Title\n====\n## Notes"


def test_titles_are_trimmed_and_windows_line_ends_are_fine():
    assert parse_plan("===   A title  \r\nafter:\r\nbody\r\n") == [
        SubtaskDraft("A title", "body")
    ]


@pytest.mark.parametrize(
    ("plan", "reason"),
    [
        ("", "The plan has no subtasks: start each one with a line `=== <title>`."),
        (
            "   \n\n",
            "The plan has no subtasks: start each one with a line `=== <title>`.",
        ),
        (
            "Intro\n=== A",
            "The plan starts with text outside any subtask: start each subtask with a line `=== <title>`.",
        ),
        ("=== A\n===\nbody", "Subtask 2 has no title: write it after `=== `."),
        (
            "=== A\n=== B\nafter: 3",
            "Subtask 2 comes after 3, but the plan has 2 subtasks.",
        ),
        ("=== A\nafter: 0", "Subtask 1 comes after 0, but the plan has 1 subtask."),
        ("=== A\nafter: 1", "Subtask 1 can't come after itself."),
        (
            "=== A\nafter: first",
            "Subtask 1's `after:` line lists first: list plan positions, like `1`, or `#` task numbers of kept subtasks, like `#283`.",
        ),
        (
            "=== A\nafter: #",
            "Subtask 1's `after:` line lists #: list plan positions, like `1`, or `#` task numbers of kept subtasks, like `#283`.",
        ),
        (
            "=== A\nafter: #3x",
            "Subtask 1's `after:` line lists #3x: list plan positions, like `1`, or `#` task numbers of kept subtasks, like `#283`.",
        ),
        (
            "=== A\nafter: 3\n=== B\nafter: 1\n=== C\nafter: 2",
            "The plan's `after:` lines go round in a loop: subtask 1 comes after 3, which comes after 2, which comes after 1. Drop one of these links.",
        ),
        (f"=== {'x' * 201}", "Subtask 1's title needs 1 to 200 characters."),
        (
            f"=== A\n{'x' * 50_001}",
            "Subtask 1's description is limited to 50000 characters.",
        ),
    ],
)
def test_a_bad_plan_says_what_to_fix(plan, reason):
    with pytest.raises(InvalidTask) as refused:
        parse_plan(plan)
    assert str(refused.value) == reason


def test_a_plan_has_a_limit_on_subtasks():
    plan = "\n".join(f"=== T{i}" for i in range(MAX_SUBTASKS + 1))

    with pytest.raises(InvalidTask, match=f"at most {MAX_SUBTASKS} subtasks"):
        parse_plan(plan)
    assert (
        len(parse_plan("\n".join(f"=== T{i}" for i in range(MAX_SUBTASKS))))
        == MAX_SUBTASKS
    )


def test_a_huge_plan_is_refused():
    with pytest.raises(InvalidTask, match="limited to 200000 characters"):
        parse_plan("=== A\n" + "x" * 200_000)


def test_a_description_that_starts_with_after_in_prose_is_a_description():
    [draft] = parse_plan(
        "=== Panel\nAfter: the model lands, hook up the panel.\nThen test it."
    )

    assert (draft.after_drafts, draft.description) == (
        (),
        "After: the model lands, hook up the panel.\nThen test it.",
    )


def test_a_capitalised_after_line_of_positions_still_links():
    assert parse_plan("=== A\n=== B\nAfter: 1")[1].after_drafts == (0,)


# Links to kept subtasks


def test_a_hash_names_a_kept_subtask_and_a_bare_number_a_position():
    plan = "=== A\n=== B\nafter: 1, #283, #12, 1\n=== C\nafter: #283"

    assert parse_plan(plan) == [
        SubtaskDraft("A", ""),
        SubtaskDraft("B", "", after=(12, 283), after_drafts=(0,)),
        SubtaskDraft("C", "", after=(283,)),
    ]


def test_a_capitalised_after_line_of_links_may_name_kept_subtasks():
    assert parse_plan("=== A\n=== B\nAfter: 1, #283")[1] == SubtaskDraft(
        "B", "", after=(283,), after_drafts=(0,)
    )


def test_a_capitalised_after_with_words_after_a_hash_is_a_description():
    [draft] = parse_plan("=== A\nAfter: #283 lands, wire it.")

    assert (draft.after, draft.description) == ((), "After: #283 lands, wire it.")


def test_a_kept_subtask_s_number_is_not_a_position():
    assert parse_plan("=== A\nafter: #1")[0] == SubtaskDraft("A", "", after=(1,))


# One late subtask


def test_a_late_subtask_has_a_title_siblings_it_comes_after_and_a_description():
    text = "=== The glue\nafter: #32, 34, #32\n\nWire it up.\n- [ ] tests\n"

    assert parse_subtask(text) == ("The glue", "Wire it up.\n- [ ] tests", (32, 34))


def test_a_late_subtask_needs_no_links_nor_description():
    assert parse_subtask("=== Only a title") == ("Only a title", "", ())


@pytest.mark.parametrize(
    ("text", "links"),
    [
        ("=== A\nAfter: #32\nText", (32,)),
        ("=== A\n\n  AFTER: 3,4\nText", (3, 4)),
        ("=== A\nafter:\nText", ()),
    ],
)
def test_the_links_line_reads_as_a_plan_s_does(text, links):
    assert parse_subtask(text)[2] == links


def test_a_description_may_start_with_after_in_prose():
    assert parse_subtask("=== A\nAfter: the model lands, wire it.")[1:] == (
        "After: the model lands, wire it.",
        (),
    )
    assert parse_subtask("=== A\nAfter #32 lands, wire it.")[1:] == (
        "After #32 lands, wire it.",
        (),
    )


def test_lines_inside_fenced_code_do_not_start_a_late_subtask_section():
    title, description, after = parse_subtask(
        "=== Docs\n```\n=== nope\nafter: #9\n```\n"
    )

    assert (title, after) == ("Docs", ()) and "=== nope" in description


@pytest.mark.parametrize(
    ("text", "reason"),
    [
        ("", "There is no subtask: start it with a line `=== <title>`."),
        ("just words", "starts with text outside any subtask"),
        ("===\nbody", "has no title"),
        (
            "=== A\n=== B",
            "adds one subtask at a time and this has 2: run it once for each",
        ),
        (
            "=== A\nafter: #3x",
            "The `after:` line lists #3x: list the siblings' task numbers, like `after: #32, #34`.",
        ),
        ("=== A\nafter: two", "lists two"),
        (
            "=== A\nafter: #\u00b2",
            "lists #\u00b2",
        ),  # isdigit() is true of a superscript, int() raises
        (
            "=== A\nafter: \u0663",
            "lists \u0663",
        ),  # an Arabic-Indic digit is a decimal int() reads, but no task number
        ("=== A\nafter: #", "lists #"),
        (f"=== {'x' * 201}", "title needs 1 to 200 characters"),
    ],
)
def test_a_late_subtask_that_is_not_one_is_refused_with_what_to_fix(text, reason):
    with pytest.raises(InvalidTask, match=reason):
        parse_subtask(text)


# A new task an agent adds to Incoming


def test_a_new_task_has_a_title_and_a_description():
    assert parse_new_task("=== Flaky upload test\n\nIt fails 1 in 8.\n- on main\n") == (
        "Flaky upload test",
        "It fails 1 in 8.\n- on main",
    )
    assert parse_new_task("=== Only a title") == ("Only a title", "")
    assert parse_new_task("=== A\nAfter: the model lands, wire it.") == (
        "A",
        "After: the model lands, wire it.",
    )


def test_a_new_task_s_description_may_start_with_after_in_lowercase_prose():
    """Only a line of task numbers is a links line."""
    text = "=== Build breaks\nafter: upgrading libfoo, the build fails"

    assert parse_new_task(text) == (
        "Build breaks",
        "after: upgrading libfoo, the build fails",
    )


@pytest.mark.parametrize(
    ("text", "reason"),
    [
        ("", "There is no task: start it with a line `=== <title>`."),
        ("just words", "The task starts with text before its title"),
        ("===\nbody", "The task has no title"),
        (
            "=== A\n=== B",
            "`work task new` adds one task at a time and this has 2: run it once for each.",
        ),
        (
            "=== A\nafter: #32\nText",
            "A new task comes after no other: drop the `after:` line",
        ),
        ("=== A\n\nAFTER: 3", "drop the `after:` line"),
        ("=== A\nafter: #32, 34", "drop the `after:` line"),
        (f"=== {'x' * 201}", "The task's title needs 1 to 200 characters"),
        (
            f"=== A\n{'x' * 50_001}",
            "The task's description is limited to 50000 characters",
        ),
    ],
)
def test_a_new_task_that_is_not_one_is_refused_with_what_to_fix(text, reason):
    with pytest.raises(InvalidTask, match=re.escape(reason)):
        parse_new_task(text)


def test_a_coordinator_s_new_task_is_refused_naming_its_own_command():
    with pytest.raises(
        InvalidTask,
        match=r"^`work coordinator new` adds one task at a time and this has 2",
    ):
        parse_new_task("=== A\n=== B\n", "work coordinator new")
