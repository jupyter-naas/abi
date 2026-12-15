"""Sign-out: where /logout sends the browser (OIDC RP-Initiated Logout 1.0).

The provider redirects only to an exact entry of the client's
``post_logout_redirect_uris``, for an ID token hint it signed whose ``aud`` is
that client. Else the browser stays on the "Signed out" page, which links to
the client's first registered URI, never to a value of the request.
"""

from __future__ import annotations

import base64
import json

import pytest
from authlib.jose import JsonWebKey, JsonWebToken
from conftest import ISSUER, LOGIN, PUBLIC_APP_SIGNED_OUT
from support import ROOT, browser

from naas_abi_idp.configuration import ClientConfiguration, IdPConfiguration
from naas_abi_idp.oidc import allow_local_issuer
from naas_abi_idp.ports import InvalidArgument


@pytest.fixture
def client(service):
    allow_local_issuer(service.configuration.issuer)
    return browser(service)


def id_token(service, aud="abi", *, iss=ISSUER, key=None, expired=False):
    """An ID token as the provider signs it, or with another key (``key``)."""
    active = service.keys.active()
    now = int(service.clock())
    exp = now - 3600 if expired else now + 600
    claims = {"iss": iss, "aud": aud, "sub": "u_1", "iat": exp - 600, "exp": exp}
    header = {"alg": "ES256", "kid": active.kid}
    signed = JsonWebToken(["ES256"]).encode(header, claims, key or active.key)
    return signed.decode()


def logout(client, **params):
    return client.get(f"{ROOT}/logout", params=params)


def is_signed_out_page(response):
    return response.status_code == 200 and "Signed out" in response.text


def other_key():
    return JsonWebKey.generate_key("EC", "P-256", is_private=True)


# -- the redirect ---------------------------------------------------------------


def test_an_exact_match_redirects_with_the_state(client, service):
    out = logout(
        client,
        id_token_hint=id_token(service),
        post_logout_redirect_uri=LOGIN,
        state="xyz",
    )
    assert out.status_code == 302
    assert out.headers["location"] == f"{LOGIN}?state=xyz"
    assert "abi_idp_session" in out.headers.get("set-cookie", "")


def test_an_expired_hint_still_redirects(client, service):
    out = logout(
        client,
        id_token_hint=id_token(service, expired=True),
        post_logout_redirect_uri=LOGIN,
    )
    assert out.status_code == 302 and out.headers["location"] == LOGIN


def test_a_matching_client_id_redirects(client, service):
    out = logout(
        client,
        id_token_hint=id_token(service),
        post_logout_redirect_uri=LOGIN,
        client_id="abi",
    )
    assert out.status_code == 302


@pytest.mark.parametrize(
    "uri",
    [
        "https://evil.example/auth/login",
        # The same origin as the registered URI, another path: no prefix rule.
        "http://localhost:3000/other",
        f"{LOGIN}/",
        f"{LOGIN}?next=/",
        # The origin of the sign-in callback: the old origin rule matched it.
        "http://localhost:9879/after",
    ],
)
def test_a_uri_that_is_not_registered_gives_the_page(client, service, uri):
    out = logout(client, id_token_hint=id_token(service), post_logout_redirect_uri=uri)
    assert is_signed_out_page(out)


def test_a_hint_with_a_bad_signature_gives_the_page(client, service):
    out = logout(
        client,
        id_token_hint=id_token(service, key=other_key()),
        post_logout_redirect_uri=LOGIN,
    )
    assert is_signed_out_page(out)


def test_a_hint_from_another_issuer_gives_the_page(client, service):
    out = logout(
        client,
        id_token_hint=id_token(service, iss="https://other.example/idp"),
        post_logout_redirect_uri=LOGIN,
    )
    assert is_signed_out_page(out)


def test_a_hint_for_another_client_gives_the_page(client, service):
    # The URI is public-app's; the hint names abi.
    out = logout(
        client,
        id_token_hint=id_token(service, aud="abi"),
        post_logout_redirect_uri=PUBLIC_APP_SIGNED_OUT,
    )
    assert is_signed_out_page(out)
    assert (
        logout(
            client,
            id_token_hint=id_token(service, aud="public-app"),
            post_logout_redirect_uri=PUBLIC_APP_SIGNED_OUT,
        ).status_code
        == 302
    )


@pytest.mark.parametrize("client_id", ["public-app", "nobody", ""])
def test_a_client_id_that_is_not_the_hints_aud_gives_the_page(
    client, service, client_id
):
    out = logout(
        client,
        id_token_hint=id_token(service),
        post_logout_redirect_uri=LOGIN,
        client_id=client_id,
    )
    assert is_signed_out_page(out)


def test_a_disabled_client_gives_the_page(client, service):
    service.set_client_disabled("abi", True)
    out = logout(
        client, id_token_hint=id_token(service), post_logout_redirect_uri=LOGIN
    )
    assert is_signed_out_page(out)


def test_an_unknown_client_gives_the_page(client, service):
    out = logout(
        client,
        id_token_hint=id_token(service, aud="nobody"),
        post_logout_redirect_uri=LOGIN,
    )
    assert is_signed_out_page(out)


def test_no_hint_gives_the_page(client, service):
    assert is_signed_out_page(logout(client, post_logout_redirect_uri=LOGIN))


def test_a_repeated_parameter_gives_the_page(client, service):
    hint = id_token(service)
    out = client.get(
        f"{ROOT}/logout?id_token_hint={hint}"
        f"&post_logout_redirect_uri=https://evil.example/"
        f"&post_logout_redirect_uri={LOGIN}"
    )
    assert is_signed_out_page(out)


# -- the "Signed out" page --------------------------------------------------------


def test_the_page_links_to_the_clients_login_page(client, service):
    out = logout(
        client,
        id_token_hint=id_token(service),
        post_logout_redirect_uri="https://evil.example/",
    )
    assert is_signed_out_page(out)
    assert f'href="{LOGIN}"' in out.text and "Sign in again" in out.text
    assert "evil.example" not in out.text
    # The page keeps its headers.
    assert out.headers["x-frame-options"] == "DENY"
    assert "default-src 'none'" in out.headers["content-security-policy"]


def test_a_hint_with_a_bad_signature_still_links_to_its_clients_page(client, service):
    # A session older than a dropped key: the hint names its client, unverified.
    out = logout(
        client,
        id_token_hint=id_token(service, key=other_key()),
        post_logout_redirect_uri="https://evil.example/",
    )
    assert is_signed_out_page(out)
    assert f'href="{LOGIN}"' in out.text and "evil.example" not in out.text


def test_the_link_is_the_hinted_clients_own(client, service):
    out = logout(client, id_token_hint=id_token(service, aud="public-app"))
    assert f'href="{PUBLIC_APP_SIGNED_OUT}"' in out.text and LOGIN not in out.text


@pytest.mark.parametrize(
    "hint",
    [
        "not-a-token",
        "a.b.c",
        "a.!!!.c",
        "a." + base64.urlsafe_b64encode(b"[1, 2]").decode() + ".c",
        "a." + base64.urlsafe_b64encode(b'{"aud": ["x", "y"]}').decode() + ".c",
        "a." + "A" * 20000 + ".c",
    ],
)
def test_a_hint_that_does_not_parse_shows_no_link(client, service, hint):
    out = logout(client, id_token_hint=hint, post_logout_redirect_uri=LOGIN)
    assert is_signed_out_page(out) and "Sign in again" not in out.text


def test_no_link_for_an_unknown_client_or_an_empty_list(client, service):
    unknown = logout(client, id_token_hint=id_token(service, aud="nobody"))
    assert is_signed_out_page(unknown) and "Sign in again" not in unknown.text
    empty = logout(client, id_token_hint=id_token(service, aud="robot"))
    assert is_signed_out_page(empty) and "Sign in again" not in empty.text
    no_hint = logout(client, post_logout_redirect_uri=LOGIN)
    assert "Sign in again" not in no_hint.text and LOGIN not in no_hint.text


def test_the_link_is_escaped(service, client):
    service.store.replace(
        service.store.get("clients", "abi"),
        "clients",
        {
            **service.store.get("clients", "abi").data,
            "post_logout_redirect_uris": ['https://app.example/"><script>x</script>'],
        },
    )
    out = logout(client, id_token_hint=id_token(service))
    assert "<script>x" not in out.text
    assert "&quot;&gt;&lt;script&gt;" in out.text


# -- configuration and the admin API ------------------------------------------------


def test_the_environment_seeds_the_logout_uris():
    configuration = IdPConfiguration.from_environment(
        {
            "ABI_IDP_ISSUER": ISSUER,
            "ABI_IDP_CLIENT_ID": "abi",
            "ABI_IDP_CLIENT_SECRET": "abi-secret-abi-secret",
            "ABI_IDP_REDIRECT_URIS": "https://api.example.com/api/auth/oidc/callback",
            "ABI_IDP_POST_LOGOUT_REDIRECT_URIS": (
                " https://app.example.com/auth/login , ,https://b.example.com/x,"
            ),
        }
    )
    (abi,) = configuration.clients
    assert abi.post_logout_redirect_uris == [
        "https://app.example.com/auth/login",
        "https://b.example.com/x",
    ]
    assert abi.redirect_uris == ["https://api.example.com/api/auth/oidc/callback"]


def test_no_logout_uris_in_the_environment_is_an_empty_list():
    configuration = IdPConfiguration.from_environment(
        {
            "ABI_IDP_ISSUER": ISSUER,
            "ABI_IDP_CLIENT_ID": "abi",
            "ABI_IDP_REDIRECT_URIS": "https://api.example.com/cb",
        }
    )
    assert configuration.clients[0].post_logout_redirect_uris == []


def test_the_config_file_sets_logout_uris_on_any_client(tmp_path):
    path = tmp_path / "idp.json"
    path.write_text(
        json.dumps(
            {
                "clients": [
                    {
                        "client_id": "app",
                        "redirect_uris": ["https://app.example.com/cb"],
                        "post_logout_redirect_uris": ["https://app.example.com/bye"],
                    }
                ]
            }
        )
    )
    configuration = IdPConfiguration.from_environment(
        {"ABI_IDP_ISSUER": ISSUER, "ABI_IDP_CONFIG": str(path)}
    )
    assert configuration.clients[0].post_logout_redirect_uris == [
        "https://app.example.com/bye"
    ]


@pytest.mark.parametrize(
    "uri",
    [
        "http://app.example.com/auth/login",  # http off a local host
        "https://app.example.com/auth/login#top",  # a fragment
        "app.example.com/auth/login",  # no scheme
        "https:///auth/login",  # no host
        "javascript:alert(1)",
        "",
    ],
)
def test_a_bad_configured_logout_uri_stops_the_start(uri):
    with pytest.raises(ValueError, match="post_logout_redirect_uris"):
        ClientConfiguration(
            client_id="abi",
            redirect_uris=["https://api.example.com/cb"],
            post_logout_redirect_uris=[uri],
        )
    with pytest.raises(ValueError):
        IdPConfiguration.from_environment(
            {
                "ABI_IDP_ISSUER": ISSUER,
                "ABI_IDP_CLIENT_ID": "abi",
                "ABI_IDP_REDIRECT_URIS": "https://api.example.com/cb",
                "ABI_IDP_POST_LOGOUT_REDIRECT_URIS": uri or "http://x.example/",
            }
        )


@pytest.mark.parametrize(
    "uri",
    ["http://localhost:3000/auth/login", "http://127.0.0.1/x", "http://[::1]:8/x"],
)
def test_http_on_a_local_host_is_a_good_logout_uri(uri):
    configured = ClientConfiguration(
        client_id="abi",
        redirect_uris=["https://api.example.com/cb"],
        post_logout_redirect_uris=[uri],
    )
    assert configured.post_logout_redirect_uris == [uri]


def test_seeding_copies_the_logout_uris_and_follows_changes(service, configuration):
    assert service.get_client("abi").post_logout_redirect_uris == [LOGIN]
    configuration.clients[0].post_logout_redirect_uris = [
        "https://app.example.com/auth/login"
    ]
    service.seed_clients(configuration.clients)
    assert service.get_client("abi").post_logout_redirect_uris == [
        "https://app.example.com/auth/login"
    ]
    configuration.clients[0].post_logout_redirect_uris = []
    service.seed_clients(configuration.clients)
    assert service.get_client("abi").post_logout_redirect_uris == []


def test_a_client_is_created_with_logout_uris(service):
    created, _ = service.create_client(
        "app",
        grant_types=["authorization_code"],
        redirect_uris=["https://app.example.com/cb"],
        post_logout_redirect_uris=["https://app.example.com/bye"],
    )
    stored = service.get_client(created.client_id)
    assert stored.post_logout_redirect_uris == ["https://app.example.com/bye"]
    assert stored.public()["post_logout_redirect_uris"] == [
        "https://app.example.com/bye"
    ]
    with pytest.raises(InvalidArgument):
        service.create_client(
            "app",
            grant_types=["authorization_code"],
            redirect_uris=["https://app.example.com/cb"],
            post_logout_redirect_uris=["http://app.example.com/bye"],
        )


def test_the_admin_api_creates_a_client_with_logout_uris(service):
    from starlette.testclient import TestClient
    from test_admin import AsCaller

    from naas_abi_idp.admin import AdminAPI

    admin = TestClient(AsCaller(AdminAPI(service).app()))
    body = {
        "name": "app",
        "grant_types": ["authorization_code"],
        "redirect_uris": ["https://app.example.com/cb"],
        "post_logout_redirect_uris": ["https://app.example.com/bye"],
    }
    created = admin.post("/clients", json=body)
    assert created.status_code == 201
    assert created.json()["post_logout_redirect_uris"] == [
        "https://app.example.com/bye"
    ]
    listed = admin.get("/clients").json()["clients"]
    mine = next(c for c in listed if c["client_id"] == created.json()["client_id"])
    assert mine["post_logout_redirect_uris"] == ["https://app.example.com/bye"]
    for bad in (["https://app.example.com/bye#x"], "https://app.example.com/bye", [1]):
        refused = admin.post(
            "/clients", json={**body, "post_logout_redirect_uris": bad}
        )
        assert refused.status_code == 400


def test_no_link_for_a_disabled_client(client, service):
    service.set_client_disabled("abi", True)
    for hint in (id_token(service), id_token(service, key=other_key())):
        out = logout(client, id_token_hint=hint, post_logout_redirect_uri=LOGIN)
        assert is_signed_out_page(out) and "Sign in again" not in out.text


# -- the stored client: readable by an IdP older than the field -----------------------

# The fields of a client document before post_logout_redirect_uris existed.
OLDER_CLIENT_FIELDS = {
    "client_id",
    "name",
    "created_at",
    "redirect_uris",
    "grant_types",
    "scopes",
    "secret_hash",
    "disabled",
    "source",
}


def test_an_empty_list_is_not_stored(service):
    from naas_abi_idp.models import Client

    assert "post_logout_redirect_uris" not in Client("c", "c", 0.0).to_doc()
    robot = service.store.get("clients", "robot").data  # seeded with no list
    assert set(robot) == OLDER_CLIENT_FIELDS
    service.set_client_disabled("robot", True)  # a later write adds nothing
    assert set(service.store.get("clients", "robot").data) == OLDER_CLIENT_FIELDS
    created, _ = service.create_client("ci")
    assert set(service.store.get("clients", created.client_id).data) == (
        OLDER_CLIENT_FIELDS
    )
    # A client with a list stores it.
    assert service.store.get("clients", "abi").data["post_logout_redirect_uris"] == [
        LOGIN
    ]


def test_a_document_without_the_field_reads_as_an_empty_list(service):
    from naas_abi_idp.models import Client

    doc = Client("c", "c", 0.0).to_doc()
    assert set(doc) == OLDER_CLIENT_FIELDS
    assert Client.from_doc(doc).post_logout_redirect_uris == []


def test_seeding_with_no_list_leaves_a_client_of_the_older_idp_as_it_is(
    mailer, clock, monkeypatch
):
    from naas_abi_idp.adapters.memory import MemoryDocumentStore, MemorySecretStore
    from naas_abi_idp.secrets_hash import hash_secret
    from naas_abi_idp.service import IdPService

    configured = ClientConfiguration(
        client_id="abi",
        secret="abi-secret-abi-secret",
        redirect_uris=["http://localhost:9879/api/auth/oidc/callback"],
    )
    configuration = IdPConfiguration(issuer=ISSUER, clients=[configured])
    store = MemoryDocumentStore()
    service = IdPService(store, MemorySecretStore(), mailer, configuration, clock=clock)
    older = {
        "client_id": "abi",
        "name": "abi",
        "created_at": clock(),
        "redirect_uris": list(configured.redirect_uris),
        "grant_types": list(configured.grant_types),
        "scopes": list(configured.scopes),
        "secret_hash": hash_secret("abi-secret-abi-secret"),
        "disabled": False,
        "source": "config",
    }
    store.create("clients", "abi", dict(older))

    def no_write(*args, **kwargs):
        raise AssertionError("seeding rewrote the client")

    monkeypatch.setattr(store, "replace", no_write)
    service.seed_clients(configuration.clients)
    assert store.get("clients", "abi").data == older
    assert service.get_client("abi").post_logout_redirect_uris == []
