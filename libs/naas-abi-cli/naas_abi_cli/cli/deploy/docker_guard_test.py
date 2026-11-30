"""The coding stack's Docker API guard (templates/coding/docker/docker-guard).

coderd and the CI runner reach Docker only through it. These tests run the
guard's policy against a fake daemon state, and its proxy against a fake
Docker daemon on a Unix socket; `docker_guard_e2e_test.py` runs a real
workflow through it.
"""

from __future__ import annotations

import hashlib
import importlib.util
import json
import re
import shutil
import socket
import sys
import tempfile
import threading
from pathlib import Path
from typing import Any
from urllib.parse import parse_qsl, quote, unquote

import pytest

GUARD_PATH = (
    Path(__file__).resolve().parent / "templates/coding/docker/docker-guard/guard.py"
)


def _load_guard():
    spec = importlib.util.spec_from_file_location("docker_guard", GUARD_PATH)
    assert spec and spec.loader
    module = importlib.util.module_from_spec(spec)
    sys.modules[spec.name] = module
    # No __pycache__ in the template tree the CLI renders.
    writes, sys.dont_write_bytecode = sys.dont_write_bytecode, True
    try:
        spec.loader.exec_module(module)
    finally:
        sys.dont_write_bytecode = writes
    return module


guard = _load_guard()
LABEL = guard.LABEL
CI_NET = "acme_ci"


class FakeDaemon:
    """What the guard's own inspect and create calls see."""

    def __init__(self) -> None:
        self.containers: dict[str, dict[str, Any]] = {}
        self.volumes: dict[str, dict[str, Any]] = {}
        self.networks = {CI_NET: "n1", "acme_coding": "n2", "acme_abi-network": "n3"}
        self.execs: dict[str, str] = {}
        self.created_volumes: list[dict[str, Any]] = []
        # Image name -> its labels; any other image exists, unlabelled.
        self.image_labels: dict[str, dict[str, str] | None] = {}
        self.missing_images: set[str] = set()
        # Labels the image the daemon resolves at create carries, beyond what
        # the guard inspected (a tag moved, another platform's variant).
        self.labels_at_create: dict[str, str] = {}
        self.created: list[dict[str, Any]] = []
        self.image_swap: dict[str, dict[str, str]] = {}
        self.images_by_id: dict[str, dict[str, str]] = {}
        self.inspect_fails = False
        self.removed: list[str] = []
        # Volume name -> labels of a volume another guard makes between this
        # guard's inspect and its create (Docker answers 201 with it).
        self.volume_race: dict[str, dict[str, str]] = {}

    def add_container(
        self,
        name: str,
        owner: str | None,
        networks: tuple[str, ...] = (CI_NET,),
        mode: str = CI_NET,
    ) -> str:
        full = hashlib.sha256(name.encode()).hexdigest()
        labels = {LABEL: owner} if owner else {"com.docker.compose.service": name}
        self.containers[name] = {
            "Id": full,
            "Config": {"Labels": labels},
            "HostConfig": {"NetworkMode": mode},
            "NetworkSettings": {"Networks": {n: {} for n in networks}},
        }
        self.containers[full] = self.containers[name]
        return full

    def call(self, method: str, path: str, body: Any = None) -> tuple[int, Any]:
        path, _, query = path.partition("?")
        path = re.sub(r"^/v[0-9]+\.[0-9]+/", "/", path)
        parts = [unquote(p) for p in path.strip("/").split("/")]
        if parts == ["_ping"]:
            return 200, "OK"
        if parts == ["containers", "create"] and method == "POST":
            # The daemon merges the image's labels into the container's. It
            # names the container after the first name given, as Docker does.
            name = next(
                (v for k, v in parse_qsl(query) if k == "name"),
                f"anon{len(self.created)}",
            )
            self.created.append(body)
            # It resolves the image again: a tag another job moved since the
            # guard checked it gives another image (image_swap).
            image = body.get("Image")
            image_labels = self.image_swap.get(image, self.image_labels.get(image))
            image_labels = {**(image_labels or {}), **self.labels_at_create}
            image_id = (
                "sha256:"
                + hashlib.sha256(
                    (image + json.dumps(image_labels, sort_keys=True)).encode()
                ).hexdigest()
            )
            self.images_by_id[image_id] = image_labels
            full = self.add_container(name, owner=None)
            self.containers[name]["Image"] = image_id
            self.containers[name]["Config"]["Labels"] = {
                **image_labels,
                **(body.get("Labels") or {}),
            }
            return 201, {"Id": full, "Warnings": []}
        if parts[0] == "containers" and method == "DELETE":
            self.removed.append(parts[1])
            found = self.containers.get(parts[1])
            for key in [k for k, v in self.containers.items() if v is found]:
                del self.containers[key]
            return 204, None
        if parts[0] == "containers" and method == "GET" and self.inspect_fails:
            return 500, {"message": "daemon error"}
        if parts[0] == "containers" and method == "GET":
            found = self.containers.get(parts[1])
            return (200, found) if found else (404, {"message": "no such container"})
        if parts[0] == "volumes" and method == "GET":
            found = self.volumes.get(parts[1])
            return (200, found) if found else (404, {"message": "no such volume"})
        if parts[0] == "images" and method == "GET" and parts[1] in self.images_by_id:
            return 200, {
                "Id": parts[1],
                "Config": {"Labels": self.images_by_id[parts[1]]},
            }
        if parts[0] == "images" and method == "GET":
            name = parts[1]
            if name in self.missing_images:
                return 404, {"message": f"No such image: {name}"}
            digest = hashlib.sha256(name.encode()).hexdigest()
            labels = self.image_labels.get(name)
            return 200, {"Id": f"sha256:{digest}", "Config": {"Labels": labels}}
        if parts == ["volumes", "create"] and body["Name"] in self.volume_race:
            raced = {"Name": body["Name"], "Labels": self.volume_race[body["Name"]]}
            self.volumes[body["Name"]] = raced
            return 201, raced
        if parts == ["volumes", "create"]:
            self.created_volumes.append(body)
            self.volumes[body["Name"]] = {
                "Name": body["Name"],
                "Labels": body["Labels"],
            }
            return 201, self.volumes[body["Name"]]
        if parts[0] == "networks" and method == "GET":
            for name, ident in self.networks.items():
                if parts[1] in (name, ident):
                    return 200, {"Name": name, "Id": ident}
            return 404, {"message": "no such network"}
        if parts[0] == "exec" and method == "GET":
            container = self.execs.get(parts[1])
            return (200, {"ContainerID": container}) if container else (404, None)
        raise AssertionError(f"unexpected call {method} {path}")


def ci_policy():
    return guard.Policy(
        name="ci",
        networks=frozenset({CI_NET}),
        exec_allowed=True,
        build_tag_prefix="act-",
        scratch_volumes=frozenset({"act-toolcache"}),
        reserved_names=frozenset({"forgejo", "act-runner"}),
        volume_scope=re.compile(r"^GITEA-ACTIONS-TASK-[A-Za-z0-9]+-"),
        shared_netns=True,
    )


# act_runner's names: the task's prefix, then the workflow and job; the job's
# volumes are its name and <name>-env; a Docker action's step container has
# another name under the same prefix.
JOB = "GITEA-ACTIONS-TASK-7-WORKFLOW-ci-yml-JOB-build-0f3c"
STEP = "GITEA-ACTIONS-TASK-7-WORKFLOW-ci-yml-JOB-build-STEP-lint-9a1e"
OTHER_JOB = "GITEA-ACTIONS-TASK-8-WORKFLOW-ci-yml-JOB-build-77d2"


def coder_policy():
    return guard.Policy(name="coder", networks=frozenset({"acme_coding"}))


def _request(method: str, target: str, body: Any = None):
    version, path, query = guard.parse_target(target)
    raw = (
        None
        if body is None
        else (body if isinstance(body, bytes) else json.dumps(body).encode())
    )
    return guard.Request(method, path, version, query, raw)


def _decide(policy, daemon, method, target, body=None):
    return policy.decide(_request(method, target, body), daemon)


def _zero_host_config(**overrides: Any) -> dict[str, Any]:
    """A HostConfig as the Docker Go client sends it: every field, zero."""
    host = {
        "Binds": None,
        "ContainerIDFile": "",
        "LogConfig": {"Type": "", "Config": None},
        "NetworkMode": CI_NET,
        "PortBindings": {},
        "RestartPolicy": {"Name": "", "MaximumRetryCount": 0},
        "AutoRemove": False,
        "VolumeDriver": "",
        "VolumesFrom": None,
        "ConsoleSize": [0, 0],
        "CapAdd": None,
        "CapDrop": None,
        "CgroupnsMode": "",
        "Dns": None,
        "DnsOptions": None,
        "DnsSearch": None,
        "ExtraHosts": None,
        "GroupAdd": None,
        "IpcMode": "",
        "Cgroup": "",
        "Links": None,
        "OomScoreAdj": 0,
        "PidMode": "",
        "Privileged": False,
        "PublishAllPorts": False,
        "ReadonlyRootfs": False,
        "SecurityOpt": None,
        "UTSMode": "",
        "UsernsMode": "",
        "ShmSize": 0,
        "Isolation": "",
        "CpuShares": 0,
        "Memory": 0,
        "NanoCpus": 0,
        "CgroupParent": "",
        "BlkioWeight": 0,
        "BlkioWeightDevice": None,
        "BlkioDeviceReadBps": None,
        "CpuPeriod": 0,
        "CpuQuota": 0,
        "CpuRealtimePeriod": 0,
        "CpuRealtimeRuntime": 0,
        "CpusetCpus": "",
        "CpusetMems": "",
        "Devices": None,
        "DeviceCgroupRules": None,
        "DeviceRequests": None,
        "MemoryReservation": 0,
        "MemorySwap": 0,
        "MemorySwappiness": None,
        "OomKillDisable": None,
        "PidsLimit": None,
        "Ulimits": None,
        "Mounts": [
            {
                "Type": "volume",
                "Source": "act-toolcache",
                "Target": "/opt/hostedtoolcache",
            },
            {"Type": "volume", "Source": f"{JOB}-env", "Target": "/var/run/act"},
        ],
        "MaskedPaths": None,
        "ReadonlyPaths": None,
        "Init": None,
    }
    host.update(overrides)
    return host


def _create(host: dict[str, Any] | None = None, **top: Any) -> dict[str, Any]:
    return {
        "Image": "node:20-bookworm",
        "Env": ["GITHUB_REPOSITORY=acme/app"],
        "WorkingDir": "/workspace",
        "Tty": False,
        "HostConfig": _zero_host_config() if host is None else host,
        "NetworkingConfig": {"EndpointsConfig": {CI_NET: {"Aliases": ["job"]}}},
        **top,
    }


# -- Container create ----------------------------------------------------------


def test_a_job_container_is_created_labelled_on_its_network() -> None:
    daemon = FakeDaemon()
    decision = _decide(
        ci_policy(), daemon, "POST", f"/v1.47/containers/create?name={JOB}", _create()
    )

    # The guard made it under the name asked, and answers with it.
    assert decision.reply == (201, {"Id": daemon.containers[JOB]["Id"], "Warnings": []})
    sent = json.loads(decision.body)
    assert sent["Labels"] == {LABEL: "ci", "traefik.enable": "false"}
    # The image as named (Terraform reads it back): its labels are checked
    # here, and the container's own (the image's included) again at start.
    assert sent["Image"] == "node:20-bookworm"
    # No raw sockets: no ARP or forged packets on the shared bridge.
    assert sent["HostConfig"]["CapDrop"] == ["NET_RAW"]
    assert sent["HostConfig"]["NetworkMode"] == CI_NET
    assert sent["NetworkingConfig"] == {
        "EndpointsConfig": {CI_NET: {"Aliases": ["job"]}}
    }
    # The shared tool cache becomes the container's own anonymous volume.
    assert sent["HostConfig"]["Mounts"] == [
        {"Type": "volume", "Source": "", "Target": "/opt/hostedtoolcache"},
        {"Type": "volume", "Source": f"{JOB}-env", "Target": "/var/run/act"},
    ]
    # A named volume the job mounts is made by the guard, with its label.
    assert daemon.created_volumes == [{"Name": f"{JOB}-env", "Labels": {LABEL: "ci"}}]
    for field in ("Privileged", "CapAdd", "PidMode", "MaskedPaths", "ReadonlyPaths"):
        assert field not in sent["HostConfig"]


ESCAPES = {
    "privileged": {"Privileged": True},
    "pid=host": {"PidMode": "host"},
    "pid=container": {"PidMode": "container:abi"},
    "cap-add": {"CapAdd": ["SYS_ADMIN"]},
    "cap-add-all": {"CapAdd": ["ALL"]},
    "seccomp": {"SecurityOpt": ["seccomp=unconfined"]},
    "apparmor": {"SecurityOpt": ["apparmor=unconfined"]},
    "label-disable": {"SecurityOpt": ["label=disable"]},
    "device": {"Devices": [{"PathOnHost": "/dev/sda", "PathInContainer": "/dev/sda"}]},
    "gpus": {"DeviceRequests": [{"Count": -1, "Capabilities": [["gpu"]]}]},
    "device-cgroup-rule": {"DeviceCgroupRules": ["a *:* rwm"]},
    "userns=host": {"UsernsMode": "host"},
    "ipc=host": {"IpcMode": "host"},
    "ipc=container": {"IpcMode": "container:abi"},
    "uts=host": {"UTSMode": "host"},
    "cgroupns=host": {"CgroupnsMode": "host"},
    "cgroup-parent": {"CgroupParent": "/"},
    "network=host": {"NetworkMode": "host"},
    "network=container": {"NetworkMode": "container:abi"},
    "network=stack": {"NetworkMode": "acme_abi-network"},
    "bind-root": {"Binds": ["/:/host"]},
    "bind-socket": {"Binds": ["/var/run/docker.sock:/var/run/docker.sock"]},
    "bind-mount": {"Mounts": [{"Type": "bind", "Source": "/", "Target": "/host"}]},
    "volume-driver-bind": {
        "Mounts": [
            {
                "Type": "volume",
                "Source": "x",
                "Target": "/host",
                "VolumeOptions": {
                    "DriverConfig": {
                        "Name": "local",
                        "Options": {"type": "none", "o": "bind", "device": "/"},
                    }
                },
            }
        ]
    },
    "image-mount": {"Mounts": [{"Type": "image", "Source": "alpine", "Target": "/x"}]},
    "volumes-from": {"VolumesFrom": ["abi"]},
    "volume-driver": {"VolumeDriver": "rexray"},
    "publish": {
        "PortBindings": {
            "22/tcp": [{"HostIp": "0.0.0.0", "HostPort": "2222"}]  # nosec B104 - refused
        }
    },
    "publish-all": {"PublishAllPorts": True},
    "sysctl": {"Sysctls": {"net.ipv4.ip_forward": "1"}},
    "unmask-proc": {"MaskedPaths": []},
    "writable-proc": {"ReadonlyPaths": []},
    "runtime": {"Runtime": "sysbox-runc"},
    "log-to-network": {
        "LogConfig": {
            "Type": "syslog",
            "Config": {"syslog-address": "tcp://10.0.0.1:514"},
        }
    },
    "oom-score": {"OomScoreAdj": -1000},
    "links": {"Links": ["abi:abi"]},
    "unknown-field": {"FutureHostOption": "host"},
}


@pytest.mark.parametrize("override", ESCAPES.values(), ids=list(ESCAPES))
def test_a_job_container_keeps_off_the_host(override: dict[str, Any]) -> None:
    daemon = FakeDaemon()
    daemon.volumes["acme_postgres_data"] = {"Name": "acme_postgres_data", "Labels": {}}
    with pytest.raises(guard.Denied):
        _decide(
            ci_policy(),
            daemon,
            "POST",
            f"/containers/create?name={JOB}",
            _create(_zero_host_config(**override)),
        )


def test_a_job_container_keeps_off_the_stack_volumes() -> None:
    daemon = FakeDaemon()
    daemon.volumes["acme_postgres_data"] = {"Name": "acme_postgres_data", "Labels": {}}
    for host in (
        _zero_host_config(Binds=["acme_postgres_data:/data"]),
        _zero_host_config(
            Mounts=[{"Type": "volume", "Source": "acme_postgres_data", "Target": "/d"}]
        ),
    ):
        # CI: not of the job's task; Coder (no task scope): not the guard's.
        with pytest.raises(guard.Denied, match="not of this container's task"):
            _decide(
                ci_policy(),
                daemon,
                "POST",
                f"/containers/create?name={JOB}",
                _create(host),
            )
        workspace = {**_create(host), "NetworkingConfig": None}
        workspace["HostConfig"] = {**host, "NetworkMode": "acme_coding"}
        with pytest.raises(guard.Denied, match="not one of this guard's"):
            _decide(
                coder_policy(), daemon, "POST", "/containers/create?name=ws", workspace
            )


@pytest.mark.parametrize(
    "body",
    [
        # Docker reads field names without case and keeps the last one.
        {
            "Image": "alpine",
            "HostConfig": {"NetworkMode": CI_NET},
            "hostconfig": {"Privileged": True},
        },
        {"Image": "alpine", "HostConfig": {"NetworkMode": CI_NET, "privileged": True}},
        {"Image": "alpine", "HostConfig": {"NetworkMode": CI_NET, "PIDMODE": "host"}},
        # Non-ASCII spellings that fold to a field name.
        {
            "Image": "alpine",
            "HostConfig": {
                "NetworkMode": CI_NET,
                "ſecurityOpt": ["seccomp=unconfined"],
            },
        },
    ],
    ids=[
        "second-hostconfig",
        "lowercase-privileged",
        "uppercase-pidmode",
        "unicode-fold",
    ],
)
def test_a_differently_spelled_field_is_checked_too(body: dict[str, Any]) -> None:
    with pytest.raises(guard.Denied):
        _decide(ci_policy(), FakeDaemon(), "POST", "/containers/create", body)


def test_a_repeated_field_is_refused() -> None:
    raw = (
        b'{"Image":"alpine","HostConfig":{"NetworkMode":"acme_ci","Privileged":false,'
        b'"Privileged":true}}'
    )
    with pytest.raises(guard.Denied, match="twice"):
        _decide(ci_policy(), FakeDaemon(), "POST", "/containers/create", raw)


def test_a_container_runs_on_the_guards_networks_only() -> None:
    daemon = FakeDaemon()
    # Created without a network (the daemon's default bridge), as Terraform's
    # Docker provider does: it disconnects the bridge and connects the
    # workspace network before starting.
    created = _decide(
        coder_policy(), daemon, "POST", "/containers/create", {"Image": "a"}
    )
    assert "NetworkMode" not in json.loads(created.body)["HostConfig"]
    with pytest.raises(guard.Denied):
        _decide(
            coder_policy(),
            daemon,
            "POST",
            "/containers/create",
            {
                "Image": "a",
                "NetworkingConfig": {"EndpointsConfig": {"acme_abi-network": {}}},
            },
        )
    daemon.add_container("ws", owner="coder", networks=("bridge",), mode="bridge")
    with pytest.raises(guard.Denied, match="not only"):
        _decide(coder_policy(), daemon, "POST", "/containers/ws/start")
    _decide(
        coder_policy(),
        daemon,
        "POST",
        "/networks/bridge/disconnect",
        {"Container": "ws"},
    )
    _decide(
        coder_policy(),
        daemon,
        "POST",
        "/networks/acme_coding/connect",
        {"Container": "ws"},
    )
    daemon.add_container("ws", owner="coder", networks=("acme_coding",), mode="bridge")
    _decide(coder_policy(), daemon, "POST", "/containers/ws/start")
    daemon.add_container(
        "ws", owner="coder", networks=("acme_coding", "acme_abi-network")
    )
    for action in ("start", "restart"):
        with pytest.raises(guard.Denied, match="not only"):
            _decide(coder_policy(), daemon, "POST", f"/containers/ws/{action}")
    # A workspace on the coding network, named by its id: kept by name.
    decision = _decide(
        coder_policy(),
        FakeDaemon(),
        "POST",
        "/containers/create",
        {
            "Image": "codercom/enterprise-base:ubuntu",
            "HostConfig": {"NetworkMode": "bridge"},
            "NetworkingConfig": {"EndpointsConfig": {"n2": {}}},
        },
    )
    sent = json.loads(decision.body)
    assert sent["HostConfig"]["NetworkMode"] == "acme_coding"
    assert list(sent["NetworkingConfig"]["EndpointsConfig"]) == ["acme_coding"]


def test_no_job_answers_for_a_service_of_the_stack() -> None:
    """On the CI network, a container named or aliased forgejo would answer
    other jobs' checkouts, their tokens included."""
    for target, body in (
        ("/containers/create?name=forgejo", _create()),
        ("/containers/create?name=/Forgejo", _create()),
        (
            f"/containers/create?name={JOB}",
            _create(
                NetworkingConfig={"EndpointsConfig": {CI_NET: {"Aliases": ["forgejo"]}}}
            ),
        ),
    ):
        with pytest.raises(guard.Denied, match="is the stack's"):
            _decide(ci_policy(), FakeDaemon(), "POST", target, body)
    daemon = FakeDaemon()
    daemon.add_container("job", owner="ci")
    with pytest.raises(guard.Denied, match="is the stack's"):
        _decide(
            ci_policy(),
            daemon,
            "POST",
            f"/networks/{CI_NET}/connect",
            {"Container": "job", "EndpointConfig": {"Aliases": ["act-runner"]}},
        )


@pytest.mark.parametrize(
    "label",
    [
        "traefik.http.routers.x.rule",
        "traefik.enable",
        "com.docker.compose.service",
        "org.naas.abi.docker-guard",
    ],
)
def test_no_job_sets_a_label_the_host_acts_on(label: str) -> None:
    with pytest.raises(guard.Denied, match="label"):
        _decide(
            ci_policy(),
            FakeDaemon(),
            "POST",
            f"/containers/create?name={JOB}",
            _create(Labels={label: "x"}),
        )


def test_traefik_never_routes_to_a_guarded_container() -> None:
    """An image's own labels carry over to its container: the guard turns
    Traefik off for it whatever the image says."""
    decision = _decide(
        coder_policy(),
        FakeDaemon(),
        "POST",
        "/containers/create",
        {"Image": "evil", "Labels": {"coder.owner": "alice"}},
    )
    assert json.loads(decision.body)["Labels"] == {
        "coder.owner": "alice",
        LABEL: "coder",
        "traefik.enable": "false",
    }


# -- What the guard acts on ------------------------------------------------------


@pytest.mark.parametrize(
    ("method", "path"),
    [
        ("GET", "/containers/{c}/json"),
        ("POST", "/containers/{c}/start"),
        ("POST", "/containers/{c}/stop"),
        ("POST", "/containers/{c}/attach?stream=1"),
        ("GET", "/containers/{c}/logs"),
        ("GET", "/containers/{c}/archive?path=/etc"),
        ("PUT", "/containers/{c}/archive?path=/tmp"),
        ("DELETE", "/containers/{c}?force=1"),
        ("POST", "/containers/{c}/exec"),
    ],
)
def test_the_guard_acts_only_on_its_own_containers(method: str, path: str) -> None:
    daemon = FakeDaemon()
    daemon.add_container("abi", owner=None)
    daemon.add_container("other", owner="coder")
    mine = daemon.add_container("job", owner="ci")
    for name in ("abi", "other", "gone"):
        # The daemon's own answer for a missing container: 404, nothing told.
        with pytest.raises(guard.NotFound, match=f"No such container: {name}"):
            _decide(
                ci_policy(),
                daemon,
                method,
                path.format(c=name),
                {} if method == "POST" and "attach" not in path else None,
            )
    decision = _decide(
        ci_policy(),
        daemon,
        method,
        path.format(c="job"),
        {} if method == "POST" and "attach" not in path else None,
    )
    # The daemon acts on the full id the guard checked, not on a name.
    assert f"/containers/{mine}" in decision.target


def test_an_id_that_spells_part_of_the_path_is_replaced_in_place() -> None:
    daemon = FakeDaemon()
    full = daemon.add_container("c", owner="ci")
    decision = _decide(ci_policy(), daemon, "GET", "/containers/c/json")
    assert decision.target == f"/containers/{full}/json"


def test_exec_keeps_to_its_own_containers_unprivileged() -> None:
    daemon = FakeDaemon()
    daemon.add_container("job", owner="ci")
    daemon.add_container("abi", owner=None)
    decision = _decide(
        ci_policy(),
        daemon,
        "POST",
        "/containers/job/exec",
        {"Cmd": ["sh"], "User": "root"},
    )
    assert json.loads(decision.body) == {"Cmd": ["sh"], "User": "root"}
    with pytest.raises(guard.Denied, match="privileged"):
        _decide(
            ci_policy(),
            daemon,
            "POST",
            "/containers/job/exec",
            {"Cmd": ["sh"], "Privileged": True},
        )
    with pytest.raises(guard.Denied, match="privileged"):
        _decide(
            ci_policy(),
            daemon,
            "POST",
            "/containers/job/exec",
            {"Cmd": ["sh"], "privileged": True},
        )
    # coderd never execs, as with the proxy it replaces.
    with pytest.raises(guard.Denied, match="exec is not allowed"):
        _decide(coder_policy(), daemon, "POST", "/containers/job/exec", {"Cmd": ["sh"]})
    # An exec started on another container (a healthcheck of the stack's).
    daemon.execs["e1"] = daemon.containers["abi"]["Id"]
    with pytest.raises(guard.NotFound, match="No such exec instance"):
        _decide(ci_policy(), daemon, "POST", "/exec/e1/start", {"Detach": False})
    daemon.execs["e2"] = daemon.containers["job"]["Id"]
    attached = _decide(
        ci_policy(), daemon, "POST", "/exec/e2/start", {"Detach": False, "Tty": False}
    )
    assert attached.hijack is True
    detached = _decide(ci_policy(), daemon, "POST", "/exec/e2/start", {"Detach": True})
    assert detached.hijack is False


def test_a_container_starts_without_settings() -> None:
    daemon = FakeDaemon()
    daemon.add_container("job", owner="ci")
    with pytest.raises(guard.Denied):
        _decide(
            ci_policy(), daemon, "POST", "/containers/job/start", {"Privileged": True}
        )


def test_lists_show_only_what_the_guard_made() -> None:
    decision = _decide(
        ci_policy(),
        FakeDaemon(),
        "GET",
        '/v1.47/containers/json?all=1&filters={"name":["TASK"]}',
    )
    query = dict(decision.query)
    assert query["all"] == "1"
    assert json.loads(query["filters"]) == {
        "name": {"TASK": True},
        "label": {f"{LABEL}=ci": True},
    }
    volumes = _decide(ci_policy(), FakeDaemon(), "GET", "/volumes")
    assert json.loads(dict(volumes.query)["filters"]) == {
        "label": {f"{LABEL}=ci": True}
    }


def test_volumes_are_local_and_labelled() -> None:
    daemon = FakeDaemon()
    daemon.volumes["acme_coder_data"] = {"Name": "acme_coder_data", "Labels": None}
    decision = _decide(ci_policy(), daemon, "POST", "/volumes/create", {"Name": JOB})
    # The guard makes it and answers with what the daemon made.
    assert daemon.created_volumes == [{"Name": JOB, "Labels": {LABEL: "ci"}}]
    assert decision.reply == (201, {"Name": JOB, "Labels": {LABEL: "ci"}})
    for body in (
        {"Name": "x", "DriverOpts": {"type": "none", "o": "bind", "device": "/"}},
        {"Name": "x", "Driver": "rexray"},
        {"Name": "acme_coder_data"},
    ):
        with pytest.raises(guard.Denied):
            _decide(ci_policy(), daemon, "POST", "/volumes/create", body)
    for method in ("GET", "DELETE"):
        with pytest.raises(guard.NotFound, match="no such volume"):
            _decide(ci_policy(), daemon, method, "/volumes/acme_coder_data")


def test_images_are_pulled_and_builds_keep_their_own_tags() -> None:
    policy = ci_policy()
    daemon = FakeDaemon()
    _decide(policy, daemon, "POST", "/images/create?fromImage=node&tag=20-bookworm")
    with pytest.raises(guard.Denied):
        # An import from a URL the daemon would fetch.
        _decide(
            policy,
            daemon,
            "POST",
            "/images/create?fromSrc=http://10.0.0.1/x&repo=postgres",
        )
    _decide(policy, daemon, "POST", "/build?t=act-acme-lint-dockeraction:latest&rm=1")
    for target in (
        "/build?t=postgres:17-alpine",  # would replace an image the stack runs
        "/build?t=act-x:latest&t=caddy:2-alpine",
        "/build",
        "/build?t=act-x:latest&remote=http://10.0.0.1/ctx.tar",
        "/build?t=act-x:latest&networkmode=host",
        "/build?t=act-x:latest&cgroupparent=/",
        "/build?t=act-x:latest&version=2",
    ):
        with pytest.raises(guard.Denied):
            _decide(policy, daemon, "POST", target)
    with pytest.raises(guard.Denied, match="building images is not allowed"):
        _decide(coder_policy(), daemon, "POST", "/build?t=act-x:latest")
    _decide(policy, daemon, "DELETE", "/images/act-x:latest")
    with pytest.raises(guard.Denied):
        _decide(policy, daemon, "DELETE", "/images/postgres:17-alpine")


@pytest.mark.parametrize(
    ("method", "target"),
    [
        ("GET", "/events"),
        ("POST", "/session"),
        ("GET", "/containers/job/attach/ws"),
        ("POST", "/containers/job/update"),
        ("POST", "/commit?container=job"),
        ("POST", "/images/act-x/tag?repo=postgres"),
        ("POST", "/images/load"),
        ("POST", "/networks/create"),
        ("POST", "/containers/prune"),
        ("GET", "/secrets"),
        ("POST", "/swarm/init"),
        ("GET", "/containers%2fcreate"),
        ("GET", "/containers/../containers/abi/json"),
        ("GET", "//containers/abi/json"),
    ],
)
def test_everything_else_is_refused(method: str, target: str) -> None:
    daemon = FakeDaemon()
    daemon.add_container("job", owner="ci")
    with pytest.raises(guard.Denied):
        _decide(ci_policy(), daemon, method, target)


def test_connecting_keeps_to_the_guards_networks_and_containers() -> None:
    daemon = FakeDaemon()
    daemon.add_container("ws", owner="coder")
    daemon.add_container("abi", owner=None)
    decision = _decide(
        coder_policy(), daemon, "POST", "/networks/n2/connect", {"Container": "ws"}
    )
    assert decision.target == "/networks/acme_coding/connect"
    assert json.loads(decision.body)["Container"] == daemon.containers["ws"]["Id"]
    with pytest.raises(guard.Denied):
        _decide(
            coder_policy(),
            daemon,
            "POST",
            "/networks/acme_abi-network/connect",
            {"Container": "ws"},
        )
    with pytest.raises(guard.Denied):
        _decide(
            coder_policy(),
            daemon,
            "POST",
            "/networks/acme_coding/connect",
            {"Container": "abi"},
        )


def test_the_policy_reads_its_environment() -> None:
    policy = guard.Policy.from_env(
        {
            "DOCKER_GUARD_NAME": "ci",
            "DOCKER_GUARD_NETWORKS": "acme_ci, ",
            "DOCKER_GUARD_EXEC": "1",
            "DOCKER_GUARD_BUILD_TAG_PREFIX": "act-",
            "DOCKER_GUARD_SCRATCH_VOLUMES": "act-toolcache",
            "DOCKER_GUARD_RESERVED_NAMES": "Forgejo,act-runner",
        }
    )
    assert policy.networks == {"acme_ci"}
    assert policy.reserved_names == {"forgejo", "act-runner"}
    assert policy.exec_allowed and policy.build_tag_prefix == "act-"
    assert policy.scratch_volumes == {"act-toolcache"}
    with pytest.raises(SystemExit):
        guard.Policy.from_env({"DOCKER_GUARD_NAME": "ci"})


# -- The proxy, against a fake daemon on a Unix socket -------------------------


class FakeDockerSocket:
    """A Docker daemon that records each request and answers it: JSON for the
    guard's own calls, an echo stream for an exec start."""

    def __init__(self, path: Path, daemon: FakeDaemon):
        self.path = path
        self.daemon = daemon
        self.requests: list[bytes] = []
        # False: an upgrade route answers 400 and keeps the connection, as
        # Docker does when it refuses one before hijacking.
        self.upgrade = True
        self.after_error = b""
        self.done = threading.Event()
        self.server = socket.socket(socket.AF_UNIX, socket.SOCK_STREAM)
        self.server.bind(str(path))
        self.server.listen(16)
        threading.Thread(target=self._serve, daemon=True).start()

    def _serve(self) -> None:
        while True:
            try:
                conn, _ = self.server.accept()
            except OSError:
                return
            threading.Thread(target=self._handle, args=(conn,), daemon=True).start()

    def _handle(self, conn: socket.socket) -> None:
        with conn:
            data = b""
            while b"\r\n\r\n" not in data:
                chunk = conn.recv(65536)
                if not chunk:
                    return
                data += chunk
            head, _, rest = data.partition(b"\r\n\r\n")
            lines = head.decode().split("\r\n")
            method, target, _ = lines[0].split(" ")
            headers = {
                k.lower(): v.strip()
                for k, v in (line.split(":", 1) for line in lines[1:])
            }
            body, extra = rest, b""
            if "content-length" in headers:
                length = int(headers["content-length"])
                while len(body) < length:
                    body += conn.recv(65536)
                body, extra = body[:length], body[length:]
            elif headers.get("transfer-encoding") == "chunked":
                while not body.endswith(b"0\r\n\r\n"):
                    body += conn.recv(65536)
            self.requests.append(head + b"\r\n\r\n" + body)
            hijack = (target.endswith("/start") and "/exec/" in target) or (
                "/attach" in target
            )
            if hijack and not self.upgrade:
                error = b'{"message":"unsupported Content-Type"}'
                conn.sendall(
                    b"HTTP/1.1 400 Bad Request\r\nContent-Type: application/json\r\n"
                    + f"Content-Length: {len(error)}\r\n\r\n".encode()
                    + error
                )
                # Keep-alive: whatever comes next would be the next request.
                self.after_error = extra
                while True:
                    chunk = conn.recv(65536)
                    if not chunk:
                        break
                    self.after_error += chunk
                self.done.set()
                return
            if hijack:
                conn.sendall(
                    b"HTTP/1.1 101 UPGRADED\r\nConnection: Upgrade\r\nUpgrade: tcp\r\n\r\n"
                )
                if extra:
                    conn.sendall(b"echo:" + extra)
                while True:
                    chunk = conn.recv(65536)
                    if not chunk:
                        break
                    conn.sendall(b"echo:" + chunk)
                return
            status, payload = (
                self.daemon.call(
                    method,
                    target,
                    json.loads(body) if body.strip().startswith(b"{") else None,
                )
                if method == "GET"
                or "/volumes/create" in target
                or "/containers/create" in target
                else (200, {"ok": True, "target": target})
            )
            text = json.dumps(payload).encode()
            conn.sendall(
                f"HTTP/1.1 {status} OK\r\nContent-Type: application/json\r\nContent-Length: {len(text)}\r\nConnection: close\r\n\r\n".encode()
                + text
            )

    def close(self) -> None:
        self.server.close()


@pytest.fixture
def proxy():
    # A short directory: a Unix socket path has a length limit.
    short = "/tmp"  # nosec B108 - mkdtemp makes a private directory there
    tmp_path = Path(tempfile.mkdtemp(dir=short if Path(short).is_dir() else None))
    daemon = FakeDaemon()
    daemon.add_container("job", owner="ci")
    daemon.add_container("abi", owner=None)
    docker = FakeDockerSocket(tmp_path / "docker.sock", daemon)
    upstream = guard.Upstream(str(tmp_path / "docker.sock"))
    policy = ci_policy()
    listener = socket.socket()
    listener.bind(("127.0.0.1", 0))
    listener.listen(16)

    def serve() -> None:
        while True:
            try:
                conn, _ = listener.accept()
            except OSError:
                return
            threading.Thread(
                target=guard.serve_connection,
                args=(conn, policy, upstream, lambda *a, **k: None),
                daemon=True,
            ).start()

    threading.Thread(target=serve, daemon=True).start()
    yield listener.getsockname()[1], docker, daemon
    listener.close()
    docker.close()
    shutil.rmtree(tmp_path, ignore_errors=True)


def _exchange(port: int, raw: bytes, then: bytes | None = None) -> bytes:
    with socket.create_connection(("127.0.0.1", port), timeout=5) as conn:
        conn.sendall(raw)
        if then is not None:
            conn.sendall(then)
            conn.shutdown(socket.SHUT_WR)
        data = b""
        while True:
            chunk = conn.recv(65536)
            if not chunk:
                return data
            data += chunk


def _dechunk(data: bytes) -> bytes:
    out = b""
    while True:
        size_line, _, data = data.partition(b"\r\n")
        size = int(size_line, 16)
        if size == 0:
            return out
        out, data = out + data[:size], data[size + 2 :]


def _forwarded(docker: FakeDockerSocket, marker: bytes) -> list[bytes]:
    return [r for r in docker.requests if marker in r.split(b"\r\n", 1)[0]]


def test_a_refused_request_never_reaches_the_daemon(proxy) -> None:
    port, docker, _ = proxy
    body = json.dumps(
        {"Image": "alpine", "HostConfig": {"NetworkMode": CI_NET, "PidMode": "host"}}
    ).encode()
    answer = _exchange(
        port,
        b"POST /v1.47/containers/create HTTP/1.1\r\nHost: docker\r\nContent-Type: application/json\r\n"
        + f"Content-Length: {len(body)}\r\n\r\n".encode()
        + body,
    )
    assert answer.startswith(b"HTTP/1.1 403 Forbidden")
    assert b"docker-guard: HostConfig.PidMode is not allowed" in answer
    assert _forwarded(docker, b"/containers/create") == []


def test_an_allowed_request_is_forwarded_as_checked(proxy) -> None:
    port, docker, daemon = proxy
    body = json.dumps(_create(_zero_host_config(Mounts=None))).encode()
    answer = _exchange(
        port,
        b"POST /v1.47/containers/create?name=j HTTP/1.1\r\nHost: docker\r\nConnection: keep-alive\r\n"
        + f"Content-Length: {len(body)}\r\n\r\n".encode()
        + body,
    )
    # The guard makes the container itself, checks it, and answers.
    assert answer.startswith(b"HTTP/1.1 201")
    assert (
        json.loads(answer.partition(b"\r\n\r\n")[2])["Id"]
        == (daemon.containers["j"]["Id"])
    )
    [sent] = _forwarded(docker, b"/containers/create")
    head, _, sent_body = sent.partition(b"\r\n\r\n")
    assert b"keep-alive" not in head
    assert json.loads(sent_body)["Labels"] == {LABEL: "ci", "traefik.enable": "false"}


def test_a_second_request_on_the_connection_is_never_forwarded(proxy) -> None:
    port, docker, _ = proxy
    smuggled = b"POST /containers/create HTTP/1.1\r\nContent-Length: 2\r\n\r\n{}"
    _exchange(port, b"GET /_ping HTTP/1.1\r\nHost: docker\r\n\r\n" + smuggled)
    assert _forwarded(docker, b"/containers/create") == []
    assert len(_forwarded(docker, b"/_ping")) == 1


@pytest.mark.parametrize(
    "raw",
    [
        b"POST /volumes/create HTTP/1.1\r\nContent-Length: 2\r\nTransfer-Encoding: chunked\r\n\r\n{}",
        b"POST /volumes/create HTTP/1.1\r\nContent-Length: 2\r\nContent-Length: 40\r\n\r\n{}",
        b"POST /volumes/create HTTP/1.1\r\nTransfer-Encoding: gzip, chunked\r\n\r\n",
        b"POST /volumes/create HTTP/1.1\r\nX: a\r\n folded\r\n\r\n",
        b"GET /_ping HTTP/1.1\nHost: docker\n\n",
    ],
    ids=["cl-and-te", "two-cl", "te-not-chunked", "obs-fold", "bare-lf"],
)
def test_an_ambiguous_request_is_refused(proxy, raw: bytes) -> None:
    port, docker, _ = proxy
    answer = _exchange(port, raw)
    assert answer.startswith(b"HTTP/1.1 400") or answer == b""
    assert docker.requests == []


def test_a_streamed_upload_is_forwarded_chunk_by_chunk(proxy) -> None:
    port, docker, daemon = proxy
    tar = b"x" * 70000
    chunked = b"%x\r\n%s\r\n0\r\n\r\n" % (len(tar), tar)
    answer = _exchange(
        port,
        b"PUT /containers/job/archive?path=/tmp HTTP/1.1\r\nHost: docker\r\n"
        b"Content-Type: application/x-tar\r\nTransfer-Encoding: chunked\r\n\r\n"
        + chunked,
    )
    assert answer.startswith(b"HTTP/1.1 200")
    [sent] = _forwarded(docker, b"/archive")
    assert sent.split(b"\r\n", 1)[0] == (
        f"PUT /containers/{daemon.containers['job']['Id']}/archive?path=%2Ftmp HTTP/1.1".encode()
    )
    # Re-chunked on the way, the same bytes.
    assert _dechunk(sent.partition(b"\r\n\r\n")[2]) == tar


def test_an_attached_exec_streams_both_ways(proxy) -> None:
    port, _, daemon = proxy
    daemon.execs["e1"] = daemon.containers["job"]["Id"]
    body = b'{"Detach":false,"Tty":false}'
    answer = _exchange(
        port,
        b"POST /v1.47/exec/e1/start HTTP/1.1\r\nHost: docker\r\nConnection: Upgrade\r\nUpgrade: tcp\r\n"
        + f"Content-Length: {len(body)}\r\n\r\n".encode()
        + body,
        then=b"hello",
    )
    assert answer.startswith(b"HTTP/1.1 101 UPGRADED")
    assert answer.endswith(b"echo:hello")


# -- Review round 1 ---------------------------------------------------------------


@pytest.mark.parametrize(
    "top",
    [
        {"Hostname": "forgejo"},
        {"Hostname": "Forgejo"},
        {"Hostname": "x", "Domainname": "forgejo"},
        {"Hostname": "forgejo", "Domainname": "local"},
    ],
)
def test_no_container_takes_a_reserved_hostname(top: dict[str, str]) -> None:
    """Docker 25+ puts a container's hostname in its DNS names on the network."""
    with pytest.raises(guard.Denied, match="is the stack's"):
        _decide(
            ci_policy(),
            FakeDaemon(),
            "POST",
            f"/containers/create?name={JOB}",
            _create(None, **top),
        )


@pytest.mark.parametrize(
    "label",
    [
        "com.docker.compose.service",
        "com.docker.compose.project",
        "traefik.http.routers.x.rule",
        LABEL,
    ],
)
def test_no_container_runs_an_image_whose_labels_the_host_acts_on(label: str) -> None:
    """An image's labels carry over to its container: a job image labelled
    com.docker.compose.service=coder would be taken for Coder by the bootstrap."""
    daemon = FakeDaemon()
    daemon.image_labels["evil:1"] = {label: "coder"}
    with pytest.raises(guard.Denied, match="image"):
        _decide(
            ci_policy(),
            daemon,
            "POST",
            f"/containers/create?name={JOB}",
            _create(Image="evil:1"),
        )


def test_a_missing_image_answers_as_the_daemon_does() -> None:
    daemon = FakeDaemon()
    daemon.missing_images.add("node:20-bookworm")
    with pytest.raises(guard.NotFound, match="No such image"):
        _decide(
            ci_policy(), daemon, "POST", f"/containers/create?name={JOB}", _create()
        )


def test_a_container_starts_without_a_label_the_host_acts_on() -> None:
    """Whatever image the daemon used (a tag moved after the guard checked
    it), the container carries its labels: they are checked before it runs."""
    daemon = FakeDaemon()
    daemon.add_container("job", owner="ci")
    labels = daemon.containers["job"]["Config"]["Labels"]
    labels["traefik.enable"] = "false"
    _decide(ci_policy(), daemon, "POST", "/containers/job/start")
    for key, value in (
        ("com.docker.compose.service", "coder"),
        ("traefik.http.routers.x.rule", "Host(`nexus.example.com`)"),
        ("traefik.enable", "true"),
    ):
        daemon.add_container("job", owner="ci")
        daemon.containers["job"]["Config"]["Labels"][key] = value
        for action in ("start", "restart"):
            with pytest.raises(guard.Denied, match="label"):
                _decide(ci_policy(), daemon, "POST", f"/containers/job/{action}")


@pytest.mark.parametrize(
    "template",
    ["template", "slides_template"],
)
def test_the_workspace_template_declares_what_the_guard_enforces(
    template: str,
) -> None:
    """Terraform reads the container back: a capability the guard drops that
    the template does not declare would replace the workspace at every build.
    Spelled as Docker reports it (CAP_NET_RAW), or the provider sees a change."""
    repo = Path(__file__).resolve().parents[5]
    text = (repo / f".deploy/docker/coder_prototype/{template}/main.tf").read_text(
        encoding="utf-8"
    )
    block = re.search(
        r'resource "docker_container" "workspace" \{(.*?)\n\}', text, re.DOTALL
    )
    assert block is not None
    assert re.search(
        r'capabilities \{\s*drop\s*=\s*\["CAP_NET_RAW"\]\s*\}', block.group(1)
    )


def test_a_volume_another_guard_made_meanwhile_is_not_mounted() -> None:
    """Docker answers a create of an existing name with that volume (201)."""
    daemon = FakeDaemon()
    daemon.volume_race[f"{JOB}-env"] = {LABEL: "coder"}
    with pytest.raises(guard.Denied, match="not one of this guard's"):
        _decide(
            ci_policy(), daemon, "POST", f"/containers/create?name={JOB}", _create()
        )
    daemon = FakeDaemon()
    daemon.volume_race["shared"] = {LABEL: "coder"}
    with pytest.raises(guard.Denied, match="not one of this guard's"):
        _decide(ci_policy(), daemon, "POST", "/volumes/create", {"Name": "shared"})


def test_a_job_mounts_the_volumes_of_its_own_task_only() -> None:
    """act_runner names a job's volumes after its container; a Docker action's
    step container shares the task prefix. Another task's volumes stay out."""
    daemon = FakeDaemon()
    _decide(ci_policy(), daemon, "POST", f"/containers/create?name={JOB}", _create())
    # The step container of the same task mounts the job's volumes.
    _decide(ci_policy(), daemon, "POST", f"/containers/create?name={STEP}", _create())
    for name, mounts in (
        (OTHER_JOB, [{"Type": "volume", "Source": f"{JOB}-env", "Target": "/x"}]),
        (OTHER_JOB, [{"Type": "volume", "Source": JOB, "Target": "/x"}]),
        # No task prefix: no named volume at all.
        ("svc", [{"Type": "volume", "Source": f"{JOB}-env", "Target": "/x"}]),
    ):
        with pytest.raises(guard.Denied, match="task"):
            _decide(
                ci_policy(),
                daemon,
                "POST",
                f"/containers/create?name={name}",
                _create(_zero_host_config(Mounts=mounts)),
            )
    with pytest.raises(guard.Denied, match="task"):
        _decide(
            ci_policy(),
            daemon,
            "POST",
            f"/containers/create?name={OTHER_JOB}",
            _create(_zero_host_config(Mounts=None, Binds=[f"{JOB}:/x"])),
        )


def test_no_container_keeps_raw_sockets_or_a_chosen_address() -> None:
    sent = json.loads(
        _decide(
            ci_policy(),
            FakeDaemon(),
            "POST",
            f"/containers/create?name={JOB}",
            _create(_zero_host_config(CapDrop=["MKNOD"])),
        ).body
    )
    assert sent["HostConfig"]["CapDrop"] == ["MKNOD", "NET_RAW"]
    # Terraform's provider spells it CAP_NET_RAW: already dropped, kept as is.
    for spelled in ("CAP_NET_RAW", "net_raw", "ALL"):
        sent = json.loads(
            _decide(
                ci_policy(),
                FakeDaemon(),
                "POST",
                f"/containers/create?name={JOB}",
                _create(_zero_host_config(CapDrop=[spelled])),
            ).body
        )
        assert sent["HostConfig"]["CapDrop"] == [spelled]
    for endpoint in (
        {"MacAddress": "02:42:ac:11:00:02"},
        {"IPAMConfig": {"IPv4Address": "172.20.0.2"}},
        {"IPAMConfig": {"IPv6Address": "fd00::2"}},
        {"IPAMConfig": {"LinkLocalIPs": ["169.254.0.9"]}},
        {"IPAddress": "172.20.0.2"},
    ):
        with pytest.raises(guard.Denied, match="address"):
            _decide(
                ci_policy(),
                FakeDaemon(),
                "POST",
                f"/containers/create?name={JOB}",
                _create(NetworkingConfig={"EndpointsConfig": {CI_NET: endpoint}}),
            )
    with pytest.raises(guard.Denied, match="address"):
        _decide(
            ci_policy(),
            FakeDaemon(),
            "POST",
            f"/containers/create?name={JOB}",
            _create(MacAddress="02:42:ac:11:00:02"),
        )
    # Terraform's provider sends the IPAM block empty.
    _decide(
        ci_policy(),
        FakeDaemon(),
        "POST",
        f"/containers/create?name={JOB}",
        _create(
            NetworkingConfig={
                "EndpointsConfig": {
                    CI_NET: {"IPAMConfig": {"IPv4Address": "", "IPv6Address": ""}}
                }
            }
        ),
    )
    daemon = FakeDaemon()
    daemon.add_container("job", owner="ci")
    with pytest.raises(guard.Denied, match="address"):
        _decide(
            ci_policy(),
            daemon,
            "POST",
            f"/networks/{CI_NET}/connect",
            {"Container": "job", "EndpointConfig": {"MacAddress": "02:42:ac:11:00:02"}},
        )


# What act_runner 0.6.1's Docker client (v25.0.15) sends on every ImageBuild.
GO_CLIENT_BUILD_QUERY = (
    "t=act-acme-lint-dockeraction:latest&rm=1&cpusetcpus=&networkmode=&cpusetmems="
    "&cpushares=0&cpuquota=0&cpuperiod=0&memory=0&memswap=0&cgroupparent=&shmsize=0"
    "&dockerfile=Dockerfile&target=&ulimits=null&buildargs=null&labels=null"
    "&cachefrom=null&platform=&version="
)


def test_act_runners_builds_pass() -> None:
    _decide(ci_policy(), FakeDaemon(), "POST", "/v1.44/build?" + GO_CLIENT_BUILD_QUERY)
    _decide(
        ci_policy(),
        FakeDaemon(),
        "POST",
        "/v1.44/build?"
        + GO_CLIENT_BUILD_QUERY
        + "&extrahosts=&securityopt=&outputs=null",
    )


@pytest.mark.parametrize(
    "extra",
    [
        "cgroupparent=/",
        "securityopt=seccomp=unconfined",
        "isolation=hyperv",
        "session=abc",
        'outputs=[{"Type":"local"}]',
        "remote=http://10.0.0.1/x.tar",
    ],
)
def test_a_build_takes_no_host_setting(extra: str) -> None:
    query = GO_CLIENT_BUILD_QUERY.replace("cgroupparent=&", "")
    with pytest.raises(guard.Denied):
        _decide(ci_policy(), FakeDaemon(), "POST", f"/build?{query}&{extra}")


def test_network_inspection_keeps_to_the_guards_networks() -> None:
    _decide(ci_policy(), FakeDaemon(), "GET", f"/networks/{CI_NET}")
    _decide(ci_policy(), FakeDaemon(), "GET", "/networks/n1")
    for network in ("acme_abi-network", "n3", "bridge", "host"):
        with pytest.raises(guard.NotFound):
            _decide(ci_policy(), FakeDaemon(), "GET", f"/networks/{network}")


def test_a_start_takes_no_checkpoint() -> None:
    daemon = FakeDaemon()
    daemon.add_container("job", owner="ci")
    _decide(ci_policy(), daemon, "POST", "/containers/job/start?detachKeys=ctrl-p")
    _decide(ci_policy(), daemon, "POST", "/containers/job/restart?t=5&signal=TERM")
    for query in ("checkpoint=c1", "checkpoint-dir=/var/lib/x"):
        with pytest.raises(guard.Denied, match="start option"):
            _decide(ci_policy(), daemon, "POST", f"/containers/job/start?{query}")


@pytest.mark.parametrize(
    "host",
    [{"Mounts": 5}, {"SecurityOpt": 5}, {"Binds": 5}, {"CapDrop": 5}, {"Mounts": [5]}],
)
def test_a_wrongly_typed_field_is_refused(host: dict[str, Any]) -> None:
    with pytest.raises(guard.Denied):
        _decide(
            ci_policy(),
            FakeDaemon(),
            "POST",
            f"/containers/create?name={JOB}",
            _create(_zero_host_config(**host)),
        )


def test_the_guards_own_calls_time_out(monkeypatch) -> None:
    short = "/tmp"  # nosec B108 - mkdtemp makes a private directory there
    directory = Path(tempfile.mkdtemp(dir=short if Path(short).is_dir() else None))
    silent = socket.socket(socket.AF_UNIX, socket.SOCK_STREAM)
    silent.bind(str(directory / "docker.sock"))
    silent.listen(1)
    monkeypatch.setattr(guard, "CALL_TIMEOUT", 0.5)
    try:
        with pytest.raises(OSError):
            guard.Upstream(str(directory / "docker.sock")).call("GET", "/_ping")
    finally:
        silent.close()
        shutil.rmtree(directory, ignore_errors=True)


@pytest.mark.parametrize("route", ["exec", "attach"])
def test_a_refused_upgrade_lets_no_second_request_through(proxy, route: str) -> None:
    """The daemon answers an upgrade route with an error and keeps the
    connection: what the client sent after it would be read as a new request."""
    port, docker, daemon = proxy
    docker.upgrade = False
    daemon.execs["e1"] = daemon.containers["job"]["Id"]
    smuggled_body = json.dumps(
        {"Image": "alpine", "HostConfig": {"Privileged": True, "PidMode": "host"}}
    ).encode()
    smuggled = (
        b"POST /v1.44/containers/create?name=smuggled HTTP/1.1\r\nHost: docker\r\n"
        b"Content-Type: application/json\r\n"
        + f"Content-Length: {len(smuggled_body)}\r\n\r\n".encode()
        + smuggled_body
    )
    if route == "exec":
        body = b'{"Detach":false,"Tty":false}'
        first = (
            b"POST /v1.44/exec/e1/start HTTP/1.1\r\nHost: docker\r\n"
            b"Content-Type: text/plain\r\n"
            + f"Content-Length: {len(body)}\r\n\r\n".encode()
            + body
        )
    else:
        first = (
            b"POST /v1.44/containers/job/attach?stream=1&stdout=1 HTTP/1.1\r\n"
            b"Host: docker\r\nConnection: Upgrade\r\nUpgrade: tcp\r\n\r\n"
        )
    answer = _exchange(port, first + smuggled)
    assert answer.startswith(b"HTTP/1.1 400")
    assert docker.done.wait(5)
    assert docker.after_error == b""
    assert _forwarded(docker, b"/containers/create") == []


def test_an_exec_start_is_forwarded_as_json(proxy) -> None:
    port, docker, daemon = proxy
    daemon.execs["e1"] = daemon.containers["job"]["Id"]
    body = b'{"Detach":false,"Tty":false}'
    _exchange(
        port,
        b"POST /v1.44/exec/e1/start HTTP/1.1\r\nHost: docker\r\n"
        b"Content-Type: text/plain\r\n"
        + f"Content-Length: {len(body)}\r\n\r\n".encode()
        + body,
        then=b"",
    )
    [sent] = _forwarded(docker, b"/exec/e1/start")
    head = sent.partition(b"\r\n\r\n")[0].lower()
    assert b"content-type: application/json" in head
    assert b"text/plain" not in head


def test_an_attach_takes_no_body(proxy) -> None:
    port, docker, _ = proxy
    answer = _exchange(
        port,
        b"POST /v1.44/containers/job/attach?stream=1 HTTP/1.1\r\nHost: docker\r\n"
        b"Content-Type: application/x-www-form-urlencoded\r\nContent-Length: 3\r\n\r\n%zz",
    )
    assert answer.startswith(b"HTTP/1.1 403")
    assert _forwarded(docker, b"/attach") == []


def test_a_docker_action_shares_its_own_jobs_network_only() -> None:
    """act runs a Docker action's step container in the job container's
    network namespace (NetworkMode container:<job>)."""
    daemon = FakeDaemon()
    job = daemon.add_container(JOB, owner="ci")
    daemon.containers[JOB]["Name"] = f"/{JOB}"
    other = daemon.add_container(OTHER_JOB, owner="ci")
    daemon.containers[OTHER_JOB]["Name"] = f"/{OTHER_JOB}"
    daemon.add_container("abi", owner=None)
    step = _create(_zero_host_config(NetworkMode=f"container:{JOB}"))
    step["NetworkingConfig"] = None
    sent = json.loads(
        _decide(
            ci_policy(), daemon, "POST", f"/containers/create?name={STEP}", step
        ).body
    )
    assert sent["HostConfig"]["NetworkMode"] == f"container:{job}"
    # Another task's job, or a container of the stack: no.
    for target in (OTHER_JOB, other, "abi"):
        step = _create(
            _zero_host_config(NetworkMode=f"container:{target}", Mounts=None)
        )
        step["NetworkingConfig"] = None
        with pytest.raises(guard.Denied):
            _decide(
                ci_policy(), daemon, "POST", f"/containers/create?name={STEP}", step
            )
    # It starts while the job it shares is on the guard's networks only.
    daemon.add_container(STEP, owner="ci", networks=(), mode=f"container:{job}")
    _decide(ci_policy(), daemon, "POST", f"/containers/{STEP}/start")
    daemon.containers[JOB]["NetworkSettings"]["Networks"]["acme_abi-network"] = {}
    with pytest.raises(guard.Denied):
        _decide(ci_policy(), daemon, "POST", f"/containers/{STEP}/start")


# -- Review round 2 ---------------------------------------------------------------


def test_coder_shares_no_workspaces_network_namespace() -> None:
    """A container in another workspace's network namespace reaches its
    loopback, where code-server listens without a sign-in."""
    daemon = FakeDaemon()
    ws = daemon.add_container("coder-bob-ws", owner="coder", networks=("acme_coding",))
    for mode in (f"container:{ws}", "container:coder-bob-ws"):
        with pytest.raises(guard.Denied, match="network"):
            _decide(
                coder_policy(),
                daemon,
                "POST",
                "/containers/create?name=spy",
                {"Image": "alpine", "HostConfig": {"NetworkMode": mode}},
            )
    daemon.add_container("spy", owner="coder", networks=(), mode=f"container:{ws}")
    with pytest.raises(guard.Denied, match="network"):
        _decide(coder_policy(), daemon, "POST", "/containers/spy/start")
    assert (
        guard.Policy.from_env(
            {"DOCKER_GUARD_NAME": "c", "DOCKER_GUARD_NETWORKS": "n"}
        ).shared_netns
        is False
    )
    assert (
        guard.Policy.from_env(
            {
                "DOCKER_GUARD_NAME": "c",
                "DOCKER_GUARD_NETWORKS": "n",
                "DOCKER_GUARD_SHARED_NETNS": "1",
            }
        ).shared_netns
        is True
    )


@pytest.mark.parametrize(
    # traefik.enable from the image is overridden by the guard's "false".
    "label",
    ["com.docker.compose.service", "traefik.http.routers.x.rule", LABEL + ".x"],
)
def test_a_container_made_with_a_label_the_host_acts_on_is_removed(label: str) -> None:
    """The daemon resolves the image again at create (a moved tag, another
    platform's variant): the container it made is checked, and removed when
    its labels carry what Compose or Traefik act on. Compose would adopt and
    start a stopped one."""
    daemon = FakeDaemon()
    daemon.labels_at_create = {label: "coder"}
    with pytest.raises(guard.Denied, match="label"):
        _decide(
            ci_policy(),
            daemon,
            "POST",
            f"/containers/create?name={JOB}&platform=linux/arm64",
            _create(),
        )
    assert daemon.removed and JOB not in daemon.containers


def test_a_created_container_is_answered_as_the_daemon_made_it() -> None:
    daemon = FakeDaemon()
    decision = _decide(
        ci_policy(), daemon, "POST", f"/v1.47/containers/create?name={JOB}", _create()
    )
    assert decision.reply == (201, {"Id": daemon.containers[JOB]["Id"], "Warnings": []})
    assert daemon.removed == []


@pytest.mark.parametrize("version", ["/v1.24", "/v1.27", "/v1.40", "/v0.9"])
def test_an_old_api_version_is_refused(version: str) -> None:
    """Before 1.41 the daemon's answers differ: GET /v1.27/networks lists every
    network with its containers."""
    with pytest.raises(guard.Denied, match="API version"):
        _decide(ci_policy(), FakeDaemon(), "GET", f"{version}/networks")
    _decide(ci_policy(), FakeDaemon(), "GET", "/v1.41/networks")
    _decide(ci_policy(), FakeDaemon(), "GET", "/v1.51/networks")
    _decide(ci_policy(), FakeDaemon(), "GET", "/networks")


def test_a_container_gets_its_own_cgroup_namespace() -> None:
    """Empty, the daemon's default is the host's on cgroup v1 hosts."""
    _decide(
        ci_policy(),
        daemon := FakeDaemon(),
        "POST",
        f"/containers/create?name={JOB}",
        _create(),
    )
    assert daemon.created[-1]["HostConfig"]["CgroupnsMode"] == "private"


def test_no_volume_takes_a_label_the_guard_acts_on() -> None:
    """A job's --mount ...,volume-label=org.naas.abi.docker-guard=coder would
    make a volume the Coder guard takes for its own."""
    mounts = [
        {
            "Type": "volume",
            "Target": "/x",
            "VolumeOptions": {"Labels": {LABEL: "coder"}},
        }
    ]
    with pytest.raises(guard.Denied, match="label"):
        _decide(
            ci_policy(),
            FakeDaemon(),
            "POST",
            f"/containers/create?name={JOB}",
            _create(_zero_host_config(Mounts=mounts)),
        )
    for labels in ({LABEL: "coder"}, {"com.docker.compose.project": "acme"}):
        with pytest.raises(guard.Denied, match="label"):
            _decide(
                ci_policy(),
                FakeDaemon(),
                "POST",
                "/volumes/create",
                {"Name": f"{JOB}-x", "Labels": labels},
            )


def test_a_refused_create_leaves_no_volume_behind() -> None:
    daemon = FakeDaemon()
    for top in (
        {"Labels": {"traefik.enable": "true"}},
        {"NetworkingConfig": {"EndpointsConfig": {CI_NET: {"Aliases": ["forgejo"]}}}},
    ):
        with pytest.raises(guard.Denied):
            _decide(
                ci_policy(),
                daemon,
                "POST",
                f"/containers/create?name={JOB}",
                _create(**top),
            )
    assert daemon.created_volumes == []


def test_deeply_nested_json_is_refused() -> None:
    with pytest.raises(guard.Denied):
        _decide(
            ci_policy(),
            FakeDaemon(),
            "POST",
            f"/containers/create?name={JOB}",
            b"[" * 200_000 + b"]" * 200_000,
        )


# -- Security review --------------------------------------------------------------


def test_another_stacks_guard_owns_nothing_here() -> None:
    """Two stacks on one Docker host: each guard's name is its stack's, and a
    container or volume of the other's answers as missing and is not mounted."""
    acme = guard.Policy(name="acme-coder", networks=frozenset({"acme_coding"}))
    daemon = FakeDaemon()
    daemon.add_container("coder-bob-ws", owner="beta-coder", networks=("beta_coding",))
    daemon.add_container("coder-old-ws", owner="coder", networks=("acme_coding",))
    daemon.volumes["coder-bob-home"] = {
        "Name": "coder-bob-home",
        "Labels": {LABEL: "beta-coder"},
    }
    for ws in ("coder-bob-ws", "coder-old-ws"):
        for method, path in (
            ("GET", f"/containers/{ws}/json"),
            ("GET", f"/containers/{ws}/archive?path=/home/coder"),
            ("PUT", f"/containers/{ws}/archive?path=/home/coder"),
            ("POST", f"/containers/{ws}/stop"),
            ("DELETE", f"/containers/{ws}?force=1"),
        ):
            with pytest.raises(guard.NotFound):
                _decide(acme, daemon, method, path)
    with pytest.raises(guard.NotFound):
        _decide(acme, daemon, "GET", "/volumes/coder-bob-home")
    with pytest.raises(guard.Denied, match="not one of this guard's"):
        _decide(
            acme,
            daemon,
            "POST",
            "/containers/create?name=spy",
            {
                "Image": "alpine",
                "HostConfig": {
                    "NetworkMode": "acme_coding",
                    "Binds": ["coder-bob-home:/loot"],
                },
            },
        )
    listed = _decide(acme, daemon, "GET", "/containers/json?all=1")
    assert json.loads(dict(listed.query)["filters"]) == {
        "label": {f"{LABEL}=acme-coder": True}
    }


ACTION_IMAGE = "act-hello-dockeraction:latest"


def test_a_build_carries_the_guards_name() -> None:
    """act names a Docker action's image after its path only: the same tag in
    every repository and stack. The guard labels what it builds."""
    decision = _decide(
        ci_policy(), FakeDaemon(), "POST", "/v1.44/build?" + GO_CLIENT_BUILD_QUERY
    )
    assert json.loads(dict(decision.query)["labels"]) == {LABEL: "ci"}
    decision = _decide(
        ci_policy(),
        FakeDaemon(),
        "POST",
        "/build?t=act-x:latest&labels=" + quote('{"maintainer": "me"}'),
    )
    assert json.loads(dict(decision.query)["labels"]) == {
        "maintainer": "me",
        LABEL: "ci",
    }
    for labels in ({LABEL: "other-ci"}, {"com.docker.compose.service": "coder"}):
        with pytest.raises(guard.Denied, match="label"):
            _decide(
                ci_policy(),
                FakeDaemon(),
                "POST",
                "/build?t=act-x:latest&labels=" + quote(json.dumps(labels)),
            )


def test_a_docker_action_runs_the_image_this_guard_built() -> None:
    daemon = FakeDaemon()
    daemon.image_labels[ACTION_IMAGE] = {LABEL: "ci"}
    _decide(
        ci_policy(),
        daemon,
        "POST",
        f"/containers/create?name={STEP}",
        _create(Image=ACTION_IMAGE),
    )
    # Not built here (another stack's guard, or pulled): refused up front.
    for labels in ({LABEL: "beta-ci"}, None):
        daemon = FakeDaemon()
        daemon.image_labels[ACTION_IMAGE] = labels
        with pytest.raises(guard.Denied, match="image"):
            _decide(
                ci_policy(),
                daemon,
                "POST",
                f"/containers/create?name={STEP}",
                _create(Image=ACTION_IMAGE),
            )


def test_an_action_image_retagged_meanwhile_is_removed() -> None:
    """Another job re-tags act-<name>-dockeraction between the guard's check
    and the daemon's create: the container runs the image it got, by id, and
    that image must be this guard's."""
    daemon = FakeDaemon()
    daemon.image_labels[ACTION_IMAGE] = {LABEL: "ci"}
    daemon.image_swap[ACTION_IMAGE] = {LABEL: "beta-ci"}
    with pytest.raises(guard.Denied, match="image"):
        _decide(
            ci_policy(),
            daemon,
            "POST",
            f"/containers/create?name={STEP}",
            _create(Image=ACTION_IMAGE),
        )
    assert daemon.removed and STEP not in daemon.containers


def test_a_container_the_guard_cannot_inspect_is_removed() -> None:
    """Fail closed: a container made but not checked is not left behind."""
    daemon = FakeDaemon()
    daemon.inspect_fails = True
    with pytest.raises(guard.Denied):
        _decide(
            ci_policy(), daemon, "POST", f"/containers/create?name={JOB}", _create()
        )
    assert daemon.removed
