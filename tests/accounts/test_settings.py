"""Web and mail settings refuse unsafe combinations at start-up."""

from __future__ import annotations

import pytest
from pydantic import SecretStr, ValidationError

from sightguard.accounts.settings import (
    DEV_COOKIE,
    SECURE_COOKIE,
    MailSecurity,
    MailSettings,
    NotifySettings,
    SignupMode,
    WebSettings,
)


def test_defaults_are_off_and_secure() -> None:
    web = WebSettings()
    assert web.public_url is None
    assert web.origin is None
    assert web.cookie_name == SECURE_COOKIE
    assert web.signup is SignupMode.INVITE  # nobody can sign up unless the operator says so
    assert web.contact_email is None
    assert MailSettings().host is None


@pytest.mark.parametrize("address", ["help@example.com", "a.b+c@mail.example.org"])
def test_contact_address_accepts_plain_addresses(address: str) -> None:
    assert WebSettings(contact_email=address).contact_email == address


@pytest.mark.parametrize(
    "address", ["nobody", "a@b", "Name <a@example.com>", "a@example.com\r\nBcc: x@y.com", ""]
)
def test_contact_address_refuses_anything_else(address: str) -> None:
    with pytest.raises(ValidationError, match="contact_email"):
        WebSettings(contact_email=address)


def test_notify_settings_read_the_api_variables(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("SIGHTGUARD_WEB__PUBLIC_URL", "https://sightguard.example.com")
    monkeypatch.setenv("SIGHTGUARD_WEB__SIGNUP", "open")
    monkeypatch.setenv("SIGHTGUARD_MAIL__HOST", "smtp.example.com")
    settings = NotifySettings()
    assert settings.web.public_url == "https://sightguard.example.com"
    assert settings.web.signup is SignupMode.OPEN
    assert settings.mail.host == "smtp.example.com"


@pytest.mark.parametrize(
    ("url", "origin"),
    [
        ("https://sightguard.example.com", "https://sightguard.example.com"),
        ("https://sightguard.example.com/", "https://sightguard.example.com"),
        ("http://localhost:5173", "http://localhost:5173"),
        ("http://127.0.0.1:8000", "http://127.0.0.1:8000"),
    ],
)
def test_origin_is_scheme_host_and_port(url: str, origin: str) -> None:
    assert WebSettings(public_url=url).origin == origin


@pytest.mark.parametrize(
    "url",
    [
        "http://sightguard.example.com",  # plaintext off loopback
        "ftp://localhost",
        "https://user:pw@example.com",
        "https://example.com/app",
        "https://example.com?x=1",
        "https://example.com#f",
        "not a url",
    ],
)
def test_unsafe_public_urls_are_refused(url: str) -> None:
    with pytest.raises(ValidationError):
        WebSettings(public_url=url)


def test_insecure_cookie_only_for_local_http() -> None:
    dev = WebSettings(public_url="http://localhost:5173", cookie_secure=False)
    assert dev.cookie_name == DEV_COOKIE
    with pytest.raises(ValidationError, match="cookie_secure"):
        WebSettings(public_url="https://example.com", cookie_secure=False)
    with pytest.raises(ValidationError, match="cookie_secure"):
        WebSettings(public_url="https://localhost", cookie_secure=False)


def test_plaintext_mail_only_to_loopback() -> None:
    assert MailSettings(host="127.0.0.1", port=1025, security=MailSecurity.NONE).host == "127.0.0.1"
    with pytest.raises(ValidationError, match="loopback"):
        MailSettings(host="smtp.example.com", security=MailSecurity.NONE)


def test_mail_credentials_come_in_pairs() -> None:
    with pytest.raises(ValidationError, match="username"):
        MailSettings(host="smtp.example.com", username="u")
    with pytest.raises(ValidationError, match="username"):
        MailSettings(host="smtp.example.com", password=SecretStr("p"))
