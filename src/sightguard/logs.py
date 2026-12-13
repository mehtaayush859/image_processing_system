"""One-line JSON logs (audit S9). ``ensure_ascii`` escapes newlines and control characters, so
attacker-influenced values cannot forge extra records or inject terminal escape codes.

Each record carries the current ``request_id`` and, while a span is recording, its ``trace_id``
and ``span_id`` (M9, N10), so a log line leads to its trace and audit rows. Fields are IDs,
hashes, counts and codes by convention (SR-40); as a safety net, fields whose name looks like a
secret are replaced by ``[redacted]``.
"""

from __future__ import annotations

import json
import logging
import re
from datetime import UTC, datetime
from typing import Final

from opentelemetry import trace

from sightguard.telemetry.context import current_request_id

LOGGER = logging.getLogger("sightguard")
REDACTED: Final = "[redacted]"
_SECRET_FIELD = re.compile(r"authorization|password|secret|token(?!s)|api_?key|pepper|cookie")

type LogValue = str | int | float | bool | None


def _correlation() -> dict[str, LogValue]:
    fields: dict[str, LogValue] = {}
    if (request_id := current_request_id()) is not None:
        fields["request_id"] = request_id
    context = trace.get_current_span().get_span_context()
    if context.is_valid:
        fields["trace_id"] = format(context.trace_id, "032x")
        fields["span_id"] = format(context.span_id, "016x")
    return fields


class JsonFormatter(logging.Formatter):
    def format(self, record: logging.LogRecord) -> str:
        fields: dict[str, LogValue] = getattr(record, "fields", {})
        payload: dict[str, LogValue] = {
            "ts": datetime.fromtimestamp(record.created, UTC).isoformat(),
            "level": record.levelname.lower(),
            "event": record.getMessage(),
            **getattr(record, "correlation", {}),
            **{k: REDACTED if _SECRET_FIELD.search(k) else v for k, v in fields.items()},
        }
        return json.dumps(payload, ensure_ascii=True, sort_keys=True)


def log_event(event: str, level: int = logging.INFO, **fields: LogValue) -> None:
    # Correlation is captured here, in the caller's context, not when a handler formats it.
    LOGGER.log(level, event, extra={"fields": fields, "correlation": _correlation()})


def configure_logging(level: int = logging.INFO) -> None:
    handler = logging.StreamHandler()
    handler.setFormatter(JsonFormatter())
    LOGGER.handlers[:] = [handler]
    LOGGER.setLevel(level)
    LOGGER.propagate = False
