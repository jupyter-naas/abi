import pytest

from naas_abi_core.services.work.sizes import MB, human_size


@pytest.mark.parametrize(
    ("size", "text"),
    [
        (0, "0 B"),
        (1023, "1023 B"),
        (1024, "1 KB"),
        (1536, "1.5 KB"),
        (180_000, "176 KB"),
        (MB - 1, "1 MB"),
        (MB - 600, "1023 KB"),
        (MB, "1 MB"),
        (25 * MB, "25 MB"),
        (26 * MB + MB // 3, "26.3 MB"),
        (100 * MB + 1, "100 MB"),
    ],
)
def test_sizes_read_like_a_file_browser(size, text):
    assert human_size(size) == text
