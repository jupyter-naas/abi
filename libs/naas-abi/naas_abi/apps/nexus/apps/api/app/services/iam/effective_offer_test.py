"""What a workspace gives its people, within what its organization allows (``effective_offer``)."""

from __future__ import annotations

from naas_abi.apps.nexus.apps.api.app.services.iam.container_defaults import effective_offer
from naas_abi.apps.nexus.apps.api.app.services.iam.names import workspace_container
from naas_abi.apps.nexus.apps.api.app.services.iam.ontologies_offer import with_every_file
from naas_abi.apps.nexus.apps.api.app.services.iam.workspace_offer import Offer, offer_document
from naas_abi_core.services.iam.policy import POLICY_VERSION

ACME_WS = workspace_container("org-1", "ws-1")


def _access(every_file: bool = False, **offer) -> dict:
    return with_every_file(offer_document(Offer.of(**offer)), every_file)


def test_what_the_organization_does_not_allow_is_not_effective_offer() -> None:
    access = _access(
        features=["chat", "files"],
        agents=[("bob", "BobAgent"), ("naas_abi", "AbiAgent")],
        ontologies=["a:one.ttl", "a:two.ttl"],
        models=["*"],
    )
    # An organization allowing every ontology file keeps the rest of its limits.
    above = _access(True, features=["chat"], modules=["bob"], models=["gpt-5"])
    offer = effective_offer([access, above], ACME_WS)

    assert offer.features == {"chat"}
    assert offer.agents == {("bob", "BobAgent")}
    assert offer.ontologies == {"a:one.ttl", "a:two.ttl"}
    assert offer.models == {"*"}  # every model the organization allows
    assert effective_offer([access], ACME_WS).features == {"chat", "files"}


def test_a_policy_that_is_no_allow_list_yet_says_nothing() -> None:
    wildcard = {
        "version": POLICY_VERSION,
        "statements": [{"effect": "Allow", "actions": ["*"], "resources": ["*"]}],
    }
    assert effective_offer([wildcard], ACME_WS) is None
