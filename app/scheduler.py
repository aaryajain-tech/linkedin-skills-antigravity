"""Publishing scheduler, backoff/rate-limit policy, and crash/timeout recovery (Stage 4).

Responsibilities:
- Converts owner scheduling times (`Asia/Kolkata` default, or explicit IANA zone)
  to normalized UTC timestamps while catching DST gaps/invalid inputs.
- Atomically claims due `QUEUED` jobs under SQLite `BEGIN IMMEDIATE` locking so
  concurrent workers cannot claim the same job.
- Enforces all 5 pre-attempt invariants before every HTTP publish call:
  1. Queue item eligibility (`QUEUED`, due time reached, attempts remaining, no duplicate active/published row)
  2. Active human-issued `APPROVED` decision in `approvals`
  3. Approved `version_id` is still `drafts.current_version_id`
  4. Recomputed SHA-256 hash matches both `publish_queue` and `approvals`
  5. LinkedIn connection is active, personal (`urn:li:person:*`), and `w_member_social` verified
- Separates permanent 4xx/validation/permission failures from retryable `429` / `5xx`
  errors with bounded exponential backoff and `Retry-After` compliance.
- Enforces strict `AMBIGUOUS_TIMEOUT` protection: never auto-retries timeouts,
  uncertain transport failures, 2xx malformed responses missing a post ID, or
  expired worker locks after process restarts. Requires explicit reconciliation.
"""
from __future__ import annotations

from dataclasses import dataclass
from datetime import datetime, timedelta, timezone
from typing import Any, Optional
from zoneinfo import ZoneInfo, ZoneInfoNotFoundError

from .config import BackendConfig
from .db import Database
from .lifecycle import PostLifecycleService, compute_content_hash
from .oauth import PermissionVerificationError
from .publisher import (
    InvalidAuthorUrnError,
    InvalidPostPayloadError,
    LinkedInAuthError,
    LinkedInClientError,
    LinkedInMalformedResponseError,
    LinkedInPostsClient,
    LinkedInPostsError,
    LinkedInRateLimitError,
    LinkedInServerError,
    LinkedInTimeoutError,
    LinkedInTransportError,
    UnsupportedPostMediaError,
    validate_person_urn,
)
from .token_manager import ReauthorizationRequiredError, TokenManager

_AI_ACTORS = frozenset({"ai", "ai_agent", "agent", "assistant", "llm", "model"})
_DEFAULT_LOCK_TIMEOUT_SECONDS = 300
_DEFAULT_BASE_BACKOFF_SECONDS = 60
_DEFAULT_MAX_BACKOFF_SECONDS = 3600


class SchedulerError(RuntimeError):
    """Base error for scheduling, locking, rescheduling, and reconciliation."""


class ScheduleValidationError(SchedulerError):
    """Raised when a local schedule timestamp or timezone is invalid or nonexistent."""


class DuplicateClaimError(SchedulerError):
    """Raised when a job cannot be claimed due to lock or duplicate state."""


@dataclass(frozen=True)
class RetryPolicy:
    """Bounded exponential backoff and lock-expiry policy."""

    base_backoff_seconds: int = _DEFAULT_BASE_BACKOFF_SECONDS
    max_backoff_seconds: int = _DEFAULT_MAX_BACKOFF_SECONDS
    lock_timeout_seconds: int = _DEFAULT_LOCK_TIMEOUT_SECONDS

    def compute_retry_delay(
        self,
        *,
        attempt_number: int,
        retry_after_seconds: Optional[int] = None,
    ) -> int:
        exp_delay = self.base_backoff_seconds * (2 ** max(0, int(attempt_number) - 1))
        bounded = min(exp_delay, self.max_backoff_seconds)
        if retry_after_seconds is not None and retry_after_seconds > 0:
            return min(max(bounded, int(retry_after_seconds)), max(self.max_backoff_seconds, int(retry_after_seconds)))
        return bounded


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


def resolve_schedule_utc(
    scheduled_for_local: str,
    tz_name: str = "Asia/Kolkata",
    *,
    fold: int = 0,
) -> tuple[str, str]:
    """Convert a local ISO schedule timestamp to normalized UTC ISO-8601.

    Rejects unknown timezones and DST spring-forward nonexistent local times.
    Handles DST fall-back folds deterministically without crashing.
    """
    cleaned_tz = (tz_name or "").strip() or "Asia/Kolkata"
    try:
        tz = ZoneInfo(cleaned_tz)
    except ZoneInfoNotFoundError as exc:
        raise ScheduleValidationError(f"Unknown schedule timezone: {cleaned_tz!r}") from exc

    raw_ts = (scheduled_for_local or "").strip()
    if not raw_ts:
        raise ScheduleValidationError("Schedule timestamp cannot be empty.")
    try:
        parsed = datetime.fromisoformat(raw_ts)
    except ValueError as exc:
        raise ScheduleValidationError(f"Invalid ISO schedule timestamp: {raw_ts!r}") from exc

    if parsed.tzinfo is None:
        if fold not in (0, 1):
            raise ScheduleValidationError("DST fold must be 0 or 1.")
        localized = parsed.replace(tzinfo=tz, fold=fold)
        # Detect nonexistent local times caused by DST spring-forward gaps.
        utc_dt = localized.astimezone(timezone.utc)
        round_trip = utc_dt.astimezone(tz)
        if round_trip.replace(tzinfo=None) != parsed:
            raise ScheduleValidationError(
                f"Local time {raw_ts!r} does not exist in timezone {cleaned_tz!r} (DST gap)."
            )
    else:
        utc_dt = parsed.astimezone(timezone.utc)

    return utc_dt.isoformat(timespec="seconds"), cleaned_tz


def _assert_human_actor(actor: str) -> str:
    cleaned = (actor or "").strip()
    if not cleaned or cleaned.lower() in _AI_ACTORS:
        raise SchedulerError("AI agents cannot schedule, reschedule, cancel, or reconcile posts.")
    return cleaned


class PublishScheduler:
    """Backend publishing scheduler, retry controller, and crash/timeout recovery engine."""

    def __init__(
        self,
        *,
        config: BackendConfig,
        db: Database,
        token_manager: TokenManager,
        posts_client: LinkedInPostsClient,
        lifecycle: Optional[PostLifecycleService] = None,
        retry_policy: Optional[RetryPolicy] = None,
    ):
        self.config = config
        self.db = db
        self.token_manager = token_manager
        self.posts_client = posts_client
        self.lifecycle = lifecycle or PostLifecycleService(db)
        self.retry_policy = retry_policy or RetryPolicy()

    def recover_stale_locks(
        self,
        *,
        now: Optional[datetime] = None,
        actor: str = "scheduler_recovery",
    ) -> list[dict[str, Any]]:
        """Move expired `PUBLISHING` worker locks to `AMBIGUOUS_TIMEOUT` safely.

        Process crashes mid-request leave an uncertain remote outcome. Expired
        locks are never automatically reset to `QUEUED` or resent blindly.
        """
        ref_dt = _utc_now(now)
        now_iso = ref_dt.isoformat(timespec="seconds")
        cutoff = ref_dt - timedelta(seconds=self.retry_policy.lock_timeout_seconds)
        recovered: list[dict[str, Any]] = []

        with self.db.transaction() as conn:
            rows = conn.execute(
                "SELECT * FROM publish_queue WHERE status = 'PUBLISHING' ORDER BY id ASC"
            ).fetchall()
            for row in rows:
                lock_str = row["locked_at"] or row["updated_at"]
                if not lock_str:
                    continue
                lock_dt = _parse_iso_utc(lock_str)
                if lock_dt > cutoff:
                    continue

                attempt_no = int(row["attempt_count"]) + 1
                msg = (
                    "Worker lock expired while publishing (possible process restart); "
                    "remote outcome is uncertain. Manual reconciliation required."
                )
                conn.execute(
                    """
                    INSERT INTO publish_attempts (
                        queue_id, attempt_number, attempted_at, error_code,
                        error_message, retryable, is_ambiguous
                    )
                    VALUES (?, ?, ?, 'STALE_LOCK_RECOVERY', ?, 0, 1)
                    """,
                    (row["id"], attempt_no, now_iso, msg),
                )
                conn.execute(
                    """
                    UPDATE publish_queue
                    SET status = 'AMBIGUOUS_TIMEOUT', attempt_count = ?,
                        last_error = ?, locked_at = NULL, next_retry_at = NULL, updated_at = ?
                    WHERE id = ?
                    """,
                    (attempt_no, msg, now_iso, row["id"]),
                )
                conn.execute(
                    "UPDATE drafts SET current_state = 'FAILED', updated_at = ? WHERE id = ?",
                    (now_iso, row["draft_id"]),
                )
                self.db.write_audit(
                    conn,
                    event_type="queue.stale_lock_recovered",
                    actor=actor,
                    entity_type="publish_queue",
                    entity_id=row["id"],
                    details={
                        "draft_id": row["draft_id"],
                        "stale_locked_at": lock_str,
                        "new_status": "AMBIGUOUS_TIMEOUT",
                    },
                )
                recovered.append(
                    {
                        "queue_id": row["id"],
                        "draft_id": row["draft_id"],
                        "status": "AMBIGUOUS_TIMEOUT",
                    }
                )
        return recovered

    def _claim_next_due_job(
        self,
        *,
        now: datetime,
        worker_id: str,
    ) -> tuple[Optional[dict[str, Any]], list[dict[str, Any]]]:
        """Atomically verify DB invariants and claim the next due `QUEUED` job.

        Returns `(claimed_job_dict_or_None, aborted_permanent_failures)`.
        """
        now_iso = now.isoformat(timespec="seconds")
        permanent_blocks: list[dict[str, Any]] = []

        with self.db.transaction() as conn:
            candidates = conn.execute(
                """
                SELECT * FROM publish_queue
                WHERE status = 'QUEUED'
                ORDER BY COALESCE(next_retry_at, scheduled_for_utc) ASC, id ASC
                """
            ).fetchall()

            for row in candidates:
                due_raw = row["next_retry_at"] or row["scheduled_for_utc"]
                if _parse_iso_utc(due_raw) > now:
                    continue

                queue_id = int(row["id"])
                draft_id = int(row["draft_id"])

                # Guard 1: Attempts remaining?
                if int(row["attempt_count"]) >= int(row["max_attempts"]):
                    reason = "Retry budget exhausted before claim."
                    self._mark_permanent_failure_in_tx(
                        conn, row=row, now_iso=now_iso, error_code="MAX_ATTEMPTS_EXCEEDED",
                        message=reason, http_status=None, actor=worker_id,
                    )
                    permanent_blocks.append({"queue_id": queue_id, "status": "FAILED", "reason": reason})
                    continue

                # Guard 2: Duplicate publication / conflicting in-flight row check
                conflict = conn.execute(
                    """
                    SELECT id, status FROM publish_queue
                    WHERE draft_id = ? AND id != ?
                      AND status IN ('PUBLISHING', 'AMBIGUOUS_TIMEOUT', 'PUBLISHED')
                    LIMIT 1
                    """,
                    (draft_id, queue_id),
                ).fetchone()
                if conflict:
                    reason = f"Duplicate publication blocked (existing queue {conflict['id']} is {conflict['status']})."
                    self._mark_permanent_failure_in_tx(
                        conn, row=row, now_iso=now_iso, error_code="DUPLICATE_BLOCKED",
                        message=reason, http_status=None, actor=worker_id,
                    )
                    permanent_blocks.append({"queue_id": queue_id, "status": "FAILED", "reason": reason})
                    continue

                # Guard 3: Draft must be QUEUED and still point to approved version
                draft = conn.execute("SELECT * FROM drafts WHERE id = ?", (draft_id,)).fetchone()
                if not draft or draft["current_state"] != "QUEUED":
                    reason = f"Draft {draft_id} state is not QUEUED."
                    self._mark_permanent_failure_in_tx(
                        conn, row=row, now_iso=now_iso, error_code="INVALID_DRAFT_STATE",
                        message=reason, http_status=None, actor=worker_id,
                    )
                    permanent_blocks.append({"queue_id": queue_id, "status": "FAILED", "reason": reason})
                    continue

                # Guard 4: Approval must still be active, APPROVED, and non-AI
                approval = conn.execute(
                    "SELECT * FROM approvals WHERE id = ?", (row["approval_id"],)
                ).fetchone()
                decided_by = (approval["decided_by"] or "").strip() if approval else ""
                if (
                    not approval
                    or approval["is_active"] != 1
                    or approval["decision"] != "APPROVED"
                    or not decided_by
                    or decided_by.lower() in _AI_ACTORS
                ):
                    reason = "Approval invalidated, inactive, or not issued by an authorized owner."
                    self._mark_permanent_failure_in_tx(
                        conn, row=row, now_iso=now_iso, error_code="APPROVAL_INVALID",
                        message=reason, http_status=None, actor=worker_id,
                    )
                    permanent_blocks.append({"queue_id": queue_id, "status": "FAILED", "reason": reason})
                    continue

                # Guard 5: Current version + SHA-256 content hash check
                version = conn.execute(
                    "SELECT * FROM content_versions WHERE id = ?", (row["version_id"],)
                ).fetchone()
                if not version or draft["current_version_id"] != version["id"]:
                    reason = "Approved version is no longer the current draft version."
                    self._mark_permanent_failure_in_tx(
                        conn, row=row, now_iso=now_iso, error_code="VERSION_MISMATCH",
                        message=reason, http_status=None, actor=worker_id,
                    )
                    permanent_blocks.append({"queue_id": queue_id, "status": "FAILED", "reason": reason})
                    continue

                actual_hash = compute_content_hash(version["content_text"])
                if actual_hash != row["approved_content_hash"] or actual_hash != approval["approved_content_hash"]:
                    reason = "Pre-publish SHA-256 content hash verification failed."
                    self._mark_permanent_failure_in_tx(
                        conn, row=row, now_iso=now_iso, error_code="HASH_MISMATCH",
                        message=reason, http_status=None, actor=worker_id,
                    )
                    permanent_blocks.append({"queue_id": queue_id, "status": "FAILED", "reason": reason})
                    continue

                # Claim atomically under BEGIN IMMEDIATE
                updated = conn.execute(
                    """
                    UPDATE publish_queue
                    SET status = 'PUBLISHING', locked_at = ?, updated_at = ?
                    WHERE id = ? AND status = 'QUEUED'
                    """,
                    (now_iso, now_iso, queue_id),
                )
                if updated.rowcount != 1:
                    continue

                self.db.write_audit(
                    conn,
                    event_type="scheduler.job_claimed",
                    actor=worker_id,
                    entity_type="publish_queue",
                    entity_id=queue_id,
                    details={
                        "draft_id": draft_id,
                        "version_id": version["id"],
                        "verified_hash": actual_hash,
                        "attempt_number": int(row["attempt_count"]) + 1,
                    },
                )
                return {
                    "queue_id": queue_id,
                    "draft_id": draft_id,
                    "version_id": int(version["id"]),
                    "approval_id": int(approval["id"]),
                    "content_text": str(version["content_text"]),
                    "approved_content_hash": actual_hash,
                    "attempt_count": int(row["attempt_count"]),
                    "max_attempts": int(row["max_attempts"]),
                }, permanent_blocks

        return None, permanent_blocks

    def process_next_due_job(
        self,
        *,
        now: Optional[datetime] = None,
        worker_id: str = "scheduler_worker",
        visibility: str = "PUBLIC",
    ) -> Optional[dict[str, Any]]:
        """Claim and execute at most one due job; return outcome summary or None."""
        ref_dt = _utc_now(now)
        claimed, pre_failures = self._claim_next_due_job(now=ref_dt, worker_id=worker_id)
        if claimed is None:
            if pre_failures:
                return pre_failures[0]
            return None

        queue_id = claimed["queue_id"]

        # Pre-flight LinkedIn connection & permission verification before HTTP POST.
        try:
            access_token, member_meta = self.token_manager.get_publish_access_token(
                actor=worker_id,
                now=ref_dt,
            )
            member_urn = validate_person_urn(str(member_meta.get("member_urn") or ""))
        except ReauthorizationRequiredError as exc:
            return self._record_permanent_failure(
                queue_id=queue_id,
                error_code="REAUTHORIZATION_REQUIRED",
                message=str(exc),
                http_status=None,
                now=ref_dt,
                actor=worker_id,
            )
        except (PermissionVerificationError, InvalidAuthorUrnError) as exc:
            return self._record_permanent_failure(
                queue_id=queue_id,
                error_code="PERMISSION_OR_IDENTITY_ERROR",
                message=str(exc),
                http_status=None,
                now=ref_dt,
                actor=worker_id,
            )

        # Execute non-retrying LinkedIn Posts API call
        try:
            result = self.posts_client.publish_text_post(
                access_token=access_token,
                author_urn=member_urn,
                commentary=claimed["content_text"],
                visibility=visibility,
            )
        except LinkedInRateLimitError as exc:
            return self._record_retryable_failure(
                queue_id=queue_id,
                error_code=exc.error_code or "RATE_LIMITED",
                message=str(exc),
                http_status=exc.http_status or 429,
                retry_after_seconds=exc.retry_after_seconds,
                now=ref_dt,
                actor=worker_id,
            )
        except LinkedInServerError as exc:
            # HTTP 504 Gateway Timeout can have ambiguous upstream execution; halt rather than resend.
            if exc.http_status == 504:
                return self._record_ambiguous_outcome(
                    queue_id=queue_id,
                    error_code=exc.error_code or "HTTP_504_AMBIGUOUS",
                    message=str(exc),
                    http_status=504,
                    now=ref_dt,
                    actor=worker_id,
                )
            return self._record_retryable_failure(
                queue_id=queue_id,
                error_code=exc.error_code or "UPSTREAM_5XX",
                message=str(exc),
                http_status=exc.http_status or 500,
                retry_after_seconds=None,
                now=ref_dt,
                actor=worker_id,
            )
        except (LinkedInTimeoutError, LinkedInTransportError) as exc:
            return self._record_ambiguous_outcome(
                queue_id=queue_id,
                error_code="AMBIGUOUS_TIMEOUT" if isinstance(exc, LinkedInTimeoutError) else "AMBIGUOUS_TRANSPORT",
                message=str(exc),
                http_status=None,
                now=ref_dt,
                actor=worker_id,
            )
        except LinkedInMalformedResponseError as exc:
            # If LinkedIn returned 2xx without x-restli-id, post may already exist remotely!
            if exc.http_status in (200, 201):
                return self._record_ambiguous_outcome(
                    queue_id=queue_id,
                    error_code="AMBIGUOUS_2XX_NO_URN",
                    message=str(exc),
                    http_status=exc.http_status,
                    now=ref_dt,
                    actor=worker_id,
                )
            return self._record_permanent_failure(
                queue_id=queue_id,
                error_code=exc.error_code or "MALFORMED_RESPONSE",
                message=str(exc),
                http_status=exc.http_status,
                now=ref_dt,
                actor=worker_id,
            )
        except (
            LinkedInAuthError,
            LinkedInClientError,
            InvalidPostPayloadError,
            UnsupportedPostMediaError,
            InvalidAuthorUrnError,
            LinkedInPostsError,
        ) as exc:
            http_status = getattr(exc, "http_status", None)
            err_code = getattr(exc, "error_code", None) or type(exc).__name__.upper()
            return self._record_permanent_failure(
                queue_id=queue_id,
                error_code=err_code,
                message=str(exc),
                http_status=http_status,
                now=ref_dt,
                actor=worker_id,
            )

        # Success -> persist returned LinkedIn post URN cleanly via Stage 1 DB layer.
        published = self.lifecycle.record_publish_success(
            queue_id=queue_id,
            linkedin_post_urn=result.linkedin_post_urn,
            http_status=result.http_status,
            actor=worker_id,
        )
        return {
            **published,
            "draft_id": claimed["draft_id"],
            "author_urn": result.author_urn,
        }

    def run_pending(
        self,
        *,
        now: Optional[datetime] = None,
        worker_id: str = "scheduler_worker",
        max_jobs: int = 10,
        recover_stale: bool = True,
    ) -> dict[str, Any]:
        """Recover stale locks (if enabled) and drain up to `max_jobs` due jobs."""
        ref_dt = _utc_now(now)
        recovered = self.recover_stale_locks(now=ref_dt, actor=worker_id) if recover_stale else []
        processed: list[dict[str, Any]] = []
        for _ in range(max(1, int(max_jobs))):
            outcome = self.process_next_due_job(now=ref_dt, worker_id=worker_id)
            if outcome is None:
                break
            processed.append(outcome)
        return {"recovered_stale_locks": recovered, "processed": processed}

    def reschedule_job(
        self,
        *,
        queue_id: int,
        scheduled_for_local: str,
        scheduled_timezone: str = "Asia/Kolkata",
        actor: str,
        fold: int = 0,
    ) -> dict[str, Any]:
        """Update scheduled time for a `QUEUED` post after re-verifying approval and hash."""
        owner = _assert_human_actor(actor)
        scheduled_utc, resolved_tz = resolve_schedule_utc(
            scheduled_for_local, scheduled_timezone, fold=fold
        )
        now_iso = _utc_now().isoformat(timespec="seconds")

        with self.db.transaction() as conn:
            row = conn.execute("SELECT * FROM publish_queue WHERE id = ?", (queue_id,)).fetchone()
            if not row:
                raise SchedulerError(f"Queue item {queue_id} not found.")
            if row["status"] != "QUEUED":
                raise SchedulerError(
                    f"Only QUEUED jobs can be rescheduled (queue {queue_id} is {row['status']})."
                )
            self._verify_approval_and_hash_in_tx(conn, row=row)
            conn.execute(
                """
                UPDATE publish_queue
                SET scheduled_for_utc = ?, scheduled_timezone = ?, next_retry_at = NULL, updated_at = ?
                WHERE id = ? AND status = 'QUEUED'
                """,
                (scheduled_utc, resolved_tz, now_iso, queue_id),
            )
            self.db.write_audit(
                conn,
                event_type="queue.rescheduled",
                actor=owner,
                entity_type="publish_queue",
                entity_id=queue_id,
                details={
                    "draft_id": row["draft_id"],
                    "scheduled_for_utc": scheduled_utc,
                    "scheduled_timezone": resolved_tz,
                },
            )
        return {
            "queue_id": queue_id,
            "status": "QUEUED",
            "scheduled_for_utc": scheduled_utc,
            "scheduled_timezone": resolved_tz,
        }

    def cancel_job(self, *, queue_id: int, actor: str, reason: str = "Cancelled by owner") -> dict[str, Any]:
        owner = _assert_human_actor(actor)
        return self.lifecycle.cancel_queued_post(queue_id=queue_id, actor=owner, reason=reason)

    def reconcile_ambiguous_job(
        self,
        *,
        queue_id: int,
        outcome: str,
        actor: str,
        linkedin_post_urn: Optional[str] = None,
        note: str = "",
    ) -> dict[str, Any]:
        """Resolve an `AMBIGUOUS_TIMEOUT` item via explicit human reconciliation.

        Supported outcomes:
        - `"PUBLISHED"`: requires verified `linkedin_post_urn`; marks published and prevents duplicates.
        - `"FAILED"`: marks permanent failure (post confirmed not created; requires explicit new approval/queue).
        - `"CANCELLED"`: cancels the queued post.
        """
        owner = _assert_human_actor(actor)
        normalized_outcome = (outcome or "").strip().upper()
        if normalized_outcome not in {"PUBLISHED", "FAILED", "CANCELLED"}:
            raise SchedulerError(
                f"Reconciliation outcome must be PUBLISHED, FAILED, or CANCELLED; got {outcome!r}."
            )

        now_iso = _utc_now().isoformat(timespec="seconds")
        with self.db.transaction() as conn:
            row = conn.execute("SELECT * FROM publish_queue WHERE id = ?", (queue_id,)).fetchone()
            if not row:
                raise SchedulerError(f"Queue item {queue_id} not found.")
            if row["status"] != "AMBIGUOUS_TIMEOUT":
                raise SchedulerError(
                    f"Only AMBIGUOUS_TIMEOUT jobs can be reconciled (queue {queue_id} is {row['status']})."
                )

            if normalized_outcome == "PUBLISHED":
                cleaned_urn = (linkedin_post_urn or "").strip()
                if not cleaned_urn or not cleaned_urn.startswith("urn:li:"):
                    raise SchedulerError("Verified LinkedIn post URN (urn:li:...) is required for PUBLISHED reconciliation.")
                conn.execute(
                    """
                    UPDATE publish_queue
                    SET status = 'PUBLISHED', linkedin_post_urn = ?, last_error = NULL,
                        locked_at = NULL, updated_at = ?
                    WHERE id = ?
                    """,
                    (cleaned_urn, now_iso, queue_id),
                )
                conn.execute(
                    "UPDATE drafts SET current_state = 'PUBLISHED', updated_at = ? WHERE id = ?",
                    (now_iso, row["draft_id"]),
                )
                self.db.write_audit(
                    conn,
                    event_type="queue.reconciled_published",
                    actor=owner,
                    entity_type="publish_queue",
                    entity_id=queue_id,
                    details={"draft_id": row["draft_id"], "linkedin_post_urn": cleaned_urn, "note": note},
                )
                return {"queue_id": queue_id, "status": "PUBLISHED", "linkedin_post_urn": cleaned_urn}

            final_msg = note.strip() or f"Reconciled by owner as {normalized_outcome}"
            conn.execute(
                """
                UPDATE publish_queue
                SET status = ?, last_error = ?, locked_at = NULL, next_retry_at = NULL, updated_at = ?
                WHERE id = ?
                """,
                (normalized_outcome, final_msg, now_iso, queue_id),
            )
            conn.execute(
                "UPDATE drafts SET current_state = ?, updated_at = ? WHERE id = ?",
                (normalized_outcome, now_iso, row["draft_id"]),
            )
            self.db.write_audit(
                conn,
                event_type=f"queue.reconciled_{normalized_outcome.lower()}",
                actor=owner,
                entity_type="publish_queue",
                entity_id=queue_id,
                details={"draft_id": row["draft_id"], "note": final_msg},
            )
            return {"queue_id": queue_id, "status": normalized_outcome}

    def _verify_approval_and_hash_in_tx(self, conn: Any, *, row: Any) -> None:
        draft = conn.execute("SELECT * FROM drafts WHERE id = ?", (row["draft_id"],)).fetchone()
        if not draft:
            raise SchedulerError("Draft missing.")
        approval = conn.execute("SELECT * FROM approvals WHERE id = ?", (row["approval_id"],)).fetchone()
        if not approval or approval["is_active"] != 1 or approval["decision"] != "APPROVED":
            raise SchedulerError("Approval is no longer active; cannot reschedule.")
        version = conn.execute("SELECT * FROM content_versions WHERE id = ?", (row["version_id"],)).fetchone()
        if not version or draft["current_version_id"] != version["id"]:
            raise SchedulerError("Current draft version changed; re-approval required.")
        if compute_content_hash(version["content_text"]) != row["approved_content_hash"]:
            raise SchedulerError("Content hash mismatch; cannot reschedule.")

    def _record_retryable_failure(
        self,
        *,
        queue_id: int,
        error_code: str,
        message: str,
        http_status: Optional[int],
        retry_after_seconds: Optional[int],
        now: datetime,
        actor: str,
    ) -> dict[str, Any]:
        now_iso = now.isoformat(timespec="seconds")
        with self.db.transaction() as conn:
            row = conn.execute("SELECT * FROM publish_queue WHERE id = ?", (queue_id,)).fetchone()
            attempt_no = int(row["attempt_count"]) + 1
            max_attempts = int(row["max_attempts"])

            if attempt_no < max_attempts:
                delay_secs = self.retry_policy.compute_retry_delay(
                    attempt_number=attempt_no,
                    retry_after_seconds=retry_after_seconds,
                )
                next_retry_iso = (now + timedelta(seconds=delay_secs)).isoformat(timespec="seconds")
                conn.execute(
                    """
                    INSERT INTO publish_attempts (
                        queue_id, attempt_number, attempted_at, http_status,
                        error_code, error_message, retryable, is_ambiguous
                    )
                    VALUES (?, ?, ?, ?, ?, ?, 1, 0)
                    """,
                    (queue_id, attempt_no, now_iso, http_status, error_code, message),
                )
                conn.execute(
                    """
                    UPDATE publish_queue
                    SET status = 'QUEUED', attempt_count = ?, next_retry_at = ?,
                        locked_at = NULL, last_error = ?, updated_at = ?
                    WHERE id = ?
                    """,
                    (attempt_no, next_retry_iso, message, now_iso, queue_id),
                )
                self.db.write_audit(
                    conn,
                    event_type="queue.retry_scheduled",
                    actor=actor,
                    entity_type="publish_queue",
                    entity_id=queue_id,
                    details={
                        "attempt_number": attempt_no,
                        "http_status": http_status,
                        "error_code": error_code,
                        "delay_seconds": delay_secs,
                        "next_retry_at": next_retry_iso,
                    },
                )
                return {
                    "queue_id": queue_id,
                    "status": "QUEUED",
                    "attempt_number": attempt_no,
                    "retryable": True,
                    "delay_seconds": delay_secs,
                    "next_retry_at": next_retry_iso,
                    "error_code": error_code,
                }

            self._mark_permanent_failure_in_tx(
                conn,
                row=row,
                now_iso=now_iso,
                error_code=error_code,
                message=f"Retry budget exhausted ({attempt_no}/{max_attempts}): {message}",
                http_status=http_status,
                actor=actor,
                increment_attempt=True,
            )
            return {
                "queue_id": queue_id,
                "status": "FAILED",
                "attempt_number": attempt_no,
                "retryable": False,
                "error_code": error_code,
            }

    def _record_permanent_failure(
        self,
        *,
        queue_id: int,
        error_code: str,
        message: str,
        http_status: Optional[int],
        now: datetime,
        actor: str,
    ) -> dict[str, Any]:
        now_iso = now.isoformat(timespec="seconds")
        with self.db.transaction() as conn:
            row = conn.execute("SELECT * FROM publish_queue WHERE id = ?", (queue_id,)).fetchone()
            self._mark_permanent_failure_in_tx(
                conn,
                row=row,
                now_iso=now_iso,
                error_code=error_code,
                message=message,
                http_status=http_status,
                actor=actor,
                increment_attempt=True,
            )
            return {
                "queue_id": queue_id,
                "status": "FAILED",
                "attempt_number": int(row["attempt_count"]) + 1,
                "retryable": False,
                "error_code": error_code,
            }

    def _mark_permanent_failure_in_tx(
        self,
        conn: Any,
        *,
        row: Any,
        now_iso: str,
        error_code: str,
        message: str,
        http_status: Optional[int],
        actor: str,
        increment_attempt: bool = False,
    ) -> None:
        queue_id = int(row["id"])
        attempt_no = int(row["attempt_count"]) + (1 if increment_attempt else 0)
        logged_attempt_no = max(1, attempt_no) if increment_attempt else int(row["attempt_count"]) + 1
        conn.execute(
            """
            INSERT INTO publish_attempts (
                queue_id, attempt_number, attempted_at, http_status,
                error_code, error_message, retryable, is_ambiguous
            )
            VALUES (?, ?, ?, ?, ?, ?, 0, 0)
            """,
            (queue_id, logged_attempt_no, now_iso, http_status, error_code, message),
        )
        conn.execute(
            """
            UPDATE publish_queue
            SET status = 'FAILED', attempt_count = ?, locked_at = NULL,
                next_retry_at = NULL, last_error = ?, updated_at = ?
            WHERE id = ?
            """,
            (attempt_no, message, now_iso, queue_id),
        )
        conn.execute(
            "UPDATE drafts SET current_state = 'FAILED', updated_at = ? WHERE id = ?",
            (now_iso, row["draft_id"]),
        )
        self.db.write_audit(
            conn,
            event_type="queue.failed_permanent",
            actor=actor,
            entity_type="publish_queue",
            entity_id=queue_id,
            details={
                "draft_id": row["draft_id"],
                "http_status": http_status,
                "error_code": error_code,
                "error": message,
            },
        )

    def _record_ambiguous_outcome(
        self,
        *,
        queue_id: int,
        error_code: str,
        message: str,
        http_status: Optional[int],
        now: datetime,
        actor: str,
    ) -> dict[str, Any]:
        now_iso = now.isoformat(timespec="seconds")
        with self.db.transaction() as conn:
            row = conn.execute("SELECT * FROM publish_queue WHERE id = ?", (queue_id,)).fetchone()
            attempt_no = int(row["attempt_count"]) + 1
            conn.execute(
                """
                INSERT INTO publish_attempts (
                    queue_id, attempt_number, attempted_at, http_status,
                    error_code, error_message, retryable, is_ambiguous
                )
                VALUES (?, ?, ?, ?, ?, ?, 0, 1)
                """,
                (queue_id, attempt_no, now_iso, http_status, error_code, message),
            )
            conn.execute(
                """
                UPDATE publish_queue
                SET status = 'AMBIGUOUS_TIMEOUT', attempt_count = ?, locked_at = NULL,
                    next_retry_at = NULL, last_error = ?, updated_at = ?
                WHERE id = ?
                """,
                (attempt_no, message, now_iso, queue_id),
            )
            conn.execute(
                "UPDATE drafts SET current_state = 'FAILED', updated_at = ? WHERE id = ?",
                (now_iso, row["draft_id"]),
            )
            self.db.write_audit(
                conn,
                event_type="queue.ambiguous_halted",
                actor=actor,
                entity_type="publish_queue",
                entity_id=queue_id,
                details={
                    "draft_id": row["draft_id"],
                    "http_status": http_status,
                    "error_code": error_code,
                    "error": message,
                },
            )
        return {
            "queue_id": queue_id,
            "status": "AMBIGUOUS_TIMEOUT",
            "attempt_number": attempt_no,
            "retryable": False,
            "error_code": error_code,
        }
