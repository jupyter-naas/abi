"""A topic's subscribers take what was published there, never what JetStream
delivered (a fetch another module aimed at the topic)."""

import asyncio
from types import SimpleNamespace

from naas_abi_sdk.bus import ClaimCheckedSubscription


class Subscription:
    def __init__(self, *messages):
        self.queue = list(messages)

    async def next_msg(self, timeout=1.0):
        if not self.queue:
            raise asyncio.TimeoutError()
        return self.queue.pop(0)

    @property
    async def messages(self):
        for msg in list(self.queue):
            yield msg


def _msg(data, reply="", headers=None):
    return SimpleNamespace(subject="orders.eu", data=data, reply=reply, headers=headers)


def test_a_fetch_delivered_on_the_topic_is_dropped():
    delivered = _msg(b"forged", reply="$JS.ACK.naas-abi-x.c.1.5.5.1.0")
    status = _msg(b"", headers={"Status": "408"})
    published = _msg(b"order")

    async def scenario():
        sub = ClaimCheckedSubscription(None, Subscription(delivered, status, published))
        assert (await sub.next_msg(timeout=1)).data == b"order"
        sub = ClaimCheckedSubscription(None, Subscription(delivered, status, published))
        assert [m.data async for m in sub.messages] == [b"order"]

    asyncio.run(scenario())


class Waiting(Subscription):
    """nats-py's next_msg: None or 0 waits for as long as it takes."""

    def __init__(self, *messages):
        super().__init__(*messages)
        self.timeouts = []

    async def next_msg(self, timeout=1.0):
        self.timeouts.append(timeout)
        return await super().next_msg(timeout)


def test_no_timeout_waits_as_nats_py_does():
    from naas_abi_sdk.services.event import LiveEvents

    delivered = _msg(b"forged", reply="$JS.ACK.naas-abi-x.c.1.5.5.1.0")
    published = _msg(b"order")

    async def scenario():
        for timeout in (None, 0):
            inner = Waiting(delivered, published)
            sub = ClaimCheckedSubscription(None, inner)
            assert (await sub.next_msg(timeout=timeout)).data == b"order"
            assert inner.timeouts == [timeout, timeout]
        event = _msg(b'{"_class_uri": "x"}')
        inner = Waiting(delivered, event)
        assert (await LiveEvents(inner, "x").next_msg(timeout=None)) is event
        assert inner.timeouts == [None, None]

    asyncio.run(scenario())
