"""Offline mocked tests for Phase 2 Stage 4 publishing scheduler & recovery."""
from __future__ import annotations

from concurrent.futures import ThreadPoolExecutor
from datetime import datetime, timedelta, timezone
from pathlib import Path
import tempfile
import threading
import unittest

import requests

from app.config import BackendConfig, load_config
from app.crypto import generate_encryption_key
from app.db import Database
from app.lifecycle import LifecycleError, PostLifecycleService
from app.oauth import OAuthTokenBundle, VerifiedMemberIdentity
from app.publisher import LinkedInPostsClient
from app.scheduler import (
    PublishScheduler,
    RetryPolicy,
    ScheduleValidationError,
    SchedulerError,
    resolve_schedule_utc,
)
from app.token_manager import TokenManager


class _Resp:
    def __init__(self, status_code: int, *, headers: dict[str, str] | None = None, json_body: object = None):
        self.status_code = status_code
        self.headers = headers or {}
        self._json_body = json_body

    def json(self) -> object:
        if isinstance(self._json_body, Exception):
            raise self._json_body
        return self._json_body


class _SequenceSession:
    """Thread-safe scripted mock HTTP session."""

    def __init__(self, outcomes: list[object]):
        self._outcomes = list(outcomes)
        self._lock = threading.Lock()
        self.calls: list[dict[str, object]] = []

    def post(self, url: str, json=None, headers=None, timeout=None) -> _Resp:
        with self._lock:
            self.calls.append({"url": url, "json": dict(json or {}), "headers": dict(headers or {})})
            if not self._outcomes:
                raise AssertionError("No mocked HTTP responses left")
            item = self._outcomes.pop(0)
        if isinstance(item, Exception):
            raise item
        return item  # type: ignore[return-value]


def _make_config(db_path: Path, enc_key: str) -> BackendConfig:
    return load_config(
        env_file=None,
        environ={
            "APP_ENV": "development",
            "APP_TIMEZONE": "Asia/Kolkata",
            "SQLITE_DB_PATH": str(db_path),
            "LINKEDIN_CLIENT_ID": "test-client",
            "LINKEDIN_CLIENT_SECRET": "test-secret-value",
            "LINKEDIN_REDIRECT_URI": "https://tunnel.example.com/auth/linkedin/callback",
            "LINKEDIN_SCOPES": "openid profile w_member_social",
            "LINKEDIN_API_VERSION": "202611",
            "TOKEN_ENCRYPTION_KEY": enc_key,
            "DASHBOARD_SECRET_KEY": "test-dashboard-secret",
            "DASHBOARD_ADMIN_USER": "aarya",
            "DASHBOARD_ADMIN_PASSWORD_HASH": "scrypt:32768:8:1$salt$hash",
        },
        require_secrets=True,
    )


class TestStage4Scheduler(unittest.TestCase):
    def setUp(self) -> None:
        self._tmpdir = tempfile.TemporaryDirectory()
        self.db_path = Path(self._tmpdir.name) / "stage4.db"
        self.enc_key = generate_encryption_key()
        self.config = _make_config(self.db_path, self.enc_key)
        self.db = Database(self.db_path)
        self.db.initialize()
        self.lifecycle = PostLifecycleService(self.db)
        self.token_manager = TokenManager(self.config, self.db)
        self.base_now = datetime(2026, 12, 14, 4, 30, 0, tzinfo=timezone.utc)  # 10:00:00 IST

    def tearDown(self) -> None:
        self._tmpdir.cleanup()

    def _connect_member(
        self,
        *,
        scopes: tuple[str, ...] = ("openid", "profile", "w_member_social"),
        permissions_verified: bool = True,
        expires_in: int = 86400,
        connected_at: datetime | None = None,
    ) -> None:
        self.token_manager.store_connection(
            bundle=OAuthTokenBundle(
                access_token="stage4-valid-access-token",
                expires_in=expires_in,
                refresh_token=None,
                refresh_token_expires_in=None,
                granted_scopes=scopes,
                permissions_verified=permissions_verified,
            ),
            identity=VerifiedMemberIdentity(
                member_sub="aarya4",
                member_urn="urn:li:person:aarya4",
                display_name="Aarya",
            ),
            now=connected_at or self.base_now,
            actor="aarya",
        )

    def _queue_post(
        self,
        text: str = "Scheduled post content",
        *,
        scheduled_for_local: str = "2026-12-14T10:00:00",
        max_attempts: int = 3,
    ) -> tuple[int, int, int]:
        created = self.lifecycle.create_draft(title="Stage 4", content_text="Initial draft")
        draft_id = created["draft_id"]
        self.lifecycle.record_humanized(draft_id=draft_id, content_text=text)
        self.lifecycle.record_quality_checked(
            draft_id=draft_id,
            audit_report={"passed": True, "score": 9},
            submit_for_approval=True,
        )
        approved = self.lifecycle.approve_draft(draft_id=draft_id, decided_by="aarya")
        queued = self.lifecycle.queue_approved_post(
            draft_id=draft_id,
            scheduled_for_local=scheduled_for_local,
            scheduled_timezone="Asia/Kolkata",
            actor="aarya",
            max_attempts=max_attempts,
        )
        return draft_id, approved["version_id"], queued["queue_id"]

    def _make_scheduler(
        self,
        outcomes: list[object],
        *,
        policy: RetryPolicy | None = None,
    ) -> tuple[_SequenceSession, PublishScheduler]:
        session = _SequenceSession(outcomes)
        client = LinkedInPostsClient(self.config, http_session=session)  # type: ignore[arg-type]
        scheduler = PublishScheduler(
            config=self.config,
            db=self.db,
            token_manager=self.token_manager,
            posts_client=client,
            lifecycle=self.lifecycle,
            retry_policy=policy or RetryPolicy(base_backoff_seconds=60, max_backoff_seconds=300, lock_timeout_seconds=300),
        )
        return session, scheduler

    def test_timezone_and_dst_edge_cases(self) -> None:
        # Asia/Kolkata is strictly UTC+05:30 all year round
        utc_iso, tz_name = resolve_schedule_utc("2026-12-14T09:30:00", "Asia/Kolkata")
        self.assertEqual(utc_iso, "2026-12-14T04:00:00+00:00")
        self.assertEqual(tz_name, "Asia/Kolkata")

        # DST spring-forward nonexistent gap in America/New_York -> rejected
        with self.assertRaises(ScheduleValidationError):
            resolve_schedule_utc("2026-03-08T02:30:00", "America/New_York")

        # DST fall-back repeated hour resolves cleanly & distinctly by fold
        utc_fold0, _ = resolve_schedule_utc("2026-11-01T01:30:00", "America/New_York", fold=0)
        utc_fold1, _ = resolve_schedule_utc("2026-11-01T01:30:00", "America/New_York", fold=1)
        self.assertEqual(utc_fold0, "2026-11-01T05:30:00+00:00")
        self.assertEqual(utc_fold1, "2026-11-01T06:30:00+00:00")

        with self.assertRaises(ScheduleValidationError):
            resolve_schedule_utc("2026-12-14T10:00:00", "Invalid/Zone")

    def test_concurrent_workers_only_publish_once(self) -> None:
        self._connect_member()
        self._queue_post("Concurrent worker safety check", scheduled_for_local="2026-12-14T09:55:00")

        session = _SequenceSession([_Resp(201, headers={"x-restli-id": "urn:li:share:concurrent-1"})])

        def _worker(idx: int) -> dict | None:
            client = LinkedInPostsClient(self.config, http_session=session)  # type: ignore[arg-type]
            worker_scheduler = PublishScheduler(
                config=self.config,
                db=self.db,
                token_manager=TokenManager(self.config, self.db),
                posts_client=client,
                lifecycle=PostLifecycleService(self.db),
            )
            return worker_scheduler.process_next_due_job(now=self.base_now, worker_id=f"worker-{idx}")

        with ThreadPoolExecutor(max_workers=4) as pool:
            results = list(pool.map(_worker, range(4)))

        published = [r for r in results if r is not None and r.get("status") == "PUBLISHED"]
        self.assertEqual(len(published), 1)
        self.assertEqual(len([r for r in results if r is None]), 3)
        self.assertEqual(len(session.calls), 1)

    def test_due_time_honored_and_pre_attempt_invariants_block_tampering(self) -> None:
        self._connect_member()
        # Scheduled 30 mins in the future (10:30 IST, base_now is 10:00 IST)
        draft_id, version_id, queue_id = self._queue_post(
            "Future approved post", scheduled_for_local="2026-12-14T10:30:00"
        )
        session, scheduler = self._make_scheduler([_Resp(201, headers={"x-restli-id": "urn:li:share:should-not-run"})])

        early = scheduler.run_pending(now=self.base_now)
        self.assertEqual(early["processed"], [])
        self.assertEqual(len(session.calls), 0)

        # Tamper SHA-256 content in DB before due time arrives -> must permanently block without HTTP
        with self.db.transaction() as conn:
            conn.execute(
                "UPDATE content_versions SET content_text = 'Modified without approval' WHERE id = ?",
                (version_id,),
            )

        due = scheduler.run_pending(now=self.base_now + timedelta(minutes=35))
        self.assertEqual(len(due["processed"]), 1)
        self.assertEqual(due["processed"][0]["status"], "FAILED")
        self.assertEqual(len(session.calls), 0)
        with self.db.read() as conn:
            attempt = conn.execute("SELECT error_code, retryable FROM publish_attempts WHERE queue_id = ?", (queue_id,)).fetchone()
            self.assertEqual(attempt["error_code"], "HASH_MISMATCH")
            self.assertEqual(attempt["retryable"], 0)
            self.assertEqual(conn.execute("SELECT current_state FROM drafts WHERE id = ?", (draft_id,)).fetchone()["current_state"], "FAILED")

    def test_rate_limit_retry_after_and_bounded_backoff_exhaustion(self) -> None:
        self._connect_member()
        # 1. Rate-limited with Retry-After: 90s then succeeds on retry #2
        _, _, q1 = self._queue_post("Rate limit recovery post", scheduled_for_local="2026-12-14T09:50:00", max_attempts=3)
        session1, sched1 = self._make_scheduler(
            [
                _Resp(429, headers={"Retry-After": "90"}, json_body={"code": "RATE_LIMIT", "message": "Slow down"}),
                _Resp(201, headers={"x-restli-id": "urn:li:share:after-429"}),
            ],
            policy=RetryPolicy(base_backoff_seconds=30, max_backoff_seconds=120),
        )
        r1 = sched1.process_next_due_job(now=self.base_now)
        self.assertEqual(r1["status"], "QUEUED")
        self.assertEqual(r1["delay_seconds"], 90)

        # Not due yet at +45s
        self.assertIsNone(sched1.process_next_due_job(now=self.base_now + timedelta(seconds=45)))
        self.assertEqual(len(session1.calls), 1)

        # Due at +95s -> publishes cleanly
        r2 = sched1.process_next_due_job(now=self.base_now + timedelta(seconds=95))
        self.assertEqual(r2["status"], "PUBLISHED")
        self.assertEqual(r2["linkedin_post_urn"], "urn:li:share:after-429")
        self.assertEqual(len(session1.calls), 2)

        # 2. Bounded exponential backoff on repeated HTTP 429 up to max_attempts=3 then FAILED
        _, _, q2 = self._queue_post("Backoff exhaustion post", scheduled_for_local="2026-12-14T09:50:00", max_attempts=3)
        session2, sched2 = self._make_scheduler(
            [
                _Resp(429, json_body={"message": "Rate limit 1"}),
                _Resp(429, json_body={"message": "Rate limit 2"}),
                _Resp(429, json_body={"message": "Rate limit 3"}),
            ],
            policy=RetryPolicy(base_backoff_seconds=100, max_backoff_seconds=150),
        )
        t0 = self.base_now + timedelta(minutes=10)
        f1 = sched2.process_next_due_job(now=t0)
        self.assertEqual(f1["status"], "QUEUED")
        self.assertEqual(f1["delay_seconds"], 100)  # 100 * 2^0

        f2 = sched2.process_next_due_job(now=t0 + timedelta(seconds=100))
        self.assertEqual(f2["status"], "QUEUED")
        self.assertEqual(f2["delay_seconds"], 150)  # min(100 * 2^1=200, cap=150)

        f3 = sched2.process_next_due_job(now=t0 + timedelta(seconds=250))
        self.assertEqual(f3["status"], "FAILED")
        self.assertFalse(f3["retryable"])
        self.assertEqual(len(session2.calls), 3)

        with self.db.read() as conn:
            attempts = conn.execute(
                "SELECT attempt_number, retryable, http_status FROM publish_attempts WHERE queue_id = ? ORDER BY attempt_number",
                (q2,),
            ).fetchall()
            self.assertEqual(
                [(a["attempt_number"], a["retryable"], a["http_status"]) for a in attempts],
                [(1, 1, 429), (2, 1, 429), (3, 0, 429)],
            )

    def test_http_500_502_503_504_halt_in_ambiguous_timeout_without_auto_retry(self) -> None:
        self._connect_member()
        for code in (500, 502, 503, 504):
            with self.subTest(http_status=code):
                draft_id, _, q_id = self._queue_post(
                    f"Server {code} ambiguity check",
                    scheduled_for_local="2026-12-14T09:50:00",
                    max_attempts=3,
                )
                session, sched = self._make_scheduler(
                    [
                        _Resp(code, json_body={"message": f"Upstream {code}"}),
                        _Resp(201, headers={"x-restli-id": f"urn:li:share:dup-{code}"}),
                    ]
                )
                out = sched.process_next_due_job(now=self.base_now)
                self.assertEqual(out["status"], "AMBIGUOUS_TIMEOUT")
                self.assertFalse(out["retryable"])

                # Even after hours pass, scheduler must NEVER auto-retry ambiguous 5xx outcomes.
                self.assertIsNone(sched.process_next_due_job(now=self.base_now + timedelta(hours=6)))
                self.assertEqual(len(session.calls), 1)

                with self.db.read() as conn:
                    q_row = conn.execute("SELECT status FROM publish_queue WHERE id = ?", (q_id,)).fetchone()
                    d_row = conn.execute("SELECT current_state FROM drafts WHERE id = ?", (draft_id,)).fetchone()
                    a_row = conn.execute(
                        "SELECT http_status, retryable, is_ambiguous FROM publish_attempts WHERE queue_id = ?",
                        (q_id,),
                    ).fetchone()
                    self.assertEqual(q_row["status"], "AMBIGUOUS_TIMEOUT")
                    self.assertEqual(d_row["current_state"], "FAILED")
                    self.assertEqual(a_row["http_status"], code)
                    self.assertEqual(a_row["retryable"], 0)
                    self.assertEqual(a_row["is_ambiguous"], 1)

    def test_permanent_4xx_and_expired_token_do_not_retry(self) -> None:
        self._connect_member()
        _, _, q_422 = self._queue_post("Permanent 422 test", scheduled_for_local="2026-12-14T09:50:00", max_attempts=3)
        session, sched = self._make_scheduler([_Resp(422, json_body={"code": "INVALID", "message": "Rejected"})])
        res = sched.process_next_due_job(now=self.base_now)
        self.assertEqual(res["status"], "FAILED")
        self.assertEqual(res["attempt_number"], 1)
        self.assertEqual(len(session.calls), 1)

        # Subsequent run should NOT retry failed item
        self.assertIsNone(sched.process_next_due_job(now=self.base_now + timedelta(hours=1)))
        self.assertEqual(len(session.calls), 1)

        # Expired token without refresh token -> fails cleanly without HTTP /rest/posts call
        self._connect_member(connected_at=self.base_now - timedelta(hours=3), expires_in=60)
        _, _, q_exp = self._queue_post("Expired token test", scheduled_for_local="2026-12-14T09:55:00")
        session2, sched2 = self._make_scheduler([])
        exp_res = sched2.process_next_due_job(now=self.base_now)
        self.assertEqual(exp_res["status"], "FAILED")
        self.assertEqual(exp_res["error_code"], "REAUTHORIZATION_REQUIRED")
        self.assertEqual(len(session2.calls), 0)
        self.assertEqual(self.token_manager.get_connection_status(now=self.base_now)["status"], "EXPIRED")

    def test_ambiguous_outcomes_and_reconciliation(self) -> None:
        self._connect_member()
        draft_id, _, q_timeout = self._queue_post("Timeout safety test", scheduled_for_local="2026-12-14T09:50:00")
        session, sched = self._make_scheduler([requests.ReadTimeout("Timed out awaiting LinkedIn response")])

        out = sched.process_next_due_job(now=self.base_now)
        self.assertEqual(out["status"], "AMBIGUOUS_TIMEOUT")

        # Must NEVER auto-retry or resend on next worker tick
        self.assertIsNone(sched.process_next_due_job(now=self.base_now + timedelta(minutes=30)))
        self.assertEqual(len(session.calls), 1)

        # Even AI reconciliation or missing URN is rejected
        with self.assertRaises(SchedulerError):
            sched.reconcile_ambiguous_job(
                queue_id=q_timeout, outcome="PUBLISHED", linkedin_post_urn="urn:li:share:1", actor="ai_agent"
            )
        with self.assertRaises(SchedulerError):
            sched.reconcile_ambiguous_job(
                queue_id=q_timeout, outcome="PUBLISHED", linkedin_post_urn="", actor="aarya"
            )

        # Human operator confirms post actually appeared on LinkedIn -> mark PUBLISHED & block duplicates
        reconciled = sched.reconcile_ambiguous_job(
            queue_id=q_timeout,
            outcome="PUBLISHED",
            linkedin_post_urn="urn:li:share:verified-on-linkedin",
            actor="aarya",
            note="Verified visible in profile feed.",
        )
        self.assertEqual(reconciled["status"], "PUBLISHED")
        with self.assertRaises(LifecycleError):
            self.lifecycle.queue_approved_post(
                draft_id=draft_id, scheduled_for_local="2026-12-15T10:00:00", actor="aarya"
            )

        # Also verify HTTP 201 without x-restli-id -> treated as AMBIGUOUS_TIMEOUT, not retried
        _, _, q_no_urn = self._queue_post("201 missing URN", scheduled_for_local="2026-12-14T09:50:00")
        session_urn, sched_urn = self._make_scheduler([_Resp(201, headers={}, json_body={})])
        out2 = sched_urn.process_next_due_job(now=self.base_now)
        self.assertEqual(out2["status"], "AMBIGUOUS_TIMEOUT")
        self.assertEqual(len(session_urn.calls), 1)

    def test_process_restart_stale_locks_never_auto_resend(self) -> None:
        self._connect_member()
        draft_id, _, q_stale = self._queue_post("Crash mid-flight", scheduled_for_local="2026-12-14T09:50:00")

        # Simulate Worker 1 claiming the job and crashing 10 minutes ago
        self.lifecycle.claim_for_publish(queue_id=q_stale, actor="worker-crashed")
        stale_time = (self.base_now - timedelta(minutes=10)).isoformat(timespec="seconds")
        with self.db.transaction() as conn:
            conn.execute("UPDATE publish_queue SET locked_at = ? WHERE id = ?", (stale_time, q_stale))

        # Fresh scheduler starts after process restart
        session, restarted_sched = self._make_scheduler(
            [_Resp(201, headers={"x-restli-id": "urn:li:share:must-not-double-post"})],
            policy=RetryPolicy(lock_timeout_seconds=300),
        )
        summary = restarted_sched.run_pending(now=self.base_now, recover_stale=True)

        self.assertEqual(len(summary["recovered_stale_locks"]), 1)
        self.assertEqual(summary["recovered_stale_locks"][0]["status"], "AMBIGUOUS_TIMEOUT")
        self.assertEqual(summary["processed"], [])
        self.assertEqual(len(session.calls), 0)

        with self.db.read() as conn:
            attempt = conn.execute(
                "SELECT error_code, is_ambiguous, retryable FROM publish_attempts WHERE queue_id = ?", (q_stale,)
            ).fetchone()
            self.assertEqual(attempt["error_code"], "STALE_LOCK_RECOVERY")
            self.assertEqual(attempt["is_ambiguous"], 1)
            self.assertEqual(attempt["retryable"], 0)

        # Operator confirms post did NOT go out -> can reconcile as CANCELLED safely
        rec = restarted_sched.reconcile_ambiguous_job(queue_id=q_stale, outcome="CANCELLED", actor="aarya")
        self.assertEqual(rec["status"], "CANCELLED")
        with self.db.read() as conn:
            self.assertEqual(
                conn.execute("SELECT current_state FROM drafts WHERE id = ?", (draft_id,)).fetchone()["current_state"],
                "CANCELLED",
            )

    def test_reschedule_and_cancel_preserve_approval_gates(self) -> None:
        self._connect_member()
        draft_id, _, queue_id = self._queue_post("Reschedule & cancel test", scheduled_for_local="2026-12-14T10:00:00")
        session, sched = self._make_scheduler([_Resp(201, headers={"x-restli-id": "urn:li:share:resched"})])

        # Move forward to 12:00 IST (06:30 UTC)
        moved = sched.reschedule_job(
            queue_id=queue_id,
            scheduled_for_local="2026-12-14T12:00:00",
            scheduled_timezone="Asia/Kolkata",
            actor="aarya",
        )
        self.assertEqual(moved["scheduled_for_utc"], "2026-12-14T06:30:00+00:00")

        # AI actor blocked from rescheduling or cancelling
        with self.assertRaises(SchedulerError):
            sched.reschedule_job(queue_id=queue_id, scheduled_for_local="2026-12-14T13:00:00", actor="ai_agent")
        with self.assertRaises(SchedulerError):
            sched.cancel_job(queue_id=queue_id, actor="ai_agent")

        # Still due at 10:00 IST? No, because moved to 12:00 IST!
        self.assertIsNone(sched.process_next_due_job(now=self.base_now))

        # Editing invalidates approval & cancels queue -> reschedule must be blocked
        self.lifecycle.edit_draft(draft_id=draft_id, new_content_text="Edited after queue", edited_by="aarya")
        with self.assertRaises(SchedulerError):
            sched.reschedule_job(queue_id=queue_id, scheduled_for_local="2026-12-14T13:00:00", actor="aarya")

        # Cancel path on fresh approved item prevents later execution
        _, _, q_cancel = self._queue_post("Cancel before send", scheduled_for_local="2026-12-14T09:50:00")
        sched.cancel_job(queue_id=q_cancel, actor="aarya")
        self.assertIsNone(sched.process_next_due_job(now=self.base_now))
        self.assertEqual(len(session.calls), 0)


if __name__ == "__main__":
    unittest.main()
