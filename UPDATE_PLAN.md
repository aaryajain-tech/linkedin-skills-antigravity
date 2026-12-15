# Update Plan — LinkedIn AI Content & Approval Automation Toolkit

This document tracks every phase, user decision, architectural rule, created/modified file, and feature status for the `linkedin-skills` repository on branch `feat/antigravity-linkedin-agent`.

---

## Core User Decisions & Non-Negotiable Constraints

1. **Draft-Only Skills Preserved (Phase 1):**
   - `skills/` and `lib/` contain zero scraping, zero Apify/Publora/Pixfaro/detector APIs, pure Python standard library (`requirements.txt`), 10 Antigravity skills, mandatory `linkedin-humanizer` passes, and the 9-point Authenticity & Quality Audit.
   - Retained `linkedin-hook-extractor` and `linkedin-reply-handler` using manual-paste-only input.
   - AI skills never invent experiences/metrics and never approve, schedule, or publish their own content.
2. **Backend Cryptography & Key Isolation (User Decision #1):**
   - Use `cryptography` (AES-256-GCM via `TokenCipher`) inside a dedicated Python `3.14.7` virtual environment (`.venv/`).
   - Keep `TOKEN_ENCRYPTION_KEY`, `LINKEDIN_CLIENT_SECRET`, and `DASHBOARD_SECRET_KEY` outside SQLite, outside source code, and outside Git.
3. **HTTPS Callback & Environments (User Decision #2):**
   - Support local development (via a trusted HTTPS tunnel or staging domain) and production HTTPS.
   - Reject `http://` and loopback hosts (`localhost`, `127.0.0.1`, `::1`, `0.0.0.0`) because LinkedIn cannot be assumed to accept self-signed localhost certificates.
4. **Database Architecture (User Decision #3):**
   - SQLite stored locally at `data/linkedin_agent.db` (gitignored) with `PRAGMA foreign_keys = ON`, WAL mode, and `BEGIN IMMEDIATE` write transactions.
   - Keep schema and `Database` interface clean and extensible for future PostgreSQL migration.
5. **Approval, Identity & Personal-Profile Boundaries:**
   - Lifecycle: `GENERATED -> HUMANIZED -> QUALITY_CHECKED -> PENDING_APPROVAL -> APPROVED -> QUEUED -> PUBLISHED` (plus `REJECTED`, `EDITED`, `FAILED`, `CANCELLED`).
   - Personal LinkedIn profiles only (`urn:li:person:*`); company/organization scopes and publishing are explicitly disallowed.
   - Any edit invalidates prior active approvals and cancels queued items.
   - SHA-256 content hash is verified immediately before publishing; ambiguous API timeouts halt blind retries (`AMBIGUOUS_TIMEOUT`) to prevent duplicate posts.
   - Strict AI-to-backend credential isolation: AI skills, dashboard HTML/JS, logs, and errors never see LinkedIn credentials or OAuth tokens.
   - Never initiate real LinkedIn authorization or publishing actions during automated tests without explicit user instruction.
   - Do not treat a caller-supplied actor string as proof of human authorization; publication gates on verified DB approval records and SHA-256 hashes, while Stage 5 will establish trusted server-side authenticated sessions and derive actors from those sessions.

---

## Stage Progress Overview

| Phase / Stage | Status | Summary |
|---|---|---|
| Phase 1 | Completed | Draft-only AI content toolkit, 10 Antigravity skills, mandatory Humanizer + 9-point Audit, stdlib `lib/`, Git branch `feat/antigravity-linkedin-agent`, `Aarya's Updates.md` |
| Phase 2 — Stage 1 | Approved & Complete | Isolated `.venv`, config validator, AES-256-GCM cipher, SQLite 7-table schema, lifecycle/approval/hash/duplicate-prevention service, Stage 1 offline tests |
| Phase 2 — Stage 2 | Approved & Complete | Official LinkedIn OAuth 2.0 client, signed single-use CSRF state, `/v2/userinfo` identity verification, `introspectToken` scope verification, encrypted token lifecycle/refresh/disconnect, `UPDATE_PLAN.md`, mocked Stage 2 tests |
| Phase 2 — Stage 3 | Approved & Complete | Official LinkedIn Posts API (`POST /rest/posts`) client for personal profile text posts, configurable `LinkedIn-Version`, `urn:li:person:` validation, DB approval/hash gating, `x-restli-id` persistence, media-extensible payload structure, mocked Stage 3 tests |
| Phase 2 — Stage 4 | Approved & Complete | Publishing scheduler (`app/scheduler.py`) in `Asia/Kolkata` -> UTC, atomic `BEGIN IMMEDIATE` claiming, 5 pre-attempt invariants, `429` `Retry-After` & bounded backoff, permanent 4xx separation, `AMBIGUOUS_TIMEOUT` on `500/502/503/504`/timeouts/stale locks, explicit reconciliation, mocked concurrency & failure tests |
| Phase 2 — Stage 5 | Approved & Complete | Authenticated private Flask dashboard (`app/dashboard/`): owner login + scrypt/werkzeug password check + login throttling, persistent server-side sessions with rotation/logout invalidation, `HttpOnly`/`SameSite`/`Secure` cookies, CSRF protection, session-derived actors only, version diff + edit invalidation, approve/reject/schedule (`Asia/Kolkata`)/cancel, `AMBIGUOUS_TIMEOUT` reconciliation UI, safe LinkedIn OAuth status/connect/disconnect, `/healthz`, mocked Stage 5 tests |
| Phase 2 — Stage 6 | Complete (Pending Final Review) | Separated scheduler CLI (`app/scheduler_cli.py`), single-process WSGI entrypoint (`app/wsgi.py`), `docs/SETUP.md` & `docs/SECURITY.md`, restart-safe session architecture review, mocked Stage 6 CLI/WSGI/E2E tests |

---

## Detailed Stage Breakdown

### Phase 1 — Draft-Only Antigravity LinkedIn Content Toolkit (Completed)
- **What it means:** Rebuilt the repository from a scraping/auto-publishing bundle into a pure draft-only AI toolkit driven strictly by user-supplied text and local author memory (`./linkedin-memory/`).
- **Key Features:**
  - Removed Apify, Publora, Pixfaro, external AI detector APIs, and legacy Claude/Codex marketplace files.
  - Preserved and rewrote all 10 skills (`linkedin-content-planner`, `linkedin-post-writer`, `linkedin-profile-optimizer`, `linkedin-employee-advocacy`, `linkedin-repurposer`, `linkedin-comment-drafter`, `linkedin-reply-handler`, `linkedin-hook-extractor`, `linkedin-interviewer`, `linkedin-humanizer`).
  - Enforced Unified 7-Step Content Workflow + mandatory humanization + 9-point Authenticity & Quality Audit + clean-context rubric judge (`lib/` stdlib helpers).
- **Files Updated:** `skills/*/SKILL.md`, `references/*.md`, `lib/*.py`, `scripts/*.py`, `tests/*.py`, `.agents/skills.json`, `requirements.txt`, `AGENTS.md`, `Aarya's Updates.md`.
- **Verification:** `python3 scripts/selftest.py` (10 loadable skills, 107 offline tests passing, clean markdown/secret checks).

---

### Phase 2, Stage 1 — Environment, Config, Encryption, Schema & Lifecycle Foundation (Completed & Approved)
- **What it means:** Established the isolated backend package `app/`, encrypted secret boundaries, relational database schema, and fail-closed approval state machine without disturbing Phase 1.
- **Files Created / Updated:**
  - `requirements-backend.txt`: Backend dependencies (`cryptography`, `Flask`, `requests`, `python-dotenv`, `tzdata`) installed in Python `3.14.7` `.venv/`.
  - `.env.backend.example`: Non-secret environment template (`APP_ENV`, `APP_TIMEZONE=Asia/Kolkata`, `SQLITE_DB_PATH`, LinkedIn OAuth vars, `TOKEN_ENCRYPTION_KEY`, dashboard auth settings).
  - `.gitignore`: Ignores `.env`, `.env.*` (exempting `!.env.backend.example`), `data/`, `*.db`, `*.sqlite*`, `*.key`, `*.pem`.
  - `scripts/check_no_secrets.py`: Permits `.env.backend.example` templates while keeping real `.env*` files blocked.
  - `app/__init__.py`: Backend package declaration.
  - `app/config.py`: `BackendConfig` & `load_config` — enforces `https://` non-loopback redirect URIs, validates `Asia/Kolkata`, and exposes `redacted_summary()` without secrets.
  - `app/crypto.py`: `TokenCipher` — AES-256-GCM authenticated encryption with 12-byte random nonces and AAD context binding.
  - `app/db.py`: `Database` & `SCHEMA_SQL` — 7 tables (`drafts`, `content_versions`, `approvals`, `publish_queue`, `publish_attempts`, `oauth_connections`, `audit_log`), 5 indexes, FK enforcement, WAL mode, `BEGIN IMMEDIATE` transactions, and `sanitize_details()` audit redaction.
  - `app/lifecycle.py`: `PostLifecycleService` — enforces `GENERATED -> HUMANIZED -> QUALITY_CHECKED -> PENDING_APPROVAL -> APPROVED -> QUEUED -> PUBLISHED`, blocks AI actors from approving/rejecting/queueing/cancelling, invalidates prior approvals & queued jobs on edit, verifies SHA-256 hash immediately before publishing, and halts auto-retries on `AMBIGUOUS_TIMEOUT`.
  - `tests_backend/test_stage1_backend.py`: 17 offline unit tests.
- **Verification:** 17/17 backend tests pass; 107/107 Phase 1 tests pass; SQLite initialized at `data/linkedin_agent.db`.

---

### Phase 2, Stage 2 — LinkedIn OAuth 2.0, Member Verification & Encrypted Token Manager (Approved & Complete)
- **What it means:** Connects a single personal LinkedIn account securely using LinkedIn's official 3-legged OAuth 2.0 flow, verifies member identity and granted scopes without assuming permissions, encrypts tokens at rest, handles expiry/refresh safely, and provides full local disconnect/wipe.
- **Files Created / Updated:**
  - `app/oauth.py`:
    - `StateTokenManager`: Issues HMAC-SHA256 signed, TTL-bounded state parameters (`v1.<payload>.<sig>`) and enforces atomic single-use replay prevention backed by `audit_log` without exposing secrets.
    - `LinkedInOAuthClient`:
      - `build_authorization_url()`: Enforces HTTPS non-loopback `redirect_uri`, rejects organization/company scopes, emits LinkedIn authorization URL (`https://www.linkedin.com/oauth/v2/authorization`) and signed `state`.
      - `complete_authorization_callback()`: Validates callback redirect URI and single-use `state` *before* touching `code`, safely handles denied callbacks (`error`), exchanges `code` (`https://www.linkedin.com/oauth/v2/accessToken`), inspects token status & scopes (`https://www.linkedin.com/oauth/v2/introspectToken`), and verifies personal identity via `https://api.linkedin.com/v2/userinfo` (`sub` -> `urn:li:person:{sub}`).
      - Rejects missing `sub`, organization URNs (`urn:li:organization:*`), and organization scopes (`w_organization_social`, `rw_organization_admin`, etc.).
      - Never assumes `w_member_social` was granted: records actual granted scopes and sets `permissions_verified=True` only when `w_member_social` is explicitly present.
      - `refresh_access_token()`: Submits `grant_type=refresh_token` only when LinkedIn actually granted a refresh token.
  - `app/token_manager.py`:
    - `TokenManager`:
      - `store_connection()`: Encrypts access token (`linkedin:access_token` AAD) and optional refresh token (`linkedin:refresh_token` AAD) via `TokenCipher` before SQLite upsert; records `permissions_verified` and `granted_scopes`.
      - `get_connection_status()`: Returns safe UI metadata (profile name, `member_urn`, `granted_scopes`, `permissions_verified`, expiry timestamps, status) without querying or decrypting tokens.
      - `get_publish_access_token()`: Strictly backend-only (rejects AI actors via `TokenAccessDeniedError`), enforces `CONNECTED` status, `urn:li:person:*` ownership, and verified `w_member_social` permission; handles token expiry (requires reauthorization when no refresh token exists or refresh fails; refreshes + re-encrypts rotated tokens only when supported).
      - `disconnect()`: Invalidates local connection (`DISCONNECTED`), wipes `encrypted_access_token`, `encrypted_refresh_token`, expiry timestamps, scopes, and `permissions_verified`, and logs `oauth.disconnected` audit event.
  - `app/__init__.py`: Exported `oauth` and `token_manager`.
  - `tests_backend/test_stage2_oauth.py`: Comprehensive mocked offline test suite covering authorization URL generation, full callback + encrypted DB verification, OAuth state mismatch/tamper/expiry/replay, malformed/denied callbacks, missing `w_member_social` permissions, organization scope/URN rejection, `/v2/userinfo` identity verification failure, inactive token introspection, token expiry without refresh token, successful refresh & failed refresh -> `EXPIRED`, AI actor access denial, credential non-leakage in status/repr/errors/audit logs, and secure disconnect wipe.
  - `UPDATE_PLAN.md`: Added this comprehensive stage tracker.

---

### Phase 2, Stage 3 — Official LinkedIn Personal-Profile Posts API Client (Approved & Complete)
- **What it means:** Implements a stateless, non-retrying LinkedIn REST Posts API client (`POST https://api.linkedin.com/rest/posts`) and a DB-gated publication bridge that strictly publishes only owner-approved, hash-verified personal-profile text posts.
- **Files Created / Updated:**
  - `app/publisher.py`:
    - `LinkedInPostsClient`: Sends `POST https://api.linkedin.com/rest/posts` with `Authorization`, configurable `LinkedIn-Version`, `X-Restli-Protocol-Version: 2.0.0`, and `Content-Type: application/json`; validates `urn:li:person:*` URNs (rejecting organization URNs), post length (`<= 3000`), and visibility (`PUBLIC` / `CONNECTIONS`); keeps `PostMediaSpec` hook extensible for future official media/document APIs; parses `x-restli-id`; classifies `401/403`, `429` (`Retry-After`), `4xx`, `5xx`, malformed responses, and `Timeout` cleanly without retries or secret exposure.
    - `PersonalPublishService`: Verifies active OAuth connection + `w_member_social`, enforces DB `approvals` record + non-AI `decided_by` + SHA-256 hash match via `PostLifecycleService.claim_for_publish()`, executes a single publish request, and persists `linkedin_post_urn` via `record_publish_success()`. Leaves retry/backoff scheduling and `AMBIGUOUS_TIMEOUT` recovery to Stage 4.
  - `app/__init__.py`: Exported `publisher`.
  - `tests_backend/test_stage3_publisher.py`: Mocked HTTP tests for success, configurable API version, invalid/organization URNs, missing permissions, expired tokens, invalid payloads/media guard, unapproved/tampered-hash blocking, `4xx`/`429`/`5xx`, malformed responses, timeouts, and secret redaction.
  - `UPDATE_PLAN.md`: Updated Stage 2 status, security constraint #5, and Stage 3 record.

---

### Phase 2, Stage 4 — Publishing Scheduler, Retry Controller & Recovery Engine (Approved & Complete)
- **What it means:** Separates backend scheduling, atomic job claiming, rate-limit backoff, crash recovery, and ambiguous-outcome reconciliation cleanly from the stateless Posts API client without trusting local idempotency keys for server deduplication.
- **Files Created / Updated:**
  - `app/scheduler.py`:
    - `resolve_schedule_utc()`: Converts `Asia/Kolkata` (or other IANA zone) local timestamps to normalized UTC ISO-8601 while rejecting DST spring-forward nonexistent gaps and handling fall-back folds deterministically.
    - `RetryPolicy`: Bounded exponential backoff (`base * 2^(attempt-1)` capped at `max_backoff_seconds`) and HTTP `429` `Retry-After` compliance.
    - `PublishScheduler`:
      - `recover_stale_locks()`: Converts expired `PUBLISHING` worker locks after restarts into `AMBIGUOUS_TIMEOUT` (`STALE_LOCK_RECOVERY`) rather than blindly resetting/resending uncertain attempts.
      - `_claim_next_due_job()`: Atomically verifies all 5 invariants (queue eligibility, active non-AI `APPROVED` record, matching `current_version_id`, SHA-256 content hash match, no duplicate published/in-flight job) under SQLite `BEGIN IMMEDIATE` before claiming.
      - `process_next_due_job()` / `run_pending()`: Verifies active personal token + `w_member_social`, executes a single `publish_text_post()` call, routes `429` rate limits to bounded backoff retries (`Retry-After` respected), halts `500`/`502`/`503`/`504`, `LinkedInTimeoutError`, `LinkedInTransportError`, and `2xx` missing-URN responses into `AMBIGUOUS_TIMEOUT` (never risking duplicate POSTs), and records permanent `4xx`/validation/reauth failures cleanly.
      - `reconcile_ambiguous_job()`, `reschedule_job()`, `cancel_job()`: Require non-AI human actor and re-verify approvals/hashes so rescheduling/cancellation cannot bypass approval or cause duplicates.
  - `app/__init__.py`: Exported `scheduler`.
  - `tests_backend/test_stage4_scheduler.py`: Offline tests for concurrent workers, duplicate claims, `Asia/Kolkata` + DST gaps/folds, all 5 pre-attempt guards, `429` `Retry-After` + backoff cap, `500/502/503/504` non-retry `AMBIGUOUS_TIMEOUT`, permanent 4xx, expired tokens, process restarts/stale locks, ambiguous outcomes, reconciliation, and cancellation/rescheduling.
  - `UPDATE_PLAN.md`: Updated Stage 4 critical duplicate-prevention fix record.

---

### Phase 2, Stage 5 — Authenticated Flask Approval Dashboard (Approved & Complete)
- **What it means:** Provides a private, responsive, server-rendered owner dashboard to inspect, diff, edit, approve, reject, schedule (`Asia/Kolkata`), cancel, and reconcile LinkedIn drafts and publishing outcomes with strict server-side authentication and session-derived actor identity.
- **Files Created / Updated:**
  - `app/dashboard/__init__.py`: Flask `create_app()` factory and blueprint routes for owner login/logout, lifecycle bucket views (`GENERATED`, `HUMANIZED`/`QUALITY_CHECKED`, `PENDING_APPROVAL`, `APPROVED`, `SCHEDULED`, `PUBLISHED`, `FAILED`, `AMBIGUOUS_TIMEOUT`, `REJECTED`/`CANCELLED`), draft inspection & diffing, edit/approve/reject/schedule/cancel/reschedule/reconcile actions, safe OAuth connect/callback/disconnect, and minimal `/healthz`.
  - `app/dashboard/security.py`: `ServerSessionManager` (opaque random session cookies, SHA-256 server-side tracking + rotation on login + logout invalidation, `HttpOnly`/`SameSite=Lax`/`Secure` in HTTPS deployments), `LoginThrottle` (5-attempt sliding-window lockout with `429` + `Retry-After`), session-bound HMAC CSRF protection, timing-equalized `werkzeug` password verification, and security headers.
  - `app/dashboard/queries.py`: Dashboard bucket counts, `Asia/Kolkata` schedule formatting alongside UTC, line-by-line version diffing, ambiguous outcome details, and sanitized publishing history/audit queries.
  - `app/dashboard/templates/`: Responsive HTML5/CSS templates (`base.html`, `login.html`, `overview.html`, `draft_detail.html`, `ambiguous.html`, `history.html`, `connection.html`, `error.html`) with Jinja2 auto-escaping and zero tokens/credentials in HTML or JS.
  - `app/__init__.py`: Exported `dashboard`.
  - `tests_backend/test_stage5_dashboard.py`: Offline Flask test client suite covering auth, throttling, session rotation/logout, secure cookies, CSRF, unauthenticated route protection, actor-spoofing rejection, version diffs, edit invalidation, approve/reject/schedule/cancel, ambiguous reconciliation, mocked OAuth connect/disconnect, `/healthz`, and zero secret leakage.
  - `UPDATE_PLAN.md`: Updated Stage 4 status and added Stage 5 record.

---

### Phase 2, Stage 6 — Operational Entrypoints, Security Documentation & End-to-End Verification (Implemented; Pending Review)
- **What it means:** Finalizes production-ready process separation between the single-process Flask WSGI dashboard and the backend scheduler CLI runner, documents setup/backup/security/single-process constraints, and validates the complete lifecycle end to end with mocked LinkedIn APIs.
- **Files Created / Updated:**
  - `app/scheduler_cli.py`: Separate scheduler worker CLI (`--check-config`, `--once`, `--loop`) with upfront config & cipher validation, `SIGINT`/`SIGTERM` graceful shutdown, redacted operational logging, and crash-recovery ticks.
  - `app/wsgi.py`: Single-process WSGI dashboard entrypoint (`create_wsgi_app`, lazy `application`) validating config & encryption key upfront without spawning background scheduler loops.
  - `app/__init__.py`: Exported `scheduler_cli` and `wsgi`.
  - `docs/SETUP.md`: Operational setup guide (Python 3.14.7 `.venv`, key & password-hash generation, `.env.backend`, LinkedIn Developer app permissions, HTTPS tunnel/domain requirements, single-process WSGI & scheduler commands, safe stop, and SQLite + key backup/recovery).
  - `docs/SECURITY.md`: Security architecture & threat controls (AI isolation, session restart persistence vs. single-process `LoginThrottle` constraint, AES-256-GCM tokens, conditional refresh, disconnect wipe, SHA-256 verification, and `AMBIGUOUS_TIMEOUT` non-retry & reconciliation policy).
  - `tests_backend/test_stage6_operational_e2e.py`: CLI validation/graceful-stop tests, WSGI startup & zero-scheduler-thread tests, session persistence/invalidation across app restarts, and full mocked E2E Phase 2 workflows (including edit invalidation, scheduled publication, and `503` ambiguous-timeout dashboard reconciliation).
  - `UPDATE_PLAN.md`: Updated Stage 5 status and added Stage 6 completion record.

---

### Post-Stage-6 Enhancements — Chat-to-Dashboard Bridge & Public Onboarding Guide
- **What it means:** Closes the handoff gap between Phase 1 chat skills and the Phase 2 approval dashboard using pure Python standard library (`scripts/save_draft.py`) without exposing any credentials, `.env.backend`, or approval authority to AI skills, plus adds a complete GitHub-ready integration guide (`LINKEDIN_INTEGRATION_GUIDE.md`).
- **Files Created / Updated:**
  - `scripts/save_draft.py`: Pure-stdlib CLI (`--content`, `--content-file`, `--stdin`, `--initial-text`/`--initial-file`, `--title`, `--topic`, `--hook`, `--cta`, `--hashtags`, `--audit-json`/`--audit-summary`) saving drafts into `data/linkedin_agent.db` strictly at `PENDING_APPROVAL` with 3-version provenance (`GENERATED` -> `HUMANIZED` -> `QUALITY_CHECKED`), SHA-256 hash, `<= 3000` char validation, and unresolved `[MY TAKE]` guard.
  - `LINKEDIN_INTEGRATION_GUIDE.md`: End-to-end onboarding guide for GitHub users covering cloning, `.venv`, LinkedIn Developer Portal products, HTTPS tunnel/domain setup, `.env.backend`, Phase 1 memory setup, connecting LinkedIn, bridging drafts via `scripts/save_draft.py`, dashboard approval/scheduling, scheduler CLI, and troubleshooting.
  - `references/operating-rules.md`, `skills/linkedin-post-writer/SKILL.md`, `skills/linkedin-repurposer/SKILL.md`, `README.md`: Documented `scripts/save_draft.py` and `LINKEDIN_INTEGRATION_GUIDE.md` cleanly within draft-only boundaries.
  - `tests/test_save_draft.py` & `tests_backend/test_stage6_operational_e2e.py`: Verified stdlib bridge behavior and full `save_draft.py` -> Flask dashboard -> owner approve/schedule -> mocked publish E2E flow.

---

### Manual Publishing Edition (`feat/linkedin-manual-studio`) — Stages 1–4 Complete
- **What it means:** Provides a completely independent, zero-API-credential Manual Publishing Edition on branch `feat/linkedin-manual-studio` using `data/manual_studio.db` and `app/manual_wsgi.py` while leaving Automated Edition (`data/linkedin_agent.db`, `app/wsgi.py`, `app/scheduler_cli.py`, `main`) intact.
- **Stage 1 (Foundation & Isolation):**
  - Added `ManualConfig` & `load_manual_config()` in `app/config.py`, `.env.manual.example`, `app/manual_wsgi.py`, and `create_manual_app()` in `app/dashboard/__init__.py` without OAuth, token encryption, LinkedIn API clients, or scheduler loops.
- **Stage 2 (Manual Lifecycle, Calendar Backend & Audit-Only URL Correction):**
  - Created `app/manual_service.py` (`ManualPublishingService`, `resolve_manual_schedule_utc`, `analyze_manual_schedule`, `utc_to_local`, `validate_manual_post_url`) supporting draft lifecycle, approval/SHA-256 verification, bidirectional timezone/DST handling (`Asia/Kolkata` default), past/gap rejection, overdue non-auto-publish protection, manual confirmation storing `manual_post_url` strictly in `audit_log.details_json` (`manual.published_confirmed`, leaving `publish_attempts.error_message` and `linkedin_post_urn` `NULL`), and missed/failed tracking (`MANUAL_MISSED` / `MANUAL_FAILED`).
  - Wired owner-authenticated CSRF-protected backend endpoints in `create_manual_app()` and verified via `tests_backend/test_manual_stage2.py`.
- **Stage 3 (Manual Studio Dashboard UI):**
  - Implemented homepage real DB stat buckets & upcoming reminders (`app/dashboard/templates/overview.html`), draft creation UI (`app/dashboard/templates/manual_new_draft.html` + `/drafts/new`), monthly/weekly/agenda calendar (`app/dashboard/templates/manual_calendar.html` + `/calendar`), step-by-step humanize/local quality check/approval/scheduling/confirmation workflow (`app/dashboard/templates/draft_detail.html`), CSP-safe clipboard & confirmation script (`app/dashboard/static/manual_studio.js`), and manual outcomes history (`app/dashboard/templates/history.html`), verified via `tests_backend/test_manual_stage3.py`.
- **Stage 4 (Documentation, Runtime Startup Check & Verification):**
  - Completed [`docs/MANUAL_STUDIO_SETUP.md`](docs/MANUAL_STUDIO_SETUP.md), [`docs/MANUAL_STUDIO_USER_GUIDE.md`](docs/MANUAL_STUDIO_USER_GUIDE.md), [`README.md`](README.md) edition comparison, and full offline regression/security/runtime verification.
