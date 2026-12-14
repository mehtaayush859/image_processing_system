"""The web client must know every error code the API sends, or it shows a generic failure.

The web app's ``KNOWN`` set (``web/src/api/errors.ts``) maps unknown codes to ``internal``; a code
added on the server and not there turns a helpful message (e.g. 409 ``conflict``) into
"Something went wrong on our side".
"""

from __future__ import annotations

import re
from pathlib import Path

from sightguard.errors import ErrorCode

WEB_ERRORS = Path(__file__).resolve().parents[2] / "web" / "src" / "api" / "errors.ts"


def test_the_web_client_knows_every_server_error_code() -> None:
    source = WEB_ERRORS.read_text(encoding="utf-8")
    known = re.search(r"const KNOWN = new Set<string>\(\[(.*?)\]\);", source, re.DOTALL)
    assert known is not None, "KNOWN set not found in errors.ts"
    web_codes = set(re.findall(r'"([a-z_]+)"', known[1]))
    assert {code.value for code in ErrorCode} <= web_codes
