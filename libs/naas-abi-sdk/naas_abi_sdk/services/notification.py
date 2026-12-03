"""Notification facade for modules: send and close notifications.

A module is a producer. It puts each notification in one of the four
categories (``needs_you``, ``agent_finished``, ``mentions``, ``security``)
with a stable key, and closes a wait by that key when it gets an answer. Keys
are the module's own: another producer's key is another item. The
module needs ``notification:Notify`` and ``notification:Close`` in its
approved manifest. When the platform does not offer notifications, ``notify``
keeps nothing, sends nothing and returns ``[]``.
"""

from __future__ import annotations

from naas_abi_sdk.services._codec import ServiceProxy

NEEDS_YOU = "needs_you"
AGENT_FINISHED = "agent_finished"
MENTIONS = "mentions"
SECURITY = "security"
CATEGORIES = (NEEDS_YOU, AGENT_FINISHED, MENTIONS, SECURITY)


class NotificationService(ServiceProxy):
    domain = "notification"

    async def notify(
        self,
        recipients: list[str],
        category: str,
        key: str,
        title: str,
        body: str,
        link: str,
        container: str | None = None,
        closable_by_recipient: bool = False,
    ) -> list[str]:
        """One item per recipient (user principal ids) and ``key``; the ids of
        the items kept. Safe to do again: an open item gets the new text and
        nothing is sent again; a closed item does not change. ``link`` is a
        path in the web app; push text is short and never a secret."""
        return await self._request(
            "notify",
            recipients=list(recipients),
            category=category,
            key=key,
            title=title,
            body=body,
            link=link,
            container=container,
            closable_by_recipient=closable_by_recipient,
        )

    async def close(self, key: str) -> int:
        """Close the open items with ``key`` for every recipient; how many."""
        return await self._request("close", key=key)
