-- 0007: web accounts (M10). Passwordless sign-in by emailed one-time link, server-side sessions,
-- and API keys that signed-in users create for themselves.
-- Secrets are never stored: login tokens and session secrets are kept as SHA-256 digests only.

CREATE TABLE users (
    id          text PRIMARY KEY CHECK (id ~ '^[0-7][0-9A-HJKMNP-TV-Z]{25}$'),
    owner_id    text NOT NULL UNIQUE REFERENCES owners (id),
    email       text NOT NULL UNIQUE CHECK (email = lower(email) AND length(email) <= 254),
    created_at  timestamptz NOT NULL DEFAULT now(),
    disabled_at timestamptz  -- set by an operator; a disabled user is refused everywhere
);

CREATE TABLE login_tokens (
    token_hash text PRIMARY KEY CHECK (token_hash ~ '^[0-9a-f]{64}$'),
    email      text NOT NULL CHECK (email = lower(email) AND length(email) <= 254),
    created_at timestamptz NOT NULL DEFAULT now(),
    expires_at timestamptz NOT NULL,
    used_at    timestamptz
);
CREATE INDEX login_tokens_expires_idx ON login_tokens (expires_at);  -- retention sweeps (M13)

CREATE TABLE sessions (
    id          text PRIMARY KEY CHECK (id ~ '^[0-7][0-9A-HJKMNP-TV-Z]{25}$'),
    user_id     text NOT NULL REFERENCES users (id),
    secret_hash text NOT NULL CHECK (secret_hash ~ '^[0-9a-f]{64}$'),
    created_at  timestamptz NOT NULL DEFAULT now(),
    expires_at  timestamptz NOT NULL
);
CREATE INDEX sessions_user_idx ON sessions (user_id);

-- A label the user picks for each key they create ("laptop CLI"); admin-created keys have none.
ALTER TABLE api_keys ADD COLUMN name text CHECK (name ~ '^[A-Za-z0-9 _.-]{1,40}$');

-- Least privilege: column-level UPDATE only where a flow needs it; owners and users are never
-- updated or deleted by the API, and the audit log stays append-only.
GRANT INSERT ON owners TO sightguard_app;
GRANT SELECT, INSERT ON users TO sightguard_app;
GRANT SELECT, INSERT ON login_tokens TO sightguard_app;
GRANT UPDATE (used_at) ON login_tokens TO sightguard_app;
GRANT SELECT, INSERT, DELETE ON sessions TO sightguard_app;
GRANT INSERT ON api_keys TO sightguard_app;
GRANT UPDATE (revoked_at) ON api_keys TO sightguard_app;
