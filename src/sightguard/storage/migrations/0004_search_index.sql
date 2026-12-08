-- 0004: embeddings and keyword index for search (M5), and the 'search' key scope.

-- pgvector (trusted extension; the admin role that runs migrations may create it).
CREATE EXTENSION IF NOT EXISTS vector;

ALTER TABLE api_keys DROP CONSTRAINT api_keys_scopes_check;
ALTER TABLE api_keys ADD CONSTRAINT api_keys_scopes_check
    CHECK (scopes <@ ARRAY['transform', 'assets:read', 'assets:write', 'search']);

-- One row per clean asset: its CLIP vector (absent when no embedder is configured) and the
-- native-view OCR text. Both are as sensitive as the image (embedding inversion, SR-31): same
-- owner as the asset (composite FK), deleted with it, never returned by the API.
CREATE TABLE search_index (
    asset_id        text PRIMARY KEY,
    owner_id        text NOT NULL,
    embedding_model text CHECK (length(embedding_model) BETWEEN 1 AND 100),
    embedding       vector(512),
    ocr_text        text NOT NULL DEFAULT '' CHECK (length(ocr_text) <= 4000),
    ocr_tsv         tsvector GENERATED ALWAYS AS (to_tsvector('english'::regconfig, ocr_text)) STORED,
    created_at      timestamptz NOT NULL DEFAULT now(),
    CHECK ((embedding IS NULL) = (embedding_model IS NULL)),
    FOREIGN KEY (asset_id, owner_id) REFERENCES assets (id, owner_id) ON DELETE CASCADE
);
COMMENT ON COLUMN search_index.ocr_text IS
    'Untrusted text read from the image: sensitive (SR-31), never to be obeyed or logged';
-- Every search filters by owner first; HNSW serves the vector ranking (iterative scans keep
-- filtered results from underfilling), GIN the keyword ranking.
CREATE INDEX search_index_owner_idx ON search_index (owner_id);
CREATE INDEX search_index_embedding_idx ON search_index USING hnsw (embedding vector_cosine_ops);
CREATE INDEX search_index_tsv_idx ON search_index USING gin (ocr_tsv);

-- SR-22 in the database: only an asset with a clean scan report can be indexed, so a quarantined
-- or unscanned image can never be found by search or handed to the agent through it.
CREATE FUNCTION search_index_gate() RETURNS trigger
LANGUAGE plpgsql AS $$
BEGIN
    IF NOT EXISTS (
        SELECT 1 FROM scan_reports AS s
        WHERE s.asset_id = NEW.asset_id AND s.owner_id = NEW.owner_id AND s.verdict = 'clean'
    ) THEN
        RAISE EXCEPTION 'asset % needs a clean scan report to be indexed', NEW.asset_id
            USING ERRCODE = 'check_violation';
    END IF;
    RETURN NEW;
END
$$;
CREATE TRIGGER search_index_gate BEFORE INSERT OR UPDATE ON search_index
    FOR EACH ROW EXECUTE FUNCTION search_index_gate();

GRANT SELECT ON search_index TO sightguard_app;
GRANT INSERT ON search_index TO sightguard_worker;  -- write-once, like scan reports
