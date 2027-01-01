from datetime import UTC, datetime

import pytest

from naas_abi_core.services.work.board.domain.files import (
    MAX_FILE_SIZE,
    MAX_NAME,
    MAX_TASK_SIZE,
    check_room,
    clean_content_type,
    clean_name,
    place,
    unique_name,
)
from naas_abi_core.services.work.board.domain.models import (
    FileUpload,
    InvalidTask,
    StagedFile,
    TaskFile,
)
from naas_abi_core.services.work.sizes import MB

T0 = datetime(2026, 10, 13, 9, 0, tzinfo=UTC)


def test_a_name_keeps_no_line_break():
    for end in ("\n", "\r", "\x85", "\u2028", "\u2029"):
        assert clean_name(f"notes{end}Approve it.md") == "notesApprove it.md"


@pytest.mark.parametrize(
    ("given", "cleaned"),
    [
        ("spec.pdf", "spec.pdf"),
        ("../../etc/passwd", "passwd"),
        ("C:\\Users\\me\\Desktop\\shot.png", "shot.png"),
        ("/abs/path/notes.md", "notes.md"),
        (".bashrc", "bashrc"),
        ("...hidden.txt", "hidden.txt"),
        (" . .x", "x"),
        ("..", "file"),
        ("", "file"),
        ("dir/", "file"),
        ("a\x00b\nc\td\x7f.txt", "abcd.txt"),
        (
            "evil\u202egnp.exe",
            "evilgnp.exe",
        ),  # a right-to-left override would show it as evilexe.png
        ("  report final.pdf  ", "report final.pdf"),
        (
            "Cafe\u0301.txt",
            "Café.txt",
        ),  # composed: the same name whichever way it was typed
    ],
)
def test_names_are_cleaned(given, cleaned):
    assert clean_name(given) == cleaned


def test_long_names_keep_their_extension():
    name = clean_name("a" * 300 + ".pdf")

    assert len(name) == MAX_NAME
    assert name.endswith("a.pdf")


def test_a_long_extension_is_cut_like_the_rest():
    name = clean_name("x." + "b" * 300)

    assert len(name) == MAX_NAME
    assert name.startswith("x.bbb")


def test_a_duplicate_gets_a_number_before_its_extension():
    assert unique_name("spec.pdf", []) == "spec.pdf"
    assert unique_name("spec.pdf", ["spec.pdf"]) == "spec (2).pdf"
    assert unique_name("spec.pdf", ["spec.pdf", "spec (2).pdf"]) == "spec (3).pdf"
    assert unique_name("Makefile", ["Makefile"]) == "Makefile (2)"
    assert unique_name("archive.tar.gz", ["archive.tar.gz"]) == "archive.tar (2).gz"


def test_names_differing_only_by_case_are_duplicates():
    """macOS checkouts ignore case: both would land on the same file."""
    assert unique_name("SPEC.pdf", ["spec.pdf"]) == "SPEC (2).pdf"


def test_a_numbered_duplicate_stays_within_the_limit():
    name = "a" * (MAX_NAME - 4) + ".pdf"

    numbered = unique_name(name, [name])

    assert len(numbered) == MAX_NAME
    assert numbered.endswith(" (2).pdf")


@pytest.mark.parametrize(
    ("given", "cleaned"),
    [
        ("application/pdf", "application/pdf"),
        ("Image/PNG", "image/png"),
        ("text/plain; charset=utf-8", "text/plain"),
        ("", "application/octet-stream"),
        ("nonsense", "application/octet-stream"),
        ("text/html\r\nX-Evil: 1", "application/octet-stream"),
    ],
)
def test_content_types_are_kept_when_they_look_like_one(given, cleaned):
    assert clean_content_type(given) == cleaned


def stored(size):
    return TaskFile(
        1, 7, "old.bin", "application/octet-stream", size, "0" * 64, T0, "you"
    )


def upload(name, size):
    return FileUpload(name, "application/octet-stream", b"\0" * size)


def test_files_within_the_limits_fit():
    check_room(
        7, [stored(60 * MB)], [upload("a.bin", MAX_FILE_SIZE), upload("b.bin", 15 * MB)]
    )


def test_a_file_over_25_mb_is_refused_with_its_size():
    with pytest.raises(
        InvalidTask, match=r"big\.bin is 26 MB: a file can be at most 25 MB\."
    ):
        check_room(7, [], [upload("big.bin", MAX_FILE_SIZE + MB)])


def test_files_taking_the_task_over_100_mb_are_refused():
    with pytest.raises(
        InvalidTask,
        match=r"#7 would hold 101 MB of files: a task holds at most 100 MB\. It has 90 MB already\.",
    ):
        check_room(7, [stored(90 * MB)], [upload("a.bin", 11 * MB)])


def test_a_new_task_is_refused_without_its_number():
    with pytest.raises(
        InvalidTask,
        match=r"^These files add up to 101 MB: a task holds at most 100 MB\.$",
    ):
        check_room(
            None,
            [],
            [upload(f"{n}.bin", 20 * MB) for n in range(5)] + [upload("x.bin", MB)],
        )


def test_a_file_a_few_bytes_over_25_mb_is_more_than_25_mb():
    with pytest.raises(
        InvalidTask, match=r"a\.bin is more than 25 MB: a file can be at most 25 MB\."
    ):
        check_room(7, [], [upload("a.bin", MAX_FILE_SIZE + 1)])


def test_a_few_bytes_over_the_limit_are_more_than_the_limit():
    with pytest.raises(
        InvalidTask,
        match=r"#7 would hold more than 100 MB of files: a task holds at most 100 MB\. It has 99 MB already\.",
    ):
        check_room(7, [stored(99 * MB)], [upload("a.bin", MB + 8)])


def test_exactly_100_mb_fits():
    check_room(7, [stored(MAX_TASK_SIZE - MB)], [upload("a.bin", MB)])


# Agents' files: the same signer's name is replaced, anyone else's gets a number.


def held(file_id, name, by, size=10):
    return TaskFile(file_id, 7, name, "text/html", size, "0" * 64, T0, by)


def staged(name, size=10):
    return StagedFile(name, "text/html", size, "1" * 64)


def test_a_new_name_is_kept_and_replaces_nothing():
    [placed] = place(7, [staged("report.html")], [held(1, "spec.pdf", "you")], "build")

    assert (placed.name, placed.replaces) == ("report.html", None)


def test_a_name_the_same_signer_attached_replaces_its_file_whatever_the_case():
    mine = held(2, "report.html", "build")

    [placed] = place(
        7, [staged("Report.HTML")], [held(1, "spec.pdf", "you"), mine], "build"
    )

    assert (placed.name, placed.replaces) == ("Report.HTML", mine)


def test_a_name_i_or_another_signer_hold_gets_a_number():
    files = [held(1, "report.html", "you"), held(2, "shot.png", "review")]

    placed = place(7, [staged("report.html"), staged("shot.png")], files, "build")

    assert [(p.name, p.replaces) for p in placed] == [
        ("report (2).html", None),
        ("shot (2).png", None),
    ]


def test_attaching_again_a_name_that_got_a_number_replaces_the_numbered_file():
    """The builder's report.html became report (2).html beside mine: its next round replaces that one, never adding a
    report (3).html."""
    numbered = held(2, "report (2).html", "build")

    [placed] = place(
        7, [staged("report.html")], [held(1, "report.html", "you"), numbered], "build"
    )

    assert (placed.name, placed.replaces) == ("report (2).html", numbered)


def test_two_files_of_one_name_in_one_attach_both_stay():
    first, second = place(7, [staged("a.txt"), staged("dir/a.txt")], [], "build")

    assert (first.name, second.name) == ("a.txt", "a (2).txt")


def test_a_file_being_replaced_leaves_its_room():
    files = [
        held(1, "spec.pdf", "you", 75 * MB),
        held(2, "report.html", "build", 20 * MB),
    ]

    [placed] = place(7, [staged("report.html", MAX_FILE_SIZE)], files, "build")

    assert placed.replaces == files[1]
    with pytest.raises(
        InvalidTask,
        match=r"^#7 would hold 101 MB of files: a task holds at most 100 MB\. It has 76 MB already\.$",
    ):
        place(
            7,
            [staged("report.html", MAX_FILE_SIZE)],
            [*files, held(3, "x.bin", "review", MB)],
            "build",
        )


def test_my_files_and_the_agents_count_together():
    files = [
        held(1, "spec.pdf", "you", 50 * MB),
        held(2, "shot.png", "review", 40 * MB),
    ]

    with pytest.raises(
        InvalidTask,
        match=r"^#7 would hold 101 MB of files: a task holds at most 100 MB\. It has 90 MB already\.$",
    ):
        place(7, [staged("report.html", 11 * MB)], files, "build")


def test_an_agent_s_file_over_25_mb_is_refused_with_its_size():
    with pytest.raises(
        InvalidTask, match=r"^big\.bin is 26 MB: a file can be at most 25 MB\.$"
    ):
        place(7, [staged("big.bin", MAX_FILE_SIZE + MB)], [], "build")


def test_once_my_file_is_gone_attaching_again_replaces_the_signer_s_numbered_copy():
    numbered = held(2, "report (2).html", "build")

    [placed] = place(7, [staged("report.html")], [numbered], "build")

    assert (placed.name, placed.replaces) == ("report.html", numbered)


def test_a_numbered_copy_of_another_name_or_signer_is_left_alone():
    files = [
        held(2, "report (2).htm", "build"),
        held(3, "report (3).html", "review"),
        held(4, "notes (2).html", "build"),
    ]

    [placed] = place(7, [staged("report.html")], files, "build")

    assert (placed.name, placed.replaces) == ("report.html", None)


def test_an_agent_signing_you_never_replaces_my_files():
    """An agent whose workflow id is `you` signs like me: my files stay mine."""
    mine = held(1, "report.html", "you")

    [placed] = place(7, [staged("report.html")], [mine], "you")

    assert (placed.name, placed.replaces) == ("report (2).html", None)
