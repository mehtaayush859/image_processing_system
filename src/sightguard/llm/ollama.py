"""Ollama adapter: one non-streaming ``POST /api/chat`` per completion (stdlib HTTP only).

API as documented at docs.ollama.com/api/chat (accessed 2026-12-10). The request turns thinking
off (``think: false``; a model that cannot disable it puts it in ``message.thinking``, which is
ignored) and pins temperature and seed so the same prompt gives the same answer.

The HTTP client is deliberately narrow: environment proxies are ignored (prompts carry the
user's image text and must go only where configured), redirects are refused, the reply is
capped in size, and every failure becomes one generic ``unavailable`` error. Error bodies are
never logged or returned: they could echo the prompt.
"""

from __future__ import annotations

import http.client
import json
import logging
import urllib.error
import urllib.request
from typing import Final

from sightguard.errors import ErrorCode, SightGuardError
from sightguard.llm.provider import ChatMessage, Completion
from sightguard.llm.settings import LlmSettings
from sightguard.logs import log_event
from sightguard.netutil import build_opener

MAX_RESPONSE_BYTES: Final = 1024 * 1024  # a 4k-token answer is ~16 KB; anything near this is wrong
CHAT_PATH: Final = "/api/chat"


def _unavailable(reason: str, status: int | None = None) -> SightGuardError:
    log_event("llm_error", logging.WARNING, provider="ollama", reason=reason, status=status)
    return SightGuardError(ErrorCode.UNAVAILABLE, "the language model is unavailable")


def _optional_int(value: object) -> int | None:
    return value if isinstance(value, int) and not isinstance(value, bool) else None


class OllamaProvider:
    def __init__(
        self, settings: LlmSettings, opener: urllib.request.OpenerDirector | None = None
    ) -> None:
        self._settings = settings
        self._url = settings.base_url.rstrip("/") + CHAT_PATH
        self._opener = opener or build_opener()

    @property
    def model(self) -> str:
        return self._settings.model

    def complete(self, messages: list[ChatMessage], max_tokens: int) -> Completion:
        body = {
            "model": self._settings.model,
            "messages": [{"role": m.role.value, "content": m.content} for m in messages],
            "stream": False,
            "think": False,
            "options": {
                "temperature": self._settings.temperature,
                "seed": self._settings.seed,
                "num_predict": max_tokens,
                "num_ctx": self._settings.context_tokens,
            },
        }
        request = urllib.request.Request(  # noqa: S310  (scheme checked in LlmSettings: http(s) only)
            self._url,
            data=json.dumps(body).encode(),
            headers={"Content-Type": "application/json", "Accept": "application/json"},
            method="POST",
        )
        try:
            # Ollama sends a non-streaming reply in one piece, so the socket timeout bounds the
            # whole generation.
            with self._opener.open(request, timeout=self._settings.timeout_seconds) as response:
                raw: bytes = response.read(MAX_RESPONSE_BYTES + 1)
        except urllib.error.HTTPError as exc:  # 4xx/5xx and refused redirects
            exc.close()
            raise _unavailable("http_status", exc.code) from exc
        except TimeoutError as exc:
            raise _unavailable("timeout") from exc
        except (OSError, http.client.HTTPException) as exc:  # refused, reset, bad status line
            raise _unavailable("connection") from exc
        if len(raw) > MAX_RESPONSE_BYTES:
            raise _unavailable("response_too_large")
        return self._parse(raw)

    @staticmethod
    def _parse(raw: bytes) -> Completion:
        try:
            reply = json.loads(raw)
        except (UnicodeDecodeError, json.JSONDecodeError) as exc:
            raise _unavailable("invalid_json") from exc
        message = reply.get("message") if isinstance(reply, dict) else None
        content = message.get("content") if isinstance(message, dict) else None
        if not isinstance(content, str) or reply.get("done") is not True:
            raise _unavailable("unexpected_reply")
        return Completion(
            content,
            prompt_tokens=_optional_int(reply.get("prompt_eval_count")),
            output_tokens=_optional_int(reply.get("eval_count")),
        )
