"""Secrets in the rendered configuration: put in place after the YAML is parsed.

The configuration is a Jinja template rendered to YAML text. A secret value
printed into that text would be parsed as YAML: a value holding a quote and a
newline closes its scalar and adds keys of its own on the next boot. Instead,
each ``{{ secret.X }}`` prints a random token (``finalize``), the YAML is parsed
with the tokens in it, and each token is replaced by its value in the scalar
that holds it (``RenderedSecrets.load``). A value never reaches the YAML parser.

The scalar keeps the type YAML gives it: a quoted or block scalar stays a
string; a plain one without an explicit tag is typed from its value, as when
the value was printed (``port: {{ secret.PORT }}`` is an int, an empty value is
null).

Only a value printed as it is gets a token. A filter or an expression that makes
a new string from it (``{{ secret.X | lower }}``, ``{{ secret.A ~ secret.B }}``)
prints that string into the YAML: keep secrets bare in a configuration.
Statements see the value itself (``{% if secret.X %}``).
"""

from __future__ import annotations

import re
import secrets
from typing import Any

import yaml


class SecretValue(str):
    """A secret's value as the template sees it. Printed, it is a token."""

    _owner: RenderedSecrets


def finalize(value: Any) -> Any:
    """Jinja's ``finalize``: a ``SecretValue`` prints as its token."""
    if isinstance(value, SecretValue):
        return value._owner.token(value)
    return value


class RenderedSecrets:
    """The secrets printed by one rendering, by token."""

    def __init__(self) -> None:
        nonce = secrets.token_hex(12)
        # Closed by "-end": a digit printed right after a token is not part of
        # it ("{{ secret.A }}0" is never token 10).
        self._pattern = re.compile(rf"abi-secret-{nonce}-[0-9]+-end")
        self._prefix = f"abi-secret-{nonce}-"
        self._values: dict[str, str] = {}

    def value(self, text: str) -> SecretValue:
        """``text`` as a value the template prints as a token."""
        value = SecretValue(text)
        value._owner = self
        return value

    def token(self, value: str) -> str:
        token = f"{self._prefix}{len(self._values)}-end"
        self._values[token] = str.__str__(value)
        return token

    def _put_back(self, text: str) -> str:
        # One pass: a value is never scanned for tokens itself.
        return self._pattern.sub(lambda match: self._values[match.group(0)], text)

    def load(self, text: str) -> Any:
        """``yaml.safe_load`` of ``text``, with every token replaced by its value."""
        owner = self

        class _Loader(yaml.SafeLoader):
            def compose_scalar_node(self, anchor: Any) -> yaml.ScalarNode:
                event = self.peek_event()
                implicit = event.tag is None or event.tag == "!"
                node = super().compose_scalar_node(anchor)
                if owner._pattern.search(node.value):
                    node.value = owner._put_back(node.value)
                    if implicit and node.style is None:
                        node.tag = self.resolve(
                            yaml.ScalarNode, node.value, (True, False)
                        )
                return node

        loader = _Loader(text)
        try:
            return loader.get_single_data()
        finally:
            loader.dispose()
