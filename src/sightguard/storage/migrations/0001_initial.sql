-- 0001: owners, API keys, assets and an append-only audit log (M2).
-- Runs as the admin (owner) role. The API connects as sightguard_app, granted only what it needs.

DO $$
BEGIN
    IF NOT EXISTS (SELECT FROM pg_roles WHERE rolname = 'sightguard_app') THEN
        CREATE ROLE sightguard_app NOLOGIN;  -- deployments add LOGIN or a member login role
    END IF;
END
$$;

CREATE TABLE owners (
    id         text PRIMARY KEY CHECK (id ~ '^[0-7][0-9A-HJKMNP-TV-Z]{25}$'),
    name       text NOT NULL UNIQUE CHECK (name ~ '^[a-z0-9][a-z0-9_.-]{0,63}$'),
    created_at timestamptz NOT NULL DEFAULT now()
);

CREATE TABLE api_keys (
    id         text PRIMARY KEY CHECK (id ~ '^[0-9a-f]{12}$'),
    owner_id   text NOT NULL REFERENCES owners (id),
    key_hash   text NOT NULL CHECK (key_hash ~ '^[0-9a-f]{64}$'),  -- HMAC(pepper), never the key
    scopes     text[] NOT NULL CHECK (scopes <@ ARRAY['transform', 'assets:read', 'assets:write']),
    created_at timestamptz NOT NULL DEFAULT now(),
    expires_at timestamptz,
    revoked_at timestamptz
);
CREATE INDEX api_keys_owner_idx ON api_keys (owner_id);

CREATE TABLE assets (
    id            text PRIMARY KEY CHECK (id ~ '^[0-7][0-9A-HJKMNP-TV-Z]{25}$'),  -- also the blob key
    owner_id      text NOT NULL REFERENCES owners (id),
    sha256        text NOT NULL CHECK (sha256 ~ '^[0-9a-f]{64}$'),  -- of the upload, for M3 dedupe
    source_format text NOT NULL CHECK (source_format IN ('jpeg', 'png', 'webp')),
    width         integer NOT NULL CHECK (width > 0),
    height        integer NOT NULL CHECK (height > 0),
    size_bytes    integer NOT NULL CHECK (size_bytes > 0),  -- stored PNG
    status        text NOT NULL CHECK (status IN ('received')),  -- M3 adds the pipeline states
    created_at    timestamptz NOT NULL DEFAULT now()
);
-- Every asset query filters by owner first; ULIDs sort by time, so (owner_id, id) serves pages.
CREATE INDEX assets_owner_id_idx ON assets (owner_id, id);

-- No foreign keys: audit rows must outlive the keys, owners and assets they mention.
CREATE TABLE audit_events (
    id        text PRIMARY KEY CHECK (id ~ '^[0-7][0-9A-HJKMNP-TV-Z]{25}$'),
    ts        timestamptz NOT NULL DEFAULT now(),
    action    text NOT NULL,
    outcome   text NOT NULL,
    transport text NOT NULL CHECK (transport IN ('rest', 'grpc', 'cli')),
    key_id    text,
    owner_id  text,
    asset_id  text,
    client_ip inet
);
CREATE INDEX audit_events_owner_ts_idx ON audit_events (owner_id, ts);

-- Append-only for every role, including the table owner (defence in depth on top of grants).
CREATE FUNCTION audit_events_append_only() RETURNS trigger
LANGUAGE plpgsql AS $$
BEGIN
    RAISE EXCEPTION 'audit_events is append-only' USING ERRCODE = 'insufficient_privilege';
END
$$;
CREATE TRIGGER audit_events_no_change BEFORE UPDATE OR DELETE ON audit_events
    FOR EACH ROW EXECUTE FUNCTION audit_events_append_only();
CREATE TRIGGER audit_events_no_truncate BEFORE TRUNCATE ON audit_events
    FOR EACH STATEMENT EXECUTE FUNCTION audit_events_append_only();

-- Least privilege for the API process.
GRANT SELECT ON schema_migrations TO sightguard_app;
GRANT SELECT ON owners, api_keys TO sightguard_app;
GRANT SELECT, INSERT, DELETE ON assets TO sightguard_app;
GRANT INSERT ON audit_events TO sightguard_app;
