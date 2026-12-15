"""What a "Needs you" item of the work service is: one wait, one request of a coordinator or one write request of a
Master, in the inbox of the people who answer it."""

from dataclasses import dataclass


@dataclass(frozen=True)
class Item:
    """One "Needs you" item, as the work service opened it.

    `ref`: what it is about, which a sync finds it by (`wait:<wait id>@<began>:<who>`, `request:<id>`,
    `master-request:<id>`). `key`: its notification key, `work/<organisation>/<kind>/<n>`, never used again.
    `recipients`: the principal ids of the people it goes to. `title`, `body`: fixed text, with no text that an agent
    wrote. `link`: a path in the web app. `container`: the IAM container it comes from (its project's, else its
    workspace's). `notified`: the notification service took it; until then each sync sends it again."""

    ref: str
    key: str
    recipients: tuple[str, ...]
    title: str
    body: str
    link: str
    container: str | None = None
    notified: bool = False


@dataclass(frozen=True)
class ItemPlace:
    """Where an item comes from: its workspace (for its link), the name of its project or workspace (for its text),
    and its IAM container (None: not known)."""

    workspace_id: str
    name: str
    container: str | None = None
