"""One-line JSON logs (audit S9). ``ensure_ascii`` escapes newlines and control characters, so
attacker-influenced values cannot forge extra records or inject terminal escape codes."""

from __future__ import annotations

import json
import logging
from datetime import UTC, datetime

LOGGER = logging.getLogger("sightguard")

type LogValue = str | int | float | bool | None


class JsonFormatter(logging.Formatter):
    def format(self, record: logging.LogRecord) -> str:
        fields: dict[str, LogValue] = getattr(record, "fields", {})
        payload: dict[str, LogValue] = {
            "ts": datetime.fromtimestamp(record.created, UTC).isoformat(),
            "level": record.levelname.lower(),
            "event": record.getMessage(),
            **fields,
        }
        return json.dumps(payload, ensure_ascii=True, sort_keys=True)


def log_event(event: str, level: int = logging.INFO, **fields: LogValue) -> None:
    LOGGER.log(level, event, extra={"fields": fields})


def configure_logging(level: int = logging.INFO) -> None:
    handler = logging.StreamHandler()
    handler.setFormatter(JsonFormatter())
    LOGGER.handlers[:] = [handler]
    LOGGER.setLevel(level)
    LOGGER.propagate = False
