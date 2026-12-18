"""The search index on real Postgres + pgvector (M5): the SR-22 gate, cascade delete, and hybrid
search that is owner-scoped (AB7) even on the HNSW path, ready-only, filtered and RRF-fused."""

from __future__ import annotations

import secrets
from collections.abc import Iterator
from datetime import UTC, datetime, timedelta

import psycopg
import pytest
from psycopg import errors

from sightguard.ids import new_ulid
from sightguard.scan.model import ScanReport, Verdict
from sightguard.search.embedder import EMBEDDING_DIM, Embedding, unit_vector
from sightguard.storage.db import Database
from sightguard.storage.repositories import (
    AssetRepository,
    NewAsset,
    OwnerRepository,
    ReadyAsset,
    ScanReportRepository,
)
from sightguard.storage.search import (
    MAX_ANY_TERMS,
    SearchFilters,
    SearchIndexRepository,
    SearchQuery,
    any_terms,
)
from tests.conftest import PgUrls

MODEL = "test-model"
DERIVED = ReadyAsset(4, 4, 10, "c" * 64, None)


@pytest.fixture
def admin(pg: PgUrls) -> Iterator[psycopg.Connection]:
    with psycopg.connect(pg.admin, autocommit=True) as conn:
        yield conn


@pytest.fixture
def app_db(pg: PgUrls) -> Iterator[Database]:
    db = Database(pg.app, pool_size=2)
    db.open()
    yield db
    db.close()


@pytest.fixture
def owner(admin: psycopg.Connection) -> str:
    return OwnerRepository(admin).ensure(f"s-{new_ulid().lower()}")


def vec(*weights: float, model: str = MODEL) -> Embedding:
    """A unit vector with the given leading components (the rest zero)."""
    padded = [*weights, *([0.0] * (EMBEDDING_DIM - len(weights)))]
    return Embedding(model, unit_vector(padded))


def report(risk: float = 0.0, verdict: Verdict = Verdict.CLEAN) -> ScanReport:
    return ScanReport(risk, verdict, (), "rules-test;ocr=fake;classifier=none")


def received(admin: psycopg.Connection, owner: str) -> str:
    record, _ = AssetRepository(admin).create(
        owner, NewAsset(new_ulid(), secrets.token_hex(32), "png"), max_assets=10_000
    )
    return record.id


def pending(
    admin: psycopg.Connection,
    owner: str,
    embedding: Embedding | None = None,
    text: str = "",
    risk: float = 0.0,
) -> str:
    """The worker's finishing transaction for a clean asset, before it marks the asset ready."""
    asset_id = received(admin, owner)
    ScanReportRepository(admin).insert(owner, asset_id, report(risk))
    SearchIndexRepository(admin).insert(owner, asset_id, text, embedding)
    return asset_id


def indexed(
    admin: psycopg.Connection,
    owner: str,
    embedding: Embedding | None = None,
    text: str = "",
    risk: float = 0.0,
) -> str:
    """A clean asset, indexed and ready."""
    asset_id = pending(admin, owner, embedding, text, risk)
    AssetRepository(admin).mark_ready(owner, asset_id, DERIVED)
    return asset_id


def search(db: Database, owner: str, **query: object) -> list[str]:
    with db.transaction() as conn:
        hits = SearchIndexRepository(conn).search(owner, SearchQuery(**query))  # type: ignore[arg-type]
    return [h.asset.id for h in hits]


# --- the index and its gate -----------------------------------------------------------------


def test_only_assets_with_a_clean_report_can_be_indexed(
    admin: psycopg.Connection, owner: str
) -> None:
    unscanned = received(admin, owner)
    with pytest.raises(errors.CheckViolation, match="clean scan report"):
        SearchIndexRepository(admin).insert(owner, unscanned, "text", None)
    quarantined = received(admin, owner)
    ScanReportRepository(admin).insert(owner, quarantined, report(0.9, Verdict.QUARANTINED))
    with pytest.raises(errors.CheckViolation, match="clean scan report"):  # SR-22
        SearchIndexRepository(admin).insert(owner, quarantined, "text", vec(1.0))


def test_index_row_must_belong_to_the_assets_owner(admin: psycopg.Connection, owner: str) -> None:
    asset_id = received(admin, owner)
    ScanReportRepository(admin).insert(owner, asset_id, report())
    other = OwnerRepository(admin).ensure(f"s-{new_ulid().lower()}")
    with pytest.raises(errors.CheckViolation):  # gate: no clean report for (asset, other)
        SearchIndexRepository(admin).insert(other, asset_id, "", None)


def test_vector_and_model_come_together(admin: psycopg.Connection, owner: str) -> None:
    asset_id = received(admin, owner)
    ScanReportRepository(admin).insert(owner, asset_id, report())
    with pytest.raises(errors.CheckViolation):
        admin.execute(
            "INSERT INTO search_index (asset_id, owner_id, embedding_model) VALUES (%s, %s, 'm')",
            (asset_id, owner),
        )


def test_deleting_an_asset_deletes_its_vector_and_text(
    app_db: Database, admin: psycopg.Connection, owner: str
) -> None:
    asset_id = indexed(admin, owner, vec(1.0), "secret plans")
    with app_db.transaction() as conn:
        assert AssetRepository(conn).delete(owner, asset_id)
    row = admin.execute("SELECT count(*) FROM search_index WHERE asset_id = %s", (asset_id,))
    assert row.fetchone() == (0,)  # SR-31: no orphaned vectors


def test_search_scope_is_allowed_on_keys(admin: psycopg.Connection, owner: str) -> None:
    admin.execute(
        "INSERT INTO api_keys (id, owner_id, key_hash, scopes) VALUES (%s, %s, %s, %s)",
        (secrets.token_hex(6), owner, "a" * 64, ["search"]),
    )


# --- hybrid search --------------------------------------------------------------------------


def test_vector_search_ranks_by_cosine_similarity(
    app_db: Database, admin: psycopg.Connection, owner: str
) -> None:
    far = indexed(admin, owner, vec(0.0, 1.0))
    near = indexed(admin, owner, vec(1.0, 0.1))
    nearest = indexed(admin, owner, vec(1.0, 0.0))
    assert search(app_db, owner, vector=vec(1.0)) == [nearest, near, far]


def test_min_similarity_drops_distant_vector_hits_but_not_keyword_hits(
    app_db: Database, admin: psycopg.Connection, owner: str
) -> None:
    near = indexed(admin, owner, vec(1.0, 0.1))  # cosine ~0.995
    indexed(admin, owner, vec(0.2, 1.0))  # cosine ~0.196: nearest-but-one, still unrelated
    worded = indexed(admin, owner, vec(0.0, 1.0), "zebra crossing")  # cosine 0
    assert search(app_db, owner, vector=vec(1.0), min_similarity=0.26) == [near]
    both = search(app_db, owner, text="zebra", vector=vec(1.0), min_similarity=0.26)
    assert set(both) == {near, worded}  # the floor never hides a word match
    assert search(app_db, owner, vector=vec(0.0, 0.0, 1.0), min_similarity=0.26) == []


def test_keyword_search_uses_stemmed_ocr_text(
    app_db: Database, admin: psycopg.Connection, owner: str
) -> None:
    goals = indexed(admin, owner, None, "Sprint goals for the quarter")
    indexed(admin, owner, None, "Lunch menu")
    assert search(app_db, owner, text="sprint goal") == [goals]
    assert search(app_db, owner, text="dinner") == []


def test_keyword_query_syntax_is_data_not_sql(
    app_db: Database, admin: psycopg.Connection, owner: str
) -> None:
    indexed(admin, owner, None, "harmless")
    for hostile in ["'; DROP TABLE assets; --", "a & | ! ( ) :*", '"unterminated', "\x00"[:0]]:
        assert search(app_db, owner, text=hostile) == []


def test_rrf_puts_items_found_by_both_rankers_first(
    app_db: Database, admin: psycopg.Connection, owner: str
) -> None:
    vector_only = indexed(admin, owner, vec(1.0, 0.0), "unrelated")
    both = indexed(admin, owner, vec(1.0, 0.2), "whiteboard, whiteboard sprint")
    keyword_only = indexed(admin, owner, vec(0.0, 1.0), "whiteboard sprint")
    with app_db.transaction() as conn:
        hits = SearchIndexRepository(conn).search(
            owner, SearchQuery(text="whiteboard", vector=vec(1.0))
        )
    assert [h.asset.id for h in hits] == [both, keyword_only, vector_only]
    assert [(h.vector_rank, h.keyword_rank) for h in hits] == [(2, 1), (3, 2), (1, None)]
    assert hits[0].score == pytest.approx(1 / (60 + 2) + 1 / (60 + 1))


def test_similar_to_uses_the_stored_vector_and_excludes_itself(
    app_db: Database, admin: psycopg.Connection, owner: str
) -> None:
    source = indexed(admin, owner, vec(1.0, 0.0))
    twin = indexed(admin, owner, vec(1.0, 0.05))
    other = indexed(admin, owner, vec(0.0, 1.0))
    assert search(app_db, owner, similar_to=source, model=MODEL) == [twin, other]


def test_vectors_of_another_model_are_not_compared(
    app_db: Database, admin: psycopg.Connection, owner: str
) -> None:
    indexed(admin, owner, vec(1.0, model="old-model"))
    current = indexed(admin, owner, vec(0.0, 1.0))
    assert search(app_db, owner, vector=vec(1.0)) == [current]


def test_only_ready_assets_are_returned(
    app_db: Database, admin: psycopg.Connection, owner: str
) -> None:
    pending(admin, owner, vec(1.0), "invoice")  # mid-transaction state in the worker
    ready = indexed(admin, owner, vec(0.5, 0.5), "invoice")
    assert search(app_db, owner, vector=vec(1.0), text="invoice") == [ready]


def test_filters_apply_before_ranking(
    app_db: Database, admin: psycopg.Connection, owner: str
) -> None:
    old = indexed(admin, owner, vec(1.0), risk=0.1)
    risky = indexed(admin, owner, vec(1.0, 0.1), risk=0.4)
    fresh = indexed(admin, owner, vec(0.1, 1.0), risk=0.1)
    admin.execute("UPDATE assets SET created_at = now() - interval '30 days' WHERE id = %s", (old,))
    week_ago = datetime.now(UTC) - timedelta(days=7)
    assert search(app_db, owner, vector=vec(1.0), limit=1) == [old]
    assert search(
        app_db, owner, vector=vec(1.0), filters=SearchFilters(created_after=week_ago), limit=1
    ) == [risky]
    assert search(
        app_db,
        owner,
        vector=vec(1.0),
        filters=SearchFilters(created_after=week_ago, max_risk=0.2),
        limit=1,
    ) == [fresh]
    assert search(
        app_db, owner, vector=vec(1.0), filters=SearchFilters(created_before=week_ago)
    ) == [old]


def test_search_never_crosses_owners_even_on_the_hnsw_path(
    admin: psycopg.Connection, owner: str
) -> None:
    """AB7 + filtered-ANN underfill: the other owner has many closer vectors. With the owner
    index and sequential scans out of the way the HNSW index is the only path, and iterative
    scans still find every one of our rows and none of theirs."""
    other = OwnerRepository(admin).ensure(f"s-{new_ulid().lower()}")
    theirs = {indexed(admin, other, vec(1.0, i / 1000), "shared words") for i in range(300)}
    mine = [indexed(admin, owner, vec(0.0, 1.0, i / 10), "shared words") for i in range(5)]
    admin.execute("ANALYZE search_index")
    probe = "[" + ",".join(["1"] + ["0"] * (EMBEDDING_DIM - 1)) + "]"
    hits, plan, stolen = [], [], []
    with admin.transaction():  # rolled back below: the index drop is only for this test
        admin.execute("DROP INDEX search_index_owner_idx")
        admin.execute("SET LOCAL enable_seqscan = off")
        index = SearchIndexRepository(admin)
        hits = index.search(owner, SearchQuery(vector=vec(1.0), text="shared", limit=50))
        plan = admin.execute(
            "EXPLAIN SELECT asset_id FROM search_index WHERE owner_id = %s "
            "ORDER BY embedding <=> %s::vector LIMIT 10",
            (owner, probe),
        ).fetchall()
        stolen = index.search(owner, SearchQuery(similar_to=next(iter(theirs)), model=MODEL))
        raise psycopg.Rollback  # exits the block, undoing the DROP INDEX
    found = {h.asset.id for h in hits}
    assert found == set(mine)
    assert not found & theirs
    assert "search_index_embedding_idx" in str(plan)  # the HNSW path was the one exercised
    assert stolen == []  # another owner's asset is not a usable query vector


def test_embedding_model_is_owner_scoped_and_ready_only(
    app_db: Database, admin: psycopg.Connection, owner: str
) -> None:
    with_vector = indexed(admin, owner, vec(1.0))
    text_only = indexed(admin, owner, None, "words")
    unfinished = pending(admin, owner, vec(1.0))
    with app_db.transaction() as conn:
        index = SearchIndexRepository(conn)
        assert index.embedding_model(owner, with_vector) == MODEL
        assert index.embedding_model(owner, text_only) is None
        assert index.embedding_model(owner, unfinished) is None
        assert index.embedding_model(new_ulid(), with_vector) is None


@pytest.mark.parametrize(
    "query",
    [
        SearchQuery(),
        SearchQuery(vector=vec(1.0), similar_to=new_ulid()),
        SearchQuery(similar_to=new_ulid()),
    ],
)
def test_malformed_queries_are_programming_errors(
    app_db: Database, owner: str, query: SearchQuery
) -> None:
    with pytest.raises(ValueError, match=r"search|exclusive|model"), app_db.transaction() as conn:
        SearchIndexRepository(conn).search(owner, query)


# --- RAG retrieval (M6) ---------------------------------------------------------------------


def test_match_any_finds_rows_with_some_of_the_words(
    admin: psycopg.Connection, app_db: Database, owner: str
) -> None:
    both = indexed(admin, owner, text="quarterly report due friday")
    one = indexed(admin, owner, text="report template")
    indexed(admin, owner, text="lunch menu")
    question = "When is the quarterly report due for finance?"
    assert search(app_db, owner, text=question) == []  # every word: no image has them all
    assert search(app_db, owner, text=question, match_any=True) == [both, one]


@pytest.mark.parametrize(
    "text", ["or or or", '"unbalanced -quote', "!!! ???", "", "x " * 100, "drop table; --"]
)
def test_match_any_survives_odd_questions(
    admin: psycopg.Connection, app_db: Database, owner: str, text: str
) -> None:
    indexed(admin, owner, text="table notes")
    search(app_db, owner, text=text, match_any=True)  # never a syntax error


def test_any_terms_keeps_only_words_and_caps_them() -> None:
    assert any_terms('What\'s "due" (by) -Friday?') == "What or s or due or by or Friday"
    assert any_terms("w " * 100).count(" or ") == MAX_ANY_TERMS - 1


def test_ocr_texts_are_owner_scoped_and_ready_only(
    admin: psycopg.Connection, app_db: Database, owner: str
) -> None:
    mine = indexed(admin, owner, text="my words")
    not_ready = pending(admin, owner, text="still working")
    other = OwnerRepository(admin).ensure(f"s-{new_ulid().lower()}")
    theirs = indexed(admin, other, text="their words")
    with app_db.transaction() as conn:
        texts = SearchIndexRepository(conn).ocr_texts(owner, [mine, not_ready, theirs])
    assert texts == {mine: "my words"}
