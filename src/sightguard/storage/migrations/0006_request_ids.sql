-- 0006: request correlation (M9). The request ID is server-generated (a ULID, never a client
-- value); the traceparent is our own upload span, stored so the worker can link its trace to it.
-- Both are nullable: rows written before M9, and CLI actions, have none.

ALTER TABLE audit_events
    ADD COLUMN request_id text CHECK (request_id ~ '^[0-7][0-9A-HJKMNP-TV-Z]{25}$');
CREATE INDEX audit_events_request_id_idx ON audit_events (request_id) WHERE request_id IS NOT NULL;

ALTER TABLE ingest_jobs
    ADD COLUMN request_id  text CHECK (request_id ~ '^[0-7][0-9A-HJKMNP-TV-Z]{25}$'),
    ADD COLUMN traceparent text CHECK (traceparent ~ '^00-[0-9a-f]{32}-[0-9a-f]{16}-[0-9a-f]{2}$');
