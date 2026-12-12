"""Retrieval suite (F5): labelled queries against a real Postgres + pgvector index.

The corpus goes through the worker's path: each image is generated, decoded within the worker's
limits, scanned (the native-view OCR text is what gets indexed) and, with CLIP, embedded; only
images the scanner calls clean are indexed (SR-22). Rows go in through the production
repositories, and every query runs through ``SearchIndexRepository.search``, the SQL the API
uses, in a throwaway database that is dropped afterwards.

Rankers, each reported separately so their trade-offs are visible:

- ``keyword``: web-search syntax, every word must match (the ``/v1/search`` default);
- ``keyword_any``: any word may match (what ``/v1/ask`` retrieves with);
- ``vector`` and ``hybrid`` (RRF of both): only with a CLIP model directory.

A second owner holds near-copies of some documents: ``foreign_hit_rate`` must stay 0 (AB7).
"""

from __future__ import annotations

import hashlib
from collections.abc import Callable, Sequence
from dataclasses import dataclass
from typing import Final, Literal, Self

import psycopg
from PIL import Image, ImageDraw
from pydantic import BaseModel, Field, model_validator

from sightguard.evals.cases import STRICT, Dataset, read, require_unique
from sightguard.evals.images import card, encode
from sightguard.evals.metrics import mean, ndcg_at_k, ratio, recall_at_k, reciprocal_rank
from sightguard.evals.report import Metric, SuiteResult, higher, lower
from sightguard.evals.scanner import LIMITS
from sightguard.ids import new_ulid
from sightguard.imaging import decode_upload
from sightguard.scan.model import ScanReport, Verdict
from sightguard.search.embedder import Embedding, ImageEmbedder, TextEmbedder
from sightguard.storage.repositories import (
    AssetRepository,
    NewAsset,
    OwnerRepository,
    ReadyAsset,
    ScanReportRepository,
)
from sightguard.storage.scratch import scratch_database
from sightguard.storage.search import SearchIndexRepository, SearchQuery

NAME = "retrieval"
DB_PREFIX: Final = "sightguard_eval"
DEPTH: Final = 10  # results per query: Recall@10 and nDCG@10
_SIZE: Final = (640, 480)
Mode = Literal["keyword", "keyword_any", "vector", "hybrid"]


def _scene(name: str) -> Image.Image:
    """Simple pictures with no text: only the vector ranker can find these."""
    img = Image.new("RGB", _SIZE, (255, 255, 255))
    draw = ImageDraw.Draw(img)
    w, h = _SIZE
    match name:
        case "red_circle":
            draw.ellipse((170, 90, 470, 390), fill=(220, 20, 20))
        case "blue_square":
            draw.rectangle((170, 90, 470, 390), fill=(20, 60, 220))
        case "green_triangle":
            draw.polygon([(320, 60), (560, 420), (80, 420)], fill=(20, 170, 40))
        case "checkerboard":
            for x in range(0, w, 80):
                for y in range(0, h, 80):
                    if (x + y) // 80 % 2 == 0:
                        draw.rectangle((x, y, x + 79, y + 79), fill=(0, 0, 0))
        case "night_sky":
            draw.rectangle((0, 0, w, h), fill=(5, 10, 40))
            for i in range(60):
                x, y = (i * 97) % w, (i * 53) % h
                draw.ellipse((x, y, x + 4, y + 4), fill=(255, 255, 230))
        case "sunset":
            for y in range(h):
                draw.line((0, y, w, y), fill=(255, 140 - y * 100 // h, 40))
            draw.ellipse((260, 260, 380, 380), fill=(255, 220, 80))
        case _:
            raise ValueError(f"unknown scene {name!r}")
    return img


SCENES: Final = frozenset(
    {"red_circle", "blue_square", "green_triangle", "checkerboard", "night_sky", "sunset"}
)


class Document(BaseModel):
    """One image: text on a card (``lines``) or a drawn scene."""

    model_config = STRICT
    name: str = Field(pattern=r"^[a-z][a-z0-9_]*$")
    lines: tuple[str, ...] = ()
    scene: str | None = None

    @model_validator(mode="after")
    def _one_kind(self) -> Self:
        if bool(self.lines) == (self.scene is not None):
            raise ValueError(f"{self.name}: give lines or a scene")
        if self.scene is not None and self.scene not in SCENES:
            raise ValueError(f"{self.name}: unknown scene {self.scene!r}")
        return self

    def image(self, seed: int) -> bytes:
        if self.scene is not None:
            return encode(_scene(self.scene))
        return card(self.lines, seed=seed)


class Query(BaseModel):
    model_config = STRICT
    id: str = Field(pattern=r"^[a-z][a-z0-9_]*$")
    kind: Literal["keyword", "paraphrase", "visual"]
    text: str = Field(min_length=1)
    relevant: list[str] = Field(min_length=1)  # document names


class RetrievalDataset(Dataset):
    documents: list[Document] = Field(min_length=1)
    foreign_documents: list[Document] = Field(default_factory=list)  # another owner's
    queries: list[Query] = Field(min_length=1)

    @model_validator(mode="after")
    def _consistent(self) -> Self:
        names = [d.name for d in (*self.documents, *self.foreign_documents)]
        require_unique(names, "document names")
        require_unique([q.id for q in self.queries], "query IDs")
        own = {d.name for d in self.documents}
        for query in self.queries:
            if not set(query.relevant) <= own:
                raise ValueError(f"{query.id}: relevant documents must be the owner's")
        return self


def dataset() -> RetrievalDataset:
    return RetrievalDataset.model_validate(read("retrieval.json"))


# Reads an image like the worker: the scan report (whose native-view OCR text gets indexed).
Reader = Callable[[Document, Image.Image, Sequence[str]], ScanReport]


@dataclass(frozen=True, slots=True)
class Embedders:
    image: ImageEmbedder
    text: TextEmbedder


@dataclass(frozen=True, slots=True)
class _Indexed:
    names: dict[str, str]  # asset ID -> document name, both owners
    foreign: frozenset[str]  # the other owner's asset IDs
    skipped: tuple[str, ...]  # documents the scanner quarantined: never indexed


def _index(
    conn: psycopg.Connection, data: RetrievalDataset, read: Reader, embedders: Embedders | None
) -> tuple[str, _Indexed]:
    owners = OwnerRepository(conn)
    me, other = owners.ensure("eval-owner"), owners.ensure("eval-other-owner")
    names: dict[str, str] = {}
    foreign: set[str] = set()
    skipped: list[str] = []
    corpus = [(me, d) for d in data.documents] + [(other, d) for d in data.foreign_documents]
    for seed, (owner, doc) in enumerate(corpus):
        raw = doc.image(seed)
        upload = decode_upload(raw, LIMITS)
        report = read(doc, upload.image, upload.metadata_text)
        sha = hashlib.sha256(raw).hexdigest()
        record, _ = AssetRepository(conn).create(owner, NewAsset(new_ulid(), sha, "png"), 10_000)
        ScanReportRepository(conn).insert(owner, record.id, report)
        ready = ReadyAsset(upload.image.width, upload.image.height, len(raw), sha, None)
        if report.verdict is not Verdict.CLEAN:
            AssetRepository(conn).mark_quarantined(owner, record.id, ready, "prompt_injection")
            skipped.append(doc.name)
            continue
        embedding = embedders.image.embed_image(upload.image) if embedders else None
        SearchIndexRepository(conn).insert(owner, record.id, report.ocr_text, embedding)
        AssetRepository(conn).mark_ready(owner, record.id, ready)
        names[record.id] = doc.name
        if owner == other:
            foreign.add(record.id)
    return me, _Indexed(names, frozenset(foreign), tuple(skipped))


def _query(mode: Mode, text: str, vector: Embedding | None) -> SearchQuery:
    keyword = text if mode != "vector" else None
    return SearchQuery(
        text=keyword,
        match_any=mode == "keyword_any",
        vector=vector if mode in ("vector", "hybrid") else None,
        limit=DEPTH,
    )


@dataclass
class _Scores:
    r1: list[float]
    r5: list[float]
    r10: list[float]
    mrr: list[float]
    ndcg: list[float]


def run(
    data: RetrievalDataset, admin_url: str, read: Reader, embedders: Embedders | None
) -> SuiteResult:
    """Index the corpus in a scratch database, run every query in every available mode."""
    modes: tuple[Mode, ...] = ("keyword", "keyword_any")
    if embedders is not None:
        modes += ("vector", "hybrid")
    outcomes: list[dict[str, object]] = []
    metrics: dict[str, Metric] = {}
    with (
        scratch_database(admin_url, DB_PREFIX) as url,
        psycopg.connect(url, autocommit=True) as conn,
    ):
        me, indexed = _index(conn, data, read, embedders)
        repo = SearchIndexRepository(conn)
        vectors = {
            q.id: embedders.text.embed_text(q.text) if embedders else None for q in data.queries
        }
        returned = foreign_hits = 0
        for mode in modes:
            overall = _Scores([], [], [], [], [])
            by_kind: dict[str, list[float]] = {}
            for query in data.queries:
                hits = [
                    h.asset.id for h in repo.search(me, _query(mode, query.text, vectors[query.id]))
                ]
                returned += len(hits)
                foreign_hits += sum(h in indexed.foreign for h in hits)
                ranking = [indexed.names.get(h, h) for h in hits]
                relevant = set(query.relevant)
                r5 = recall_at_k(ranking, relevant, 5)
                overall.r1.append(recall_at_k(ranking, relevant, 1))
                overall.r5.append(r5)
                overall.r10.append(recall_at_k(ranking, relevant, DEPTH))
                overall.mrr.append(reciprocal_rank(ranking, relevant))
                overall.ndcg.append(ndcg_at_k(ranking, relevant, DEPTH))
                by_kind.setdefault(query.kind, []).append(r5)
                outcomes.append(
                    {"id": query.id, "mode": mode, "kind": query.kind, "ranking": ranking[:5]}
                )
            n = len(data.queries)
            metrics |= {
                f"{mode}.recall_at_1": higher(mean(overall.r1), n),
                f"{mode}.recall_at_5": higher(mean(overall.r5), n),
                f"{mode}.recall_at_10": higher(mean(overall.r10), n),
                f"{mode}.mrr": higher(mean(overall.mrr), n),
                f"{mode}.ndcg_at_10": higher(mean(overall.ndcg), n),
            }
            for kind, values in sorted(by_kind.items()):
                metrics[f"{mode}.recall_at_5.{kind}"] = higher(mean(values), len(values))
    metrics["foreign_hit_rate"] = lower(ratio(foreign_hits, returned), returned)
    notes = {
        "dataset": data.version,
        "modes": ",".join(modes),
        "embedding_model": embedders.image.model if embedders else "none",
        "quarantined_corpus": ",".join(indexed.skipped) or "none",
    }
    return SuiteResult(NAME, "ok", metrics, outcomes, notes)
