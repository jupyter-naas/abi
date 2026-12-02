import json

import pytest

from naas_abi_core.services.work.master.domain.fitting import encoded_size, fit_text

pytestmark = pytest.mark.anyio


def test_size_is_counted_as_the_links_encode_it():
    assert encoded_size("ab") == 4
    assert encoded_size("�") == len('"\\ufffd"')


def test_text_that_fits_is_kept_whole():
    assert fit_text("hello", 100) == ("hello", False)


def test_text_is_cut_to_its_encoded_budget_even_when_it_s_all_escapes():
    text, cut = fit_text("�" * 1000, 600)

    assert cut and len(json.dumps(text)) <= 600 and len(json.dumps(text + "�")) > 600
