"""Offline unit tests for Phase 2 Stage 1 backend foundation."""
from __future__ import annotations

from pathlib import Path
import sqlite3
import tempfile
import unittest

from app.config import (
    BackendConfig,
    ConfigError,
    DEFAULT_DB_PATH,
    load_config,
    validate_redirect_uri,
    validate_timezone,
)
from app.crypto import CryptoError, TokenCipher, generate_encryption_key
from app.db import Database, sanitize_details
from app.lifecycle import (
    AuthorizationError,
    LifecycleError,
    PostLifecycleService,
    compute_content_hash,
    to_utc_iso,
)


def _sample_env(db_path: Path, enc_key: str) -> dict[str, str]:
    return {
        "APP_ENV": "development",
        "APP_TIMEZONE": "Asia/Kolkata",
        "SQLITE_DB_PATH": str(db_path),
        "LINKEDIN_CLIENT_ID": "test-client-id-123",
        "LINKEDIN_CLIENT_SECRET": "super-secret-linkedin-value-xyz",
        "LINKEDIN_REDIRECT_URI": "https://dev-tunnel.example.com/auth/linkedin/callback",
        "LINKEDIN_SCOPES": "openid profile w_member_social",
        "LINKEDIN_API_VERSION": "202611",
        "TOKEN_ENCRYPTION_KEY": enc_key,
        "DASHBOARD_SECRET_KEY": "super-secret-flask-session-key",
        "DASHBOARD_ADMIN_USER": "aarya",
        "DASHBOARD_ADMIN_PASSWORD_HASH": "scrypt:32768:8:1$salt$hashvalue",
    }


class TestConfig(unittest.TestCase):
    def test_valid_config_and_secret_redaction(self) -> None:
        with tempfile.TemporaryDirectory() as tmpdir:
            db_path = Path(tmpdir) / "linkedin_agent.db"
            key = generate_encryption_key()
            env = _sample_env(db_path, key)
            cfg = load_config(env_file=None, environ=env, require_secrets=True)

            self.assertIsInstance(cfg, BackendConfig)
            self.assertEqual(cfg.app_timezone, "Asia/Kolkata")
            self.assertEqual(cfg.sqlite_db_path, db_path)
            self.assertEqual(cfg.linkedin_scopes, ("openid", "profile", "w_member_social"))
            self.assertEqual(DEFAULT_DB_PATH.name, "linkedin_agent.db")
            self.assertEqual(DEFAULT_DB_PATH.parent.name, "data")

            rendered = repr(cfg)
            summary_str = repr(cfg.redacted_summary())
            for secret in (
                env["LINKEDIN_CLIENT_SECRET"],
                env["TOKEN_ENCRYPTION_KEY"],
                env["DASHBOARD_SECRET_KEY"],
                env["DASHBOARD_ADMIN_PASSWORD_HASH"],
            ):
                self.assertNotIn(secret, rendered)
                self.assertNotIn(secret, summary_str)

    def test_redirect_uri_requires_https_and_non_loopback(self) -> None:
        bad_uris = [
            "",
            "http://example.com/callback",
            "https://localhost/callback",
            "https://127.0.0.1:8443/callback",
            "https://[::1]/callback",
            "https://0.0.0.0/callback",
            "https:///missing-host",
        ]
        for uri in bad_uris:
            with self.subTest(uri=uri):
                with self.assertRaises(ConfigError):
                    validate_redirect_uri(uri)

        self.assertEqual(
            validate_redirect_uri("https://staging.example.org/auth/linkedin/callback"),
            "https://staging.example.org/auth/linkedin/callback",
        )

    def test_timezone_validation(self) -> None:
        self.assertEqual(validate_timezone(""), "Asia/Kolkata")
        self.assertEqual(validate_timezone("Asia/Kolkata"), "Asia/Kolkata")
        with self.assertRaises(ConfigError):
            validate_timezone("Mars/Olympus_Mons")

    def test_missing_secrets_rejected_when_required(self) -> None:
        with self.assertRaises(ConfigError):
            load_config(
                env_file=None,
                environ={"LINKEDIN_REDIRECT_URI": "https://tunnel.example.com/cb"},
                require_secrets=True,
            )

    def test_load_from_env_file(self) -> None:
        with tempfile.TemporaryDirectory() as tmpdir:
            env_path = Path(tmpdir) / ".env.backend"
            key = generate_encryption_key()
            env = _sample_env(Path(tmpdir) / "agent.db", key)
            lines = [f"{k}={v}" for k, v in env.items()]
            env_path.write_text("\n".join(lines) + "\n", encoding="utf-8")

            cfg = load_config(env_file=env_path, environ={}, require_secrets=True)
            self.assertEqual(cfg.dashboard_admin_user, "aarya")
            self.assertEqual(cfg.linkedin_client_id, "test-client-id-123")


class TestTokenCipher(unittest.TestCase):
    def test_encrypt_decrypt_roundtrip_and_unique_nonces(self) -> None:
        key = generate_encryption_key()
        cipher = TokenCipher(key)
        self.assertNotIn(key, repr(cipher))

        c1 = cipher.encrypt("linkedin-access-token-abc", context="linkedin:access")
        c2 = cipher.encrypt("linkedin-access-token-abc", context="linkedin:access")
        self.assertNotEqual(c1, c2)
        self.assertTrue(c1.startswith("v1:"))
        self.assertEqual(cipher.decrypt(c1, context="linkedin:access"), "linkedin-access-token-abc")
        self.assertEqual(cipher.decrypt(c2, context="linkedin:access"), "linkedin-access-token-abc")

    def test_wrong_key_tamper_and_context_mismatch_rejected(self) -> None:
        cipher_a = TokenCipher(generate_encryption_key())
        cipher_b = TokenCipher(generate_encryption_key())
        token_enc = cipher_a.encrypt("secret-token", context="linkedin:access")

        with self.assertRaises(CryptoError):
            cipher_b.decrypt(token_enc, context="linkedin:access")

        with self.assertRaises(CryptoError):
            cipher_a.decrypt(token_enc, context="linkedin:refresh")

        prefix, nonce_b64, ct_b64 = token_enc.split(":")
        flipped = ("A" if ct_b64[0] != "A" else "B") + ct_b64[1:]
        with self.assertRaises(CryptoError):
            cipher_a.decrypt(f"{prefix}:{nonce_b64}:{flipped}", context="linkedin:access")

    def test_invalid_keys_and_empty_inputs_rejected(self) -> None:
        for bad_key in ("", "not-base64!", "c2hvcnQ="):
            with self.subTest(bad_key=bad_key):
                with self.assertRaises(CryptoError):
                    TokenCipher(bad_key)

        cipher = TokenCipher(generate_encryption_key())
        with self.assertRaises(CryptoError):
            cipher.encrypt("")
        with self.assertRaises(CryptoError):
            cipher.decrypt("bad-envelope")


class TestDatabase(unittest.TestCase):
    def test_schema_foreign_keys_rollback_and_audit_redaction(self) -> None:
        with tempfile.TemporaryDirectory() as tmpdir:
            db_path = Path(tmpdir) / "nested" / "linkedin_agent.db"
            db = Database(db_path)
            db.initialize()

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

            with db.read() as conn:
                fk_on = conn.execute("PRAGMA foreign_keys").fetchone()[0]
                self.assertEqual(fk_on, 1)

            with self.assertRaises(sqlite3.IntegrityError):
                with db.transaction() as conn:
                    conn.execute(
                        """
                        INSERT INTO content_versions (
                            draft_id, version_number, stage, content_text,
                            content_hash, created_by, created_at
                        )
                        VALUES (9999, 1, 'GENERATED', 'orphan', 'hash', 'test', '2026-12-13T00:00:00+00:00')
                        """
                    )

            with self.assertRaises(RuntimeError):
                with db.transaction() as conn:
                    db.write_audit(
                        conn,
                        event_type="tx.rollback_test",
                        actor="test",
                        entity_type="system",
                        entity_id="0",
                        details={"ok": True},
                    )
                    raise RuntimeError("Force rollback")

            with db.read() as conn:
                cnt = conn.execute(
                    "SELECT COUNT(*) FROM audit_log WHERE event_type = 'tx.rollback_test'"
                ).fetchone()[0]
                self.assertEqual(cnt, 0)

            sanitized = sanitize_details(
                {
                    "draft_id": 1,
                    "access_token": "raw-token",
                    "nested": {"client_secret": "raw-secret", "safe": "ok"},
                }
            )
            self.assertEqual(sanitized["draft_id"], 1)
            self.assertEqual(sanitized["access_token"], "[REDACTED]")
            self.assertEqual(sanitized["nested"]["client_secret"], "[REDACTED]")
            self.assertEqual(sanitized["nested"]["safe"], "ok")


class TestPostLifecycleService(unittest.TestCase):
    def setUp(self) -> None:
        self._tmpdir = tempfile.TemporaryDirectory()
        self.db = Database(Path(self._tmpdir.name) / "test.db")
        self.db.initialize()
        self.svc = PostLifecycleService(self.db)

    def tearDown(self) -> None:
        self._tmpdir.cleanup()

    def _prepare_pending_draft(self, text: str = "First humanized LinkedIn draft.") -> int:
        created = self.svc.create_draft(
            title="Test Post",
            topic="Engineering habits",
            target_audience="Engineering leads",
            content_text="Initial AI draft before humanization.",
            hook_text="Initial hook",
            cta_text="What worked for your team?",
            hashtags=["#Engineering"],
        )
        draft_id = created["draft_id"]
        self.svc.record_humanized(draft_id=draft_id, content_text=text)
        self.svc.record_quality_checked(
            draft_id=draft_id,
            audit_report={"passed": True, "score": 9},
            submit_for_approval=True,
        )
        return draft_id

    def test_full_happy_path_lifecycle_and_timezone_conversion(self) -> None:
        draft_id = self._prepare_pending_draft("Most postmortems fail at follow-through.")
        approved = self.svc.approve_draft(draft_id=draft_id, decided_by="aarya", note="Looks authentic.")
        self.assertEqual(approved["state"], "APPROVED")

        queued = self.svc.queue_approved_post(
            draft_id=draft_id,
            scheduled_for_local="2026-12-14T09:30:00",
            scheduled_timezone="Asia/Kolkata",
            actor="aarya",
        )
        self.assertEqual(queued["status"], "QUEUED")
        self.assertEqual(queued["scheduled_for_utc"], "2026-12-14T04:00:00+00:00")

        claimed = self.svc.claim_for_publish(queue_id=queued["queue_id"])
        self.assertEqual(
            claimed["approved_content_hash"],
            compute_content_hash("Most postmortems fail at follow-through."),
        )

        published = self.svc.record_publish_success(
            queue_id=queued["queue_id"],
            linkedin_post_urn="urn:li:share:1234567890",
            http_status=201,
        )
        self.assertEqual(published["status"], "PUBLISHED")

        with self.assertRaises(LifecycleError):
            self.svc.claim_for_publish(queue_id=queued["queue_id"])
        with self.assertRaises(LifecycleError):
            self.svc.queue_approved_post(
                draft_id=draft_id,
                scheduled_for_local="2026-12-15T09:30:00",
                actor="aarya",
            )

    def test_humanization_required_before_quality_check(self) -> None:
        created = self.svc.create_draft(content_text="Raw AI draft")
        with self.assertRaises(LifecycleError):
            self.svc.record_quality_checked(
                draft_id=created["draft_id"],
                audit_report={"passed": False},
            )

    def test_ai_agent_cannot_approve_reject_queue_or_cancel(self) -> None:
        draft_id = self._prepare_pending_draft()
        for ai_actor in ("ai", "ai_agent", "agent", "assistant", "llm", "model", ""):
            with self.subTest(actor=ai_actor):
                with self.assertRaises(AuthorizationError):
                    self.svc.approve_draft(draft_id=draft_id, decided_by=ai_actor)
                with self.assertRaises(AuthorizationError):
                    self.svc.reject_draft(draft_id=draft_id, decided_by=ai_actor)

        self.svc.approve_draft(draft_id=draft_id, decided_by="aarya")
        with self.assertRaises(AuthorizationError):
            self.svc.queue_approved_post(
                draft_id=draft_id,
                scheduled_for_local="2026-12-14T10:00:00",
                actor="ai_agent",
            )

    def test_edit_invalidates_approval_and_cancels_queued_item(self) -> None:
        draft_id = self._prepare_pending_draft("Version A")
        self.svc.approve_draft(draft_id=draft_id, decided_by="aarya")
        queued = self.svc.queue_approved_post(
            draft_id=draft_id,
            scheduled_for_local="2026-12-14T11:00:00",
            actor="aarya",
        )

        edited = self.svc.edit_draft(
            draft_id=draft_id,
            new_content_text="Version B edited by owner",
            edited_by="aarya",
        )
        self.assertEqual(edited["state"], "EDITED")
        self.assertEqual(edited["invalidated_approvals"], 1)
        self.assertEqual(edited["cancelled_queue_items"], 1)

        with self.assertRaises(LifecycleError):
            self.svc.claim_for_publish(queue_id=queued["queue_id"])

        with self.assertRaises(LifecycleError):
            self.svc.queue_approved_post(
                draft_id=draft_id,
                scheduled_for_local="2026-12-14T12:00:00",
                actor="aarya",
            )

        self.svc.approve_draft(draft_id=draft_id, decided_by="aarya", note="Re-approved after edit.")
        requeued = self.svc.queue_approved_post(
            draft_id=draft_id,
            scheduled_for_local="2026-12-14T12:00:00",
            actor="aarya",
        )
        claimed = self.svc.claim_for_publish(queue_id=requeued["queue_id"])
        self.assertEqual(claimed["content_text"], "Version B edited by owner")

    def test_hash_tampering_blocks_publication(self) -> None:
        draft_id = self._prepare_pending_draft("Approved immutable copy")
        approved = self.svc.approve_draft(draft_id=draft_id, decided_by="aarya")
        queued = self.svc.queue_approved_post(
            draft_id=draft_id,
            scheduled_for_local="2026-12-14T15:00:00",
            actor="aarya",
        )

        with self.db.transaction() as conn:
            conn.execute(
                "UPDATE content_versions SET content_text = 'Tampered copy' WHERE id = ?",
                (approved["version_id"],),
            )

        with self.assertRaises(LifecycleError):
            self.svc.claim_for_publish(queue_id=queued["queue_id"])

    def test_ambiguous_timeout_prevents_blind_auto_retry(self) -> None:
        draft_id = self._prepare_pending_draft("Timeout resilience test")
        self.svc.approve_draft(draft_id=draft_id, decided_by="aarya")
        queued = self.svc.queue_approved_post(
            draft_id=draft_id,
            scheduled_for_local="2026-12-14T16:00:00",
            actor="aarya",
        )
        self.svc.claim_for_publish(queue_id=queued["queue_id"])

        timeout_res = self.svc.record_ambiguous_timeout(
            queue_id=queued["queue_id"],
            error_message="Read timed out waiting for LinkedIn /rest/posts response",
        )
        self.assertEqual(timeout_res["status"], "AMBIGUOUS_TIMEOUT")

        with self.assertRaises(LifecycleError):
            self.svc.claim_for_publish(queue_id=queued["queue_id"])

        with self.db.read() as conn:
            attempt = conn.execute(
                "SELECT is_ambiguous, retryable FROM publish_attempts WHERE queue_id = ?",
                (queued["queue_id"],),
            ).fetchone()
            self.assertEqual(attempt["is_ambiguous"], 1)
            self.assertEqual(attempt["retryable"], 0)

    def test_cancel_and_reject_behaviors(self) -> None:
        draft_id = self._prepare_pending_draft("Cancel test post")
        self.svc.approve_draft(draft_id=draft_id, decided_by="aarya")
        queued = self.svc.queue_approved_post(
            draft_id=draft_id,
            scheduled_for_local="2026-12-14T17:00:00",
            actor="aarya",
        )
        cancelled = self.svc.cancel_queued_post(queue_id=queued["queue_id"], actor="aarya")
        self.assertEqual(cancelled["status"], "CANCELLED")

        draft_2 = self._prepare_pending_draft("Reject test post")
        rejected = self.svc.reject_draft(draft_id=draft_2, decided_by="aarya", note="Off-topic")
        self.assertEqual(rejected["state"], "REJECTED")
        with self.assertRaises(LifecycleError):
            self.svc.queue_approved_post(
                draft_id=draft_2,
                scheduled_for_local="2026-12-14T18:00:00",
                actor="aarya",
            )

    def test_ist_to_utc_helper(self) -> None:
        self.assertEqual(
            to_utc_iso("2026-12-14T09:30:00", "Asia/Kolkata"),
            "2026-12-14T04:00:00+00:00",
        )


if __name__ == "__main__":
    unittest.main()
