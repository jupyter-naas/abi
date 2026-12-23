"""The seccomp profile of the Nexus API's container (#2281): Docker's default profile,
plus what Chromium's user-namespace sandbox needs, and nothing else.

Docker's default profile refuses user namespaces to a process without
``CAP_SYS_ADMIN``, so the Slides render check's Chromium, which runs as the user
``chromium`` (or ``abi``), cannot sandbox itself and runs without its sandbox, logged
(docs/adr/20261223_nexus_slides_render_check.md, D3). The profile has one copy, in the
naas-abi package next to ``slides-chromium``: the root docker-compose.yml points at it,
and the CLI copies it into a project's ``.deploy/docker`` for `abi deploy local` and
`abi deploy dokploy` (libs/naas-abi-cli/naas_abi_cli/cli/slides_chromium_test.py).

To check the base against Docker's own, or to move it to a newer one: fetch
``default.json`` at the version ``UPSTREAM_VERSION`` names (the one Docker Engine
vendors, ``vendor/modules.txt``), and compare ``_digest(json.load(file))`` with
``UPSTREAM_DIGEST``."""

from __future__ import annotations

import hashlib
import json
from pathlib import Path
from typing import Any

import yaml

REPO = Path(__file__).resolve().parents[2]
PROFILE = REPO / "libs/naas-abi/naas_abi/apps/nexus/slides/chromium-seccomp.json"

# github.com/moby/profiles/seccomp at this tag is the profile Docker Engine 29.10.2
# applies by default; its digest, as _digest computes it.
UPSTREAM_VERSION = "seccomp/v0.3.0"
UPSTREAM_URL = (
    "https://github.com/moby/profiles/blob/seccomp/v0.3.0/seccomp/default.json"
)
UPSTREAM_DIGEST = "a894b5730caa168d88da7fffe8ace974ad05fb84547e1766fa879d75d3ac6ba2"
UPSTREAM_RULES = 60

# clone(2) and unshare(2) flags.
CLONE_NEWNS = 0x00020000
CLONE_NEWCGROUP = 0x02000000
CLONE_NEWUTS = 0x04000000
CLONE_NEWIPC = 0x08000000
CLONE_NEWUSER = 0x10000000
CLONE_NEWPID = 0x20000000
CLONE_NEWNET = 0x40000000
CLONE_NEWTIME = 0x00000080
# The namespaces Chromium's sandbox makes (user, PID, network) are left out of the
# masks: a rule allows a call whose flags hold none of these.
OTHER_NAMESPACES = CLONE_NEWNS | CLONE_NEWCGROUP | CLONE_NEWUTS | CLONE_NEWIPC
MARKER = "Nexus Slides (#2281)"


def _digest(profile: dict[str, Any]) -> str:
    canonical = json.dumps(profile, sort_keys=True, separators=(",", ":"))
    return hashlib.sha256(canonical.encode("utf-8")).hexdigest()


def _profile() -> dict[str, Any]:
    return json.loads(PROFILE.read_text(encoding="utf-8"))


def _added(profile: dict[str, Any]) -> list[dict[str, Any]]:
    return [
        rule
        for rule in profile["syscalls"]
        if str(rule.get("comment", "")).startswith(MARKER)
    ]


def _masked(rule: dict[str, Any]) -> tuple[int, int]:
    (arg,) = rule["args"]
    assert arg["op"] == "SCMP_CMP_MASKED_EQ"
    assert arg.get("valueTwo", 0) == 0
    return arg["index"], arg["value"]


def test_the_profile_is_dockers_default_and_the_additions_after_it() -> None:
    profile = _profile()
    added = _added(profile)
    assert profile["syscalls"][-len(added) :] == added
    base = {key: value for key, value in profile.items() if key != "comment"}
    base["syscalls"] = profile["syscalls"][: -len(added)]
    assert len(base["syscalls"]) == UPSTREAM_RULES
    assert _digest(base) == UPSTREAM_DIGEST
    # Where the base comes from, in the file itself.
    assert UPSTREAM_URL in profile["comment"] and "2026-12-23" in profile["comment"]


def test_the_additions_are_clone_and_unshare_for_chromiums_namespaces_only() -> None:
    added = _added(_profile())
    assert [rule["names"] for rule in added] == [["clone"], ["clone"], ["unshare"]]
    for rule in added:
        assert rule["action"] == "SCMP_ACT_ALLOW"
        # With CAP_SYS_ADMIN, Docker's own rules already allow them.
        assert rule["excludes"]["caps"] == ["CAP_SYS_ADMIN"]
        assert len(rule["comment"]) > len(MARKER) + 40, "say why the rule is there"
    clone, clone_s390, unshare = added
    # clone(flags, ...): flags is the first argument, the second on s390.
    assert _masked(clone) == (0, OTHER_NAMESPACES)
    assert clone["excludes"]["arches"] == ["s390", "s390x"]
    assert _masked(clone_s390) == (1, OTHER_NAMESPACES)
    assert clone_s390["includes"]["arches"] == ["s390", "s390x"]
    # unshare(flags) can also ask for a time namespace, which Chromium never does.
    assert _masked(unshare) == (0, OTHER_NAMESPACES | CLONE_NEWTIME)


def test_the_additions_leave_the_mount_uts_ipc_and_cgroup_namespaces_refused() -> None:
    for rule in _added(_profile()):
        _, mask = _masked(rule)
        for flag in (CLONE_NEWNS, CLONE_NEWCGROUP, CLONE_NEWUTS, CLONE_NEWIPC):
            assert mask & flag, (rule["names"], hex(flag))
        for flag in (CLONE_NEWUSER, CLONE_NEWPID, CLONE_NEWNET):
            assert not mask & flag, (rule["names"], hex(flag))


def test_nothing_else_is_opened() -> None:
    """clone3 keeps Docker's ENOSYS (seccomp cannot read its flags, and glibc falls
    back to clone), setns and mount stay CAP_SYS_ADMIN's."""
    profile = _profile()
    names = {name for rule in _added(profile) for name in rule["names"]}
    assert names == {"clone", "unshare"}
    clone3 = [r for r in profile["syscalls"] if r["names"] == ["clone3"]]
    assert clone3 == [
        {
            "names": ["clone3"],
            "action": "SCMP_ACT_ERRNO",
            "errnoRet": 38,
            "excludes": {"caps": ["CAP_SYS_ADMIN"]},
        }
    ]


def test_the_root_stack_runs_the_api_with_the_profile() -> None:
    """`abi stack start`'s abi service (the Nexus API) points at the package's copy;
    a relative path is read from the compose file's folder."""
    compose = yaml.safe_load((REPO / "docker-compose.yml").read_text(encoding="utf-8"))
    options = compose["services"]["abi"]["security_opt"]
    assert options == [f"seccomp=./{PROFILE.relative_to(REPO)}"]
