"""Application configuration loader and validator for Phase 2 backend.

Reads settings from environment variables and an optional `.env.backend` file
without exposing secrets in string representations or logs.
"""
from __future__ import annotations

from dataclasses import dataclass, field
import os
from pathlib import Path
import re
from typing import Optional
from urllib.parse import urlparse
from zoneinfo import ZoneInfo, ZoneInfoNotFoundError

from dotenv import dotenv_values

ROOT_DIR = Path(__file__).resolve().parents[1]
DEFAULT_ENV_FILE = ROOT_DIR / ".env.backend"
DEFAULT_MANUAL_ENV_FILE = ROOT_DIR / ".env.manual"
DEFAULT_DB_PATH = ROOT_DIR / "data" / "linkedin_agent.db"
DEFAULT_MANUAL_DB_PATH = ROOT_DIR / "data" / "manual_studio.db"
DEFAULT_TIMEZONE = "Asia/Kolkata"
DEFAULT_API_VERSION = "202611"
DEFAULT_SCOPES = ("openid", "profile", "w_member_social")

_ALLOWED_ENVS = {"development", "staging", "production"}
_API_VERSION_RE = re.compile(r"^\d{6}(?:\.\d{2})?$")
_LOOPBACK_HOSTS = {"localhost", "127.0.0.1", "::1", "0.0.0.0"}
_AI_ADMIN_USERS = frozenset({"ai", "ai_agent", "agent", "assistant", "llm", "model"})


class ConfigError(ValueError):
    """Raised when required backend configuration is missing or unsafe."""


def _parse_scopes(raw: str) -> tuple[str, ...]:
    parts = [p.strip() for p in re.split(r"[\s,]+", raw.strip()) if p.strip()]
    seen: list[str] = []
    for scope in parts:
        if scope not in seen:
            seen.append(scope)
    return tuple(seen)


def validate_redirect_uri(uri: str) -> str:
    """Validate that the LinkedIn OAuth redirect URI uses HTTPS and a real host.

    Self-signed localhost certificates are not assumed to be accepted by
    LinkedIn; local development must use a trusted HTTPS tunnel or staging
    domain.
    """
    cleaned = (uri or "").strip()
    if not cleaned:
        raise ConfigError("LINKEDIN_REDIRECT_URI is required.")
    parsed = urlparse(cleaned)
    if parsed.scheme.lower() != "https":
        raise ConfigError(
            "LINKEDIN_REDIRECT_URI must use https:// (use a trusted HTTPS tunnel or staging/production domain)."
        )
    host = (parsed.hostname or "").lower()
    if not host:
        raise ConfigError("LINKEDIN_REDIRECT_URI must include a valid hostname.")
    if host in _LOOPBACK_HOSTS:
        raise ConfigError(
            "LINKEDIN_REDIRECT_URI cannot target localhost/loopback; LinkedIn requires a trusted HTTPS tunnel or domain."
        )
    return cleaned


def validate_timezone(tz_name: str) -> str:
    cleaned = (tz_name or "").strip() or DEFAULT_TIMEZONE
    try:
        ZoneInfo(cleaned)
    except ZoneInfoNotFoundError as exc:
        raise ConfigError(f"Unknown APP_TIMEZONE: {cleaned!r}") from exc
    return cleaned


@dataclass(frozen=True)
class BackendConfig:
    """Validated runtime configuration for the Phase 2 backend."""

    app_env: str
    app_timezone: str
    sqlite_db_path: Path
    linkedin_client_id: str
    linkedin_client_secret: str = field(repr=False)
    linkedin_redirect_uri: str
    linkedin_scopes: tuple[str, ...]
    linkedin_api_version: str
    token_encryption_key: str = field(repr=False)
    dashboard_secret_key: str = field(repr=False)
    dashboard_admin_user: str
    dashboard_admin_password_hash: str = field(repr=False)

    @property
    def zoneinfo(self) -> ZoneInfo:
        return ZoneInfo(self.app_timezone)

    def redacted_summary(self) -> dict[str, object]:
        """Safe diagnostic summary containing zero secrets or token keys."""
        return {
            "app_env": self.app_env,
            "app_timezone": self.app_timezone,
            "sqlite_db_path": str(self.sqlite_db_path),
            "linkedin_client_id_configured": bool(self.linkedin_client_id),
            "linkedin_client_secret_configured": bool(self.linkedin_client_secret),
            "linkedin_redirect_uri": self.linkedin_redirect_uri,
            "linkedin_scopes": list(self.linkedin_scopes),
            "linkedin_api_version": self.linkedin_api_version,
            "token_encryption_key_configured": bool(self.token_encryption_key),
            "dashboard_secret_key_configured": bool(self.dashboard_secret_key),
            "dashboard_admin_user": self.dashboard_admin_user,
            "dashboard_admin_password_hash_configured": bool(self.dashboard_admin_password_hash),
        }


def load_config(
    *,
    env_file: Optional[Path] = DEFAULT_ENV_FILE,
    environ: Optional[dict[str, str]] = None,
    require_secrets: bool = True,
) -> BackendConfig:
    """Load and validate configuration from environment and optional `.env.backend`."""
    merged: dict[str, str] = {}
    if env_file is not None and Path(env_file).is_file():
        for k, v in dotenv_values(Path(env_file), encoding="utf-8").items():
            if v is not None:
                merged[k] = v
    source_env = environ if environ is not None else os.environ
    for k, v in source_env.items():
        merged[k] = v

    app_env = (merged.get("APP_ENV") or "development").strip().lower()
    if app_env not in _ALLOWED_ENVS:
        raise ConfigError(f"APP_ENV must be one of {sorted(_ALLOWED_ENVS)}, got {app_env!r}")

    app_timezone = validate_timezone(merged.get("APP_TIMEZONE") or DEFAULT_TIMEZONE)

    raw_db = (merged.get("SQLITE_DB_PATH") or str(DEFAULT_DB_PATH)).strip()
    db_path = Path(raw_db)
    if not db_path.is_absolute():
        db_path = (ROOT_DIR / db_path).resolve()

    api_version = (merged.get("LINKEDIN_API_VERSION") or DEFAULT_API_VERSION).strip()
    if not _API_VERSION_RE.match(api_version):
        raise ConfigError(
            f"LINKEDIN_API_VERSION must match YYYYMM or YYYYMM.xx, got {api_version!r}"
        )

    scopes_raw = merged.get("LINKEDIN_SCOPES") or " ".join(DEFAULT_SCOPES)
    scopes = _parse_scopes(scopes_raw)
    if not scopes:
        raise ConfigError("LINKEDIN_SCOPES must contain at least one scope.")

    redirect_uri = merged.get("LINKEDIN_REDIRECT_URI") or ""
    if require_secrets or redirect_uri:
        redirect_uri = validate_redirect_uri(redirect_uri)

    client_id = (merged.get("LINKEDIN_CLIENT_ID") or "").strip()
    client_secret = (merged.get("LINKEDIN_CLIENT_SECRET") or "").strip()
    enc_key = (merged.get("TOKEN_ENCRYPTION_KEY") or "").strip()
    dash_secret = (merged.get("DASHBOARD_SECRET_KEY") or "").strip()
    admin_user = (merged.get("DASHBOARD_ADMIN_USER") or "owner").strip()
    admin_pw_hash = (merged.get("DASHBOARD_ADMIN_PASSWORD_HASH") or "").strip()

    if require_secrets:
        missing = [
            name
            for name, val in (
                ("LINKEDIN_CLIENT_ID", client_id),
                ("LINKEDIN_CLIENT_SECRET", client_secret),
                ("TOKEN_ENCRYPTION_KEY", enc_key),
                ("DASHBOARD_SECRET_KEY", dash_secret),
                ("DASHBOARD_ADMIN_PASSWORD_HASH", admin_pw_hash),
            )
            if not val
        ]
        if missing:
            raise ConfigError(f"Missing required configuration variable(s): {', '.join(missing)}")

    return BackendConfig(
        app_env=app_env,
        app_timezone=app_timezone,
        sqlite_db_path=db_path,
        linkedin_client_id=client_id,
        linkedin_client_secret=client_secret,
        linkedin_redirect_uri=redirect_uri,
        linkedin_scopes=scopes,
        linkedin_api_version=api_version,
        token_encryption_key=enc_key,
        dashboard_secret_key=dash_secret,
        dashboard_admin_user=admin_user,
        dashboard_admin_password_hash=admin_pw_hash,
    )


@dataclass(frozen=True)
class ManualConfig:
    """Validated runtime configuration for the Manual Publishing Edition.

    Requires only dashboard authentication, timezone, and manual database
    settings; never requires LinkedIn OAuth, API credentials, or token keys.
    """

    app_env: str
    app_timezone: str
    sqlite_db_path: Path
    dashboard_secret_key: str = field(repr=False)
    dashboard_admin_user: str
    dashboard_admin_password_hash: str = field(repr=False)
    edition: str = "manual"

    @property
    def zoneinfo(self) -> ZoneInfo:
        return ZoneInfo(self.app_timezone)

    def redacted_summary(self) -> dict[str, object]:
        """Safe diagnostic summary containing zero secrets or password hashes."""
        return {
            "edition": self.edition,
            "app_env": self.app_env,
            "app_timezone": self.app_timezone,
            "sqlite_db_path": str(self.sqlite_db_path),
            "dashboard_secret_key_configured": bool(self.dashboard_secret_key),
            "dashboard_admin_user": self.dashboard_admin_user,
            "dashboard_admin_password_hash_configured": bool(self.dashboard_admin_password_hash),
        }


def load_manual_config(
    *,
    env_file: Optional[Path] = DEFAULT_MANUAL_ENV_FILE,
    environ: Optional[dict[str, str]] = None,
    require_secrets: bool = True,
) -> ManualConfig:
    """Load and validate configuration for the standalone Manual Studio edition."""
    merged: dict[str, str] = {}
    if env_file is not None and Path(env_file).is_file():
        for k, v in dotenv_values(Path(env_file), encoding="utf-8").items():
            if v is not None:
                merged[k] = v
    source_env = environ if environ is not None else os.environ
    for k, v in source_env.items():
        merged[k] = v

    app_env = (merged.get("APP_ENV") or "development").strip().lower()
    if app_env not in _ALLOWED_ENVS:
        raise ConfigError(f"APP_ENV must be one of {sorted(_ALLOWED_ENVS)}, got {app_env!r}")

    app_timezone = validate_timezone(merged.get("APP_TIMEZONE") or DEFAULT_TIMEZONE)

    raw_db = (merged.get("SQLITE_DB_PATH") or str(DEFAULT_MANUAL_DB_PATH)).strip()
    db_path = Path(raw_db)
    if not db_path.is_absolute():
        db_path = (ROOT_DIR / db_path).resolve()

    dash_secret = (merged.get("DASHBOARD_SECRET_KEY") or "").strip()
    admin_user = (merged.get("DASHBOARD_ADMIN_USER") or "owner").strip()
    admin_pw_hash = (merged.get("DASHBOARD_ADMIN_PASSWORD_HASH") or "").strip()

    if not admin_user or admin_user.lower() in _AI_ADMIN_USERS:
        raise ConfigError("DASHBOARD_ADMIN_USER must identify a non-AI owner account.")

    if require_secrets:
        missing = [
            name
            for name, val in (
                ("DASHBOARD_SECRET_KEY", dash_secret),
                ("DASHBOARD_ADMIN_USER", admin_user),
                ("DASHBOARD_ADMIN_PASSWORD_HASH", admin_pw_hash),
            )
            if not val
        ]
        if missing:
            raise ConfigError(
                f"Missing required Manual Studio configuration variable(s): {', '.join(missing)}"
            )

    return ManualConfig(
        app_env=app_env,
        app_timezone=app_timezone,
        sqlite_db_path=db_path,
        dashboard_secret_key=dash_secret,
        dashboard_admin_user=admin_user,
        dashboard_admin_password_hash=admin_pw_hash,
    )
