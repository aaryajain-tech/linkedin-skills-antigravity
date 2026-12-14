# Operational Setup & Deployment Guide (Phase 2 Backend)

This guide covers setting up, running, backing up, and safely stopping the Phase 2 backend (`app/`) alongside the completed Phase 1 draft-only Antigravity skills (`skills/`).

> **Important:** Never paste LinkedIn passwords, Client Secrets, OAuth tokens, encryption keys, or password hashes into AI chats or Git-tracked files.

---

## 1. Python Virtual Environment Setup (Python 3.14.7)

Phase 1 (`lib/`, `scripts/`) uses pure Python standard library only. Phase 2 backend dependencies live in an isolated virtual environment `.venv/` configured from `requirements-backend.txt`.

### Windows PowerShell 5.1
```powershell
python -m venv .venv
.\.venv\Scripts\Activate.ps1
python -m pip install --upgrade pip
pip install -r requirements-backend.txt
```

### Linux / macOS
```bash
python3 -m venv .venv
source .venv/bin/activate
python -m pip install --upgrade pip
pip install -r requirements-backend.txt
```

---

## 2. Generate Cryptographic Keys & Owner Password Hash

Keep all generated secrets outside Git (`.gitignore` excludes `.env*` except `.env.backend.example`, `data/`, `*.db`, `*.key`, and `*.pem`).

Run these inside your activated `.venv` to generate local values for `.env.backend`:

```bash
# 1. Generate 256-bit AES-GCM token encryption key (TOKEN_ENCRYPTION_KEY)
python -c "from app.crypto import generate_encryption_key; print(generate_encryption_key())"

# 2. Generate Flask/CSRF signing secret (DASHBOARD_SECRET_KEY)
python -c "import secrets; print(secrets.token_urlsafe(48))"

# 3. Generate salted owner password hash (DASHBOARD_ADMIN_PASSWORD_HASH)
python -c "import getpass; from werkzeug.security import generate_password_hash; print(generate_password_hash(getpass.getpass('Dashboard owner password: ')))"
```

---

## 3. Environment Configuration (`.env.backend`)

1. Copy the template:
   ```powershell
   Copy-Item .env.backend.example .env.backend
   ```
2. Populate `.env.backend` locally:
   - `APP_ENV`: `development`, `staging`, or `production` (`staging`/`production` enable `Secure` session cookies automatically).
   - `APP_TIMEZONE`: `Asia/Kolkata` (default scheduling display/conversion timezone).
   - `SQLITE_DB_PATH`: `data/linkedin_agent.db` (keep separate from backups of keys).
   - `LINKEDIN_CLIENT_ID` & `LINKEDIN_CLIENT_SECRET`: From your LinkedIn Developer application.
   - `LINKEDIN_REDIRECT_URI`: Must match an exact **HTTPS** callback URI registered in LinkedIn Developer Portal (e.g., `https://your-tunnel.example.com/auth/linkedin/callback`). `http://` and loopback hosts (`localhost`, `127.0.0.1`, `::1`) are rejected.
   - `LINKEDIN_SCOPES`: `openid profile w_member_social` (personal-profile publishing only).
   - `LINKEDIN_API_VERSION`: Monthly LinkedIn version header `YYYYMM` (e.g. `202611`).
   - `TOKEN_ENCRYPTION_KEY`, `DASHBOARD_SECRET_KEY`, `DASHBOARD_ADMIN_USER`, `DASHBOARD_ADMIN_PASSWORD_HASH`.

Verify configuration before starting either service:
```powershell
.\.venv\Scripts\python.exe -m app.scheduler_cli --check-config
```

---

## 4. LinkedIn Developer App & OAuth Redirect Setup

1. In the LinkedIn Developer Portal, request and confirm **both** products on your application:
   - **Sign In with LinkedIn using OpenID Connect** (grants `openid` and `profile` for `/v2/userinfo` identity verification).
   - **Share on LinkedIn** (grants `w_member_social` for personal `POST /rest/posts`).
2. Do **not** assume `w_member_social` is automatically granted—the backend inspects granted scopes via token exchange and `/oauth/v2/introspectToken`, and blocks publishing whenever `w_member_social` is absent.
3. Register the exact `LINKEDIN_REDIRECT_URI` under your app's **Authorized redirect URLs for your app**.
4. **HTTPS Requirements:** LinkedIn requires trusted HTTPS callbacks; do not rely on unencrypted HTTP or untrusted self-signed `localhost` certificates. For local development, terminate TLS via a trusted HTTPS tunnel or staging domain pointing to `127.0.0.1:8080`.

---

## 5. Network & Access Restrictions

- Bind the Flask dashboard exclusively to loopback (`127.0.0.1:8080`) behind a trusted HTTPS reverse proxy or tunnel; never expose unencrypted Flask directly to the public internet.
- Restrict access at your firewall/reverse proxy or VPN if used privately.
- Never place `.env.backend` or backup `.key` files inside web-served directories.

---

## 6. Starting & Stopping the Two Processes

Keep the web dashboard and scheduler worker in **two separate OS processes** so Flask never starts duplicate scheduler loops.

### Dashboard Process (Single-Process Deployment)
> **Important:** Run the Flask dashboard strictly as a **single process** (`workers=1`, optionally multi-threaded) because login brute-force throttling state is in-process memory.

- **Local development (behind trusted HTTPS tunnel):**
  ```powershell
  .\.venv\Scripts\python.exe -m app.wsgi
  ```
- **Production / Staging single-process WSGI (Linux with gunicorn, or Windows with waitress):**
  ```bash
  # Linux (single worker, 4 threads)
  gunicorn -w 1 --threads 4 -b 127.0.0.1:8080 app.wsgi:application
  ```
  ```powershell
  # Windows (single process, 4 threads)
  .\.venv\Scripts\waitress-serve.exe --host=127.0.0.1 --port=8080 --threads=4 --call app.wsgi:create_wsgi_app
  ```

### Scheduler Worker Process
- **Single deterministic pass (cron / Task Scheduler / smoke check):**
  ```powershell
  .\.venv\Scripts\python.exe -m app.scheduler_cli --once
  ```
- **Continuous polling worker:**
  ```powershell
  .\.venv\Scripts\python.exe -m app.scheduler_cli --loop --poll-seconds 30
  ```

### Safe Shutdown
- Press `Ctrl+C` (`SIGINT`) or send `SIGTERM` to the scheduler CLI process: it sets an internal stop event and exits **only after** finishing any in-flight tick cleanly.
- If a worker crashes unexpectedly while holding a `PUBLISHING` lock, the next scheduler startup automatically moves expired locks to `AMBIGUOUS_TIMEOUT` rather than risking a duplicate post.
- Stop the WSGI dashboard via `Ctrl+C` or `SIGTERM` cleanly.

---

## 7. SQLite Backup & Recovery (Plus Key Separation)

- **Two separate backup assets are required:**
  1. Consistent SQLite online backup of `data/linkedin_agent.db` (`sqlite3 data/linkedin_agent.db ".backup 'backup.db'"`).
  2. Encrypted offline vault copy of `TOKEN_ENCRYPTION_KEY` (stored **separately** from database backups).
- If `data/linkedin_agent.db` is restored without the matching `TOKEN_ENCRYPTION_KEY`, encrypted OAuth tokens cannot be decrypted; you must click **Disconnect** and reauthorize LinkedIn OAuth via `/connection`.
- Note: Re-keying / changing `TOKEN_ENCRYPTION_KEY` requires disconnecting and reconnecting your LinkedIn account unless tokens are first decrypted with the old key and re-encrypted.
