"""The ``abi-node`` commands (``cli.main`` calls ``main`` on Python 3.11+).

No command prints, logs or writes the machine's key or a credential's value
anywhere but its own 0600 file (and a credential's value to the local
gateway, which keeps it as a provider).
"""

from __future__ import annotations

import argparse
import asyncio
import contextlib
import getpass
import logging
import os
import shutil
import signal
import sys
import time
from collections.abc import Callable, Mapping, Sequence
from dataclasses import dataclass
from typing import Any, TextIO

from naas_abi_sdk.node import node_version
from naas_abi_sdk.node.cli import (
    DEFAULT_PROFILES,
    EXIT_FAILED,
    EXIT_OK,
    MAX_CREDENTIAL_BYTES,
)
from naas_abi_sdk.node.direct import DirectSessions
from naas_abi_sdk.node.enrol import EnrolError, enrol, machine_facts
from naas_abi_sdk.node.gateway import SERVER_NAME, GatewayError, LocalGateway
from naas_abi_sdk.node.jailed import JailedSessions
from naas_abi_sdk.node.server import (
    EXIT_REVOKED,
    REVOKED_MESSAGE,
    CallFailed,
    NodeServer,
)
from naas_abi_sdk.node.state import (
    NodePaths,
    NodeRecord,
    NodeState,
    NodeStateError,
    check_credential_name,
    default_paths,
    running_node,
    single_node,
)

logger = logging.getLogger("abi-node")

GATEWAY_READY_SECONDS = 120.0
DOWN_WAIT_SECONDS = 30.0
# How long ``remove`` tries to revoke the key before it goes on without.
REVOKE_SECONDS = 30.0


@dataclass
class Context:
    """What a command works with; tests give their own."""

    paths: NodePaths
    out: TextIO
    err: TextIO
    stdin: TextIO
    gateway_factory: Callable[[NodePaths, NodeRecord], LocalGateway] | None = None
    client_factory: Callable[[LocalGateway], Any] | None = None
    transport_factory: Callable[..., Any] | None = None

    @property
    def state(self) -> NodeState:
        return NodeState(self.paths)

    def say(self, text: str) -> None:
        print(text, file=self.out)

    def warn(self, text: str) -> None:
        print(text, file=self.err)

    def gateway(self, record: NodeRecord) -> LocalGateway:
        if self.gateway_factory is not None:
            return self.gateway_factory(self.paths, record)
        return LocalGateway(self.paths, record.machine_id, port=record.gateway_port)

    def client(self, gateway: LocalGateway) -> Any:
        if self.client_factory is not None:
            return self.client_factory(gateway)
        from naas_abi_sdk.openshell.client import OpenShellClient

        return OpenShellClient(
            gateway=gateway.address, tls=gateway.tls_material, server_name=SERVER_NAME
        )

    def transport(self, record: NodeRecord, key: str, **options: Any) -> Any:
        if self.transport_factory is not None:
            return self.transport_factory(record, key, **options)
        from naas_abi_sdk.transport import Transport

        options.setdefault("name", f"abi-node {record.name}")
        options.setdefault("allow_reconnect", True)
        options.setdefault("max_reconnect_attempts", -1)
        return Transport(record.nats_url, key, **options)


# -- the parser ----------------------------------------------------------------------


def parser() -> argparse.ArgumentParser:
    top = argparse.ArgumentParser(
        prog="abi-node",
        description="Run ABI agent sessions on this machine, in local sandboxes.",
    )
    top.add_argument("--version", action="version", version=node_version())
    top.add_argument("-v", "--verbose", action="store_true", help="debug logs")
    commands = top.add_subparsers(dest="command", required=True, metavar="COMMAND")

    enrol_cmd = commands.add_parser(
        "enrol", help="enrol this machine with a code from Nexus"
    )
    enrol_cmd.add_argument("api_url", help="ABI's API, https://<api host>")
    enrol_cmd.add_argument(
        "--code", required=True, help="the code Nexus shows: XXXX-XXXX"
    )
    enrol_cmd.add_argument("--name", help="the machine's name (default: its host name)")

    up = commands.add_parser("up", help="run the node in the foreground")
    up.add_argument(
        "--allow-direct",
        action="store_true",
        help="also run sessions directly as you, with no sandbox, when the "
        "engine asks for it",
    )

    commands.add_parser(
        "status", help="show the node's enrolment, gateway and sessions"
    )

    credential = commands.add_parser("credential", help="machine-local credentials")
    actions = credential.add_subparsers(dest="action", required=True, metavar="ACTION")
    add = actions.add_parser("add", help="add or replace one (its value on stdin)")
    add.add_argument(
        "name", help="the name the engine asks for, e.g. ANTHROPIC_API_KEY"
    )
    add.add_argument("--profile", help="its provider profile (e.g. abi-claude-code)")
    add.add_argument(
        "--env-var", help="the variable the agent reads (default: the name)"
    )
    actions.add_parser("list", help="list the names (never a value)")
    remove_credential = actions.add_parser("remove", help="remove one")
    remove_credential.add_argument("name")

    commands.add_parser("down", help="stop the node and its gateway (sandboxes stay)")

    remove = commands.add_parser(
        "remove",
        help="revoke the machine's key; delete its sandboxes, gateway and files",
    )
    remove.add_argument("--yes", action="store_true", help="do not ask to confirm")
    return top


def main(argv: Sequence[str] | None = None, context: Context | None = None) -> int:
    args = parser().parse_args(argv)
    logging.basicConfig(
        level=logging.DEBUG if args.verbose else logging.INFO,
        format="%(asctime)s %(levelname)s %(message)s",
        stream=sys.stderr,
    )
    if not args.verbose:
        for noisy in ("nats", "asyncio", "grpc"):
            logging.getLogger(noisy).setLevel(logging.WARNING)
    ctx = context or Context(default_paths(), sys.stdout, sys.stderr, sys.stdin)
    command = args.command.replace("-", "_")
    if command == "credential":
        command = f"credential_{args.action}"
    try:
        return int(COMMANDS[command](ctx, args))
    except (NodeStateError, EnrolError, GatewayError) as exc:
        ctx.warn(f"abi-node: {exc}")
        return EXIT_FAILED
    except KeyboardInterrupt:
        return 130
    except Exception as exc:  # a message, not a traceback
        # The gateway (OpenShellError), the broker or IAM: the type and the
        # message (never a key: none of them holds one); -v logs the traceback.
        logger.debug("abi-node %s failed", args.command, exc_info=True)
        ctx.warn(f"abi-node: {_describe(exc)}")
        return EXIT_FAILED


def _describe(error: BaseException) -> str:
    code = getattr(error, "code", None)
    text = str(error).strip() or "no detail"
    if isinstance(code, str) and code and code not in text:
        text = f"{code}: {text}"
    return f"{type(error).__name__}: {text}"[:500]


# -- enrol ------------------------------------------------------------------------


def cmd_enrol(ctx: Context, args: argparse.Namespace) -> int:
    state = ctx.state
    state.check()
    record = enrol(state, args.api_url, args.code, name=args.name)
    ctx.say(
        f"Enrolled {record.name} (machine {record.machine_id}) as "
        f"{record.account_name}. Its key is in {ctx.paths.key_file} (mode 600).\n"
        "Start the node: abi-node up"
    )
    return EXIT_OK


# -- up -------------------------------------------------------------------------


def credential_env(state: NodeState) -> Callable[[Sequence[str]], Mapping[str, str]]:
    """The variables of the named credentials, for a direct process."""

    def env(names: Sequence[str]) -> Mapping[str, str]:
        index = state.credentials()
        missing = sorted(set(names) - set(index))
        if missing:
            raise LookupError(", ".join(missing))
        return {index[n]["env_var"]: state.credential_value(n) for n in names}

    return env


def wait_for_gateway(
    client: Any, seconds: float, sleep: Callable[[float], None] = time.sleep
) -> None:
    from naas_abi_sdk.openshell.client import OpenShellError

    deadline = time.monotonic() + seconds
    while True:
        try:
            client.identity()
            return
        except OpenShellError as exc:
            if time.monotonic() >= deadline:
                raise GatewayError(
                    f"The local gateway does not answer after {seconds:.0f} s ({exc.code})"
                ) from None
        sleep(1.0)


def start_gateway(ctx: Context, record: NodeRecord) -> tuple[LocalGateway, Any, bool]:
    """The gateway, its client, and whether it was started now."""
    gateway = ctx.gateway(record)
    gateway.check_docker()
    warning = gateway.check_host_networking()
    if warning:
        ctx.warn(warning)
    started = gateway.start()
    if started:
        logger.info(
            "Local gateway %s started on %s", gateway.container, gateway.address
        )
    client = ctx.client(gateway)
    try:
        wait_for_gateway(client, GATEWAY_READY_SECONDS)
    except GatewayError:
        ctx.warn(gateway.logs())
        raise
    return gateway, client, started


def cmd_up(ctx: Context, args: argparse.Namespace) -> int:
    state = ctx.state
    state.check()
    record = state.record()
    key = state.key()
    with single_node(ctx.paths):
        _, client, started = start_gateway(ctx, record)
        jailed = JailedSessions(client, state, machine_id=record.machine_id)
        jailed.prepare()
        if started:
            # The sandboxes the gateway left in Error start at their next open.
            stopped = jailed.settle()
            if stopped:
                logger.info(
                    "%d sandbox(es) stopped after the gateway's start: each "
                    "starts again at its session's next open",
                    len(stopped),
                )
        direct = DirectSessions(ctx.paths.sessions_dir)
        facts = machine_facts()
        server = NodeServer(
            record,
            key,
            transport_factory=lambda key, **options: ctx.transport(
                record, key, **options
            ),
            jailed=jailed,
            direct=direct,
            allow_direct=bool(args.allow_direct),
            facts=(facts.os, facts.arch, facts.node_version),
            credential_env=credential_env(state),
            save_key=state.save_key,
            save_record=state.save_record,
        )
        if args.allow_direct:
            ctx.warn(
                "Direct mode is allowed: a session the engine opens in direct "
                "mode runs as you, with your files and logins, and no sandbox."
            )
        try:
            code = asyncio.run(serve(server))
        finally:
            with contextlib.suppress(Exception):
                client.close()
        if code == EXIT_REVOKED:
            ctx.warn(f"abi-node: {REVOKED_MESSAGE}")
        return code


async def serve(server: NodeServer) -> int:
    """Run ``server`` until SIGINT or SIGTERM (a clean stop) or a revoked key."""
    loop = asyncio.get_running_loop()
    for signum in (signal.SIGINT, signal.SIGTERM):
        loop.add_signal_handler(signum, server.request_stop)
    try:
        return await server.run()
    except CallFailed as exc:
        if exc.code == "REVOKED":
            await server.shutdown()
            return EXIT_REVOKED
        raise
    finally:
        for signum in (signal.SIGINT, signal.SIGTERM):
            loop.remove_signal_handler(signum)


# -- status ---------------------------------------------------------------------


def cmd_status(ctx: Context, args: argparse.Namespace) -> int:
    state = ctx.state
    state.check()
    if not state.enrolled:
        ctx.say("Not enrolled: run abi-node enrol <api url> --code XXXX-XXXX")
        return EXIT_FAILED
    record = state.record()
    pid = running_node(ctx.paths)
    lines = [
        f"Machine:     {record.name} ({record.machine_id})",
        f"Account:     {record.account_name}",
        f"API:         {record.api_url}",
        f"Broker:      {record.nats_url}",
        f"Key:         {record.key_id}"
        + (f", expires {record.key_expires_at}" if record.key_expires_at else ""),
        f"Node:        {'running (pid ' + str(pid) + ')' if pid else 'stopped'}",
    ]
    gateway = ctx.gateway(record)
    try:
        gateway.check_docker()
        running = gateway.running()
        lines.append(
            f"Gateway:     {gateway.container} "
            + (f"running on {gateway.address}" if running else "stopped")
        )
    except GatewayError as exc:
        running = False
        lines.append(f"Gateway:     {exc}")
    credentials = state.credentials()
    lines.append(f"Credentials: {', '.join(sorted(credentials)) or 'none'}")
    direct = DirectSessions(ctx.paths.sessions_dir).sessions()
    jailed: list[str] = []
    if running:
        try:
            client = ctx.client(gateway)
            jailed = JailedSessions(
                client, state, machine_id=record.machine_id
            ).sessions()
            client.close()
        except Exception as exc:  # noqa: BLE001 - status shows what it can
            lines.append(f"Sandboxes:   cannot read them ({type(exc).__name__})")
    lines.append(
        f"Sandboxes:   {len(jailed)}" + (f" ({', '.join(jailed)})" if jailed else "")
    )
    lines.append(f"Direct:      {len(direct)} session folder(s)")
    ctx.say("\n".join(lines))
    return EXIT_OK


# -- credentials ------------------------------------------------------------------


def read_value(stdin: TextIO, err: TextIO) -> str:
    """A credential's value from stdin (no echo on a terminal)."""
    if stdin.isatty():
        value = getpass.getpass("Value (not shown): ", stream=err)
    else:
        value = stdin.read(MAX_CREDENTIAL_BYTES + 1)
    value = value.removesuffix("\n")
    value = value.removesuffix("\r")
    if not value:
        raise NodeStateError(
            "No value on stdin: pipe it in, e.g. abi-node credential add NAME < file"
        )
    if len(value.encode()) > MAX_CREDENTIAL_BYTES or "\0" in value or "\n" in value:
        raise NodeStateError("The value is one line of at most 64 KiB")
    return value


def credential_profile(
    name: str, profile: str | None, env_var: str | None
) -> tuple[str, str]:
    """The credential's profile and variable, checked against ABI's profiles."""
    from naas_abi_sdk.openshell.client import env_name_ok, load_profiles

    variable = env_var or name
    if not env_name_ok(variable):
        raise NodeStateError(
            f"{variable!r} is not a variable name: give --env-var (e.g. ANTHROPIC_API_KEY)"
        )
    chosen = profile or DEFAULT_PROFILES.get(variable)
    if chosen is None:
        raise NodeStateError(
            f"No default profile for {variable}: give --profile "
            f"({', '.join(sorted(set(DEFAULT_PROFILES.values())))})"
        )
    profiles = {str(p["id"]): p for p in load_profiles(None)}
    if chosen not in profiles:
        raise NodeStateError(
            f"Unknown profile {chosen!r}: {', '.join(sorted(profiles))}"
        )
    variables = {
        str(v)
        for c in profiles[chosen].get("credentials") or ()
        for v in c.get("env_vars") or ()
    }
    if variable not in variables:
        raise NodeStateError(
            f"Profile {chosen} reads {', '.join(sorted(variables))}, not {variable}"
        )
    return chosen, variable


def _running_gateway(
    ctx: Context, record: NodeRecord
) -> tuple[LocalGateway, Any] | None:
    gateway = ctx.gateway(record)
    try:
        if not gateway.running():
            return None
    except GatewayError:
        return None
    return gateway, ctx.client(gateway)


def cmd_credential_add(ctx: Context, args: argparse.Namespace) -> int:
    state = ctx.state
    state.check()
    record = state.record()
    name = check_credential_name(args.name)
    profile, variable = credential_profile(name, args.profile, args.env_var)
    value = read_value(ctx.stdin, ctx.err)
    state.save_credential(name, value, profile, variable)
    del value
    found = _running_gateway(ctx, record)
    if found is None:
        ctx.say(
            f"Credential {name} kept ({profile}, {variable}): the gateway gets it at the next abi-node up"
        )
        return EXIT_OK
    _, client = found
    try:
        jailed = JailedSessions(client, state, machine_id=record.machine_id)
        jailed.prepare()
    finally:
        client.close()
    ctx.say(
        f"Credential {name} kept and registered with the local gateway ({profile}, {variable})"
    )
    return EXIT_OK


def cmd_credential_list(ctx: Context, args: argparse.Namespace) -> int:
    state = ctx.state
    state.check()
    credentials = state.credentials()
    if not credentials:
        ctx.say("No credentials on this machine")
        return EXIT_OK
    for name, entry in sorted(credentials.items()):
        registered = (
            "registered" if entry.get("registered") == "yes" else "not registered yet"
        )
        ctx.say(
            f"{name}  {entry.get('profile', '')}  {entry.get('env_var', '')}  {registered}"
        )
    return EXIT_OK


def cmd_credential_remove(ctx: Context, args: argparse.Namespace) -> int:
    state = ctx.state
    state.check()
    name = check_credential_name(args.name)
    if not state.remove_credential(name):
        ctx.warn(f"abi-node: no credential {name} on this machine")
        return EXIT_FAILED
    if state.enrolled:
        record = state.record()
        found = _running_gateway(ctx, record)
        if found is not None:
            _, client = found
            try:
                JailedSessions(client, state, machine_id=record.machine_id).unregister(
                    name
                )
            finally:
                client.close()
    ctx.say(f"Credential {name} removed")
    return EXIT_OK


# -- down and remove ------------------------------------------------------------


def stop_node(ctx: Context) -> bool:
    """SIGTERM to the running ``abi-node up``; waits for it. True when one ran."""
    pid = running_node(ctx.paths)
    if pid is None:
        return False
    if pid > 0:
        with contextlib.suppress(ProcessLookupError):
            os.kill(pid, signal.SIGTERM)
    deadline = time.monotonic() + DOWN_WAIT_SECONDS
    while running_node(ctx.paths) is not None:
        if time.monotonic() >= deadline:
            raise NodeStateError(
                f"The node (pid {pid}) did not stop in {DOWN_WAIT_SECONDS:.0f} s"
            )
        time.sleep(0.2)
    return True


def cmd_down(ctx: Context, args: argparse.Namespace) -> int:
    state = ctx.state
    state.check()
    record = state.record()
    if stop_node(ctx):
        ctx.say("Node stopped")
    gateway = ctx.gateway(record)
    gateway.check_docker()
    if gateway.stop():
        ctx.say(f"Gateway {gateway.container} stopped (its sandboxes and state stay)")
    else:
        ctx.say("The gateway was not running")
    return EXIT_OK


async def revoke_own_keys(ctx: Context, record: NodeRecord, key: str) -> None:
    """Revoke the machine's key (and a key left from a rotation) with itself."""
    from naas_abi_proto.iam.v1 import iam_pb2

    from naas_abi_sdk.iam import IamClient
    from naas_abi_sdk.transport import RPCError

    async def quiet(error: Exception) -> None:
        logger.debug("Broker: %s", type(error).__name__)

    transport = ctx.transport(
        record,
        key,
        allow_reconnect=False,
        max_reconnect_attempts=0,
        connect_timeout=10,
        error_cb=quiet,
    )
    try:
        await transport.connect()
        iam = IamClient(transport)
        for key_id in [*record.retired_key_ids, record.key_id]:
            if not key_id:
                continue
            try:
                await iam.revoke_key(
                    iam_pb2.RevokeKeyRequest(
                        principal_id=record.account_id, key_id=key_id
                    )
                )
            except RPCError as exc:
                if exc.code != "NOT_FOUND":
                    raise
    finally:
        with contextlib.suppress(Exception):
            await transport.close()


def cmd_remove(ctx: Context, args: argparse.Namespace) -> int:
    state = ctx.state
    state.check()
    record = state.record()
    if running_node(ctx.paths) is not None:
        raise NodeStateError("The node runs: stop it first (abi-node down)")
    if not args.yes:
        if not ctx.stdin.isatty():
            raise NodeStateError("abi-node remove asks to confirm: give --yes")
        print(
            f"This revokes the key of {record.name} and deletes its sandboxes, its "
            "gateway and its files. Type the machine's name to go on: ",
            end="",
            file=ctx.err,
            flush=True,
        )
        if ctx.stdin.readline().strip() != record.name:
            ctx.warn("Nothing removed")
            return EXIT_FAILED
    failed = False
    try:
        asyncio.run(
            asyncio.wait_for(revoke_own_keys(ctx, record, state.key()), REVOKE_SECONDS)
        )
        ctx.say("The machine's key is revoked")
    except Exception as exc:  # noqa: BLE001 - the local part goes on
        message = str(exc)
        if "authorization violation" in message.lower():
            ctx.say("ABI refuses the machine's key already (revoked)")
        else:
            failed = True
            ctx.warn(
                f"abi-node: could not revoke the machine's key ({type(exc).__name__}): "
                "remove the machine in Nexus to revoke it"
            )
    gateway = ctx.gateway(record)
    try:
        gateway.check_docker()
        removed = gateway.remove(used=state.images())
        ctx.say(f"Removed the gateway and its sandboxes ({removed})")
    except GatewayError as exc:
        failed = True
        ctx.warn(f"abi-node: {exc}: the gateway's containers and volumes may stay")
    for folder in {ctx.paths.state_dir, ctx.paths.config_dir}:
        shutil.rmtree(folder, ignore_errors=True)
    ctx.say(
        f"Removed {ctx.paths.config_dir}"
        + (
            f" and {ctx.paths.state_dir}"
            if ctx.paths.state_dir != ctx.paths.config_dir
            else ""
        )
    )
    return EXIT_FAILED if failed else EXIT_OK


COMMANDS: dict[str, Callable[[Context, argparse.Namespace], int]] = {
    "enrol": cmd_enrol,
    "up": cmd_up,
    "status": cmd_status,
    "credential_add": cmd_credential_add,
    "credential_list": cmd_credential_list,
    "credential_remove": cmd_credential_remove,
    "down": cmd_down,
    "remove": cmd_remove,
}
