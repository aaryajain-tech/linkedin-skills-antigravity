"""Offline mocked tests for Phase 2 Stage 2 LinkedIn OAuth 2.0 & TokenManager."""
from __future__ import annotations

from datetime import datetime, timedelta, timezone
import json
from pathlib import Path
import tempfile
import unittest
from urllib.parse import parse_qs, urlparse

from app.config import BackendConfig, load_config
from app.crypto import TokenCipher, generate_encryption_key
from app.db import Database
from app.oauth import (
    AUTHORIZATION_URL,
    INTROSPECT_URL,
    IdentityVerificationError,
    LinkedInOAuthClient,
    OAuthCallbackError,
    OAuthError,
    OAuthStateError,
    PermissionVerificationError,
    TOKEN_URL,
    USERINFO_URL,
    VerifiedMemberIdentity,
    OAuthTokenBundle,
)
from app.token_manager import (
    ACCESS_TOKEN_AAD_CONTEXT,
    REFRESH_TOKEN_AAD_CONTEXT,
    ReauthorizationRequiredError,
    TokenAccessDeniedError,
    TokenManager,
    TokenManagerError,
)


class _FakeResponse:
    def __init__(self, status_code: int, payload: object):
        self.status_code = status_code
        self._payload = payload

    def json(self) -> object:
        if isinstance(self._payload, Exception):
            raise self._payload
        return self._payload


class _MockSession:
    """Deterministic fake requests.Session recording outbound calls without network I/O."""

    def __init__(self, routes: dict[tuple[str, str], list[_FakeResponse] | _FakeResponse]):
        self.routes = routes
        self.calls: list[dict[str, object]] = []

    def _next(self, method: str, url: str) -> _FakeResponse:
        entry = self.routes.get((method, url))
        if entry is None:
            raise AssertionError(f"Unexpected HTTP call: {method} {url}")
        if isinstance(entry, list):
            if not entry:
                raise AssertionError(f"Exhausted mock responses for {method} {url}")
            return entry.pop(0)
        return entry

    def post(self, url: str, data=None, headers=None, timeout=None) -> _FakeResponse:
        self.calls.append({"method": "POST", "url": url, "data": dict(data or {}), "headers": dict(headers or {})})
        return self._next("POST", url)

    def get(self, url: str, headers=None, timeout=None) -> _FakeResponse:
        self.calls.append({"method": "GET", "url": url, "headers": dict(headers or {})})
        return self._next("GET", url)


def _make_config(db_path: Path, enc_key: str, scopes: str = "openid profile w_member_social") -> BackendConfig:
    return load_config(
        env_file=None,
        environ={
            "APP_ENV": "development",
            "APP_TIMEZONE": "Asia/Kolkata",
            "SQLITE_DB_PATH": str(db_path),
            "LINKEDIN_CLIENT_ID": "linkedin-test-client-id",
            "LINKEDIN_CLIENT_SECRET": "linkedin-test-client-secret-value",
            "LINKEDIN_REDIRECT_URI": "https://tunnel.example.com/auth/linkedin/callback",
            "LINKEDIN_SCOPES": scopes,
            "LINKEDIN_API_VERSION": "202611",
            "TOKEN_ENCRYPTION_KEY": enc_key,
            "DASHBOARD_SECRET_KEY": "dashboard-hmac-signing-secret-value",
            "DASHBOARD_ADMIN_USER": "aarya",
            "DASHBOARD_ADMIN_PASSWORD_HASH": "scrypt:32768:8:1$testsalt$testhash",
        },
        require_secrets=True,
    )


class TestStage2OAuthAndTokens(unittest.TestCase):
    def setUp(self) -> None:
        self._tmpdir = tempfile.TemporaryDirectory()
        self.db_path = Path(self._tmpdir.name) / "stage2.db"
        self.enc_key = generate_encryption_key()
        self.config = _make_config(self.db_path, self.enc_key)
        self.db = Database(self.db_path)
        self.db.initialize()
        self.now = datetime(2026, 12, 13, 17, 0, 0, tzinfo=timezone.utc)

    def tearDown(self) -> None:
        self._tmpdir.cleanup()

    def _build_manager(
        self,
        routes: dict[tuple[str, str], list[_FakeResponse] | _FakeResponse],
        *,
        config: BackendConfig | None = None,
    ) -> tuple[_MockSession, LinkedInOAuthClient, TokenManager]:
        session = _MockSession(routes)
        client = LinkedInOAuthClient(config or self.config, self.db, http_session=session)  # type: ignore[arg-type]
        mgr = TokenManager(config or self.config, self.db, oauth_client=client)
        return session, client, mgr

    def test_authorization_url_and_full_callback_with_encrypted_storage(self) -> None:
        raw_access = "mock-linkedin-access-token-123456"
        raw_refresh = "mock-linkedin-refresh-token-654321"
        session, client, mgr = self._build_manager(
            {
                ("POST", TOKEN_URL): _FakeResponse(
                    200,
                    {
                        "access_token": raw_access,
                        "expires_in": 5184000,
                        "refresh_token": raw_refresh,
                        "refresh_token_expires_in": 31536000,
                        "scope": "openid profile w_member_social",
                    },
                ),
                ("POST", INTROSPECT_URL): _FakeResponse(
                    200,
                    {
                        "active": True,
                        "scope": "openid profile w_member_social",
                        "auth_type": "3L",
                    },
                ),
                ("GET", USERINFO_URL): _FakeResponse(
                    200,
                    {
                        "sub": "memberXYZ987",
                        "name": "Aarya Tester",
                        "given_name": "Aarya",
                        "family_name": "Tester",
                    },
                ),
            }
        )

        auth_url, state = client.build_authorization_url()
        parsed = urlparse(auth_url)
        self.assertTrue(auth_url.startswith(AUTHORIZATION_URL))
        qs = parse_qs(parsed.query)
        self.assertEqual(qs["response_type"], ["code"])
        self.assertEqual(qs["client_id"], ["linkedin-test-client-id"])
        self.assertEqual(qs["redirect_uri"], [self.config.linkedin_redirect_uri])
        self.assertEqual(qs["state"], [state])
        self.assertEqual(qs["scope"], ["openid profile w_member_social"])

        status = mgr.connect_from_callback(
            {"code": "auth-code-999", "state": state},
            observed_redirect_uri=self.config.linkedin_redirect_uri,
            now=self.now,
            actor="aarya",
        )
        self.assertEqual(status["status"], "CONNECTED")
        self.assertEqual(status["member_sub"], "memberXYZ987")
        self.assertEqual(status["member_urn"], "urn:li:person:memberXYZ987")
        self.assertEqual(status["display_name"], "Aarya Tester")
        self.assertEqual(status["granted_scopes"], ("openid", "profile", "w_member_social"))
        self.assertTrue(status["permissions_verified"])
        self.assertTrue(status["refresh_token_supported"])
        self.assertNotIn(raw_access, json.dumps(status))
        self.assertNotIn(raw_refresh, json.dumps(status))

        # Verify encrypted columns in SQLite are ciphertext and decrypt with external key only.
        with self.db.read() as conn:
            row = conn.execute("SELECT * FROM oauth_connections WHERE provider = 'linkedin'").fetchone()
            self.assertIsNotNone(row)
            self.assertNotEqual(row["encrypted_access_token"], raw_access)
            self.assertNotIn(raw_access, row["encrypted_access_token"])
            self.assertTrue(row["encrypted_access_token"].startswith("v1:"))
            self.assertTrue(row["encrypted_refresh_token"].startswith("v1:"))

            cipher = TokenCipher(self.enc_key)
            self.assertEqual(
                cipher.decrypt(row["encrypted_access_token"], context=ACCESS_TOKEN_AAD_CONTEXT),
                raw_access,
            )
            self.assertEqual(
                cipher.decrypt(row["encrypted_refresh_token"], context=REFRESH_TOKEN_AAD_CONTEXT),
                raw_refresh,
            )

            # Audit logs must never contain raw tokens, auth codes, or client secrets.
            audits = conn.execute("SELECT details_json FROM audit_log").fetchall()
            audit_blob = "\n".join(a["details_json"] for a in audits)
            for sensitive in (
                raw_access,
                raw_refresh,
                "auth-code-999",
                self.config.linkedin_client_secret,
                self.enc_key,
            ):
                self.assertNotIn(sensitive, audit_blob)

        # Ensure repr() and token fetch work for backend publisher and block AI actors.
        self.assertNotIn(self.config.linkedin_client_secret, repr(client))
        token, meta = mgr.get_publish_access_token(actor="scheduler", now=self.now + timedelta(minutes=5))
        self.assertEqual(token, raw_access)
        self.assertEqual(meta["member_urn"], "urn:li:person:memberXYZ987")
        self.assertEqual(len(session.calls), 3)

    def test_oauth_state_mismatch_tamper_expiry_and_replay_rejected(self) -> None:
        session, client, _ = self._build_manager({})
        _, valid_state = client.build_authorization_url(ttl_seconds=60)

        # Missing or forged state
        for bad_state in ("", "wrong-state", valid_state + "tamper"):
            with self.subTest(bad_state=bad_state):
                with self.assertRaises(OAuthStateError):
                    client.complete_authorization_callback({"code": "abc", "state": bad_state})

        # Redirect URI mismatch
        with self.assertRaises(OAuthStateError):
            client.complete_authorization_callback(
                {"code": "abc", "state": valid_state},
                observed_redirect_uri="https://evil.example.com/callback",
            )

        # Expired state
        _, short_state = client.build_authorization_url(ttl_seconds=5)
        future_ts = int(datetime.now(timezone.utc).timestamp()) + 120
        with self.assertRaises(OAuthStateError):
            client.complete_authorization_callback({"code": "abc", "state": short_state}, now_ts=future_ts)

        # Single-use replay rejection: first consume state via mocked exchange, then replay.
        session2, client2, _ = self._build_manager(
            {
                ("POST", TOKEN_URL): _FakeResponse(
                    200,
                    {"access_token": "tok-1", "expires_in": 3600, "scope": "openid profile w_member_social"},
                ),
                ("POST", INTROSPECT_URL): _FakeResponse(
                    200, {"active": True, "scope": "openid profile w_member_social"}
                ),
                ("GET", USERINFO_URL): _FakeResponse(200, {"sub": "sub1", "name": "Owner"}),
            }
        )
        _, replay_state = client2.build_authorization_url()
        client2.complete_authorization_callback({"code": "c1", "state": replay_state})
        with self.assertRaises(OAuthStateError):
            client2.complete_authorization_callback({"code": "c1", "state": replay_state})

        # No outbound HTTP calls should have been triggered on invalid states in session1.
        self.assertEqual(len(session.calls), 0)
        # Replay attempt must not trigger a second token exchange in session2.
        self.assertEqual(len(session2.calls), 3)

    def test_invalid_and_denied_callbacks_rejected(self) -> None:
        session, client, _ = self._build_manager({})

        _, state_denied = client.build_authorization_url()
        with self.assertRaises(OAuthCallbackError):
            client.complete_authorization_callback(
                {
                    "error": "user_cancelled_authorize",
                    "error_description": "The user cancelled login",
                    "state": state_denied,
                }
            )

        _, state_no_code = client.build_authorization_url()
        with self.assertRaises(OAuthCallbackError):
            client.complete_authorization_callback({"state": state_no_code})

        self.assertEqual(len(session.calls), 0)

    def test_missing_publish_permissions_recorded_and_publish_blocked(self) -> None:
        _, _, mgr = self._build_manager(
            {
                ("POST", TOKEN_URL): _FakeResponse(
                    200,
                    {
                        "access_token": "tok-partial-scopes",
                        "expires_in": 3600,
                        "scope": "openid profile",
                    },
                ),
                ("POST", INTROSPECT_URL): _FakeResponse(
                    200,
                    {"active": True, "scope": "openid profile"},
                ),
                ("GET", USERINFO_URL): _FakeResponse(200, {"sub": "user42", "name": "Partial User"}),
            }
        )
        _, state = mgr.oauth_client.build_authorization_url()  # type: ignore[union-attr]
        status = mgr.connect_from_callback({"code": "c-partial", "state": state}, now=self.now, actor="aarya")
        self.assertEqual(status["status"], "CONNECTED")
        self.assertEqual(status["granted_scopes"], ("openid", "profile"))
        self.assertFalse(status["permissions_verified"])

        with self.assertRaises(PermissionVerificationError):
            mgr.get_publish_access_token(actor="backend_publisher", now=self.now)

    def test_company_scopes_and_organization_urn_rejected(self) -> None:
        org_cfg = _make_config(self.db_path, self.enc_key, scopes="openid profile w_organization_social")
        _, client, mgr = self._build_manager({}, config=org_cfg)
        with self.assertRaises(PermissionVerificationError):
            client.build_authorization_url()

        with self.assertRaises(TokenManagerError):
            mgr.store_connection(
                bundle=OAuthTokenBundle(
                    access_token="tok",
                    expires_in=3600,
                    refresh_token=None,
                    refresh_token_expires_in=None,
                    granted_scopes=("openid", "profile", "w_member_social"),
                    permissions_verified=True,
                ),
                identity=VerifiedMemberIdentity(
                    member_sub="12345",
                    member_urn="urn:li:organization:12345",
                    display_name="Some Company",
                ),
                actor="aarya",
            )

    def test_identity_verification_failure_and_inactive_token_rejected(self) -> None:
        # 1. Missing 'sub' in userinfo response
        _, _, mgr1 = self._build_manager(
            {
                ("POST", TOKEN_URL): _FakeResponse(
                    200, {"access_token": "tok-no-sub", "expires_in": 3600, "scope": "openid profile w_member_social"}
                ),
                ("POST", INTROSPECT_URL): _FakeResponse(
                    200, {"active": True, "scope": "openid profile w_member_social"}
                ),
                ("GET", USERINFO_URL): _FakeResponse(200, {"name": "Nameless"}),
            }
        )
        _, s1 = mgr1.oauth_client.build_authorization_url()  # type: ignore[union-attr]
        with self.assertRaises(IdentityVerificationError):
            mgr1.connect_from_callback({"code": "c1", "state": s1}, now=self.now, actor="aarya")
        self.assertEqual(mgr1.get_connection_status()["status"], "DISCONNECTED")

        # 2. HTTP 401 from /v2/userinfo
        _, _, mgr2 = self._build_manager(
            {
                ("POST", TOKEN_URL): _FakeResponse(
                    200, {"access_token": "tok-401", "expires_in": 3600, "scope": "openid profile w_member_social"}
                ),
                ("POST", INTROSPECT_URL): _FakeResponse(
                    200, {"active": True, "scope": "openid profile w_member_social"}
                ),
                ("GET", USERINFO_URL): _FakeResponse(401, {"message": "Unauthorized"}),
            }
        )
        _, s2 = mgr2.oauth_client.build_authorization_url()  # type: ignore[union-attr]
        with self.assertRaises(IdentityVerificationError):
            mgr2.connect_from_callback({"code": "c2", "state": s2}, now=self.now, actor="aarya")
        self.assertEqual(mgr2.get_connection_status()["status"], "DISCONNECTED")

        # 3. Token introspection active=False
        _, _, mgr3 = self._build_manager(
            {
                ("POST", TOKEN_URL): _FakeResponse(
                    200, {"access_token": "tok-dead", "expires_in": 3600, "scope": "openid profile w_member_social"}
                ),
                ("POST", INTROSPECT_URL): _FakeResponse(200, {"active": False}),
            }
        )
        _, s3 = mgr3.oauth_client.build_authorization_url()  # type: ignore[union-attr]
        with self.assertRaises(OAuthError):
            mgr3.connect_from_callback({"code": "c3", "state": s3}, now=self.now, actor="aarya")

    def test_token_expiry_without_refresh_token_requires_reauth(self) -> None:
        _, _, mgr = self._build_manager({})
        mgr.store_connection(
            bundle=OAuthTokenBundle(
                access_token="short-lived-access",
                expires_in=120,
                refresh_token=None,
                refresh_token_expires_in=None,
                granted_scopes=("openid", "profile", "w_member_social"),
                permissions_verified=True,
            ),
            identity=VerifiedMemberIdentity(
                member_sub="mem1",
                member_urn="urn:li:person:mem1",
                display_name="Owner",
            ),
            now=self.now,
            actor="aarya",
        )

        # Within safety window of expiry -> marks EXPIRED and clears encrypted_access_token
        expired_check_time = self.now + timedelta(seconds=90)
        with self.assertRaises(ReauthorizationRequiredError):
            mgr.get_publish_access_token(actor="scheduler", now=expired_check_time)

        status = mgr.get_connection_status(now=expired_check_time)
        self.assertEqual(status["status"], "EXPIRED")
        self.assertFalse(status["has_access_token"])

    def test_token_refresh_success_and_refresh_failure_handling(self) -> None:
        # 1. Refresh succeeds when refresh_token was granted
        _, _, mgr = self._build_manager(
            {
                ("POST", TOKEN_URL): [
                    _FakeResponse(
                        200,
                        {
                            "access_token": "fresh-access-token-2",
                            "expires_in": 7200,
                            "refresh_token": "rotated-refresh-token-2",
                            "refresh_token_expires_in": 31536000,
                            "scope": "openid profile w_member_social",
                        },
                    )
                ]
            }
        )
        mgr.store_connection(
            bundle=OAuthTokenBundle(
                access_token="old-access-1",
                expires_in=120,
                refresh_token="refresh-token-1",
                refresh_token_expires_in=86400,
                granted_scopes=("openid", "profile", "w_member_social"),
                permissions_verified=True,
            ),
            identity=VerifiedMemberIdentity(
                member_sub="mem2",
                member_urn="urn:li:person:mem2",
                display_name="Owner Two",
            ),
            now=self.now,
            actor="aarya",
        )

        refreshed_time = self.now + timedelta(seconds=180)
        tok, _ = mgr.get_publish_access_token(actor="scheduler", now=refreshed_time)
        self.assertEqual(tok, "fresh-access-token-2")
        self.assertEqual(mgr.get_connection_status(now=refreshed_time)["status"], "CONNECTED")

        # 2. Refresh fails on subsequent expiry -> wipes tokens and requires reauthorization
        _, _, mgr_fail = self._build_manager(
            {
                ("POST", TOKEN_URL): [
                    _FakeResponse(400, {"error": "invalid_grant", "error_description": "Refresh token revoked"})
                ]
            }
        )
        mgr_fail.store_connection(
            bundle=OAuthTokenBundle(
                access_token="old-access-2",
                expires_in=120,
                refresh_token="revoked-refresh-secret",
                refresh_token_expires_in=86400,
                granted_scopes=("openid", "profile", "w_member_social"),
                permissions_verified=True,
            ),
            identity=VerifiedMemberIdentity(
                member_sub="mem3",
                member_urn="urn:li:person:mem3",
                display_name="Owner Three",
            ),
            now=self.now,
            actor="aarya",
        )

        with self.assertRaises(ReauthorizationRequiredError) as err_ctx:
            mgr_fail.get_publish_access_token(actor="scheduler", now=self.now + timedelta(seconds=200))
        self.assertNotIn("revoked-refresh-secret", str(err_ctx.exception))

        status_after = mgr_fail.get_connection_status()
        self.assertEqual(status_after["status"], "EXPIRED")
        self.assertFalse(status_after["has_access_token"])
        self.assertFalse(status_after["refresh_token_supported"])

    def test_ai_actors_cannot_access_tokens_or_disconnect(self) -> None:
        _, _, mgr = self._build_manager({})
        mgr.store_connection(
            bundle=OAuthTokenBundle(
                access_token="backend-only-secret",
                expires_in=3600,
                refresh_token=None,
                refresh_token_expires_in=None,
                granted_scopes=("openid", "profile", "w_member_social"),
                permissions_verified=True,
            ),
            identity=VerifiedMemberIdentity(
                member_sub="mem4",
                member_urn="urn:li:person:mem4",
                display_name="Owner Four",
            ),
            now=self.now,
            actor="aarya",
        )

        for ai_actor in ("ai", "ai_agent", "agent", "assistant", "llm", "model", ""):
            with self.subTest(actor=ai_actor):
                with self.assertRaises(TokenAccessDeniedError):
                    mgr.get_publish_access_token(actor=ai_actor, now=self.now)
                with self.assertRaises(TokenAccessDeniedError):
                    mgr.disconnect(actor=ai_actor)

    def test_disconnect_wipes_credentials_and_invalidates_connection(self) -> None:
        _, _, mgr = self._build_manager({})
        mgr.store_connection(
            bundle=OAuthTokenBundle(
                access_token="access-to-wipe",
                expires_in=3600,
                refresh_token="refresh-to-wipe",
                refresh_token_expires_in=86400,
                granted_scopes=("openid", "profile", "w_member_social"),
                permissions_verified=True,
            ),
            identity=VerifiedMemberIdentity(
                member_sub="mem5",
                member_urn="urn:li:person:mem5",
                display_name="Owner Five",
            ),
            now=self.now,
            actor="aarya",
        )

        disconnected = mgr.disconnect(actor="aarya")
        self.assertEqual(disconnected["status"], "DISCONNECTED")
        self.assertFalse(disconnected["permissions_verified"])
        self.assertFalse(disconnected["has_access_token"])
        self.assertFalse(disconnected["refresh_token_supported"])
        self.assertEqual(disconnected["granted_scopes"], ())

        with self.db.read() as conn:
            row = conn.execute("SELECT * FROM oauth_connections WHERE provider = 'linkedin'").fetchone()
            self.assertIsNone(row["encrypted_access_token"])
            self.assertIsNone(row["encrypted_refresh_token"])
            self.assertIsNone(row["access_token_expires_at"])
            self.assertIsNone(row["refresh_token_expires_at"])
            self.assertEqual(row["permissions_verified"], 0)
            self.assertEqual(row["status"], "DISCONNECTED")

        with self.assertRaises(ReauthorizationRequiredError):
            mgr.get_publish_access_token(actor="backend_publisher", now=self.now)


if __name__ == "__main__":
    unittest.main()
