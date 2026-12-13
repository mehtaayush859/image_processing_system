"""A mailer that records messages instead of sending them (the ``Mailer`` port's test double)."""

from __future__ import annotations

import re
from dataclasses import dataclass, field

from sightguard.errors import ErrorCode, SightGuardError

_TOKEN = re.compile(r"#token=([A-Za-z0-9_-]+)")


@dataclass
class RecordingMailer:
    sent: list[tuple[str, str, str]] = field(default_factory=list)
    fail: bool = False

    def send(self, to: str, subject: str, body: str) -> None:
        if self.fail:
            raise SightGuardError(ErrorCode.UNAVAILABLE, "email delivery is unavailable")
        self.sent.append((to, subject, body))

    def last_token(self, to: str) -> str:
        """The token from the newest link sent to ``to``."""
        body = next(b for t, _, b in reversed(self.sent) if t == to)
        match = _TOKEN.search(body)
        assert match is not None, body
        return match[1]
