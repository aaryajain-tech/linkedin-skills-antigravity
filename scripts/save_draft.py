#!/usr/bin/env python3
"""Save a chat-generated, humanized, audited draft into the Phase 2 SQLite queue.

Strict safety and architecture boundaries:
- Pure Python standard library only (zero third-party runtime dependencies).
- Zero access to `.env.backend`, LinkedIn credentials, OAuth tokens, or keys.
- Strictly inserts drafts at `PENDING_APPROVAL` (recording GENERATED ->
  HUMANIZED -> QUALITY_CHECKED provenance versions). Never approves, queues,
  schedules, or publishes content.
"""
from __future__ import annotations

import argparse
from datetime import datetime, timezone
import hashlib
import json
import os
from pathlib import Path
import sqlite3
import sys
from typing import Any, Optional, Sequence

ROOT = Path(__file__).resolve().parents[1]
DEFAULT_DB_PATH = ROOT / "data" / "linkedin_agent.db"
MAX_POST_LENGTH = 3000

# Kept aligned with app/db.py SCHEMA_SQL so fresh DBs match Stage 1 exactly.
_SCHEMA_SQL = """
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
    id           INTEGER PRIMARY KEY AUTOINCREMENT,
    event_type   TEXT NOT NULL,
    actor        TEXT NOT NULL,
    entity_type  TEXT NOT NULL,
    entity_id    TEXT NOT NULL,
    details_json TEXT NOT NULL DEFAULT '{}',
    created_at   TEXT NOT NULL
);

CREATE INDEX IF NOT EXISTS idx_drafts_state ON drafts(current_state);
CREATE INDEX IF NOT EXISTS idx_versions_draft ON content_versions(draft_id, version_number);
CREATE INDEX IF NOT EXISTS idx_approvals_active ON approvals(draft_id, is_active);
CREATE INDEX IF NOT EXISTS idx_queue_due ON publish_queue(status, scheduled_for_utc);
CREATE INDEX IF NOT EXISTS idx_audit_entity ON audit_log(entity_type, entity_id, created_at);
"""


class SaveDraftError(ValueError):
    """Raised when a draft fails validation before entering PENDING_APPROVAL."""


def normalize_content(text: str) -> str:
    return (text or "").replace("\r\n", "\n").replace("\r", "\n").strip()


def compute_content_hash(text: str) -> str:
    normalized = normalize_content(text)
    if not normalized:
        raise SaveDraftError("Post content cannot be empty.")
    return hashlib.sha256(normalized.encode("utf-8")).hexdigest()


def _utc_now_iso() -> str:
    return datetime.now(timezone.utc).isoformat(timespec="seconds")


def resolve_db_path(explicit_path: Optional[str] = None) -> Path:
    raw = (explicit_path or os.environ.get("SQLITE_DB_PATH") or str(DEFAULT_DB_PATH)).strip()
    path = Path(raw)
    if not path.is_absolute():
        path = (ROOT / path).resolve()
    return path


def _connect_and_init(db_path: Path) -> sqlite3.Connection:
    db_path.parent.mkdir(parents=True, exist_ok=True)
    conn = sqlite3.connect(str(db_path), timeout=30.0, isolation_level=None)
    conn.row_factory = sqlite3.Row
    conn.execute("PRAGMA foreign_keys = ON")
    conn.execute("PRAGMA journal_mode = WAL")
    conn.execute("PRAGMA busy_timeout = 5000")
    conn.executescript(_SCHEMA_SQL)
    return conn


def _parse_hashtags(items: Optional[Sequence[str]], comma_raw: str = "") -> list[str]:
    merged: list[str] = []
    for raw in list(items or []) + ([p for p in comma_raw.split(",")] if comma_raw else []):
        cleaned = raw.strip()
        if cleaned and cleaned not in merged:
            merged.append(cleaned)
    return merged


def save_pending_draft(
    *,
    db_path: Path,
    content_text: str,
    title: str = "",
    topic: str = "",
    source_skill: str = "linkedin-post-writer",
    target_audience: str = "",
    initial_text: Optional[str] = None,
    hook_text: str = "",
    cta_text: str = "",
    hashtags: Optional[Sequence[str]] = None,
    audit_report: Optional[dict[str, Any]] = None,
    created_by: str = "ai_agent",
    allow_placeholders: bool = False,
) -> dict[str, Any]:
    """Persist a finalized draft strictly in `PENDING_APPROVAL` state.

    Creates `GENERATED` (v1), `HUMANIZED` (v2), and `QUALITY_CHECKED` (v3)
    version records atomically so the dashboard displays full provenance while
    requiring explicit human owner approval before scheduling or publishing.
    """
    final_norm = normalize_content(content_text)
    if not final_norm:
        raise SaveDraftError("Post content cannot be empty.")
    if len(final_norm) > MAX_POST_LENGTH:
        raise SaveDraftError(
            f"Post content exceeds LinkedIn's {MAX_POST_LENGTH}-character cap ({len(final_norm)} chars)."
        )
    if not allow_placeholders and "[MY TAKE]" in final_norm:
        raise SaveDraftError(
            "Draft still contains unresolved [MY TAKE] placeholders. Fill them in or pass --allow-placeholders."
        )

    initial_norm = normalize_content(initial_text) if initial_text is not None else final_norm
    if not initial_norm:
        initial_norm = final_norm

    v1_hash = compute_content_hash(initial_norm)
    final_hash = compute_content_hash(final_norm)
    skill_name = (source_skill or "linkedin-post-writer").strip() or "linkedin-post-writer"
    actor_name = (created_by or "ai_agent").strip() or "ai_agent"
    clean_hashtags = [str(h).strip() for h in (hashtags or []) if str(h).strip()]
    hashtags_json = json.dumps(clean_hashtags, ensure_ascii=False)
    report_payload = dict(audit_report) if audit_report is not None else {"passed": True, "source": "scripts/save_draft.py"}
    audit_json = json.dumps(report_payload, ensure_ascii=False)
    now = _utc_now_iso()

    conn = _connect_and_init(Path(db_path))
    try:
        conn.execute("BEGIN IMMEDIATE")
        d_cur = conn.execute(
            """
            INSERT INTO drafts (title, topic, source_skill, target_audience, current_state, created_at, updated_at)
            VALUES (?, ?, ?, ?, 'PENDING_APPROVAL', ?, ?)
            """,
            (title.strip(), topic.strip(), skill_name, target_audience.strip(), now, now),
        )
        draft_id = int(d_cur.lastrowid)

        # v1: GENERATED
        conn.execute(
            """
            INSERT INTO content_versions (
                draft_id, version_number, stage, content_text, content_hash,
                hook_text, cta_text, hashtags_json, audit_report_json, created_by, created_at
            )
            VALUES (?, 1, 'GENERATED', ?, ?, ?, ?, ?, '{}', ?, ?)
            """,
            (draft_id, initial_norm, v1_hash, hook_text.strip(), cta_text.strip(), hashtags_json, actor_name, now),
        )

        # v2: HUMANIZED
        conn.execute(
            """
            INSERT INTO content_versions (
                draft_id, version_number, stage, content_text, content_hash,
                hook_text, cta_text, hashtags_json, audit_report_json, created_by, created_at
            )
            VALUES (?, 2, 'HUMANIZED', ?, ?, ?, ?, ?, '{}', 'linkedin-humanizer', ?)
            """,
            (draft_id, final_norm, final_hash, hook_text.strip(), cta_text.strip(), hashtags_json, now),
        )

        # v3: QUALITY_CHECKED (active version awaiting owner review at PENDING_APPROVAL)
        v3_cur = conn.execute(
            """
            INSERT INTO content_versions (
                draft_id, version_number, stage, content_text, content_hash,
                hook_text, cta_text, hashtags_json, audit_report_json, created_by, created_at
            )
            VALUES (?, 3, 'QUALITY_CHECKED', ?, ?, ?, ?, ?, ?, 'linkedin-humanizer-audit', ?)
            """,
            (
                draft_id,
                final_norm,
                final_hash,
                hook_text.strip(),
                cta_text.strip(),
                hashtags_json,
                audit_json,
                now,
            ),
        )
        version_id = int(v3_cur.lastrowid)

        conn.execute(
            "UPDATE drafts SET current_version_id = ? WHERE id = ?",
            (version_id, draft_id),
        )

        audit_details = json.dumps(
            {
                "draft_id": draft_id,
                "version_id": version_id,
                "state": "PENDING_APPROVAL",
                "content_hash": final_hash,
                "source_skill": skill_name,
            },
            ensure_ascii=False,
            sort_keys=True,
        )
        conn.execute(
            """
            INSERT INTO audit_log (event_type, actor, entity_type, entity_id, details_json, created_at)
            VALUES ('draft.saved_pending_approval', ?, 'draft', ?, ?, ?)
            """,
            (actor_name, str(draft_id), audit_details, now),
        )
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

    return {
        "draft_id": draft_id,
        "version_id": version_id,
        "state": "PENDING_APPROVAL",
        "content_hash": final_hash,
        "db_path": str(Path(db_path)),
    }


def parse_args(argv: Optional[Sequence[str]] = None) -> argparse.Namespace:
    parser = argparse.ArgumentParser(
        description="Save a finalized chat draft into data/linkedin_agent.db strictly as PENDING_APPROVAL."
    )
    src = parser.add_mutually_exclusive_group(required=True)
    src.add_argument("--content", help="Final humanized and audited post text.")
    src.add_argument("--content-file", help="Path to UTF-8 text/markdown file containing the final post.")
    src.add_argument("--stdin", action="store_true", help="Read final post text from stdin.")

    parser.add_argument("--initial-text", default=None, help="Optional initial pre-humanized text (v1).")
    parser.add_argument("--initial-file", default=None, help="Optional UTF-8 file with initial pre-humanized text.")
    parser.add_argument("--title", default="", help="Short draft title shown in the dashboard.")
    parser.add_argument("--topic", default="", help="Topic label.")
    parser.add_argument("--source-skill", default="linkedin-post-writer", help="Origin skill name.")
    parser.add_argument("--target-audience", default="", help="Intended LinkedIn audience.")
    parser.add_argument("--hook", default="", help="Suggested hook line/summary.")
    parser.add_argument("--cta", default="", help="Suggested CTA.")
    parser.add_argument("--hashtag", action="append", default=[], help="Hashtag (repeatable).")
    parser.add_argument("--hashtags", default="", help="Comma-separated hashtags.")
    parser.add_argument("--audit-json", default=None, help="JSON string describing 9-point audit result.")
    parser.add_argument("--audit-summary", default="", help="Plain-text summary of the 9-point quality audit.")
    parser.add_argument("--created-by", default="ai_agent", help="Origin identifier stored in version/audit metadata.")
    parser.add_argument("--db-path", default=None, help="Override SQLite DB path (defaults to data/linkedin_agent.db).")
    parser.add_argument("--allow-placeholders", action="store_true", help="Permit unresolved [MY TAKE] markers.")
    parser.add_argument("--json", action="store_true", help="Print JSON output.")
    return parser.parse_args(argv)


def main(argv: Optional[Sequence[str]] = None) -> int:
    args = parse_args(argv)

    if args.content is not None:
        content_text = args.content
    elif args.content_file is not None:
        content_text = Path(args.content_file).read_text(encoding="utf-8")
    else:
        if hasattr(sys.stdin, "reconfigure"):
            sys.stdin.reconfigure(encoding="utf-8")
        content_text = sys.stdin.read()

    initial_text = args.initial_text
    if args.initial_file is not None:
        initial_text = Path(args.initial_file).read_text(encoding="utf-8")

    audit_report: dict[str, Any] = {"passed": True, "source": "scripts/save_draft.py"}
    if args.audit_json:
        try:
            parsed = json.loads(args.audit_json)
            if not isinstance(parsed, dict):
                raise SaveDraftError("--audit-json must decode to a JSON object.")
            audit_report = parsed
        except ValueError as exc:
            print(f"Error: invalid --audit-json: {exc}", file=sys.stderr)
            return 2
    if args.audit_summary:
        audit_report["summary"] = args.audit_summary.strip()

    hashtags = _parse_hashtags(args.hashtag, args.hashtags)
    db_path = resolve_db_path(args.db_path)

    try:
        result = save_pending_draft(
            db_path=db_path,
            content_text=content_text,
            title=args.title,
            topic=args.topic,
            source_skill=args.source_skill,
            target_audience=args.target_audience,
            initial_text=initial_text,
            hook_text=args.hook,
            cta_text=args.cta,
            hashtags=hashtags,
            audit_report=audit_report,
            created_by=args.created_by,
            allow_placeholders=args.allow_placeholders,
        )
    except SaveDraftError as exc:
        print(f"Error: {exc}", file=sys.stderr)
        return 2

    if args.json:
        print(json.dumps(result, ensure_ascii=False))
    else:
        print(
            f"Saved draft #{result['draft_id']} (version #{result['version_id']}, "
            f"state={result['state']}, sha256={result['content_hash'][:12]}...) to {result['db_path']}"
        )
    return 0


if __name__ == "__main__":
    sys.exit(main())
