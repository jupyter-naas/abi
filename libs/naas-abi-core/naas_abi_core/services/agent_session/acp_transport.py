"""The ACP library's ``Transport`` seam over an ``AgentConnection`` byte stream:
newline-delimited JSON, one JSON-RPC message per line."""

from __future__ import annotations

import json
from typing import Any

from naas_abi_core import logger
from naas_abi_core.services.agent_session.AgentSessionPorts import AgentConnection

MAX_LINE_BYTES = 50 * 1024 * 1024  # the ACP library's own default buffer


class ByteStreamTransport:
    """``acp.Transport``: ``send``, ``receive`` (None at end of stream), ``close``.

    ``close`` only stops this end from sending: the process belongs to whoever
    opened it, and ``AgentConnection.close`` stops it.
    """

    def __init__(self, connection: AgentConnection) -> None:
        self._connection = connection
        self._buffer = bytearray()
        self._closed = False
        self._eof = False

    async def send(self, message: dict[str, Any]) -> None:
        if self._closed:
            raise ConnectionError("Transport closed")
        line = json.dumps(message, separators=(",", ":"), ensure_ascii=False)
        await self._connection.write(line.encode() + b"\n")

    async def receive(self) -> dict[str, Any] | None:
        while True:
            newline = self._buffer.find(b"\n")
            if newline >= 0:
                line = bytes(self._buffer[:newline]).strip()
                del self._buffer[: newline + 1]
                if not line:
                    continue
                try:
                    message = json.loads(line)
                except ValueError:
                    logger.debug("agent_session: a line that is not JSON was dropped")
                    continue
                if isinstance(message, dict):
                    return message
                continue
            if self._eof:
                return None
            chunk = await self._connection.read()
            if not chunk:
                self._eof = True
                if self._buffer.strip():
                    self._buffer.extend(b"\n")  # a last line with no newline
                continue
            self._buffer.extend(chunk)
            if len(self._buffer) > MAX_LINE_BYTES:
                raise ConnectionError("An ACP frame is larger than 50 MiB")

    async def close(self) -> None:
        self._closed = True
