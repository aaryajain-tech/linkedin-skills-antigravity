# Security Architecture & Operational Controls (Phase 2)

This document summarizes the security boundaries, session model, token lifecycle, and duplicate-publication protections built into Phase 2 (`app/`).

---

## 1. Strict Isolation & Credential Boundaries

- **AI-to-Backend Isolation:** Phase 1 skills (`skills/`, `lib/`) remain strictly draft-only and pure stdlib. They have zero access to `.env.backend`, `TOKEN_ENCRYPTION_KEY`, `LINKEDIN_CLIENT_SECRET`, or OAuth tokens. `TokenManager.get_publish_access_token()` and `PostLifecycleService` explicitly block AI-reserved actors (`ai`, `ai_agent`, `agent`, `assistant`, `llm`, `model`).
- **Browser / HTML / Logs Isolation:** Encrypted tokens never leave the backend into Jinja2 templates, browser JavaScript, `/healthz`, `audit_log`, or exception strings (`sanitize_details()` + Bearer regex redaction mask secrets defensively).
- **Personal-Profile-Only Policy:** Both OAuth scope validation (`app/oauth.py`) and Posts API URN checks (`app/publisher.py`) accept only `urn:li:person:*` and block organization/company scopes and URNs.

---

## 2. Authentication, Sessions & Deployment Limitations

- **Owner-Only Auth:** No public registration exists. Credentials verify against `DASHBOARD_ADMIN_USER` and salted `DASHBOARD_ADMIN_PASSWORD_HASH` via timing-equalized `werkzeug.security.check_password_hash`.
- **Login Throttling:** `LoginThrottle` locks repeated failures (`HTTP 429` + `Retry-After`) in process memory across `(client_ip, username)` and `client_ip`.
- **Server-Side Sessions (`ServerSessionManager`):**
  - Browser cookie (`li_agent_sid`) stores only an opaque random 256-bit token (`HttpOnly=True`, `SameSite=Lax`, and `Secure=True` in `staging`/`production`).
  - Session creation and invalidation events are recorded in SQLite `audit_log` keyed by `SHA-256(session_id)`, so active sessions and logout/rotation invalidations persist across server restarts.
  - Logging in rotates the session identifier (`auth.session_invalidated` on any prior cookie + new `auth.session_created`), defeating session fixation.
  - Logging out immediately invalidates the server-side session record.
- **Deployment Limitation (Single Process Only):** Multi-worker HTTP process pools (`workers > 1`) are **not supported** because `LoginThrottle` holds failure counters in process memory. Deploy one Flask process (`workers=1`, multi-threaded if needed).
- **Session-Derived Actor Authority:** All state-changing dashboard endpoints derive `actor`, `edited_by`, and `decided_by` strictly from `g.authenticated_user`. Spoofed `actor` / `decided_by` / `approved_by` fields in requests are ignored and audited (`security.spoofed_actor_ignored`).
- **CSRF & Response Hardening:** Every state-changing `POST` validates a session-bound HMAC-SHA256 `csrf_token`; `/login` validates a signed `login_csrf` token. Security headers enforce `X-Frame-Options: DENY`, `X-Content-Type-Options: nosniff`, `Referrer-Policy: no-referrer`, restrictive CSP, and `Cache-Control: no-store, private` on dashboard pages.

---

## 3. Token Encryption, Expiry, Reauthorization & Disconnect

- **AES-256-GCM Encryption:** `TokenCipher` (`app/crypto.py`) encrypts tokens at rest using `TOKEN_ENCRYPTION_KEY` (kept outside SQLite and Git) with unique 12-byte random nonces and AAD context binding (`linkedin:access_token`, `linkedin:refresh_token`).
- **Scope Verification:** Never assumes requested scopes were granted; records exact granted scopes (`oauth_connections.granted_scopes`) and sets `permissions_verified = 1` only when `w_member_social` is verified.
- **Expiry & Conditional Refresh:** Refreshes only when LinkedIn explicitly issued a `refresh_token`. If no refresh token was granted or refresh fails, tokens are cleared, `status` transitions to `EXPIRED`, and owner OAuth reauthorization is required.
- **Disconnect:** `TokenManager.disconnect()` (via `/linkedin/disconnect`) marks `DISCONNECTED`, wipes `encrypted_access_token`, `encrypted_refresh_token`, expiry timestamps, scopes, and `permissions_verified`, and logs `oauth.disconnected`. *(LinkedIn 3-legged OAuth offers no standard self-serve revocation endpoint; owners may also revoke access inside LinkedIn privacy settings.)*

---

## 4. Approval Invariants, Ambiguous Outcomes & Manual Reconciliation

- **Mandatory Lifecycle:** `GENERATED -> HUMANIZED -> QUALITY_CHECKED -> PENDING_APPROVAL -> APPROVED -> QUEUED -> PUBLISHED`. Editing creates a new version, recalculates SHA-256, invalidates active approvals, and cancels queued items.
- **Pre-Attempt Checks:** Every scheduler attempt atomically verifies under `BEGIN IMMEDIATE` that the job is due, no duplicate published/ambiguous/in-flight job exists for the draft, approval is active and non-AI, `version_id` matches `drafts.current_version_id`, recomputed SHA-256 matches, and personal LinkedIn `w_member_social` permission is active.
- **Duplicate-Publication Safety:**
  - `LinkedInPostsClient` never retries requests internally. Local `idempotency_key` values do **not** guarantee LinkedIn deduplication; exactly-once delivery is not claimed.
  - Only `HTTP 429` (`Retry-After` + bounded backoff) retries automatically.
  - Network timeouts, dropped transport connections, `2xx` responses missing `x-restli-id`, `HTTP 500`/`502`/`503`/`504`, and expired `PUBLISHING` worker locks after restarts all transition to `AMBIGUOUS_TIMEOUT` and halt automatic retries permanently.
  - Unresolved ambiguous items appear in `/ambiguous` with original content, attempt timestamp, HTTP status, and error details, requiring explicit owner confirmation and verified post URN (`reconcile_ambiguous_job`) before closure.
