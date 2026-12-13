-- 0009: agent runs started from the web app (M12). One row per run, for status, limits and audit.
-- Data minimisation (D67): no task text, tool results or answer. Those live in the API process's
-- memory only, and are dropped when the run expires. The pending call's arguments are kept only
-- while the run waits for approval: they are the validated values the user is asked about.

CREATE TABLE agent_runs (
    id                  text PRIMARY KEY CHECK (id ~ '^[0-7][0-9A-HJKMNP-TV-Z]{25}$'),
    owner_id            text NOT NULL REFERENCES owners (id),
    status              text NOT NULL
        CHECK (status IN ('running', 'awaiting_approval', 'done', 'failed', 'expired')),
    stop_reason         text CHECK (stop_reason ~ '^[a-z_]{1,40}$'),
    steps               integer NOT NULL DEFAULT 0 CHECK (steps >= 0),
    tool_calls          integer NOT NULL DEFAULT 0 CHECK (tool_calls >= 0),
    tokens              integer NOT NULL DEFAULT 0 CHECK (tokens >= 0),
    pending_tool        text CHECK (pending_tool ~ '^[a-z_]{1,64}$'),
    pending_args        jsonb CHECK (octet_length(pending_args::text) <= 4096),
    approval_expires_at timestamptz,
    events_sha256       text CHECK (events_sha256 ~ '^[0-9a-f]{64}$'),
    created_at          timestamptz NOT NULL DEFAULT now(),
    updated_at          timestamptz NOT NULL DEFAULT now(),
    finished_at         timestamptz,
    -- A pending call exists exactly while the run waits for approval.
    CHECK ((status = 'awaiting_approval') = (pending_tool IS NOT NULL)),
    CHECK ((pending_tool IS NULL) = (pending_args IS NULL)),
    CHECK ((pending_tool IS NULL) = (approval_expires_at IS NULL)),
    CHECK ((status IN ('done', 'failed', 'expired')) = (finished_at IS NOT NULL))
);

-- One active run per user (D71): a second start fails on this index, whatever the API does.
CREATE UNIQUE INDEX agent_runs_one_active_idx ON agent_runs (owner_id)
    WHERE status IN ('running', 'awaiting_approval');
CREATE INDEX agent_runs_owner_created_idx ON agent_runs (owner_id, created_at);

-- The API role creates runs and moves them through their states; it never deletes them, and
-- cannot change who owns a run or when it was created.
GRANT SELECT, INSERT ON agent_runs TO sightguard_app;
GRANT UPDATE (status, stop_reason, steps, tool_calls, tokens, pending_tool, pending_args,
              approval_expires_at, events_sha256, updated_at, finished_at)
    ON agent_runs TO sightguard_app;
