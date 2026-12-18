"""SQL for the search index (M5): write a clean asset's vector and OCR text, and hybrid search.

Tenant isolation (SR-13, AB7) works as in ``repositories``: every method takes ``owner_id`` first
and every candidate set is filtered by it *inside* SQL, before ranking, so neither the HNSW index
nor the keyword index can surface another owner's row. Only ``ready`` assets are ever returned
(quarantined ones are never indexed: trigger ``search_index_gate``). Vectors go in as bound
parameters and never come back out (SR-31). The SQL is composed only from static fragments.
"""

from __future__ import annotations

import re
from dataclasses import dataclass, fields
from datetime import datetime

import psycopg
from psycopg import sql

from sightguard.search.embedder import Embedding
from sightguard.storage.repositories import AssetRecord

MAX_ANY_TERMS = 32  # bounds the tsquery built from a natural-language question
_WORD = re.compile(r"\w+")
_ASSET_COLUMNS = sql.SQL(", ").join(sql.Identifier("a", f.name) for f in fields(AssetRecord))
_N_ASSET_COLUMNS = len(fields(AssetRecord))

# Shared by both rankers: owner first, ready only, then the caller's filters.
_CANDIDATES_FROM = sql.SQL(
    "FROM search_index AS s "
    "JOIN assets AS a ON a.id = s.asset_id AND a.owner_id = s.owner_id "
    "JOIN scan_reports AS r ON r.asset_id = s.asset_id AND r.owner_id = s.owner_id "
)
_CANDIDATES_WHERE = sql.SQL(
    "WHERE s.owner_id = %(owner)s AND a.status = 'ready' "
    "AND (%(after)s::timestamptz IS NULL OR a.created_at >= %(after)s::timestamptz) "
    "AND (%(before)s::timestamptz IS NULL OR a.created_at < %(before)s::timestamptz) "
    "AND (%(max_risk)s::float8 IS NULL OR r.risk_score <= %(max_risk)s::float8) "
)
_QUERY_VECTOR = sql.SQL("%(vector)s::vector")
_ASSET_VECTOR = sql.SQL(  # the caller's own asset, owner-scoped like everything else
    "(SELECT t.embedding FROM search_index AS t "
    "WHERE t.owner_id = %(owner)s AND t.asset_id = %(similar_to)s)"
)
_VECTOR_RANKS = sql.SQL(
    "vector_ranks AS ("
    " SELECT asset_id, row_number() OVER (ORDER BY distance, asset_id) AS rank FROM ("
    "  SELECT s.asset_id, s.embedding <=> {target} AS distance {from_} {where_}"
    "  AND s.embedding_model = %(model)s AND {target} IS NOT NULL"
    "  AND (%(similar_to)s::text IS NULL OR s.asset_id <> %(similar_to)s::text)"
    "  ORDER BY distance LIMIT %(candidates)s) AS nearest"
    # The relevance floor filters the nearest few, so the HNSW scan stays bounded.
    " WHERE %(max_distance)s::float8 IS NULL OR distance <= %(max_distance)s::float8)"
)
_KEYWORD_RANKS = sql.SQL(
    "keyword_ranks AS ("
    " SELECT asset_id, row_number() OVER (ORDER BY score DESC, asset_id) AS rank FROM ("
    "  SELECT s.asset_id, ts_rank_cd(s.ocr_tsv, q.query) AS score {from_}"
    "  CROSS JOIN websearch_to_tsquery('english', %(text)s) AS q(query) {where_}"
    "  AND s.ocr_tsv @@ q.query"
    "  ORDER BY score DESC, s.asset_id LIMIT %(candidates)s) AS matched)"
)
_VECTOR_ROWS = sql.SQL("SELECT asset_id, rank, rank AS vector_rank, NULL::bigint AS keyword_rank ")
_KEYWORD_ROWS = sql.SQL("SELECT asset_id, rank, NULL::bigint AS vector_rank, rank AS keyword_rank ")
# Reciprocal rank fusion: only ranks count, so cosine distance and ts_rank need no calibration.
_FUSED = sql.SQL(
    "SELECT {columns}, f.score, f.vector_rank, f.keyword_rank FROM ("
    " SELECT asset_id, sum(1.0::float8 / (%(rrf_k)s + rank)) AS score,"
    " max(vector_rank) AS vector_rank, max(keyword_rank) AS keyword_rank"
    " FROM ({ranked}) AS ranked GROUP BY asset_id) AS f "
    "JOIN assets AS a ON a.id = f.asset_id AND a.owner_id = %(owner)s "
    "ORDER BY f.score DESC, a.id DESC LIMIT %(limit)s"
)


@dataclass(frozen=True, slots=True)
class SearchFilters:
    created_after: datetime | None = None
    created_before: datetime | None = None
    max_risk: float | None = None  # scan risk score, 0..1


@dataclass(frozen=True, slots=True)
class SearchQuery:
    """What to rank by. At least one of ``text``, ``vector`` and ``similar_to`` is set.

    ``vector`` and ``similar_to`` are mutually exclusive; both rank by cosine distance among
    rows embedded by ``model``. ``similar_to`` is itself left out of the results.
    """

    text: str | None = None  # keyword ranking, web-search syntax
    match_any: bool = False  # keywords: rank rows with any word of ``text``, not all of them
    vector: Embedding | None = None  # vector ranking from an embedded query
    similar_to: str | None = None  # vector ranking from one of the owner's assets
    model: str | None = None  # required with similar_to (with vector it is vector.model)
    # Vector hits less similar than this (cosine) are dropped: nearest is not always near.
    min_similarity: float | None = None
    filters: SearchFilters = SearchFilters()
    limit: int = 10
    candidates: int = 100  # per ranker, before fusion
    rrf_k: int = 60
    statement_timeout_ms: int = 2000


@dataclass(frozen=True, slots=True)
class SearchHit:
    asset: AssetRecord
    score: float
    vector_rank: int | None  # 1-based; None if this ranker did not find it
    keyword_rank: int | None


def any_terms(text: str) -> str:
    """``text`` as a web-search query matching *any* of its words (at most ``MAX_ANY_TERMS``).

    ``websearch_to_tsquery`` ANDs plain words, so a question like "when is the report due"
    would only match images containing every word. Only word characters survive, so the result
    holds no quotes or operators except our ``or``; stop words are dropped by Postgres.
    """
    return " or ".join(_WORD.findall(text)[:MAX_ANY_TERMS])


def _vector_literal(embedding: Embedding) -> str:
    return "[" + ",".join(format(v, ".9g") for v in embedding.vector) + "]"


class SearchIndexRepository:
    """Index rows. Only the worker can insert them, and only for assets with a clean report."""

    def __init__(self, conn: psycopg.Connection) -> None:
        self._conn = conn

    def insert(
        self, owner_id: str, asset_id: str, ocr_text: str, embedding: Embedding | None
    ) -> None:
        self._conn.execute(
            "INSERT INTO search_index (asset_id, owner_id, embedding_model, embedding, ocr_text) "
            "VALUES (%s, %s, %s, %s::vector, %s)",
            (
                asset_id,
                owner_id,
                embedding.model if embedding else None,
                _vector_literal(embedding) if embedding else None,
                ocr_text,
            ),
        )

    def embedding_model(self, owner_id: str, asset_id: str) -> str | None:
        """The model of the owner's asset's vector, or None if it has none (not indexed yet,
        indexed without an embedder, or not ready). Never the vector itself."""
        row = self._conn.execute(
            "SELECT s.embedding_model FROM search_index AS s "
            "JOIN assets AS a ON a.id = s.asset_id AND a.owner_id = s.owner_id "
            "WHERE s.owner_id = %s AND s.asset_id = %s AND a.status = 'ready'",
            (owner_id, asset_id),
        ).fetchone()
        return None if row is None else row[0]

    def ocr_texts(self, owner_id: str, asset_ids: list[str]) -> dict[str, str]:
        """The indexed OCR text of the owner's ready assets among ``asset_ids`` (for RAG).

        Untrusted text from the images: callers must wrap it as data, never log it (SR-20/40).
        """
        rows = self._conn.execute(
            "SELECT s.asset_id, s.ocr_text FROM search_index AS s "
            "JOIN assets AS a ON a.id = s.asset_id AND a.owner_id = s.owner_id "
            "WHERE s.owner_id = %s AND s.asset_id = ANY(%s) AND a.status = 'ready'",
            (owner_id, asset_ids),
        ).fetchall()
        return dict(rows)

    def search(self, owner_id: str, query: SearchQuery) -> list[SearchHit]:
        """Hybrid search over the owner's ready assets, best first (one statement)."""
        if query.vector is not None and query.similar_to is not None:
            raise ValueError("vector and similar_to are mutually exclusive")
        model = query.vector.model if query.vector else query.model
        by_vector = query.vector is not None or query.similar_to is not None
        if by_vector and model is None:
            raise ValueError("similar_to needs the model of the stored vectors")
        if not by_vector and query.text is None:
            raise ValueError("nothing to search by")
        ctes, ranked = [], []
        if by_vector:
            target = _QUERY_VECTOR if query.vector else _ASSET_VECTOR
            ctes.append(
                _VECTOR_RANKS.format(
                    target=target, from_=_CANDIDATES_FROM, where_=_CANDIDATES_WHERE
                )
            )
            ranked.append(_VECTOR_ROWS + sql.SQL("FROM vector_ranks"))
        if query.text is not None:
            ctes.append(_KEYWORD_RANKS.format(from_=_CANDIDATES_FROM, where_=_CANDIDATES_WHERE))
            ranked.append(_KEYWORD_ROWS + sql.SQL("FROM keyword_ranks"))
        statement = sql.SQL("WITH {ctes} {fused}").format(
            ctes=sql.SQL(", ").join(ctes),
            fused=_FUSED.format(columns=_ASSET_COLUMNS, ranked=sql.SQL(" UNION ALL ").join(ranked)),
        )
        params = {
            "owner": owner_id,
            "text": any_terms(query.text) if query.text and query.match_any else query.text,
            "vector": _vector_literal(query.vector) if query.vector else None,
            "similar_to": query.similar_to,
            "model": model,
            "after": query.filters.created_after,
            "before": query.filters.created_before,
            "max_risk": query.filters.max_risk,
            "candidates": query.candidates,
            "max_distance": None if query.min_similarity is None else 1.0 - query.min_similarity,
            "rrf_k": query.rrf_k,
            "limit": query.limit,
        }
        self._configure(query)
        rows = self._conn.execute(statement, params).fetchall()
        return [
            SearchHit(
                AssetRecord(*row[:_N_ASSET_COLUMNS]),
                float(row[_N_ASSET_COLUMNS]),
                row[_N_ASSET_COLUMNS + 1],
                row[_N_ASSET_COLUMNS + 2],
            )
            for row in rows
        ]

    def _configure(self, query: SearchQuery) -> None:
        """Per-transaction settings: bound the statement, and let HNSW keep scanning until
        enough rows pass the owner filter (pgvector >= 0.8 iterative scans), in exact order."""
        for name, value in (
            ("statement_timeout", str(query.statement_timeout_ms)),
            ("hnsw.ef_search", str(query.candidates)),
            ("hnsw.iterative_scan", "strict_order"),
        ):
            self._conn.execute("SELECT set_config(%s, %s, true)", (name, value))
