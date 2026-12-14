"""Server-side session auth, login throttling, CSRF, and security headers (Stage 5).

Security invariants:
- Owner-only login; no public registration.
- Server-side sessions keyed by SHA-256(session_id) in memory + SQLite audit_log
  lifecycle events so logout/rotation invalidates old cookies persistently.
- Session rotation on every authentication prevents session fixation.
- Actor identity (`username`) is derived strictly from the validated server-side
  session, never from request form/JSON parameters.
- All state-changing requests require a session-bound HMAC CSRF token.
"""
from __future__ import annotations

from collections import deque
from dataclasses import dataclass
from datetime import datetime, timedelta, timezone
import hashlib
import hmac
import json
import secrets
import threading
import time
from typing import Any, Callable, Optional

from flask import Response, abort, g, redirect, request, url_for
from werkzeug.security import check_password_hash, generate_password_hash

from ..config import BackendConfig
from ..db import Database

SESSION_COOKIE_NAME = "li_agent_sid"
DEFAULT_SESSION_TTL_SECONDS = 8 * 3600
DEFAULT_LOGIN_MAX_FAILURES = 5
DEFAULT_LOGIN_WINDOW_SECONDS = 900
DEFAULT_LOGIN_LOCKOUT_SECONDS = 900

_AI_ACTORS = frozenset({"ai", "ai_agent", "agent", "assistant", "llm", "model"})
# Used solely to equalize timing when a login username does not exist.
_DUMMY_PW_HASH = generate_password_hash("dummy-timing-equalizer-never-used")


@dataclass(frozen=True)
class AuthenticatedSession:
    """Validated server-side session metadata (contains zero LinkedIn credentials)."""

    session_hash: str
    username: str
    csrf_token: str
    expires_at: datetime


class LoginThrottle:
    """Thread-safe sliding-window login brute-force protection."""

    def __init__(
        self,
        *,
        max_failures: int = DEFAULT_LOGIN_MAX_FAILURES,
        window_seconds: int = DEFAULT_LOGIN_WINDOW_SECONDS,
        lockout_seconds: int = DEFAULT_LOGIN_LOCKOUT_SECONDS,
    ):
        self.max_failures = max(1, int(max_failures))
        self.window_seconds = max(1, int(window_seconds))
        self.lockout_seconds = max(1, int(lockout_seconds))
        self._lock = threading.Lock()
        self._failures: dict[str, deque[float]] = {}
        self._locked_until: dict[str, float] = {}

    def _keys(self, client_ip: str, username: str) -> tuple[str, str]:
        ip = (client_ip or "unknown").strip()
        user = (username or "").strip().lower()
        return f"ip:{ip}", f"ip_user:{ip}:{user}"

    def check_allowed(self, client_ip: str, username: str, *, now_ts: Optional[float] = None) -> tuple[bool, int]:
        now = float(now_ts if now_ts is not None else time.time())
        with self._lock:
            max_wait = 0
            for key in self._keys(client_ip, username):
                until = self._locked_until.get(key, 0.0)
                if until > now:
                    max_wait = max(max_wait, int(until - now) + 1)
            if max_wait > 0:
                return False, max_wait
            return True, 0

    def record_failure(self, client_ip: str, username: str, *, now_ts: Optional[float] = None) -> tuple[bool, int]:
        """Record a failed attempt; returns `(is_now_locked, retry_after_seconds)`."""
        now = float(now_ts if now_ts is not None else time.time())
        cutoff = now - self.window_seconds
        now_locked = False

        with self._lock:
            for key in self._keys(client_ip, username):
                bucket = self._failures.setdefault(key, deque())
                while bucket and bucket[0] < cutoff:
                    bucket.popleft()
                bucket.append(now)
                if len(bucket) >= self.max_failures:
                    self._locked_until[key] = max(self._locked_until.get(key, 0.0), now + self.lockout_seconds)
                    now_locked = True
        return now_locked, self.lockout_seconds if now_locked else 0

    def record_success(self, client_ip: str, username: str) -> None:
        with self._lock:
            for key in self._keys(client_ip, username):
                self._failures.pop(key, None)
                self._locked_until.pop(key, None)


class ServerSessionManager:
    """Opaque-cookie server-side sessions with rotation, CSRF, and DB invalidation."""

    def __init__(
        self,
        config: BackendConfig,
        db: Database,
        *,
        session_ttl_seconds: int = DEFAULT_SESSION_TTL_SECONDS,
        force_secure_cookies: Optional[bool] = None,
    ):
        self.config = config
        self.db = db
        self.session_ttl_seconds = max(60, int(session_ttl_seconds))
        self.secure_cookies = (
            (config.app_env in ("staging", "production"))
            if force_secure_cookies is None
            else bool(force_secure_cookies)
        )
        self._signing_key = config.dashboard_secret_key.encode("utf-8")
        self._lock = threading.Lock()
        self._active: dict[str, AuthenticatedSession] = {}

    @staticmethod
    def hash_session_id(raw_sid: str) -> str:
        return hashlib.sha256(raw_sid.encode("utf-8")).hexdigest()

    def _derive_csrf(self, session_hash: str, csrf_salt: str) -> str:
        digest = hmac.new(
            self._signing_key,
            f"csrf:{session_hash}:{csrf_salt}".encode("utf-8"),
            hashlib.sha256,
        ).hexdigest()
        return digest

    def issue_login_csrf_token(self, *, now_ts: Optional[int] = None) -> str:
        ts = int(now_ts if now_ts is not None else time.time())
        nonce = secrets.token_urlsafe(16)
        payload = f"{ts}.{nonce}"
        sig = hmac.new(self._signing_key, f"login_csrf:{payload}".encode("utf-8"), hashlib.sha256).hexdigest()
        return f"{payload}.{sig}"

    def verify_login_csrf_token(self, token: Optional[str], *, now_ts: Optional[int] = None, max_age_seconds: int = 1800) -> bool:
        cleaned = (token or "").strip()
        parts = cleaned.split(".")
        if len(parts) != 3:
            return False
        ts_str, nonce, sig = parts
        if not ts_str.isdigit() or not nonce:
            return False
        payload = f"{ts_str}.{nonce}"
        expected = hmac.new(self._signing_key, f"login_csrf:{payload}".encode("utf-8"), hashlib.sha256).hexdigest()
        if not hmac.compare_digest(sig, expected):
            return False
        now = int(now_ts if now_ts is not None else time.time())
        issued = int(ts_str)
        return (issued - 30) <= now <= (issued + max_age_seconds)

    def verify_owner_password(self, username: str, password: str) -> bool:
        """Verify credentials against configured owner account without timing leaks."""
        expected_user = (self.config.dashboard_admin_user or "").strip()
        if not expected_user or expected_user.lower() in _AI_ACTORS:
            check_password_hash(_DUMMY_PW_HASH, password or "")
            return False
        candidate_user = (username or "").strip()
        user_ok = hmac.compare_digest(candidate_user.encode("utf-8"), expected_user.encode("utf-8"))
        if not user_ok:
            check_password_hash(_DUMMY_PW_HASH, password or "")
            return False
        return bool(password) and check_password_hash(self.config.dashboard_admin_password_hash, password)

    def create_session(
        self,
        username: str,
        *,
        previous_sid: Optional[str] = None,
        client_ip: str = "",
        now: Optional[datetime] = None,
    ) -> tuple[str, AuthenticatedSession]:
        """Rotate any prior session and issue a brand-new server-side session."""
        cleaned_user = (username or "").strip()
        if not cleaned_user or cleaned_user.lower() in _AI_ACTORS:
            raise PermissionError("Invalid owner username.")

        if previous_sid:
            self.invalidate_session(previous_sid, reason="rotated_on_login")

        ref_now = now or datetime.now(timezone.utc)
        expires_dt = ref_now + timedelta(seconds=self.session_ttl_seconds)
        expires_iso = expires_dt.isoformat(timespec="seconds")

        raw_sid = secrets.token_urlsafe(32)
        sid_hash = self.hash_session_id(raw_sid)
        csrf_salt = secrets.token_urlsafe(16)
        csrf_token = self._derive_csrf(sid_hash, csrf_salt)

        record = AuthenticatedSession(
            session_hash=sid_hash,
            username=cleaned_user,
            csrf_token=csrf_token,
            expires_at=expires_dt,
        )

        with self.db.transaction() as conn:
            self.db.write_audit(
                conn,
                event_type="auth.session_created",
                actor=cleaned_user,
                entity_type="auth_session",
                entity_id=sid_hash,
                details={
                    "expires_at": expires_iso,
                    "csrf_salt": csrf_salt,
                    "client_ip": client_ip,
                },
            )

        with self._lock:
            self._active[sid_hash] = record

        return raw_sid, record

    def resolve_session(
        self,
        raw_sid: Optional[str],
        *,
        now: Optional[datetime] = None,
    ) -> Optional[AuthenticatedSession]:
        """Validate cookie session ID against server-side store and DB invalidations."""
        cleaned = (raw_sid or "").strip()
        if not cleaned:
            return None
        sid_hash = self.hash_session_id(cleaned)
        ref_now = now or datetime.now(timezone.utc)

        with self._lock:
            cached = self._active.get(sid_hash)

        with self.db.read() as conn:
            inv = conn.execute(
                """
                SELECT id FROM audit_log
                WHERE event_type = 'auth.session_invalidated' AND entity_id = ?
                LIMIT 1
                """,
                (sid_hash,),
            ).fetchone()
            if inv:
                with self._lock:
                    self._active.pop(sid_hash, None)
                return None

            if cached is not None:
                if ref_now >= cached.expires_at:
                    self.invalidate_session(cleaned, reason="expired")
                    return None
                return cached

            created = conn.execute(
                """
                SELECT actor, details_json FROM audit_log
                WHERE event_type = 'auth.session_created' AND entity_id = ?
                ORDER BY id DESC LIMIT 1
                """,
                (sid_hash,),
            ).fetchone()
            if not created:
                return None

            details = json.loads(created["details_json"] or "{}")
            exp_raw = details.get("expires_at")
            csrf_salt = details.get("csrf_salt")
            if not exp_raw or not csrf_salt:
                return None
            exp_dt = datetime.fromisoformat(exp_raw)
            if exp_dt.tzinfo is None:
                exp_dt = exp_dt.replace(tzinfo=timezone.utc)
            if ref_now >= exp_dt:
                self.invalidate_session(cleaned, reason="expired")
                return None

            recovered = AuthenticatedSession(
                session_hash=sid_hash,
                username=str(created["actor"]),
                csrf_token=self._derive_csrf(sid_hash, str(csrf_salt)),
                expires_at=exp_dt,
            )
            with self._lock:
                self._active[sid_hash] = recovered
            return recovered

    def invalidate_session(
        self,
        raw_sid: Optional[str],
        *,
        reason: str = "logout",
        actor: Optional[str] = None,
    ) -> None:
        cleaned = (raw_sid or "").strip()
        if not cleaned:
            return
        sid_hash = self.hash_session_id(cleaned)

        with self._lock:
            prior = self._active.pop(sid_hash, None)

        effective_actor = actor or (prior.username if prior else "session_system")
        with self.db.transaction() as conn:
            already = conn.execute(
                """
                SELECT id FROM audit_log
                WHERE event_type = 'auth.session_invalidated' AND entity_id = ?
                LIMIT 1
                """,
                (sid_hash,),
            ).fetchone()
            if not already:
                self.db.write_audit(
                    conn,
                    event_type="auth.session_invalidated",
                    actor=effective_actor,
                    entity_type="auth_session",
                    entity_id=sid_hash,
                    details={"reason": reason},
                )

    def set_session_cookie(self, response: Response, raw_sid: str) -> None:
        response.set_cookie(
            SESSION_COOKIE_NAME,
            raw_sid,
            max_age=self.session_ttl_seconds,
            httponly=True,
            samesite="Lax",
            secure=self.secure_cookies,
            path="/",
        )

    def clear_session_cookie(self, response: Response) -> None:
        response.delete_cookie(
            SESSION_COOKIE_NAME,
            path="/",
            httponly=True,
            samesite="Lax",
            secure=self.secure_cookies,
        )

    def verify_csrf(self, session: AuthenticatedSession, provided: Optional[str]) -> bool:
        cleaned = (provided or "").strip()
        if not cleaned:
            return False
        return hmac.compare_digest(cleaned.encode("utf-8"), session.csrf_token.encode("utf-8"))


def apply_security_headers(response: Response) -> Response:
    """Attach restrictive HTTP security headers on every dashboard response."""
    response.headers.setdefault("X-Content-Type-Options", "nosniff")
    response.headers.setdefault("X-Frame-Options", "DENY")
    response.headers.setdefault("Referrer-Policy", "no-referrer")
    response.headers.setdefault(
        "Content-Security-Policy",
        "default-src 'self'; style-src 'self' 'unsafe-inline'; form-action 'self'; frame-ancestors 'none'; base-uri 'self'",
    )
    if request.path != "/healthz":
        response.headers.setdefault("Cache-Control", "no-store, private")
    return response


def require_owner_session(
    session_manager: ServerSessionManager,
    *,
    verify_post_csrf: bool = True,
) -> Callable[[Callable[..., Any]], Callable[..., Any]]:
    """Decorator enforcing authenticated owner session + CSRF on POST requests."""

    def _decorator(fn: Callable[..., Any]) -> Callable[..., Any]:
        def _wrapped(*args: Any, **kwargs: Any) -> Any:
            raw_sid = request.cookies.get(SESSION_COOKIE_NAME)
            sess = session_manager.resolve_session(raw_sid)
            if sess is None:
                if request.accept_mimetypes.best == "application/json" and not request.accept_mimetypes.accept_html:
                    return Response('{"error":"Authentication required"}', status=401, mimetype="application/json")
                return redirect(url_for("dashboard.login"))

            if sess.username.lower() in _AI_ACTORS:
                abort(403)

            if verify_post_csrf and request.method == "POST":
                provided_csrf = (
                    request.form.get("csrf_token")
                    or request.headers.get("X-CSRF-Token")
                    or (request.get_json(silent=True) or {}).get("csrf_token")
                )
                if not session_manager.verify_csrf(sess, provided_csrf):
                    with session_manager.db.transaction() as conn:
                        session_manager.db.write_audit(
                            conn,
                            event_type="security.csrf_rejected",
                            actor=sess.username,
                            entity_type="http_request",
                            entity_id=request.path,
                            details={"method": request.method},
                        )
                    abort(403, description="Invalid or missing CSRF token.")

            g.auth_session = sess
            g.authenticated_user = sess.username
            return fn(*args, **kwargs)

        _wrapped.__name__ = fn.__name__
        return _wrapped

    return _decorator
