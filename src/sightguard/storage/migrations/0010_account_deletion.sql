-- 0010: a user can delete their account and everything it owns (right to erasure).
--
-- One SECURITY DEFINER function does the whole erasure, so the app role gets no DELETE on users,
-- owners, api_keys or agent_runs: it can erase an account only as a unit, never pick rows apart.
-- The function runs as the migration (admin) role with a fixed search_path.
--
-- Erased: the user, its owner, assets (and, by cascade, their jobs, scan reports and search rows),
-- API keys, sessions, sign-in tokens for its email and agent runs. Kept: audit_events, which are
-- append-only security records keyed by the opaque owner ULID and hold no email or content.
--
-- Returns the erased asset IDs so the caller can remove their blob files in the same
-- transaction. Raises object_in_use (55006) while an agent run is active: the run's thread would
-- otherwise write to rows that no longer exist. Locking the owner row first blocks a concurrent
-- upload, key or run from adding rows that reference it.

CREATE FUNCTION delete_user_account(p_user_id text)
RETURNS SETOF text
LANGUAGE plpgsql
SECURITY DEFINER
SET search_path = pg_catalog, public
AS $$
DECLARE
    v_owner text;
    v_email text;
BEGIN
    SELECT u.owner_id, u.email INTO v_owner, v_email FROM users AS u WHERE u.id = p_user_id;
    IF NOT FOUND THEN
        RETURN;
    END IF;
    PERFORM 1 FROM owners AS o WHERE o.id = v_owner FOR UPDATE;
    IF EXISTS (
        SELECT 1 FROM agent_runs AS r
        WHERE r.owner_id = v_owner AND r.status IN ('running', 'awaiting_approval')
    ) THEN
        RAISE EXCEPTION 'an agent run is active' USING ERRCODE = 'object_in_use';
    END IF;

    RETURN QUERY SELECT a.id FROM assets AS a WHERE a.owner_id = v_owner;
    DELETE FROM assets WHERE owner_id = v_owner;
    DELETE FROM agent_runs WHERE owner_id = v_owner;
    DELETE FROM api_keys WHERE owner_id = v_owner;
    DELETE FROM sessions WHERE user_id = p_user_id;
    DELETE FROM login_tokens WHERE email = v_email;
    DELETE FROM users WHERE id = p_user_id;
    DELETE FROM owners WHERE id = v_owner;
END
$$;

-- Functions are executable by PUBLIC by default: only the app role may call this one.
REVOKE ALL ON FUNCTION delete_user_account(text) FROM PUBLIC;
GRANT EXECUTE ON FUNCTION delete_user_account(text) TO sightguard_app;
