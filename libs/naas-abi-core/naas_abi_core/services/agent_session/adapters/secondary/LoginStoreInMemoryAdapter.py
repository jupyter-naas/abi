"""Logins and their orders in this process's memory (tests, development)."""

from __future__ import annotations

import threading

from naas_abi_core.services.agent_session.AgentSessionPorts import StoreConflict
from naas_abi_core.services.agent_session.LoginPorts import (
    Login,
    LoginOrder,
    LoginStore,
    StoredLoginNotFound,
)


class LoginStoreInMemoryAdapter(LoginStore):
    def __init__(self) -> None:
        self._logins: dict[str, Login] = {}
        self._orders: dict[tuple[str, str], LoginOrder] = {}
        self._lock = threading.Lock()

    def create_login(self, login: Login) -> Login:
        with self._lock:
            if login.id in self._logins:
                raise StoreConflict(f"Login {login.id} exists")
            stored = self._logins[login.id] = login.but(version=1)
            return stored

    def put_login(self, login: Login) -> Login:
        with self._lock:
            current = self._logins.get(login.id)
            if current is None or current.version != login.version:
                raise StoreConflict(f"Login {login.id} is at another version")
            stored = self._logins[login.id] = login.but(version=login.version + 1)
            return stored

    def get_login(self, login_id: str) -> Login:
        with self._lock:
            login = self._logins.get(login_id)
        if login is None:
            raise StoredLoginNotFound(login_id)
        return login

    def logins_of(self, owner: str, *, kind: str | None = None) -> list[Login]:
        with self._lock:
            found = [
                x
                for x in self._logins.values()
                if x.owner == owner and (kind is None or x.kind == kind)
            ]
        return sorted(found, key=lambda x: (x.created_at, x.id))

    def delete_login(self, login: Login) -> None:
        with self._lock:
            current = self._logins.get(login.id)
            if current is None:
                return
            if current.version != login.version:
                raise StoreConflict(f"Login {login.id} is at another version")
            del self._logins[login.id]

    def get_order(self, owner: str, kind: str) -> LoginOrder | None:
        with self._lock:
            return self._orders.get((owner, kind))

    def put_order(self, order: LoginOrder) -> LoginOrder:
        key = (order.owner, order.kind)
        with self._lock:
            current = self._orders.get(key)
            if (current.version if current is not None else 0) != order.version:
                raise StoreConflict("The order is at another version")
            stored = self._orders[key] = order.but(version=order.version + 1)
            return stored
