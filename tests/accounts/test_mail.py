"""SmtpMailer: TLS modes, login, header-injection refusal and fixed error messages."""

from __future__ import annotations

import smtplib
import ssl
from email.message import EmailMessage
from typing import Any, Self

import pytest
from pydantic import SecretStr

from sightguard.accounts.mail import SmtpMailer
from sightguard.accounts.settings import MailSecurity, MailSettings
from sightguard.errors import ErrorCode, SightGuardError


class FakeSmtp:
    """Stands in for smtplib.SMTP / SMTP_SSL and records what the adapter does."""

    instances: list[FakeSmtp] = []  # noqa: RUF012  (test-only registry)
    refuse: Exception | None = None

    def __init__(self, host: str, port: int, *, timeout: float, context: Any = None) -> None:
        if FakeSmtp.refuse is not None:
            raise FakeSmtp.refuse
        self.host, self.port, self.timeout, self.context = host, port, timeout, context
        self.calls: list[str] = []
        self.messages: list[EmailMessage] = []
        FakeSmtp.instances.append(self)

    def __enter__(self) -> Self:
        return self

    def __exit__(self, *_: object) -> None:
        self.calls.append("quit")

    def starttls(self, *, context: ssl.SSLContext) -> None:
        assert isinstance(context, ssl.SSLContext)
        self.calls.append("starttls")

    def login(self, user: str, password: str) -> None:
        self.calls.append(f"login:{user}:{password}")

    def send_message(self, message: EmailMessage) -> None:
        self.messages.append(message)
        self.calls.append("send")


@pytest.fixture(autouse=True)
def fake_smtp(monkeypatch: pytest.MonkeyPatch) -> None:
    FakeSmtp.instances.clear()
    FakeSmtp.refuse = None
    monkeypatch.setattr(smtplib, "SMTP", FakeSmtp)
    monkeypatch.setattr(smtplib, "SMTP_SSL", FakeSmtp)


def test_starttls_login_and_send() -> None:
    settings = MailSettings(
        host="smtp.example.com",
        username="mailer",
        password=SecretStr("pw"),
        from_address="SightGuard <no-reply@example.com>",
    )
    SmtpMailer(settings).send("a@example.com", "Subject", "Body text")
    (smtp,) = FakeSmtp.instances
    assert (smtp.host, smtp.port) == ("smtp.example.com", 587)
    assert smtp.calls == ["starttls", "login:mailer:pw", "send", "quit"]
    message = smtp.messages[0]
    assert message["To"] == "a@example.com"
    assert message["From"] == "SightGuard <no-reply@example.com>"
    assert message.get_content().strip() == "Body text"


def test_implicit_tls_uses_a_verifying_context() -> None:
    SmtpMailer(MailSettings(host="smtp.example.com", port=465, security=MailSecurity.TLS)).send(
        "a@example.com", "s", "b"
    )
    (smtp,) = FakeSmtp.instances
    assert isinstance(smtp.context, ssl.SSLContext)
    assert smtp.context.verify_mode is ssl.CERT_REQUIRED
    assert smtp.context.check_hostname
    assert smtp.calls == ["send", "quit"]


def test_loopback_catcher_needs_no_tls() -> None:
    SmtpMailer(MailSettings(host="127.0.0.1", port=1025, security=MailSecurity.NONE)).send(
        "a@example.com", "s", "b"
    )
    assert FakeSmtp.instances[0].calls == ["send", "quit"]


def test_header_injection_is_refused() -> None:
    mailer = SmtpMailer(MailSettings(host="127.0.0.1", security=MailSecurity.NONE))
    with pytest.raises(ValueError, match=r"linefeed|carriage"):
        mailer.send("a@example.com\r\nBcc: victim@example.com", "s", "b")


@pytest.mark.parametrize(
    "error",
    [ConnectionRefusedError("refused by 10.0.0.5"), smtplib.SMTPAuthenticationError(535, b"no")],
)
def test_failures_become_a_fixed_unavailable_error(error: Exception) -> None:
    FakeSmtp.refuse = error
    with pytest.raises(SightGuardError) as exc:
        SmtpMailer(MailSettings(host="smtp.example.com")).send("a@example.com", "s", "b")
    assert exc.value.code is ErrorCode.UNAVAILABLE
    assert exc.value.message == "email delivery is unavailable"


def test_needs_a_host() -> None:
    with pytest.raises(ValueError, match="host"):
        SmtpMailer(MailSettings())
