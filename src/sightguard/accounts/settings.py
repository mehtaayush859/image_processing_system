"""Web and mail configuration (``SIGHTGUARD_WEB__*``, ``SIGHTGUARD_MAIL__*``).

``public_url`` is the origin users open in their browser. Sign-in links point at it, and it is the
only ``Origin`` accepted on requests authenticated by the session cookie (CSRF defence).
``signup`` decides who may create an account: anyone (``open``) or invited addresses only
(``invite``, the default).
"""

from __future__ import annotations

import re
from enum import StrEnum
from pathlib import Path
from typing import Final, Self
from urllib.parse import urlsplit

from pydantic import (
    BaseModel,
    DirectoryPath,
    Field,
    PositiveInt,
    SecretStr,
    field_validator,
    model_validator,
)
from pydantic_settings import BaseSettings, SettingsConfigDict

from sightguard.netutil import is_loopback

SECURE_COOKIE = "__Host-sg_session"  # __Host-: Secure, Path=/, no Domain (browser-enforced)
DEV_COOKIE = "sg_session"  # plain-http development on loopback only
# A shape check for the operator-set contact address (shown on public pages), not full RFC 5322.
_CONTACT_RE: Final = re.compile(r"[^\s@<>\"]{1,64}@[A-Za-z0-9.-]{1,189}\.[A-Za-z]{2,63}")


class SignupMode(StrEnum):
    OPEN = "open"  # any address that receives a sign-in link may create an account
    INVITE = "invite"  # only addresses the operator invited; others are recorded as requests


class WebSettings(BaseModel):
    model_config = {"frozen": True}

    # e.g. https://sightguard.example.com; None turns the web sign-in routes off.
    public_url: str | None = None
    # The built web app (web/dist). None: the API serves no pages.
    static_dir: DirectoryPath | None = None
    session_days: PositiveInt = Field(default=7, le=30)
    link_minutes: PositiveInt = Field(default=15, le=60)
    links_per_email_per_hour: PositiveInt = 5
    # Each link is an email we send: cap them per client IP (mail bombing many addresses) and in
    # total (the SMTP quota and the sender's reputation). The total refuses everyone once spent.
    links_per_ip_per_hour: PositiveInt = 20
    links_per_hour: PositiveInt = 500
    max_keys_per_user: PositiveInt = 10
    # False only for plain-http development (http://localhost): drops Secure and the __Host-
    # prefix. Refused unless public_url is a loopback http URL.
    cookie_secure: bool = True
    signup: SignupMode = SignupMode.INVITE
    # Shown on the Privacy and Terms pages and in emails; None hides the contact line.
    contact_email: str | None = None

    @field_validator("contact_email")
    @classmethod
    def _contact_is_an_address(cls, value: str | None) -> str | None:
        if value is not None and not _CONTACT_RE.fullmatch(value):
            raise ValueError("web.contact_email must be a plain address such as a@example.com")
        return value

    @property
    def origin(self) -> str | None:
        """The scheme://host[:port] browsers send in ``Origin`` for this site."""
        if self.public_url is None:
            return None
        parts = urlsplit(self.public_url)
        return f"{parts.scheme}://{parts.netloc}"

    @property
    def cookie_name(self) -> str:
        return SECURE_COOKIE if self.cookie_secure else DEV_COOKIE

    @model_validator(mode="after")
    def _url_is_safe(self) -> Self:
        if self.public_url is None:
            return self
        parts = urlsplit(self.public_url)
        if parts.scheme not in {"http", "https"} or not parts.hostname:
            raise ValueError("web.public_url must be an http(s) URL with a host")
        if parts.username or parts.password or parts.query or parts.fragment:
            raise ValueError("web.public_url must not hold credentials, a query or a fragment")
        if parts.path not in {"", "/"}:
            raise ValueError("web.public_url must be an origin without a path")
        local = is_loopback(parts.hostname)
        if parts.scheme == "http" and not local:
            raise ValueError("web.public_url must use https off loopback")
        if not self.cookie_secure and not (local and parts.scheme == "http"):
            raise ValueError("web.cookie_secure=false is only allowed for http://localhost")
        return self


class MailSecurity(StrEnum):
    STARTTLS = "starttls"  # port 587: upgrade, certificate verified
    TLS = "tls"  # port 465: implicit TLS, certificate verified
    NONE = "none"  # plaintext: loopback only (a local catcher such as Mailpit)


class MailSettings(BaseModel):
    model_config = {"frozen": True}

    host: str | None = None  # None: no mailer, so the sign-in link route answers 503
    port: int = Field(default=587, ge=1, le=65_535)
    security: MailSecurity = MailSecurity.STARTTLS
    username: str | None = None
    password: SecretStr | None = None
    from_address: str = "SightGuard <no-reply@localhost>"
    timeout_seconds: float = Field(default=10.0, gt=0, le=60)
    ca_file: Path | None = None  # private CA for the SMTP server; default: system trust store

    @model_validator(mode="after")
    def _plaintext_is_local(self) -> Self:
        """The message carries a sign-in link: it must not cross a network in the clear."""
        if self.host is None:
            return self
        if self.security is MailSecurity.NONE and not is_loopback(self.host):
            raise ValueError("mail.security=none is only allowed for a loopback host")
        if (self.username is None) != (self.password is None):
            raise ValueError("set both mail.username and mail.password, or neither")
        return self


class NotifySettings(BaseSettings):
    """What the operator's CLI needs to email an invite: the site's URL and the mail server.

    Read from the same ``SIGHTGUARD_WEB__*`` and ``SIGHTGUARD_MAIL__*`` variables as the API."""

    model_config = SettingsConfigDict(
        env_prefix="SIGHTGUARD_", env_nested_delimiter="__", extra="ignore", frozen=True
    )

    web: WebSettings = Field(default_factory=WebSettings)
    mail: MailSettings = Field(default_factory=MailSettings)
