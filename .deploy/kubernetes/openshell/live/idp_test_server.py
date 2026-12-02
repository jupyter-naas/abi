"""ABI's identity provider over HTTPS, for the gateway's single sign-on test.

It runs the provider of ``libs/naas-abi-idp`` (its web app, OIDC server and
signing keys) with the in-memory stores of its own tests, at an https issuer
that the cluster resolves (``https://<host>:<port>/idp``). Nexus serves the
same app at ``/idp`` in an install; the gateway reads only the discovery
document, the JWKS and the tokens, which are the same.

It makes, at start:

- two people: ``admin.person@example.com``, in the break-glass group, and
  ``plain.person@example.com``, in no group;
- the groups named by --admin-group (with the first person) and --user-group
  (empty);
- a public client ``openshell-cli`` (code flow with PKCE) for --redirect-uri;
- a confidential client for the client-credentials grant.

It writes into --out (mode 0600): ``people.json`` (the user ids and the client
ids, no secret), ``client.secret`` (the confidential client's secret) and
``mail/<address>.code`` (the newest sign-in code mailed to an address: a
stand-in for a mailbox). It never prints a secret. Stop it with SIGTERM.

Run it with ABI's environment: ``.venv/bin/python live/idp_test_server.py ...``.
"""

from __future__ import annotations

import argparse
import json
import os
import re
import signal
import threading
from pathlib import Path

import uvicorn
from naas_abi_idp.adapters.memory import MemoryDocumentStore, MemorySecretStore
from naas_abi_idp.configuration import ClientConfiguration, IdPConfiguration
from naas_abi_idp.ports import Mail, Mailer
from naas_abi_idp.service import IdPService
from naas_abi_idp.web import IdPWeb
from starlette.applications import Starlette
from starlette.routing import Mount

ADMIN_PERSON = "admin.person@example.com"
PLAIN_PERSON = "plain.person@example.com"
CLI_CLIENT = "openshell-cli"


def _write(path: Path, text: str) -> None:
    path.parent.mkdir(mode=0o700, parents=True, exist_ok=True)
    fd = os.open(path, os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600)
    with os.fdopen(fd, "w") as file:
        file.write(text)


class FileMailer(Mailer):
    """Writes the code of each sign-in mail to ``<out>/mail/<address>.code``."""

    def __init__(self, out: Path) -> None:
        self.out = out

    def send(self, mail: Mail) -> None:
        found = re.search(r"\b(\d{4,10})\b", mail.text)
        if found:
            _write(self.out / "mail" / f"{mail.to}.code", found.group(1))


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("--issuer", required=True, help="https://<host>:<port>/idp")
    parser.add_argument("--bind", required=True, help="the address to listen on")
    parser.add_argument("--port", type=int, required=True)
    parser.add_argument("--cert", required=True, help="the server certificate (PEM)")
    parser.add_argument("--key", required=True, help="its key (PEM)")
    parser.add_argument("--redirect-uri", required=True)
    parser.add_argument("--admin-group", default="sandbox-gateway-admins")
    parser.add_argument("--user-group", default="sandbox-gateway-users")
    parser.add_argument("--out", required=True)
    args = parser.parse_args()
    out = Path(args.out)
    out.mkdir(mode=0o700, parents=True, exist_ok=True)

    config = IdPConfiguration(
        issuer=args.issuer,
        clients=[
            ClientConfiguration(
                client_id=CLI_CLIENT,
                redirect_uris=[args.redirect_uri],
                name="OpenShell CLI (test)",
            )
        ],
        background_mail=False,
    )
    service = IdPService(
        MemoryDocumentStore(), MemorySecretStore(), FileMailer(out), config
    )
    service.seed_clients(config.clients)
    service.keys.active()
    admins = service.create_group(args.admin_group, "break-glass (test)")
    service.create_group(args.user_group, "nobody (test)")
    admin = service.create_user(ADMIN_PERSON, name="Admin Person")
    service.add_member(admins.id, admin.id)
    plain = service.create_user(PLAIN_PERSON, name="Plain Person")
    robot, secret = service.create_client(
        "ci robot (test)", grant_types=("client_credentials",)
    )
    assert secret
    _write(out / "client.secret", secret)
    _write(
        out / "people.json",
        json.dumps(
            {
                "issuer": args.issuer,
                "cli_client": CLI_CLIENT,
                "redirect_uri": args.redirect_uri,
                "robot_client": robot.client_id,
                "admin": {"email": ADMIN_PERSON, "id": admin.id},
                "plain": {"email": PLAIN_PERSON, "id": plain.id},
                "admin_group": args.admin_group,
                "user_group": args.user_group,
            },
            indent=2,
        ),
    )

    app = Starlette(routes=[Mount("/idp", app=IdPWeb(service).app())])
    server = uvicorn.Server(
        uvicorn.Config(
            app,
            host=args.bind,
            port=args.port,
            ssl_certfile=args.cert,
            ssl_keyfile=args.key,
            log_level="warning",
            access_log=False,
        )
    )
    signal.signal(signal.SIGTERM, lambda *_: setattr(server, "should_exit", True))
    threading.current_thread().name = "idp-test-server"
    print(f"identity provider at {args.issuer}", flush=True)
    server.run()


if __name__ == "__main__":
    main()
