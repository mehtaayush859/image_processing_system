"""Web and mail configuration (``SIGHTGUARD_WEB__*``, ``SIGHTGUARD_MAIL__*``).

``public_url`` is the origin users open in their browser. Sign-in links point at it, and it is the
only ``Origin`` accepted on requests authenticated by the session cookie (CSRF defence).
"""

from __future__ import annotations

from enum import StrEnum
from pathlib import Path
from typing import Self
from urllib.parse import urlsplit

from pydantic import (
    BaseModel,
    DirectoryPath,
    Field,
    PositiveInt,
    SecretStr,
    model_validator,
)

from sightguard.netutil import is_loopback

SECURE_COOKIE = "__Host-sg_session"  # __Host-: Secure, Path=/, no Domain (browser-enforced)
DEV_COOKIE = "sg_session"  # plain-http development on loopback only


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
