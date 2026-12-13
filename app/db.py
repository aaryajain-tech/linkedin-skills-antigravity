"""SQLite persistence layer with foreign keys, transactional locking, and
an extensible interface designed for future PostgreSQL migration.
"""
from __future__ import annotations

from contextlib import contextmanager
from datetime import datetime, timezone
import json
from pathlib import Path
import re
import sqlite3
from typing import Any, Iterator, Optional

_SENSITIVE_KEY_RE = re.compile(
    r"(access_token|refresh_token|client_secret|password|secret_key|encryption_key|authorization)",
    re.I,
)

SCHEMA_SQL = """
CREATE TABLE IF NOT EXISTS drafts (
    id                  INTEGER PRIMARY KEY AUTOINCREMENT,
    title               TEXT NOT NULL DEFAULT '',
    topic               TEXT NOT NULL DEFAULT '',
    source_skill        TEXT NOT NULL DEFAULT 'linkedin-post-writer',
    target_audience     TEXT NOT NULL DEFAULT '',
    current_state       TEXT NOT NULL CHECK (current_state IN (
                            'GENERATED', 'HUMANIZED', 'QUALITY_CHECKED',
                            'PENDING_APPROVAL', 'APPROVED', 'QUEUED',
                            'PUBLISHED', 'REJECTED', 'EDITED',
                            'FAILED', 'CANCELLED'
                        )),
    current_version_id  INTEGER NULL REFERENCES content_versions(id) ON DELETE SET NULL,
    created_at          TEXT NOT NULL,
    updated_at          TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS content_versions (
    id                  INTEGER PRIMARY KEY AUTOINCREMENT,
    draft_id            INTEGER NOT NULL REFERENCES drafts(id) ON DELETE CASCADE,
    version_number      INTEGER NOT NULL,
    stage               TEXT NOT NULL CHECK (stage IN (
                            'GENERATED', 'HUMANIZED', 'QUALITY_CHECKED', 'EDITED'
                        )),
    content_text        TEXT NOT NULL,
    content_hash        TEXT NOT NULL,
    hook_text           TEXT NOT NULL DEFAULT '',
    cta_text            TEXT NOT NULL DEFAULT '',
    hashtags_json       TEXT NOT NULL DEFAULT '[]',
    audit_report_json   TEXT NOT NULL DEFAULT '{}',
    created_by          TEXT NOT NULL,
    created_at          TEXT NOT NULL,
    UNIQUE (draft_id, version_number)
);

CREATE TABLE IF NOT EXISTS approvals (
    id                    INTEGER PRIMARY KEY AUTOINCREMENT,
    draft_id              INTEGER NOT NULL REFERENCES drafts(id) ON DELETE CASCADE,
    version_id            INTEGER NOT NULL REFERENCES content_versions(id) ON DELETE CASCADE,
    approved_content_hash TEXT NOT NULL,
    decision              TEXT NOT NULL CHECK (decision IN ('APPROVED', 'REJECTED')),
    is_active             INTEGER NOT NULL DEFAULT 1 CHECK (is_active IN (0, 1)),
    decision_note         TEXT NOT NULL DEFAULT '',
    decided_by            TEXT NOT NULL,
    decided_at            TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS publish_queue (
    id                    INTEGER PRIMARY KEY AUTOINCREMENT,
    draft_id              INTEGER NOT NULL REFERENCES drafts(id) ON DELETE CASCADE,
    version_id            INTEGER NOT NULL REFERENCES content_versions(id) ON DELETE CASCADE,
    approval_id           INTEGER NOT NULL UNIQUE REFERENCES approvals(id) ON DELETE CASCADE,
    approved_content_hash TEXT NOT NULL,
    scheduled_for_utc     TEXT NOT NULL,
    scheduled_timezone    TEXT NOT NULL DEFAULT 'Asia/Kolkata',
    status                TEXT NOT NULL CHECK (status IN (
                              'QUEUED', 'PUBLISHING', 'AMBIGUOUS_TIMEOUT',
                              'PUBLISHED', 'FAILED', 'CANCELLED'
                          )),
    idempotency_key       TEXT NOT NULL UNIQUE,
    attempt_count         INTEGER NOT NULL DEFAULT 0,
    max_attempts          INTEGER NOT NULL DEFAULT 3,
    next_retry_at         TEXT NULL,
    locked_at             TEXT NULL,
    linkedin_post_urn     TEXT NULL,
    last_error            TEXT NULL,
    created_at            TEXT NOT NULL,
    updated_at            TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS publish_attempts (
    id                  INTEGER PRIMARY KEY AUTOINCREMENT,
    queue_id            INTEGER NOT NULL REFERENCES publish_queue(id) ON DELETE CASCADE,
    attempt_number      INTEGER NOT NULL,
    attempted_at        TEXT NOT NULL,
    http_status         INTEGER NULL,
    linkedin_post_urn   TEXT NULL,
    error_code          TEXT NULL,
    error_message       TEXT NULL,
    retryable           INTEGER NOT NULL DEFAULT 0 CHECK (retryable IN (0, 1)),
    is_ambiguous        INTEGER NOT NULL DEFAULT 0 CHECK (is_ambiguous IN (0, 1))
);

CREATE TABLE IF NOT EXISTS oauth_connections (
    id                       INTEGER PRIMARY KEY AUTOINCREMENT,
    provider                 TEXT NOT NULL UNIQUE DEFAULT 'linkedin',
    member_sub               TEXT NOT NULL,
    member_urn               TEXT NOT NULL,
    display_name             TEXT NOT NULL DEFAULT '',
    granted_scopes           TEXT NOT NULL,
    permissions_verified     INTEGER NOT NULL DEFAULT 0 CHECK (permissions_verified IN (0, 1)),
    encrypted_access_token   TEXT NULL,
    access_token_expires_at  TEXT NULL,
    encrypted_refresh_token  TEXT NULL,
    refresh_token_expires_at TEXT NULL,
    status                   TEXT NOT NULL CHECK (status IN (
                                 'CONNECTED', 'EXPIRED', 'DISCONNECTED'
                             )),
    connected_at             TEXT NULL,
    updated_at               TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS audit_log (
    id          INTEGER PRIMARY KEY AUTOINCREMENT,
    event_type  TEXT NOT NULL,
    actor       TEXT NOT NULL,
    entity_type TEXT NOT NULL,
    entity_id   TEXT NOT NULL,
    details_json TEXT NOT NULL DEFAULT '{}',
    created_at  TEXT NOT NULL
);

CREATE INDEX IF NOT EXISTS idx_drafts_state ON drafts(current_state);
CREATE INDEX IF NOT EXISTS idx_versions_draft ON content_versions(draft_id, version_number);
CREATE INDEX IF NOT EXISTS idx_approvals_active ON approvals(draft_id, is_active);
CREATE INDEX IF NOT EXISTS idx_queue_due ON publish_queue(status, scheduled_for_utc);
CREATE INDEX IF NOT EXISTS idx_audit_entity ON audit_log(entity_type, entity_id, created_at);
"""


def utc_now_iso() -> str:
    return datetime.now(timezone.utc).isoformat(timespec="seconds")


def sanitize_details(details: Optional[dict[str, Any]]) -> dict[str, Any]:
    """Redact any accidental sensitive keys before writing to audit_log."""
    if not details:
        return {}
    clean: dict[str, Any] = {}
    for k, v in details.items():
        if _SENSITIVE_KEY_RE.search(str(k)):
            clean[k] = "[REDACTED]"
        elif isinstance(v, dict):
            clean[k] = sanitize_details(v)
        else:
            clean[k] = v
    return clean


class Database:
    """SQLite database manager with strict FK enforcement and write transactions.

    Kept behind explicit methods and SQL parameters so a PostgreSQL adapter
    implementing the same interface can replace SQLite cleanly in the future.
    """

    dialect = "sqlite"

    def __init__(self, db_path: Path):
        self.db_path = Path(db_path)

    def connect(self) -> sqlite3.Connection:
        self.db_path.parent.mkdir(parents=True, exist_ok=True)
        conn = sqlite3.connect(
            str(self.db_path),
            timeout=30.0,
            isolation_level=None,
        )
        conn.row_factory = sqlite3.Row
        conn.execute("PRAGMA foreign_keys = ON")
        conn.execute("PRAGMA journal_mode = WAL")
        conn.execute("PRAGMA busy_timeout = 5000")
        return conn

    def initialize(self) -> None:
        conn = self.connect()
        try:
            conn.executescript(SCHEMA_SQL)
        finally:
            conn.close()

    @contextmanager
    def read(self) -> Iterator[sqlite3.Connection]:
        conn = self.connect()
        try:
            yield conn
        finally:
            conn.close()

    @contextmanager
    def transaction(self) -> Iterator[sqlite3.Connection]:
        conn = self.connect()
        try:
            conn.execute("BEGIN IMMEDIATE")
            yield conn
            if conn.in_transaction:
                conn.execute("COMMIT")
        except Exception:
            if conn.in_transaction:
                try:
                    conn.execute("ROLLBACK")
                except sqlite3.Error:
                    pass
            raise
        finally:
            conn.close()

    def write_audit(
        self,
        conn: sqlite3.Connection,
        *,
        event_type: str,
        actor: str,
        entity_type: str,
        entity_id: Any,
        details: Optional[dict[str, Any]] = None,
    ) -> int:
        payload = json.dumps(sanitize_details(details), ensure_ascii=False, sort_keys=True)
        cur = conn.execute(
            """
            INSERT INTO audit_log (event_type, actor, entity_type, entity_id, details_json, created_at)
            VALUES (?, ?, ?, ?, ?, ?)
            """,
            (event_type, actor, entity_type, str(entity_id), payload, utc_now_iso()),
        )
        return int(cur.lastrowid)

    def get_table_names(self) -> list[str]:
        with self.read() as conn:
            rows = conn.execute(
                "SELECT name FROM sqlite_master WHERE type='table' AND name NOT LIKE 'sqlite_%' ORDER BY name"
            ).fetchall()
        return [str(r["name"]) for r in rows]
