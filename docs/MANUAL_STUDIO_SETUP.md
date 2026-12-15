# Manual Publishing Studio — Setup & Operations Guide

The **Manual Publishing Edition** (`feat/linkedin-manual-studio`) runs the Antigravity LinkedIn content studio and private owner approval dashboard **without** a LinkedIn Developer app, LinkedIn OAuth, API tokens, HTTPS tunnels, or background publishing workers.

> **Important:** Manual Publishing Studio **never** calls LinkedIn APIs and **never** publishes automatically. You remain in complete manual control of posting on LinkedIn.

---

## 1. Prerequisites

- Python 3.10+ (verified on Python 3.14.7).
- Existing Phase 1 skills (`lib/` and `scripts/` require Python standard library only).
- A local Python virtual environment (`.venv`) for running the Flask Manual Studio dashboard.

---

## 2. Python Virtual Environment & Dependencies

Create and activate `.venv` from the repository root, then install backend packages inside `.venv` only:

```powershell
python -m venv .venv
.\.venv\Scripts\Activate.ps1
python -m pip install --upgrade pip
pip install -r requirements-backend.txt
```

### Dependency Breakdown
- **Required by Manual Studio runtime:** `Flask>=3.1.0` (web dashboard + Werkzeug password hashing), `python-dotenv>=1.0.1` (`.env.manual` loading), `tzdata>=2025.1` (`Asia/Kolkata` and IANA timezone database on Windows).
- **Automated-Edition only (unused in Manual Studio runtime):** `cryptography`, `requests`. Manual Studio does not import or initialize OAuth, token encryption, LinkedIn API clients, or scheduler workers.
- **Optional maintainer dependency:** `PyYAML>=6.0.4` (`requirements-dev.txt`) for optional `scripts/check_frontmatter.py` validation.

---

## 3. Manual Environment Configuration

Copy the non-secret template `.env.manual.example` to `.env.manual` (which is gitignored):

```powershell
Copy-Item .env.manual.example .env.manual
```

Manual mode requires **only** local dashboard settings:

| Variable | Required | Default / Example | Purpose |
|---|---|---|---|
| `APP_ENV` | Yes | `development` | Environment mode (`development`, `staging`, `production`) |
| `APP_TIMEZONE` | Yes | `Asia/Kolkata` | Local display & calendar timezone (UTC stored internally) |
| `SQLITE_DB_PATH` | Yes | `data/manual_studio.db` | Dedicated Manual Studio SQLite DB (separate from Automated Edition) |
| `DASHBOARD_SECRET_KEY` | Yes | *(random 48-byte URL-safe string)* | Server-side session & CSRF HMAC signing key |
| `DASHBOARD_ADMIN_USER` | Yes | `owner` | Owner login username (never `ai_agent` or bot names) |
| `DASHBOARD_ADMIN_PASSWORD_HASH` | Yes | *(Werkzeug salted hash)* | Local dashboard password hash (**not** your LinkedIn password) |

**No LinkedIn API settings required:** You do **not** configure `LINKEDIN_CLIENT_ID`, `LINKEDIN_CLIENT_SECRET`, `LINKEDIN_REDIRECT_URI`, or `TOKEN_ENCRYPTION_KEY`.

---

## 4. Generating Secrets & Password Hash

Run these commands inside `.venv` without committing or sharing the outputs:

**Generate `DASHBOARD_SECRET_KEY`:**
```powershell
.\.venv\Scripts\python.exe -c "import secrets; print(secrets.token_urlsafe(48))"
```

**Generate `DASHBOARD_ADMIN_PASSWORD_HASH` (never use your LinkedIn password):**
```powershell
.\.venv\Scripts\python.exe -c "import getpass; from werkzeug.security import generate_password_hash; print(generate_password_hash(getpass.getpass('Manual Studio password: ')))"
```

Paste those generated values into your local `.env.manual`. Verify `.gitignore` keeps `.env.manual` and `data/` untracked (`git status` should never list them).

---

## 5. Database Initialization

`data/manual_studio.db` initializes automatically with foreign keys and the 7-table schema when:
- `app/manual_wsgi.py` starts up, or
- you push a chat-authored draft via:

```powershell
python scripts/save_draft.py --db-path data/manual_studio.db --title "Draft Title" --content-file .\draft.txt
```

Keep Automated Edition data (`data/linkedin_agent.db`) completely separate. Never point `SQLITE_DB_PATH` in `.env.manual` at `data/linkedin_agent.db`.

---

## 6. Local Startup & Accessing the Dashboard

Start the standalone Manual Studio WSGI application:

```powershell
.\.venv\Scripts\python.exe -m app.manual_wsgi
```

Default bind host and port: `127.0.0.1:8080` (override safely with `MANUAL_STUDIO_HOST` / `MANUAL_STUDIO_PORT` or pass custom env file via `MANUAL_STUDIO_ENV_FILE`).

- **Login:** `http://127.0.0.1:8080/login`
- **Dashboard Home:** `http://127.0.0.1:8080/`
- **New Draft:** `http://127.0.0.1:8080/drafts/new`
- **Content Calendar:** `http://127.0.0.1:8080/calendar`
- **Publishing History & Audit:** `http://127.0.0.1:8080/history`
- **Liveness Probe (no secrets):** `http://127.0.0.1:8080/healthz`

Press `Ctrl+C` in the terminal to stop the server cleanly. Single-process deployment is recommended because active session state is tracked in memory alongside SQLite audit events.

---

## 7. Verification & Troubleshooting

**Run offline test & security checks:**
```powershell
.\.venv\Scripts\python.exe -m unittest discover -s tests_backend -v
python3 scripts/selftest.py
python3 scripts/check_no_secrets.py
python3 scripts/check_markdown_references.py
```

**Common issues:**
- **Startup fails with `Missing required secrets`:** Check that `.env.manual` exists in the repo root (or `MANUAL_STUDIO_ENV_FILE` points to it) and both `DASHBOARD_SECRET_KEY` and `DASHBOARD_ADMIN_PASSWORD_HASH` are replaced with real generated values.
- **`Cannot schedule in the past` or DST error:** All dates use `APP_TIMEZONE` (`Asia/Kolkata` by default). Ensure your local date and time are in the future and valid in the configured timezone.
- **Clipboard button asks you to press `Ctrl+C` manually:** Some HTTP/non-HTTPS browser contexts restrict `navigator.clipboard`; the fallback selects the unmodified approved text box cleanly so you can copy manually without altering the content.
- **Blocked login attempts (HTTP 429):** Wait for the lockout window after 5 consecutive failed password attempts.

For daily workflows, see [`MANUAL_STUDIO_USER_GUIDE.md`](MANUAL_STUDIO_USER_GUIDE.md).
