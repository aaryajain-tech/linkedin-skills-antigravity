"""Stage 6 offline operational CLI, WSGI, session-restart, and E2E mocked tests."""
from __future__ import annotations

from datetime import datetime, timezone
from http.cookies import SimpleCookie
from pathlib import Path
import re
import tempfile
import threading
import unittest
from urllib.parse import parse_qs, urlparse

from werkzeug.security import generate_password_hash

from app.config import ConfigError
from app.crypto import CryptoError, generate_encryption_key
from app.dashboard import create_app
from app.dashboard.security import SESSION_COOKIE_NAME
from app.db import Database
from app.lifecycle import PostLifecycleService
from app.oauth import INTROSPECT_URL, LinkedInOAuthClient, TOKEN_URL, USERINFO_URL
from app.publisher import LinkedInPostsClient, POSTS_API_URL
from app.scheduler import PublishScheduler
from app.scheduler_cli import (
    build_scheduler_dependencies,
    main as cli_main,
    run_scheduler_loop,
)
from app.token_manager import TokenManager
from app.wsgi import create_wsgi_app

_CSRF_RE = re.compile(r'name="(?:csrf_token|login_csrf)"\s+value="([^"]+)"')


class _FakeHttpResponse:
    def __init__(self, status_code: int, *, headers: dict[str, str] | None = None, payload: object = None):
        self.status_code = status_code
        self.headers = headers or {}
        self._payload = payload

    def json(self) -> object:
        return self._payload


class _E2EMockHttpSession:
    def __init__(self, post_outcomes: list[_FakeHttpResponse]):
        self.post_outcomes = list(post_outcomes)
        self.published_calls: list[dict[str, object]] = []

    def post(self, url: str, data=None, json=None, headers=None, timeout=None) -> _FakeHttpResponse:
        if url == TOKEN_URL:
            return _FakeHttpResponse(
                200,
                payload={
                    "access_token": "mock-e2e-access-token",
                    "expires_in": 5184000,
                    "scope": "openid profile w_member_social",
                },
            )
        if url == INTROSPECT_URL:
            return _FakeHttpResponse(
                200,
                payload={"active": True, "scope": "openid profile w_member_social"},
            )
        if url == POSTS_API_URL:
            self.published_calls.append({"url": url, "json": dict(json or {}), "headers": dict(headers or {})})
            return self.post_outcomes.pop(0)
        raise AssertionError(f"Unexpected POST URL: {url}")

    def get(self, url: str, headers=None, timeout=None) -> _FakeHttpResponse:
        if url == USERINFO_URL:
            return _FakeHttpResponse(200, payload={"sub": "e2e_member", "name": "Aarya E2E"})
        raise AssertionError(f"Unexpected GET URL: {url}")


def _extract_csrf(html: str) -> str:
    m = _CSRF_RE.search(html)
    if not m:
        raise AssertionError("Missing CSRF hidden field")
    return m.group(1)


def _write_env_file(path: Path, db_path: Path, enc_key: str, pw_hash: str) -> None:
    lines = [
        "APP_ENV=development",
        "APP_TIMEZONE=Asia/Kolkata",
        f"SQLITE_DB_PATH={db_path}",
        "LINKEDIN_CLIENT_ID=e2e-client-id",
        "LINKEDIN_CLIENT_SECRET=e2e-client-secret-value",
        "LINKEDIN_REDIRECT_URI=https://tunnel.example.com/auth/linkedin/callback",
        "LINKEDIN_SCOPES=openid profile w_member_social",
        "LINKEDIN_API_VERSION=202611",
        f"TOKEN_ENCRYPTION_KEY={enc_key}",
        "DASHBOARD_SECRET_KEY=e2e-dashboard-hmac-secret",
        "DASHBOARD_ADMIN_USER=aarya",
        f"DASHBOARD_ADMIN_PASSWORD_HASH={pw_hash}",
    ]
    path.write_text("\n".join(lines) + "\n", encoding="utf-8")


class TestStage6OperationalAndE2E(unittest.TestCase):
    def setUp(self) -> None:
        self._tmpdir = tempfile.TemporaryDirectory()
        self.root = Path(self._tmpdir.name)
        self.db_path = self.root / "e2e.db"
        self.env_file = self.root / ".env.backend"
        self.enc_key = generate_encryption_key()
        self.password = "OwnerStage6!2026"
        self.pw_hash = generate_password_hash(self.password)
        _write_env_file(self.env_file, self.db_path, self.enc_key, self.pw_hash)

    def tearDown(self) -> None:
        self._tmpdir.cleanup()

    def test_cli_check_config_once_loop_and_invalid_config(self) -> None:
        # 1. Missing config fails cleanly with exit code 2
        missing_rc = cli_main(["--check-config", "--env-file", str(self.root / "missing.env")], environ={})
        self.assertEqual(missing_rc, 2)

        # 2. Malformed encryption key fails cleanly with exit code 2
        bad_env = self.root / ".env.badkey"
        _write_env_file(bad_env, self.db_path, "not-a-32-byte-key", self.pw_hash)
        bad_rc = cli_main(["--check-config", "--env-file", str(bad_env)], environ={})
        self.assertEqual(bad_rc, 2)

        # 3. Valid --check-config & --once succeed cleanly without HTTP calls
        self.assertEqual(cli_main(["--check-config", "--env-file", str(self.env_file)], environ={}), 0)
        self.assertEqual(cli_main(["--once", "--env-file", str(self.env_file)], environ={}), 0)

        # 4. Graceful loop shutdown via stop_event
        from app.scheduler_cli import validate_runtime_environment

        cfg = validate_runtime_environment(env_file=self.env_file, environ={})
        _, sched = build_scheduler_dependencies(cfg)
        stopper = threading.Event()
        ticks = run_scheduler_loop(sched, poll_seconds=1, stop_event=stopper, max_ticks=2)
        self.assertEqual(ticks, 2)
        stopper.set()
        self.assertEqual(run_scheduler_loop(sched, poll_seconds=1, stop_event=stopper), 0)

    def test_wsgi_startup_validation_and_no_scheduler_threads(self) -> None:
        # Invalid config fails upfront
        with self.assertRaises(ConfigError):
            create_wsgi_app(env_file=self.root / "missing.env", environ={})

        bad_env = self.root / ".env.badwsgi"
        _write_env_file(bad_env, self.db_path, "short", self.pw_hash)
        with self.assertRaises(CryptoError):
            create_wsgi_app(env_file=bad_env, environ={})

        before_threads = {t.name for t in threading.enumerate()}
        wsgi_app = create_wsgi_app(env_file=self.env_file, environ={})
        after_threads = {t.name for t in threading.enumerate()}
        new_threads = after_threads - before_threads
        self.assertFalse(any("scheduler" in name.lower() for name in new_threads))

        client = wsgi_app.test_client()
        self.assertEqual(client.get("/healthz").status_code, 200)
        self.assertEqual(client.get("/login").status_code, 200)

    def test_server_session_persists_and_invalidates_across_restarts(self) -> None:
        # Process 1: owner logs in
        app1 = create_wsgi_app(env_file=self.env_file, environ={})
        c1 = app1.test_client()
        l_csrf = _extract_csrf(c1.get("/login").get_data(as_text=True))
        resp = c1.post("/login", data={"username": "aarya", "password": self.password, "login_csrf": l_csrf})
        self.assertEqual(resp.status_code, 302)
        cookie = SimpleCookie()
        cookie.load(resp.headers["Set-Cookie"])
        sid = cookie[SESSION_COOKIE_NAME].value

        # Process 2 (fresh Flask app sharing SQLite): existing session remains valid!
        app2 = create_wsgi_app(env_file=self.env_file, environ={})
        c2 = app2.test_client()
        c2.set_cookie(SESSION_COOKIE_NAME, sid)
        dash2 = c2.get("/")
        self.assertEqual(dash2.status_code, 200)
        csrf2 = _extract_csrf(dash2.get_data(as_text=True))

        # Logout on Process 2 invalidates session persistently
        c2.post("/logout", data={"csrf_token": csrf2})

        # Process 3 (fresh Flask app): replaying logged-out sid must fail
        app3 = create_wsgi_app(env_file=self.env_file, environ={})
        c3 = app3.test_client()
        c3.set_cookie(SESSION_COOKIE_NAME, sid)
        self.assertEqual(c3.get("/").status_code, 302)

    def test_end_to_end_mocked_workflow_and_ambiguous_reconciliation(self) -> None:
        from app.scheduler_cli import validate_runtime_environment

        cfg = validate_runtime_environment(env_file=self.env_file, environ={})
        db = Database(cfg.sqlite_db_path)
        db.initialize()
        lifecycle = PostLifecycleService(db)
        mock_http = _E2EMockHttpSession(
            post_outcomes=[
                # Draft 1 succeeds on first publish call
                _FakeHttpResponse(201, headers={"x-restli-id": "urn:li:share:e2e-post-1"}),
                # Draft 2 receives HTTP 503 -> must halt as AMBIGUOUS_TIMEOUT and never retry
                _FakeHttpResponse(503, payload={"message": "Upstream error"}),
            ]
        )
        oauth = LinkedInOAuthClient(cfg, db, http_session=mock_http)  # type: ignore[arg-type]
        tok_mgr = TokenManager(cfg, db, oauth_client=oauth)
        posts_client = LinkedInPostsClient(cfg, http_session=mock_http)  # type: ignore[arg-type]
        sched = PublishScheduler(
            config=cfg, db=db, token_manager=tok_mgr, posts_client=posts_client, lifecycle=lifecycle
        )
        app = create_app(
            cfg,
            db=db,
            oauth_client=oauth,
            token_manager=tok_mgr,
            posts_client=posts_client,
            scheduler=sched,
        )
        web = app.test_client()

        # 1. Owner authenticates
        l_csrf = _extract_csrf(web.get("/login").get_data(as_text=True))
        web.post("/login", data={"username": "aarya", "password": self.password, "login_csrf": l_csrf})
        csrf = _extract_csrf(web.get("/").get_data(as_text=True))

        # 2. Mocked OAuth connect & callback
        oauth_redir = web.post("/linkedin/connect", data={"csrf_token": csrf}, follow_redirects=False)
        state = parse_qs(urlparse(oauth_redir.headers["Location"]).query)["state"][0]
        web.get(f"/auth/linkedin/callback?code=e2e-code&state={state}")

        # 3. AI skills produce Draft 1 (GENERATED -> HUMANIZED -> QUALITY_CHECKED -> PENDING_APPROVAL)
        d1 = lifecycle.create_draft(title="E2E Success Post", content_text="AI draft")["draft_id"]
        lifecycle.record_humanized(draft_id=d1, content_text="Original humanized draft 1")
        lifecycle.record_quality_checked(draft_id=d1, audit_report={"passed": True, "score": 9})

        # Owner edits, approves, and schedules Draft 1 via authenticated dashboard
        web.post(f"/drafts/{d1}/edit", data={"csrf_token": csrf, "content_text": "Final owner-edited post #1"})
        web.post(f"/drafts/{d1}/approve", data={"csrf_token": csrf, "decision_note": "Approved E2E"})
        web.post(f"/drafts/{d1}/schedule", data={"csrf_token": csrf, "scheduled_for_local": "2026-12-14T10:00"})

        # Scheduler runs at 04:35 UTC (10:05 IST) -> publishes Draft 1 once
        run_time = datetime(2026, 12, 14, 4, 35, 0, tzinfo=timezone.utc)
        summary1 = sched.run_pending(now=run_time)
        self.assertEqual(len(summary1["processed"]), 1)
        self.assertEqual(summary1["processed"][0]["status"], "PUBLISHED")
        self.assertEqual(mock_http.published_calls[0]["json"]["commentary"], "Final owner-edited post #1")

        # 4. Draft 2 gets HTTP 503 -> AMBIGUOUS_TIMEOUT -> owner reconciles via dashboard
        d2 = lifecycle.create_draft(title="E2E 503 Post", content_text="AI draft 2")["draft_id"]
        lifecycle.record_humanized(draft_id=d2, content_text="Post hitting 503")
        lifecycle.record_quality_checked(draft_id=d2, audit_report={"passed": True, "score": 9})
        web.post(f"/drafts/{d2}/approve", data={"csrf_token": csrf})
        web.post(f"/drafts/{d2}/schedule", data={"csrf_token": csrf, "scheduled_for_local": "2026-12-14T10:00"})

        summary2 = sched.run_pending(now=run_time)
        self.assertEqual(summary2["processed"][0]["status"], "AMBIGUOUS_TIMEOUT")
        q2_id = summary2["processed"][0]["queue_id"]

        # Re-running scheduler never retries ambiguous job
        self.assertEqual(sched.run_pending(now=run_time)["processed"], [])
        self.assertEqual(len(mock_http.published_calls), 2)

        # Owner verifies on LinkedIn and reconciles cleanly
        rec_resp = web.post(
            f"/queue/{q2_id}/reconcile",
            data={
                "csrf_token": csrf,
                "confirm_reconcile": "yes",
                "outcome": "PUBLISHED",
                "linkedin_post_urn": "urn:li:share:e2e-post-2-recovered",
                "note": "Verified on LinkedIn after 503",
            },
            follow_redirects=False,
        )
        self.assertEqual(rec_resp.status_code, 302)

        with db.read() as conn:
            self.assertEqual(
                conn.execute("SELECT current_state FROM drafts WHERE id = ?", (d1,)).fetchone()["current_state"],
                "PUBLISHED",
            )
            self.assertEqual(
                conn.execute("SELECT current_state FROM drafts WHERE id = ?", (d2,)).fetchone()["current_state"],
                "PUBLISHED",
            )

    def test_save_draft_cli_to_dashboard_approve_and_publish(self) -> None:
        from app.scheduler_cli import validate_runtime_environment
        from scripts.save_draft import save_pending_draft

        cfg = validate_runtime_environment(env_file=self.env_file, environ={})
        saved = save_pending_draft(
            db_path=cfg.sqlite_db_path,
            title="Meetup Bridge Post",
            topic="Tech Meetup",
            content_text="Shared our P99 latency notes at last night's systems meetup.",
            hook_text="One benchmark rule caught everyone's eye at last night's meetup.",
            cta_text="How do you measure tail latency in production?",
            hashtags=["#Systems", "#Performance"],
        )
        draft_id = saved["draft_id"]

        db = Database(cfg.sqlite_db_path)
        db.initialize()
        mock_http = _E2EMockHttpSession(
            post_outcomes=[_FakeHttpResponse(201, headers={"x-restli-id": "urn:li:share:bridge-post-1"})]
        )
        oauth = LinkedInOAuthClient(cfg, db, http_session=mock_http)  # type: ignore[arg-type]
        tok_mgr = TokenManager(cfg, db, oauth_client=oauth)
        posts_client = LinkedInPostsClient(cfg, http_session=mock_http)  # type: ignore[arg-type]
        sched = PublishScheduler(config=cfg, db=db, token_manager=tok_mgr, posts_client=posts_client)
        app = create_app(
            cfg, db=db, oauth_client=oauth, token_manager=tok_mgr, posts_client=posts_client, scheduler=sched
        )
        web = app.test_client()

        l_csrf = _extract_csrf(web.get("/login").get_data(as_text=True))
        web.post("/login", data={"username": "aarya", "password": self.password, "login_csrf": l_csrf})
        csrf = _extract_csrf(web.get("/").get_data(as_text=True))

        # Mocked OAuth connect
        oauth_redir = web.post("/linkedin/connect", data={"csrf_token": csrf}, follow_redirects=False)
        state = parse_qs(urlparse(oauth_redir.headers["Location"]).query)["state"][0]
        web.get(f"/auth/linkedin/callback?code=bridge-code&state={state}")

        # Verify bridged draft renders in Pending Approval & Draft Detail
        pending_html = web.get("/?bucket=pending").get_data(as_text=True)
        self.assertIn("Meetup Bridge Post", pending_html)
        detail_html = web.get(f"/drafts/{draft_id}").get_data(as_text=True)
        self.assertIn(saved["content_hash"], detail_html)

        # Owner approves & schedules via dashboard, scheduler publishes cleanly
        app_resp = web.post(
            f"/drafts/{draft_id}/approve",
            data={"csrf_token": csrf, "expected_content_hash": saved["content_hash"]},
            follow_redirects=False,
        )
        self.assertEqual(app_resp.status_code, 302)
        sched_resp = web.post(
            f"/drafts/{draft_id}/schedule",
            data={"csrf_token": csrf, "scheduled_for_local": "2026-12-14T10:00"},
            follow_redirects=False,
        )
        self.assertEqual(sched_resp.status_code, 302)

        out = sched.run_pending(now=datetime(2026, 12, 14, 4, 35, 0, tzinfo=timezone.utc))
        self.assertEqual(out["processed"][0]["status"], "PUBLISHED")
        self.assertEqual(
            mock_http.published_calls[0]["json"]["commentary"],
            "Shared our P99 latency notes at last night's systems meetup.",
        )


if __name__ == "__main__":
    unittest.main()
