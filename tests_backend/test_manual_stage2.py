"""Offline Stage 2 verification for Manual Publishing Edition backend & calendar (mock-free)."""
from __future__ import annotations

from datetime import datetime, timezone
import json
import os
from pathlib import Path
import subprocess
import sys
import tempfile
import threading
import unittest

from werkzeug.security import generate_password_hash

from app.config import ManualConfig
from app.dashboard import create_manual_app
from app.db import Database
from app.lifecycle import AuthorizationError, LifecycleError
from app.manual_service import (
    ManualConfirmationError,
    ManualPublishingService,
    ManualScheduleError,
    analyze_manual_schedule,
    resolve_manual_schedule_utc,
    utc_to_local,
    validate_manual_post_url,
)

REPO_ROOT = Path(__file__).resolve().parent.parent


def _extract_hidden_value(html: str, name: str) -> str:
    for needle in (f'name="{name}" value="', f'value="'):
        if needle.startswith("name="):
            idx = html.find(needle)
            if idx != -1:
                start = idx + len(needle)
                end = html.find('"', start)
                return html[start:end]
    meta = 'name="csrf-token" content="'
    idx = html.find(meta)
    if idx != -1 and name == "csrf_token":
        start = idx + len(meta)
        end = html.find('"', start)
        return html[start:end]
    return ""


class TestManualStage2Backend(unittest.TestCase):
    def setUp(self) -> None:
        self._tmp = tempfile.TemporaryDirectory()
        self.root = Path(self._tmp.name)
        self.db_path = self.root / "data" / "manual_studio.db"
        self.db = Database(self.db_path)
        self.db.initialize()
        self.service = ManualPublishingService(self.db, default_timezone="Asia/Kolkata")
        self.owner_pw = "ManualOwner!2026#Secure"
        self.cfg = ManualConfig(
            app_env="development",
            app_timezone="Asia/Kolkata",
            sqlite_db_path=self.db_path,
            dashboard_secret_key="manual-stage2-secret-key-at-least-32-chars",
            dashboard_admin_user="owner",
            dashboard_admin_password_hash=generate_password_hash(self.owner_pw),
        )

    def tearDown(self) -> None:
        self._tmp.cleanup()

    def _create_ready_draft(self, text: str = "Real engineering lesson from shipping manual workflows.") -> int:
        created = self.service.create_draft(
            title="Manual Engineering Post",
            topic="Workflow reliability",
            target_audience="Engineering leaders",
            content_text=f"Raw version: {text}",
            hook_text="Raw hook",
            created_by="ai_agent",
        )
        draft_id = int(created["draft_id"])
        self.service.record_humanized(
            draft_id=draft_id,
            content_text=f"Humanized version: {text}",
            hook_text="Stronger human hook",
            cta_text="What failed silently for your team?",
            hashtags=["#Engineering"],
            actor="ai_agent",
        )
        self.service.record_quality_checked(
            draft_id=draft_id,
            content_text=text,
            audit_report={"overall_score": 9.3, "passed": True},
            submit_for_approval=True,
            actor="ai_agent",
        )
        return draft_id

    # ------------------------------------------------------------------
    # Draft Lifecycle & Approval Integrity
    # ------------------------------------------------------------------
    def test_draft_lifecycle_version_history_and_edit_invalidation(self) -> None:
        draft_id = self._create_ready_draft("Original audited manual post text.")

        # AI agent cannot approve or reject.
        with self.assertRaises(AuthorizationError):
            self.service.approve_draft(draft_id=draft_id, decided_by="ai_agent")
        with self.assertRaises(AuthorizationError):
            self.service.reject_draft(draft_id=draft_id, decided_by="assistant")

        # Unapproved draft cannot expose verified copy payload or enter schedule.
        with self.assertRaises(ManualConfirmationError):
            self.service.get_approved_copy_payload(draft_id=draft_id)
        with self.assertRaises(LifecycleError):
            self.service.schedule_draft(
                draft_id=draft_id,
                scheduled_for_local="2099-01-15T10:00:00",
                actor="owner",
            )

        approved = self.service.approve_draft(draft_id=draft_id, decided_by="owner", note="Approved v3")
        copy_payload = self.service.get_approved_copy_payload(draft_id=draft_id)
        self.assertEqual(copy_payload["content_text"], "Original audited manual post text.")
        self.assertEqual(copy_payload["content_hash"], approved["approved_content_hash"])

        # Schedule, then edit: approval and queued calendar entry must both invalidate.
        now = datetime(2026, 12, 15, 12, 0, tzinfo=timezone.utc)
        scheduled = self.service.schedule_draft(
            draft_id=draft_id,
            scheduled_for_local="2026-12-20T10:00:00",
            actor="owner",
            now=now,
        )
        self.assertEqual(scheduled["status"], "QUEUED")

        edit_res = self.service.edit_draft(
            draft_id=draft_id,
            new_content_text="Edited manual post text after owner review.",
            edited_by="owner",
        )
        self.assertEqual(edit_res["state"], "EDITED")
        self.assertEqual(edit_res["invalidated_approvals"], 1)
        self.assertEqual(edit_res["cancelled_queue_items"], 1)

        with self.assertRaises(ManualConfirmationError):
            self.service.get_approved_copy_payload(draft_id=draft_id)
        with self.assertRaises(LifecycleError):
            self.service.schedule_draft(
                draft_id=draft_id,
                scheduled_for_local="2026-12-21T10:00:00",
                actor="owner",
                now=now,
            )

        # Version history preserves all versions in DB.
        with self.db.read() as conn:
            versions = conn.execute(
                "SELECT version_number, stage, content_text FROM content_versions WHERE draft_id = ? ORDER BY version_number ASC",
                (draft_id,),
            ).fetchall()
        self.assertEqual([v["stage"] for v in versions], ["GENERATED", "HUMANIZED", "QUALITY_CHECKED", "EDITED"])

        # Rejection flow works cleanly.
        rej = self.service.reject_draft(draft_id=draft_id, decided_by="owner", note="Needs fresh angle")
        self.assertEqual(rej["state"], "REJECTED")

    # ------------------------------------------------------------------
    # Calendar Scheduling, Cancellation, Rescheduling & Timezones/DST
    # ------------------------------------------------------------------
    def test_scheduling_past_invalid_and_bidirectional_timezones_and_dst(self) -> None:
        fixed_now = datetime(2026, 12, 15, 10, 0, tzinfo=timezone.utc)

        # Bidirectional Asia/Kolkata (+05:30)
        utc_iso, tz_name = resolve_manual_schedule_utc(
            "2026-12-20T14:30:00",
            "Asia/Kolkata",
            now=fixed_now,
        )
        self.assertEqual(utc_iso, "2026-12-20T09:00:00+00:00")
        self.assertEqual(tz_name, "Asia/Kolkata")
        local_back = utc_to_local(utc_iso, "Asia/Kolkata")
        self.assertEqual(local_back["local_iso"], "2026-12-20T14:30:00+05:30")
        self.assertIn("2026-12-20 14:30", local_back["local_display"])

        # Reject past schedule
        with self.assertRaises(ManualScheduleError):
            resolve_manual_schedule_utc("2026-12-15T15:29:00", "Asia/Kolkata", now=fixed_now)

        # Reject malformed timestamps and unknown timezone
        for bad_ts in ("", "not-a-date", "2026-13-45T10:00:00", "20261220"):
            with self.assertRaises(ManualScheduleError):
                resolve_manual_schedule_utc(bad_ts, "Asia/Kolkata", now=fixed_now)
        with self.assertRaises(ManualScheduleError):
            resolve_manual_schedule_utc("2026-12-20T10:00:00", "Mars/Olympus", now=fixed_now)
        with self.assertRaises(ManualScheduleError):
            utc_to_local("2026-12-20T09:00:00+00:00", "Mars/Olympus")

        # Nonexistent DST spring-forward gap in America/New_York (2026-03-08 02:30 skipped)
        spring_now = datetime(2026, 3, 1, 0, 0, tzinfo=timezone.utc)
        with self.assertRaises(ManualScheduleError):
            resolve_manual_schedule_utc("2026-03-08T02:30:00", "America/New_York", now=spring_now)

        # Ambiguous DST fall-back fold in America/New_York (2026-11-01 01:30 occurs twice)
        fall_now = datetime(2026, 10, 25, 0, 0, tzinfo=timezone.utc)
        fold0 = analyze_manual_schedule("2026-11-01T01:30:00", "America/New_York", fold=0, now=fall_now)
        fold1 = analyze_manual_schedule("2026-11-01T01:30:00", "America/New_York", fold=1, now=fall_now)
        self.assertTrue(fold0["is_ambiguous"])
        self.assertTrue(fold1["is_ambiguous"])
        self.assertEqual(fold0["utc_iso"], "2026-11-01T05:30:00+00:00")
        self.assertEqual(fold1["utc_iso"], "2026-11-01T06:30:00+00:00")
        with self.assertRaises(ManualScheduleError):
            analyze_manual_schedule("2026-11-01T01:30:00", "America/New_York", fold=2, now=fall_now)

    def test_schedule_reschedule_cancel_and_no_auto_publish_when_overdue(self) -> None:
        draft_id = self._create_ready_draft("Calendar slot test post.")
        self.service.approve_draft(draft_id=draft_id, decided_by="owner")

        t0 = datetime(2026, 12, 15, 10, 0, tzinfo=timezone.utc)
        sched = self.service.schedule_draft(
            draft_id=draft_id,
            scheduled_for_local="2026-12-16T10:00:00",
            actor="owner",
            now=t0,
        )
        queue_id = int(sched["queue_id"])
        self.assertEqual(sched["scheduled_for_utc"], "2026-12-16T04:30:00+00:00")

        # Cannot schedule past slot on reschedule
        with self.assertRaises(ManualScheduleError):
            self.service.reschedule_scheduled_draft(
                queue_id=queue_id,
                scheduled_for_local="2026-12-15T12:00:00",
                actor="owner",
                now=t0,
            )

        # Valid reschedule updates UTC and preserves approval
        resched = self.service.reschedule_scheduled_draft(
            queue_id=queue_id,
            scheduled_for_local="2026-12-17T11:30:00",
            actor="owner",
            now=t0,
        )
        self.assertEqual(resched["scheduled_for_utc"], "2026-12-17T06:00:00+00:00")

        # Even well past scheduled time, upcoming query shows overdue=True and NEVER auto-publishes!
        far_future = datetime(2026, 12, 30, 0, 0, tzinfo=timezone.utc)
        upcoming = self.service.get_upcoming_scheduled_posts(now=far_future)
        self.assertEqual(len(upcoming), 1)
        self.assertTrue(upcoming[0]["is_overdue"])
        self.assertEqual(upcoming[0]["queue_status"], "QUEUED")
        self.assertEqual(upcoming[0]["draft_state"], "QUEUED")

        # Cancel slot cleanly
        cancelled = self.service.cancel_scheduled_draft(queue_id=queue_id, actor="owner", reason="Moved to next week")
        self.assertEqual(cancelled["status"], "CANCELLED")
        self.assertEqual(self.service.get_upcoming_scheduled_posts(now=far_future), [])

    # ------------------------------------------------------------------
    # Manual Publication Confirmation & Missed/Failure Recording
    # ------------------------------------------------------------------
    def test_manual_confirmation_records_separate_url_timestamp_and_blocks_duplicates(self) -> None:
        draft_id = self._create_ready_draft("Confirmed manual post content.")
        # Unapproved confirmation refused
        with self.assertRaises(ManualConfirmationError):
            self.service.confirm_manual_published(draft_id=draft_id, actor="owner")

        self.service.approve_draft(draft_id=draft_id, decided_by="owner")
        t0 = datetime(2026, 12, 15, 10, 0, tzinfo=timezone.utc)
        self.service.schedule_draft(
            draft_id=draft_id,
            scheduled_for_local="2026-12-16T10:00:00",
            actor="owner",
            now=t0,
        )

        # Reject invalid URLs
        for bad_url in ("http://www.linkedin.com/posts/x", "javascript:alert(1)", "https://evil.example.com/posts/1"):
            with self.assertRaises(ManualConfirmationError):
                validate_manual_post_url(bad_url)

        post_url = "https://www.linkedin.com/posts/aarya-test_activity-123456"
        pub_time = datetime(2026, 12, 16, 4, 35, tzinfo=timezone.utc)
        confirmed = self.service.confirm_manual_published(
            draft_id=draft_id,
            actor="owner",
            manual_post_url=post_url,
            note="Posted manually from LinkedIn web",
            now=pub_time,
        )
        self.assertEqual(confirmed["state"], "PUBLISHED")
        self.assertEqual(confirmed["manual_post_url"], post_url)
        self.assertIsNone(confirmed["linkedin_post_urn"])
        self.assertEqual(confirmed["published_at_utc"], "2026-12-16T04:35:00+00:00")

        # Duplicate confirmation blocked
        with self.assertRaises(ManualConfirmationError):
            self.service.confirm_manual_published(draft_id=draft_id, actor="owner", now=pub_time)

        # Verify automated publishing fields stay NULL and manual URL is stored strictly in audit_log
        with self.db.read() as conn:
            q_row = conn.execute("SELECT * FROM publish_queue WHERE id = ?", (confirmed["queue_id"],)).fetchone()
            a_row = conn.execute("SELECT * FROM publish_attempts WHERE queue_id = ?", (confirmed["queue_id"],)).fetchone()
            audit_row = conn.execute(
                """
                SELECT * FROM audit_log
                WHERE event_type = 'manual.published_confirmed' AND entity_type = 'draft' AND entity_id = ?
                ORDER BY id DESC LIMIT 1
                """,
                (draft_id,),
            ).fetchone()
        self.assertIsNone(q_row["linkedin_post_urn"])
        self.assertIsNone(q_row["last_error"])
        self.assertIsNone(a_row["linkedin_post_urn"])
        self.assertIsNone(a_row["http_status"])
        self.assertIsNone(a_row["error_message"])
        self.assertEqual(a_row["error_code"], "MANUAL_CONFIRMED")
        self.assertEqual(a_row["attempted_at"], "2026-12-16T04:35:00+00:00")
        self.assertIsNotNone(audit_row)
        audit_details = json.loads(audit_row["details_json"])
        self.assertEqual(audit_details["manual_post_url"], post_url)
        self.assertEqual(audit_details["published_at_utc"], "2026-12-16T04:35:00+00:00")
        self.assertEqual(audit_details["note"], "Posted manually from LinkedIn web")

        history = self.service.get_publishing_history()
        self.assertEqual(len(history), 1)
        self.assertEqual(history[0]["manual_post_url"], post_url)
        self.assertIsNone(history[0]["linkedin_post_urn"])
        self.assertEqual(history[0]["confirmed_by"], "owner")
        self.assertEqual(history[0]["confirmation_code"], "MANUAL_CONFIRMED")
        self.assertEqual(history[0]["published_at_utc"], "2026-12-16T04:35:00+00:00")
        self.assertEqual(history[0]["outcome_note"], "Posted manually from LinkedIn web")

        # Direct APPROVED -> PUBLISHED confirmation without scheduling slot also works cleanly
        direct_draft_id = self._create_ready_draft("Immediate manual publish without schedule.")
        self.service.approve_draft(draft_id=direct_draft_id, decided_by="owner")
        direct_conf = self.service.confirm_manual_published(
            draft_id=direct_draft_id,
            actor="owner",
            manual_post_url=None,
            now=pub_time,
        )
        self.assertEqual(direct_conf["state"], "PUBLISHED")
        self.assertIsNone(direct_conf["manual_post_url"])
        self.assertIsNone(direct_conf["linkedin_post_urn"])

    def test_record_manual_failure_and_missed_confirmation(self) -> None:
        draft_id = self._create_ready_draft("Missed schedule window post.")
        self.service.approve_draft(draft_id=draft_id, decided_by="owner")
        t0 = datetime(2026, 12, 15, 10, 0, tzinfo=timezone.utc)
        sched = self.service.schedule_draft(
            draft_id=draft_id,
            scheduled_for_local="2026-12-16T09:00:00",
            actor="owner",
            now=t0,
        )

        failed = self.service.record_manual_failure(
            draft_id=draft_id,
            queue_id=int(sched["queue_id"]),
            actor="owner",
            reason="Owner missed morning posting window",
            missed=True,
        )
        self.assertEqual(failed["state"], "FAILED")
        self.assertEqual(failed["error_code"], "MANUAL_MISSED")

        history = self.service.get_publishing_history()
        self.assertEqual(history[0]["draft_state"], "FAILED")
        self.assertEqual(history[0]["confirmation_code"], "MANUAL_MISSED")
        self.assertIsNone(history[0]["linkedin_post_urn"])

    def test_authenticated_manual_routes_enforce_auth_csrf_and_owner_identity(self) -> None:
        draft_id = self._create_ready_draft("HTTP route confirmation test.")
        self.service.approve_draft(draft_id=draft_id, decided_by="owner")

        app = create_manual_app(self.cfg, db=self.db, force_secure_cookies=False)
        client = app.test_client()

        # Unauthenticated POST rejected
        unauth = client.post(
            f"/drafts/{draft_id}/confirm-published",
            json={"confirm_published": True},
            headers={"Accept": "application/json"},
        )
        self.assertEqual(unauth.status_code, 401)

        # Log in as owner
        login_page = client.get("/login")
        login_csrf = _extract_hidden_value(login_page.get_data(as_text=True), "login_csrf")
        self.assertTrue(login_csrf)
        login_resp = client.post(
            "/login",
            data={"username": "owner", "password": self.owner_pw, "login_csrf": login_csrf},
            follow_redirects=False,
        )
        self.assertEqual(login_resp.status_code, 302)

        # Grab authenticated CSRF token
        overview_html = client.get("/").get_data(as_text=True)
        csrf_token = _extract_hidden_value(overview_html, "csrf_token")
        self.assertTrue(csrf_token)

        # Invalid CSRF fails with 403
        bad_csrf = client.post(
            f"/drafts/{draft_id}/confirm-published",
            json={"confirm_published": True, "csrf_token": "tampered"},
            headers={"Accept": "application/json"},
        )
        self.assertEqual(bad_csrf.status_code, 403)

        # Schedule via JSON POST with spoofed actor ignored
        sched_resp = client.post(
            f"/drafts/{draft_id}/schedule",
            json={
                "scheduled_for_local": "2099-05-01T10:00:00",
                "actor": "ai_agent",
                "decided_by": "attacker",
            },
            headers={"X-CSRF-Token": csrf_token, "Accept": "application/json"},
        )
        self.assertEqual(sched_resp.status_code, 200)
        self.assertEqual(sched_resp.get_json()["status"], "QUEUED")

        # Confirm manual publication via JSON POST with spoofed actor
        conf_resp = client.post(
            f"/drafts/{draft_id}/confirm-published",
            json={
                "confirm_published": "yes",
                "manual_post_url": "https://www.linkedin.com/posts/owner_http-confirmed-1",
                "actor": "ai_agent",
            },
            headers={"X-CSRF-Token": csrf_token, "Accept": "application/json"},
        )
        self.assertEqual(conf_resp.status_code, 200)
        payload = conf_resp.get_json()
        self.assertTrue(payload["ok"])
        self.assertEqual(payload["confirmed_by"], "owner")
        self.assertIsNone(payload["linkedin_post_urn"])

        # Spoof attempt logged in audit_log
        with self.db.read() as conn:
            spoof_row = conn.execute(
                "SELECT actor, entity_id FROM audit_log WHERE event_type = 'security.spoofed_actor_ignored' ORDER BY id DESC LIMIT 1"
            ).fetchone()
        self.assertIsNotNone(spoof_row)
        self.assertEqual(spoof_row["actor"], "owner")

    # ------------------------------------------------------------------
    # Edition Separation & Isolation Verification
    # ------------------------------------------------------------------
    def test_manual_stage2_runtime_never_imports_automated_modules_or_spawns_threads(self) -> None:
        probe = """
import json, sys, threading
before_threads = {t.name for t in threading.enumerate()}
import app.manual_service as ms
from app.dashboard import create_manual_app
from app.config import ManualConfig
from werkzeug.security import generate_password_hash
import tempfile
from pathlib import Path

with tempfile.TemporaryDirectory() as td:
    cfg = ManualConfig(
        app_env="development",
        app_timezone="Asia/Kolkata",
        sqlite_db_path=Path(td) / "manual.db",
        dashboard_secret_key="isolation-secret-key-at-least-32-chars",
        dashboard_admin_user="owner",
        dashboard_admin_password_hash=generate_password_hash("StrongManualPass!99"),
    )
    flask_app = create_manual_app(cfg, force_secure_cookies=False)

after_threads = {t.name for t in threading.enumerate()}
forbidden = [m for m in sys.modules if m in {
    "app.oauth", "app.token_manager", "app.publisher", "app.scheduler", "app.crypto", "requests"
} or m.startswith("app.oauth.") or m.startswith("app.scheduler.")]
print(json.dumps({
    "forbidden": forbidden,
    "new_threads": sorted(after_threads - before_threads),
}))
"""
        env = dict(os.environ, PYTHONPATH=str(REPO_ROOT))
        proc = subprocess.run(
            [sys.executable, "-c", probe],
            cwd=str(REPO_ROOT),
            env=env,
            capture_output=True,
            text=True,
            encoding="utf-8",
            check=True,
        )
        result = json.loads(proc.stdout.strip())
        self.assertEqual(result["forbidden"], [])
        self.assertEqual(result["new_threads"], [])

        # Also check current process has no active scheduler threads
        scheduler_threads = [t for t in threading.enumerate() if "scheduler" in t.name.lower()]
        self.assertEqual(scheduler_threads, [])
