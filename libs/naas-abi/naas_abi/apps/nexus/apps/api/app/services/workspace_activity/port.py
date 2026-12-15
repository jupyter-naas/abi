"""Workspace activity: the changes made in a workspace, as its members read them.

A service records a change after its write succeeded (``recorder.record_activity``);
a member reads the workspace's changes, each kept only when they may read the resource
it names (``ReadAccessPort``). Recording never fails a write.
"""

from __future__ import annotations

from abc import ABC, abstractmethod
from collections.abc import Iterable
from dataclasses import dataclass
from datetime import datetime
from typing import Any

ACTIONS = ("created", "updated", "deleted", "run", "paused", "resumed")

# What a change is made to. A type no reader knows is never shown (deny by default).
GRAPH = "graph"
ONTOLOGY = "ontology"
DATASET = "dataset"
SLIDES = "slides"
DOCUMENTS = "documents"
SHEETS = "sheets"
FILE = "file"
APP = "app"
ORCHESTRATION = "orchestration"
# The work service's: a project (its id), a task (``<project id>/<task id>``, its stored
# project), a workflow (its id, which counts per workspace) and a schedule
# (``<project id>/<schedule id>``, its stored project).
WORK_PROJECT = "work_project"
WORK_TASK = "work_task"
WORK_WORKFLOW = "work_workflow"
WORK_SCHEDULE = "work_schedule"
# A person's own coordinator (``<person>/<kind>:<id>``, its place: ``project:3``,
# ``workspace:<id>``, ``organisation:<id>``), a person's own Master (``<person>``), and
# the organisation's Settings › Coordinators (``-``): what their own pages read.
WORK_COORDINATOR = "work_coordinator"
WORK_MASTER = "work_master"
WORK_COORDINATOR_SETTINGS = "work_coordinator_settings"
RESOURCE_TYPES = (
    GRAPH,
    ONTOLOGY,
    DATASET,
    SLIDES,
    DOCUMENTS,
    SHEETS,
    FILE,
    APP,
    ORCHESTRATION,
    WORK_PROJECT,
    WORK_TASK,
    WORK_WORKFLOW,
    WORK_SCHEDULE,
    WORK_COORDINATOR,
    WORK_MASTER,
    WORK_COORDINATOR_SETTINGS,
)


class InvalidActivityQuery(ValueError):
    """A read the store cannot answer: an unknown type, a malformed cursor."""


@dataclass(frozen=True)
class ActivityEntry:
    id: str
    workspace_id: str
    actor_id: str | None
    action: str
    resource_type: str
    resource_id: str
    summary: str
    created_at: datetime  # naive UTC
    actor_name: str = ""
    # What the resource is called (a task's title, a deck's): its id may be unreadable.
    # Empty on changes recorded before it was kept, or when nothing names the resource.
    label: str = ""

    @property
    def cursor(self) -> tuple[datetime, str]:
        return (self.created_at, self.id)


@dataclass(frozen=True)
class ActivityPage:
    entries: list[ActivityEntry]
    # The ``before`` of the next (older) page; None when there is none.
    next_before: str | None


class ActivityStorePort(ABC):
    """Where the changes are kept, newest first."""

    @abstractmethod
    async def append(self, entry: ActivityEntry) -> None: ...

    @abstractmethod
    async def latest(
        self, workspace_id: str, resource_type: str, resource_id: str
    ) -> ActivityEntry | None:
        """The newest change of one resource."""

    @abstractmethod
    async def touch(self, entry_id: str, *, summary: str, label: str, at: datetime) -> None:
        """Move a change to ``at`` with a new summary and label (a burst of saves is one
        change)."""

    @abstractmethod
    async def page(
        self,
        workspace_id: str,
        *,
        resource_type: str | None = None,
        resource_id: str | None = None,
        before: tuple[datetime, str] | None = None,
        limit: int = 50,
    ) -> list[ActivityEntry]:
        """The workspace's changes older than ``before`` (created_at, id), newest first."""


class ReadAccessPort(ABC):
    """Which resources of a workspace a member may read, as each service decides it."""

    @abstractmethod
    async def readable(
        self, user: Any, workspace_id: str, resource_type: str, resource_ids: Iterable[str]
    ) -> set[str]: ...
