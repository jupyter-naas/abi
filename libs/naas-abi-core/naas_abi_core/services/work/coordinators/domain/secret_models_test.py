from naas_abi_core.services.work.coordinators.domain.secret_models import (
    ORGANISATION_NO_SECRETS,
    ScopeSecret,
    SecretMasks,
    SecretsScope,
)


def test_a_scope_is_a_project_s_or_a_workspace_s_alone():
    assert SecretsScope("w1", 3, "acme/web").project_id == 3
    assert SecretsScope("w1", None, "acme").project_id is None


def test_a_listed_secret_and_its_masks_hold_no_more_than_they_say():
    assert ScopeSecret("TOKEN", "organisation", None).description == ""
    assert ScopeSecret("TOKEN", "workspace", "w1").scope_id == "w1"
    assert SecretMasks("TOKEN", ("v",)).masks == ("v",)
    assert ORGANISATION_NO_SECRETS.startswith(
        "The organisation coordinator uses no secrets"
    )
