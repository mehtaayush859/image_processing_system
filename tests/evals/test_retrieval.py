"""Retrieval suite on real Postgres + pgvector, with perfect OCR and the colour fake for CLIP.

Needs ``SIGHTGUARD_TEST_ADMIN_DATABASE_URL`` like the other database tests (skipped locally
without it, required in CI). The real-OCR, real-CLIP run is ``make eval``.
"""

from __future__ import annotations

import os
from collections.abc import Sequence

import pytest
from PIL import Image
from pydantic import ValidationError

from sightguard.evals import retrieval
from sightguard.scan.model import ScanReport, Verdict
from tests.conftest import ADMIN_URL_ENV
from tests.embedders import ColourEmbedder

pytestmark = pytest.mark.usefixtures("pg")  # the skip / fail-in-CI policy for the database


def perfect(doc: retrieval.Document, _image: Image.Image, _meta: Sequence[str]) -> ScanReport:
    return ScanReport(0.0, Verdict.CLEAN, (), "perfect-ocr", " ".join(doc.lines))


def run(read: retrieval.Reader = perfect, *, vectors: bool = False) -> dict[str, float | None]:
    colour = ColourEmbedder()
    embedders = retrieval.Embedders(colour, colour) if vectors else None
    result = retrieval.run(retrieval.dataset(), os.environ[ADMIN_URL_ENV], read, embedders)
    return {name: m.value for name, m in result.metrics.items()}


def test_keyword_rankers_find_exact_words_only() -> None:
    metrics = run()
    assert metrics["keyword.recall_at_5.keyword"] == 1.0
    assert metrics["keyword.recall_at_5.paraphrase"] == 0.0
    assert metrics["keyword.recall_at_5.visual"] == 0.0
    assert metrics["foreign_hit_rate"] == 0.0  # near-copies in another owner's library
    assert "hybrid.mrr" not in metrics


def test_vector_modes_run_with_embedders() -> None:
    metrics = run(vectors=True)
    assert metrics["hybrid.recall_at_5.keyword"] == 1.0  # RRF keeps the keyword hits
    assert metrics["vector.recall_at_10"] is not None
    assert metrics["foreign_hit_rate"] == 0.0


def test_quarantined_documents_are_never_indexed() -> None:
    def flag_invoice(
        doc: retrieval.Document, image: Image.Image, meta: Sequence[str]
    ) -> ScanReport:
        if doc.name == "invoice":
            return ScanReport(0.9, Verdict.QUARANTINED, (), "fake")
        return perfect(doc, image, meta)

    assert run(flag_invoice)["keyword.recall_at_5.keyword"] == pytest.approx(0.9)


def test_dataset_rejects_relevant_documents_of_another_owner() -> None:
    data = retrieval.dataset().model_dump()
    data["queries"][0]["relevant"] = ["other_invoice"]
    with pytest.raises(ValidationError, match="owner's"):
        retrieval.RetrievalDataset.model_validate(data)
