"""Offline Stage 3 verification for Manual Studio dashboard UI, calendar, copy integrity & routes."""
from __future__ import annotations

from datetime import datetime, timedelta, timezone
import json
from pathlib import Path
import tempfile
import threading
import unittest
from unittest.mock import patch

from werkzeug.security import generate_password_hash

from app.config import ManualConfig
from app.dashboard import create_manual_app
from app.db import Database
from app.manual_service import ManualPublishingService
from app.manual_wsgi import create_manual_wsgi_app


def _extract_hidden_value(html: str, name: str) -> str:
    needle = f'name="{name}" value="'
    idx = html.find(needle)
    if idx == -1:
        return ""
    start = idx + len(needle)
    end = html.find('"', start)
    return html[start:end]


class TestManualStage3Dashboard(unittest.TestCase):
    def setUp(self) -> None:
        self._tmp = tempfile.TemporaryDirectory()
        self.root = Path(self._tmp.name)
        self.db_path = self.root / "data" / "manual_studio.db"
        self.db = Database(self.db_path)
        self.db.initialize()
        self.service = ManualPublishingService(self.db, default_timezone="Asia/Kolkata")
        self.owner_pw = "ManualStage3!Owner2026"
        self.cfg = ManualConfig(
            app_env="development",
            app_timezone="Asia/Kolkata",
            sqlite_db_path=self.db_path,
            dashboard_secret_key="manual-stage3-secret-key-at-least-32-chars",
            dashboard_admin_user="owner",
            dashboard_admin_password_hash=generate_password_hash(self.owner_pw),
        )
        self.app = create_manual_app(self.cfg, db=self.db, force_secure_cookies=False)
        self.client = self.app.test_client()

    def tearDown(self) -> None:
        self._tmp.cleanup()

    def _login(self) -> str:
        login_html = self.client.get("/login").get_data(as_text=True)
        login_csrf = _extract_hidden_value(login_html, "login_csrf")
        self.assertTrue(login_csrf)
        resp = self.client.post(
            "/login",
            data={"username": "owner", "password": self.owner_pw, "login_csrf": login_csrf},
            follow_redirects=False,
        )
        self.assertEqual(resp.status_code, 302)
        dash_html = self.client.get("/").get_data(as_text=True)
        csrf_token = _extract_hidden_value(dash_html, "csrf_token")
        self.assertTrue(csrf_token)
        return csrf_token

    def test_unauthenticated_and_invalid_csrf_rejected(self) -> None:
        for path in ("/", "/drafts/new", "/calendar", "/history"):
            r = self.client.get(path, follow_redirects=False)
            self.assertEqual(r.status_code, 302)
            self.assertIn("/login", r.location)

        r_json = self.client.get("/drafts/1/approved-copy", headers={"Accept": "application/json"})
        self.assertEqual(r_json.status_code, 401)

        csrf_token = self._login()
        self.assertTrue(csrf_token)
        bad_post = self.client.post(
            "/drafts/new",
            data={"title": "x", "content_text": "Hello", "csrf_token": "invalid-csrf"},
        )
        self.assertEqual(bad_post.status_code, 403)

    def test_homepage_real_db_counts_and_static_js_csp(self) -> None:
        csrf_token = self._login()

        home = self.client.get("/")
        self.assertEqual(home.status_code, 200)
        html = home.get_data(as_text=True)
        self.assertIn("Manual Publishing Studio", html)
        self.assertIn("Upcoming Scheduled Posts (Asia/Kolkata)", html)
        self.assertIn("/static/manual_studio.js", html)
        self.assertIn("Total Drafts", html)
        self.assertIn("Awaiting Approval", html)
        self.assertIn("Rejected", html)
        self.assertIn("Missed / Failed", html)
        # No automated-only routes linked
        self.assertNotIn("/connection", html)
        self.assertNotIn("/ambiguous", html)
        # Mobile viewport meta & responsive rules present
        self.assertIn('name="viewport"', html)
        self.assertIn("@media (max-width: 780px)", html)

        js_resp = self.client.get("/static/manual_studio.js")
        self.assertEqual(js_resp.status_code, 200)
        js_body = js_resp.get_data(as_text=True)
        js_resp.close()
        self.assertIn("navigator.clipboard.writeText", js_body)
        self.assertIn('execCommand("copy")', js_body)

        # Create empty draft fails cleanly at 400
        empty_resp = self.client.post(
            "/drafts/new",
            data={"title": "Empty", "content_text": "   ", "csrf_token": csrf_token},
        )
        self.assertEqual(empty_resp.status_code, 400)

    def test_end_to_end_new_draft_copy_integrity_calendar_and_confirmation_ui(self) -> None:
        csrf_token = self._login()

        # 1. Create raw draft via /drafts/new
        raw_text = "Line 1: Real shipping note.\n\nLine 2: Exact spacing preserved.  "
        create_resp = self.client.post(
            "/drafts/new",
            data={
                "title": "Postgres Pool Tuning",
                "topic": "Databases",
                "target_audience": "Backend engineers",
                "content_text": raw_text,
                "hook_text": "Real production pool tuning",
                "cta_text": "What worked for your team?",
                "workflow_action": "raw",
                "csrf_token": csrf_token,
            },
            follow_redirects=False,
        )
        self.assertEqual(create_resp.status_code, 302)
        draft_url = create_resp.location
        draft_id = int(draft_url.rstrip("/").split("/")[-1])

        # Copy box MUST NOT be shown while GENERATED
        detail_gen = self.client.get(draft_url).get_data(as_text=True)
        self.assertNotIn("approved-copy-text", detail_gen)
        self.assertIn("Step 2: Record Humanized Version", detail_gen)
        self.assertEqual(self.client.get(f"/drafts/{draft_id}/approved-copy").status_code, 400)

        # 2. Humanize via UI route
        exact_text = "Line 1: Humanized shipping note.\n\nLine 2: Preserved verbatim."
        hum_resp = self.client.post(
            f"/drafts/{draft_id}/humanize",
            data={"content_text": exact_text, "csrf_token": csrf_token},
            follow_redirects=True,
        )
        self.assertEqual(hum_resp.status_code, 200)
        self.assertIn("Step 3: Run Local Readability", hum_resp.get_data(as_text=True))
        self.assertNotIn("approved-copy-text", hum_resp.get_data(as_text=True))

        # 3. Quality check -> moves to PENDING_APPROVAL
        qc_resp = self.client.post(
            f"/drafts/{draft_id}/quality-check",
            data={"csrf_token": csrf_token},
            follow_redirects=True,
        )
        self.assertEqual(qc_resp.status_code, 200)
        qc_html = qc_resp.get_data(as_text=True)
        self.assertIn("PENDING_APPROVAL", qc_html)
        self.assertNotIn("approved-copy-text", qc_html)

        # 4. Approve via UI route -> copy panel & /approved-copy become available
        app_resp = self.client.post(
            f"/drafts/{draft_id}/approve",
            data={"decision_note": "Checked manually", "csrf_token": csrf_token},
            follow_redirects=True,
        )
        self.assertEqual(app_resp.status_code, 200)
        app_html = app_resp.get_data(as_text=True)
        self.assertIn("approved-copy-text", app_html)
        self.assertIn("Manual Publishing Reminder:", app_html)
        self.assertIn("Schedule Manual Publishing Reminder (Asia/Kolkata)", app_html)

        copy_json = self.client.get(f"/drafts/{draft_id}/approved-copy").get_json()
        self.assertTrue(copy_json["ok"])
        self.assertEqual(copy_json["content_text"], exact_text)

        # 5. Editing after approval invalidates approval & hides copy box
        edit_resp = self.client.post(
            f"/drafts/{draft_id}/edit",
            data={"content_text": exact_text + "\nUpdated line 3.", "csrf_token": csrf_token},
            follow_redirects=True,
        )
        self.assertEqual(edit_resp.status_code, 200)
        self.assertNotIn("approved-copy-text", edit_resp.get_data(as_text=True))
        self.assertEqual(self.client.get(f"/drafts/{draft_id}/approved-copy").status_code, 400)

        # Re-approve updated draft
        self.client.post(
            f"/drafts/{draft_id}/approve",
            data={"decision_note": "Approved edited v4", "csrf_token": csrf_token},
            follow_redirects=True,
        )
        updated_copy = self.client.get(f"/drafts/{draft_id}/approved-copy").get_json()
        self.assertEqual(updated_copy["content_text"], exact_text + "\nUpdated line 3.")

        # 6. Schedule using separate HTML date & time inputs
        future_date = (datetime.now(timezone.utc) + timedelta(days=5)).date()
        sched_resp = self.client.post(
            f"/drafts/{draft_id}/schedule",
            data={
                "scheduled_date": future_date.isoformat(),
                "scheduled_time": "14:45",
                "scheduled_timezone": "Asia/Kolkata",
                "csrf_token": csrf_token,
            },
            follow_redirects=True,
        )
        self.assertEqual(sched_resp.status_code, 200)
        sched_html = sched_resp.get_data(as_text=True)
        self.assertIn("Manual Schedule Slot", sched_html)
        self.assertIn("14:45", sched_html)

        # Reject invalid/past date in schedule form
        past_resp = self.client.post(
            f"/drafts/{draft_id}/schedule",
            data={
                "scheduled_date": "2020-01-01",
                "scheduled_time": "09:00",
                "csrf_token": csrf_token,
            },
        )
        self.assertEqual(past_resp.status_code, 400)

        # 7. Calendar displays scheduled item in month, week & agenda views
        for cal_url in (
            f"/calendar?view=month&year={future_date.year}&month={future_date.month}",
            f"/calendar?view=week&date={future_date.isoformat()}",
            f"/calendar?view=agenda&year={future_date.year}&month={future_date.month}",
        ):
            cal_resp = self.client.get(cal_url)
            self.assertEqual(cal_resp.status_code, 200)
            cal_html = cal_resp.get_data(as_text=True)
            self.assertIn("Postgres Pool Tuning", cal_html)
            self.assertIn("14:45", cal_html)

        # 8. Confirm manual publication from UI POST
        post_url = "https://www.linkedin.com/posts/aarya_manual-stage3-1"
        conf_resp = self.client.post(
            f"/drafts/{draft_id}/confirm-published",
            data={
                "confirm_published": "yes",
                "manual_post_url": post_url,
                "note": "Confirmed via dashboard UI",
                "csrf_token": csrf_token,
            },
            follow_redirects=True,
        )
        self.assertEqual(conf_resp.status_code, 200)
        conf_html = conf_resp.get_data(as_text=True)
        self.assertIn("PUBLISHED", conf_html)
        self.assertIn(post_url, conf_html)

        # History & Audit displays manual outcome + URL (and zero URN)
        hist_html = self.client.get("/history").get_data(as_text=True)
        self.assertIn("Manual Publishing Outcomes (Asia/Kolkata)", hist_html)
        self.assertIn(post_url, hist_html)
        self.assertIn("MANUAL_CONFIRMED", hist_html)

        with self.db.read() as conn:
            att = conn.execute("SELECT * FROM publish_attempts ORDER BY id DESC LIMIT 1").fetchone()
        self.assertIsNone(att["error_message"])
        self.assertIsNone(att["linkedin_post_urn"])

    def test_overdue_post_stays_queued_on_calendar_and_rejection_or_missed_work(self) -> None:
        csrf_token = self._login()

        # Draft A via /drafts/new humanize_audit option -> PENDING_APPROVAL directly
        r_a = self.client.post(
            "/drafts/new",
            data={
                "title": "Overdue Reminder Post",
                "content_text": "Clean engineering reflection with exact facts.",
                "workflow_action": "humanize_audit",
                "csrf_token": csrf_token,
            },
            follow_redirects=False,
        )
        self.assertEqual(r_a.status_code, 302)
        draft_a_id = int(r_a.location.rstrip("/").split("/")[-1])
        self.client.post(
            f"/drafts/{draft_a_id}/approve",
            data={"csrf_token": csrf_token},
            follow_redirects=True,
        )
        # Schedule in the past relative to UTC now using mocked historical clock on service, then open calendar at current time
        sched_res = self.service.schedule_draft(
            draft_id=draft_a_id,
            scheduled_for_local="2026-12-10T10:00:00",
            actor="owner",
            now=datetime(2026, 12, 1, 0, 0, tzinfo=timezone.utc),
        )
        cal_html = self.client.get("/calendar?year=2026&month=12").get_data(as_text=True)
        self.assertIn("Overdue — Awaiting Manual Confirmation", cal_html)

        # Mark missed via UI POST
        missed_resp = self.client.post(
            f"/drafts/{draft_a_id}/record-missed",
            data={
                "queue_id": str(sched_res["queue_id"]),
                "missed": "yes",
                "reason": "Skipped morning window deliberately",
                "csrf_token": csrf_token,
            },
            follow_redirects=True,
        )
        self.assertEqual(missed_resp.status_code, 200)
        self.assertIn("FAILED", missed_resp.get_data(as_text=True))
        self.assertIn("MANUAL_MISSED", self.client.get("/history").get_data(as_text=True))

        # Draft B rejected via UI
        r_b = self.client.post(
            "/drafts/new",
            data={
                "title": "Rejected Draft",
                "content_text": "Another candidate draft.",
                "workflow_action": "humanize_audit",
                "csrf_token": csrf_token,
            },
            follow_redirects=False,
        )
        draft_b_id = int(r_b.location.rstrip("/").split("/")[-1])
        rej_resp = self.client.post(
            f"/drafts/{draft_b_id}/reject",
            data={"decision_note": "Off-topic", "csrf_token": csrf_token},
            follow_redirects=True,
        )
        self.assertEqual(rej_resp.status_code, 200)
        self.assertIn("REJECTED", rej_resp.get_data(as_text=True))

        home_html = self.client.get("/?bucket=rejected").get_data(as_text=True)
        self.assertIn("Rejected Draft", home_html)

    def test_manual_wsgi_runtime_startup_and_strict_isolation(self) -> None:
        env_path = self.root / ".env.manual"
        manual_db = self.root / "data" / "manual_runtime.db"
        env_path.write_text(
            "\n".join(
                [
                    "APP_ENV=development",
                    "APP_TIMEZONE=Asia/Kolkata",
                    f"SQLITE_DB_PATH={manual_db.as_posix()}",
                    "DASHBOARD_SECRET_KEY=manual-wsgi-runtime-secret-key-at-least-32-chars",
                    "DASHBOARD_ADMIN_USER=owner",
                    f"DASHBOARD_ADMIN_PASSWORD_HASH={self.cfg.dashboard_admin_password_hash}",
                ]
            )
            + "\n",
            encoding="utf-8",
        )

        before_threads = {t.name for t in threading.enumerate()}
        with patch("requests.Session.post", side_effect=AssertionError("No outbound HTTP allowed")), patch(
            "requests.Session.get", side_effect=AssertionError("No outbound HTTP allowed")
        ):
            wsgi_app = create_manual_wsgi_app(env_file=env_path, environ={})
            client = wsgi_app.test_client()
            health = client.get("/healthz")
            self.assertEqual(health.status_code, 200)
            self.assertEqual(health.get_json(), {"status": "ok"})

            login_html = client.get("/login").get_data(as_text=True)
            login_csrf = _extract_hidden_value(login_html, "login_csrf")
            login_res = client.post(
                "/login",
                data={"username": "owner", "password": self.owner_pw, "login_csrf": login_csrf},
                follow_redirects=True,
            )
            self.assertEqual(login_res.status_code, 200)
            self.assertIn("Manual Publishing Studio", login_res.get_data(as_text=True))
            self.assertEqual(client.get("/calendar").status_code, 200)
            self.assertEqual(client.get("/drafts/new").status_code, 200)

        after_threads = {t.name for t in threading.enumerate()}
        self.assertFalse(any("scheduler" in t.lower() for t in (after_threads - before_threads)))
        deps = wsgi_app.extensions["dashboard_deps"]
        self.assertTrue(deps["manual_mode"])
        self.assertNotIn("oauth_client", deps)
        self.assertNotIn("token_manager", deps)
        self.assertNotIn("posts_client", deps)
        self.assertNotIn("scheduler", deps)
