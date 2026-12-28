"""``nexus:OpenSession``: Nexus opened a session for a person (#2136).

A sign-in is two facts. The identity service records the code exchange
(``identity:SignIn``, ``signed_in``); Nexus may still refuse to open a session after
it (a suspended account, an email already in use), and records that refusal as an
``identity:SignIn`` ``failed``. ``OpenSession`` is the fact in between that both
miss: the person now holds a Nexus session. It is published once, when the session
cookie is issued, with the provider and the method of the sign-in, never the
session's id, a token or an email. Its property IRIs are the identity events' own,
so a reader takes its ``user_id`` as it takes a sign-in's.
"""

from __future__ import annotations

from typing import ClassVar

from naas_abi_core.services.event.ontologies.modules.EventOntology import LogProcess

_NEXUS = "http://ontology.naas.ai/nexus/"
_IDENTITY = "http://ontology.naas.ai/abi/identity/"


class OpenSession(LogProcess):
    """nexus:OpenSession: a person's Nexus session opened after a sign-in."""

    _class_uri: ClassVar[str] = f"{_NEXUS}OpenSession"
    _name: ClassVar[str] = "Open Session"
    _property_uris: ClassVar[dict] = {
        "provider": f"{_IDENTITY}provider",
        "user_id": f"{_IDENTITY}userId",
        "method": f"{_IDENTITY}method",
    }
    _object_properties: ClassVar[set[str]] = set()

    provider: str | None = None
    user_id: str | None = None
    method: str | None = None


OpenSession.model_rebuild()

__all__ = ["OpenSession"]
