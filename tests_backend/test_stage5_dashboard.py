"""Offline Flask dashboard security, workflow, and UI tests (Phase 2 Stage 5)."""
from __future__ import annotations

from datetime import datetime, timezone
from http.cookies import SimpleCookie
from pathlib import Path
import re
import tempfile
import unittest
from urllib.parse import parse_qs, urlparse

from werkzeug.security import generate_password_hash

from app.config import BackendConfig, load_config
from app.crypto import generate_encryption_key
from app.dashboard import create_app
from app.dashboard.security import LoginThrottle, SESSION_COOKIE_NAME, ServerSessionManager
from app.db import Database
from app.lifecycle import PostLifecycleService
from app.oauth import INTROSPECT_URL, LinkedInOAuthClient, OAuthTokenBundle, TOKEN_URL, USERINFO_URL, VerifiedMemberIdentity
from app.token_manager import TokenManager

_CSRF_INPUT_RE = re.compile(r'name="(?:csrf_token|login_csrf)"\s+value="([^"]+)"')


class _FakeOAuthHttpResp:
    def __init__(self, status_code: int, payload: object):
        self.status_code = status_code
        self._payload = payload

    def json(self) -> object:
        return self._payload


class _MockOAuthSession:
    def __init__(self, routes: dict[tuple[str, str], _FakeOAuthHttpResp]):
        self.routes = routes

    def post(self, url: str, data=None, headers=None, timeout=None) -> _FakeOAuthHttpResp:
        return self.routes[("POST", url)]

    def get(self, url: str, headers=None, timeout=None) -> _FakeOAuthHttpResp:
        return self.routes[("GET", url)]


def _extract_csrf(html: str) -> str:
    m = _CSRF_INPUT_RE.search(html)
    if not m:
        raise AssertionError("Expected hidden CSRF input in rendered HTML")
    return m.group(1)


def _make_config(
    db_path: Path,
    enc_key: str,
    *,
    pw_hash: str,
    app_env: str = "development",
    admin_user: str = "aarya",
) -> BackendConfig:
    return load_config(
        env_file=None,
        environ={
            "APP_ENV": app_env,
            "APP_TIMEZONE": "Asia/Kolkata",
            "SQLITE_DB_PATH": str(db_path),
            "LINKEDIN_CLIENT_ID": "linkedin-client-id-stage5",
            "LINKEDIN_CLIENT_SECRET": "linkedin-client-secret-never-leak",
            "LINKEDIN_REDIRECT_URI": "https://tunnel.example.com/auth/linkedin/callback",
            "LINKEDIN_SCOPES": "openid profile w_member_social",
            "LINKEDIN_API_VERSION": "202611",
            "TOKEN_ENCRYPTION_KEY": enc_key,
            "DASHBOARD_SECRET_KEY": "dashboard-session-hmac-secret-stage5",
            "DASHBOARD_ADMIN_USER": admin_user,
            "DASHBOARD_ADMIN_PASSWORD_HASH": pw_hash,
        },
        require_secrets=True,
    )


class TestStage5Dashboard(unittest.TestCase):
    def setUp(self) -> None:
        self._tmpdir = tempfile.TemporaryDirectory()
        self.db_path = Path(self._tmpdir.name) / "stage5.db"
        self.enc_key = generate_encryption_key()
        self.password = "StrongOwnerPass!2026"
        self.pw_hash = generate_password_hash(self.password)
        self.config = _make_config(self.db_path, self.enc_key, pw_hash=self.pw_hash)
        self.db = Database(self.db_path)
        self.db.initialize()
        self.lifecycle = PostLifecycleService(self.db)
        self.oauth_session = _MockOAuthSession(
            {
                ("POST", TOKEN_URL): _FakeOAuthHttpResp(
                    200,
                    {
                        "access_token": "secret-access-token-stage5-xyz",
                        "expires_in": 3600,
                        "refresh_token": "secret-refresh-token-stage5-xyz",
                        "refresh_token_expires_in": 86400,
                        "scope": "openid profile w_member_social",
                    },
                ),
                ("POST", INTROSPECT_URL): _FakeOAuthHttpResp(
                    200,
                    {"active": True, "scope": "openid profile w_member_social"},
                ),
                ("GET", USERINFO_URL): _FakeOAuthHttpResp(
                    200,
                    {"sub": "aarya_sub", "name": "Aarya Owner"},
                ),
            }
        )
        self.oauth_client = LinkedInOAuthClient(
            self.config, self.db, http_session=self.oauth_session  # type: ignore[arg-type]
        )
        self.token_manager = TokenManager(self.config, self.db, oauth_client=self.oauth_client)
        self.app = create_app(
            self.config,
            db=self.db,
            oauth_client=self.oauth_client,
            token_manager=self.token_manager,
            login_throttle=LoginThrottle(max_failures=3, window_seconds=300, lockout_seconds=300),
        )
        self.client = self.app.test_client()

    def tearDown(self) -> None:
        self._tmpdir.cleanup()

    def _login(self, client=None) -> str:
        c = client or self.client
        page = c.get("/login")
        self.assertEqual(page.status_code, 200)
        login_csrf = _extract_csrf(page.get_data(as_text=True))
        resp = c.post(
            "/login",
            data={"username": "aarya", "password": self.password, "login_csrf": login_csrf},
            follow_redirects=False,
        )
        self.assertEqual(resp.status_code, 302)
        dash = c.get("/")
        self.assertEqual(dash.status_code, 200)
        return _extract_csrf(dash.get_data(as_text=True))

    def _create_pending_draft(self, title: str = "Stage 5 Post", body: str = "Humanized LinkedIn draft body.") -> int:
        d = self.lifecycle.create_draft(title=title, topic="Engineering", target_audience="Founders", content_text="AI first draft")
        did = d["draft_id"]
        self.lifecycle.record_humanized(draft_id=did, content_text=body, hook_text="Why tests matter")
        self.lifecycle.record_quality_checked(
            draft_id=did,
            audit_report={"passed": True, "score": 9},
            submit_for_approval=True,
        )
        return did

    def test_healthz_minimal_and_no_public_registration(self) -> None:
        hz = self.client.get("/healthz")
        self.assertEqual(hz.status_code, 200)
        self.assertEqual(hz.get_json(), {"status": "ok"})

        for reg_path in ("/register", "/signup", "/users"):
            self.assertEqual(self.client.get(reg_path).status_code, 404)

    def test_unauthenticated_routes_blocked(self) -> None:
        for path in ("/", "/drafts/1", "/ambiguous", "/history", "/connection", "/auth/linkedin/callback"):
            r = self.client.get(path, follow_redirects=False)
            self.assertEqual(r.status_code, 302)
            self.assertIn("/login", r.headers["Location"])

        for post_path in ("/drafts/1/approve", "/drafts/1/edit", "/queue/1/reconcile", "/linkedin/disconnect"):
            r = self.client.post(post_path, data={}, follow_redirects=False)
            self.assertEqual(r.status_code, 302)
            self.assertIn("/login", r.headers["Location"])

    def test_login_auth_throttling_session_rotation_and_logout_invalidation(self) -> None:
        # 1. Invalid login_csrf rejected
        r_no_csrf = self.client.post("/login", data={"username": "aarya", "password": self.password})
        self.assertEqual(r_no_csrf.status_code, 403)

        # 2. Failed attempts trigger HTTP 429 throttle that blocks even valid password during lockout
        for i in range(3):
            page = self.client.get("/login")
            tok = _extract_csrf(page.get_data(as_text=True))
            resp = self.client.post(
                "/login",
                data={"username": "aarya", "password": "wrong-password", "login_csrf": tok},
            )
            self.assertEqual(resp.status_code, 429 if i == 2 else 401)

        page_locked = self.client.get("/login")
        tok_locked = _extract_csrf(page_locked.get_data(as_text=True))
        blocked = self.client.post(
            "/login",
            data={"username": "aarya", "password": self.password, "login_csrf": tok_locked},
        )
        self.assertEqual(blocked.status_code, 429)
        self.assertIn("Retry-After", blocked.headers)

        # 3. Fresh app (reset throttle) tests session rotation & cookie flags & logout invalidation
        prod_cfg = _make_config(self.db_path, self.enc_key, pw_hash=self.pw_hash, app_env="production")
        prod_app = create_app(prod_cfg, db=self.db, login_throttle=LoginThrottle())
        pc = prod_app.test_client()
        login_page = pc.get("/login", base_url="https://dash.example.com")
        tok1 = _extract_csrf(login_page.get_data(as_text=True))
        login_resp = pc.post(
            "/login",
            data={"username": "aarya", "password": self.password, "login_csrf": tok1},
            base_url="https://dash.example.com",
        )
        self.assertEqual(login_resp.status_code, 302)
        cookie_hdr = login_resp.headers.get("Set-Cookie", "")
        self.assertIn("HttpOnly", cookie_hdr)
        self.assertIn("SameSite=Lax", cookie_hdr)
        self.assertIn("Secure", cookie_hdr)

        parsed_cookie = SimpleCookie()
        parsed_cookie.load(cookie_hdr)
        sid_1 = parsed_cookie[SESSION_COOKIE_NAME].value

        # Re-login while holding sid_1 must rotate session ID and invalidate sid_1
        tok2 = _extract_csrf(prod_app.test_client().get("/login", base_url="https://dash.example.com").get_data(as_text=True))
        login_resp2 = pc.post(
            "/login",
            data={"username": "aarya", "password": self.password, "login_csrf": tok2},
            base_url="https://dash.example.com",
        )
        parsed2 = SimpleCookie()
        parsed2.load(login_resp2.headers["Set-Cookie"])
        sid_2 = parsed2[SESSION_COOKIE_NAME].value
        self.assertNotEqual(sid_1, sid_2)

        # Old sid_1 must be rejected even if manually sent in Cookie header!
        replay_client = prod_app.test_client()
        replay_client.set_cookie(SESSION_COOKIE_NAME, sid_1, domain="dash.example.com")
        self.assertEqual(replay_client.get("/", base_url="https://dash.example.com").status_code, 302)

        # Logout with sid_2 invalidates sid_2 on server too
        dash_csrf = _extract_csrf(pc.get("/", base_url="https://dash.example.com").get_data(as_text=True))
        pc.post("/logout", data={"csrf_token": dash_csrf}, base_url="https://dash.example.com")
        replay_after_logout = prod_app.test_client()
        replay_after_logout.set_cookie(SESSION_COOKIE_NAME, sid_2, domain="dash.example.com")
        self.assertEqual(replay_after_logout.get("/", base_url="https://dash.example.com").status_code, 302)

    def test_csrf_enforced_on_all_state_changing_routes(self) -> None:
        self._login()
        did = self._create_pending_draft()
        protected_posts = [
            ("/logout", {}),
            (f"/drafts/{did}/edit", {"content_text": "hack"}),
            (f"/drafts/{did}/approve", {}),
            (f"/drafts/{did}/reject", {}),
            (f"/drafts/{did}/schedule", {"scheduled_for_local": "2026-12-14T10:00"}),
            ("/queue/1/cancel", {}),
            ("/queue/1/reschedule", {"scheduled_for_local": "2026-12-14T11:00"}),
            ("/queue/1/reconcile", {"confirm_reconcile": "yes", "outcome": "FAILED"}),
            ("/linkedin/connect", {}),
            ("/linkedin/disconnect", {}),
        ]
        for path, payload in protected_posts:
            with self.subTest(path=path):
                r_missing = self.client.post(path, data=payload)
                self.assertEqual(r_missing.status_code, 403)
                r_wrong = self.client.post(path, data={**payload, "csrf_token": "forged-csrf"})
                self.assertEqual(r_wrong.status_code, 403)

    def test_spoofed_actor_ignored_and_session_user_enforced(self) -> None:
        csrf = self._login()
        did = self._create_pending_draft()

        # Submit forged actor/decided_by/approved_by values
        resp = self.client.post(
            f"/drafts/{did}/approve",
            data={
                "csrf_token": csrf,
                "actor": "ai_agent",
                "decided_by": "spoofed_user",
                "approved_by": "llm",
                "decision_note": "Testing actor derivation",
            },
            follow_redirects=False,
        )
        self.assertEqual(resp.status_code, 302)

        with self.db.read() as conn:
            app_row = conn.execute("SELECT decided_by FROM approvals WHERE draft_id = ?", (did,)).fetchone()
            self.assertEqual(app_row["decided_by"], "aarya")
            spoof_log = conn.execute(
                "SELECT actor, details_json FROM audit_log WHERE event_type = 'security.spoofed_actor_ignored'"
            ).fetchone()
            self.assertIsNotNone(spoof_log)
            self.assertEqual(spoof_log["actor"], "aarya")

        # Also misconfigured AI admin username cannot authenticate
        ai_cfg = _make_config(self.db_path, self.enc_key, pw_hash=self.pw_hash, admin_user="ai_agent")
        ai_app = create_app(ai_cfg, db=self.db, login_throttle=LoginThrottle())
        ac = ai_app.test_client()
        lc = _extract_csrf(ac.get("/login").get_data(as_text=True))
        bad_login = ac.post("/login", data={"username": "ai_agent", "password": self.password, "login_csrf": lc})
        self.assertEqual(bad_login.status_code, 401)

    def test_edit_invalidation_version_diff_approve_schedule_and_cancel(self) -> None:
        csrf = self._login()
        did = self._create_pending_draft("Versioned Draft", "Line one\nLine two <script>alert(1)</script>")

        # Approve v2
        detail_html = self.client.get(f"/drafts/{did}").get_data(as_text=True)
        # Ensure HTML escaping on script tags
        self.assertNotIn("<script>alert(1)</script>", detail_html)
        self.assertIn("&lt;script&gt;alert(1)&lt;/script&gt;", detail_html)

        self.client.post(f"/drafts/{did}/approve", data={"csrf_token": csrf, "decision_note": "OK v2"})
        # Schedule in Asia/Kolkata
        sched_r = self.client.post(
            f"/drafts/{did}/schedule",
            data={"csrf_token": csrf, "scheduled_for_local": "2026-12-15T09:30"},
            follow_redirects=False,
        )
        self.assertEqual(sched_r.status_code, 302)

        # Edit after scheduling -> must create v3, invalidate approval, and cancel queued job
        edit_r = self.client.post(
            f"/drafts/{did}/edit",
            data={"csrf_token": csrf, "content_text": "Line one\nLine two edited cleanly"},
            follow_redirects=False,
        )
        self.assertEqual(edit_r.status_code, 302)

        with self.db.read() as conn:
            d_row = conn.execute("SELECT current_state FROM drafts WHERE id = ?", (did,)).fetchone()
            q_row = conn.execute("SELECT status FROM publish_queue WHERE draft_id = ?", (did,)).fetchone()
            active_app = conn.execute(
                "SELECT COUNT(*) FROM approvals WHERE draft_id = ? AND is_active = 1", (did,)
            ).fetchone()[0]
            self.assertEqual(d_row["current_state"], "EDITED")
            self.assertEqual(q_row["status"], "CANCELLED")
            self.assertEqual(active_app, 0)

        # Cannot schedule EDITED unapproved draft!
        bad_sched = self.client.post(
            f"/drafts/{did}/schedule",
            data={"csrf_token": csrf, "scheduled_for_local": "2026-12-15T10:00"},
        )
        self.assertEqual(bad_sched.status_code, 400)

        # Stale expected_content_hash rejected with 409
        stale_app = self.client.post(
            f"/drafts/{did}/approve",
            data={"csrf_token": csrf, "expected_content_hash": "outdated-hash"},
        )
        self.assertEqual(stale_app.status_code, 409)

        # Version comparison view renders diff
        diff_page = self.client.get(f"/drafts/{did}?v1=2&v2=3").get_data(as_text=True)
        self.assertIn("Line two edited cleanly", diff_page)

        # Re-approve v3, schedule, then cancel via dashboard
        self.client.post(f"/drafts/{did}/approve", data={"csrf_token": csrf})
        self.client.post(
            f"/drafts/{did}/schedule",
            data={"csrf_token": csrf, "scheduled_for_local": "2026-12-16T09:30"},
        )
        with self.db.read() as conn:
            q_id = conn.execute(
                "SELECT id FROM publish_queue WHERE draft_id = ? ORDER BY id DESC LIMIT 1", (did,)
            ).fetchone()["id"]
        cancel_r = self.client.post(f"/queue/{q_id}/cancel", data={"csrf_token": csrf})
        self.assertEqual(cancel_r.status_code, 302)
        with self.db.read() as conn:
            self.assertEqual(
                conn.execute("SELECT status FROM publish_queue WHERE id = ?", (q_id,)).fetchone()["status"],
                "CANCELLED",
            )

    def test_ambiguous_dashboard_and_explicit_reconciliation(self) -> None:
        csrf = self._login()
        did = self._create_pending_draft("Ambiguous Case", "Original post awaiting reconciliation.")
        self.lifecycle.approve_draft(draft_id=did, decided_by="aarya")
        queued = self.lifecycle.queue_approved_post(draft_id=did, scheduled_for_local="2026-12-14T10:00:00", actor="aarya")
        self.lifecycle.claim_for_publish(queue_id=queued["queue_id"])
        self.lifecycle.record_ambiguous_timeout(queue_id=queued["queue_id"], error_message="HTTP 504 Gateway Timeout")

        ambig_html = self.client.get("/ambiguous").get_data(as_text=True)
        self.assertIn("Original post awaiting reconciliation.", ambig_html)
        self.assertIn("HTTP 504 Gateway Timeout", ambig_html)

        # Reject without explicit confirmation checkbox
        no_conf = self.client.post(
            f"/queue/{queued['queue_id']}/reconcile",
            data={"csrf_token": csrf, "outcome": "PUBLISHED", "linkedin_post_urn": "urn:li:share:999"},
        )
        self.assertEqual(no_conf.status_code, 400)

        # Confirmed reconciliation records audited owner + URN
        ok_rec = self.client.post(
            f"/queue/{queued['queue_id']}/reconcile",
            data={
                "csrf_token": csrf,
                "confirm_reconcile": "yes",
                "outcome": "PUBLISHED",
                "linkedin_post_urn": "urn:li:share:999888",
                "note": "Checked profile manually",
                "actor": "spoofed_other_user",
            },
            follow_redirects=False,
        )
        self.assertEqual(ok_rec.status_code, 302)
        with self.db.read() as conn:
            q_row = conn.execute("SELECT status, linkedin_post_urn FROM publish_queue WHERE id = ?", (queued["queue_id"],)).fetchone()
            audit_row = conn.execute(
                "SELECT actor, details_json FROM audit_log WHERE event_type = 'queue.reconciled_published'"
            ).fetchone()
            self.assertEqual(q_row["status"], "PUBLISHED")
            self.assertEqual(q_row["linkedin_post_urn"], "urn:li:share:999888")
            self.assertEqual(audit_row["actor"], "aarya")
            self.assertIn("urn:li:share:999888", audit_row["details_json"])

    def test_connection_views_and_logs_never_leak_tokens_or_secrets(self) -> None:
        csrf = self._login()
        connect_resp = self.client.post("/linkedin/connect", data={"csrf_token": csrf}, follow_redirects=False)
        self.assertEqual(connect_resp.status_code, 302)
        auth_url = connect_resp.headers["Location"]
        state = parse_qs(urlparse(auth_url).query)["state"][0]

        cb_resp = self.client.get(f"/auth/linkedin/callback?code=auth-code-xyz&state={state}", follow_redirects=False)
        self.assertEqual(cb_resp.status_code, 302)

        for route in ("/", "/connection", "/history", "/ambiguous", "/healthz"):
            body = self.client.get(route).get_data(as_text=True)
            for secret in (
                "secret-access-token-stage5-xyz",
                "secret-refresh-token-stage5-xyz",
                self.config.linkedin_client_secret,
                self.enc_key,
                self.config.dashboard_secret_key,
                self.pw_hash,
            ):
                self.assertNotIn(secret, body)

        conn_html = self.client.get("/connection").get_data(as_text=True)
        self.assertIn("urn:li:person:aarya_sub", conn_html)
        self.assertIn("w_member_social", conn_html)

        disc = self.client.post("/linkedin/disconnect", data={"csrf_token": csrf}, follow_redirects=False)
        self.assertEqual(disc.status_code, 302)
        self.assertEqual(self.token_manager.get_connection_status()["status"], "DISCONNECTED")


if __name__ == "__main__":
    unittest.main()
