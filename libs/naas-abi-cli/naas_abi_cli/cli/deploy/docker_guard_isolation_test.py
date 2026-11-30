"""Coding workspaces are isolated from each other (finding Cn4).

Every workspace used to join one `coding` bridge with coderd, Forgejo and the
API, so it reached every other workspace's dev ports. Through `coder-docker`,
a workspace now runs on a network of its own (`<guard>-ws-<id>`), which only
the stack's hub services (`DOCKER_GUARD_HUBS`, the Compose services on the
coding network) join. These tests run the guard's policy against a fake daemon
that keeps networks; `docker_guard_isolation_e2e_test.py` runs it on Docker.
"""

from __future__ import annotations

import hashlib
import ipaddress
import json
import re
import socket
from typing import Any
from urllib.parse import parse_qsl, unquote

import pytest

from naas_abi_cli.cli.deploy.docker_guard_test import (
    LABEL,
    FakeDaemon,
    _decide,
    ci_policy,
    guard,
)

CODING = "acme_coding"
POOL = "10.213.0.0/16"
OWNER = guard.OWNER_LABEL
HUBS = {
    "coder": ["acme-coder-1", "coder"],
    "forgejo": ["acme-forgejo-1", "forgejo"],
    "abi": ["acme-abi-1", "abi"],
}


def isolating_policy(**overrides: Any):
    settings: dict[str, Any] = {
        "name": "acme-coder",
        "networks": frozenset({CODING}),
        "reserved_names": frozenset({"coder", "forgejo", "abi"}),
        "workspace_subnets": ipaddress.IPv4Network(POOL),
        "hubs": frozenset(HUBS),
    }
    settings.update(overrides)
    return guard.Policy(**settings)


class NetDaemon(FakeDaemon):
    """A daemon that keeps networks, their members and their subnets."""

    def __init__(self, api: str = "1.52") -> None:
        super().__init__()
        self.api = api
        self.nets: dict[str, dict[str, Any]] = {}
        self.connects: list[tuple[str, str, dict[str, Any]]] = []
        self.created_networks: list[dict[str, Any]] = []
        self.removed_networks: list[str] = []
        self.add_network("bridge", "172.17.0.0/16")
        self.add_network(
            CODING, "172.20.0.0/16", labels={"com.docker.compose.network": "coding"}
        )
        self.add_network("acme_abi-network", "172.21.0.0/16")

    # -- State -------------------------------------------------------------------

    def add_network(
        self, name: str, subnet: str, labels: dict[str, str] | None = None
    ) -> str:
        ident = hashlib.sha256(f"net:{name}".encode()).hexdigest()
        self.nets[name] = {
            "Name": name,
            "Id": ident,
            "Labels": labels or {},
            "IPAM": {"Config": [{"Subnet": subnet}]},
            "Containers": {},
        }
        self.networks[name] = ident
        return ident

    def add_hub(
        self, service: str, aliases: list[str] | None = None, project: str = "acme"
    ) -> str:
        name = f"{project}-{service}-1"
        full = self.add_container(name, owner=None, networks=(), mode="bridge")
        self.containers[name]["Name"] = f"/{name}"
        self.containers[name]["Config"]["Labels"] = {
            "com.docker.compose.project": project,
            "com.docker.compose.service": service,
        }
        self.join(
            full, CODING, {"Aliases": aliases or HUBS.get(service, [name, service])}
        )
        self.join(full, "acme_abi-network", {"Aliases": [name, service]})
        return full

    def add_workspace(
        self, name: str, networks: tuple[str, ...], owner: str = "acme-coder"
    ) -> str:
        full = self.add_container(name, owner=owner, networks=(), mode="bridge")
        self.containers[name]["Name"] = f"/{name}"
        for network in networks:
            self.join(full, network, {})
        return full

    def join(self, full: str, network: str, endpoint: dict[str, Any]) -> None:
        data = self.containers[full]
        settings = data.setdefault("NetworkSettings", {}).setdefault("Networks", {})
        settings[network] = {**endpoint, "NetworkID": self.nets[network]["Id"]}
        self.nets[network]["Containers"][full] = {
            "Name": data.get("Name", "").lstrip("/")
        }

    def leave(self, full: str, network: str) -> None:
        self.containers[full]["NetworkSettings"]["Networks"].pop(network, None)
        self.nets[network]["Containers"].pop(full, None)

    def members(self, network: str) -> set[str]:
        return {
            self.containers[c].get("Name", "").lstrip("/")
            for c in self.nets[network]["Containers"]
        }

    def networks_of(self, ref: str) -> set[str]:
        return set(self.containers[ref]["NetworkSettings"]["Networks"])

    def _net(self, ref: str) -> dict[str, Any] | None:
        for data in self.nets.values():
            if ref in (data["Name"], data["Id"]):
                return data
        return None

    # -- API -----------------------------------------------------------------------

    def call(self, method: str, path: str, body: Any = None) -> tuple[int, Any]:
        raw_path, _, query = path.partition("?")
        raw_path = re.sub(r"^/v[0-9]+\.[0-9]+/", "/", raw_path)
        parts = [unquote(p) for p in raw_path.strip("/").split("/")]
        params = dict(parse_qsl(query))
        if parts == ["version"]:
            return 200, {"ApiVersion": self.api, "Version": "29.0.0"}
        if parts == ["containers", "create"] and method == "POST":
            status, made = super().call(method, path, body)
            if status == 201:
                # Docker names the container after the first name given.
                name = next((v for k, v in parse_qsl(query) if k == "name"), "")
                record = self.containers[made["Id"]]
                record["Name"] = f"/{name}"
                # Without one, the hostname is the short id.
                record["Config"]["Hostname"] = body.get("Hostname") or made["Id"][:12]
                record["Config"]["Domainname"] = body.get("Domainname") or ""
                record["NetworkSettings"] = {"Networks": {}}
                mode = (body.get("HostConfig") or {}).get("NetworkMode") or "bridge"
                endpoints = (body.get("NetworkingConfig") or {}).get(
                    "EndpointsConfig"
                ) or {}
                record["HostConfig"]["NetworkMode"] = mode
                for network in endpoints or {mode: {}}:
                    self.join(made["Id"], network, endpoints.get(network) or {})
            return status, made
        if parts == ["containers", "json"] and method == "GET":
            wanted = json.loads(params.get("filters", "{}")).get("label", {})
            found = []
            for key, data in self.containers.items():
                if key != data["Id"]:
                    continue
                labels = data["Config"]["Labels"]
                if all(
                    labels.get(f.split("=", 1)[0]) == f.split("=", 1)[1] for f in wanted
                ):
                    found.append(
                        {
                            "Id": data["Id"],
                            "Names": [data.get("Name", "")],
                            "Labels": labels,
                            "NetworkSettings": data.get("NetworkSettings"),
                        }
                    )
            return 200, found
        if parts[0] == "containers" and method == "DELETE":
            found = self.containers.get(parts[1])
            if found is not None:
                for network in list(found["NetworkSettings"]["Networks"]):
                    self.leave(found["Id"], network)
            return super().call(method, path, body)
        if parts == ["networks"] and method == "GET":
            wanted = json.loads(params.get("filters", "{}")).get("label", {})
            found = [
                {k: v for k, v in data.items() if k != "Containers"}
                for data in self.nets.values()
                if all(
                    data["Labels"].get(f.split("=", 1)[0]) == f.split("=", 1)[1]
                    for f in wanted
                )
            ]
            return 200, found
        if parts == ["networks", "create"] and method == "POST":
            if body["Name"] in self.nets:
                return 409, {
                    "message": f"network with name {body['Name']} already exists"
                }
            subnet = ipaddress.ip_network(body["IPAM"]["Config"][0]["Subnet"])
            for data in self.nets.values():
                for config in data["IPAM"]["Config"]:
                    if ipaddress.ip_network(config["Subnet"]).overlaps(subnet):
                        return 403, {
                            "message": "Pool overlaps with other one on this address space"
                        }
            self.created_networks.append(body)
            ident = self.add_network(
                body["Name"], str(subnet), labels=body.get("Labels")
            )
            self.nets[body["Name"]]["Options"] = body.get("Options")
            self.nets[body["Name"]]["Internal"] = body.get("Internal", False)
            return 201, {"Id": ident, "Warning": ""}
        if parts[0] == "networks" and len(parts) == 2 and method == "GET":
            data = self._net(parts[1])
            return (200, data) if data else (404, {"message": "no such network"})
        if parts[0] == "networks" and len(parts) == 2 and method == "DELETE":
            data = self._net(parts[1])
            if data is None:
                return 404, {"message": "no such network"}
            if data["Containers"]:
                return 403, {
                    "message": "error while removing network: network has active endpoints"
                }
            del self.nets[data["Name"]]
            self.networks.pop(data["Name"], None)
            self.removed_networks.append(data["Name"])
            return 204, None
        if parts[0] == "networks" and parts[2:] == ["connect"]:
            data = self._net(parts[1])
            target = self.containers.get(body["Container"])
            if data is None or target is None:
                return 404, {"message": "not found"}
            if data["Name"] in target["NetworkSettings"]["Networks"]:
                return 403, {
                    "message": "endpoint with name x already exists in network"
                }
            self.connects.append(
                (data["Name"], target["Id"], body.get("EndpointConfig") or {})
            )
            self.join(target["Id"], data["Name"], body.get("EndpointConfig") or {})
            return 200, None
        if parts[0] == "networks" and parts[2:] == ["disconnect"]:
            data = self._net(parts[1])
            target = self.containers.get(body["Container"])
            if data is None or target is None:
                return 404, {"message": "not found"}
            if data["Name"] not in target["NetworkSettings"]["Networks"]:
                return 403, {"message": "container is not connected to the network"}
            self.leave(target["Id"], data["Name"])
            return 200, None
        return super().call(method, path, body)


def _daemon(api: str = "1.52") -> NetDaemon:
    daemon = NetDaemon(api)
    for service in HUBS:
        daemon.add_hub(service)
    return daemon


def _terraform_creates(policy, daemon: NetDaemon, name: str, **top: Any) -> str:
    """What Terraform's Docker provider sends for the workspace template:
    create on the default bridge, disconnect it, connect the coding network,
    start."""
    decision = _decide(
        policy,
        daemon,
        "POST",
        f"/v1.47/containers/create?name={name}",
        {
            # The template sets no hostname: Docker's is the short id.
            "Image": "codercom/enterprise-base:ubuntu",
            "HostConfig": {"NetworkMode": "bridge", "CapDrop": ["CAP_NET_RAW"]},
            **top,
        },
    )
    full = decision.reply[1]["Id"]
    _apply(
        policy, daemon, "POST", "/v1.47/networks/bridge/disconnect", {"Container": full}
    )
    _apply(
        policy,
        daemon,
        "POST",
        f"/v1.47/networks/{CODING}/connect",
        {"Container": full, "EndpointConfig": {"Aliases": [], "IPAMConfig": {}}},
    )
    _decide(policy, daemon, "POST", f"/v1.47/containers/{full}/start")
    return full


def _apply(policy, daemon: NetDaemon, method: str, target: str, body: Any) -> None:
    """A network call as the proxy would run it: answered by the guard, or
    forwarded to the daemon as the guard rewrote it."""
    decision = _decide(policy, daemon, method, target, body)
    if decision.reply is None:
        daemon.call(method, decision.target, json.loads(decision.body))


def _own(full: str) -> str:
    return f"acme-coder-ws-{full[:12]}"


# -- Isolation -------------------------------------------------------------------


def test_a_workspace_runs_on_a_network_of_its_own_with_the_hubs_only() -> None:
    daemon = _daemon()
    # A container on the coding network that is no hub: a workspace made
    # before the stack isolated them, and a service that is not a hub.
    daemon.add_workspace("old-workspace", (CODING,), owner="")
    daemon.containers["old-workspace"]["Config"]["Labels"] = {}
    daemon.add_hub("nexus-web", aliases=["acme-nexus-web-1", "nexus-web"])
    full = _terraform_creates(isolating_policy(), daemon, "coder-alice-ws1")
    own = _own(full)
    assert daemon.networks_of(full) == {own}
    assert daemon.members(own) == {
        "coder-alice-ws1",
        "acme-coder-1",
        "acme-forgejo-1",
        "acme-abi-1",
    }
    assert "coder-alice-ws1" not in daemon.members(CODING)
    network = daemon.nets[own]
    assert network["Labels"] == {LABEL: "acme-coder", OWNER: full}
    subnet = ipaddress.ip_network(network["IPAM"]["Config"][0]["Subnet"])
    assert subnet.subnet_of(ipaddress.ip_network(POOL)) and subnet.prefixlen == 28
    # Egress, like the coding network: a bridge with a gateway.
    assert network["Internal"] is False
    # The hubs answer by their names on it, and never route through it.
    for net, container, endpoint in daemon.connects:
        if container == full:
            continue
        assert net == own
        assert endpoint["GwPriority"] < 0
        service = daemon.containers[container]["Config"]["Labels"][
            "com.docker.compose.service"
        ]
        assert endpoint["Aliases"] == HUBS[service]


def test_two_workspaces_never_share_a_network() -> None:
    daemon = _daemon()
    policy = isolating_policy()
    alice = _terraform_creates(policy, daemon, "coder-alice-ws1")
    bob = _terraform_creates(policy, daemon, "coder-bob-ws1")
    assert _own(alice) != _own(bob)
    assert "coder-bob-ws1" not in daemon.members(_own(alice))
    assert "coder-alice-ws1" not in daemon.members(_own(bob))
    subnets = [
        ipaddress.ip_network(daemon.nets[_own(ws)]["IPAM"]["Config"][0]["Subnet"])
        for ws in (alice, bob)
    ]
    assert not subnets[0].overlaps(subnets[1])
    # The API reaches both sidecars: it is on both networks.
    abi = daemon.containers["acme-abi-1"]["Id"]
    assert {_own(alice), _own(bob)} <= daemon.networks_of(abi)


def test_a_workspace_created_on_the_coding_network_is_moved_to_its_own() -> None:
    daemon = _daemon()
    policy = isolating_policy()
    for top in (
        {"HostConfig": {"NetworkMode": CODING}},
        {
            "HostConfig": {"NetworkMode": "bridge"},
            "NetworkingConfig": {"EndpointsConfig": {CODING: {}}},
        },
    ):
        name = f"coder-alice-{len(daemon.created_networks)}"
        decision = _decide(
            policy,
            daemon,
            "POST",
            f"/containers/create?name={name}",
            {"Image": "codercom/enterprise-base:ubuntu", **top},
        )
        full = decision.reply[1]["Id"]
        assert daemon.networks_of(full) == {_own(full)}
        _decide(policy, daemon, "POST", f"/containers/{full}/start")


def test_a_workspace_starts_on_its_own_network_only() -> None:
    daemon = _daemon()
    policy = isolating_policy()
    alice = _terraform_creates(policy, daemon, "coder-alice-ws1")
    bob = _terraform_creates(policy, daemon, "coder-bob-ws1")
    # On the shared network, on another's, or on its own and another's.
    for extra in (CODING, _own(bob)):
        daemon.join(alice, extra, {})
        for action in ("start", "restart"):
            with pytest.raises(guard.Denied, match="its own network"):
                _decide(policy, daemon, "POST", f"/containers/{alice}/{action}")
        daemon.leave(alice, extra)
    daemon.leave(alice, _own(alice))
    daemon.join(alice, _own(bob), {})
    with pytest.raises(guard.Denied, match="its own network"):
        _decide(policy, daemon, "POST", f"/containers/{alice}/start")
    # A network named as its own but not made for it is refused too.
    daemon.leave(alice, _own(bob))
    stolen = daemon.nets.pop(_own(alice))
    daemon.nets[_own(alice)] = {**stolen, "Labels": {LABEL: "acme-coder", OWNER: bob}}
    daemon.join(alice, _own(alice), {})
    with pytest.raises(guard.Denied, match="not made for"):
        _decide(policy, daemon, "POST", f"/containers/{alice}/start")


def test_a_hub_recreated_since_rejoins_at_the_next_start() -> None:
    daemon = _daemon()
    policy = isolating_policy()
    full = _terraform_creates(policy, daemon, "coder-alice-ws1")
    # `docker compose up` recreates the API: a new container, on the coding
    # network only.
    old = daemon.containers["acme-abi-1"]["Id"]
    daemon.call("DELETE", f"/containers/{old}")
    new = daemon.add_hub("abi")
    assert _own(full) not in daemon.networks_of(new)
    _decide(policy, daemon, "POST", f"/containers/{full}/restart")
    assert _own(full) in daemon.networks_of(new)


def test_removing_a_workspace_removes_its_network() -> None:
    daemon = _daemon()
    policy = isolating_policy()
    full = _terraform_creates(policy, daemon, "coder-alice-ws1")
    decision = _decide(
        policy, daemon, "DELETE", f"/v1.47/containers/{full}?force=1&v=1"
    )
    assert decision.reply is not None and decision.reply[0] == 204
    assert _own(full) in daemon.removed_networks
    assert full not in daemon.containers
    abi = daemon.containers["acme-abi-1"]["Id"]
    assert daemon.networks_of(abi) == {CODING, "acme_abi-network"}


def test_the_guard_keeps_the_networks_in_step() -> None:
    """Every few seconds: hubs recreated since rejoin every workspace's
    network, a network whose workspace is gone goes, and a workspace made
    before the stack isolated them leaves the shared network."""
    daemon = _daemon()
    policy = isolating_policy()
    alice = _terraform_creates(policy, daemon, "coder-alice-ws1")
    gone = _terraform_creates(policy, daemon, "coder-gone-ws1")
    # Its container removed behind the guard's back (the daemon, an operator).
    for network in list(daemon.networks_of(gone)):
        daemon.leave(gone, network)
    del daemon.containers[gone], daemon.containers["coder-gone-ws1"]
    old_abi = daemon.containers["acme-abi-1"]["Id"]
    daemon.call("DELETE", f"/containers/{old_abi}")
    new_abi = daemon.add_hub("abi")
    legacy = daemon.add_workspace("coder-carol-ws1", (CODING,))
    foreign = daemon.add_workspace("coder-dave-ws1", (CODING,), owner="other-coder")
    policy.reconcile(daemon)
    assert _own(alice) in daemon.networks_of(new_abi)
    assert _own(gone) in daemon.removed_networks
    assert daemon.networks_of(legacy) == {_own(legacy)}
    assert daemon.members(_own(legacy)) >= {"coder-carol-ws1", "acme-abi-1"}
    # Another guard's container is not this guard's to move.
    assert daemon.networks_of(foreign) == {CODING}
    # A second pass changes nothing.
    before = (len(daemon.connects), list(daemon.removed_networks))
    policy.reconcile(daemon)
    assert (len(daemon.connects), list(daemon.removed_networks)) == before


def test_subnets_in_use_are_skipped_and_the_pool_has_an_end() -> None:
    daemon = _daemon()
    daemon.add_network("someone-else", "10.213.0.0/27")
    full = _terraform_creates(isolating_policy(), daemon, "coder-alice-ws1")
    subnet = daemon.nets[_own(full)]["IPAM"]["Config"][0]["Subnet"]
    assert subnet == "10.213.0.32/28"
    small = isolating_policy(workspace_subnets=ipaddress.IPv4Network("10.214.0.0/28"))
    _terraform_creates(small, daemon, "coder-bob-ws1")
    with pytest.raises(guard.Denied, match="no free subnet"):
        _terraform_creates(small, daemon, "coder-carol-ws1")


def test_isolation_needs_a_daemon_that_keeps_the_hubs_gateway() -> None:
    """GwPriority (API 1.48, Docker 28): without it a hub would route through
    the last workspace network it joined."""
    with pytest.raises(guard.Denied, match="Docker 28"):
        _terraform_creates(isolating_policy(), _daemon(api="1.47"), "coder-alice-ws1")


# -- Names -----------------------------------------------------------------------


@pytest.mark.parametrize(
    "top",
    [
        {"Hostname": "coder-bob-ws1"},
        {"Hostname": "ws1"},
        {"Hostname": "coder-alice-x", "Domainname": "coder-bob-ws1"},
    ],
)
def test_a_workspace_answers_by_its_container_name_only(top: dict[str, str]) -> None:
    """#913's security review: Docker resolves a container's hostname on its
    networks. A workspace named coder-alice-x with the hostname coder-bob-ws1
    would answer the API's calls to Bob's sidecar, with Bob's secret."""
    with pytest.raises(guard.Denied, match="container name"):
        _decide(
            isolating_policy(),
            _daemon(),
            "POST",
            "/containers/create?name=coder-alice-x",
            {"Image": "codercom/enterprise-base:ubuntu", **top},
        )


def test_a_workspace_takes_no_alias_but_its_name() -> None:
    daemon = _daemon()
    policy = isolating_policy()
    with pytest.raises(guard.Denied, match="container name"):
        _decide(
            policy,
            daemon,
            "POST",
            "/containers/create?name=coder-alice-x",
            {
                "Image": "a",
                "NetworkingConfig": {
                    "EndpointsConfig": {CODING: {"Aliases": ["coder-bob-ws1"]}}
                },
            },
        )
    decision = _decide(
        policy, daemon, "POST", "/containers/create?name=coder-alice-x", {"Image": "a"}
    )
    full = decision.reply[1]["Id"]
    with pytest.raises(guard.Denied, match="container name"):
        _decide(
            policy,
            daemon,
            "POST",
            f"/networks/{CODING}/connect",
            {"Container": full, "EndpointConfig": {"Aliases": ["coder-bob-ws1"]}},
        )
    _decide(
        policy,
        daemon,
        "POST",
        f"/networks/{CODING}/connect",
        {"Container": full, "EndpointConfig": {"Aliases": ["coder-alice-x"]}},
    )
    assert daemon.networks_of(full) == {_own(full)}


@pytest.mark.parametrize("policy", ["isolating", "ci"])
@pytest.mark.parametrize("top", [{"Hostname": "coder-bob-ws1"}, {}])
def test_a_create_names_its_container_once(policy: str, top: dict[str, str]) -> None:
    """Review round 1: Docker names the container after the first `name`, and
    the hostname and alias checks read another one. One name, or none."""
    chosen = isolating_policy() if policy == "isolating" else ci_policy()
    with pytest.raises(guard.Denied, match="one name"):
        _decide(
            chosen,
            _daemon(),
            "POST",
            "/containers/create?name=coder-alice-x&name=coder-bob-ws1",
            {"Image": "a", **top},
        )


def test_a_long_workspace_name_needs_no_hostname() -> None:
    """A hostname has 64 bytes at most; `coder-<owner>-<workspace>` can have
    71. The template sets none: the guard takes the short id Docker gives."""
    daemon = _daemon()
    name = "coder-" + "o" * 32 + "-" + "w" * 32
    full = _terraform_creates(isolating_policy(), daemon, name)
    assert daemon.networks_of(full) == {_own(full)}
    assert daemon.containers[full]["Config"]["Hostname"] == full[:12]


def _answering_for(daemon: NetDaemon, full: str, how: str) -> None:
    """Make the container answer for coder-bob-ws1, as one made before the
    stack checked names would (the old template's hostname)."""
    record = daemon.containers[full]
    if how == "hostname":
        record["Config"]["Hostname"] = "coder-bob-ws1"
    elif how == "domain":
        record["Config"]["Domainname"] = "example"
    else:
        for endpoint in record["NetworkSettings"]["Networks"].values():
            endpoint[how] = ["coder-bob-ws1"]


@pytest.mark.parametrize("how", ["hostname", "domain", "Aliases", "DNSNames"])
def test_a_container_answering_for_another_name_never_starts(how: str) -> None:
    daemon = _daemon()
    policy = isolating_policy()
    full = _terraform_creates(policy, daemon, "coder-alice-main")
    _answering_for(daemon, full, how)
    for action in ("start", "restart"):
        with pytest.raises(guard.Denied, match="answers for"):
            _decide(policy, daemon, "POST", f"/containers/{full}/{action}")


@pytest.mark.parametrize("how", ["hostname", "domain", "Aliases", "DNSNames"])
def test_the_loop_leaves_a_container_answering_for_another_name(
    how: str, capsys
) -> None:
    """Review round 1: a workspace made before (old template: hostname = its
    workspace name) is not moved next to the API, and no hub joins it."""
    daemon = _daemon()
    policy = isolating_policy()
    legacy = daemon.add_workspace("coder-alice-main", (CODING,))
    _answering_for(daemon, legacy, how)
    isolated = _terraform_creates(policy, daemon, "coder-carol-ws1")
    _answering_for(daemon, isolated, how)
    old_abi = daemon.containers["acme-abi-1"]["Id"]
    daemon.call("DELETE", f"/containers/{old_abi}")
    new_abi = daemon.add_hub("abi")
    policy.reconcile(daemon)
    assert daemon.networks_of(legacy) == {CODING}
    assert not [n for n in daemon.nets if n == _own(legacy)]
    assert _own(isolated) not in daemon.networks_of(new_abi)
    logged = capsys.readouterr().err
    assert "coder-alice-main" in logged and "answers for" in logged
    # Once is enough: the next pass logs nothing new.
    policy.reconcile(daemon)
    assert capsys.readouterr().err == ""


def test_the_loop_moves_a_container_that_answers_for_its_own_names() -> None:
    daemon = _daemon()
    legacy = daemon.add_workspace("coder-alice-main", (CODING,))
    record = daemon.containers[legacy]
    record["Config"]["Hostname"] = legacy[:12]
    record["NetworkSettings"]["Networks"][CODING]["DNSNames"] = [
        "coder-alice-main",
        legacy[:12],
    ]
    isolating_policy().reconcile(daemon)
    assert daemon.networks_of(legacy) == {_own(legacy)}


def test_without_isolation_names_and_networks_stay_as_they_were() -> None:
    """The CI guard: jobs reach their service containers by alias."""
    daemon = _daemon()
    policy = guard.Policy(name="acme-coder", networks=frozenset({CODING}))
    decision = _decide(
        policy,
        daemon,
        "POST",
        "/containers/create?name=coder-alice-ws1",
        {
            "Image": "a",
            "Hostname": "ws1",
            "NetworkingConfig": {"EndpointsConfig": {CODING: {"Aliases": ["cache"]}}},
        },
    )
    full = decision.reply[1]["Id"]
    assert daemon.networks_of(full) == {CODING}
    connect = _decide(
        policy, daemon, "POST", f"/networks/{CODING}/connect", {"Container": full}
    )
    assert connect.reply is None and connect.target == f"/networks/{CODING}/connect"
    assert daemon.created_networks == []


# -- Configuration -----------------------------------------------------------------


def test_the_policy_reads_isolation_from_its_environment() -> None:
    env = {
        "DOCKER_GUARD_NAME": "acme-coder",
        "DOCKER_GUARD_NETWORKS": CODING,
        "DOCKER_GUARD_WORKSPACE_SUBNETS": POOL,
        "DOCKER_GUARD_HUBS": "coder, forgejo,abi",
    }
    policy = guard.Policy.from_env(env)
    assert policy.workspace_subnets == ipaddress.IPv4Network(POOL)
    assert policy.hubs == {"coder", "forgejo", "abi"}
    assert (
        guard.Policy.from_env(
            {k: v for k, v in env.items() if "SUBNETS" not in k and "HUBS" not in k}
        ).workspace_subnets
        is None
    )
    for broken in (
        {"DOCKER_GUARD_HUBS": ""},
        {"DOCKER_GUARD_WORKSPACE_SUBNETS": "10.213.0.1/16"},
        {"DOCKER_GUARD_WORKSPACE_SUBNETS": "not-a-network"},
        {"DOCKER_GUARD_WORKSPACE_SUBNETS": "10.213.0.0/29"},
        {"DOCKER_GUARD_WORKSPACE_SUBNETS": "fd00::/64"},
    ):
        with pytest.raises(SystemExit):
            guard.Policy.from_env({**env, **broken})


def test_an_answer_without_content_carries_no_body() -> None:
    """The guard answers a removal itself: a 204 has no body."""
    ours, theirs = socket.socketpair()
    with ours, theirs:
        guard._send_reply(ours, 204, None)
        ours.shutdown(socket.SHUT_WR)
        answer = theirs.recv(4096)
    head, _, body = answer.partition(b"\r\n\r\n")
    assert head.startswith(b"HTTP/1.1 204")
    assert b"Content-Length" not in head and body == b""
