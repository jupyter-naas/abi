from naas_abi_core.services.work.runs.domain.scan import added_lines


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
