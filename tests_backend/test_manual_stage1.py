"""Offline tests for Manual Publishing Edition Stage 1 foundation."""
from __future__ import annotations

from http.cookies import SimpleCookie
from pathlib import Path
import re
import tempfile
import threading
import unittest
from unittest.mock import patch

from werkzeug.security import generate_password_hash

from app.config import (
    ConfigError,
    DEFAULT_DB_PATH,
    DEFAULT_MANUAL_DB_PATH,
    ManualConfig,
    load_config,
    load_manual_config,
)
from app.dashboard.security import SESSION_COOKIE_NAME
from app.db import Database
from app.lifecycle import PostLifecycleService
from app.manual_wsgi import create_manual_wsgi_app

_CSRF_RE = re.compile(r'name="(?:csrf_token|login_csrf)"\s+value="([^"]+)"')


def _extract_csrf(html: str) -> str:
    m = _CSRF_RE.search(html)
    if not m:
        raise AssertionError("Missing CSRF hidden field in response HTML")
    return m.group(1)


class TestManualEditionStage1(unittest.TestCase):
    def setUp(self) -> None:
        self._tmpdir = tempfile.TemporaryDirectory()
        self.root = Path(self._tmpdir.name)
        self.manual_db = self.root / "manual_studio.db"
        self.password = "ManualStudioOwner!2026"
        self.pw_hash = generate_password_hash(self.password)
        self.env_file = self.root / ".env.manual"
        self.env_file.write_text(
            "\n".join(
                [
                    "APP_ENV=development",
                    "APP_TIMEZONE=Asia/Kolkata",
                    f"SQLITE_DB_PATH={self.manual_db}",
                    "DASHBOARD_SECRET_KEY=manual-studio-session-hmac-secret",
                    "DASHBOARD_ADMIN_USER=aarya",
                    f"DASHBOARD_ADMIN_PASSWORD_HASH={self.pw_hash}",
                ]
            )
            + "\n",
            encoding="utf-8",
        )

    def tearDown(self) -> None:
        self._tmpdir.cleanup()

    def test_manual_config_loads_without_linkedin_credentials_and_separates_db(self) -> None:
        # Defaults use data/manual_studio.db and Asia/Kolkata with zero LinkedIn env vars.
        cfg = load_manual_config(
            env_file=None,
            environ={
                "DASHBOARD_SECRET_KEY": "manual-hmac-key-only",
                "DASHBOARD_ADMIN_USER": "aarya",
                "DASHBOARD_ADMIN_PASSWORD_HASH": self.pw_hash,
            },
            require_secrets=True,
        )
        self.assertIsInstance(cfg, ManualConfig)
        self.assertEqual(cfg.app_timezone, "Asia/Kolkata")
        self.assertEqual(cfg.sqlite_db_path, DEFAULT_MANUAL_DB_PATH)
        self.assertEqual(DEFAULT_MANUAL_DB_PATH.name, "manual_studio.db")
        self.assertNotEqual(DEFAULT_MANUAL_DB_PATH, DEFAULT_DB_PATH)

        rendered = repr(cfg)
        summary = repr(cfg.redacted_summary())
        self.assertNotIn("manual-hmac-key-only", rendered)
        self.assertNotIn(self.pw_hash, rendered)
        self.assertNotIn("manual-hmac-key-only", summary)
        self.assertNotIn(self.pw_hash, summary)

    def test_manual_config_rejects_missing_dashboard_settings(self) -> None:
        with self.assertRaises(ConfigError) as missing_ctx:
            load_manual_config(env_file=None, environ={}, require_secrets=True)
        self.assertIn("DASHBOARD_SECRET_KEY", str(missing_ctx.exception))
        self.assertIn("DASHBOARD_ADMIN_PASSWORD_HASH", str(missing_ctx.exception))

        with self.assertRaises(ConfigError):
            load_manual_config(
                env_file=None,
                environ={
                    "DASHBOARD_SECRET_KEY": "k",
                    "DASHBOARD_ADMIN_USER": "ai_agent",
                    "DASHBOARD_ADMIN_PASSWORD_HASH": self.pw_hash,
                },
                require_secrets=True,
            )

        with self.assertRaises(ConfigError):
            load_manual_config(
                env_file=None,
                environ={
                    "APP_TIMEZONE": "Invalid/Mars",
                    "DASHBOARD_SECRET_KEY": "k",
                    "DASHBOARD_ADMIN_USER": "aarya",
                    "DASHBOARD_ADMIN_PASSWORD_HASH": self.pw_hash,
                },
                require_secrets=True,
            )

    def test_automated_config_requirements_remain_unchanged(self) -> None:
        with self.assertRaises(ConfigError):
            load_config(
                env_file=None,
                environ={
                    "DASHBOARD_SECRET_KEY": "manual-only",
                    "DASHBOARD_ADMIN_USER": "aarya",
                    "DASHBOARD_ADMIN_PASSWORD_HASH": self.pw_hash,
                },
                require_secrets=True,
            )

    def test_manual_wsgi_starts_without_oauth_token_publisher_or_scheduler(self) -> None:
        before_threads = {t.name for t in threading.enumerate()}
        with patch("requests.Session.post", side_effect=AssertionError("No outbound HTTP allowed")), patch(
            "requests.Session.get", side_effect=AssertionError("No outbound HTTP allowed")
        ):
            app = create_manual_wsgi_app(env_file=self.env_file, environ={})
        after_threads = {t.name for t in threading.enumerate()}
        self.assertFalse(any("scheduler" in name.lower() for name in (after_threads - before_threads)))

        deps = app.extensions["dashboard_deps"]
        self.assertTrue(deps["manual_mode"])
        self.assertNotIn("oauth_client", deps)
        self.assertNotIn("token_manager", deps)
        self.assertNotIn("posts_client", deps)
        self.assertNotIn("scheduler", deps)

        # Manual DB uses exact existing 7-table schema without altering it
        db = deps["db"]
        self.assertEqual(db.db_path, self.manual_db)
        self.assertEqual(
            db.get_table_names(),
            [
                "approvals",
                "audit_log",
                "content_versions",
                "drafts",
                "oauth_connections",
                "publish_attempts",
                "publish_queue",
            ],
        )

    def test_manual_dashboard_preserves_auth_csrf_headers_and_hides_automated_routes(self) -> None:
        app = create_manual_wsgi_app(env_file=self.env_file, environ={}, force_secure_cookies=True)
        client = app.test_client()

        # Public liveness ok; unauthorized pages redirect to login
        hz = client.get("/healthz", base_url="https://manual.local")
        self.assertEqual(hz.status_code, 200)
        self.assertEqual(hz.get_json(), {"status": "ok"})
        self.assertEqual(client.get("/", base_url="https://manual.local").status_code, 302)

        # Login with secure cookie flags & security headers
        l_csrf = _extract_csrf(client.get("/login", base_url="https://manual.local").get_data(as_text=True))
        login_resp = client.post(
            "/login",
            data={"username": "aarya", "password": self.password, "login_csrf": l_csrf},
            base_url="https://manual.local",
        )
        self.assertEqual(login_resp.status_code, 302)
        cookie_hdr = login_resp.headers.get("Set-Cookie", "")
        self.assertIn("HttpOnly", cookie_hdr)
        self.assertIn("SameSite=Lax", cookie_hdr)
        self.assertIn("Secure", cookie_hdr)

        dash_resp = client.get("/", base_url="https://manual.local")
        self.assertEqual(dash_resp.status_code, 200)
        self.assertEqual(dash_resp.headers.get("X-Frame-Options"), "DENY")
        self.assertEqual(dash_resp.headers.get("X-Content-Type-Options"), "nosniff")
        dash_html = dash_resp.get_data(as_text=True)
        self.assertIn("Manual Studio", dash_html)
        self.assertNotIn("LinkedIn Connection", dash_html)
        self.assertNotIn("/ambiguous", dash_html)
        csrf = _extract_csrf(dash_html)

        # Automated OAuth / scheduler routes are unavailable in Manual Studio
        for disabled_get in ("/connection", "/ambiguous", "/auth/linkedin/callback"):
            self.assertEqual(
                client.get(disabled_get, base_url="https://manual.local").status_code,
                404,
            )

        # Create draft via shared PostLifecycleService and test core edit/approve/CSRF
        db: Database = app.extensions["dashboard_deps"]["db"]
        svc = PostLifecycleService(db)
        created = svc.create_draft(title="Manual Stage 1", content_text="Initial draft")
        did = created["draft_id"]
        svc.record_humanized(draft_id=did, content_text="Humanized draft ready for review.")
        checked = svc.record_quality_checked(draft_id=did, audit_report={"passed": True})

        # Missing CSRF blocked
        self.assertEqual(
            client.post(f"/drafts/{did}/approve", data={}, base_url="https://manual.local").status_code,
            403,
        )

        # Valid CSRF approves with session-derived owner identity
        app_resp = client.post(
            f"/drafts/{did}/approve",
            data={"csrf_token": csrf, "expected_content_hash": checked["content_hash"]},
            base_url="https://manual.local",
        )
        self.assertEqual(app_resp.status_code, 302)
        detail_html = client.get(f"/drafts/{did}", base_url="https://manual.local").get_data(as_text=True)
        self.assertIn("APPROVED", detail_html)

        # Logout invalidates server-side session
        parsed_cookie = SimpleCookie()
        parsed_cookie.load(cookie_hdr)
        sid = parsed_cookie[SESSION_COOKIE_NAME].value
        client.post("/logout", data={"csrf_token": csrf}, base_url="https://manual.local")
        replay = app.test_client()
        replay.set_cookie(SESSION_COOKIE_NAME, sid, domain="manual.local")
        self.assertEqual(replay.get("/", base_url="https://manual.local").status_code, 302)


if __name__ == "__main__":
    unittest.main()
