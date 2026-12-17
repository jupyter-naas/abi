from __future__ import annotations

import pytest
from naas_abi.apps.nexus.apps.api.app.core.config import TenantConfig, settings
from naas_abi.apps.nexus.apps.api.app.services.invites import mail
from naas_abi.apps.nexus.apps.api.app.services.invites.email_layout import branded_email
from naas_abi.apps.nexus.apps.api.app.services.invites.invitation_email import render_invitation
from naas_abi.apps.nexus.apps.api.app.services.invites.port import InvitationMail, ProviderChoice


@pytest.fixture
def tenant(monkeypatch) -> TenantConfig:
    branded = TenantConfig(
        primary_color="#043d57",
        background_color="#f4f8fc",
        login_card_color="#FFFFFF",
        login_text_color="#043d57",
        login_border_radius="0",
        logo_rectangle_url="https://api.example.com/logo-horizontal.svg",
        logo_url="https://api.example.com/logo.svg",
        login_footer_text="© Acme",
    )
    monkeypatch.setattr(settings, "tenant", branded)
    return branded


def _render(**overrides) -> str:
    args = {
        "heading": "You are invited to Acme",
        "paragraphs": ["Ada invited you."],
        "button_label": "Sign in",
        "button_url": "https://app.example.com/auth/login?email=a%40b.c&x=1",
        "app_name": "Acme",
    }
    args.update(overrides)
    return branded_email(**args)


def test_the_mail_wears_the_platform_branding(tenant) -> None:
    html = _render()
    assert "background-color:#f4f8fc" in html
    assert "color:#043d57" in html
    # The button: the primary color, white text on a dark one.
    assert "background-color:#043d57;color:#ffffff" in html
    assert 'src="https://api.example.com/logo-horizontal.svg"' in html
    assert "© Acme" in html
    assert "border-radius:0px" in html
    # The link, escaped, on the button and spelled out under it.
    assert html.count('href="https://app.example.com/auth/login?email=a%40b.c&amp;x=1"') == 2


def test_a_light_primary_color_gets_dark_button_text(tenant, monkeypatch) -> None:
    monkeypatch.setattr(settings, "tenant", tenant.model_copy(update={"primary_color": "#f5f5f5"}))
    assert "background-color:#f5f5f5;color:#1a1a1a" in _render()


def test_values_that_are_no_color_or_url_fall_back(tenant, monkeypatch) -> None:
    monkeypatch.setattr(
        settings,
        "tenant",
        tenant.model_copy(
            update={
                "primary_color": "red;background:url(https://evil)",
                "background_color": "#zzzzzz",
                "logo_rectangle_url": "/relative/logo.svg",
                "logo_url": "javascript:alert(1)",
                "login_border_radius": "1rem",
                "login_footer_text": None,
            }
        ),
    )
    html = _render()
    assert "evil" not in html and "#zzzzzz" not in html
    assert "<img" not in html and "javascript:" not in html
    assert "border-radius:0px" in html
    assert "© Acme" not in html


def test_the_text_is_escaped(tenant) -> None:
    html = _render(heading="<b>hi</b>", paragraphs=['"Ada" <script>x</script>'])
    assert "<script>" not in html and "&lt;script&gt;" in html
    assert "<b>hi</b>" not in html


def test_the_invitation_and_the_notice_use_the_branded_layout(tenant, monkeypatch) -> None:
    monkeypatch.setattr(settings, "frontend_url", "https://app.example.com")
    invitation = InvitationMail(
        to_email="someone@example.com",
        provider=ProviderChoice(name="builtin", display_name="Email code", provisioning="builtin"),
        inviter_name="Ada",
        organization_name="Acme",
        organization_role="member",
        workspace_name="Ops",
        workspace_role="member",
        sign_in_url="https://app.example.com/auth/login",
    )
    subject, text, html = render_invitation(invitation, app_name="Acme")
    assert subject == "You are invited to Acme"
    assert "background-color:#f4f8fc" in html and "You are invited to Acme" in html
    assert "Sign in: https://app.example.com/auth/login" in text

    _, _, added = mail.render_added(
        inviter_name="Ada",
        workspace_name="Ops",
        workspace_role="member",
        organization_name=None,
        organization_role=None,
        to_email="someone@example.com",
    )
    assert "background-color:#f4f8fc" in added and "Sign in" in added
