-- 0011: invite-only sign-up, access requests and audit retention (M13b).
--
-- invites: addresses the operator let in. A first sign-in creates the account only while the
-- address is invited, and deletes the invite in the same transaction (no lingering email).
-- access_requests: addresses that asked to sign in without an account or invite; one row each,
-- deleted by the worker once older than the configured retention.
-- Least privilege: the app reads and consumes invites and records requests; only the admin role
-- (the operator's CLI) creates invites or lists requests' history beyond that.

CREATE TABLE invites (
    email      text PRIMARY KEY CHECK (email = lower(email) AND length(email) <= 254),
    created_at timestamptz NOT NULL DEFAULT now()
);

CREATE TABLE access_requests (
    email              text PRIMARY KEY CHECK (email = lower(email) AND length(email) <= 254),
    first_requested_at timestamptz NOT NULL DEFAULT now(),
    last_requested_at  timestamptz NOT NULL DEFAULT now()
);
CREATE INDEX access_requests_last_idx ON access_requests (last_requested_at);

GRANT SELECT, DELETE ON invites TO sightguard_app;
GRANT SELECT, INSERT ON access_requests TO sightguard_app;
GRANT UPDATE (last_requested_at) ON access_requests TO sightguard_app;
GRANT SELECT (last_requested_at), DELETE ON access_requests TO sightguard_worker;

-- Audit retention. audit_events stays append-only for every role; the one exception is a delete
-- of rows older than 30 days made inside purge_audit_events, which sets a transaction-local flag
-- the trigger checks. No role but the table owner holds DELETE, so the flag alone grants nothing,
-- and the 30-day floor holds even for a caller of the function (the worker) that is compromised.

CREATE INDEX audit_events_ts_idx ON audit_events (ts);

CREATE OR REPLACE FUNCTION audit_events_append_only() RETURNS trigger
LANGUAGE plpgsql AS $$
BEGIN
    IF TG_OP = 'DELETE'
       AND current_setting('sightguard.audit_purge', true) = 'on'
       AND OLD.ts < now() - interval '30 days' THEN
        RETURN OLD;
    END IF;
    RAISE EXCEPTION 'audit_events is append-only' USING ERRCODE = 'insufficient_privilege';
END
$$;

CREATE FUNCTION purge_audit_events(p_days integer)
RETURNS bigint
LANGUAGE plpgsql
SECURITY DEFINER
SET search_path = pg_catalog, public
AS $$
DECLARE
    v_count bigint;
BEGIN
    IF p_days IS NULL OR p_days < 30 THEN
        RAISE EXCEPTION 'audit retention must be at least 30 days'
            USING ERRCODE = 'invalid_parameter_value';
    END IF;
    PERFORM set_config('sightguard.audit_purge', 'on', true);
    DELETE FROM audit_events WHERE ts < now() - make_interval(days => p_days);
    GET DIAGNOSTICS v_count = ROW_COUNT;
    PERFORM set_config('sightguard.audit_purge', 'off', true);
    RETURN v_count;
END
$$;

REVOKE ALL ON FUNCTION purge_audit_events(integer) FROM PUBLIC;
GRANT EXECUTE ON FUNCTION purge_audit_events(integer) TO sightguard_worker;
