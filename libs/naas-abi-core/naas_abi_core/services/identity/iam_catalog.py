"""The ``identity`` action catalog: the configured OIDC providers.

A provider is a platform resource, ``abi:identity:provider/<name>``.
``Authenticate`` creates or refreshes the token's IAM user, as the engine, once
the caller is allowed it; ``SignIn`` runs the provider side of a relying
party's sign-in with the provider's client secret, which never leaves the
engine. A code exchange and a refresh also resolve (and may create) the user:
they need ``SignIn`` and ``Authenticate``.
"""

from __future__ import annotations

from naas_abi_core.services.iam.catalog import (
    ActionCatalog,
    ActionSpec,
    ResourceType,
    event_types,
)

SERVICE = "identity"
SUBJECT_PREFIX = "abi.identity.v1"
# The namespace of its event types (``ActionSpec.events``); each names the actions
# it realizes (``abi:realizesAction``) in ``ontologies/modules/IdentityEventOntology.ttl``.
EVENTS = "http://ontology.naas.ai/abi/identity/"
# A person's interactive sign-in (a code exchanged: SignIn and Authenticate), its
# failure, or a refresh refused to a suspended user; never a token verification.
SIGN_IN_EVENTS = event_types(EVENTS, "SignIn")
# A person ending their session at a relying party (#1941): its refresh token
# revoked and the provider's end-session URL asked, both under SignIn.
SIGN_OUT_EVENTS = event_types(EVENTS, "SignOut")


def _action(
    name: str,
    level: str,
    *subjects: str,
    description: str = "",
    events: tuple[str, ...] = (),
) -> ActionSpec:
    return ActionSpec(
        name=name,
        level=level,  # type: ignore[arg-type]
        resource_types=("provider",),
        subjects=tuple(f"{SUBJECT_PREFIX}.{s}" for s in subjects),
        description=description,
        events=events,
    )


CATALOG = ActionCatalog(
    service=SERVICE,
    # 2: ProvisionUser and FindProvisionedUser.
    # 3: UpdateProvisionedUser and DeleteProvisionedUser (the platform's Users page).
    version=3,
    resource_types=(
        ResourceType(
            "provider",
            id="opaque",
            placement="platform",
            description="A configured OIDC identity provider, by name.",
        ),
    ),
    actions=(
        _action("ListProviders", "list", "list_providers"),
        _action("GetProvider", "read", "get_provider"),
        _action(
            "VerifyToken",
            "read",
            "verify_token",
            description="Verify an ID token of the provider, with no side effect.",
        ),
        _action(
            "Authenticate",
            "write",
            "authenticate",
            description="Verify an ID token and resolve its IAM user, created on first sign-in.",
            events=SIGN_IN_EVENTS,
        ),
        _action(
            "SignIn",
            "write",
            "authorization_url",
            "exchange_code",
            "refresh",
            "revoke",
            "end_session_url",
            description=(
                "Run a relying party's sign-in at the provider, with its client secret. "
                "Exchanging a code or refreshing also needs identity:Authenticate."
            ),
            events=(*SIGN_IN_EVENTS, *SIGN_OUT_EVENTS),
        ),
        _action(
            "ProvisionUser",
            "admin",
            "provision_user",
            description=(
                "Make sure a person exists at the provider (an invitation's first "
                "step). Nexus checks the inviting person's rights, then calls as api."
            ),
        ),
        _action("FindProvisionedUser", "read", "find_provisioned_user"),
        _action(
            "UpdateProvisionedUser",
            "admin",
            "update_provisioned_user",
            description=(
                "Rename a person at the provider, or disable or enable their sign-in "
                "there. Nexus checks the administrator's rights, then calls as api."
            ),
        ),
        _action(
            "DeleteProvisionedUser",
            "admin",
            "delete_provisioned_user",
            description=(
                "Delete a person's account at the provider. Nexus checks the "
                "administrator's rights, then calls as api."
            ),
        ),
    ),
)
