"""Offline mocked HTTP tests for Phase 2 Stage 3 LinkedIn Posts API client."""
from __future__ import annotations

from datetime import datetime, timedelta, timezone
from pathlib import Path
import tempfile
import unittest

import requests

from app.config import BackendConfig, load_config
from app.crypto import generate_encryption_key
from app.db import Database
from app.lifecycle import LifecycleError, PostLifecycleService
from app.oauth import OAuthTokenBundle, PermissionVerificationError, VerifiedMemberIdentity
from app.publisher import (
    InvalidAuthorUrnError,
    InvalidPostPayloadError,
    LinkedInAuthError,
    LinkedInClientError,
    LinkedInMalformedResponseError,
    LinkedInPostsClient,
    LinkedInRateLimitError,
    LinkedInServerError,
    LinkedInTimeoutError,
    LinkedInTransportError,
    MAX_POST_COMMENTARY_LENGTH,
    POSTS_API_URL,
    PersonalPublishService,
    PostMediaSpec,
    RESTLI_PROTOCOL_VERSION,
    UnsupportedPostMediaError,
)
from app.token_manager import ReauthorizationRequiredError, TokenManager


class _FakeHttpResponse:
    def __init__(self, status_code: int, *, headers: dict[str, str] | None = None, json_body: object = None):
        self.status_code = status_code
        self.headers = headers or {}
        self._json_body = json_body

    def json(self) -> object:
        if isinstance(self._json_body, Exception):
            raise self._json_body
        return self._json_body


class _RecordingMockSession:
    def __init__(self, outcome: object):
        self.outcome = outcome
        self.calls: list[dict[str, object]] = []

    def post(self, url: str, json=None, headers=None, timeout=None) -> _FakeHttpResponse:
        self.calls.append(
            {
                "url": url,
                "json": dict(json or {}),
                "headers": dict(headers or {}),
                "timeout": timeout,
            }
        )
        if isinstance(self.outcome, Exception):
            raise self.outcome
        return self.outcome  # type: ignore[return-value]


def _make_config(db_path: Path, enc_key: str, api_version: str = "202611") -> BackendConfig:
    return load_config(
        env_file=None,
        environ={
            "APP_ENV": "development",
            "APP_TIMEZONE": "Asia/Kolkata",
            "SQLITE_DB_PATH": str(db_path),
            "LINKEDIN_CLIENT_ID": "test-client-id",
            "LINKEDIN_CLIENT_SECRET": "test-client-secret-value",
            "LINKEDIN_REDIRECT_URI": "https://tunnel.example.com/auth/linkedin/callback",
            "LINKEDIN_SCOPES": "openid profile w_member_social",
            "LINKEDIN_API_VERSION": api_version,
            "TOKEN_ENCRYPTION_KEY": enc_key,
            "DASHBOARD_SECRET_KEY": "test-dashboard-secret-key",
            "DASHBOARD_ADMIN_USER": "aarya",
            "DASHBOARD_ADMIN_PASSWORD_HASH": "scrypt:32768:8:1$salt$hash",
        },
        require_secrets=True,
    )


class TestLinkedInPostsClient(unittest.TestCase):
    def setUp(self) -> None:
        self._tmpdir = tempfile.TemporaryDirectory()
        self.db_path = Path(self._tmpdir.name) / "stage3.db"
        self.enc_key = generate_encryption_key()
        self.config = _make_config(self.db_path, self.enc_key, api_version="202612")

    def tearDown(self) -> None:
        self._tmpdir.cleanup()

    def test_successful_post_headers_payload_and_configurable_version(self) -> None:
        session = _RecordingMockSession(
            _FakeHttpResponse(201, headers={"X-RestLi-Id": "urn:li:share:709876543210"}, json_body={})
        )
        client = LinkedInPostsClient(self.config, http_session=session)  # type: ignore[arg-type]
        result = client.publish_text_post(
            access_token="secret-bearer-token-999",
            author_urn="urn:li:person:abc123XYZ",
            commentary="  Shipping clear release notes saves support hours.\r\nHere is how we do it.  ",
            visibility="connections",
            is_reshare_disabled=True,
        )

        self.assertEqual(result.linkedin_post_urn, "urn:li:share:709876543210")
        self.assertEqual(result.http_status, 201)
        self.assertEqual(result.author_urn, "urn:li:person:abc123XYZ")
        self.assertEqual(result.api_version, "202612")
        self.assertNotIn("secret-bearer-token-999", repr(client))
        self.assertNotIn("secret-bearer-token-999", repr(result))

        self.assertEqual(len(session.calls), 1)
        call = session.calls[0]
        self.assertEqual(call["url"], POSTS_API_URL)
        self.assertEqual(
            call["headers"],
            {
                "Authorization": "Bearer secret-bearer-token-999",
                "LinkedIn-Version": "202612",
                "X-Restli-Protocol-Version": RESTLI_PROTOCOL_VERSION,
                "Content-Type": "application/json",
                "Accept": "application/json",
            },
        )
        self.assertEqual(
            call["json"],
            {
                "author": "urn:li:person:abc123XYZ",
                "commentary": "Shipping clear release notes saves support hours.\nHere is how we do it.",
                "visibility": "CONNECTIONS",
                "distribution": {
                    "feedDistribution": "MAIN_FEED",
                    "targetEntities": [],
                    "thirdPartyDistributionChannels": [],
                },
                "lifecycleState": "PUBLISHED",
                "isReshareDisabledByAuthor": True,
            },
        )

    def test_invalid_and_organization_urns_rejected_without_http(self) -> None:
        session = _RecordingMockSession(_FakeHttpResponse(201, headers={"x-restli-id": "urn:li:share:1"}))
        client = LinkedInPostsClient(self.config, http_session=session)  # type: ignore[arg-type]

        bad_urns = [
            "",
            "urn:li:organization:999999",
            "urn:li:company:1234",
            "person:1234",
            "urn:li:person:bad space",
        ]
        for bad_urn in bad_urns:
            with self.subTest(bad_urn=bad_urn):
                with self.assertRaises(InvalidAuthorUrnError):
                    client.publish_text_post(
                        access_token="tok",
                        author_urn=bad_urn,
                        commentary="Hello world",
                    )
        self.assertEqual(len(session.calls), 0)

    def test_invalid_payloads_and_stage3_media_guard(self) -> None:
        session = _RecordingMockSession(_FakeHttpResponse(201, headers={"x-restli-id": "urn:li:share:1"}))
        client = LinkedInPostsClient(self.config, http_session=session)  # type: ignore[arg-type]

        with self.assertRaises(InvalidPostPayloadError):
            client.publish_text_post(access_token="tok", author_urn="urn:li:person:p1", commentary="   ")

        with self.assertRaises(InvalidPostPayloadError):
            client.publish_text_post(
                access_token="tok",
                author_urn="urn:li:person:p1",
                commentary="a" * (MAX_POST_COMMENTARY_LENGTH + 1),
            )

        with self.assertRaises(InvalidPostPayloadError):
            client.publish_text_post(
                access_token="tok",
                author_urn="urn:li:person:p1",
                commentary="Valid post",
                visibility="PRIVATE",
            )

        with self.assertRaises(UnsupportedPostMediaError):
            client.publish_text_post(
                access_token="tok",
                author_urn="urn:li:person:p1",
                commentary="Valid post with future media hook",
                media=PostMediaSpec(media_type="image", asset_urn="urn:li:image:123", alt_text="Diagram"),
            )

        with self.assertRaises(LinkedInAuthError):
            client.publish_text_post(access_token="", author_urn="urn:li:person:p1", commentary="Valid")

        self.assertEqual(len(session.calls), 0)

    def test_http_4xx_429_5xx_never_retry_and_redact_tokens(self) -> None:
        # 401/403 Auth error with Bearer token echoed in upstream message -> must be redacted
        s401 = _RecordingMockSession(
            _FakeHttpResponse(
                401,
                json_body={"code": "REVOKED_ACCESS_TOKEN", "message": "Invalid Bearer super-secret-tok-xyz"},
            )
        )
        c401 = LinkedInPostsClient(self.config, http_session=s401)  # type: ignore[arg-type]
        with self.assertRaises(LinkedInAuthError) as ctx_401:
            c401.publish_text_post(
                access_token="super-secret-tok-xyz",
                author_urn="urn:li:person:p1",
                commentary="Auth check post",
            )
        self.assertEqual(ctx_401.exception.http_status, 401)
        self.assertNotIn("super-secret-tok-xyz", str(ctx_401.exception))
        self.assertEqual(len(s401.calls), 1)

        # 422 / 400 Client error
        s422 = _RecordingMockSession(
            _FakeHttpResponse(422, json_body={"code": "INVALID_FIELD", "message": "Commentary rejected"})
        )
        c422 = LinkedInPostsClient(self.config, http_session=s422)  # type: ignore[arg-type]
        with self.assertRaises(LinkedInClientError) as ctx_422:
            c422.publish_text_post(access_token="tok", author_urn="urn:li:person:p1", commentary="Test")
        self.assertEqual(ctx_422.exception.http_status, 422)
        self.assertEqual(len(s422.calls), 1)

        # 429 Rate limit with Retry-After -> exact metadata, zero client-side retries
        s429 = _RecordingMockSession(
            _FakeHttpResponse(
                429,
                headers={"Retry-After": "120"},
                json_body={"code": "RATE_LIMIT_EXCEEDED", "message": "Too many requests"},
            )
        )
        c429 = LinkedInPostsClient(self.config, http_session=s429)  # type: ignore[arg-type]
        with self.assertRaises(LinkedInRateLimitError) as ctx_429:
            c429.publish_text_post(access_token="tok", author_urn="urn:li:person:p1", commentary="Test")
        self.assertEqual(ctx_429.exception.http_status, 429)
        self.assertEqual(ctx_429.exception.retry_after_seconds, 120)
        self.assertEqual(len(s429.calls), 1)

        # 503 Server error -> zero client-side retries
        s503 = _RecordingMockSession(
            _FakeHttpResponse(503, json_body={"message": "Upstream service temporarily unavailable"})
        )
        c503 = LinkedInPostsClient(self.config, http_session=s503)  # type: ignore[arg-type]
        with self.assertRaises(LinkedInServerError) as ctx_503:
            c503.publish_text_post(access_token="tok", author_urn="urn:li:person:p1", commentary="Test")
        self.assertEqual(ctx_503.exception.http_status, 503)
        self.assertEqual(len(s503.calls), 1)

    def test_malformed_responses_and_network_timeouts(self) -> None:
        # 201 missing x-restli-id and no JSON id
        c_missing = LinkedInPostsClient(
            self.config, http_session=_RecordingMockSession(_FakeHttpResponse(201, headers={}, json_body={}))  # type: ignore[arg-type]
        )
        with self.assertRaises(LinkedInMalformedResponseError):
            c_missing.publish_text_post(access_token="tok", author_urn="urn:li:person:p1", commentary="Test")

        # 201 empty x-restli-id header
        c_empty = LinkedInPostsClient(
            self.config, http_session=_RecordingMockSession(_FakeHttpResponse(201, headers={"x-restli-id": "   "}))  # type: ignore[arg-type]
        )
        with self.assertRaises(LinkedInMalformedResponseError):
            c_empty.publish_text_post(access_token="tok", author_urn="urn:li:person:p1", commentary="Test")

        # 201 invalid JSON body and no x-restli-id header
        c_bad_json = LinkedInPostsClient(
            self.config,
            http_session=_RecordingMockSession(_FakeHttpResponse(201, headers={}, json_body=ValueError("bad json"))),  # type: ignore[arg-type]
        )
        with self.assertRaises(LinkedInMalformedResponseError):
            c_bad_json.publish_text_post(access_token="tok", author_urn="urn:li:person:p1", commentary="Test")

        # Timeout (ambiguous) and connection error -> typed exceptions without retry
        s_timeout = _RecordingMockSession(requests.ReadTimeout("Read timed out"))
        c_timeout = LinkedInPostsClient(self.config, http_session=s_timeout)  # type: ignore[arg-type]
        with self.assertRaises(LinkedInTimeoutError):
            c_timeout.publish_text_post(access_token="tok", author_urn="urn:li:person:p1", commentary="Test")
        self.assertEqual(len(s_timeout.calls), 1)

        s_conn = _RecordingMockSession(requests.ConnectionError("DNS error"))
        c_conn = LinkedInPostsClient(self.config, http_session=s_conn)  # type: ignore[arg-type]
        with self.assertRaises(LinkedInTransportError):
            c_conn.publish_text_post(access_token="tok", author_urn="urn:li:person:p1", commentary="Test")


class TestPersonalPublishService(unittest.TestCase):
    def setUp(self) -> None:
        self._tmpdir = tempfile.TemporaryDirectory()
        self.db_path = Path(self._tmpdir.name) / "pubsvc.db"
        self.enc_key = generate_encryption_key()
        self.config = _make_config(self.db_path, self.enc_key, api_version="202611")
        self.db = Database(self.db_path)
        self.db.initialize()
        self.lifecycle = PostLifecycleService(self.db)
        self.token_manager = TokenManager(self.config, self.db)

    def tearDown(self) -> None:
        self._tmpdir.cleanup()

    def _connect_member(
        self,
        *,
        scopes: tuple[str, ...] = ("openid", "profile", "w_member_social"),
        permissions_verified: bool = True,
        expires_in: int = 3600,
        store_at: datetime | None = None,
    ) -> None:
        self.token_manager.store_connection(
            bundle=OAuthTokenBundle(
                access_token="valid-encrypted-access-token",
                expires_in=expires_in,
                refresh_token=None,
                refresh_token_expires_in=None,
                granted_scopes=scopes,
                permissions_verified=permissions_verified,
            ),
            identity=VerifiedMemberIdentity(
                member_sub="aarya99",
                member_urn="urn:li:person:aarya99",
                display_name="Aarya",
            ),
            now=store_at or datetime.now(timezone.utc),
            actor="aarya",
        )

    def _prepare_queued_post(self, text: str = "Approved personal LinkedIn post body.") -> tuple[int, int, int]:
        created = self.lifecycle.create_draft(title="Stage 3 post", content_text="Initial draft")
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
            scheduled_for_local="2026-12-14T10:00:00",
            actor="aarya",
        )
        return draft_id, approved["version_id"], queued["queue_id"]

    def test_publish_queued_post_persists_urn_and_audit_redacts_secrets(self) -> None:
        self._connect_member()
        draft_id, _, queue_id = self._prepare_queued_post("Real lessons from shipping small tools.")

        session = _RecordingMockSession(
            _FakeHttpResponse(201, headers={"x-restli-id": "urn:li:ugcPost:987654321"})
        )
        service = PersonalPublishService(
            lifecycle=self.lifecycle,
            token_manager=self.token_manager,
            posts_client=LinkedInPostsClient(self.config, http_session=session),  # type: ignore[arg-type]
        )

        published = service.publish_queued_post(queue_id=queue_id)
        self.assertEqual(published["status"], "PUBLISHED")
        self.assertEqual(published["linkedin_post_urn"], "urn:li:ugcPost:987654321")
        self.assertEqual(published["author_urn"], "urn:li:person:aarya99")
        self.assertEqual(session.calls[0]["json"]["commentary"], "Real lessons from shipping small tools.")

        with self.db.read() as conn:
            q_row = conn.execute("SELECT status, linkedin_post_urn FROM publish_queue WHERE id = ?", (queue_id,)).fetchone()
            d_row = conn.execute("SELECT current_state FROM drafts WHERE id = ?", (draft_id,)).fetchone()
            a_row = conn.execute(
                "SELECT linkedin_post_urn, http_status FROM publish_attempts WHERE queue_id = ?", (queue_id,)
            ).fetchone()
            audits = "\n".join(r["details_json"] for r in conn.execute("SELECT details_json FROM audit_log").fetchall())

            self.assertEqual(q_row["status"], "PUBLISHED")
            self.assertEqual(q_row["linkedin_post_urn"], "urn:li:ugcPost:987654321")
            self.assertEqual(d_row["current_state"], "PUBLISHED")
            self.assertEqual(a_row["linkedin_post_urn"], "urn:li:ugcPost:987654321")
            self.assertEqual(a_row["http_status"], 201)
            self.assertNotIn("valid-encrypted-access-token", audits)
            self.assertNotIn(self.enc_key, audits)

    def test_missing_permissions_and_expired_token_prevent_http_call(self) -> None:
        _, _, queue_id = self._prepare_queued_post()
        session = _RecordingMockSession(_FakeHttpResponse(201, headers={"x-restli-id": "urn:li:share:1"}))
        service = PersonalPublishService(
            lifecycle=self.lifecycle,
            token_manager=self.token_manager,
            posts_client=LinkedInPostsClient(self.config, http_session=session),  # type: ignore[arg-type]
        )

        # Missing w_member_social
        self._connect_member(scopes=("openid", "profile"), permissions_verified=False)
        with self.assertRaises(PermissionVerificationError):
            service.publish_queued_post(queue_id=queue_id)

        # Expired token without refresh token
        self._connect_member(store_at=datetime.now(timezone.utc) - timedelta(hours=2), expires_in=60)
        with self.assertRaises(ReauthorizationRequiredError):
            service.publish_queued_post(queue_id=queue_id)

        self.assertEqual(len(session.calls), 0)
        with self.db.read() as conn:
            self.assertEqual(
                conn.execute("SELECT status FROM publish_queue WHERE id = ?", (queue_id,)).fetchone()["status"],
                "QUEUED",
            )

    def test_tampered_hash_or_ai_approval_blocks_publish_before_http(self) -> None:
        self._connect_member()
        _, version_id, queue_id = self._prepare_queued_post("Exact owner-approved post.")
        session = _RecordingMockSession(_FakeHttpResponse(201, headers={"x-restli-id": "urn:li:share:1"}))
        service = PersonalPublishService(
            lifecycle=self.lifecycle,
            token_manager=self.token_manager,
            posts_client=LinkedInPostsClient(self.config, http_session=session),  # type: ignore[arg-type]
        )

        # Tamper approved content text directly in SQLite
        with self.db.transaction() as conn:
            conn.execute(
                "UPDATE content_versions SET content_text = 'Altered unapproved text' WHERE id = ?",
                (version_id,),
            )

        with self.assertRaises(LifecycleError):
            service.publish_queued_post(queue_id=queue_id)

        # Also test non-owner decided_by tampering
        _, _, queue_id_2 = self._prepare_queued_post("Another valid post.")
        with self.db.transaction() as conn:
            conn.execute(
                "UPDATE approvals SET decided_by = 'ai_agent' WHERE draft_id = (SELECT draft_id FROM publish_queue WHERE id = ?)",
                (queue_id_2,),
            )
        with self.assertRaises(LifecycleError):
            service.publish_queued_post(queue_id=queue_id_2)

        self.assertEqual(len(session.calls), 0)


if __name__ == "__main__":
    unittest.main()
