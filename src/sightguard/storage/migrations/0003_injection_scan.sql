-- 0003: pre-flight injection scan (M4): quarantined status and one scan report per asset.

-- Lifecycle: received -> ready | quarantined | rejected. Quarantined assets are normalised and
-- stored (for review) but never served, searched or shown to the agent (SR-22).
ALTER TABLE assets
    DROP CONSTRAINT assets_status_check,
    DROP CONSTRAINT assets_reason_iff_rejected,
    DROP CONSTRAINT assets_ready_has_dimensions;
ALTER TABLE assets
    ADD CONSTRAINT assets_status_check
        CHECK (status IN ('received', 'ready', 'quarantined', 'rejected')),
    ADD CONSTRAINT assets_reason_iff_held
        CHECK ((status IN ('rejected', 'quarantined')) = (status_reason IS NOT NULL)),
    ADD CONSTRAINT assets_processed_has_dimensions CHECK (
        status NOT IN ('ready', 'quarantined')
        OR (width IS NOT NULL AND height IS NOT NULL AND size_bytes IS NOT NULL)
    ),
    ADD CONSTRAINT assets_id_owner_key UNIQUE (id, owner_id);  -- target of the composite FK below

-- The report belongs to the same owner as its asset (composite FK) and dies with it (SR-31).
CREATE TABLE scan_reports (
    asset_id        text PRIMARY KEY,
    owner_id        text NOT NULL,
    risk_score      double precision NOT NULL CHECK (risk_score >= 0 AND risk_score <= 1),
    verdict         text NOT NULL CHECK (verdict IN ('clean', 'quarantined')),
    findings        jsonb NOT NULL CHECK (jsonb_typeof(findings) = 'array'),
    scanner_version text NOT NULL CHECK (length(scanner_version) BETWEEN 1 AND 200),
    created_at      timestamptz NOT NULL DEFAULT now(),
    FOREIGN KEY (asset_id, owner_id) REFERENCES assets (id, owner_id) ON DELETE CASCADE
);
COMMENT ON COLUMN scan_reports.findings IS
    'Excerpts are untrusted text from the image: sensitive (SR-31), never to be obeyed or logged';

-- SR-32 in the database: an asset becomes ready only with a clean report, quarantined only with
-- a quarantined one. A code path that skips the scan, or an API compromise inserting a ready
-- row, fails here (defence in depth on top of the grants).
CREATE FUNCTION assets_scan_gate() RETURNS trigger
LANGUAGE plpgsql AS $$
BEGIN
    IF TG_OP = 'UPDATE' AND NEW.status = OLD.status THEN
        RETURN NEW;
    END IF;
    IF NEW.status IN ('ready', 'quarantined') AND NOT EXISTS (
        SELECT 1 FROM scan_reports AS s
        WHERE s.asset_id = NEW.id
          AND s.verdict = CASE NEW.status WHEN 'ready' THEN 'clean' ELSE 'quarantined' END
    ) THEN
        RAISE EXCEPTION 'asset % needs a matching scan report to become %', NEW.id, NEW.status
            USING ERRCODE = 'check_violation';
    END IF;
    RETURN NEW;
END
$$;
CREATE TRIGGER assets_scan_gate BEFORE INSERT OR UPDATE OF status ON assets
    FOR EACH ROW EXECUTE FUNCTION assets_scan_gate();

GRANT SELECT ON scan_reports TO sightguard_app;
GRANT SELECT, INSERT ON scan_reports TO sightguard_worker;  -- SELECT: the gate trigger reads it
