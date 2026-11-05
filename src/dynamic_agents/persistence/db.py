"""Portable SQLite database lifecycle and schema migration."""

from __future__ import annotations

import sqlite3
from threading import RLock

from dynamic_agents.config.settings import Settings

SCHEMA = """
CREATE TABLE IF NOT EXISTS runs (
    run_id TEXT PRIMARY KEY,
    request_id TEXT NOT NULL,
    status TEXT NOT NULL,
    payload TEXT NOT NULL,
    created_at TEXT NOT NULL,
    updated_at TEXT NOT NULL
);
CREATE TABLE IF NOT EXISTS run_events (
    event_id TEXT PRIMARY KEY,
    run_id TEXT NOT NULL,
    sequence INTEGER NOT NULL,
    event_type TEXT NOT NULL,
    payload TEXT NOT NULL,
    created_at TEXT NOT NULL,
    UNIQUE(run_id, sequence),
    FOREIGN KEY(run_id) REFERENCES runs(run_id) ON DELETE CASCADE
);
CREATE INDEX IF NOT EXISTS ix_run_events_run_sequence
    ON run_events(run_id, sequence);
CREATE TABLE IF NOT EXISTS teams (
    team_id TEXT PRIMARY KEY,
    payload TEXT NOT NULL,
    created_at TEXT NOT NULL
);
CREATE TABLE IF NOT EXISTS snapshots (
    snapshot_id TEXT PRIMARY KEY,
    team_id TEXT NOT NULL,
    run_id TEXT NOT NULL,
    payload TEXT NOT NULL,
    created_at TEXT NOT NULL
);
CREATE TABLE IF NOT EXISTS resume_tokens (
    token_id TEXT PRIMARY KEY,
    token_hash TEXT UNIQUE NOT NULL,
    snapshot_id TEXT NOT NULL,
    payload TEXT NOT NULL,
    created_at TEXT NOT NULL
);
CREATE TABLE IF NOT EXISTS evaluations (
    evaluation_id TEXT PRIMARY KEY,
    case_id TEXT NOT NULL,
    payload TEXT NOT NULL,
    created_at TEXT NOT NULL
);
CREATE TABLE IF NOT EXISTS knowledge_chunks (
    chunk_id TEXT PRIMARY KEY,
    company_id TEXT,
    payload TEXT NOT NULL,
    created_at TEXT NOT NULL
);
CREATE TABLE IF NOT EXISTS registered_agents (
    agent_id TEXT PRIMARY KEY,
    capability_fingerprint TEXT NOT NULL,
    fingerprint_schema_version INTEGER NOT NULL,
    fingerprint_algorithm TEXT NOT NULL,
    capability_count INTEGER NOT NULL,
    canonical_capabilities TEXT NOT NULL,
    identity_version INTEGER NOT NULL,
    lifecycle_state TEXT NOT NULL,
    payload TEXT NOT NULL,
    created_at TEXT NOT NULL,
    updated_at TEXT NOT NULL,
    UNIQUE(fingerprint_schema_version, canonical_capabilities, identity_version)
);
CREATE INDEX IF NOT EXISTS ix_registered_agents_fingerprint
    ON registered_agents(fingerprint_schema_version, fingerprint_algorithm, capability_fingerprint, capability_count);
CREATE TABLE IF NOT EXISTS agent_execution_history (
    execution_id TEXT PRIMARY KEY,
    run_id TEXT NOT NULL,
    task_id TEXT NOT NULL,
    agent_id TEXT NOT NULL,
    status TEXT NOT NULL CHECK(status IN ('succeeded','failed')),
    duration_ms INTEGER NOT NULL CHECK(duration_ms >= 0),
    model_calls INTEGER NOT NULL CHECK(model_calls >= 0),
    tool_calls INTEGER NOT NULL CHECK(tool_calls >= 0),
    tool_failures INTEGER NOT NULL CHECK(tool_failures >= 0),
    prompt_tokens INTEGER CHECK(prompt_tokens IS NULL OR prompt_tokens >= 0),
    completion_tokens INTEGER CHECK(completion_tokens IS NULL OR completion_tokens >= 0),
    reported_cost_usd REAL CHECK(reported_cost_usd IS NULL OR reported_cost_usd >= 0),
    capability_keys TEXT NOT NULL DEFAULT '[]',
    error_class TEXT,
    completed_at TEXT NOT NULL
);
CREATE INDEX IF NOT EXISTS ix_agent_execution_history_agent_time
    ON agent_execution_history(agent_id, completed_at DESC);
CREATE INDEX IF NOT EXISTS ix_agent_execution_history_run_task
    ON agent_execution_history(run_id, task_id, completed_at);
"""


class Database:
    """Thread-safe SQLite connection factory for the local reference backend."""

    def __init__(self, settings: Settings) -> None:
        self.settings = settings
        self.path = settings.database_path()
        self.path.parent.mkdir(parents=True, exist_ok=True)
        self._lock = RLock()

    def connect(self) -> sqlite3.Connection:
        connection = sqlite3.connect(self.path, check_same_thread=False)
        connection.row_factory = sqlite3.Row
        connection.execute("PRAGMA foreign_keys = ON")
        return connection

    def upgrade(self) -> None:
        with self._lock, self.connect() as connection:
            connection.executescript(SCHEMA)
            columns = {
                str(row["name"])
                for row in connection.execute("PRAGMA table_info(agent_execution_history)")
            }
            if "capability_keys" not in columns:
                connection.execute(
                    "ALTER TABLE agent_execution_history "
                    "ADD COLUMN capability_keys TEXT NOT NULL DEFAULT '[]'"
                )
            if "prompt_tokens" not in columns:
                connection.execute(
                    "ALTER TABLE agent_execution_history ADD COLUMN prompt_tokens INTEGER"
                )
            if "completion_tokens" not in columns:
                connection.execute(
                    "ALTER TABLE agent_execution_history ADD COLUMN completion_tokens INTEGER"
                )
            if "reported_cost_usd" not in columns:
                connection.execute(
                    "ALTER TABLE agent_execution_history ADD COLUMN reported_cost_usd REAL"
                )

    def health(self) -> bool:
        try:
            with self.connect() as connection:
                connection.execute("SELECT 1")
            return True
        except sqlite3.Error:
            return False
