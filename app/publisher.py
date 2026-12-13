"""Official LinkedIn personal-profile Posts API client (Stage 3).

Supports text-only organic posts on the authenticated member's personal profile
(`urn:li:person:...`) via `POST https://api.linkedin.com/rest/posts`, with an
extensible payload architecture for future image and document attachments via
LinkedIn's official media APIs.

Design boundaries:
- Strictly personal-profile-only (`urn:li:person:*`); organization URNs are rejected.
- Keeps retry scheduling, rate-limit backoff, and ambiguous-timeout recovery
  outside the API client (handled by Stage 4).
- Never exposes access tokens, refresh tokens, client secrets, or Authorization
  headers in logs, exceptions, or return values.
"""
from __future__ import annotations

from dataclasses import dataclass
import re
from typing import Any, Mapping, Optional

import requests

from .config import BackendConfig
from .lifecycle import LifecycleError, PostLifecycleService, normalize_content
from .token_manager import TokenManager

POSTS_API_URL = "https://api.linkedin.com/rest/posts"
RESTLI_PROTOCOL_VERSION = "2.0.0"
DEFAULT_HTTP_TIMEOUT_SECONDS = 15
MAX_POST_COMMENTARY_LENGTH = 3000
ALLOWED_VISIBILITIES = frozenset({"PUBLIC", "CONNECTIONS"})

_PERSON_URN_RE = re.compile(r"^urn:li:person:[A-Za-z0-9_.:-]+$")
_API_VERSION_RE = re.compile(r"^\d{6}(?:\.\d{2})?$")
_POST_ID_RE = re.compile(r"^[A-Za-z0-9:._-]+$")
_BEARER_REDACT_RE = re.compile(r"(Bearer\s+)[A-Za-z0-9._~+/=-]+", re.I)
_AI_ACTORS = frozenset({"ai", "ai_agent", "agent", "assistant", "llm", "model"})


class LinkedInPostsError(RuntimeError):
    """Base error raised by the LinkedIn Posts API client (redacted, no secrets)."""


class InvalidAuthorUrnError(LinkedInPostsError):
    """Raised when author URN is missing, malformed, or not a personal urn:li:person: URN."""


class InvalidPostPayloadError(LinkedInPostsError):
    """Raised when post commentary, visibility, or API version fails validation."""


class UnsupportedPostMediaError(InvalidPostPayloadError):
    """Raised when unimplemented media attachments are passed in Stage 3 text-only mode."""


class LinkedInTransportError(LinkedInPostsError):
    """Raised on network failures before receiving a complete HTTP response."""


class LinkedInTimeoutError(LinkedInTransportError):
    """Raised when an API call times out (ambiguous server outcome; handled by Stage 4)."""


class LinkedInResponseError(LinkedInPostsError):
    """Raised when LinkedIn returns an HTTP error or malformed response."""

    def __init__(
        self,
        message: str,
        *,
        http_status: Optional[int] = None,
        error_code: Optional[str] = None,
        retry_after_seconds: Optional[int] = None,
    ):
        super().__init__(message)
        self.http_status = http_status
        self.error_code = error_code
        self.retry_after_seconds = retry_after_seconds


class LinkedInAuthError(LinkedInResponseError):
    """Raised on 401/403 authentication or permission errors from LinkedIn."""


class LinkedInRateLimitError(LinkedInResponseError):
    """Raised on HTTP 429 Too Many Requests from LinkedIn."""


class LinkedInClientError(LinkedInResponseError):
    """Raised on 4xx client/validation errors from LinkedIn (excluding 401/403/429)."""


class LinkedInServerError(LinkedInResponseError):
    """Raised on 5xx upstream errors from LinkedIn."""


class LinkedInMalformedResponseError(LinkedInResponseError):
    """Raised when LinkedIn returns an unexpected body or omits the created post ID."""


@dataclass(frozen=True)
class PostMediaSpec:
    """Extensible attachment descriptor for future official image/document APIs."""

    media_type: str  # Reserved for future "image" or "document"
    asset_urn: str
    title: str = ""
    alt_text: str = ""


@dataclass(frozen=True)
class PublishPostResult:
    """Sanitized result returned when LinkedIn accepts a post."""

    linkedin_post_urn: str
    http_status: int
    author_urn: str
    api_version: str

    def __repr__(self) -> str:
        return (
            "PublishPostResult("
            f"linkedin_post_urn={self.linkedin_post_urn!r}, "
            f"http_status={self.http_status}, "
            f"author_urn={self.author_urn!r}, "
            f"api_version={self.api_version!r})"
        )


def validate_person_urn(author_urn: str) -> str:
    """Ensure author_urn is a valid personal `urn:li:person:*` identifier."""
    cleaned = (author_urn or "").strip()
    if not cleaned:
        raise InvalidAuthorUrnError("Author URN is required.")
    if cleaned.startswith("urn:li:organization:") or "organization" in cleaned.lower():
        raise InvalidAuthorUrnError(
            "Organization URNs are strictly prohibited; only personal urn:li:person: profiles are allowed."
        )
    if not _PERSON_URN_RE.match(cleaned):
        raise InvalidAuthorUrnError(f"Invalid personal LinkedIn author URN: {cleaned!r}")
    return cleaned


def _redact_text(text: str, *, limit: int = 200) -> str:
    masked = _BEARER_REDACT_RE.sub(r"\1[REDACTED]", " ".join((text or "").split()))
    if len(masked) <= limit:
        return masked
    return masked[:limit] + "..."


def _get_header_ci(headers: Mapping[str, str], target_name: str) -> Optional[str]:
    lowered = target_name.lower()
    for k, v in headers.items():
        if str(k).lower() == lowered:
            return str(v)
    return None


def _parse_retry_after(headers: Mapping[str, str]) -> Optional[int]:
    raw = _get_header_ci(headers, "Retry-After")
    if not raw:
        return None
    cleaned = raw.strip()
    if cleaned.isdigit():
        return int(cleaned)
    return None


def build_text_post_payload(
    *,
    author_urn: str,
    commentary: str,
    visibility: str = "PUBLIC",
    is_reshare_disabled: bool = False,
    media: Optional[PostMediaSpec] = None,
) -> dict[str, Any]:
    """Build and validate a LinkedIn `/rest/posts` request payload.

    Supports text-only organic posts today while preserving an explicit
    extensibility hook (`media`) for future image/document support.
    """
    validated_urn = validate_person_urn(author_urn)
    normalized_text = normalize_content(commentary)
    if not normalized_text:
        raise InvalidPostPayloadError("Post commentary cannot be empty.")
    if len(normalized_text) > MAX_POST_COMMENTARY_LENGTH:
        raise InvalidPostPayloadError(
            f"Post commentary exceeds maximum length ({len(normalized_text)} > {MAX_POST_COMMENTARY_LENGTH})."
        )

    vis = (visibility or "").strip().upper()
    if vis not in ALLOWED_VISIBILITIES:
        raise InvalidPostPayloadError(
            f"Visibility must be one of {sorted(ALLOWED_VISIBILITIES)}, got {visibility!r}."
        )

    if media is not None:
        raise UnsupportedPostMediaError(
            "Image and document media uploads are not enabled in Stage 3; only text-only posts are supported."
        )

    return {
        "author": validated_urn,
        "commentary": normalized_text,
        "visibility": vis,
        "distribution": {
            "feedDistribution": "MAIN_FEED",
            "targetEntities": [],
            "thirdPartyDistributionChannels": [],
        },
        "lifecycleState": "PUBLISHED",
        "isReshareDisabledByAuthor": bool(is_reshare_disabled),
    }


class LinkedInPostsClient:
    """Stateless HTTP client for LinkedIn's official `/rest/posts` endpoint."""

    def __init__(
        self,
        config: BackendConfig,
        *,
        http_session: Optional[requests.Session] = None,
        timeout_seconds: int = DEFAULT_HTTP_TIMEOUT_SECONDS,
    ):
        api_ver = (config.linkedin_api_version or "").strip()
        if not _API_VERSION_RE.match(api_ver):
            raise InvalidPostPayloadError(
                f"Configured LINKEDIN_API_VERSION must match YYYYMM or YYYYMM.xx, got {api_ver!r}."
            )
        self.api_version = api_ver
        self.http_session = http_session or requests.Session()
        self.timeout_seconds = timeout_seconds

    def __repr__(self) -> str:
        return f"LinkedInPostsClient(endpoint={POSTS_API_URL!r}, api_version={self.api_version!r})"

    def build_headers(self, access_token: str) -> dict[str, str]:
        cleaned_token = (access_token or "").strip()
        if not cleaned_token:
            raise LinkedInAuthError("Access token is required to call LinkedIn Posts API.", http_status=401)
        return {
            "Authorization": f"Bearer {cleaned_token}",
            "LinkedIn-Version": self.api_version,
            "X-Restli-Protocol-Version": RESTLI_PROTOCOL_VERSION,
            "Content-Type": "application/json",
            "Accept": "application/json",
        }

    def publish_text_post(
        self,
        *,
        access_token: str,
        author_urn: str,
        commentary: str,
        visibility: str = "PUBLIC",
        is_reshare_disabled: bool = False,
        media: Optional[PostMediaSpec] = None,
    ) -> PublishPostResult:
        """Send a single non-retrying POST to `https://api.linkedin.com/rest/posts`."""
        payload = build_text_post_payload(
            author_urn=author_urn,
            commentary=commentary,
            visibility=visibility,
            is_reshare_disabled=is_reshare_disabled,
            media=media,
        )
        headers = self.build_headers(access_token)

        try:
            resp = self.http_session.post(
                POSTS_API_URL,
                json=payload,
                headers=headers,
                timeout=self.timeout_seconds,
            )
        except requests.Timeout as exc:
            raise LinkedInTimeoutError(
                "Timed out waiting for LinkedIn Posts API response (outcome is ambiguous)."
            ) from exc
        except requests.RequestException as exc:
            raise LinkedInTransportError(
                "Network error communicating with LinkedIn Posts API."
            ) from exc

        status = int(resp.status_code)
        resp_headers: Mapping[str, str] = getattr(resp, "headers", None) or {}

        if status in (200, 201):
            post_id = self._parse_created_post_id(resp, resp_headers)
            return PublishPostResult(
                linkedin_post_urn=post_id,
                http_status=status,
                author_urn=payload["author"],
                api_version=self.api_version,
            )

        self._raise_for_http_error(resp, status=status, headers=resp_headers)
        raise AssertionError("Unreachable")

    @staticmethod
    def _parse_created_post_id(resp: requests.Response, headers: Mapping[str, str]) -> str:
        header_id = _get_header_ci(headers, "x-restli-id")
        if header_id is not None:
            candidate = header_id.strip()
            if candidate and _POST_ID_RE.match(candidate):
                return candidate
            raise LinkedInMalformedResponseError(
                "LinkedIn returned an empty or malformed x-restli-id header.",
                http_status=int(resp.status_code),
            )

        # Fallback only if LinkedIn returned JSON with an explicit string `id`.
        try:
            body = resp.json()
        except ValueError:
            body = None

        if isinstance(body, dict) and isinstance(body.get("id"), str):
            candidate = body["id"].strip()
            if candidate and _POST_ID_RE.match(candidate):
                return candidate

        raise LinkedInMalformedResponseError(
            "LinkedIn 2xx response omitted the created post identifier (x-restli-id).",
            http_status=int(resp.status_code),
        )

    @staticmethod
    def _raise_for_http_error(resp: requests.Response, *, status: int, headers: Mapping[str, str]) -> None:
        err_code: Optional[str] = None
        safe_msg = ""
        try:
            body = resp.json()
        except ValueError:
            body = None

        if isinstance(body, dict):
            raw_code = body.get("code") or body.get("serviceErrorCode") or body.get("error")
            if raw_code is not None:
                err_code = _redact_text(str(raw_code), limit=64)
            raw_msg = body.get("message") or body.get("error_description")
            if raw_msg:
                safe_msg = _redact_text(str(raw_msg), limit=160)

        suffix = f" ({err_code}: {safe_msg})" if err_code and safe_msg else (
            f" ({err_code})" if err_code else (f" ({safe_msg})" if safe_msg else "")
        )

        if status in (401, 403):
            raise LinkedInAuthError(
                f"LinkedIn authentication or permission rejected (HTTP {status}){suffix}.",
                http_status=status,
                error_code=err_code,
            )
        if status == 429:
            retry_after = _parse_retry_after(headers)
            raise LinkedInRateLimitError(
                f"LinkedIn API rate limit exceeded (HTTP 429){suffix}.",
                http_status=status,
                error_code=err_code,
                retry_after_seconds=retry_after,
            )
        if 400 <= status < 500:
            raise LinkedInClientError(
                f"LinkedIn rejected the post request (HTTP {status}){suffix}.",
                http_status=status,
                error_code=err_code,
            )
        if 500 <= status < 600:
            raise LinkedInServerError(
                f"LinkedIn Posts API server error (HTTP {status}){suffix}.",
                http_status=status,
                error_code=err_code,
            )
        raise LinkedInMalformedResponseError(
            f"Unexpected HTTP status {status} from LinkedIn Posts API{suffix}.",
            http_status=status,
            error_code=err_code,
        )


class PersonalPublishService:
    """Cohesive publication bridge enforcing approval, hash checks, and token isolation.

    Security contract:
    - Does not treat a caller-supplied string as proof of human authorization;
      publication is permitted only when the database holds an active,
      owner-recorded `APPROVED` decision whose SHA-256 content hash matches the
      exact queued version.
    - Delegates retry scheduling, rate-limit backoff, and ambiguous-timeout
      recovery to Stage 4.
    """

    def __init__(
        self,
        *,
        lifecycle: PostLifecycleService,
        token_manager: TokenManager,
        posts_client: LinkedInPostsClient,
    ):
        self.lifecycle = lifecycle
        self.token_manager = token_manager
        self.posts_client = posts_client

    def publish_queued_post(
        self,
        *,
        queue_id: int,
        visibility: str = "PUBLIC",
        is_reshare_disabled: bool = False,
        media: Optional[PostMediaSpec] = None,
    ) -> dict[str, Any]:
        """Verify token/permissions + DB approval/hash, publish once, and persist post URN."""
        # 1. Verify active personal-profile connection & w_member_social BEFORE locking queue row.
        access_token, member_meta = self.token_manager.get_publish_access_token(
            actor="backend_publisher"
        )
        member_urn = validate_person_urn(str(member_meta.get("member_urn") or ""))

        # 2. Validate payload options (visibility/media) before touching DB lock state.
        build_text_post_payload(
            author_urn=member_urn,
            commentary="validation-placeholder",
            visibility=visibility,
            is_reshare_disabled=is_reshare_disabled,
            media=media,
        )

        # 3. Verify approval record was not created by an AI actor before locking queue row.
        with self.lifecycle.db.read() as conn:
            q_row = conn.execute("SELECT approval_id FROM publish_queue WHERE id = ?", (queue_id,)).fetchone()
            if q_row:
                app_row = conn.execute(
                    "SELECT decided_by FROM approvals WHERE id = ?", (q_row["approval_id"],)
                ).fetchone()
                if app_row and (not app_row["decided_by"] or app_row["decided_by"].strip().lower() in _AI_ACTORS):
                    raise LifecycleError("Approval record was not created by a non-AI owner identity.")

        # 4. Atomically verify active DB approval + SHA-256 hash and lock queue item (`PUBLISHING`).
        claimed = self.lifecycle.claim_for_publish(queue_id=queue_id, actor="backend_publisher")

        # 5. Execute a single non-retrying LinkedIn /rest/posts request.
        result = self.posts_client.publish_text_post(
            access_token=access_token,
            author_urn=member_urn,
            commentary=claimed["content_text"],
            visibility=visibility,
            is_reshare_disabled=is_reshare_disabled,
            media=media,
        )

        # 6. Persist returned LinkedIn post identifier through Stage 1 DB layer.
        persisted = self.lifecycle.record_publish_success(
            queue_id=queue_id,
            linkedin_post_urn=result.linkedin_post_urn,
            http_status=result.http_status,
            actor="backend_publisher",
        )
        return {
            **persisted,
            "draft_id": claimed["draft_id"],
            "version_id": claimed["version_id"],
            "author_urn": result.author_urn,
            "api_version": result.api_version,
        }
