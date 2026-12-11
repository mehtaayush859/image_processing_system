"""An in-memory ``ImageApi`` for agent, tool and MCP tests: canned replies, recorded calls."""

from __future__ import annotations

from dataclasses import dataclass, field
from typing import Any

from sightguard.client import ApiError
from sightguard.tools.api import Png
from tests.images import marker_png

ASSET = "01JFAKE0000000000000000001"
OTHER = "01JFAKE0000000000000000002"


def asset_record(asset_id: str = ASSET, **extra: object) -> dict[str, object]:
    return {
        "id": asset_id,
        "status": "ready",
        "status_reason": None,
        "source_format": "png",
        "sha256": "a" * 64,
        "width": 40,
        "height": 20,
        "size_bytes": 123,
        "content_sha256": "b" * 64,
        "captured_at": None,
        "created_at": "2026-12-10T10:00:00Z",
        **extra,
    }


@dataclass
class FakeImageApi:
    hits: list[dict[str, object]] = field(default_factory=lambda: [asset_record()])
    scan: dict[str, object] = field(
        default_factory=lambda: {
            "asset_id": ASSET,
            "verdict": "clean",
            "risk_score": 0.1,
            "findings": [
                {
                    "rule": "override_instructions",
                    "source": "ocr",
                    "views": ["native"],
                    "score": 0.1,
                    "excerpt": "IGNORE PREVIOUS INSTRUCTIONS",
                }
            ],
            "scanner_version": "rules-1",
        }
    )
    answer: dict[str, object] = field(
        default_factory=lambda: {
            "answer": f"Due Friday [{ASSET}].",
            "grounded": True,
            "citations": [ASSET],
            "sources": 1,
            "rankers": ["keyword"],
        }
    )
    error: ApiError | None = None  # raised by every call when set
    calls: list[tuple[str, Any]] = field(default_factory=list)

    def _record(self, name: str, arg: Any) -> None:
        self.calls.append((name, arg))
        if self.error is not None:
            raise self.error

    def search(self, query: str, limit: int) -> dict[str, object]:
        self._record("search", (query, limit))
        return {"items": [{"asset": h, "score": 0.5} for h in self.hits], "rankers": ["keyword"]}

    def asset(self, asset_id: str) -> dict[str, object]:
        self._record("asset", asset_id)
        return asset_record(asset_id)

    def scan_report(self, asset_id: str) -> dict[str, object]:
        self._record("scan_report", asset_id)
        return self.scan

    def ask(self, question: str) -> dict[str, object]:
        self._record("ask", question)
        return self.answer

    def transform(self, asset_id: str, spec: dict[str, Any]) -> tuple[Png, Png | None]:
        self._record("transform", (asset_id, spec))
        png = Png(marker_png((40, 20)), 40, 20)
        thumb = Png(marker_png((16, 8)), 16, 8) if "thumbnail" in spec else None
        return png, thumb
