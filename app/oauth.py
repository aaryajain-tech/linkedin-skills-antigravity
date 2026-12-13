"""Official LinkedIn OAuth 2.0 Authorization Code client and state verification.

Implements 3-legged OAuth for personal LinkedIn profiles only:
- HTTPS, non-loopback redirect URI enforcement
- HMAC-SHA256 signed, TTL-bound, single-use CSRF state validation
- Authorization code exchange via https://www.linkedin.com/oauth/v2/accessToken
- Token introspection via https://www.linkedin.com/oauth/v2/introspectToken
- Authenticated member verification via https://api.linkedin.com/v2/userinfo
- Explicit granted-scope recording (never assuming w_member_social)

Credentials, authorization codes, and tokens are never logged or exposed in
errors.
"""
from __future__ import annotations

import base64
from dataclasses import dataclass
from datetime import datetime, timedelta, timezone
import hashlib
import hmac
import json
import secrets
import time
from typing import Any, Mapping, Optional
from urllib.parse import urlencode

import requests

from .config import BackendConfig, validate_redirect_uri
from .db import Database

AUTHORIZATION_URL = "https://www.linkedin.com/oauth/v2/authorization"
TOKEN_URL = "https://www.linkedin.com/oauth/v2/accessToken"
INTROSPECT_URL = "https://www.linkedin.com/oauth/v2/introspectToken"
USERINFO_URL = "https://api.linkedin.com/v2/userinfo"

PUBLISH_SCOPE = "w_member_social"
DISALLOWED_ORGANIZATION_SCOPES = frozenset(
    {
        "w_organization_social",
        "rw_organization_admin",
        "r_organization_social",
        "r_organization_admin",
    }
)
DEFAULT_HTTP_TIMEOUT_SECONDS = 15
DEFAULT_STATE_TTL_SECONDS = 600


class OAuthError(RuntimeError):
    """Base error for LinkedIn OAuth failures (safe for logs/UI, never contains secrets)."""


class OAuthStateError(OAuthError):
    """Raised when OAuth state is missing, forged, expired, replayed, or mismatched."""


class OAuthCallbackError(OAuthError):
    """Raised when LinkedIn returns an authorization error or malformed callback."""


class IdentityVerificationError(OAuthError):
    """Raised when the authenticated personal LinkedIn profile cannot be verified."""


class PermissionVerificationError(OAuthError):
    """Raised when required personal publishing permissions are missing or disallowed."""


@dataclass(frozen=True)
class VerifiedMemberIdentity:
    """Verified LinkedIn personal member identity from /v2/userinfo."""

    member_sub: str
    member_urn: str
    display_name: str


@dataclass(frozen=True)
class OAuthTokenBundle:
    """Internal token response bundle (never serialize into logs, UI, or AI context)."""

    access_token: str
    expires_in: int
    refresh_token: Optional[str]
    refresh_token_expires_in: Optional[int]
    granted_scopes: tuple[str, ...]
    permissions_verified: bool

    def __repr__(self) -> str:
        return (
            "OAuthTokenBundle("
            f"expires_in={self.expires_in}, "
            f"has_refresh_token={bool(self.refresh_token)}, "
            f"granted_scopes={self.granted_scopes!r}, "
            f"permissions_verified={self.permissions_verified})"
        )


def parse_scope_string(raw: Optional[str]) -> tuple[str, ...]:
    """Normalize LinkedIn space- or comma-delimited scope strings cleanly."""
    if not raw:
        return ()
    tokens: list[str] = []
    for chunk in str(raw).replace(",", " ").split():
        cleaned = chunk.strip()
        if cleaned and cleaned not in tokens:
            tokens.append(cleaned)
    return tuple(tokens)


def assert_personal_scopes_only(scopes: tuple[str, ...]) -> None:
    """Enforce personal-profile-only scope policy (no organization/company scopes)."""
    disallowed = [s for s in scopes if s in DISALLOWED_ORGANIZATION_SCOPES]
    if disallowed:
        raise PermissionVerificationError(
            f"Company/organization scopes are disallowed in personal-profile mode: {', '.join(disallowed)}"
        )


def _b64u_encode(data: bytes) -> str:
    return base64.urlsafe_b64encode(data).rstrip(b"=").decode("ascii")


def _b64u_decode(text: str) -> bytes:
    padding = "=" * (-len(text) % 4)
    return base64.urlsafe_b64decode((text + padding).encode("ascii"))


def _safe_error_snippet(text: str, limit: int = 160) -> str:
    compact = " ".join((text or "").split())
    if len(compact) <= limit:
        return compact
    return compact[:limit] + "..."


class StateTokenManager:
    """HMAC-SHA256 signed, TTL-checked, single-use OAuth state validator."""

    _VERSION = "v1"

    def __init__(self, signing_secret: str, db: Database):
        cleaned = (signing_secret or "").strip()
        if not cleaned:
            raise OAuthStateError("State signing secret cannot be empty.")
        self._key = cleaned.encode("utf-8")
        self._db = db

    def issue(
        self,
        *,
        redirect_uri: str,
        ttl_seconds: int = DEFAULT_STATE_TTL_SECONDS,
        now_ts: Optional[int] = None,
    ) -> str:
        if ttl_seconds <= 0 or ttl_seconds > 3600:
            raise OAuthStateError("OAuth state TTL must be between 1 and 3600 seconds.")
        issued_at = int(now_ts if now_ts is not None else time.time())
        payload = {
            "nonce": secrets.token_urlsafe(24),
            "iat": issued_at,
            "exp": issued_at + int(ttl_seconds),
            "redirect_uri": redirect_uri,
        }
        encoded_payload = _b64u_encode(
            json.dumps(payload, separators=(",", ":"), sort_keys=True).encode("utf-8")
        )
        sig = hmac.new(self._key, encoded_payload.encode("ascii"), hashlib.sha256).digest()
        return f"{self._VERSION}.{encoded_payload}.{_b64u_encode(sig)}"

    def verify_and_consume(
        self,
        state: Optional[str],
        *,
        expected_redirect_uri: str,
        now_ts: Optional[int] = None,
    ) -> str:
        raw = (state or "").strip()
        parts = raw.split(".")
        if len(parts) != 3 or parts[0] != self._VERSION:
            raise OAuthStateError("Missing or malformed OAuth state parameter.")

        _, encoded_payload, encoded_sig = parts
        expected_sig = hmac.new(self._key, encoded_payload.encode("ascii"), hashlib.sha256).digest()
        try:
            provided_sig = _b64u_decode(encoded_sig)
        except (ValueError, UnicodeEncodeError) as exc:
            raise OAuthStateError("Invalid OAuth state signature encoding.") from exc

        if not hmac.compare_digest(provided_sig, expected_sig):
            raise OAuthStateError("OAuth state signature verification failed (possible CSRF).")

        try:
            payload = json.loads(_b64u_decode(encoded_payload).decode("utf-8"))
        except (ValueError, UnicodeDecodeError) as exc:
            raise OAuthStateError("Corrupted OAuth state payload.") from exc

        if not isinstance(payload, dict):
            raise OAuthStateError("Invalid OAuth state payload structure.")

        nonce = str(payload.get("nonce") or "").strip()
        if not nonce:
            raise OAuthStateError("OAuth state missing nonce.")

        if payload.get("redirect_uri") != expected_redirect_uri:
            raise OAuthStateError("OAuth state redirect_uri mismatch.")

        current_ts = int(now_ts if now_ts is not None else time.time())
        exp = payload.get("exp")
        if not isinstance(exp, int) or current_ts > exp:
            raise OAuthStateError("OAuth state has expired; restart authorization.")

        nonce_hash = hashlib.sha256(nonce.encode("utf-8")).hexdigest()
        with self._db.transaction() as conn:
            already = conn.execute(
                """
                SELECT id FROM audit_log
                WHERE event_type = 'oauth.state_consumed' AND entity_id = ?
                LIMIT 1
                """,
                (nonce_hash,),
            ).fetchone()
            if already:
                raise OAuthStateError("OAuth state has already been consumed (replay blocked).")
            self._db.write_audit(
                conn,
                event_type="oauth.state_consumed",
                actor="oauth_callback",
                entity_type="oauth_state",
                entity_id=nonce_hash,
                details={"exp": exp},
            )
        return nonce_hash


class LinkedInOAuthClient:
    """Official LinkedIn 3-legged OAuth 2.0 client for personal profiles."""

    def __init__(
        self,
        config: BackendConfig,
        db: Database,
        *,
        http_session: Optional[requests.Session] = None,
        timeout_seconds: int = DEFAULT_HTTP_TIMEOUT_SECONDS,
    ):
        self.config = config
        self.db = db
        self.http_session = http_session or requests.Session()
        self.timeout_seconds = timeout_seconds
        self.state_manager = StateTokenManager(config.dashboard_secret_key, db)

    def __repr__(self) -> str:
        return (
            "LinkedInOAuthClient("
            f"redirect_uri={self.config.linkedin_redirect_uri!r}, "
            f"scopes={self.config.linkedin_scopes!r})"
        )

    def build_authorization_url(self, *, ttl_seconds: int = DEFAULT_STATE_TTL_SECONDS) -> tuple[str, str]:
        """Generate an HTTPS LinkedIn authorization URL and signed CSRF state."""
        redirect_uri = validate_redirect_uri(self.config.linkedin_redirect_uri)
        assert_personal_scopes_only(self.config.linkedin_scopes)

        state = self.state_manager.issue(redirect_uri=redirect_uri, ttl_seconds=ttl_seconds)
        query = urlencode(
            {
                "response_type": "code",
                "client_id": self.config.linkedin_client_id,
                "redirect_uri": redirect_uri,
                "state": state,
                "scope": " ".join(self.config.linkedin_scopes),
            }
        )
        url = f"{AUTHORIZATION_URL}?{query}"

        with self.db.transaction() as conn:
            self.db.write_audit(
                conn,
                event_type="oauth.authorization_started",
                actor="owner",
                entity_type="oauth_connection",
                entity_id="linkedin",
                details={"redirect_uri": redirect_uri, "requested_scopes": list(self.config.linkedin_scopes)},
            )
        return url, state

    def complete_authorization_callback(
        self,
        query_params: Mapping[str, str],
        *,
        observed_redirect_uri: Optional[str] = None,
        now_ts: Optional[int] = None,
    ) -> tuple[OAuthTokenBundle, VerifiedMemberIdentity]:
        """Validate callback, exchange code, verify identity, and inspect granted scopes."""
        expected_redirect = validate_redirect_uri(self.config.linkedin_redirect_uri)
        if observed_redirect_uri is not None and observed_redirect_uri != expected_redirect:
            raise OAuthStateError("Callback redirect URI does not match configured HTTPS callback.")

        # Validate CSRF state before processing errors or exchanging authorization codes.
        self.state_manager.verify_and_consume(
            query_params.get("state"),
            expected_redirect_uri=expected_redirect,
            now_ts=now_ts,
        )

        error_code = (query_params.get("error") or "").strip()
        if error_code:
            desc = _safe_error_snippet(query_params.get("error_description") or "")
            with self.db.transaction() as conn:
                self.db.write_audit(
                    conn,
                    event_type="oauth.callback_denied",
                    actor="oauth_callback",
                    entity_type="oauth_connection",
                    entity_id="linkedin",
                    details={"error": error_code, "error_description": desc},
                )
            raise OAuthCallbackError(f"LinkedIn authorization did not succeed ({error_code}).")

        code = (query_params.get("code") or "").strip()
        if not code:
            raise OAuthCallbackError("OAuth callback is missing the authorization code.")

        token_payload = self._exchange_code_for_token(code=code, redirect_uri=expected_redirect)
        access_token = str(token_payload.get("access_token") or "").strip()
        expires_in = token_payload.get("expires_in")
        if not access_token or not isinstance(expires_in, int) or expires_in <= 0:
            raise OAuthError("LinkedIn token response lacked a valid access token or expires_in.")

        raw_refresh = token_payload.get("refresh_token")
        refresh_token = str(raw_refresh).strip() if isinstance(raw_refresh, str) and raw_refresh.strip() else None
        raw_refresh_exp = token_payload.get("refresh_token_expires_in")
        refresh_expires_in = (
            int(raw_refresh_exp) if isinstance(raw_refresh_exp, int) and raw_refresh_exp > 0 else None
        )
        if refresh_token is None:
            refresh_expires_in = None

        token_response_scopes = parse_scope_string(token_payload.get("scope"))
        introspected = self.introspect_token(access_token)
        if introspected is not None:
            if introspected.get("active") is False:
                raise OAuthError("LinkedIn token introspection reported the token is inactive.")
            introspected_scopes = parse_scope_string(introspected.get("scope"))
            granted_scopes = introspected_scopes or token_response_scopes
        else:
            granted_scopes = token_response_scopes

        assert_personal_scopes_only(granted_scopes)
        identity = self.verify_member_identity(access_token)
        permissions_verified = PUBLISH_SCOPE in granted_scopes

        bundle = OAuthTokenBundle(
            access_token=access_token,
            expires_in=expires_in,
            refresh_token=refresh_token,
            refresh_token_expires_in=refresh_expires_in,
            granted_scopes=granted_scopes,
            permissions_verified=permissions_verified,
        )
        return bundle, identity

    def _exchange_code_for_token(self, *, code: str, redirect_uri: str) -> dict[str, Any]:
        try:
            resp = self.http_session.post(
                TOKEN_URL,
                data={
                    "grant_type": "authorization_code",
                    "code": code,
                    "redirect_uri": redirect_uri,
                    "client_id": self.config.linkedin_client_id,
                    "client_secret": self.config.linkedin_client_secret,
                },
                headers={"Content-Type": "application/x-www-form-urlencoded", "Accept": "application/json"},
                timeout=self.timeout_seconds,
            )
        except requests.RequestException as exc:
            raise OAuthError("Network failure while exchanging LinkedIn authorization code.") from exc

        if resp.status_code != 200:
            err_label = self._extract_safe_error_label(resp)
            raise OAuthError(f"LinkedIn token exchange failed (HTTP {resp.status_code}{err_label}).")

        try:
            data = resp.json()
        except ValueError as exc:
            raise OAuthError("LinkedIn token endpoint returned invalid JSON.") from exc
        if not isinstance(data, dict):
            raise OAuthError("LinkedIn token response was not a JSON object.")
        return data

    def introspect_token(self, token: str) -> Optional[dict[str, Any]]:
        """Query /oauth/v2/introspectToken to verify active status and granted scopes."""
        try:
            resp = self.http_session.post(
                INTROSPECT_URL,
                data={
                    "client_id": self.config.linkedin_client_id,
                    "client_secret": self.config.linkedin_client_secret,
                    "token": token,
                },
                headers={"Content-Type": "application/x-www-form-urlencoded", "Accept": "application/json"},
                timeout=self.timeout_seconds,
            )
        except requests.RequestException:
            return None

        if resp.status_code != 200:
            return None
        try:
            data = resp.json()
        except ValueError:
            return None
        return data if isinstance(data, dict) else None

    def verify_member_identity(self, access_token: str) -> VerifiedMemberIdentity:
        """Verify authenticated personal LinkedIn identity via /v2/userinfo."""
        try:
            resp = self.http_session.get(
                USERINFO_URL,
                headers={"Authorization": f"Bearer {access_token}", "Accept": "application/json"},
                timeout=self.timeout_seconds,
            )
        except requests.RequestException as exc:
            raise IdentityVerificationError("Network failure while verifying LinkedIn member identity.") from exc

        if resp.status_code != 200:
            raise IdentityVerificationError(
                f"LinkedIn identity verification failed (HTTP {resp.status_code})."
            )

        try:
            data = resp.json()
        except ValueError as exc:
            raise IdentityVerificationError("LinkedIn userinfo response contained invalid JSON.") from exc
        if not isinstance(data, dict):
            raise IdentityVerificationError("LinkedIn userinfo response was not a JSON object.")

        raw_sub = str(data.get("sub") or "").strip()
        if not raw_sub:
            raise IdentityVerificationError("LinkedIn userinfo response missing member 'sub'.")
        if raw_sub.startswith("urn:li:organization:") or "organization" in raw_sub.lower():
            raise IdentityVerificationError("Organization identities are not supported; personal profile required.")

        clean_sub = raw_sub.removeprefix("urn:li:person:")
        if not clean_sub or any(ch.isspace() for ch in clean_sub):
            raise IdentityVerificationError("LinkedIn userinfo returned an invalid member identifier.")

        member_urn = f"urn:li:person:{clean_sub}"
        name = str(data.get("name") or "").strip()
        if not name:
            given = str(data.get("given_name") or "").strip()
            family = str(data.get("family_name") or "").strip()
            name = " ".join(part for part in (given, family) if part)

        return VerifiedMemberIdentity(
            member_sub=clean_sub,
            member_urn=member_urn,
            display_name=name,
        )

    def refresh_access_token(self, *, refresh_token: str) -> OAuthTokenBundle:
        """Refresh an expired access token only when refresh_token support was granted."""
        cleaned_refresh = (refresh_token or "").strip()
        if not cleaned_refresh:
            raise OAuthError("Cannot refresh without a refresh token.")

        try:
            resp = self.http_session.post(
                TOKEN_URL,
                data={
                    "grant_type": "refresh_token",
                    "refresh_token": cleaned_refresh,
                    "client_id": self.config.linkedin_client_id,
                    "client_secret": self.config.linkedin_client_secret,
                },
                headers={"Content-Type": "application/x-www-form-urlencoded", "Accept": "application/json"},
                timeout=self.timeout_seconds,
            )
        except requests.RequestException as exc:
            raise OAuthError("Network failure during LinkedIn token refresh.") from exc

        if resp.status_code != 200:
            err_label = self._extract_safe_error_label(resp)
            raise OAuthError(f"LinkedIn token refresh failed (HTTP {resp.status_code}{err_label}).")

        try:
            data = resp.json()
        except ValueError as exc:
            raise OAuthError("LinkedIn token refresh returned invalid JSON.") from exc
        if not isinstance(data, dict):
            raise OAuthError("LinkedIn token refresh payload was not a JSON object.")

        access_token = str(data.get("access_token") or "").strip()
        expires_in = data.get("expires_in")
        if not access_token or not isinstance(expires_in, int) or expires_in <= 0:
            raise OAuthError("LinkedIn refresh response missing access_token or expires_in.")

        raw_rot_refresh = data.get("refresh_token")
        rotated_refresh = (
            str(raw_rot_refresh).strip()
            if isinstance(raw_rot_refresh, str) and raw_rot_refresh.strip()
            else None
        )
        raw_rot_exp = data.get("refresh_token_expires_in")
        rotated_exp = int(raw_rot_exp) if isinstance(raw_rot_exp, int) and raw_rot_exp > 0 else None

        scopes = parse_scope_string(data.get("scope"))
        assert_personal_scopes_only(scopes)
        return OAuthTokenBundle(
            access_token=access_token,
            expires_in=expires_in,
            refresh_token=rotated_refresh,
            refresh_token_expires_in=rotated_exp,
            granted_scopes=scopes,
            permissions_verified=PUBLISH_SCOPE in scopes,
        )

    @staticmethod
    def _extract_safe_error_label(resp: requests.Response) -> str:
        try:
            body = resp.json()
        except ValueError:
            return ""
        if isinstance(body, dict) and body.get("error"):
            return f": {_safe_error_snippet(str(body.get('error')), 64)}"
        return ""
