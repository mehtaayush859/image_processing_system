"""Ask use case (M6): answer a question from the caller's own images, citing them.

1. **Retrieve** with the M5 hybrid search, owner-scoped and ready-only, so quarantined images
   and other owners' images can never reach the prompt (SR-13, SR-22). Keywords match *any*
   word of the question; the vector ranker runs when an embedder is configured.
2. **Build** the prompt with each image's OCR text as escaped, labelled untrusted data (SR-20),
   within a character budget.
3. **Generate** with the configured LLM, after the DB transaction has closed, so no pooled
   connection waits on the model. At most ``max_concurrent`` answers run at once; more are
   refused with ``busy`` instead of queueing (LLM10, unbounded consumption).
4. **Check** the reply: sanitised, citations limited to the sources given, and replaced by a
   fixed answer when nothing grounded is left (SR-24, SR-29). With no sources the LLM is not
   called at all.

Audited as ``rag.ask`` (the data access: retrieval). The log line carries counts, rankers, token
counts and duration, never the question, the image text or the answer (SR-40).
"""

from __future__ import annotations

import logging
import threading
import time
from dataclasses import dataclass

from opentelemetry import trace

from sightguard.assets import AssetService, Caller
from sightguard.auth import Scope
from sightguard.errors import ErrorCode, SightGuardError
from sightguard.llm.provider import Completion, LlmProvider
from sightguard.logs import log_event
from sightguard.rag.answer import CheckedAnswer, check, not_found
from sightguard.rag.context import Source, build_messages, fit_sources
from sightguard.rag.settings import RagSettings
from sightguard.search.service import KEYWORD, VECTOR, SearchRequest, SearchService
from sightguard.storage.search import SearchHit, SearchIndexRepository
from sightguard.telemetry.tracing import span

MAX_QUESTION_CHARS = 500


@dataclass(frozen=True, slots=True)
class Answer:
    text: str  # plain text, already sanitised
    citations: tuple[str, ...]  # asset IDs the answer cites, all among the sources
    grounded: bool  # False: ``text`` is the fixed not-found answer
    sources: int  # images whose text was given to the model
    rankers: tuple[str, ...]  # which retrieval rankers ran


class RagService:
    def __init__(
        self,
        assets: AssetService,
        search: SearchService,
        provider: LlmProvider | None,
        settings: RagSettings,
        max_output_tokens: int,
    ) -> None:
        self._assets = assets
        self._search = search
        self._provider = provider
        self._settings = settings
        self._max_output_tokens = max_output_tokens
        self._slots = threading.BoundedSemaphore(settings.max_concurrent)

    def ask(self, caller: Caller, question: str) -> Answer:
        """Answer from the caller's ready images. 503 ``unavailable`` without an LLM (or when
        it fails), 503 ``busy`` when ``max_concurrent`` answers are already running."""
        owner = caller.principal.require_owner(Scope.ASK)
        question = question.strip()
        if not 1 <= len(question) <= MAX_QUESTION_CHARS:
            raise SightGuardError(
                ErrorCode.INVALID_REQUEST, f"question must be 1-{MAX_QUESTION_CHARS} chars"
            )
        if self._provider is None:
            raise SightGuardError(ErrorCode.UNAVAILABLE, "no language model is configured")
        if not self._slots.acquire(blocking=False):
            log_event("rag_busy", logging.WARNING, key_id=caller.principal.key_id)
            raise SightGuardError(ErrorCode.BUSY, "too many questions in progress; retry shortly")
        try:
            with span("rag.ask"):
                return self._answer(caller, owner, question, self._provider)
        finally:
            self._slots.release()

    def _answer(self, caller: Caller, owner: str, question: str, provider: LlmProvider) -> Answer:
        started = time.perf_counter()
        with span("rag.retrieve"):
            hits, sources, rankers = self._retrieve(caller, owner, question)
        completion: Completion | None = None
        checked: CheckedAnswer = not_found()
        if sources:
            messages = build_messages(question, sources)
            completion = provider.complete(messages, self._max_output_tokens)
            checked = check(completion.text, frozenset(s.asset_id for s in sources))
        trace.get_current_span().set_attributes(
            {
                "sightguard.rag.sources": len(sources),
                "sightguard.rag.citations": len(checked.citations),
                "sightguard.rag.invalid_citations": checked.invalid_citations,
                "sightguard.rag.grounded": checked.grounded,
            }
        )
        log_event(
            "rag_ask",
            key_id=caller.principal.key_id,
            model=provider.model,
            rankers=",".join(rankers),
            retrieved=len(hits),
            sources=len(sources),
            citations=len(checked.citations),
            invalid_citations=checked.invalid_citations,
            grounded=checked.grounded,
            prompt_tokens=completion.prompt_tokens if completion else None,
            output_tokens=completion.output_tokens if completion else None,
            duration_ms=round((time.perf_counter() - started) * 1000, 1),
        )
        return Answer(checked.text, checked.citations, checked.grounded, len(sources), rankers)

    def _retrieve(
        self, caller: Caller, owner: str, question: str
    ) -> tuple[list[SearchHit], list[Source], tuple[str, ...]]:
        """Best-first hits, their OCR text fitted to the budget, and the rankers that ran."""
        vector = self._search.embed(question)  # before the transaction: inference is slow
        rankers = (VECTOR, KEYWORD) if vector is not None else (KEYWORD,)
        request = SearchRequest(query=question, limit=self._settings.top_k, match_any=True)
        with self._assets.audited(caller, "rag.ask", owner, None) as conn:
            hits = self._search.rank(conn, owner, request, vector)
            texts = SearchIndexRepository(conn).ocr_texts(owner, [h.asset.id for h in hits])
        sources = fit_sources(
            [Source(h.asset.id, texts.get(h.asset.id, "")) for h in hits],
            self._settings.max_source_chars,
            self._settings.max_context_chars,
        )
        return hits, sources, rankers
