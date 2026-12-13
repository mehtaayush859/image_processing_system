"""``ImageApi`` in-process, as one user: what the web agent's tools call (M12, D72).

The CLI agent reaches SightGuard over REST with its own key. The web agent runs inside the API
process, so its tools call the same services directly, with a ``Caller`` bound to the signed-in
user. Every call still goes through the service layer, which checks the scope, filters by owner
and writes the audit log, exactly as for a REST request. Replies are shaped like the REST JSON,
so the tool handlers (which keep only the fields a model needs) are shared.
"""

from __future__ import annotations

from collections.abc import Iterator
from contextlib import contextmanager
from typing import TYPE_CHECKING, Any

from pydantic import ValidationError

from sightguard.api.rest.schemas import TransformSpecIn
from sightguard.assets import AssetService, Caller
from sightguard.client import ApiError
from sightguard.errors import ErrorCode, SightGuardError
from sightguard.rag.service import RagService
from sightguard.search.service import SearchRequest, SearchService
from sightguard.storage.repositories import AssetRecord
from sightguard.tools.api import Png, png_from_bytes

if TYPE_CHECKING:  # the service builds the web agent, which builds this: import for types only
    from sightguard.service import ImageService


@contextmanager
def _as_api_errors() -> Iterator[None]:
    """Service errors reach the tools as ``ApiError`` with the same code a REST client sees."""
    try:
        yield
    except SightGuardError as err:
        raise ApiError(err.code.value, err.message) from err


def _asset(record: AssetRecord) -> dict[str, object]:
    return {
        "id": record.id,
        "status": record.status,
        "status_reason": record.status_reason,
        "source_format": record.source_format,
        "width": record.width,
        "height": record.height,
        "size_bytes": record.size_bytes,
        "captured_at": None if record.captured_at is None else record.captured_at.isoformat(),
        "created_at": record.created_at.isoformat(),
    }


class ServiceImageApi:
    def __init__(self, service: ImageService, caller: Caller) -> None:
        """``service`` must be in storage mode (assets and search configured)."""
        if service.assets is None or service.search is None:
            raise ValueError("the in-process agent API needs storage mode")
        self._service = service
        self._assets: AssetService = service.assets
        self._search: SearchService = service.search
        self._rag: RagService | None = service.rag
        self._caller = caller

    def search(self, query: str, limit: int) -> dict[str, object]:
        with _as_api_errors():
            results = self._search.search(self._caller, SearchRequest(query=query, limit=limit))
        return {"items": [{"asset": _asset(h.asset)} for h in results.hits]}

    def asset(self, asset_id: str) -> dict[str, object]:
        with _as_api_errors():
            return _asset(self._assets.get(self._caller, asset_id))

    def scan_report(self, asset_id: str) -> dict[str, object]:
        with _as_api_errors():
            report = self._assets.scan_report(self._caller, asset_id)
        return {
            "asset_id": report.asset_id,
            "verdict": report.verdict.value,
            "risk_score": report.risk_score,
            "scanner_version": report.scanner_version,
            "findings": [
                {"rule": f.rule, "source": f.source.value, "score": f.score}
                for f in report.findings
            ],
        }

    def ask(self, question: str) -> dict[str, object]:
        if self._rag is None:  # pragma: no cover  (storage mode always has a RagService)
            raise ApiError(ErrorCode.UNAVAILABLE.value, "ask is not enabled")
        with _as_api_errors():
            answer = self._rag.ask(self._caller, question)
        return {
            "answer": answer.text,
            "grounded": answer.grounded,
            "citations": list(answer.citations),
        }

    def transform(self, asset_id: str, spec: dict[str, Any]) -> tuple[Png, Png | None]:
        """Read the user's ready asset and transform it in the sandbox, as ``/v1/transform``."""
        try:  # the REST schema, so the rules are the same as for an upload to /v1/transform
            domain = TransformSpecIn.model_validate(spec).to_domain()
        except ValidationError as err:
            raise ApiError(ErrorCode.INVALID_REQUEST.value, "invalid transform spec") from err
        with _as_api_errors():
            data = self._assets.content(self._caller, asset_id)
            result = self._service.transform(
                self._caller.principal, data, domain, self._caller.transport
            )
        image = Png(result.image, result.width, result.height)
        return image, None if result.thumbnail is None else png_from_bytes(result.thumbnail)
