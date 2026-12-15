# Manual Publishing Edition — Preliminary Setup Guide (Stage 1)

The **Manual Publishing Edition** (`feat/linkedin-manual-studio`) runs the Antigravity LinkedIn content studio and private owner approval dashboard **without** requiring a LinkedIn Developer app, LinkedIn OAuth, API tokens, HTTPS tunnels, or automated publishing workers.

> **Stage 1 Status:** This preliminary guide covers Stage 1 (manual configuration, separate `data/manual_studio.db` database, and standalone `app/manual_wsgi.py` startup). Content calendar views and manual publishing confirmation belong to upcoming stages.

---

## 1. Prerequisites & Virtual Environment

Activate the existing `.venv` (or create one from `requirements-backend.txt`):

```powershell
.\.venv\Scripts\Activate.ps1
```

## 2. Configure `.env.manual`

1. Copy the non-secret template:
   ```powershell
   Copy-Item .env.manual.example .env.manual
   ```
2. Generate your dashboard signing secret and local owner password hash (never your LinkedIn password):
   ```powershell
   .\.venv\Scripts\python.exe -c "import secrets; print(secrets.token_urlsafe(48))"
   .\.venv\Scripts\python.exe -c "import getpass; from werkzeug.security import generate_password_hash; print(generate_password_hash(getpass.getpass('Manual Studio password: ')))"
   ```
3. Populate `.env.manual`:
   - `APP_ENV=development`
   - `APP_TIMEZONE=Asia/Kolkata`
   - `SQLITE_DB_PATH=data/manual_studio.db` *(kept strictly separate from Automated Edition's `data/linkedin_agent.db`)*
   - `DASHBOARD_SECRET_KEY=...`
   - `DASHBOARD_ADMIN_USER=...`
   - `DASHBOARD_ADMIN_PASSWORD_HASH=...`

No `LINKEDIN_CLIENT_ID`, `LINKEDIN_CLIENT_SECRET`, `LINKEDIN_REDIRECT_URI`, or `TOKEN_ENCRYPTION_KEY` is required.

## 3. Launch Manual Studio

```powershell
.\.venv\Scripts\python.exe -m app.manual_wsgi
```

Open `http://127.0.0.1:8080/login` in your browser and sign in with `DASHBOARD_ADMIN_USER` and your local password. Press `Ctrl+C` in the terminal to stop the server cleanly.

To stage a finalized chat draft into `data/manual_studio.db` at `PENDING_APPROVAL`:
```powershell
python scripts/save_draft.py --db-path data/manual_studio.db --title "Draft Title" --content-file .\draft.txt
```
