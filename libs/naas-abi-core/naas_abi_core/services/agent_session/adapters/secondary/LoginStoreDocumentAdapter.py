"""Logins and their orders in the Document Service.

Namespace ``naas_abi_core.services.agent_session`` (the sessions' own), used as
the service (``own_storage``):

- ``logins``: one document per login, id ``<login id>``; written with
  ``if_version``. Indexes ``owner`` and ``created_at``. The token is only in
  ``sealed`` (nonce and ciphertext, AES-256-GCM).
- ``login_orders``: one document per owner and kind, id ``<owner>#<kind>``:
  the order's entries (login ids and ``organisation``).
"""

from __future__ import annotations

from typing import Any

from naas_abi_core.services.agent_session.adapters.secondary.login_codec import (
    login_from_data,
    login_to_data,
    order_from_data,
    order_id,
    order_to_data,
)
from naas_abi_core.services.agent_session.adapters.secondary.SessionStoreDocumentAdapter import (
    NAMESPACE,
)
from naas_abi_core.services.agent_session.AgentSessionPorts import StoreConflict
from naas_abi_core.services.agent_session.LoginPorts import (
    Login,
    LoginOrder,
    LoginStore,
    StoredLoginNotFound,
)
from naas_abi_core.services.document.DocumentPort import (
    CollectionSpec,
    DocumentNotFound,
    FieldSpec,
    Predicate,
    VersionConflict,
)
from naas_abi_core.services.document.DocumentService import DocumentService
from naas_abi_core.services.iam.enforcement import own_storage

LOGINS = "logins"
ORDERS = "login_orders"


class LoginStoreDocumentAdapter(LoginStore):
    def __init__(self, documents: DocumentService | None = None) -> None:
        """``documents``: bound to this adapter's namespace; the engine binds it
        through ``wire_services`` instead."""
        self._documents = documents
        self._ensured = False

    def wire_services(self, services: Any) -> None:
        self._documents = own_storage(services.document.for_namespace(NAMESPACE))
        self._ensured = False

    def _store(self) -> DocumentService:
        documents = self._documents
        if documents is None:
            raise RuntimeError(
                "The agent_session login store is not wired to a Document Service"
            )
        if not self._ensured:
            documents.ensure_collection(
                CollectionSpec(
                    name=LOGINS,
                    fields=(
                        FieldSpec(name="owner", type="string", indexed=True),
                        FieldSpec(name="created_at", type="datetime", indexed=True),
                    ),
                )
            )
            documents.ensure_collection(
                CollectionSpec(
                    name=ORDERS,
                    fields=(FieldSpec(name="owner", type="string", indexed=True),),
                )
            )
            self._ensured = True
        return documents

    # -- logins ---------------------------------------------------------------------

    def create_login(self, login: Login) -> Login:
        try:
            stored = self._store().put(
                LOGINS, login.id, login_to_data(login), if_version=0
            )
        except VersionConflict as exc:
            raise StoreConflict(f"Login {login.id} exists") from exc
        return login.but(version=stored.version)

    def put_login(self, login: Login) -> Login:
        if login.version < 1:
            raise StoreConflict(f"Login {login.id} was never stored")
        try:
            stored = self._store().put(
                LOGINS, login.id, login_to_data(login), if_version=login.version
            )
        except (VersionConflict, DocumentNotFound) as exc:
            raise StoreConflict(f"Login {login.id} is at another version") from exc
        return login.but(version=stored.version)

    def get_login(self, login_id: str) -> Login:
        try:
            document = self._store().get(LOGINS, login_id)
        except (DocumentNotFound, ValueError):
            raise StoredLoginNotFound(login_id) from None
        return login_from_data(document.data, document.version)

    def logins_of(self, owner: str, *, kind: str | None = None) -> list[Login]:
        where: list[Predicate] = [("owner", "eq", owner)]
        logins = [
            login_from_data(d.data, d.version)
            for d in self._store().iterate(
                LOGINS, where=where, order_by=("created_at", "asc")
            )
        ]
        return [x for x in logins if kind is None or x.kind == kind]

    def delete_login(self, login: Login) -> None:
        try:
            self._store().delete(LOGINS, login.id, if_version=login.version)
        except DocumentNotFound:
            return
        except VersionConflict as exc:
            if not self._store().exists(LOGINS, login.id):
                return  # deleted by another call: nothing to do
            raise StoreConflict(f"Login {login.id} is at another version") from exc

    # -- orders ---------------------------------------------------------------------

    def get_order(self, owner: str, kind: str) -> LoginOrder | None:
        try:
            document = self._store().get(ORDERS, order_id(owner, kind))
        except DocumentNotFound:
            return None
        return order_from_data(document.data, document.version)

    def put_order(self, order: LoginOrder) -> LoginOrder:
        try:
            stored = self._store().put(
                ORDERS,
                order_id(order.owner, order.kind),
                order_to_data(order),
                if_version=order.version,
            )
        except (VersionConflict, DocumentNotFound) as exc:
            raise StoreConflict("The order is at another version") from exc
        return order.but(version=stored.version)
