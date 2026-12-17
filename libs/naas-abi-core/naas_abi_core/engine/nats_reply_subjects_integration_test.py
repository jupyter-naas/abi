"""Reply subjects nobody predicts (finding E2).

Every module may publish to ``_INBOX.*.*``: the reply subject of a request is
all that keeps another module from answering it first. nats-py names it with a
NUID (a fixed prefix and a stepped sequence) plus 16 random bits, so a module
that answered one request of a connection Nexus shares between modules learned
enough to answer the next one, meant for another module. A real ``nats-server``
and the SDK transport Nexus calls modules with.
"""

from __future__ import annotations

import asyncio

import nats
import pytest
from naas_abi_core.engine.nats_test_server import (
    native_nats_server,
    nats_server_binary,
)
from naas_abi_sdk.transport import Transport

pytestmark = pytest.mark.skipif(
    nats_server_binary() is None, reason="nats-server is not installed"
)


def test_two_requests_share_no_predictable_reply_subject(tmp_path):
    with native_nats_server(tmp_path) as url:

        async def main():
            module = await nats.connect(url)
            replies: list[str] = []

            async def answer(msg):
                replies.append(msg.reply)
                if len(replies) == 4:
                    # The 4th request: the module that answered three replays
                    # what it saw and guesses from it, before the real answer.
                    seen = replies[:3]
                    for earlier in seen:
                        prefix, token = earlier.rsplit(".", 1)
                        for forged in (earlier, f"{prefix}.{token[:12]}{'0' * 14}"):
                            await module.publish(forged, b"forged")
                    await module.flush()
                    await asyncio.sleep(0.1)
                await module.publish(msg.reply, b"real")

            await module.subscribe("probe", cb=answer)
            await module.flush()
            transport = Transport(url, "token", timeout=2)
            try:
                nc = await transport.connect()
                answers = [
                    (await nc.request("probe", b"", timeout=2)).data for _ in range(4)
                ]
            finally:
                await transport.close()
                await module.close()
            assert answers == [b"real"] * 4
            prefixes = {reply.rsplit(".", 1)[0] for reply in replies}
            tokens = [reply.rsplit(".", 1)[1] for reply in replies]
            assert len(prefixes) == 1  # one response inbox per connection
            # nats-py's NUID keeps its first 12 characters from one request to
            # the next; these share nothing a module could step from.
            assert len({token[:12] for token in tokens}) == len(tokens)

        asyncio.run(main())
