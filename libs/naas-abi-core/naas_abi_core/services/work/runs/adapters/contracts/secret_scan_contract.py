"""Generic tests every SecretScan adapter must pass. Subclass and provide a `scan` fixture where project `WEB`'s agents
are given `STRIPE_KEY` (value `STRIPE_VALUE`), `DEPLOY_KEY` (a PEM key whose body line is `PEM_LINE`) and `UNUSED`
(a value in no text), project `EMPTY`'s agents none, and project `BROKEN`'s agents `STRIPE_KEY` and `GONE`, which the
scan can't read. The values are fakes."""

import pytest

from naas_abi_core.services.work.runs.domain.models import SecretsUnopened

WEB, EMPTY, BROKEN = 10, 11, 12
STRIPE_VALUE = "fake-stripe-value-for-the-scan-contract"
PEM_LINE = "MIIBOgIBAAJBAKj34GkxFhD9" + "x" * 8
PEM_VALUE = f"-----BEGIN TEST KEY-----\n{PEM_LINE}\n-----END TEST KEY-----\n"
UNUSED_VALUE = "a-value-that-no-text-holds"
VALUES = (STRIPE_VALUE, PEM_VALUE, PEM_LINE, UNUSED_VALUE)


def no_value_in(*outputs: object) -> bool:
    """Whether no secret value shows in what came back, as a string or as a repr."""
    return not any(
        value in f"{output!s} {output!r}" for output in outputs for value in VALUES
    )


class SecretScanContract:
    async def test_the_secrets_whose_value_a_text_holds_come_back_by_name(self, scan):
        held = await scan.held(
            WEB, ["nothing here", f"STRIPE = '{STRIPE_VALUE}'", "nor here"]
        )

        assert held == ("STRIPE_KEY",)
        assert no_value_in(held)

    async def test_each_secret_comes_back_once_whatever_texts_hold_it(self, scan):
        held = await scan.held(
            WEB, [STRIPE_VALUE, f"again {STRIPE_VALUE}", f"key:\n{PEM_LINE}\n"]
        )

        assert sorted(held) == ["DEPLOY_KEY", "STRIPE_KEY"]

    async def test_a_line_of_a_multi_line_value_counts_as_its_value(self, scan):
        assert await scan.held(WEB, [f"added\n{PEM_LINE}\nmore"]) == ("DEPLOY_KEY",)

    async def test_texts_without_a_value_hold_none(self, scan):
        assert await scan.held(WEB, ["sk-test-elsewhere", ""]) == ()
        assert await scan.held(WEB, []) == ()

    async def test_a_project_whose_agents_get_no_secret_holds_none(self, scan):
        assert await scan.held(EMPTY, [STRIPE_VALUE]) == ()

    async def test_secrets_it_can_t_scan_are_named_and_nothing_is_said_of_the_others(
        self, scan
    ):
        with pytest.raises(SecretsUnopened) as unopened:
            await scan.held(BROKEN, [STRIPE_VALUE])

        assert unopened.value.names == ("GONE",)
        assert no_value_in(unopened.value)
