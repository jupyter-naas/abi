"""Single sign-on to the gateway through ABI's identity provider.

Gets three tokens from the IdP test server (idp_test_server.py), over its
https issuer:

- a person in the break-glass group, by the code flow with PKCE and the scope
  ``groups`` (the sign-in code is read from the server's mail folder);
- a person in no group, by the same flow;
- a client-credentials token (no ``groups``; its ``aud`` is the issuer, as for
  every ABI token).

Then calls the gateway with each token as a bearer (TLS, no client
certificate): ``GetCurrentUser``, ``ListWorkspaces`` and ``ListSandboxes`` of
all workspaces. The person in the group must be ``oidc`` with their ABI user
id as the subject and the admin role, and may list. The two others are
authenticated with no role, and each list is refused (PERMISSION_DENIED). It prints claims and answers, never a
token or a secret, and exits 1 when a check fails.

Run it with ABI's environment: ``.venv/bin/python live/sso_check.py ...``.
"""

from __future__ import annotations

import argparse
import base64
import hashlib
import json
import re
import secrets
import socket
import sys
import time
from pathlib import Path
from typing import Any
from urllib.parse import parse_qs, urlencode, urlsplit

import grpc
import httpx
from openshell._proto import datamodel_pb2 as d
from openshell._proto import openshell_pb2 as pb
from openshell._proto import openshell_pb2_grpc as pb_grpc


def _resolve(name: str, address: str) -> None:
    """Resolve ``name`` to ``address`` in this process (the test host name)."""
    real = socket.getaddrinfo

    def getaddrinfo(host: Any, *args: Any, **kwargs: Any) -> Any:
        return real(address if host == name else host, *args, **kwargs)

    socket.getaddrinfo = getaddrinfo  # type: ignore[assignment]


def _claims(token: str) -> dict[str, Any]:
    payload = token.split(".")[1]
    return json.loads(base64.urlsafe_b64decode(payload + "=" * (-len(payload) % 4)))


def _person_token(
    http: httpx.Client, people: dict[str, Any], who: str, mail: Path
) -> str:
    issuer = people["issuer"]
    email = people[who]["email"]
    verifier = secrets.token_urlsafe(48)
    challenge = (
        base64.urlsafe_b64encode(hashlib.sha256(verifier.encode()).digest())
        .rstrip(b"=")
        .decode()
    )
    params = {
        "response_type": "code",
        "client_id": people["cli_client"],
        "redirect_uri": people["redirect_uri"],
        "scope": "openid email profile groups",
        "state": secrets.token_urlsafe(12),
        "nonce": secrets.token_urlsafe(12),
        "code_challenge": challenge,
        "code_challenge_method": "S256",
    }
    page = http.get(f"{issuer}/authorize?{urlencode(params)}")
    page.raise_for_status()
    csrf = re.search(r'name="csrf" value="([^"]+)"', page.text)
    assert csrf, "no sign-in form"
    code_file = mail / f"{email}.code"
    code_file.unlink(missing_ok=True)
    sent = http.post(
        f"{issuer}/login/email", data={"csrf": csrf.group(1), "email": email}
    )
    sent.raise_for_status()
    for _ in range(50):
        if code_file.exists():
            break
        time.sleep(0.1)
    code = code_file.read_text().strip()
    done = http.post(
        f"{issuer}/login/code",
        data={"csrf": csrf.group(1), "email": email, "code": code},
    )
    assert done.status_code == 302, f"sign-in answered {done.status_code}"
    query = parse_qs(urlsplit(done.headers["location"]).query)
    answer = http.post(
        f"{issuer}/token",
        data={
            "grant_type": "authorization_code",
            "code": query["code"][0],
            "redirect_uri": people["redirect_uri"],
            "client_id": people["cli_client"],
            "code_verifier": verifier,
        },
    )
    answer.raise_for_status()
    return str(answer.json()["access_token"])


def _robot_token(http: httpx.Client, people: dict[str, Any], secret: str) -> str:
    answer = http.post(
        f"{people['issuer']}/token",
        data={"grant_type": "client_credentials"},
        auth=(people["robot_client"], secret),
    )
    answer.raise_for_status()
    return str(answer.json()["access_token"])


def _call(stub: Any, token: str) -> dict[str, str]:
    """``GetCurrentUser`` (any valid token), ``ListWorkspaces`` (the user or
    admin role) and ``ListSandboxes`` of all workspaces (a platform admin) with
    ``token``: each answer, or the gRPC code it was refused with."""
    metadata = (("authorization", f"Bearer {token}"),)
    every = d.WorkspaceSelector(all_workspaces=d.AllWorkspaces())
    results: dict[str, str] = {}
    for method, request in (
        ("GetCurrentUser", pb.GetCurrentUserRequest()),
        ("ListWorkspaces", pb.ListWorkspacesRequest(page_size=10)),
        ("ListSandboxes", pb.ListSandboxesRequest(workspace_scope=every)),
    ):
        try:
            answer = getattr(stub, method)(request, metadata=metadata, timeout=15)
            if method == "GetCurrentUser":
                results[method] = (
                    f"subject={answer.subject} provider={answer.identity_provider} "
                    f"roles={list(answer.roles)}"
                )
            elif method == "ListWorkspaces":
                results[method] = f"{len(answer.workspaces)} workspaces"
            else:
                results[method] = f"{len(answer.sandboxes)} sandboxes"
        except grpc.RpcError as exc:
            results[method] = f"refused {exc.code().name}: {str(exc.details())[:120]}"
    return results


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("--idp-out", required=True, help="the IdP test server's --out")
    parser.add_argument(
        "--idp-ca", required=True, help="the CA of the IdP's certificate"
    )
    parser.add_argument("--resolve", help="NAME=ADDRESS for the IdP's host name")
    parser.add_argument("--gateway", required=True, help="host:port")
    parser.add_argument("--gateway-ca", required=True, help="the gateway's CA (PEM)")
    parser.add_argument("--server-name", help="the name in the gateway's certificate")
    args = parser.parse_args()
    if args.resolve:
        _resolve(*args.resolve.split("=", 1))
    out = Path(args.idp_out)
    people = json.loads((out / "people.json").read_text())

    def browser() -> httpx.Client:
        # One client per person: the IdP's session cookie is per browser.
        return httpx.Client(verify=args.idp_ca, follow_redirects=False, timeout=15)

    tokens = {}
    for who in ("admin", "plain"):
        with browser() as http:
            tokens[who] = _person_token(http, people, who, out / "mail")
    with browser() as http:
        tokens["robot"] = _robot_token(
            http, people, (out / "client.secret").read_text().strip()
        )

    options = (
        [("grpc.ssl_target_name_override", args.server_name)]
        if args.server_name
        else []
    )
    channel = grpc.secure_channel(
        args.gateway,
        grpc.ssl_channel_credentials(
            root_certificates=Path(args.gateway_ca).read_bytes()
        ),
        options=options,
    )
    stub = pb_grpc.OpenShellStub(channel)
    failures = []
    for who, token in tokens.items():
        claims = _claims(token)
        print(
            f"[sso] {who}: token iss={claims.get('iss')} aud={claims.get('aud')} "
            f"sub={claims.get('sub')} groups={claims.get('groups')} typ-lifetime={claims['exp'] - claims['iat']}s"
        )
        results = _call(stub, token)
        for method, result in results.items():
            print(f"[sso] {who}: {method} -> {result}")
        whoami = results["GetCurrentUser"]
        refused = [
            m
            for m in ("ListWorkspaces", "ListSandboxes")
            if results[m].startswith("refused PERMISSION_DENIED")
        ]
        if who == "admin":
            expected = (
                f"subject={people['admin']['id']} provider=oidc",
                f"roles=['{people['admin_group']}']",
            )
            if not all(part in whoami for part in expected) or refused:
                failures.append(
                    "the person in the break-glass group is not the gateway's admin"
                )
        elif "roles=[]" not in whoami or len(refused) != 2:
            failures.append(f"{who} was not refused")
    channel.close()
    for failure in failures:
        print(f"[sso] FAIL: {failure}")
    if not failures:
        print(
            "[sso] OK: break-glass member is admin; a person in no group and a client-credentials token are refused"
        )
    return 1 if failures else 0


if __name__ == "__main__":
    sys.exit(main())
