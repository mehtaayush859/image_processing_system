"""Write the REST API's OpenAPI document (every optional feature on) for the web client's types.

No database, model or network is needed: the app is built around a stub service whose feature
slots are merely non-empty, so every route is registered. Output is deterministic (sorted keys).
Usage: python scripts/export_openapi.py web/openapi.json
"""

from __future__ import annotations

import json
import sys
from pathlib import Path
from typing import cast

from pydantic import SecretStr

from sightguard.api.rest.app import create_app
from sightguard.config import Settings
from sightguard.service import ImageService


class _AllFeatures:
    """Stands in for ImageService: create_app only checks which feature slots are set."""

    assets = search = rag = accounts = agent = object()

    def start_agent(self) -> object:
        """Already "started": the slot above is set."""
        return self.agent

    def close(self) -> None:
        """Nothing to release."""


def main(argv: list[str]) -> int:
    if len(argv) != 1:
        print("usage: export_openapi.py OUTPUT.json", file=sys.stderr)
        return 2
    settings = Settings(api_key_pepper=SecretStr("openapi-export-only-not-a-secret-value"))
    app = create_app(settings, cast("ImageService", _AllFeatures()))
    document = json.dumps(app.openapi(), indent=2, sort_keys=True) + "\n"
    Path(argv[0]).write_text(document, encoding="utf-8")
    return 0


if __name__ == "__main__":
    raise SystemExit(main(sys.argv[1:]))
