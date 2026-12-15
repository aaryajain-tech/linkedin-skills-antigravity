# Step-by-Step LinkedIn Integration & Automation Guide

This guide walks anyone cloning this repository from GitHub through connecting a **personal LinkedIn account**, setting up the **authenticated owner approval dashboard**, running the **scheduled publisher**, and using the **Antigravity AI skills** to draft authentic LinkedIn posts safely.

> **Security First:** Never commit `.env.backend`, `data/linkedin_agent.db`, `linkedin-memory/`, or encryption keys to Git, and never paste secrets or passwords into AI chats.

---

## How the System Works (Big Picture)

This repository keeps **AI content drafting** strictly separated from **LinkedIn credentials and publishing**:

1. **AI Drafting Layer (`skills/`, `lib/`, Phase 1 — pure Python stdlib):**
   - Runs locally in Antigravity chat using your notes, interviews, and local `./linkedin-memory/`.
   - Runs mandatory humanization (`linkedin-humanizer`) and a 9-point quality audit.
   - Has **zero access** to `.env.backend`, OAuth tokens, client secrets, or publishing endpoints, and can **never** approve or publish its own drafts.
2. **Owner Approval Dashboard (`app/dashboard/`, `app/wsgi.py`, Phase 2 — Flask):**
   - Private single-process web console where **only you** (the authenticated owner) can inspect drafts, compare versions, edit text, approve/reject posts, schedule dates/times in `Asia/Kolkata`, connect/disconnect LinkedIn, and reconcile ambiguous outcomes.
3. **Scheduler & LinkedIn Publisher (`app/scheduler_cli.py`, `app/publisher.py`, `app/oauth.py`):**
   - Separate backend worker that publishes only **owner-approved, SHA-256 hash-verified** text posts to your personal profile (`urn:li:person:...`) via LinkedIn's official `POST https://api.linkedin.com/rest/posts` API.

---

## Prerequisites

- **Python:** `Python 3.10+` for Phase 1 scripts (`Python 3.14.7` verified for the Phase 2 backend).
- **Git:** To clone the repository cleanly.
- **A LinkedIn Developer Application** (free at LinkedIn Developers).
- **An HTTPS callback URL** pointing to `/auth/linkedin/callback` (a trusted HTTPS tunnel such as Cloudflare Tunnel or ngrok for local development, or a staging/production HTTPS domain). LinkedIn OAuth cannot rely on unencrypted `http://` or self-signed `localhost` certificates, and this backend explicitly rejects `http://` and loopback hosts.

---

## Step 1: Clone the Repository & Set Up `.venv`

### Windows (PowerShell 5.1)
```powershell
git clone <YOUR_GITHUB_REPO_URL>
cd linkedin-skills

python -m venv .venv
.\.venv\Scripts\Activate.ps1
python -m pip install --upgrade pip
pip install -r requirements-backend.txt
```

### Linux / macOS
```bash
git clone <YOUR_GITHUB_REPO_URL>
cd linkedin-skills

python3 -m venv .venv
source .venv/bin/activate
python -m pip install --upgrade pip
pip install -r requirements-backend.txt
```

Verify the offline test suites before adding any credentials:
```powershell
python -m unittest discover -s tests_backend -v
python scripts/selftest.py
```

---

## Step 2: Create & Configure Your LinkedIn Developer App

1. Sign in to the [LinkedIn Developer Portal](https://www.linkedin.com/developers/apps) and click **Create app** (or open your existing app).
2. Under the **Products** tab, request and confirm access to **both** products:
   - **Sign In with LinkedIn using OpenID Connect** — provides `openid` and `profile` scopes (used by the backend to verify your identity via `/v2/userinfo`).
   - **Share on LinkedIn** — provides `w_member_social` scope (required to publish posts to your personal profile).
   - **Important:** Do not assume `w_member_social` is active until LinkedIn approves the **Share on LinkedIn** product on your app. The backend checks granted scopes during OAuth and blocks publishing if `w_member_social` was not granted.
   - Company/organization scopes (`w_organization_social`, etc.) are intentionally unsupported and blocked because this system is **personal-profile-only**.
3. Open the **Auth** tab and copy:
   - **Client ID**
   - **Client Secret**
4. Under **Authorized redirect URLs for your app**, add your exact HTTPS callback URL ending in `/auth/linkedin/callback`, for example:
   ```text
   https://your-tunnel-or-domain.example/auth/linkedin/callback
   ```

---

## Step 3: Set Up HTTPS Routing (If Running on Your Local Machine)

The backend requires `LINKEDIN_REDIRECT_URI` to use `https://` and blocks `localhost`, `127.0.0.1`, `::1`, and `0.0.0.0` (see `app/config.py`).

If you are running the dashboard locally on `127.0.0.1:8080`:
1. Start a trusted HTTPS tunnel pointing to `http://127.0.0.1:8080` (for example, Cloudflare Tunnel or ngrok), **or** deploy behind a staging/production HTTPS reverse proxy (Nginx/Caddy) forwarding to `127.0.0.1:8080`.
2. Take the resulting `https://...` hostname and append `/auth/linkedin/callback`.
3. Confirm that exact string is registered in **both**:
   - LinkedIn Developer Portal -> **Auth -> Authorized redirect URLs**
   - Your local `.env.backend` file -> `LINKEDIN_REDIRECT_URI`

---

## Step 4: Generate Local Secrets & Create `.env.backend`

1. Copy the non-secret template file (never edit `.env.backend.example` with real secrets):

   **Windows PowerShell:**
   ```powershell
   Copy-Item .env.backend.example .env.backend
   ```
   **Linux / macOS:**
   ```bash
   cp .env.backend.example .env.backend
   ```

2. With `.venv` activated, generate your three local security values:
   ```bash
   # 1. AES-256-GCM encryption key for OAuth tokens at rest (TOKEN_ENCRYPTION_KEY)
   python -c "from app.crypto import generate_encryption_key; print(generate_encryption_key())"

   # 2. Session & CSRF HMAC signing secret (DASHBOARD_SECRET_KEY)
   python -c "import secrets; print(secrets.token_urlsafe(48))"

   # 3. Salted password hash for your local dashboard login (DASHBOARD_ADMIN_PASSWORD_HASH)
   #    Choose a strong dashboard password — NEVER enter your LinkedIn account password here.
   python -c "import getpass; from werkzeug.security import generate_password_hash; print(generate_password_hash(getpass.getpass('Dashboard owner password: ')))"
   ```

3. Open `.env.backend` and fill in every variable:

   | Variable | What to Set | Notes |
   |---|---|---|
   | `APP_ENV` | `development`, `staging`, or `production` | `staging` and `production` automatically enable the `Secure` flag on session cookies. |
   | `APP_TIMEZONE` | `Asia/Kolkata` (or your IANA timezone) | Controls dashboard display and schedule conversion into UTC. |
   | `SQLITE_DB_PATH` | `data/linkedin_agent.db` | Gitignored SQLite database path; stored separately from `.env.backend` keys. |
   | `LINKEDIN_CLIENT_ID` | Your app's Client ID | From LinkedIn Developer Portal -> Auth. |
   | `LINKEDIN_CLIENT_SECRET` | Your app's Client Secret | Never logged, never passed to AI/UI. |
   | `LINKEDIN_REDIRECT_URI` | `https://.../auth/linkedin/callback` | Must match LinkedIn Developer Portal character-for-character. |
   | `LINKEDIN_SCOPES` | `openid profile w_member_social` | Least-privilege personal-profile scopes. |
   | `LINKEDIN_API_VERSION` | `202611` (or current active `YYYYMM`) | Sent in `LinkedIn-Version` header to `/rest/posts`. |
   | `TOKEN_ENCRYPTION_KEY` | Output of command #1 above | Used by `TokenCipher` (`AES-256-GCM`). |
   | `DASHBOARD_SECRET_KEY` | Output of command #2 above | Signs server-side CSRF tokens and login checks. |
   | `DASHBOARD_ADMIN_USER` | e.g., `yourname` | Cannot be an AI-reserved name (`ai`, `agent`, `llm`, etc.). |
   | `DASHBOARD_ADMIN_PASSWORD_HASH` | Output of command #3 above | Verified via `werkzeug.security.check_password_hash`. |

4. Validate your configuration and initialize `data/linkedin_agent.db`:
   ```powershell
   .\.venv\Scripts\python.exe -m app.scheduler_cli --check-config
   ```
   You should see `Configuration and SQLite check succeeded cleanly.` (with all secrets redacted in logs).

---

## Step 5: Set Up Your AI Voice & Story Memory (Phase 1)

Before asking the AI to draft posts in your voice, initialize your local author memory folder (`./linkedin-memory/`, gitignored):

```powershell
python scripts/memory.py init
python scripts/memory.py where
```

Inside Antigravity (opening this repository as your workspace):
- **Voice Profile (`voice-profile.md`):** Paste 3–6 of your real past LinkedIn posts and ask the agent to run `linkedin-humanizer --mode profile` so future drafts match your natural rhythm and tone.
- **Story Bank (`story-bank.md`):** Ask `linkedin-interviewer` to interview you about your work, metrics, lessons, and projects. It stores facts locally without ever inventing numbers or experiences.

---

## Step 6: Start the Dashboard & Connect Your LinkedIn Account

> **Single-Process Rule:** Always run the Flask dashboard as **one OS process** (`workers=1`, optionally multi-threaded) because `LoginThrottle` stores failed-login counters in process memory. Never run the scheduler loop inside Flask workers.

1. Start the dashboard server (bound safely to `127.0.0.1:8080` behind your HTTPS tunnel/proxy):

   - **Local development (Windows or Linux/macOS):**
     ```powershell
     .\.venv\Scripts\python.exe -m app.wsgi
     ```
   - **Staging / Production single-process WSGI:**
     ```bash
     # Linux / macOS (single worker, 4 threads)
     gunicorn -w 1 --threads 4 -b 127.0.0.1:8080 app.wsgi:application
     ```
     ```powershell
     # Windows (install waitress in .venv if needed, single process, 4 threads)
     waitress-serve --host=127.0.0.1 --port=8080 --threads=4 --call app.wsgi:create_wsgi_app
     ```

2. Open your HTTPS dashboard URL (for example `https://your-tunnel-or-domain.example/login`) in a browser.
3. Sign in with `DASHBOARD_ADMIN_USER` and the plaintext password corresponding to `DASHBOARD_ADMIN_PASSWORD_HASH`. *(5 repeated wrong attempts trigger an HTTP `429` lockout.)*
4. Click **LinkedIn Connection** (`/connection`) in the top navigation bar, then click **Connect / Reauthorize Personal LinkedIn Account**.
5. Sign in to LinkedIn on LinkedIn's official consent screen and approve access.
6. LinkedIn redirects back to `/auth/linkedin/callback`, where the backend:
   - validates the single-use HMAC-signed CSRF `state`,
   - exchanges the authorization `code`,
   - inspects active scopes via `/oauth/v2/introspectToken`,
   - verifies your personal profile via `/v2/userinfo` (`urn:li:person:...`), and
   - encrypts your tokens with `AES-256-GCM` before storing them in SQLite.
7. Confirm `/connection` displays:
   - **Status:** `CONNECTED`
   - **Publishing Permission (`w_member_social`):** `Verified`
   - **Personal Author URN:** `urn:li:person:...`

---

## Step 7: Draft, Approve, Schedule, and Automate Posts

### A. Drafting Posts With the AI Agent (Chat Skills)
When you open this workspace in Antigravity and ask for a post (for example, about a tech meetup you attended or a competition you won):
1. Tell the agent your topic or paste your raw notes/transcript.
   - **Tip for events/competitions:** Say *"Interview me first using `linkedin-interviewer` about this event before drafting"* so it asks 5–8 focused questions (`Moment`, `Number`, `Correction`, `Opposition`, `Ask`) one at a time and grounds the draft in real facts.
2. `linkedin-post-writer` runs the 7-step workflow, automatically calls `linkedin-humanizer`, runs the 9-point authenticity/quality audit, and returns your draft package.
3. **Important Note on Tagging People (`@mentions`):**
   - Because scraping and automated profile lookups are blocked, the agent **cannot** look up other people's LinkedIn member URNs (`urn:li:person:...`).
   - Any `@Person Name` included in text is plain text. If you want clickable LinkedIn `@mention` notifications, either copy-paste the draft into LinkedIn manually and pick each person from LinkedIn's `@` autocomplete menu, or edit the post on LinkedIn after publication to tag them.

### B. Moving a Draft Into the Approval Dashboard
Use the pure-stdlib bridge script `scripts/save_draft.py` to push a finalized (generated -> humanized -> quality-checked, zero `[MY TAKE]` placeholders) chat draft into `data/linkedin_agent.db` strictly at **`PENDING_APPROVAL`**:

```powershell
python scripts/save_draft.py `
  --title "Tech Meetup Takeaways" `
  --topic "Tech Meetup" `
  --hook "Three things changed how I benchmark latency." `
  --cta "What benchmark surprised your team recently?" `
  --hashtags "#Engineering,#DistributedSystems" `
  --audit-summary "Passed 9-point authenticity audit" `
  --content "Your final humanized post text here."
```

You can also read long posts from a file or stdin:
```powershell
python scripts/save_draft.py --title "Competition Win" --content-file .\draft.txt
```

`scripts/save_draft.py` reads zero credentials or `.env.backend` files, records full 3-stage provenance (`GENERATED` -> `HUMANIZED` -> `QUALITY_CHECKED`) with a SHA-256 hash, and can **never** approve, schedule, or publish a post. You still review, approve, and schedule it inside the Flask dashboard.

### C. Reviewing, Editing, Approving, and Scheduling in the Dashboard
1. Open the dashboard (`/`), click **Pending Approval**, and select your draft (`/drafts/<id>`).
2. Review the active content, SHA-256 hash, version comparison diff, and audit notes:
   - **Edit:** Saves a new `EDITED` version, recalculates SHA-256, and automatically invalidates any prior approval and cancels queued jobs.
   - **Approve:** Records your explicit owner approval (`decided_by` derived strictly from your server-side login session) locked to that exact SHA-256 hash.
   - **Reject:** Marks the draft `REJECTED`.
3. Once `APPROVED`, enter a date and time in `Asia/Kolkata` (converted internally to UTC) and click **Queue for Scheduled Publishing**.

### D. Running the Scheduler Worker (Second Terminal / Background Service)
In a **separate** terminal or OS scheduled task:

- **One-shot run (great for Task Scheduler / cron every 1–5 minutes):**
  ```powershell
  .\.venv\Scripts\python.exe -m app.scheduler_cli --once
  ```
- **Continuous polling worker:**
  ```powershell
  .\.venv\Scripts\python.exe -m app.scheduler_cli --loop --poll-seconds 30
  ```

Press `Ctrl+C` (`SIGINT`) or send `SIGTERM` to stop either process cleanly.

---

## Step 8: Handling Ambiguous Outcomes, Expiry, Disconnect & Backups

### Ambiguous Publishing Outcomes (`AMBIGUOUS_TIMEOUT`)
Because LinkedIn's `POST /rest/posts` does not guarantee server-side deduplication on client timeouts or `5xx` errors, the scheduler **never** auto-retries `HTTP 500/502/503/504`, network timeouts, dropped connections, `2xx` responses missing `x-restli-id`, or stale worker locks after restarts.
- Instead, the job stops in `AMBIGUOUS_TIMEOUT`.
- Open `/ambiguous` in the dashboard, check your LinkedIn profile feed manually to verify whether the post appeared, check the confirmation box, and submit reconciliation (`PUBLISHED` with the post URN, or `FAILED`/`CANCELLED`).

### Token Expiry & Disconnect
- LinkedIn access tokens typically expire after 60 days; programmatic refresh tokens are issued only to eligible LinkedIn partner apps.
- If your token expires without refresh support (or refresh fails), status becomes `EXPIRED`—open `/connection` and click **Connect / Reauthorize Personal LinkedIn Account**.
- To revoke local access at any time, open `/connection` and click **Disconnect & Wipe Local Credentials** (erases encrypted tokens and marks `DISCONNECTED`).

### Database & Key Backups
- Back up `data/linkedin_agent.db` (SQLite online backup) and your `TOKEN_ENCRYPTION_KEY` **in separate secure locations**.
- If you restore `data/linkedin_agent.db` without the exact `TOKEN_ENCRYPTION_KEY` used to encrypt it, stored tokens cannot be decrypted; simply disconnect and reauthorize LinkedIn on `/connection`.

---

## Troubleshooting

| Symptom | Cause & Fix |
|---|---|
| `ConfigError: LINKEDIN_REDIRECT_URI cannot target localhost/loopback` | Register an `https://` tunnel or real domain ending in `/auth/linkedin/callback` instead of `localhost` / `127.0.0.1`. |
| `/connection` says `w_member_social` **Not Verified** | Your LinkedIn Developer App lacks approved **Share on LinkedIn** product access. Enable it in the LinkedIn Developer Portal, then reconnect. |
| Dashboard login returns `HTTP 429 Too Many Requests` | `LoginThrottle` locked repeated wrong password attempts. Wait for the `Retry-After` window (default 15 minutes). |
| Scheduled post stopped in `FAILED` (`REAUTHORIZATION_REQUIRED`) | Your LinkedIn token expired or account was disconnected. Reconnect on `/connection`, verify the draft on `/drafts/<id>`, and reschedule. |
| Mentioned `@Name` posted as plain text | Automated `/rest/posts` sends plain text and does not look up LinkedIn member URNs. Edit the published post on LinkedIn UI to tag profiles, or copy-paste manually when mentions are required. |
