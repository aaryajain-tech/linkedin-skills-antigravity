"""Post lifecycle state machine, SHA-256 content hashing, approval gating,
edit invalidation, and duplicate-publication protection.
"""
from __future__ import annotations

from datetime import datetime, timezone
import hashlib
import json
from typing import Any, Optional
import uuid
from zoneinfo import ZoneInfo

from .db import Database, utc_now_iso

# Primary lifecycle chain:
# GENERATED -> HUMANIZED -> QUALITY_CHECKED -> PENDING_APPROVAL -> APPROVED -> QUEUED -> PUBLISHED
PRIMARY_STATES = (
    "GENERATED",
    "HUMANIZED",
    "QUALITY_CHECKED",
    "PENDING_APPROVAL",
    "APPROVED",
    "QUEUED",
    "PUBLISHED",
)
ADDITIONAL_STATES = ("REJECTED", "EDITED", "FAILED", "CANCELLED")
ALL_STATES = PRIMARY_STATES + ADDITIONAL_STATES

QUEUE_STATUSES = (
    "QUEUED",
    "PUBLISHING",
    "AMBIGUOUS_TIMEOUT",
    "PUBLISHED",
    "FAILED",
    "CANCELLED",
)

# Actors reserved for automated model generation; forbidden from approving/publishing.
_AI_ACTORS = {"ai", "ai_agent", "agent", "assistant", "llm", "model"}


class LifecycleError(ValueError):
    """Raised when a lifecycle transition, hash check, or approval rule is violated."""


class AuthorizationError(PermissionError):
    """Raised when an unauthorized actor (such as an AI agent) attempts approval."""


def normalize_content(text: str) -> str:
    """Canonical normalization before hashing and publishing."""
    return (text or "").replace("\r\n", "\n").replace("\r", "\n").strip()


def compute_content_hash(text: str) -> str:
    """Deterministic SHA-256 hex digest of normalized post content."""
    normalized = normalize_content(text)
    if not normalized:
        raise LifecycleError("Post content cannot be empty.")
    return hashlib.sha256(normalized.encode("utf-8")).hexdigest()


def to_utc_iso(local_dt_str: str, tz_name: str = "Asia/Kolkata") -> str:
    """Convert an ISO local datetime string in `tz_name` to UTC ISO-8601."""
    dt = datetime.fromisoformat(local_dt_str)
    tz = ZoneInfo(tz_name)
    if dt.tzinfo is None:
        dt = dt.replace(tzinfo=tz)
    return dt.astimezone(timezone.utc).isoformat(timespec="seconds")


def _assert_human_owner(actor: str) -> str:
    cleaned = (actor or "").strip()
    if not cleaned or cleaned.lower() in _AI_ACTORS:
        raise AuthorizationError("AI agents cannot approve or reject posts; explicit owner approval is required.")
    return cleaned


class PostLifecycleService:
    """Transactional lifecycle and hash-verification operations."""

    def __init__(self, db: Database):
        self.db = db

    def create_draft(
        self,
        *,
        title: str = "",
        topic: str = "",
        source_skill: str = "linkedin-post-writer",
        target_audience: str = "",
        content_text: str,
        hook_text: str = "",
        cta_text: str = "",
        hashtags: Optional[list[str]] = None,
        created_by: str = "ai_agent",
    ) -> dict[str, Any]:
        normalized = normalize_content(content_text)
        content_hash = compute_content_hash(normalized)
        now = utc_now_iso()

        with self.db.transaction() as conn:
            cur = conn.execute(
                """
                INSERT INTO drafts (title, topic, source_skill, target_audience, current_state, created_at, updated_at)
                VALUES (?, ?, ?, ?, 'GENERATED', ?, ?)
                """,
                (title, topic, source_skill, target_audience, now, now),
            )
            draft_id = int(cur.lastrowid)

            v_cur = conn.execute(
                """
                INSERT INTO content_versions (
                    draft_id, version_number, stage, content_text, content_hash,
                    hook_text, cta_text, hashtags_json, audit_report_json, created_by, created_at
                )
                VALUES (?, 1, 'GENERATED', ?, ?, ?, ?, ?, '{}', ?, ?)
                """,
                (
                    draft_id,
                    normalized,
                    content_hash,
                    hook_text,
                    cta_text,
                    json.dumps(hashtags or [], ensure_ascii=False),
                    created_by,
                    now,
                ),
            )
            version_id = int(v_cur.lastrowid)
            conn.execute(
                "UPDATE drafts SET current_version_id = ? WHERE id = ?",
                (version_id, draft_id),
            )
            self.db.write_audit(
                conn,
                event_type="draft.created",
                actor=created_by,
                entity_type="draft",
                entity_id=draft_id,
                details={"version_id": version_id, "state": "GENERATED", "content_hash": content_hash},
            )
        return {"draft_id": draft_id, "version_id": version_id, "state": "GENERATED", "content_hash": content_hash}

    def record_humanized(
        self,
        *,
        draft_id: int,
        content_text: str,
        hook_text: str = "",
        cta_text: str = "",
        hashtags: Optional[list[str]] = None,
        actor: str = "linkedin-humanizer",
    ) -> dict[str, Any]:
        return self._add_pipeline_version(
            draft_id=draft_id,
            expected_states=("GENERATED",),
            new_state="HUMANIZED",
            content_text=content_text,
            hook_text=hook_text,
            cta_text=cta_text,
            hashtags=hashtags,
            audit_report=None,
            actor=actor,
        )

    def record_quality_checked(
        self,
        *,
        draft_id: int,
        audit_report: dict[str, Any],
        content_text: Optional[str] = None,
        submit_for_approval: bool = True,
        actor: str = "linkedin-humanizer-audit",
    ) -> dict[str, Any]:
        with self.db.transaction() as conn:
            draft = conn.execute("SELECT * FROM drafts WHERE id = ?", (draft_id,)).fetchone()
            if not draft:
                raise LifecycleError(f"Draft {draft_id} not found.")
            if draft["current_state"] != "HUMANIZED":
                raise LifecycleError(
                    f"Draft {draft_id} must be HUMANIZED before QUALITY_CHECKED (got {draft['current_state']})."
                )
            current_ver = conn.execute(
                "SELECT * FROM content_versions WHERE id = ?", (draft["current_version_id"],)
            ).fetchone()
            text = normalize_content(content_text) if content_text is not None else current_ver["content_text"]
            content_hash = compute_content_hash(text)
            next_num = int(current_ver["version_number"]) + 1
            now = utc_now_iso()

            v_cur = conn.execute(
                """
                INSERT INTO content_versions (
                    draft_id, version_number, stage, content_text, content_hash,
                    hook_text, cta_text, hashtags_json, audit_report_json, created_by, created_at
                )
                VALUES (?, ?, 'QUALITY_CHECKED', ?, ?, ?, ?, ?, ?, ?, ?)
                """,
                (
                    draft_id,
                    next_num,
                    text,
                    content_hash,
                    current_ver["hook_text"],
                    current_ver["cta_text"],
                    current_ver["hashtags_json"],
                    json.dumps(audit_report, ensure_ascii=False),
                    actor,
                    now,
                ),
            )
            version_id = int(v_cur.lastrowid)
            final_state = "PENDING_APPROVAL" if submit_for_approval else "QUALITY_CHECKED"
            conn.execute(
                "UPDATE drafts SET current_state = ?, current_version_id = ?, updated_at = ? WHERE id = ?",
                (final_state, version_id, now, draft_id),
            )
            self.db.write_audit(
                conn,
                event_type="draft.quality_checked",
                actor=actor,
                entity_type="draft",
                entity_id=draft_id,
                details={"version_id": version_id, "state": final_state, "content_hash": content_hash},
            )
        return {"draft_id": draft_id, "version_id": version_id, "state": final_state, "content_hash": content_hash}

    def edit_draft(
        self,
        *,
        draft_id: int,
        new_content_text: str,
        edited_by: str,
        hook_text: Optional[str] = None,
        cta_text: Optional[str] = None,
        hashtags: Optional[list[str]] = None,
    ) -> dict[str, Any]:
        """Edit a draft, create a new version, and invalidate any previous approval/queue."""
        normalized = normalize_content(new_content_text)
        new_hash = compute_content_hash(normalized)
        now = utc_now_iso()

        with self.db.transaction() as conn:
            draft = conn.execute("SELECT * FROM drafts WHERE id = ?", (draft_id,)).fetchone()
            if not draft:
                raise LifecycleError(f"Draft {draft_id} not found.")
            if draft["current_state"] == "PUBLISHED":
                raise LifecycleError(f"Draft {draft_id} is already PUBLISHED and cannot be edited.")

            # Refuse editing while an API call is actively in flight or ambiguous.
            in_flight = conn.execute(
                "SELECT id, status FROM publish_queue WHERE draft_id = ? AND status IN ('PUBLISHING', 'AMBIGUOUS_TIMEOUT')",
                (draft_id,),
            ).fetchone()
            if in_flight:
                raise LifecycleError(
                    f"Draft {draft_id} has queue entry {in_flight['id']} in state {in_flight['status']}; resolve first."
                )

            current_ver = conn.execute(
                "SELECT * FROM content_versions WHERE id = ?", (draft["current_version_id"],)
            ).fetchone()
            max_row = conn.execute(
                "SELECT COALESCE(MAX(version_number), 0) AS max_v FROM content_versions WHERE draft_id = ?",
                (draft_id,),
            ).fetchone()
            next_num = int(max_row["max_v"]) + 1

            v_cur = conn.execute(
                """
                INSERT INTO content_versions (
                    draft_id, version_number, stage, content_text, content_hash,
                    hook_text, cta_text, hashtags_json, audit_report_json, created_by, created_at
                )
                VALUES (?, ?, 'EDITED', ?, ?, ?, ?, ?, '{}', ?, ?)
                """,
                (
                    draft_id,
                    next_num,
                    normalized,
                    new_hash,
                    hook_text if hook_text is not None else current_ver["hook_text"],
                    cta_text if cta_text is not None else current_ver["cta_text"],
                    json.dumps(hashtags, ensure_ascii=False)
                    if hashtags is not None
                    else current_ver["hashtags_json"],
                    edited_by,
                    now,
                ),
            )
            version_id = int(v_cur.lastrowid)

            # Mandatory rule: any edit invalidates previous approvals and cancels queued items.
            inv = conn.execute(
                "UPDATE approvals SET is_active = 0 WHERE draft_id = ? AND is_active = 1",
                (draft_id,),
            )
            q_inv = conn.execute(
                """
                UPDATE publish_queue
                SET status = 'CANCELLED', last_error = 'Invalidated by content edit', updated_at = ?
                WHERE draft_id = ? AND status = 'QUEUED'
                """,
                (now, draft_id),
            )
            conn.execute(
                "UPDATE drafts SET current_state = 'EDITED', current_version_id = ?, updated_at = ? WHERE id = ?",
                (version_id, now, draft_id),
            )
            self.db.write_audit(
                conn,
                event_type="draft.edited",
                actor=edited_by,
                entity_type="draft",
                entity_id=draft_id,
                details={
                    "version_id": version_id,
                    "content_hash": new_hash,
                    "invalidated_approvals": inv.rowcount,
                    "cancelled_queue_items": q_inv.rowcount,
                },
            )
        return {
            "draft_id": draft_id,
            "version_id": version_id,
            "state": "EDITED",
            "content_hash": new_hash,
            "invalidated_approvals": inv.rowcount,
            "cancelled_queue_items": q_inv.rowcount,
        }

    def submit_for_approval(self, *, draft_id: int, actor: str) -> dict[str, Any]:
        now = utc_now_iso()
        with self.db.transaction() as conn:
            draft = conn.execute("SELECT * FROM drafts WHERE id = ?", (draft_id,)).fetchone()
            if not draft:
                raise LifecycleError(f"Draft {draft_id} not found.")
            if draft["current_state"] not in ("QUALITY_CHECKED", "EDITED"):
                raise LifecycleError(
                    f"Cannot submit draft {draft_id} from state {draft['current_state']} to PENDING_APPROVAL."
                )
            conn.execute(
                "UPDATE drafts SET current_state = 'PENDING_APPROVAL', updated_at = ? WHERE id = ?",
                (now, draft_id),
            )
            self.db.write_audit(
                conn,
                event_type="draft.submitted_for_approval",
                actor=actor,
                entity_type="draft",
                entity_id=draft_id,
                details={"version_id": draft["current_version_id"]},
            )
        return {"draft_id": draft_id, "state": "PENDING_APPROVAL"}

    def approve_draft(
        self,
        *,
        draft_id: int,
        decided_by: str,
        note: str = "",
    ) -> dict[str, Any]:
        owner = _assert_human_owner(decided_by)
        now = utc_now_iso()

        with self.db.transaction() as conn:
            draft = conn.execute("SELECT * FROM drafts WHERE id = ?", (draft_id,)).fetchone()
            if not draft:
                raise LifecycleError(f"Draft {draft_id} not found.")
            if draft["current_state"] not in ("PENDING_APPROVAL", "QUALITY_CHECKED", "EDITED"):
                raise LifecycleError(
                    f"Draft {draft_id} in state {draft['current_state']} cannot be approved directly."
                )
            version = conn.execute(
                "SELECT * FROM content_versions WHERE id = ?", (draft["current_version_id"],)
            ).fetchone()
            if not version:
                raise LifecycleError(f"Draft {draft_id} has no active content version.")
            recomputed = compute_content_hash(version["content_text"])
            if recomputed != version["content_hash"]:
                raise LifecycleError("Content hash mismatch on version record.")

            conn.execute(
                "UPDATE approvals SET is_active = 0 WHERE draft_id = ? AND is_active = 1",
                (draft_id,),
            )
            a_cur = conn.execute(
                """
                INSERT INTO approvals (
                    draft_id, version_id, approved_content_hash, decision,
                    is_active, decision_note, decided_by, decided_at
                )
                VALUES (?, ?, ?, 'APPROVED', 1, ?, ?, ?)
                """,
                (draft_id, version["id"], recomputed, note, owner, now),
            )
            approval_id = int(a_cur.lastrowid)
            conn.execute(
                "UPDATE drafts SET current_state = 'APPROVED', updated_at = ? WHERE id = ?",
                (now, draft_id),
            )
            self.db.write_audit(
                conn,
                event_type="draft.approved",
                actor=owner,
                entity_type="approval",
                entity_id=approval_id,
                details={
                    "draft_id": draft_id,
                    "version_id": version["id"],
                    "approved_content_hash": recomputed,
                },
            )
        return {
            "approval_id": approval_id,
            "draft_id": draft_id,
            "version_id": version["id"],
            "approved_content_hash": recomputed,
            "state": "APPROVED",
            "decided_at": now,
        }

    def reject_draft(
        self,
        *,
        draft_id: int,
        decided_by: str,
        note: str = "",
    ) -> dict[str, Any]:
        owner = _assert_human_owner(decided_by)
        now = utc_now_iso()

        with self.db.transaction() as conn:
            draft = conn.execute("SELECT * FROM drafts WHERE id = ?", (draft_id,)).fetchone()
            if not draft:
                raise LifecycleError(f"Draft {draft_id} not found.")
            if draft["current_state"] == "PUBLISHED":
                raise LifecycleError("Cannot reject an already published post.")
            version = conn.execute(
                "SELECT * FROM content_versions WHERE id = ?", (draft["current_version_id"],)
            ).fetchone()
            conn.execute(
                "UPDATE approvals SET is_active = 0 WHERE draft_id = ? AND is_active = 1",
                (draft_id,),
            )
            conn.execute(
                """
                UPDATE publish_queue
                SET status = 'CANCELLED', last_error = 'Draft rejected by owner', updated_at = ?
                WHERE draft_id = ? AND status = 'QUEUED'
                """,
                (now, draft_id),
            )
            a_cur = conn.execute(
                """
                INSERT INTO approvals (
                    draft_id, version_id, approved_content_hash, decision,
                    is_active, decision_note, decided_by, decided_at
                )
                VALUES (?, ?, ?, 'REJECTED', 0, ?, ?, ?)
                """,
                (draft_id, version["id"], version["content_hash"], note, owner, now),
            )
            conn.execute(
                "UPDATE drafts SET current_state = 'REJECTED', updated_at = ? WHERE id = ?",
                (now, draft_id),
            )
            self.db.write_audit(
                conn,
                event_type="draft.rejected",
                actor=owner,
                entity_type="approval",
                entity_id=int(a_cur.lastrowid),
                details={"draft_id": draft_id, "version_id": version["id"], "note": note},
            )
        return {"draft_id": draft_id, "state": "REJECTED"}

    def queue_approved_post(
        self,
        *,
        draft_id: int,
        scheduled_for_local: str,
        scheduled_timezone: str = "Asia/Kolkata",
        actor: str,
        max_attempts: int = 3,
    ) -> dict[str, Any]:
        owner = _assert_human_owner(actor)
        scheduled_utc = to_utc_iso(scheduled_for_local, scheduled_timezone)
        now = utc_now_iso()
        idempotency_key = f"draft-{draft_id}-{uuid.uuid4().hex}"

        with self.db.transaction() as conn:
            draft = conn.execute("SELECT * FROM drafts WHERE id = ?", (draft_id,)).fetchone()
            if not draft:
                raise LifecycleError(f"Draft {draft_id} not found.")
            if draft["current_state"] != "APPROVED":
                raise LifecycleError(
                    f"Only APPROVED posts can enter the queue (draft {draft_id} is {draft['current_state']})."
                )
            already_done = conn.execute(
                "SELECT id, status FROM publish_queue WHERE draft_id = ? AND status IN ('QUEUED', 'PUBLISHING', 'AMBIGUOUS_TIMEOUT', 'PUBLISHED')",
                (draft_id,),
            ).fetchone()
            if already_done:
                raise LifecycleError(
                    f"Duplicate publication blocked: draft {draft_id} already has queue entry {already_done['id']} ({already_done['status']})."
                )

            approval = conn.execute(
                """
                SELECT * FROM approvals
                WHERE draft_id = ? AND is_active = 1 AND decision = 'APPROVED'
                ORDER BY id DESC LIMIT 1
                """,
                (draft_id,),
            ).fetchone()
            if not approval:
                raise LifecycleError(f"No active approval record found for draft {draft_id}.")

            version = conn.execute(
                "SELECT * FROM content_versions WHERE id = ?", (draft["current_version_id"],)
            ).fetchone()
            if not version or version["id"] != approval["version_id"]:
                raise LifecycleError("Approval does not match the current draft version; re-approval required.")
            if compute_content_hash(version["content_text"]) != approval["approved_content_hash"]:
                raise LifecycleError("Approved content hash mismatch; refusing to queue.")

            q_cur = conn.execute(
                """
                INSERT INTO publish_queue (
                    draft_id, version_id, approval_id, approved_content_hash,
                    scheduled_for_utc, scheduled_timezone, status, idempotency_key,
                    attempt_count, max_attempts, created_at, updated_at
                )
                VALUES (?, ?, ?, ?, ?, ?, 'QUEUED', ?, 0, ?, ?, ?)
                """,
                (
                    draft_id,
                    version["id"],
                    approval["id"],
                    approval["approved_content_hash"],
                    scheduled_utc,
                    scheduled_timezone,
                    idempotency_key,
                    max(1, int(max_attempts)),
                    now,
                    now,
                ),
            )
            queue_id = int(q_cur.lastrowid)
            conn.execute(
                "UPDATE drafts SET current_state = 'QUEUED', updated_at = ? WHERE id = ?",
                (now, draft_id),
            )
            self.db.write_audit(
                conn,
                event_type="queue.enqueued",
                actor=owner,
                entity_type="publish_queue",
                entity_id=queue_id,
                details={
                    "draft_id": draft_id,
                    "approval_id": approval["id"],
                    "scheduled_for_utc": scheduled_utc,
                    "scheduled_timezone": scheduled_timezone,
                },
            )
        return {
            "queue_id": queue_id,
            "draft_id": draft_id,
            "approval_id": approval["id"],
            "status": "QUEUED",
            "scheduled_for_utc": scheduled_utc,
            "idempotency_key": idempotency_key,
        }

    def claim_for_publish(self, *, queue_id: int, actor: str = "scheduler") -> dict[str, Any]:
        """Verify approval + content hash immediately before publishing and lock atomically."""
        now = utc_now_iso()
        with self.db.transaction() as conn:
            row = conn.execute("SELECT * FROM publish_queue WHERE id = ?", (queue_id,)).fetchone()
            if not row:
                raise LifecycleError(f"Queue item {queue_id} not found.")
            if row["status"] != "QUEUED":
                raise LifecycleError(f"Queue item {queue_id} is {row['status']}, not QUEUED.")

            draft = conn.execute("SELECT * FROM drafts WHERE id = ?", (row["draft_id"],)).fetchone()
            if not draft or draft["current_state"] != "QUEUED":
                raise LifecycleError(f"Draft {row['draft_id']} is not in QUEUED state.")

            prior_pub = conn.execute(
                "SELECT id FROM publish_queue WHERE draft_id = ? AND status = 'PUBLISHED'",
                (row["draft_id"],),
            ).fetchone()
            if prior_pub:
                raise LifecycleError(f"Duplicate publication blocked for draft {row['draft_id']}.")

            approval = conn.execute("SELECT * FROM approvals WHERE id = ?", (row["approval_id"],)).fetchone()
            if not approval or approval["is_active"] != 1 or approval["decision"] != "APPROVED":
                raise LifecycleError("Approval was invalidated or revoked; refusing to publish.")

            version = conn.execute("SELECT * FROM content_versions WHERE id = ?", (row["version_id"],)).fetchone()
            if not version or draft["current_version_id"] != version["id"]:
                raise LifecycleError("Queued version is no longer the current draft version.")

            actual_hash = compute_content_hash(version["content_text"])
            if actual_hash != row["approved_content_hash"] or actual_hash != approval["approved_content_hash"]:
                raise LifecycleError("Pre-publish content hash verification failed.")

            conn.execute(
                "UPDATE publish_queue SET status = 'PUBLISHING', locked_at = ?, updated_at = ? WHERE id = ?",
                (now, now, queue_id),
            )
            self.db.write_audit(
                conn,
                event_type="queue.publish_claimed",
                actor=actor,
                entity_type="publish_queue",
                entity_id=queue_id,
                details={"draft_id": row["draft_id"], "verified_hash": actual_hash},
            )
        return {
            "queue_id": queue_id,
            "draft_id": row["draft_id"],
            "version_id": version["id"],
            "content_text": version["content_text"],
            "approved_content_hash": actual_hash,
            "idempotency_key": row["idempotency_key"],
        }

    def record_publish_success(
        self,
        *,
        queue_id: int,
        linkedin_post_urn: str,
        http_status: int = 201,
        actor: str = "scheduler",
    ) -> dict[str, Any]:
        now = utc_now_iso()
        with self.db.transaction() as conn:
            row = conn.execute("SELECT * FROM publish_queue WHERE id = ?", (queue_id,)).fetchone()
            if not row:
                raise LifecycleError(f"Queue item {queue_id} not found.")
            if row["status"] not in ("PUBLISHING", "AMBIGUOUS_TIMEOUT"):
                raise LifecycleError(f"Cannot mark queue {queue_id} published from {row['status']}.")
            attempt_no = int(row["attempt_count"]) + 1
            conn.execute(
                """
                INSERT INTO publish_attempts (
                    queue_id, attempt_number, attempted_at, http_status,
                    linkedin_post_urn, retryable, is_ambiguous
                )
                VALUES (?, ?, ?, ?, ?, 0, 0)
                """,
                (queue_id, attempt_no, now, http_status, linkedin_post_urn),
            )
            conn.execute(
                """
                UPDATE publish_queue
                SET status = 'PUBLISHED', attempt_count = ?, linkedin_post_urn = ?,
                    last_error = NULL, locked_at = NULL, updated_at = ?
                WHERE id = ?
                """,
                (attempt_no, linkedin_post_urn, now, queue_id),
            )
            conn.execute(
                "UPDATE drafts SET current_state = 'PUBLISHED', updated_at = ? WHERE id = ?",
                (now, row["draft_id"]),
            )
            self.db.write_audit(
                conn,
                event_type="queue.published",
                actor=actor,
                entity_type="publish_queue",
                entity_id=queue_id,
                details={"draft_id": row["draft_id"], "linkedin_post_urn": linkedin_post_urn},
            )
        return {"queue_id": queue_id, "status": "PUBLISHED", "linkedin_post_urn": linkedin_post_urn}

    def record_ambiguous_timeout(
        self,
        *,
        queue_id: int,
        error_message: str,
        actor: str = "scheduler",
    ) -> dict[str, Any]:
        """Halt automatic retries when an API call times out ambiguously to avoid duplicates."""
        now = utc_now_iso()
        with self.db.transaction() as conn:
            row = conn.execute("SELECT * FROM publish_queue WHERE id = ?", (queue_id,)).fetchone()
            if not row:
                raise LifecycleError(f"Queue item {queue_id} not found.")
            attempt_no = int(row["attempt_count"]) + 1
            conn.execute(
                """
                INSERT INTO publish_attempts (
                    queue_id, attempt_number, attempted_at, error_code,
                    error_message, retryable, is_ambiguous
                )
                VALUES (?, ?, ?, 'AMBIGUOUS_TIMEOUT', ?, 0, 1)
                """,
                (queue_id, attempt_no, now, error_message),
            )
            conn.execute(
                """
                UPDATE publish_queue
                SET status = 'AMBIGUOUS_TIMEOUT', attempt_count = ?,
                    last_error = ?, locked_at = NULL, updated_at = ?
                WHERE id = ?
                """,
                (attempt_no, error_message, now, queue_id),
            )
            conn.execute(
                "UPDATE drafts SET current_state = 'FAILED', updated_at = ? WHERE id = ?",
                (now, row["draft_id"]),
            )
            self.db.write_audit(
                conn,
                event_type="queue.ambiguous_timeout",
                actor=actor,
                entity_type="publish_queue",
                entity_id=queue_id,
                details={"draft_id": row["draft_id"], "error": error_message},
            )
        return {"queue_id": queue_id, "status": "AMBIGUOUS_TIMEOUT"}

    def cancel_queued_post(self, *, queue_id: int, actor: str, reason: str = "Cancelled by owner") -> dict[str, Any]:
        owner = _assert_human_owner(actor)
        now = utc_now_iso()
        with self.db.transaction() as conn:
            row = conn.execute("SELECT * FROM publish_queue WHERE id = ?", (queue_id,)).fetchone()
            if not row:
                raise LifecycleError(f"Queue item {queue_id} not found.")
            if row["status"] != "QUEUED":
                raise LifecycleError(f"Only QUEUED posts can be cancelled (status is {row['status']}).")
            conn.execute(
                "UPDATE publish_queue SET status = 'CANCELLED', last_error = ?, updated_at = ? WHERE id = ?",
                (reason, now, queue_id),
            )
            conn.execute(
                "UPDATE drafts SET current_state = 'CANCELLED', updated_at = ? WHERE id = ?",
                (now, row["draft_id"]),
            )
            self.db.write_audit(
                conn,
                event_type="queue.cancelled",
                actor=owner,
                entity_type="publish_queue",
                entity_id=queue_id,
                details={"draft_id": row["draft_id"], "reason": reason},
            )
        return {"queue_id": queue_id, "status": "CANCELLED"}

    def _add_pipeline_version(
        self,
        *,
        draft_id: int,
        expected_states: tuple[str, ...],
        new_state: str,
        content_text: str,
        hook_text: str,
        cta_text: str,
        hashtags: Optional[list[str]],
        audit_report: Optional[dict[str, Any]],
        actor: str,
    ) -> dict[str, Any]:
        normalized = normalize_content(content_text)
        content_hash = compute_content_hash(normalized)
        now = utc_now_iso()
        with self.db.transaction() as conn:
            draft = conn.execute("SELECT * FROM drafts WHERE id = ?", (draft_id,)).fetchone()
            if not draft:
                raise LifecycleError(f"Draft {draft_id} not found.")
            if draft["current_state"] not in expected_states:
                raise LifecycleError(
                    f"Draft {draft_id} must be in {expected_states} before {new_state} (got {draft['current_state']})."
                )
            current_ver = conn.execute(
                "SELECT * FROM content_versions WHERE id = ?", (draft["current_version_id"],)
            ).fetchone()
            next_num = int(current_ver["version_number"]) + 1
            v_cur = conn.execute(
                """
                INSERT INTO content_versions (
                    draft_id, version_number, stage, content_text, content_hash,
                    hook_text, cta_text, hashtags_json, audit_report_json, created_by, created_at
                )
                VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                """,
                (
                    draft_id,
                    next_num,
                    new_state,
                    normalized,
                    content_hash,
                    hook_text or current_ver["hook_text"],
                    cta_text or current_ver["cta_text"],
                    json.dumps(hashtags, ensure_ascii=False)
                    if hashtags is not None
                    else current_ver["hashtags_json"],
                    json.dumps(audit_report or {}, ensure_ascii=False),
                    actor,
                    now,
                ),
            )
            version_id = int(v_cur.lastrowid)
            conn.execute(
                "UPDATE drafts SET current_state = ?, current_version_id = ?, updated_at = ? WHERE id = ?",
                (new_state, version_id, now, draft_id),
            )
            self.db.write_audit(
                conn,
                event_type=f"draft.{new_state.lower()}",
                actor=actor,
                entity_type="draft",
                entity_id=draft_id,
                details={"version_id": version_id, "content_hash": content_hash},
            )
        return {"draft_id": draft_id, "version_id": version_id, "state": new_state, "content_hash": content_hash}
