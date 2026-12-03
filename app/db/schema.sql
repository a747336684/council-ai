-- Council AI (Local Edition) SQLite schema -- L0
-- JSON-typed columns store TEXT-encoded JSON (dependencies, claims, scores, ...).

CREATE TABLE IF NOT EXISTS schema_version (
    version     INTEGER NOT NULL,
    applied_at  TEXT    NOT NULL
);

CREATE TABLE IF NOT EXISTS conversations (
    id          TEXT PRIMARY KEY,
    title       TEXT NOT NULL DEFAULT '',
    created_at  TEXT NOT NULL,
    updated_at  TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS runs (
    id               TEXT PRIMARY KEY,
    conversation_id  TEXT NOT NULL REFERENCES conversations(id) ON DELETE CASCADE,
    mode             TEXT NOT NULL,
    status           TEXT NOT NULL,
    user_query       TEXT NOT NULL,
    request_limit    INTEGER NOT NULL,
    deadline_at      TEXT NOT NULL,
    selected_agents  TEXT NOT NULL DEFAULT '[]',
    final_answer     TEXT,
    created_at       TEXT NOT NULL,
    updated_at       TEXT NOT NULL
);
CREATE INDEX IF NOT EXISTS idx_runs_conversation ON runs(conversation_id);

CREATE TABLE IF NOT EXISTS task_nodes (
    id                  TEXT PRIMARY KEY,
    run_id              TEXT NOT NULL REFERENCES runs(id) ON DELETE CASCADE,
    role                TEXT NOT NULL,
    objective           TEXT NOT NULL,
    dependencies        TEXT NOT NULL DEFAULT '[]',
    acceptance_criteria TEXT NOT NULL DEFAULT '[]',
    status              TEXT NOT NULL,
    assigned_model      TEXT,
    prompt_version      TEXT
);
CREATE INDEX IF NOT EXISTS idx_task_nodes_run ON task_nodes(run_id);

CREATE TABLE IF NOT EXISTS artifacts (
    id            TEXT PRIMARY KEY,
    run_id        TEXT NOT NULL REFERENCES runs(id) ON DELETE CASCADE,
    task_id       TEXT REFERENCES task_nodes(id) ON DELETE SET NULL,
    author_role   TEXT NOT NULL,
    model         TEXT NOT NULL,
    type          TEXT NOT NULL,
    content       TEXT NOT NULL,
    claims        TEXT NOT NULL DEFAULT '[]',
    evidence_ids  TEXT NOT NULL DEFAULT '[]',
    confidence    REAL,
    created_at    TEXT NOT NULL
);
CREATE INDEX IF NOT EXISTS idx_artifacts_run ON artifacts(run_id);

CREATE TABLE IF NOT EXISTS model_profiles (
    api_model            TEXT PRIMARY KEY,
    display_name         TEXT NOT NULL,
    provider_family      TEXT NOT NULL,
    enabled              INTEGER NOT NULL DEFAULT 1,
    available            INTEGER NOT NULL DEFAULT 1,
    grp                  TEXT NOT NULL,
    speed_score          INTEGER,
    intelligence_score   INTEGER,
    cost_score           INTEGER,
    capabilities         TEXT NOT NULL DEFAULT '[]',
    preferred_roles      TEXT NOT NULL DEFAULT '[]',
    fallback_models      TEXT NOT NULL DEFAULT '[]',
    max_concurrency      INTEGER,
    last_probe_at        TEXT,
    consecutive_failures INTEGER NOT NULL DEFAULT 0
);

CREATE TABLE IF NOT EXISTS events (
    seq      INTEGER PRIMARY KEY AUTOINCREMENT,
    id       TEXT NOT NULL,
    run_id   TEXT NOT NULL REFERENCES runs(id) ON DELETE CASCADE,
    type     TEXT NOT NULL,
    ts       TEXT NOT NULL,
    data     TEXT NOT NULL DEFAULT '{}'
);
CREATE INDEX IF NOT EXISTS idx_events_run ON events(run_id);

CREATE TABLE IF NOT EXISTS role_prompts (
    role        TEXT PRIMARY KEY,
    content     TEXT NOT NULL,
    version     TEXT NOT NULL DEFAULT 'imported',
    updated_at  TEXT NOT NULL
);
