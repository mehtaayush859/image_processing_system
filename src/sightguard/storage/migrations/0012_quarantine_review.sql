-- 0012: quarantine review (M14): rescans of quarantined images and owners' review requests.
--
-- ingest_jobs.kind: an asset's one job row is re-queued as a 'rescan' by the operator (admin
-- role). The worker then scans the stored PNG again instead of ingesting an upload.
--
-- scan_reports keeps its meaning, "the asset's current report" (one row): search, the gate
-- triggers and the API read it 1:1. A rescan replaces it through replace_scan_report, which moves
-- the old row to scan_report_history in the same statement, so no report is ever lost and the
-- worker still holds no UPDATE or DELETE on either table.
--
-- review_requests: an owner says a quarantine looks wrong. One open request per asset, no free
-- text (nothing attacker-written reaches the operator beyond what the report already shows). The
-- worker closes it when a rescan of that asset completes.

ALTER TABLE ingest_jobs
    ADD COLUMN kind text NOT NULL DEFAULT 'ingest' CHECK (kind IN ('ingest', 'rescan'));
-- Only the operator chooses the kind: the app inserts upload jobs (default 'ingest') and the
-- worker moves jobs through their states, each limited to the columns it writes.
REVOKE INSERT ON ingest_jobs FROM sightguard_app;
GRANT INSERT (asset_id, request_id, traceparent) ON ingest_jobs TO sightguard_app;
REVOKE UPDATE ON ingest_jobs FROM sightguard_worker;
GRANT UPDATE (state, attempts, run_after, locked_until, last_error, updated_at)
    ON ingest_jobs TO sightguard_worker;

CREATE TABLE scan_report_history (
    id              bigint GENERATED ALWAYS AS IDENTITY PRIMARY KEY,
    asset_id        text NOT NULL,
    owner_id        text NOT NULL,
    risk_score      double precision NOT NULL CHECK (risk_score >= 0 AND risk_score <= 1),
    verdict         text NOT NULL CHECK (verdict IN ('clean', 'quarantined')),
    findings        jsonb NOT NULL CHECK (jsonb_typeof(findings) = 'array'),
    scanner_version text NOT NULL CHECK (length(scanner_version) BETWEEN 1 AND 200),
    created_at      timestamptz NOT NULL,
    superseded_at   timestamptz NOT NULL DEFAULT now(),
    FOREIGN KEY (asset_id, owner_id) REFERENCES assets (id, owner_id) ON DELETE CASCADE
);
CREATE INDEX scan_report_history_asset_idx ON scan_report_history (asset_id, id);

CREATE FUNCTION replace_scan_report(
    p_asset_id text,
    p_owner_id text,
    p_risk_score double precision,
    p_verdict text,
    p_findings jsonb,
    p_scanner_version text
)
RETURNS void
LANGUAGE plpgsql
SECURITY DEFINER
SET search_path = pg_catalog, public
AS $$
BEGIN
    -- Only for a rescan the operator queued and the worker is running: the function cannot be
    -- used to overwrite the report of an asset that is not being rescanned.
    IF NOT EXISTS (
        SELECT 1 FROM ingest_jobs AS j
        WHERE j.asset_id = p_asset_id AND j.kind = 'rescan' AND j.state = 'running'
    ) THEN
        RAISE EXCEPTION 'asset % has no running rescan', p_asset_id
            USING ERRCODE = 'insufficient_privilege';
    END IF;
    WITH old AS (
        DELETE FROM scan_reports AS s
        WHERE s.asset_id = p_asset_id AND s.owner_id = p_owner_id
        RETURNING s.asset_id, s.owner_id, s.risk_score, s.verdict, s.findings,
                  s.scanner_version, s.created_at
    )
    INSERT INTO scan_report_history
        (asset_id, owner_id, risk_score, verdict, findings, scanner_version, created_at)
    SELECT * FROM old;
    IF NOT FOUND THEN  -- a rescan replaces a report; there must be one
        RAISE EXCEPTION 'asset % has no scan report to replace', p_asset_id
            USING ERRCODE = 'no_data_found';
    END IF;
    INSERT INTO scan_reports (asset_id, owner_id, risk_score, verdict, findings, scanner_version)
    VALUES (p_asset_id, p_owner_id, p_risk_score, p_verdict, p_findings, p_scanner_version);
END
$$;
REVOKE ALL ON FUNCTION
    replace_scan_report(text, text, double precision, text, jsonb, text) FROM PUBLIC;
GRANT EXECUTE ON FUNCTION
    replace_scan_report(text, text, double precision, text, jsonb, text) TO sightguard_worker;

CREATE TABLE review_requests (
    asset_id     text PRIMARY KEY,
    owner_id     text NOT NULL,
    requested_at timestamptz NOT NULL DEFAULT now(),
    FOREIGN KEY (asset_id, owner_id) REFERENCES assets (id, owner_id) ON DELETE CASCADE
);
CREATE INDEX review_requests_requested_idx ON review_requests (requested_at);

GRANT SELECT, INSERT ON review_requests TO sightguard_app;
GRANT SELECT, DELETE ON review_requests TO sightguard_worker;
