"""The plain-text emails SightGuard sends. Only fixed text, the site's URL and a one-time link go
in: never content a user supplied, so a message cannot be turned into someone else's phishing."""

from __future__ import annotations

from dataclasses import dataclass
from typing import Final

LINK_SUBJECT: Final = "Your SightGuard sign-in link"
REQUEST_SUBJECT: Final = "Your SightGuard access request"
INVITE_SUBJECT: Final = "You're invited to SightGuard"


@dataclass(frozen=True, slots=True)
class Email:
    subject: str
    body: str


def _contact_line(contact: str | None) -> str:
    return f"Questions? Write to {contact}.\n" if contact else ""


def sign_in_link(link: str, minutes: int) -> Email:
    """The one-time sign-in link for an existing account or an invited address."""
    body = (
        "Use this link to sign in to SightGuard:\n\n"
        f"{link}\n\n"
        f"It works once and expires in {minutes} minutes.\n"
        "If you did not ask to sign in, ignore this email.\n"
    )
    return Email(LINK_SUBJECT, body)


def access_requested(site: str, contact: str | None) -> Email:
    """Sent instead of a link when the address has no account and no invite (invite mode)."""
    body = (
        "Someone, probably you, asked to sign in to SightGuard with this address.\n\n"
        "SightGuard is invite-only for now, so we have noted your request instead of sending a\n"
        "sign-in link. If you are let in, you will get an email with the next step.\n\n"
        f"{site}\n\n"
        "If this was not you, ignore this email: nothing more is sent unless you are invited.\n"
        f"{_contact_line(contact)}"
    )
    return Email(REQUEST_SUBJECT, body)


def invited(site: str, contact: str | None) -> Email:
    """Sent by the operator's CLI when an address is invited."""
    sign_in = f"{site.rstrip('/')}/sign-in"
    body = (
        "You have been invited to SightGuard, a private image library that scans every upload\n"
        "for hidden prompt-injection text before AI tools can read it.\n\n"
        f"To start, open {sign_in} and enter this email address. We will send you a one-time\n"
        "sign-in link; your account is created the first time you use it.\n\n"
        "If you did not expect this, ignore this email.\n"
        f"{_contact_line(contact)}"
    )
    return Email(INVITE_SUBJECT, body)
