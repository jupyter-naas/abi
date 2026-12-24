"""The seccomp profile of the Nexus API's container (#2281): Docker's default profile,
plus what Chromium's user-namespace sandbox needs, and nothing else
(docs/adr/20261223_nexus_slides_render_check.md, D9).

It has one copy, among the files `abi deploy local` and `abi deploy dokploy` ship to a
project's ``.deploy/docker`` (their tests check the copies); the root
docker-compose.yml points at it.

To check the base against Docker's own, or to move it to a newer one: fetch
``default.json`` at ``UPSTREAM_URL`` (the version Docker Engine vendors,
``vendor/modules.txt``) and compare ``_digest(json.load(file))`` with
``UPSTREAM_DIGEST``."""

from __future__ import annotations

import hashlib
import json
from pathlib import Path
from typing import Any

import yaml

REPO = Path(__file__).resolve().parents[2]
PROFILE = (
    REPO
    / "libs/naas-abi-cli/naas_abi_cli/cli/deploy/templates/local/docker"
    / "chromium-seccomp.json"
)

# github.com/moby/profiles/seccomp at this tag is the profile Docker Engine 29.10.2
# applies by default; its digest, as _digest computes it.
UPSTREAM_VERSION = "seccomp/v0.3.0"
UPSTREAM_URL = (
    f"https://github.com/moby/profiles/blob/{UPSTREAM_VERSION}/seccomp/default.json"
)
UPSTREAM_DIGEST = "a894b5730caa168d88da7fffe8ace974ad05fb84547e1766fa879d75d3ac6ba2"

# The clone(2) and unshare(2) flags of the namespaces Chromium's sandbox does not
# make: a rule allows a call whose flags hold none of these. User, PID and network
# namespaces are left out of the masks.
OTHER_NAMESPACES = (
    0x00020000 | 0x02000000 | 0x04000000 | 0x08000000
)  # NS CGROUP UTS IPC
CLONE_NEWTIME = 0x00000080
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
    assert _digest(base) == UPSTREAM_DIGEST
    # Where the base comes from, in the file itself.
    assert UPSTREAM_URL in profile["comment"] and "2026-12-23" in profile["comment"]


def test_the_additions_are_what_chromiums_namespace_sandbox_needs_only() -> None:
    """clone and unshare for its namespaces, chroot where the container dropped
    CAP_SYS_CHROOT. Nothing else: clone3 keeps Docker's ENOSYS (pinned by the digest),
    setns and mount stay CAP_SYS_ADMIN's."""
    added = _added(_profile())
    names = [rule["names"] for rule in added]
    assert names == [["clone"], ["clone"], ["unshare"], ["chroot"]]
    for rule in added:
        assert rule["action"] == "SCMP_ACT_ALLOW"
        assert len(rule["comment"]) > len(MARKER) + 40, "say why the rule is there"
    clone, clone_s390, unshare, chroot = added
    for rule in (clone, clone_s390, unshare):
        # With CAP_SYS_ADMIN, Docker's own rules already allow them.
        assert rule["excludes"]["caps"] == ["CAP_SYS_ADMIN"]
    # clone(flags, ...): flags is the first argument, the second on s390.
    assert _masked(clone) == (0, OTHER_NAMESPACES)
    assert clone["excludes"]["arches"] == ["s390", "s390x"]
    assert _masked(clone_s390) == (1, OTHER_NAMESPACES)
    assert clone_s390["includes"]["arches"] == ["s390", "s390x"]
    # unshare(flags) can also ask for a time namespace, which Chromium never does.
    assert _masked(unshare) == (0, OTHER_NAMESPACES | CLONE_NEWTIME)
    # With CAP_SYS_CHROOT in the container's set, Docker's own rule allows it.
    assert chroot == {
        "names": ["chroot"],
        "action": "SCMP_ACT_ALLOW",
        "comment": chroot["comment"],
        "excludes": {"caps": ["CAP_SYS_CHROOT"]},
    }


def test_the_root_stack_runs_the_api_with_the_profile() -> None:
    """`abi stack start`'s abi service (the Nexus API) points at the one copy; a
    relative path is read from the compose file's folder."""
    compose = yaml.safe_load((REPO / "docker-compose.yml").read_text(encoding="utf-8"))
    options = compose["services"]["abi"]["security_opt"]
    assert options == [f"seccomp=./{PROFILE.relative_to(REPO)}"]
