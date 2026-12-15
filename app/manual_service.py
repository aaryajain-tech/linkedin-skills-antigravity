"""Manual Publishing Edition lifecycle, calendar scheduling, and confirmation backend (Stage 2).

Strictly isolated from Automated Edition modules:
- Zero imports from `app.oauth`, `app.token_manager`, `app.publisher`,
  `app.scheduler`, `app.crypto`, or `requests`.
- Zero background scheduler threads or outbound LinkedIn API calls.
- Reuses `PostLifecycleService` and the existing SQLite schema (`data/manual_studio.db`)
  without modifying any database tables.
- Keeps manual post URLs strictly separate from `linkedin_post_urn` (which stays
  NULL for all Manual Edition records).
"""
from __future__ import annotations

import calendar
from datetime import date, datetime, timedelta, timezone
import json
import re
from typing import Any, Optional
from urllib.parse import urlparse
import uuid
from zoneinfo import ZoneInfo, ZoneInfoNotFoundError

from .db import Database
from .lifecycle import (
    AuthorizationError,
    LifecycleError,
    PostLifecycleService,
    compute_content_hash,
)

DEFAULT_MANUAL_TIMEZONE = "Asia/Kolkata"
_AI_ACTORS = frozenset({"ai", "ai_agent", "agent", "assistant", "llm", "model"})


class ManualScheduleError(ValueError):
    """Raised when a manual schedule timestamp, timezone, fold, or window is invalid."""


class ManualConfirmationError(ValueError):
    """Raised when manual publication confirmation, URL validation, or copy state fails."""


def _utc_now(now: Optional[datetime] = None) -> datetime:
    if now is None:
        return datetime.now(timezone.utc)
    if now.tzinfo is None:
        return now.replace(tzinfo=timezone.utc)
    return now.astimezone(timezone.utc)


def _parse_iso_utc(raw: str) -> datetime:
    dt = datetime.fromisoformat(raw)
    if dt.tzinfo is None:
        return dt.replace(tzinfo=timezone.utc)
    return dt.astimezone(timezone.utc)


def _assert_human_owner(actor: str) -> str:
    cleaned = (actor or "").strip()
    if not cleaned or cleaned.lower() in _AI_ACTORS:
        raise AuthorizationError(
            "AI agents cannot schedule, reschedule, cancel, confirm, or record failures; "
            "explicit human owner action is required."
        )
    return cleaned


def validate_timezone_name(tz_name: Optional[str]) -> str:
    """Validate an IANA timezone identifier, defaulting to `Asia/Kolkata`."""
    cleaned = (tz_name or "").strip() or DEFAULT_MANUAL_TIMEZONE
    try:
        ZoneInfo(cleaned)
    except ZoneInfoNotFoundError as exc:
        raise ManualScheduleError(f"Unknown schedule timezone: {cleaned!r}") from exc
    return cleaned


def analyze_manual_schedule(
    scheduled_for_local: str,
    tz_name: str = DEFAULT_MANUAL_TIMEZONE,
    *,
    fold: int = 0,
    now: Optional[datetime] = None,
    reject_past: bool = True,
) -> dict[str, Any]:
    """Validate and convert a local schedule timestamp into UTC + display metadata.

    Handles:
    - Malformed ISO timestamps and non-string inputs.
    - Unknown timezone names.
    - Nonexistent DST spring-forward gap times (rejected with `ManualScheduleError`).
    - Ambiguous DST fall-back fold times via explicit `fold` (0 or 1), flagging `is_ambiguous`.
    - Past scheduling rejection when `reject_past=True`.
    """
    cleaned_tz = validate_timezone_name(tz_name)
    tz = ZoneInfo(cleaned_tz)

    if not isinstance(scheduled_for_local, str):
        raise ManualScheduleError("Schedule timestamp must be an ISO-8601 string.")
    raw_ts = scheduled_for_local.strip()
    if not raw_ts or "-" not in raw_ts:
        raise ManualScheduleError(f"Invalid ISO schedule timestamp: {scheduled_for_local!r}")
    try:
        parsed = datetime.fromisoformat(raw_ts)
    except ValueError as exc:
        raise ManualScheduleError(f"Invalid ISO schedule timestamp: {raw_ts!r}") from exc

    if fold not in (0, 1):
        raise ManualScheduleError("DST fold must be 0 or 1.")

    is_ambiguous = False
    if parsed.tzinfo is None:
        localized = parsed.replace(tzinfo=tz, fold=fold)
        utc_dt = localized.astimezone(timezone.utc)
        round_trip = utc_dt.astimezone(tz)
        if round_trip.replace(tzinfo=None) != parsed:
            raise ManualScheduleError(
                f"Local time {raw_ts!r} does not exist in timezone {cleaned_tz!r} (DST gap)."
            )
        utc_fold0 = parsed.replace(tzinfo=tz, fold=0).astimezone(timezone.utc)
        utc_fold1 = parsed.replace(tzinfo=tz, fold=1).astimezone(timezone.utc)
        is_ambiguous = utc_fold0 != utc_fold1
    else:
        utc_dt = parsed.astimezone(timezone.utc)
        localized = utc_dt.astimezone(tz)

    if reject_past:
        current_utc = _utc_now(now)
        if utc_dt <= current_utc:
            raise ManualScheduleError("Scheduled time must be in the future; past scheduling is not allowed.")

    return {
        "utc_iso": utc_dt.isoformat(timespec="seconds"),
        "local_iso": localized.isoformat(timespec="seconds"),
        "local_display": localized.strftime("%Y-%m-%d %H:%M %Z"),
        "timezone": cleaned_tz,
        "fold": fold,
        "is_ambiguous": is_ambiguous,
    }


def resolve_manual_schedule_utc(
    scheduled_for_local: str,
    tz_name: str = DEFAULT_MANUAL_TIMEZONE,
    *,
    fold: int = 0,
    now: Optional[datetime] = None,
    reject_past: bool = True,
) -> tuple[str, str]:
    """Convert a local schedule timestamp to `(utc_iso, normalized_tz_name)`."""
    info = analyze_manual_schedule(
        scheduled_for_local,
        tz_name,
        fold=fold,
        now=now,
        reject_past=reject_past,
    )
    return info["utc_iso"], info["timezone"]


def utc_to_local(utc_iso: str, tz_name: str = DEFAULT_MANUAL_TIMEZONE) -> dict[str, str]:
    """Convert a stored UTC ISO-8601 timestamp back into the configured local timezone."""
    cleaned_tz = validate_timezone_name(tz_name)
    tz = ZoneInfo(cleaned_tz)
    if not isinstance(utc_iso, str) or not utc_iso.strip():
        raise ManualScheduleError("UTC timestamp cannot be empty.")
    try:
        utc_dt = _parse_iso_utc(utc_iso.strip())
    except ValueError as exc:
        raise ManualScheduleError(f"Invalid stored UTC timestamp: {utc_iso!r}") from exc
    local_dt = utc_dt.astimezone(tz)
    return {
        "utc_iso": utc_dt.isoformat(timespec="seconds"),
        "local_iso": local_dt.isoformat(timespec="seconds"),
        "local_display": local_dt.strftime("%Y-%m-%d %H:%M %Z"),
        "timezone": cleaned_tz,
    }


def validate_manual_post_url(manual_post_url: Optional[str]) -> Optional[str]:
    """Validate an optional human-supplied LinkedIn post URL (`https://...linkedin.com/...`)."""
    if manual_post_url is None:
        return None
    if not isinstance(manual_post_url, str):
        raise ManualConfirmationError("Manual LinkedIn post URL must be a string.")
    cleaned = manual_post_url.strip()
    if not cleaned:
        return None
    if any(ch.isspace() for ch in cleaned):
        raise ManualConfirmationError("Manual LinkedIn post URL must not contain whitespace.")
    parsed = urlparse(cleaned)
    host = (parsed.hostname or "").lower()
    if parsed.scheme.lower() != "https" or not host:
        raise ManualConfirmationError("Manual LinkedIn post URL must use https:// with a valid host.")
    if host != "linkedin.com" and not host.endswith(".linkedin.com"):
        raise ManualConfirmationError("Manual LinkedIn post URL must point to linkedin.com.")
    if not parsed.path or parsed.path == "/":
        raise ManualConfirmationError("Manual LinkedIn post URL must include a post path.")
    return cleaned


class ManualPublishingService:
    """Backend service for Manual Publishing Edition drafts, calendar slots, and confirmations."""

    def __init__(
        self,
        db: Database,
        *,
        default_timezone: str = DEFAULT_MANUAL_TIMEZONE,
        lifecycle: Optional[PostLifecycleService] = None,
    ):
        self.db = db
        self.default_timezone = validate_timezone_name(default_timezone)
        self.lifecycle = lifecycle or PostLifecycleService(db)

    # ------------------------------------------------------------------
    # 1-6. Core Draft, Humanization, Audit, Editing, Approval & Rejection
    # ------------------------------------------------------------------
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
        return self.lifecycle.create_draft(
            title=title,
            topic=topic,
            source_skill=source_skill,
            target_audience=target_audience,
            content_text=content_text,
            hook_text=hook_text,
            cta_text=cta_text,
            hashtags=hashtags,
            created_by=created_by,
        )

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
        return self.lifecycle.record_humanized(
            draft_id=draft_id,
            content_text=content_text,
            hook_text=hook_text,
            cta_text=cta_text,
            hashtags=hashtags,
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
        return self.lifecycle.record_quality_checked(
            draft_id=draft_id,
            audit_report=audit_report,
            content_text=content_text,
            submit_for_approval=submit_for_approval,
            actor=actor,
        )

    def edit_draft(
        self,
        *,
        draft_id: int,
        new_content_text: str,
        edited_by: str,
        hook_text: Optional[str] = None,
        cta_text: Optional[str] = None,
    ) -> dict[str, Any]:
        return self.lifecycle.edit_draft(
            draft_id=draft_id,
            new_content_text=new_content_text,
            edited_by=edited_by,
            hook_text=hook_text,
            cta_text=cta_text,
        )

    def approve_draft(
        self,
        *,
        draft_id: int,
        decided_by: str,
        note: str = "",
    ) -> dict[str, Any]:
        return self.lifecycle.approve_draft(
            draft_id=draft_id,
            decided_by=decided_by,
            note=note,
        )

    def reject_draft(
        self,
        *,
        draft_id: int,
        decided_by: str,
        note: str = "",
    ) -> dict[str, Any]:
        return self.lifecycle.reject_draft(
            draft_id=draft_id,
            decided_by=decided_by,
            note=note,
        )

    # ------------------------------------------------------------------
    # 7-9. Calendar Scheduling, Cancellation & Rescheduling (Reminder Only)
    # ------------------------------------------------------------------
    def schedule_draft(
        self,
        *,
        draft_id: int,
        scheduled_for_local: str,
        actor: str,
        scheduled_timezone: Optional[str] = None,
        fold: int = 0,
        now: Optional[datetime] = None,
    ) -> dict[str, Any]:
        owner = _assert_human_owner(actor)
        tz_name = validate_timezone_name(scheduled_timezone or self.default_timezone)
        schedule_info = analyze_manual_schedule(
            scheduled_for_local,
            tz_name,
            fold=fold,
            now=now,
            reject_past=True,
        )
        # Pass the resolved UTC timestamp so explicit DST fold=1 is preserved accurately
        # while still recording the requested IANA timezone in `scheduled_timezone`.
        res = self.lifecycle.queue_approved_post(
            draft_id=draft_id,
            scheduled_for_local=schedule_info["utc_iso"],
            scheduled_timezone=schedule_info["timezone"],
            actor=owner,
            max_attempts=1,
        )
        res.update(
            {
                "local_iso": schedule_info["local_iso"],
                "local_display": schedule_info["local_display"],
                "timezone": schedule_info["timezone"],
                "is_ambiguous": schedule_info["is_ambiguous"],
            }
        )
        return res

    def cancel_scheduled_draft(
        self,
        *,
        queue_id: int,
        actor: str,
        reason: str = "Cancelled by owner",
    ) -> dict[str, Any]:
        return self.lifecycle.cancel_queued_post(
            queue_id=queue_id,
            actor=actor,
            reason=reason,
        )

    def reschedule_scheduled_draft(
        self,
        *,
        queue_id: int,
        scheduled_for_local: str,
        actor: str,
        scheduled_timezone: Optional[str] = None,
        fold: int = 0,
        now: Optional[datetime] = None,
    ) -> dict[str, Any]:
        owner = _assert_human_owner(actor)
        tz_name = validate_timezone_name(scheduled_timezone or self.default_timezone)
        schedule_info = analyze_manual_schedule(
            scheduled_for_local,
            tz_name,
            fold=fold,
            now=now,
            reject_past=True,
        )
        now_iso = _utc_now(now).isoformat(timespec="seconds")

        with self.db.transaction() as conn:
            row = conn.execute("SELECT * FROM publish_queue WHERE id = ?", (queue_id,)).fetchone()
            if not row:
                raise LifecycleError(f"Queue item {queue_id} not found.")
            if row["status"] != "QUEUED":
                raise LifecycleError(f"Only QUEUED calendar entries can be rescheduled (got {row['status']}).")

            draft = conn.execute("SELECT * FROM drafts WHERE id = ?", (row["draft_id"],)).fetchone()
            if not draft or draft["current_state"] != "QUEUED":
                raise LifecycleError("Queued draft state mismatch; cannot reschedule.")

            already_pub = conn.execute(
                "SELECT id FROM publish_queue WHERE draft_id = ? AND status = 'PUBLISHED'",
                (row["draft_id"],),
            ).fetchone()
            if already_pub:
                raise LifecycleError("Cannot reschedule an already published post.")

            approval = conn.execute("SELECT * FROM approvals WHERE id = ?", (row["approval_id"],)).fetchone()
            if not approval or approval["is_active"] != 1 or approval["decision"] != "APPROVED":
                raise LifecycleError("Approval was invalidated; re-approval is required before rescheduling.")

            version = conn.execute("SELECT * FROM content_versions WHERE id = ?", (row["version_id"],)).fetchone()
            if not version or draft["current_version_id"] != version["id"]:
                raise LifecycleError("Draft version changed after approval; re-approval is required.")
            actual_hash = compute_content_hash(version["content_text"])
            if actual_hash != approval["approved_content_hash"] or actual_hash != row["approved_content_hash"]:
                raise LifecycleError("Approved content hash mismatch; refusing to reschedule.")

            conn.execute(
                """
                UPDATE publish_queue
                SET scheduled_for_utc = ?, scheduled_timezone = ?, updated_at = ?
                WHERE id = ?
                """,
                (schedule_info["utc_iso"], schedule_info["timezone"], now_iso, queue_id),
            )
            self.db.write_audit(
                conn,
                event_type="manual.rescheduled",
                actor=owner,
                entity_type="publish_queue",
                entity_id=queue_id,
                details={
                    "draft_id": row["draft_id"],
                    "previous_scheduled_for_utc": row["scheduled_for_utc"],
                    "scheduled_for_utc": schedule_info["utc_iso"],
                    "scheduled_timezone": schedule_info["timezone"],
                },
            )

        return {
            "queue_id": queue_id,
            "draft_id": row["draft_id"],
            "status": "QUEUED",
            "scheduled_for_utc": schedule_info["utc_iso"],
            "local_iso": schedule_info["local_iso"],
            "local_display": schedule_info["local_display"],
            "timezone": schedule_info["timezone"],
            "is_ambiguous": schedule_info["is_ambiguous"],
        }

    # ------------------------------------------------------------------
    # 10-11 & Exact Approved Copy Integrity
    # ------------------------------------------------------------------
    def get_approved_copy_payload(self, *, draft_id: int) -> dict[str, Any]:
        """Return exact verified approved post text for manual copy-paste.

        Refuses unapproved, edited, rejected, or hash-mismatched content.
        """
        with self.db.read() as conn:
            draft = conn.execute("SELECT * FROM drafts WHERE id = ?", (draft_id,)).fetchone()
            if not draft:
                raise LifecycleError(f"Draft {draft_id} not found.")
            if draft["current_state"] not in ("APPROVED", "QUEUED"):
                raise ManualConfirmationError(
                    f"Only APPROVED or QUEUED drafts expose verified copy text (draft {draft_id} is {draft['current_state']})."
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
                raise ManualConfirmationError(f"Draft {draft_id} has no active human approval.")
            version = conn.execute(
                "SELECT * FROM content_versions WHERE id = ?", (draft["current_version_id"],)
            ).fetchone()
            if not version or version["id"] != approval["version_id"]:
                raise ManualConfirmationError("Active approval does not match current version; re-approval required.")

            actual_hash = compute_content_hash(version["content_text"])
            if actual_hash != approval["approved_content_hash"] or actual_hash != version["content_hash"]:
                raise ManualConfirmationError("Approved content hash verification failed.")

        return {
            "draft_id": draft_id,
            "version_id": version["id"],
            "version_number": version["version_number"],
            "content_text": version["content_text"],
            "content_hash": actual_hash,
            "approved_by": approval["decided_by"],
            "approved_at": approval["decided_at"],
        }

    def get_upcoming_scheduled_posts(
        self,
        *,
        tz_name: Optional[str] = None,
        now: Optional[datetime] = None,
    ) -> list[dict[str, Any]]:
        """List upcoming (and overdue-pending-confirmation) manual calendar slots.

        Scheduling is purely a reminder workflow state: overdue items remain `QUEUED`
        until the owner explicitly confirms publication or cancels/marks missed.
        """
        display_tz = validate_timezone_name(tz_name or self.default_timezone)
        current_utc = _utc_now(now)
        with self.db.read() as conn:
            rows = conn.execute(
                """
                SELECT
                    pq.id AS queue_id, pq.draft_id, pq.version_id, pq.approval_id,
                    pq.approved_content_hash, pq.scheduled_for_utc, pq.scheduled_timezone,
                    pq.status AS queue_status, pq.updated_at,
                    d.title, d.topic, d.current_state AS draft_state, d.current_version_id,
                    cv.version_number, cv.content_text, cv.hook_text,
                    a.decided_by AS approved_by, a.decided_at AS approved_at
                FROM publish_queue pq
                JOIN drafts d ON d.id = pq.draft_id
                JOIN content_versions cv ON cv.id = pq.version_id
                JOIN approvals a ON a.id = pq.approval_id
                WHERE pq.status = 'QUEUED' AND d.current_state = 'QUEUED'
                ORDER BY pq.scheduled_for_utc ASC, pq.id ASC
                """
            ).fetchall()

        results: list[dict[str, Any]] = []
        for row in rows:
            item = dict(row)
            target_tz = item.get("scheduled_timezone") or display_tz
            loc = utc_to_local(item["scheduled_for_utc"], target_tz)
            sched_utc_dt = _parse_iso_utc(item["scheduled_for_utc"])
            item["scheduled_local_iso"] = loc["local_iso"]
            item["scheduled_local_display"] = loc["local_display"]
            item["is_overdue"] = sched_utc_dt <= current_utc
            results.append(item)
        return results

    def get_publishing_history(
        self,
        *,
        limit: int = 50,
        tz_name: Optional[str] = None,
    ) -> list[dict[str, Any]]:
        """Retrieve manual publishing outcomes, preserving separate manual URLs."""
        display_tz = validate_timezone_name(tz_name or self.default_timezone)
        with self.db.read() as conn:
            rows = conn.execute(
                """
                SELECT
                    d.id AS draft_id, d.title, d.topic, d.current_state AS draft_state,
                    d.updated_at AS draft_updated_at,
                    cv.version_number, cv.content_hash, cv.content_text,
                    pq.id AS queue_id, pq.status AS queue_status,
                    pq.scheduled_for_utc, pq.scheduled_timezone,
                    pq.linkedin_post_urn, pq.last_error, pq.updated_at AS queue_updated_at
                FROM drafts d
                LEFT JOIN content_versions cv ON cv.id = d.current_version_id
                LEFT JOIN publish_queue pq ON pq.id = (
                    SELECT pq2.id FROM publish_queue pq2
                    WHERE pq2.draft_id = d.id
                    ORDER BY pq2.id DESC LIMIT 1
                )
                WHERE d.current_state IN ('PUBLISHED', 'FAILED', 'CANCELLED', 'REJECTED')
                   OR pq.status IN ('PUBLISHED', 'FAILED', 'CANCELLED')
                ORDER BY COALESCE(pq.updated_at, d.updated_at) DESC, d.id DESC
                LIMIT ?
                """,
                (max(1, int(limit)),),
            ).fetchall()

            history: list[dict[str, Any]] = []
            for row in rows:
                item = dict(row)
                attempt_row = None
                if item.get("queue_id") is not None:
                    raw_att = conn.execute(
                        "SELECT * FROM publish_attempts WHERE queue_id = ? ORDER BY attempt_number DESC LIMIT 1",
                        (item["queue_id"],),
                    ).fetchone()
                    if raw_att:
                        attempt_row = dict(raw_att)

                audit_row = conn.execute(
                    """
                    SELECT actor, details_json, created_at FROM audit_log
                    WHERE entity_type = 'draft' AND entity_id = ?
                      AND event_type IN ('manual.published_confirmed', 'manual.publication_missed', 'manual.publication_failed')
                    ORDER BY id DESC LIMIT 1
                    """,
                    (item["draft_id"],),
                ).fetchone()
                audit_details = {}
                if audit_row:
                    try:
                        audit_details = json.loads(audit_row["details_json"] or "{}")
                    except (TypeError, ValueError):
                        audit_details = {}

                pub_utc = audit_details.get("published_at_utc") or (
                    attempt_row.get("attempted_at")
                    if attempt_row and attempt_row.get("error_code") == "MANUAL_CONFIRMED"
                    else None
                )
                pub_local = utc_to_local(pub_utc, display_tz)["local_display"] if pub_utc else None
                sched_local = (
                    utc_to_local(
                        item["scheduled_for_utc"],
                        item.get("scheduled_timezone") or display_tz,
                    )["local_display"]
                    if item.get("scheduled_for_utc")
                    else None
                )

                item["manual_post_url"] = audit_details.get("manual_post_url")
                item["published_at_utc"] = pub_utc
                item["published_at_local"] = pub_local
                item["scheduled_local_display"] = sched_local
                item["confirmed_by"] = audit_row["actor"] if audit_row else None
                item["confirmation_code"] = attempt_row.get("error_code") if attempt_row else None
                item["outcome_note"] = (
                    audit_details.get("note")
                    or audit_details.get("reason")
                    or item.get("last_error")
                )
                history.append(item)
        return history

    # ------------------------------------------------------------------
    # 12-13. Manual Publication Confirmation & Missed/Failure Recording
    # ------------------------------------------------------------------
    def confirm_manual_published(
        self,
        *,
        draft_id: int,
        actor: str,
        manual_post_url: Optional[str] = None,
        published_at_local: Optional[str] = None,
        published_timezone: Optional[str] = None,
        note: str = "",
        now: Optional[datetime] = None,
    ) -> dict[str, Any]:
        """Explicitly confirm that the human owner published an approved post on LinkedIn.

        - Never executes automatically when a scheduled timestamp passes.
        - Validates active human approval, current version, and SHA-256 hash.
        - Stores any optional LinkedIn URL separately from `linkedin_post_urn` (stays NULL).
        """
        owner = _assert_human_owner(actor)
        validated_url = validate_manual_post_url(manual_post_url)
        tz_used = validate_timezone_name(published_timezone or self.default_timezone)
        now_dt = _utc_now(now)
        now_iso = now_dt.isoformat(timespec="seconds")

        if published_at_local and published_at_local.strip():
            pub_info = analyze_manual_schedule(
                published_at_local,
                tz_used,
                now=now_dt,
                reject_past=False,
            )
            pub_utc = pub_info["utc_iso"]
            pub_local = pub_info["local_display"]
        else:
            pub_utc = now_iso
            pub_local = utc_to_local(pub_utc, tz_used)["local_display"]

        cleaned_note = (note or "").strip()

        with self.db.transaction() as conn:
            draft = conn.execute("SELECT * FROM drafts WHERE id = ?", (draft_id,)).fetchone()
            if not draft:
                raise LifecycleError(f"Draft {draft_id} not found.")
            if draft["current_state"] == "PUBLISHED":
                raise ManualConfirmationError(f"Draft {draft_id} is already marked PUBLISHED.")

            prior_pub = conn.execute(
                "SELECT id FROM publish_queue WHERE draft_id = ? AND status = 'PUBLISHED'",
                (draft_id,),
            ).fetchone()
            if prior_pub:
                raise ManualConfirmationError(f"Duplicate manual publication blocked for draft {draft_id}.")

            if draft["current_state"] not in ("APPROVED", "QUEUED"):
                raise ManualConfirmationError(
                    f"Only APPROVED or QUEUED drafts can be confirmed published (got {draft['current_state']})."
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
                raise ManualConfirmationError("No active human approval found; confirmation refused.")

            version = conn.execute(
                "SELECT * FROM content_versions WHERE id = ?", (draft["current_version_id"],)
            ).fetchone()
            if not version or version["id"] != approval["version_id"]:
                raise ManualConfirmationError("Approval does not match the current draft version; re-approval required.")

            actual_hash = compute_content_hash(version["content_text"])
            if actual_hash != approval["approved_content_hash"]:
                raise ManualConfirmationError("Approved content hash verification failed; confirmation refused.")

            queued_row = conn.execute(
                "SELECT * FROM publish_queue WHERE draft_id = ? AND status = 'QUEUED' ORDER BY id DESC LIMIT 1",
                (draft_id,),
            ).fetchone()

            if queued_row:
                if queued_row["approval_id"] != approval["id"] or queued_row["approved_content_hash"] != actual_hash:
                    raise ManualConfirmationError("Queued record integrity mismatch; confirmation refused.")
                queue_id = int(queued_row["id"])
                attempt_no = int(queued_row["attempt_count"]) + 1
                conn.execute(
                    """
                    UPDATE publish_queue
                    SET status = 'PUBLISHED', attempt_count = ?, linkedin_post_urn = NULL,
                        last_error = NULL, locked_at = NULL, updated_at = ?
                    WHERE id = ?
                    """,
                    (attempt_no, now_iso, queue_id),
                )
            else:
                if draft["current_state"] != "APPROVED":
                    raise ManualConfirmationError("Missing QUEUED slot for queued draft.")
                attempt_no = 1
                idempotency_key = f"manual-draft-{draft_id}-{uuid.uuid4().hex}"
                q_cur = conn.execute(
                    """
                    INSERT INTO publish_queue (
                        draft_id, version_id, approval_id, approved_content_hash,
                        scheduled_for_utc, scheduled_timezone, status, idempotency_key,
                        attempt_count, max_attempts, linkedin_post_urn, created_at, updated_at
                    )
                    VALUES (?, ?, ?, ?, ?, ?, 'PUBLISHED', ?, 1, 1, NULL, ?, ?)
                    """,
                    (
                        draft_id,
                        version["id"],
                        approval["id"],
                        actual_hash,
                        pub_utc,
                        tz_used,
                        idempotency_key,
                        now_iso,
                        now_iso,
                    ),
                )
                queue_id = int(q_cur.lastrowid)

            conn.execute(
                """
                INSERT INTO publish_attempts (
                    queue_id, attempt_number, attempted_at, http_status,
                    linkedin_post_urn, error_code, error_message, retryable, is_ambiguous
                )
                VALUES (?, ?, ?, NULL, NULL, 'MANUAL_CONFIRMED', NULL, 0, 0)
                """,
                (queue_id, attempt_no, pub_utc),
            )
            conn.execute(
                "UPDATE drafts SET current_state = 'PUBLISHED', updated_at = ? WHERE id = ?",
                (now_iso, draft_id),
            )
            self.db.write_audit(
                conn,
                event_type="manual.published_confirmed",
                actor=owner,
                entity_type="draft",
                entity_id=draft_id,
                details={
                    "queue_id": queue_id,
                    "version_id": version["id"],
                    "approved_content_hash": actual_hash,
                    "published_at_utc": pub_utc,
                    "published_timezone": tz_used,
                    "manual_post_url": validated_url,
                    "note": cleaned_note,
                },
            )

        return {
            "draft_id": draft_id,
            "queue_id": queue_id,
            "state": "PUBLISHED",
            "approved_content_hash": actual_hash,
            "published_at_utc": pub_utc,
            "published_at_local": pub_local,
            "manual_post_url": validated_url,
            "linkedin_post_urn": None,
            "confirmed_by": owner,
        }

    def record_manual_failure(
        self,
        *,
        draft_id: int,
        actor: str,
        reason: str,
        missed: bool = False,
        queue_id: Optional[int] = None,
        now: Optional[datetime] = None,
    ) -> dict[str, Any]:
        """Record a manual publication failure or missed scheduled window."""
        owner = _assert_human_owner(actor)
        cleaned_reason = (reason or "").strip()
        if not cleaned_reason:
            raise ManualConfirmationError("A failure or missed-confirmation reason is required.")

        now_iso = _utc_now(now).isoformat(timespec="seconds")
        error_code = "MANUAL_MISSED" if missed else "MANUAL_FAILED"
        event_type = "manual.publication_missed" if missed else "manual.publication_failed"

        with self.db.transaction() as conn:
            draft = conn.execute("SELECT * FROM drafts WHERE id = ?", (draft_id,)).fetchone()
            if not draft:
                raise LifecycleError(f"Draft {draft_id} not found.")
            if draft["current_state"] == "PUBLISHED":
                raise ManualConfirmationError(f"Draft {draft_id} is already PUBLISHED.")
            if draft["current_state"] not in ("APPROVED", "QUEUED"):
                raise ManualConfirmationError(
                    f"Can only record failure/missed confirmation on APPROVED or QUEUED drafts (got {draft['current_state']})."
                )

            target_queue = None
            if queue_id is not None:
                target_queue = conn.execute(
                    "SELECT * FROM publish_queue WHERE id = ? AND draft_id = ?",
                    (queue_id, draft_id),
                ).fetchone()
                if not target_queue or target_queue["status"] != "QUEUED":
                    raise ManualConfirmationError(f"Active QUEUED row {queue_id} not found for draft {draft_id}.")
            else:
                target_queue = conn.execute(
                    "SELECT * FROM publish_queue WHERE draft_id = ? AND status = 'QUEUED' ORDER BY id DESC LIMIT 1",
                    (draft_id,),
                ).fetchone()

            if target_queue:
                resolved_queue_id = int(target_queue["id"])
                attempt_no = int(target_queue["attempt_count"]) + 1
                conn.execute(
                    """
                    UPDATE publish_queue
                    SET status = 'FAILED', attempt_count = ?, last_error = ?,
                        locked_at = NULL, updated_at = ?
                    WHERE id = ?
                    """,
                    (attempt_no, cleaned_reason, now_iso, resolved_queue_id),
                )
            else:
                approval = conn.execute(
                    """
                    SELECT * FROM approvals
                    WHERE draft_id = ? AND is_active = 1 AND decision = 'APPROVED'
                    ORDER BY id DESC LIMIT 1
                    """,
                    (draft_id,),
                ).fetchone()
                if not approval:
                    raise ManualConfirmationError("No active approval found to anchor failure record.")
                version = conn.execute(
                    "SELECT * FROM content_versions WHERE id = ?", (draft["current_version_id"],)
                ).fetchone()
                attempt_no = 1
                idempotency_key = f"manual-fail-{draft_id}-{uuid.uuid4().hex}"
                q_cur = conn.execute(
                    """
                    INSERT INTO publish_queue (
                        draft_id, version_id, approval_id, approved_content_hash,
                        scheduled_for_utc, scheduled_timezone, status, idempotency_key,
                        attempt_count, max_attempts, linkedin_post_urn, last_error,
                        created_at, updated_at
                    )
                    VALUES (?, ?, ?, ?, ?, ?, 'FAILED', ?, 1, 1, NULL, ?, ?, ?)
                    """,
                    (
                        draft_id,
                        version["id"],
                        approval["id"],
                        approval["approved_content_hash"],
                        now_iso,
                        self.default_timezone,
                        idempotency_key,
                        cleaned_reason,
                        now_iso,
                        now_iso,
                    ),
                )
                resolved_queue_id = int(q_cur.lastrowid)

            conn.execute(
                """
                INSERT INTO publish_attempts (
                    queue_id, attempt_number, attempted_at, http_status,
                    linkedin_post_urn, error_code, error_message, retryable, is_ambiguous
                )
                VALUES (?, ?, ?, NULL, NULL, ?, ?, 0, 0)
                """,
                (resolved_queue_id, attempt_no, now_iso, error_code, cleaned_reason),
            )
            conn.execute(
                "UPDATE drafts SET current_state = 'FAILED', updated_at = ? WHERE id = ?",
                (now_iso, draft_id),
            )
            self.db.write_audit(
                conn,
                event_type=event_type,
                actor=owner,
                entity_type="draft",
                entity_id=draft_id,
                details={
                    "queue_id": resolved_queue_id,
                    "error_code": error_code,
                    "reason": cleaned_reason,
                },
            )

        return {
            "draft_id": draft_id,
            "queue_id": resolved_queue_id,
            "state": "FAILED",
            "error_code": error_code,
            "reason": cleaned_reason,
            "recorded_by": owner,
        }

    # ------------------------------------------------------------------
    # Stage 3 Dashboard Support: Deterministic Quality Audit & Calendar
    # ------------------------------------------------------------------
    def analyze_draft_quality(self, content_text: str) -> dict[str, Any]:
        """Run deterministic offline readability & integrity checks (no fabrication)."""
        normalized = (content_text or "").replace("\r\n", "\n").replace("\r", "\n").strip()
        char_count = len(normalized)
        words = normalized.split()
        word_count = len(words)
        paragraphs = [p for p in normalized.split("\n\n") if p.strip()]
        sentences = [s for s in re.split(r"[.!?]+", normalized) if s.strip()]
        hashtags = re.findall(r"(?<!\w)#\w+", normalized)

        placeholders = re.findall(
            r"(\[[^\]]*(?:insert|placeholder|todo|tbd|your\b)[^\]]*\]|\{\{[^}]+\}\}|\b(?:TODO|TBD)\b)",
            normalized,
            flags=re.IGNORECASE,
        )
        ai_phrases = (
            "delve into",
            "in today's fast-paced",
            "unlock the power",
            "game-changer",
            "let's unpack",
            "tapestry",
        )
        lowered = normalized.lower()
        cliche_hits = [p for p in ai_phrases if p in lowered]

        warnings: list[str] = []
        if char_count == 0:
            warnings.append("Draft content cannot be empty.")
        if char_count > 3000:
            warnings.append(f"Post exceeds LinkedIn 3,000-character limit ({char_count} chars).")
        if len(hashtags) > 5:
            warnings.append(f"High hashtag count ({len(hashtags)}); consider 0-3 relevant tags.")
        if cliche_hits:
            warnings.append("Generic phrasing detected: " + ", ".join(cliche_hits))
        if placeholders:
            warnings.append("Unresolved placeholders detected.")

        passed = char_count > 0 and char_count <= 3000 and not placeholders
        return {
            "passed": passed,
            "char_count": char_count,
            "word_count": word_count,
            "paragraph_count": len(paragraphs),
            "sentence_count": len(sentences),
            "hashtag_count": len(hashtags),
            "cliche_hits": cliche_hits,
            "unresolved_placeholders": list(dict.fromkeys(placeholders)),
            "warnings": warnings,
        }

    def get_calendar_data(
        self,
        *,
        year: Optional[int] = None,
        month: Optional[int] = None,
        view: str = "month",
        focus_date: Optional[str] = None,
        tz_name: Optional[str] = None,
        now: Optional[datetime] = None,
    ) -> dict[str, Any]:
        """Build real-DB monthly grid, 7-day week view, and chronological agenda."""
        display_tz = validate_timezone_name(tz_name or self.default_timezone)
        tz = ZoneInfo(display_tz)
        current_utc = _utc_now(now)
        today_local = current_utc.astimezone(tz).date()

        sel_year = int(year) if year is not None else today_local.year
        sel_month = int(month) if month is not None else today_local.month
        if sel_month < 1 or sel_month > 12 or sel_year < 1970 or sel_year > 2100:
            sel_year, sel_month = today_local.year, today_local.month

        clean_view = (view or "month").strip().lower()
        if clean_view not in ("month", "week", "agenda"):
            clean_view = "month"

        focus_dt = date(sel_year, sel_month, 1)
        if focus_date:
            try:
                focus_dt = date.fromisoformat(focus_date.strip())
            except ValueError:
                focus_dt = date(sel_year, sel_month, 1)
        elif sel_year == today_local.year and sel_month == today_local.month:
            focus_dt = today_local

        with self.db.read() as conn:
            rows = conn.execute(
                """
                SELECT
                    pq.id AS queue_id, pq.draft_id, pq.status AS queue_status,
                    pq.scheduled_for_utc, pq.scheduled_timezone, pq.last_error,
                    pq.updated_at,
                    d.title, d.topic, d.current_state AS draft_state,
                    cv.version_number, cv.content_text
                FROM publish_queue pq
                JOIN drafts d ON d.id = pq.draft_id
                LEFT JOIN content_versions cv ON cv.id = pq.version_id
                ORDER BY pq.scheduled_for_utc ASC, pq.id ASC
                """
            ).fetchall()

            pub_audits = conn.execute(
                """
                SELECT entity_id, details_json, actor
                FROM audit_log
                WHERE entity_type = 'draft' AND event_type = 'manual.published_confirmed'
                ORDER BY id DESC
                """
            ).fetchall()

        audit_by_draft: dict[int, dict[str, Any]] = {}
        for a in pub_audits:
            try:
                did = int(a["entity_id"])
            except (TypeError, ValueError):
                continue
            if did not in audit_by_draft:
                try:
                    parsed = json.loads(a["details_json"] or "{}")
                except (TypeError, ValueError):
                    parsed = {}
                parsed["_actor"] = a["actor"]
                audit_by_draft[did] = parsed

        events_by_date: dict[str, list[dict[str, Any]]] = {}
        agenda_upcoming: list[dict[str, Any]] = []
        agenda_history: list[dict[str, Any]] = []
        counts = {"scheduled": 0, "overdue": 0, "published": 0, "cancelled": 0, "failed": 0}

        for r in rows:
            item = dict(r)
            q_status = item["queue_status"]
            draft_id = int(item["draft_id"])
            pub_meta = audit_by_draft.get(draft_id, {})

            if q_status == "PUBLISHED" and pub_meta.get("published_at_utc"):
                event_utc_str = pub_meta["published_at_utc"]
                event_tz_str = pub_meta.get("published_timezone") or display_tz
            else:
                event_utc_str = item["scheduled_for_utc"]
                event_tz_str = item.get("scheduled_timezone") or display_tz

            utc_dt = _parse_iso_utc(event_utc_str)
            local_dt = utc_dt.astimezone(ZoneInfo(validate_timezone_name(event_tz_str)))
            display_dt = utc_dt.astimezone(tz)
            local_date_iso = display_dt.date().isoformat()
            is_overdue = q_status == "QUEUED" and utc_dt <= current_utc

            if q_status == "QUEUED":
                if is_overdue:
                    cal_status = "OVERDUE"
                    status_label = "Overdue — Awaiting Manual Confirmation"
                    counts["overdue"] += 1
                else:
                    cal_status = "QUEUED"
                    status_label = "Scheduled"
                counts["scheduled"] += 1
            elif q_status == "PUBLISHED":
                cal_status = "PUBLISHED"
                status_label = "Published"
                counts["published"] += 1
            elif q_status == "CANCELLED":
                cal_status = "CANCELLED"
                status_label = "Cancelled"
                counts["cancelled"] += 1
            else:
                cal_status = "FAILED"
                status_label = "Missed / Failed"
                counts["failed"] += 1

            text = item.get("content_text") or ""
            entry = {
                "queue_id": item["queue_id"],
                "draft_id": draft_id,
                "title": item.get("title") or f"Draft #{draft_id}",
                "preview": text[:110] + ("..." if len(text) > 110 else ""),
                "queue_status": q_status,
                "draft_state": item["draft_state"],
                "calendar_status": cal_status,
                "status_label": status_label,
                "is_overdue": is_overdue,
                "event_date": local_date_iso,
                "event_time": display_dt.strftime("%H:%M"),
                "event_display": local_dt.strftime("%Y-%m-%d %H:%M %Z"),
                "event_utc": event_utc_str,
                "timezone": event_tz_str,
                "manual_post_url": pub_meta.get("manual_post_url") if q_status == "PUBLISHED" else None,
                "last_error": item.get("last_error"),
            }
            events_by_date.setdefault(local_date_iso, []).append(entry)
            if q_status == "QUEUED":
                agenda_upcoming.append(entry)
            else:
                agenda_history.append(entry)

        cal = calendar.Calendar(firstweekday=0)
        month_weeks: list[list[dict[str, Any]]] = []
        for week in cal.monthdatescalendar(sel_year, sel_month):
            week_cells = []
            for d in week:
                d_iso = d.isoformat()
                week_cells.append(
                    {
                        "date_iso": d_iso,
                        "day": d.day,
                        "in_month": d.month == sel_month,
                        "is_today": d == today_local,
                        "events": events_by_date.get(d_iso, []),
                    }
                )
            month_weeks.append(week_cells)

        week_start = focus_dt - timedelta(days=focus_dt.weekday())
        week_days = []
        for offset in range(7):
            wd = week_start + timedelta(days=offset)
            wd_iso = wd.isoformat()
            week_days.append(
                {
                    "date_iso": wd_iso,
                    "day_name": wd.strftime("%a"),
                    "label": wd.strftime("%b %d"),
                    "is_today": wd == today_local,
                    "events": events_by_date.get(wd_iso, []),
                }
            )

        prev_year, prev_month = (sel_year - 1, 12) if sel_month == 1 else (sel_year, sel_month - 1)
        next_year, next_month = (sel_year + 1, 1) if sel_month == 12 else (sel_year, sel_month + 1)

        return {
            "view": clean_view,
            "year": sel_year,
            "month": sel_month,
            "month_name": date(sel_year, sel_month, 1).strftime("%B %Y"),
            "prev_year": prev_year,
            "prev_month": prev_month,
            "next_year": next_year,
            "next_month": next_month,
            "today_iso": today_local.isoformat(),
            "focus_date_iso": focus_dt.isoformat(),
            "prev_week_iso": (week_start - timedelta(days=7)).isoformat(),
            "next_week_iso": (week_start + timedelta(days=7)).isoformat(),
            "timezone": display_tz,
            "month_weeks": month_weeks,
            "week_days": week_days,
            "agenda_upcoming": agenda_upcoming,
            "agenda_history": list(reversed(agenda_history)),
            "counts": counts,
        }
