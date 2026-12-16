from dataclasses import dataclass

from naas_abi_core.services.work.runs.domain.changes import (
    ChangeLimits,
    ShownFile,
    is_binary,
    shown,
)


@dataclass(frozen=True)
class Entry:
    path: str
    patch: str | None = None
    status: str = "modified"
    additions: int = 1
    deletions: int = 0
    old_path: str | None = None


def patch(size: int) -> str:
    """A patch of `size` bytes."""
    head = "@@ -1 +1 @@\n+"
    return head + "x" * (size - len(head))


def test_each_file_keeps_its_fields_and_its_patch_in_the_forge_s_order():
    found = shown(
        [
            Entry("b.py", "@@ -1 +1 @@\n-a\n+b"),
            Entry("new.py", "@@ -0,0 +1 @@\n+x", "renamed", 1, 0, "old.py"),
        ]
    )

    assert found.files == (
        ShownFile("b.py", "modified", 1, 0, "@@ -1 +1 @@\n-a\n+b"),
        ShownFile("new.py", "renamed", 1, 0, "@@ -0,0 +1 @@\n+x", "old.py"),
    )
    assert found.truncated is False


def test_a_binary_file_has_no_patch():
    binary = "diff --git a/i.png b/i.png\nBinary files a/i.png and b/i.png differ"

    [file] = shown([Entry("i.png", binary)]).files

    assert (file.patch, file.binary, file.too_large) == (None, True, False)
    assert is_binary("GIT binary patch\nliteral 3\n")
    assert not is_binary("@@ -1 +1 @@\n+Binary files are fine in text")


def test_a_file_the_forge_gave_no_patch_has_none_and_no_flag():
    [file] = shown([Entry("big.lock", None)]).files

    assert (file.patch, file.binary, file.too_large) == (None, False, False)


def test_a_patch_over_the_limit_of_one_file_is_too_large_and_the_others_keep_theirs():
    limits = ChangeLimits(files=10, file_patch=100, patches=1000)

    files = shown(
        [
            Entry("a.py", patch(100)),
            Entry("b.py", patch(101)),
            Entry("c.py", patch(50)),
        ],
        limits=limits,
    ).files

    assert [(f.path, f.too_large, f.patch is None) for f in files] == [
        ("a.py", False, False),
        ("b.py", True, True),
        ("c.py", False, False),
    ]


def test_patches_past_the_limit_of_all_of_them_are_too_large():
    limits = ChangeLimits(files=10, file_patch=100, patches=150)

    files = shown(
        [Entry("a.py", patch(100)), Entry("b.py", patch(60)), Entry("c.py", patch(50))],
        limits=limits,
    ).files

    # b would pass the total: it has none; c still fits after a.
    assert [(f.path, f.too_large) for f in files] == [
        ("a.py", False),
        ("b.py", True),
        ("c.py", False),
    ]
    assert files[1].additions == 1  # its counts stay


def test_a_list_longer_than_the_limit_is_cut():
    found = shown(
        [Entry(f"{n}.py", patch(20)) for n in range(5)], limits=ChangeLimits(3)
    )

    assert [f.path for f in found.files] == ["0.py", "1.py", "2.py"]
    assert found.truncated is True


def test_a_list_the_forge_cut_says_so():
    assert shown([Entry("a.py", "@@ -1 +1 @@\n+a")], truncated=True).truncated is True
