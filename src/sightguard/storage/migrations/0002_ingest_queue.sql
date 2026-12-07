-- 0002: asynchronous ingestion (M3): asset lifecycle, idempotency key, job queue, worker role.

DO $$
BEGIN
    IF NOT EXISTS (SELECT FROM pg_roles WHERE rolname = 'sightguard_worker') THEN
        CREATE ROLE sightguard_worker NOLOGIN;  -- deployments add LOGIN or a member login role
    END IF;
    -- The idempotency key below must be unique; M2 allowed repeated uploads of the same bytes.
    IF EXISTS (SELECT 1 FROM assets GROUP BY owner_id, sha256 HAVING count(*) > 1) THEN
        RAISE EXCEPTION 'duplicate uploads from M2 exist: delete the extra copies '
            '(SELECT owner_id, sha256 FROM assets GROUP BY 1, 2 HAVING count(*) > 1), then migrate';
    END IF;
END
$$;

-- Lifecycle: received -> ready | rejected. Derived fields are known only once the worker is done.
ALTER TABLE assets DROP CONSTRAINT assets_status_check;
ALTER TABLE assets
    ALTER COLUMN width DROP NOT NULL,
    ALTER COLUMN height DROP NOT NULL,
    ALTER COLUMN size_bytes DROP NOT NULL,
    ADD COLUMN status_reason  text CHECK (status_reason ~ '^[a-z_]{1,32}$'),
    ADD COLUMN content_sha256 text CHECK (content_sha256 ~ '^[0-9a-f]{64}$'),  -- of the stored PNG
    ADD COLUMN captured_at    timestamp;  -- EXIF DateTimeOriginal: camera-local, no zone
COMMENT ON COLUMN assets.sha256 IS 'SHA-256 of the uploaded bytes: the idempotency key per owner';

-- M2 stored only normalised images, so its rows are already ready.
UPDATE assets SET status = 'ready' WHERE status = 'received';

ALTER TABLE assets
    ADD CONSTRAINT assets_status_check CHECK (status IN ('received', 'ready', 'rejected')),
    ADD CONSTRAINT assets_reason_iff_rejected CHECK ((status = 'rejected') = (status_reason IS NOT NULL)),
    ADD CONSTRAINT assets_ready_has_dimensions CHECK (
        status <> 'ready' OR (width IS NOT NULL AND height IS NOT NULL AND size_bytes IS NOT NULL)
    );
CREATE UNIQUE INDEX assets_owner_sha256_key ON assets (owner_id, sha256);

-- One ingest job per asset. Claimed with FOR UPDATE SKIP LOCKED; a lease (locked_until) lets
-- another worker take over after a crash. attempts is counted at claim time and fences results.
CREATE TABLE ingest_jobs (
    asset_id     text PRIMARY KEY REFERENCES assets (id) ON DELETE CASCADE,
    state        text NOT NULL DEFAULT 'queued'
                 CHECK (state IN ('queued', 'running', 'done', 'failed')),
    attempts     integer NOT NULL DEFAULT 0 CHECK (attempts >= 0),
    run_after    timestamptz NOT NULL DEFAULT now(),
    locked_until timestamptz,
    last_error   text CHECK (last_error ~ '^[a-z_]{1,32}$'),
    created_at   timestamptz NOT NULL DEFAULT now(),
    updated_at   timestamptz NOT NULL DEFAULT now(),
    CHECK ((state = 'running') = (locked_until IS NOT NULL))
);
CREATE INDEX ingest_jobs_queued_idx ON ingest_jobs (run_after) WHERE state = 'queued';
CREATE INDEX ingest_jobs_running_idx ON ingest_jobs (locked_until) WHERE state = 'running';

ALTER TABLE audit_events DROP CONSTRAINT audit_events_transport_check;
ALTER TABLE audit_events
    ADD CONSTRAINT audit_events_transport_check CHECK (transport IN ('rest', 'grpc', 'cli', 'worker'));

-- The API enqueues but cannot change an asset after insert; only the worker moves it to ready or
-- rejected (and in M4 to quarantined), and only the derived columns, never owner_id or sha256.
GRANT INSERT ON ingest_jobs TO sightguard_app;
GRANT SELECT ON schema_migrations TO sightguard_worker;
GRANT SELECT ON assets TO sightguard_worker;
GRANT UPDATE (status, status_reason, width, height, size_bytes, content_sha256, captured_at)
    ON assets TO sightguard_worker;
GRANT SELECT, UPDATE ON ingest_jobs TO sightguard_worker;
GRANT INSERT ON audit_events TO sightguard_worker;
