-- 0008: retention for sign-in credentials (M11). The ingest worker, which already runs periodic
-- maintenance, deletes login tokens and sessions once they have expired.
-- Least privilege: the worker may see only the expiry column, so it can find expired rows and
-- delete them, but never read a token hash, a session secret hash, a user or an email.

CREATE INDEX sessions_expires_idx ON sessions (expires_at);

GRANT SELECT (expires_at), DELETE ON login_tokens TO sightguard_worker;
GRANT SELECT (expires_at), DELETE ON sessions TO sightguard_worker;
