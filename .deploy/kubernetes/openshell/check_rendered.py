"""Check OpenShell's rendered chart for the settings that ABI depends on.

Reads the output of `helm template` (a file, or standard input) and fails with
one line for each problem:

- OPENSHELL_TELEMETRY_ENABLED is not "false" on the gateway, or on a
  supervisor that the chart renders (the gateway gives its own value to the
  supervisors that it starts);
- an image (of a container, or named in the gateway's TOML) has no digest;
- the gateway's TOML has no default runtime class, no `workspace_mode =
  "managed"`, no OIDC with `roles_claim = "groups"`, an audience equal to the
  issuer and both roles, no mTLS operator mode, or no client CA;
- the NetworkPolicy of the sandboxes is off.

Usage: python check_rendered.py rendered.yaml   (or: helm template ... | python check_rendered.py)
Needs PyYAML. See README.md, "CI check".
"""

from __future__ import annotations

import re
import sys
import tomllib
from collections.abc import Iterator
from typing import Any

import yaml

DIGEST = re.compile(r"@sha256:[0-9a-f]{64}$")
GATEWAY_CONTAINER = "openshell-gateway"
TELEMETRY = "OPENSHELL_TELEMETRY_ENABLED"


def _pod_specs(doc: dict[str, Any]) -> Iterator[dict[str, Any]]:
    spec = doc.get("spec") or {}
    if doc.get("kind") == "Pod":
        yield spec
    template = (spec.get("template") or {}).get("spec")
    if template:
        yield template
    job = ((spec.get("jobTemplate") or {}).get("spec") or {}).get("template", {})
    if job.get("spec"):
        yield job["spec"]


def _containers(doc: dict[str, Any]) -> Iterator[dict[str, Any]]:
    for pod in _pod_specs(doc):
        for key in ("initContainers", "containers"):
            yield from pod.get(key) or ()


def _env(container: dict[str, Any], name: str) -> str | None:
    for item in container.get("env") or ():
        if item.get("name") == name:
            return str(item.get("value"))
    return None


def _image_keys(table: Any, path: str = "") -> Iterator[tuple[str, str]]:
    """Each TOML key that names an image (``*image``), with its value."""
    if isinstance(table, dict):
        for key, value in table.items():
            here = f"{path}.{key}" if path else key
            if isinstance(value, str) and key.endswith("image"):
                yield here, value
            else:
                yield from _image_keys(value, here)


def check(docs: list[dict[str, Any]]) -> list[str]:
    problems: list[str] = []
    gateways = 0
    configs: list[dict[str, Any]] = []
    for doc in docs:
        kind = doc.get("kind", "?")
        name = (doc.get("metadata") or {}).get("name", "?")
        where = f"{kind}/{name}"
        for container in _containers(doc):
            image = str(container.get("image", ""))
            if not DIGEST.search(image):
                problems.append(
                    f"{where} container {container.get('name')}: image {image!r} has no digest"
                )
            telemetry = _env(container, TELEMETRY)
            is_gateway = container.get("name") == GATEWAY_CONTAINER and kind in (
                "StatefulSet",
                "Deployment",
            )
            is_supervisor = "/supervisor" in image
            if is_gateway:
                gateways += 1
            if (is_gateway or is_supervisor) and telemetry != "false":
                problems.append(
                    f"{where} container {container.get('name')}: {TELEMETRY} is "
                    f"{telemetry!r}, not 'false'"
                )
            elif telemetry is not None and telemetry != "false":
                problems.append(
                    f"{where} container {container.get('name')}: {TELEMETRY} is {telemetry!r}"
                )
        if kind == "ConfigMap" and "gateway.toml" in (doc.get("data") or {}):
            configs.append(tomllib.loads(doc["data"]["gateway.toml"]))
    if gateways == 0:
        problems.append(
            f"no gateway workload (container {GATEWAY_CONTAINER}) in the render"
        )
    if len(configs) != 1:
        problems.append(f"expected one gateway.toml ConfigMap, found {len(configs)}")
        return problems
    problems.extend(check_config(configs[0]))
    return problems


def check_config(config: dict[str, Any]) -> list[str]:
    problems: list[str] = []
    openshell = config.get("openshell") or {}
    gateway = openshell.get("gateway") or {}
    kubernetes = (openshell.get("drivers") or {}).get("kubernetes") or {}

    for key, value in _image_keys(config):
        if not DIGEST.search(value):
            problems.append(f"gateway.toml {key} = {value!r} has no digest")
    for key in ("sandbox_runtime_image", "supervisor_image", "default_image"):
        if key not in kubernetes:
            problems.append(f"gateway.toml [openshell.drivers.kubernetes] has no {key}")

    if gateway.get("compute_driver") != "kubernetes":
        problems.append("gateway.toml compute_driver is not 'kubernetes'")
    if not kubernetes.get("default_runtime_class_name"):
        problems.append(
            "gateway.toml has no default_runtime_class_name (the Kata runtime class)"
        )
    if kubernetes.get("workspace_mode") != "managed":
        problems.append(
            f"gateway.toml workspace_mode is {kubernetes.get('workspace_mode')!r}, not 'managed'"
        )
    if not (kubernetes.get("managed_ssh_ingress") or {}).get("enabled"):
        problems.append("the sandboxes' NetworkPolicy is off (managed_ssh_ingress)")

    oidc = gateway.get("oidc") or {}
    if not oidc.get("issuer"):
        problems.append("gateway.toml has no OIDC issuer")
    elif oidc.get("audience") != oidc.get("issuer"):
        problems.append(
            "gateway.toml OIDC audience is not the issuer (ABI's tokens carry the issuer)"
        )
    if oidc.get("roles_claim") != "groups":
        problems.append(
            f"gateway.toml OIDC roles_claim is {oidc.get('roles_claim')!r}, not 'groups'"
        )
    if not oidc.get("admin_role") or not oidc.get("user_role"):
        problems.append(
            "gateway.toml OIDC needs admin_role (break-glass group) and user_role"
        )
    if oidc.get("dangerously_allow_insecure_http"):
        problems.append("gateway.toml OIDC allows plain HTTP")

    if not (gateway.get("mtls_auth") or {}).get("operator_enabled"):
        problems.append(
            "gateway.toml [openshell.gateway.mtls_auth] operator_enabled is not true"
        )
    tls = gateway.get("tls") or {}
    if gateway.get("disable_tls") or not tls.get("client_ca_path"):
        problems.append(
            "gateway.toml has no TLS with a client CA (the operator needs mTLS)"
        )
    return problems


def main(argv: list[str]) -> int:
    text = open(argv[1], encoding="utf-8").read() if len(argv) > 1 else sys.stdin.read()
    docs = [d for d in yaml.safe_load_all(text) if isinstance(d, dict)]
    problems = check(docs)
    for problem in problems:
        print(f"FAIL: {problem}")
    if problems:
        return 1
    print(f"OK: {len(docs)} rendered objects hold ABI's OpenShell settings")
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv))
