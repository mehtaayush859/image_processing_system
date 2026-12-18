"""Search use case (M5): hybrid search over the caller's own ready assets.

A text query is ranked by keywords (Postgres full-text search on the OCR text) and, when an
embedder is configured, by CLIP similarity; ``similar_to`` ranks by the stored vector of one of
the caller's assets. Ranks are fused with RRF in one owner-scoped SQL statement
(``storage/search.py``).

Each search is audited as ``asset.search`` (SR-42). The log line carries counts, rankers and
duration but never the query text (SR-40): queries can carry personal data. The query is
embedded before the transaction opens, so no pooled connection waits on inference.
"""

from __future__ import annotations

import logging
import time
from dataclasses import dataclass
from datetime import datetime
from pathlib import Path

import onnxruntime as ort
import psycopg

from sightguard.assets import AssetService, Caller, audit_id, not_found
from sightguard.auth import Scope
from sightguard.errors import ErrorCode, SightGuardError
from sightguard.ids import is_ulid
from sightguard.logs import log_event
from sightguard.scan.models import verify
from sightguard.search.embedder import Embedding, TextEmbedder
from sightguard.search.settings import SearchSettings
from sightguard.storage.repositories import AssetRepository
from sightguard.storage.search import SearchFilters, SearchHit, SearchIndexRepository, SearchQuery
from sightguard.telemetry.tracing import span

MAX_RESULTS = 50
MAX_QUERY_CHARS = 200
VECTOR = "vector"
KEYWORD = "keyword"


@dataclass(frozen=True, slots=True)
class SearchRequest:
    """Exactly one of ``query`` and ``similar_to``. Validated again here, not only at the edge."""

    query: str | None = None
    similar_to: str | None = None
    limit: int = 10
    created_after: datetime | None = None
    created_before: datetime | None = None
    max_risk: float | None = None
    match_any: bool = False  # keywords match any word of the query (RAG questions), not all


@dataclass(frozen=True, slots=True)
class SearchResults:
    hits: list[SearchHit]
    rankers: tuple[str, ...]  # which rankers ran: tells a caller when vector search was off


def load_text_embedder(settings: SearchSettings) -> TextEmbedder | None:
    """The query-side CLIP model, pin-checked first (SR-51); None when search is keyword-only.

    Raises ``ModelIntegrityError`` on a missing or tampered file: the API refuses to start.
    """
    if settings.embedder != "clip" or settings.model_dir is None:
        return None
    # Optional extra (``search``): only a deployment with an embedder needs ``tokenizers``.
    from sightguard.search.clip import CLIP_TEXT_FILES  # noqa: PLC0415
    from sightguard.search.clip_text import ClipTextEmbedder  # noqa: PLC0415

    model_dir: Path = settings.model_dir
    verify(model_dir, CLIP_TEXT_FILES)
    ort.disable_telemetry_events()  # opt out before the session exists, as the worker does
    return ClipTextEmbedder.load(model_dir, settings.threads)


def _validate(request: SearchRequest) -> None:
    if (request.query is None) == (request.similar_to is None):
        raise SightGuardError(ErrorCode.INVALID_REQUEST, "give exactly one of query, similar_to")
    if request.query is not None and not 1 <= len(request.query.strip()) <= MAX_QUERY_CHARS:
        raise SightGuardError(ErrorCode.INVALID_REQUEST, f"query must be 1-{MAX_QUERY_CHARS} chars")
    if request.query is not None and "\x00" in request.query:
        # Postgres text cannot hold NUL: refuse it here, for every transport, not as a 500.
        raise SightGuardError(ErrorCode.INVALID_REQUEST, "query must not contain NUL characters")
    if not 1 <= request.limit <= MAX_RESULTS:
        raise SightGuardError(ErrorCode.INVALID_REQUEST, f"limit must be 1-{MAX_RESULTS}")
    if request.max_risk is not None and not 0 <= request.max_risk <= 1:
        raise SightGuardError(ErrorCode.INVALID_REQUEST, "max_risk must be 0-1")
    after, before = request.created_after, request.created_before
    if after is not None and before is not None and after >= before:
        raise SightGuardError(
            ErrorCode.INVALID_REQUEST, "created_after must be before created_before"
        )


class SearchService:
    def __init__(
        self, assets: AssetService, settings: SearchSettings, embedder: TextEmbedder | None
    ) -> None:
        self._assets = assets
        self._settings = settings
        self._embedder = embedder

    def search(self, caller: Caller, request: SearchRequest) -> SearchResults:
        """Rank the caller's ready assets. 404 if ``similar_to`` is not theirs (or does not
        exist: same answer, no oracle); 409 ``not_ready`` if it has no vector to compare."""
        owner = caller.principal.require_owner(Scope.SEARCH)
        _validate(request)
        started = time.perf_counter()
        vector = self.embed(request.query)
        rankers = (VECTOR, KEYWORD) if vector is not None else (KEYWORD,)
        if request.similar_to is not None:
            rankers = (VECTOR,)
        source = audit_id(request.similar_to) if request.similar_to else None
        with self._assets.audited(caller, "asset.search", owner, source) as conn:
            hits = self.rank(conn, owner, request, vector)
        log_event(
            "search",
            key_id=caller.principal.key_id,
            rankers=",".join(rankers),
            results=len(hits),
            duration_ms=round((time.perf_counter() - started) * 1000, 1),
        )
        return SearchResults(hits, rankers)

    def embed(self, query: str | None) -> Embedding | None:
        """The query's vector, or None without a query or an embedder. Call it before opening a
        transaction: inference must not hold a pooled connection."""
        if query is None or self._embedder is None:
            return None
        with span("search.embed"):
            return self._embedder.embed_text(query)

    def rank(
        self,
        conn: psycopg.Connection,
        owner: str,
        request: SearchRequest,
        vector: Embedding | None,
    ) -> list[SearchHit]:
        """Rank inside the caller's transaction (``search`` and RAG). ``request`` must already be
        validated by the caller; ``owner`` comes from an authorised principal."""
        model = None
        if request.similar_to is not None:
            model = self._source_model(conn, owner, request.similar_to)
        query = SearchQuery(
            text=request.query,
            match_any=request.match_any,
            vector=vector,
            similar_to=request.similar_to,
            model=model,
            min_similarity=self._settings.min_similarity if vector is not None else None,
            filters=SearchFilters(request.created_after, request.created_before, request.max_risk),
            limit=request.limit,
            candidates=self._settings.candidates,
            rrf_k=self._settings.rrf_k,
            statement_timeout_ms=self._settings.statement_timeout_ms,
        )
        attributes = {
            "sightguard.search.limit": query.limit,
            "sightguard.search.vector": vector is not None,
        }
        try:
            with span("search.rank", attributes) as current:
                hits = SearchIndexRepository(conn).search(owner, query)
                current.set_attribute("sightguard.search.results", len(hits))
                return hits
        except psycopg.errors.QueryCanceled as exc:  # statement_timeout: a bounded failure
            log_event(
                "search_timeout", logging.WARNING, statement_timeout_ms=query.statement_timeout_ms
            )
            raise SightGuardError(ErrorCode.BUSY, "search timed out, narrow it") from exc

    @staticmethod
    def _source_model(conn: psycopg.Connection, owner: str, asset_id: str) -> str:
        """The embedding model of the owner's ``similar_to`` asset, which must be ready."""
        record = AssetRepository(conn).get(owner, asset_id) if is_ulid(asset_id) else None
        if record is None:
            raise not_found()
        model = SearchIndexRepository(conn).embedding_model(owner, asset_id)
        if model is None:
            raise SightGuardError(
                ErrorCode.NOT_READY, f"asset is {record.status} and has no image embedding"
            )
        return model
