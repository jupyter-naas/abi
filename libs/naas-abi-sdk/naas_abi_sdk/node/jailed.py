"""Jailed sessions: one sandbox of the machine's gateway for each session.

The node has one OpenShell workspace (a name made from its machine id), with
ABI's provider profiles in it. A session's sandbox is found by its name (a
hash of the session id) and carries the labels ``abi.managed=true``,
``abi.node.session`` and the annotation of the session id. It is made at the
session's first ``open``, from the call's image (pinned by digest), with the
call's network policy (egress denied but for it) and the providers of the
machine-local credentials that the call names: their endpoints, for their
binaries, are allowed too. It stays until ``close_session``, across
processes and restarts of the node, so that ``session/load`` finds the
agent's files; a later ``open`` attaches a credential it did not have. Its
containers stop with the gateway (``abi-node down``, a restart of the
machine), and the gateway then shows it in ``Error``: the next ``open``
stops it and starts it again, with its files.

Each machine-local credential is one provider (a name made from the
credential's name, label ``abi.kind=credential``). Its value goes to the
gateway in ``CreateProvider`` only, and a sandbox sees a placeholder that the
sandbox's proxy replaces at the profile's endpoints.
"""

from __future__ import annotations

import logging
import time
from collections.abc import Callable, Mapping, Sequence
from dataclasses import dataclass
from typing import Any

from naas_abi_sdk.node.policy import NetworkPolicy
from naas_abi_sdk.node.state import NodeState
from naas_abi_sdk.openshell.client import (
    SANDBOX_HOME,
    SANDBOX_PROCESS_ENVIRONMENT,
    STARTABLE_PHASES,
    OpenShellClient,
    OpenShellError,
    OpenShellProcess,
    image_reference_ok,
    label_value,
    load_profiles,
    sandbox_policy,
    short_name,
    stubs,
)

logger = logging.getLogger(__name__)

LABEL_MANAGED = "abi.managed"
LABEL_NODE = "abi.node"
LABEL_SESSION = "abi.node.session"
LABEL_KIND = "abi.kind"
ANNOTATION_SESSION = "abi.node.session"
ANNOTATION_OWNER = "abi.owner"
ANNOTATION_IMAGE = "abi.image"
ANNOTATION_CREDENTIAL = "abi.credential"
KIND_CREDENTIAL = "credential"
# After a start of the gateway: how long the node waits for the gateway's own
# start of the sandboxes it had (a few seconds on a laptop).
SETTLE_SECONDS = 20.0
_MOVING_PHASES = frozenset(
    {
        "SANDBOX_PHASE_PROVISIONING",
        "SANDBOX_PHASE_STARTING",
        "SANDBOX_PHASE_STOPPING",
        "SANDBOX_PHASE_SUSPENDING",
        "SANDBOX_PHASE_DELETING",
    }
)


class OpenRefused(Exception):
    """An ``open`` the node refuses: ``code`` and a clear reason."""

    def __init__(self, code: str, message: str) -> None:
        super().__init__(message)
        self.code = code


@dataclass(frozen=True)
class Credential:
    name: str
    profile: str
    env_var: str


def provider_name(credential: str) -> str:
    return short_name("k", credential)


def sandbox_name(session_id: str) -> str:
    return short_name("s", session_id)


class JailedSessions:
    """Sessions in the machine's gateway (see the module docstring)."""

    def __init__(
        self,
        client: OpenShellClient,
        state: NodeState,
        *,
        machine_id: str,
        profiles: Sequence[Mapping[str, Any]] | None = None,
    ) -> None:
        self.client = client
        self.state = state
        self.machine_id = machine_id
        self.workspace = short_name("n", "abi-node", machine_id)
        self.profiles = list(load_profiles(None) if profiles is None else profiles)
        self._profile_by_id = {str(p["id"]): p for p in self.profiles}

    # -- the workspace and the credentials -----------------------------------------

    def prepare(self) -> None:
        """The node's workspace with ABI's profiles, and every machine-local
        credential registered (and none that was removed)."""
        self.client.ensure_workspace(
            self.workspace,
            labels={LABEL_MANAGED: "true", LABEL_NODE: label_value(self.machine_id)},
            profiles=self.profiles,
        )
        self.sync_credentials()

    def ready(self) -> bool:
        try:
            self.client.identity()
            return True
        except OpenShellError:
            return False

    def credentials(self) -> dict[str, Credential]:
        return {
            name: Credential(name, entry["profile"], entry["env_var"])
            for name, entry in self.state.credentials().items()
        }

    def profile(self, profile_id: str) -> Mapping[str, Any] | None:
        return self._profile_by_id.get(profile_id)

    def profile_hosts(self, profile_id: str) -> list[str]:
        data = self._profile_by_id.get(profile_id) or {}
        return [str(e["host"]) for e in data.get("endpoints") or ()]

    def register(self, credential: Credential) -> None:
        """The credential's provider, made again with the value on disk (an
        earlier one goes first: sandboxes that had it get it again at their
        next ``open``)."""
        value = self.state.credential_value(credential.name)
        name = provider_name(credential.name)
        self.client.delete_providers(self.workspace, [name])
        self.client.create_provider(
            self.workspace,
            name,
            profile=credential.profile,
            credentials={credential.env_var: value},
            labels={LABEL_MANAGED: "true", LABEL_KIND: KIND_CREDENTIAL},
            annotations={ANNOTATION_CREDENTIAL: credential.name},
            scrub=value,
        )

    def unregister(self, name: str) -> None:
        self.client.delete_providers(self.workspace, [provider_name(name)])

    def sync_credentials(self) -> None:
        wanted = self.credentials()
        index = self.state.credentials()
        found = {
            p.metadata.annotations.get(ANNOTATION_CREDENTIAL, ""): p.metadata.name
            for p in self.client.providers(
                self.workspace, f"{LABEL_MANAGED}=true,{LABEL_KIND}={KIND_CREDENTIAL}"
            )
        }
        for name, provider in found.items():
            if name not in wanted:
                self.client.delete_providers(self.workspace, [provider])
        for name, credential in wanted.items():
            if name not in found or index[name].get("registered") != "yes":
                self.register(credential)
                self.state.mark_registered(name)

    # -- sessions -----------------------------------------------------------------------

    def _session_credentials(
        self, names: Sequence[str], policy: NetworkPolicy
    ) -> list[Credential]:
        known = self.credentials()
        missing = [n for n in names if n not in known]
        if missing:
            raise OpenRefused(
                "CREDENTIAL_MISSING",
                "This machine has no credential "
                + ", ".join(sorted(missing))
                + ": add it with abi-node credential add <name>",
            )
        chosen = [known[n] for n in dict.fromkeys(names)]
        for credential in chosen:
            blocked = [
                h for h in self.profile_hosts(credential.profile) if policy.blocks(h)
            ]
            if blocked:
                raise OpenRefused(
                    "CREDENTIAL_BLOCKED",
                    f"The session's network policy blocks {', '.join(blocked)}, "
                    f"which credential {credential.name} needs",
                )
        return chosen

    def ensure_sandbox(
        self,
        session_id: str,
        *,
        owner: str,
        image: str,
        policy: NetworkPolicy,
        credentials: Sequence[str],
    ) -> str:
        """The session's sandbox, ready, with the credentials' providers
        attached; made at the first call. Returns its name."""
        if not image_reference_ok(image):
            raise OpenRefused(
                "IMAGE_NOT_PINNED",
                "The sandbox image must be pinned by digest (<name>@sha256:<digest>)",
            )
        chosen = self._session_credentials(credentials, policy)
        providers = [provider_name(c.name) for c in chosen]
        name = sandbox_name(session_id)
        found = self.client.sandbox(self.workspace, name)
        if found is None:
            self.state.note_image(image)
            self.client.create_sandbox(
                self.workspace,
                name,
                image=image,
                policy=sandbox_policy(policy.rules()),
                providers=providers,
                labels={
                    LABEL_MANAGED: "true",
                    LABEL_SESSION: label_value(session_id),
                },
                annotations={
                    ANNOTATION_SESSION: session_id,
                    ANNOTATION_OWNER: owner,
                    ANNOTATION_IMAGE: image,
                },
            )
            try:
                self.client.wait_ready(self.workspace, name)
                for provider in providers:
                    self.client.wait_provider(self.workspace, name, provider)
            except BaseException:
                self.client.delete_sandbox(self.workspace, name)
                raise
            return name
        meta = found.metadata
        if meta.annotations.get(ANNOTATION_SESSION) != session_id:
            raise OpenRefused("SANDBOX_CONFLICT", "Another session holds this sandbox")
        if meta.annotations.get(ANNOTATION_IMAGE, image) != image:
            logger.warning(
                "Session %s keeps its sandbox from its first image", session_id
            )
        # A sandbox whose containers stopped with the gateway (abi-node down,
        # a restart of the machine) is in Error: it is stopped, then started.
        self.client.ensure_running(self.workspace, name)
        attached = set(found.spec.providers)
        for provider in providers:
            if provider in attached:
                continue
            try:
                self.client.attach(self.workspace, name, provider)
            except OpenShellError as exc:
                if exc.code != "ALREADY_EXISTS":
                    raise
                self.client.wait_provider(self.workspace, name, provider)
        return name

    async def open(
        self,
        sandbox: str,
        argv: Sequence[str],
        *,
        env: Mapping[str, str],
        cwd: str,
        tty: bool,
        cols: int,
        rows: int,
    ) -> tuple[OpenShellProcess, str]:
        """Start ``argv`` in the sandbox, under the run wrapper; returns it and
        its working folder as the agent sees it."""
        workdir = SANDBOX_HOME if cwd in ("", ".") else f"{SANDBOX_HOME}/{cwd}"
        environment = dict(SANDBOX_PROCESS_ENVIRONMENT)
        environment.update(env)
        process = await self.client.open_process(
            self.workspace,
            sandbox,
            list(argv),
            env=environment,
            workdir=workdir,
            tty=tty,
            cols=cols,
            rows=rows,
        )
        return process, workdir

    def settle(
        self,
        seconds: float = SETTLE_SECONDS,
        *,
        clock: Callable[[], float] = time.monotonic,
        sleep: Callable[[float], None] = time.sleep,
    ) -> list[str]:
        """After the node started the gateway: wait for the gateway's own
        start of each sandbox, then stop each one it left in ``Error``.

        The sandboxes' containers stop with the gateway, or the old ones are
        still bound to it. At its start the gateway shows each sandbox in its
        old phase, then starts it again, and some go to ``Error``
        ("already bound to another supervisor"): ``StartSandbox`` refuses
        that phase. A stopped sandbox starts at its session's next ``open``
        (``ensure_running``), with its files. A sandbox is settled when the
        gateway does not start it (stopped, suspended, completed) or when
        the gateway wrote it since the first look and it is not moving; the
        wait ends after ``seconds``. Returns the sandboxes stopped."""
        pb = stubs()[1]
        selector = f"{LABEL_MANAGED}=true"
        first = {
            s.metadata.name: s.metadata.resource_version
            for s in self.client.sandboxes(self.workspace, selector)
        }
        deadline = clock() + seconds
        while True:
            current = list(self.client.sandboxes(self.workspace, selector))
            moving = []
            for sandbox in current:
                phase = pb.SandboxPhase.Name(sandbox.status.phase)
                if phase in STARTABLE_PHASES:
                    continue
                written = sandbox.metadata.resource_version != first.get(
                    sandbox.metadata.name
                )
                if phase in _MOVING_PHASES or not written:
                    moving.append(sandbox.metadata.name)
            if not moving or clock() >= deadline:
                break
            sleep(0.5)
        stopped = []
        for sandbox in current:
            name = sandbox.metadata.name
            if pb.SandboxPhase.Name(sandbox.status.phase) != "SANDBOX_PHASE_ERROR":
                continue
            try:
                self.client.stop_sandbox(self.workspace, name)
            except OpenShellError as exc:
                logger.warning("Sandbox %s stays in Error: %s", name, exc)
                continue
            stopped.append(name)
        return stopped

    def close_session(self, session_id: str) -> bool:
        name = sandbox_name(session_id)
        if self.client.sandbox(self.workspace, name) is None:
            return False
        self.client.delete_sandbox(self.workspace, name)
        return True

    def sessions(self) -> list[str]:
        return sorted(
            s.metadata.annotations.get(ANNOTATION_SESSION, s.metadata.name)
            for s in self.client.sandboxes(self.workspace, f"{LABEL_MANAGED}=true")
        )

    def remove_all(self) -> int:
        """Delete every sandbox and provider of the node; returns the sandboxes."""
        names = [
            s.metadata.name
            for s in self.client.sandboxes(self.workspace, f"{LABEL_MANAGED}=true")
        ]
        for name in names:
            self.client.delete_sandbox(self.workspace, name)
        providers = [
            p.metadata.name
            for p in self.client.providers(self.workspace, f"{LABEL_MANAGED}=true")
        ]
        self.client.delete_providers(self.workspace, providers)
        return len(names)
