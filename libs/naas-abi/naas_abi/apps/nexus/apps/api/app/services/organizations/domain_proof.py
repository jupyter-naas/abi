"""Proof that an organization controls an email domain: a DNS TXT record.

An organization claims a domain and is given a token (``domain_token``: derived from
the organization and the domain, so claiming again gives the same one). It proves
control by publishing ``_nexus-verify.<domain>`` as a TXT record holding the token;
Nexus reads it server-side (``proven``). Public mail domains (``gmail.com``...) are
never an organization's (``is_public_mail_domain``).
"""

from __future__ import annotations

import hashlib
import unicodedata

from starlette.concurrency import run_in_threadpool

PROOF_LABEL = "_nexus-verify"
_LOOKUP_SECONDS = 5.0

# Mail providers whose addresses belong to their users, never to an organization.
PUBLIC_MAIL_DOMAINS = frozenset(
    {
        "aol.com",
        "fastmail.com",
        "gmail.com",
        "gmx.com",
        "gmx.de",
        "gmx.fr",
        "gmx.net",
        "googlemail.com",
        "hey.com",
        "hotmail.com",
        "hotmail.fr",
        "icloud.com",
        "laposte.net",
        "live.com",
        "mail.com",
        "mail.ru",
        "me.com",
        "msn.com",
        "orange.fr",
        "outlook.com",
        "outlook.fr",
        "pm.me",
        "proton.me",
        "protonmail.com",
        "qq.com",
        "sfr.fr",
        "tutanota.com",
        "web.de",
        "yahoo.com",
        "yahoo.fr",
        "yandex.com",
        "yandex.ru",
        "zoho.com",
        "163.com",
        "126.com",
    }
)


def is_public_mail_domain(domain: str) -> bool:
    """A public mail provider's domain, or a name that is no organization's (no dot)."""
    name = domain.strip().lower().rstrip(".")
    return "." not in name or name in PUBLIC_MAIL_DOMAINS


def domain_spellings(domain: str) -> tuple[str, ...]:
    """Every spelling of one domain name, lowercased, without a trailing dot: as
    given, its IDNA ASCII form (``xn--``) and its Unicode form, under IDNA 2008
    (UTS 46, the ``idna`` package) and IDNA 2003 (Python's codec, the built-in
    IdP's). An organization's domain is stored as it was typed, and a provider sends
    either form: a lookup by one string alone let ``xn--exmple-cua.com`` pass for a
    domain other than ``exämple.com`` (#906 review). A form that does not encode is
    left out."""
    name = unicodedata.normalize("NFC", domain.strip().rstrip(".")).lower()
    found = [name]

    def add(form: str | None) -> None:
        form = (form or "").lower().rstrip(".")
        if form and form not in found:
            found.append(form)

    try:
        import idna
    except ImportError:  # pragma: no cover - idna comes with email-validator
        idna = None  # type: ignore[assignment]
    if idna is not None:
        for convert in (
            lambda v: idna.encode(v, uts46=True).decode("ascii"),
            lambda v: idna.decode(v, uts46=True),
        ):
            try:
                add(convert(name))
            except Exception:  # noqa: BLE001 - not a name IDNA 2008 encodes
                pass
    for convert in (
        lambda v: v.encode("idna").decode("ascii"),
        lambda v: v.encode("ascii").decode("idna"),
    ):
        try:
            add(convert(name))
        except (UnicodeError, ValueError):
            pass
    return tuple(found)


def domain_token(org_id: str, domain: str) -> str:
    """The TXT value proving ``org_id`` controls ``domain``: the same at every claim."""
    digest = hashlib.sha256(f"nexus-domain\n{org_id}\n{domain.lower()}".encode()).hexdigest()
    return f"nexus-domain-verification={digest[:40]}"


def proof_name(domain: str) -> str:
    return f"{PROOF_LABEL}.{domain.lower().rstrip('.')}"


def txt_records(name: str) -> list[str]:
    """The TXT values published at ``name``; none when it has none or the lookup fails."""
    try:
        import dns.resolver
    except ImportError:  # pragma: no cover - dnspython comes with email-validator
        return []
    try:
        answer = dns.resolver.resolve(name, "TXT", lifetime=_LOOKUP_SECONDS)
    except Exception:  # noqa: BLE001 - no record, no answer, no proof
        return []
    values: list[str] = []
    for record in answer:
        values.append(b"".join(getattr(record, "strings", ())).decode("utf-8", "replace"))
    return values


async def proven(domain: str, token: str | None) -> bool:
    """Whether ``domain`` publishes ``token`` at its proof name."""
    if not token:
        return False
    found = await run_in_threadpool(txt_records, proof_name(domain))
    return any(value.strip() == token for value in found)
