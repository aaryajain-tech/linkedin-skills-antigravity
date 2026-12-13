"""Encrypted OAuth token lifecycle manager for personal LinkedIn connections.

Tokens are encrypted with AES-256-GCM before entering SQLite, keys remain
outside the database and Git, and plaintext tokens are strictly restricted to
trusted backend callers (never exposed to AI skills, logs, UI, or errors).
"""
from __future__ import annotations

from datetime import datetime, timedelta, timezone
from typing import Any, Optional

from .config import BackendConfig
from .crypto import TokenCipher
from .db import Database, utc_now_iso
from .oauth import (
    LinkedInOAuthClient,
    OAuthError,
    OAuthTokenBundle,
    PUBLISH_SCOPE,
    PermissionVerificationError,
    VerifiedMemberIdentity,
    assert_personal_scopes_only,
    parse_scope_string,
)

ACCESS_TOKEN_AAD_CONTEXT = "linkedin:access_token"
REFRESH_TOKEN_AAD_CONTEXT = "linkedin:refresh_token"
EXPIRY_SAFETY_SKEW_SECONDS = 60

_AI_ACTORS = frozenset({"ai", "ai_agent", "agent", "assistant", "llm", "model"})


class TokenManagerError(RuntimeError):
    """Base error for token lifecycle operations (never contains token values)."""


class TokenAccessDeniedError(PermissionError):
    """Raised when an untrusted or AI actor requests backend OAuth credentials."""


class ReauthorizationRequiredError(TokenManagerError):
    """Raised when the connection is disconnected/expired and OAuth reauth is needed."""


def _utc_now(now: Optional[datetime] = None) -> datetime:
    if now is None:
        return datetime.now(timezone.utc)
    if now.tzinfo is None:
        return now.replace(tzinfo=timezone.utc)
    return now.astimezone(timezone.utc)


def _iso_after(seconds: int, *, base: Optional[datetime] = None) -> str:
    return (_utc_now(base) + timedelta(seconds=max(0, int(seconds)))).isoformat(timespec="seconds")


def _parse_iso_utc(raw: Optional[str]) -> Optional[datetime]:
    if not raw:
        return None
    dt = datetime.fromisoformat(raw)
    if dt.tzinfo is None:
        return dt.replace(tzinfo=timezone.utc)
    return dt.astimezone(timezone.utc)


def _assert_not_ai_actor(actor: str) -> str:
    cleaned = (actor or "").strip()
    if not cleaned or cleaned.lower() in _AI_ACTORS:
        raise TokenAccessDeniedError(
            "OAuth tokens are backend-only and are never accessible to AI agents or content skills."
        )
    return cleaned


class TokenManager:
    """Manages encrypted OAuth token persistence, expiry, refresh, and disconnect."""

    def __init__(
        self,
        config: BackendConfig,
        db: Database,
        oauth_client: Optional[LinkedInOAuthClient] = None,
    ):
        self.config = config
        self.db = db
        self.oauth_client = oauth_client
        self._cipher = TokenCipher(config.token_encryption_key)

    def __repr__(self) -> str:
        return "TokenManager(provider='linkedin', encryption='AES-256-GCM')"

    def connect_from_callback(
        self,
        query_params: dict[str, str] | Any,
        *,
        observed_redirect_uri: Optional[str] = None,
        now: Optional[datetime] = None,
        actor: str = "owner",
    ) -> dict[str, Any]:
        """Run OAuth callback exchange + verification and persist encrypted tokens."""
        trusted_actor = _assert_not_ai_actor(actor)
        if self.oauth_client is None:
            raise TokenManagerError("OAuth client is required to handle callbacks.")

        ref_dt = _utc_now(now)
        bundle, identity = self.oauth_client.complete_authorization_callback(
            query_params,
            observed_redirect_uri=observed_redirect_uri,
            now_ts=int(ref_dt.timestamp()),
        )
        return self.store_connection(bundle=bundle, identity=identity, now=ref_dt, actor=trusted_actor)

    def store_connection(
        self,
        *,
        bundle: OAuthTokenBundle,
        identity: VerifiedMemberIdentity,
        now: Optional[datetime] = None,
        actor: str = "owner",
    ) -> dict[str, Any]:
        """Encrypt tokens before storing the verified personal LinkedIn connection."""
        trusted_actor = _assert_not_ai_actor(actor)
        if not identity.member_urn.startswith("urn:li:person:"):
            raise TokenManagerError("Only personal LinkedIn profile URNs (urn:li:person:*) are permitted.")
        assert_personal_scopes_only(bundle.granted_scopes)

        ref_dt = _utc_now(now)
        now_iso = ref_dt.isoformat(timespec="seconds")
        access_exp_iso = _iso_after(bundle.expires_in, base=ref_dt)
        enc_access = self._cipher.encrypt(bundle.access_token, context=ACCESS_TOKEN_AAD_CONTEXT)

        enc_refresh: Optional[str] = None
        refresh_exp_iso: Optional[str] = None
        if bundle.refresh_token:
            enc_refresh = self._cipher.encrypt(bundle.refresh_token, context=REFRESH_TOKEN_AAD_CONTEXT)
            if bundle.refresh_token_expires_in:
                refresh_exp_iso = _iso_after(bundle.refresh_token_expires_in, base=ref_dt)

        scopes_str = " ".join(bundle.granted_scopes)
        verified_int = 1 if (bundle.permissions_verified and PUBLISH_SCOPE in bundle.granted_scopes) else 0

        with self.db.transaction() as conn:
            conn.execute(
                """
                INSERT INTO oauth_connections (
                    provider, member_sub, member_urn, display_name, granted_scopes,
                    permissions_verified, encrypted_access_token, access_token_expires_at,
                    encrypted_refresh_token, refresh_token_expires_at, status,
                    connected_at, updated_at
                )
                VALUES ('linkedin', ?, ?, ?, ?, ?, ?, ?, ?, ?, 'CONNECTED', ?, ?)
                ON CONFLICT(provider) DO UPDATE SET
                    member_sub = excluded.member_sub,
                    member_urn = excluded.member_urn,
                    display_name = excluded.display_name,
                    granted_scopes = excluded.granted_scopes,
                    permissions_verified = excluded.permissions_verified,
                    encrypted_access_token = excluded.encrypted_access_token,
                    access_token_expires_at = excluded.access_token_expires_at,
                    encrypted_refresh_token = excluded.encrypted_refresh_token,
                    refresh_token_expires_at = excluded.refresh_token_expires_at,
                    status = 'CONNECTED',
                    connected_at = excluded.connected_at,
                    updated_at = excluded.updated_at
                """,
                (
                    identity.member_sub,
                    identity.member_urn,
                    identity.display_name,
                    scopes_str,
                    verified_int,
                    enc_access,
                    access_exp_iso,
                    enc_refresh,
                    refresh_exp_iso,
                    now_iso,
                    now_iso,
                ),
            )
            self.db.write_audit(
                conn,
                event_type="oauth.connected",
                actor=trusted_actor,
                entity_type="oauth_connection",
                entity_id="linkedin",
                details={
                    "member_urn": identity.member_urn,
                    "granted_scopes": list(bundle.granted_scopes),
                    "permissions_verified": bool(verified_int),
                    "refresh_token_supported": bool(enc_refresh),
                    "access_token_expires_at": access_exp_iso,
                },
            )

        return self.get_connection_status(now=ref_dt)

    def get_connection_status(self, *, now: Optional[datetime] = None) -> dict[str, Any]:
        """Return safe connection metadata for UI/status views without reading tokens."""
        ref_dt = _utc_now(now)
        with self.db.read() as conn:
            row = conn.execute(
                """
                SELECT
                    provider, member_sub, member_urn, display_name, granted_scopes,
                    permissions_verified, access_token_expires_at, refresh_token_expires_at,
                    status, connected_at, updated_at,
                    (encrypted_access_token IS NOT NULL) AS has_access_token,
                    (encrypted_refresh_token IS NOT NULL) AS has_refresh_token
                FROM oauth_connections
                WHERE provider = 'linkedin'
                """
            ).fetchone()

        if not row:
            return {
                "provider": "linkedin",
                "status": "DISCONNECTED",
                "member_sub": "",
                "member_urn": "",
                "display_name": "",
                "granted_scopes": (),
                "permissions_verified": False,
                "refresh_token_supported": False,
                "access_token_expires_at": None,
                "refresh_token_expires_at": None,
                "is_access_token_expired": True,
                "connected_at": None,
                "updated_at": None,
            }

        scopes = parse_scope_string(row["granted_scopes"])
        exp_dt = _parse_iso_utc(row["access_token_expires_at"])
        is_expired = exp_dt is None or (ref_dt + timedelta(seconds=EXPIRY_SAFETY_SKEW_SECONDS) >= exp_dt)

        return {
            "provider": row["provider"],
            "status": row["status"],
            "member_sub": row["member_sub"],
            "member_urn": row["member_urn"],
            "display_name": row["display_name"],
            "granted_scopes": scopes,
            "permissions_verified": bool(row["permissions_verified"] == 1 and PUBLISH_SCOPE in scopes),
            "refresh_token_supported": bool(row["has_refresh_token"]),
            "has_access_token": bool(row["has_access_token"]),
            "access_token_expires_at": row["access_token_expires_at"],
            "refresh_token_expires_at": row["refresh_token_expires_at"],
            "is_access_token_expired": is_expired,
            "connected_at": row["connected_at"],
            "updated_at": row["updated_at"],
        }

    def get_publish_access_token(
        self,
        *,
        actor: str = "backend_publisher",
        now: Optional[datetime] = None,
    ) -> tuple[str, dict[str, Any]]:
        """Decrypt a valid personal-profile access token for trusted backend use only."""
        _assert_not_ai_actor(actor)
        ref_dt = _utc_now(now)

        with self.db.read() as conn:
            row = conn.execute(
                "SELECT * FROM oauth_connections WHERE provider = 'linkedin'"
            ).fetchone()

        if not row or row["status"] != "CONNECTED" or not row["encrypted_access_token"]:
            raise ReauthorizationRequiredError(
                "LinkedIn account is not connected; owner authorization is required."
            )

        member_urn = str(row["member_urn"] or "")
        if not member_urn.startswith("urn:li:person:"):
            raise TokenManagerError("Invalid author URN; only personal profiles are supported.")

        granted_scopes = parse_scope_string(row["granted_scopes"])
        assert_personal_scopes_only(granted_scopes)
        if row["permissions_verified"] != 1 or PUBLISH_SCOPE not in granted_scopes:
            raise PermissionVerificationError(
                f"LinkedIn permission '{PUBLISH_SCOPE}' was not granted; reauthorization with publishing permission is required."
            )

        exp_dt = _parse_iso_utc(row["access_token_expires_at"])
        needs_refresh = exp_dt is None or (ref_dt + timedelta(seconds=EXPIRY_SAFETY_SKEW_SECONDS) >= exp_dt)

        if not needs_refresh:
            access_token = self._cipher.decrypt(
                row["encrypted_access_token"], context=ACCESS_TOKEN_AAD_CONTEXT
            )
            return access_token, {
                "member_sub": row["member_sub"],
                "member_urn": member_urn,
                "display_name": row["display_name"],
                "granted_scopes": granted_scopes,
            }

        return self._handle_expired_token(row=row, existing_scopes=granted_scopes, ref_dt=ref_dt, actor=actor)

    def _handle_expired_token(
        self,
        *,
        row: Any,
        existing_scopes: tuple[str, ...],
        ref_dt: datetime,
        actor: str,
    ) -> tuple[str, dict[str, Any]]:
        now_iso = ref_dt.isoformat(timespec="seconds")
        enc_refresh = row["encrypted_refresh_token"]
        if not enc_refresh:
            with self.db.transaction() as conn:
                conn.execute(
                    """
                    UPDATE oauth_connections
                    SET status = 'EXPIRED', encrypted_access_token = NULL, updated_at = ?
                    WHERE provider = 'linkedin'
                    """,
                    (now_iso,),
                )
                self.db.write_audit(
                    conn,
                    event_type="oauth.token_expired_reauth_required",
                    actor=actor,
                    entity_type="oauth_connection",
                    entity_id="linkedin",
                    details={"reason": "no_refresh_token_granted"},
                )
            raise ReauthorizationRequiredError(
                "LinkedIn access token expired and no refresh token was granted; reauthorization is required."
            )

        refresh_exp_dt = _parse_iso_utc(row["refresh_token_expires_at"])
        if refresh_exp_dt is not None and ref_dt >= refresh_exp_dt:
            with self.db.transaction() as conn:
                conn.execute(
                    """
                    UPDATE oauth_connections
                    SET status = 'EXPIRED', encrypted_access_token = NULL,
                        encrypted_refresh_token = NULL, updated_at = ?
                    WHERE provider = 'linkedin'
                    """,
                    (now_iso,),
                )
                self.db.write_audit(
                    conn,
                    event_type="oauth.refresh_token_expired",
                    actor=actor,
                    entity_type="oauth_connection",
                    entity_id="linkedin",
                    details={"reason": "refresh_token_expired"},
                )
            raise ReauthorizationRequiredError(
                "LinkedIn refresh token has expired; owner reauthorization is required."
            )

        if self.oauth_client is None:
            raise ReauthorizationRequiredError("OAuth client is unavailable for token refresh.")

        raw_refresh = self._cipher.decrypt(enc_refresh, context=REFRESH_TOKEN_AAD_CONTEXT)
        try:
            refreshed = self.oauth_client.refresh_access_token(refresh_token=raw_refresh)
        except OAuthError as exc:
            with self.db.transaction() as conn:
                conn.execute(
                    """
                    UPDATE oauth_connections
                    SET status = 'EXPIRED', encrypted_access_token = NULL,
                        encrypted_refresh_token = NULL, updated_at = ?
                    WHERE provider = 'linkedin'
                    """,
                    (now_iso,),
                )
                self.db.write_audit(
                    conn,
                    event_type="oauth.refresh_failed",
                    actor=actor,
                    entity_type="oauth_connection",
                    entity_id="linkedin",
                    details={"error": str(exc)},
                )
            raise ReauthorizationRequiredError(
                "LinkedIn token refresh failed; owner reauthorization is required."
            ) from exc

        effective_scopes = refreshed.granted_scopes or existing_scopes
        if PUBLISH_SCOPE not in effective_scopes:
            with self.db.transaction() as conn:
                conn.execute(
                    """
                    UPDATE oauth_connections
                    SET status = 'EXPIRED', encrypted_access_token = NULL,
                        permissions_verified = 0, updated_at = ?
                    WHERE provider = 'linkedin'
                    """,
                    (now_iso,),
                )
            raise PermissionVerificationError(
                "Refreshed token no longer includes publishing permission; reauthorization required."
            )

        new_enc_access = self._cipher.encrypt(refreshed.access_token, context=ACCESS_TOKEN_AAD_CONTEXT)
        new_access_exp = _iso_after(refreshed.expires_in, base=ref_dt)
        new_enc_refresh = (
            self._cipher.encrypt(refreshed.refresh_token, context=REFRESH_TOKEN_AAD_CONTEXT)
            if refreshed.refresh_token
            else enc_refresh
        )
        new_refresh_exp = (
            _iso_after(refreshed.refresh_token_expires_in, base=ref_dt)
            if refreshed.refresh_token_expires_in
            else row["refresh_token_expires_at"]
        )

        with self.db.transaction() as conn:
            conn.execute(
                """
                UPDATE oauth_connections
                SET encrypted_access_token = ?, access_token_expires_at = ?,
                    encrypted_refresh_token = ?, refresh_token_expires_at = ?,
                    granted_scopes = ?, permissions_verified = 1,
                    status = 'CONNECTED', updated_at = ?
                WHERE provider = 'linkedin'
                """,
                (
                    new_enc_access,
                    new_access_exp,
                    new_enc_refresh,
                    new_refresh_exp,
                    " ".join(effective_scopes),
                    now_iso,
                ),
            )
            self.db.write_audit(
                conn,
                event_type="oauth.token_refreshed",
                actor=actor,
                entity_type="oauth_connection",
                entity_id="linkedin",
                details={"access_token_expires_at": new_access_exp},
            )

        return refreshed.access_token, {
            "member_sub": row["member_sub"],
            "member_urn": row["member_urn"],
            "display_name": row["display_name"],
            "granted_scopes": effective_scopes,
        }

    def disconnect(self, *, actor: str = "owner") -> dict[str, Any]:
        """Invalidate local connection and wipe encrypted OAuth credentials."""
        trusted_actor = _assert_not_ai_actor(actor)
        now_iso = utc_now_iso()

        # LinkedIn 3-legged OAuth does not offer a standard self-serve revocation endpoint,
        # so local invalidation and credential erasure are mandatory.
        with self.db.transaction() as conn:
            existing = conn.execute(
                "SELECT member_urn FROM oauth_connections WHERE provider = 'linkedin'"
            ).fetchone()
            if existing:
                conn.execute(
                    """
                    UPDATE oauth_connections
                    SET encrypted_access_token = NULL,
                        access_token_expires_at = NULL,
                        encrypted_refresh_token = NULL,
                        refresh_token_expires_at = NULL,
                        granted_scopes = '',
                        permissions_verified = 0,
                        status = 'DISCONNECTED',
                        updated_at = ?
                    WHERE provider = 'linkedin'
                    """,
                    (now_iso,),
                )
            self.db.write_audit(
                conn,
                event_type="oauth.disconnected",
                actor=trusted_actor,
                entity_type="oauth_connection",
                entity_id="linkedin",
                details={"had_connection": bool(existing)},
            )
        return self.get_connection_status()
