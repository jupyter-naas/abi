from naas_abi_core.services.work.runs.domain.scan import added_lines


def test_the_added_lines_of_a_patch_are_what_the_branch_brings():
    patch = "--- a/x\n+++ b/x\n@@ -1,2 +1,2 @@\n keep\n-gone\n+new one\n+++ two\n"

    assert added_lines(patch) == "new one\n++ two"


def test_a_patch_with_no_hunk_says_nothing_of_the_file():
    assert added_lines("Binary files a/key.bin and b/key.bin differ\n") is None
    assert added_lines("") is None


def test_a_hunk_that_adds_nothing_brings_nothing():
    assert added_lines("@@ -1,2 +1 @@\n keep\n-gone\n") == ""
