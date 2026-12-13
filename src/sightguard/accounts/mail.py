"""Outgoing mail: one port, one SMTP adapter. Tests use a recording fake (tests/accounts).

The only mail sent is the sign-in link, so the adapter is deliberately small: a fresh connection
per message, TLS verified unless the server is a loopback catcher, and failures mapped to a fixed
``UNAVAILABLE`` error so SMTP server text never reaches a client.
"""

from __future__ import annotations

import logging
import smtplib
import ssl
from email.message import EmailMessage
from email.policy import SMTP
from typing import Protocol

from sightguard.accounts.settings import MailSecurity, MailSettings
from sightguard.errors import ErrorCode, SightGuardError
from sightguard.logs import log_event


class Mailer(Protocol):
    def send(self, to: str, subject: str, body: str) -> None:
        """Deliver a plain-text message or raise ``SightGuardError(UNAVAILABLE)``."""
        ...


class SmtpMailer:
    def __init__(self, settings: MailSettings) -> None:
        if settings.host is None:
            raise ValueError("SmtpMailer needs mail.host")
        self._settings = settings
        self._host = settings.host
        cafile = str(settings.ca_file) if settings.ca_file else None
        self._tls = ssl.create_default_context(cafile=cafile)

    def _message(self, to: str, subject: str, body: str) -> EmailMessage:
        # policy=SMTP refuses CR/LF in header values, so no header can be injected.
        message = EmailMessage(policy=SMTP)
        message["From"] = self._settings.from_address
        message["To"] = to
        message["Subject"] = subject
        message.set_content(body)
        return message

    def _connect(self) -> smtplib.SMTP:
        s = self._settings
        if s.security is MailSecurity.TLS:
            return smtplib.SMTP_SSL(
                self._host, s.port, timeout=s.timeout_seconds, context=self._tls
            )
        client = smtplib.SMTP(self._host, s.port, timeout=s.timeout_seconds)
        if s.security is MailSecurity.STARTTLS:
            client.starttls(context=self._tls)
        return client

    def send(self, to: str, subject: str, body: str) -> None:
        message = self._message(to, subject, body)
        try:
            with self._connect() as client:
                username, password = self._settings.username, self._settings.password
                if username and password:
                    client.login(username, password.get_secret_value())
                client.send_message(message)
        except OSError as exc:  # smtplib.SMTPException and ssl.SSLError are OSErrors
            log_event("mail_failed", logging.WARNING, error=type(exc).__name__)
            raise SightGuardError(ErrorCode.UNAVAILABLE, "email delivery is unavailable") from exc
