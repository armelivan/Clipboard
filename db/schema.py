"""SQLite schema for pipeline runs, facility snapshots, and proposals."""

SCHEMA_SQL = """
PRAGMA foreign_keys = ON;

CREATE TABLE IF NOT EXISTS runs (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    started_at TEXT NOT NULL,
    completed_at TEXT,
    status TEXT NOT NULL CHECK (status IN ('running', 'success', 'failed')),
    facility_count INTEGER,
    error_message TEXT,
    -- Expected corporate parent for every facility in this scrape batch.
    -- Inferred from the operator website being scraped, not from per-page branding.
    parent_name TEXT
);

CREATE TABLE IF NOT EXISTS facility_snapshots (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    run_id INTEGER NOT NULL REFERENCES runs(id),
    name TEXT,
    street TEXT,
    city TEXT,
    state TEXT,
    zip TEXT,
    care_offerings TEXT NOT NULL DEFAULT '[]',
    phone TEXT,
    administrator TEXT,
    source_url TEXT NOT NULL,
    scraped_at TEXT NOT NULL,
    UNIQUE (run_id, source_url)
);

CREATE TABLE IF NOT EXISTS proposals (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    fingerprint TEXT NOT NULL UNIQUE,
    action_type TEXT NOT NULL,
    account_ids TEXT NOT NULL,
    current_values TEXT NOT NULL,
    proposed_changes TEXT NOT NULL,
    website_evidence TEXT NOT NULL,
    source_url TEXT,
    match_rationale TEXT NOT NULL,
    financial_implications TEXT,
    review_status TEXT NOT NULL DEFAULT 'pending'
        CHECK (review_status IN ('pending', 'approved', 'rejected')),
    execution_status TEXT NOT NULL DEFAULT 'not_executed'
        CHECK (execution_status IN (
            'not_executed', 'in_progress', 'succeeded', 'failed', 'partial'
        )),
    created_at TEXT NOT NULL,
    updated_at TEXT NOT NULL,
    match_run_id INTEGER,
    decision_at TEXT,
    decision_note TEXT,
    execution_detail TEXT
);

CREATE INDEX IF NOT EXISTS idx_facility_snapshots_run_id
    ON facility_snapshots(run_id);

CREATE INDEX IF NOT EXISTS idx_runs_status_completed
    ON runs(status, completed_at);

CREATE INDEX IF NOT EXISTS idx_proposals_fingerprint
    ON proposals(fingerprint);

CREATE INDEX IF NOT EXISTS idx_proposals_review_status
    ON proposals(review_status);
"""