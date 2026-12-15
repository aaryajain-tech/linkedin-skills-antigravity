# Manual Publishing Studio — User Guide

Manual Publishing Studio gives you an end-to-end editorial workflow—drafting, humanization tracking, local quality checks, SHA-256 approval locking, calendar planning, exact text copying, and manual publication confirmation—without connecting LinkedIn API credentials or running automated publishers.

---

## 1. Dashboard Overview (`/`)

After logging in at `/login`, the homepage displays live database counts and quick links:
- **Total Drafts**, **Awaiting Approval**, **Raw Drafts**, **Humanized / Audited**, **Approved**, **Scheduled**, **Published**, **Rejected**, **Missed / Failed**, and **Cancelled**.
- **Upcoming Scheduled Posts (`Asia/Kolkata`):** Lists active `QUEUED` reminder slots chronologically. Any item whose scheduled time has passed is clearly flagged **`OVERDUE — Awaiting Confirmation`**. Nothing is ever auto-published.
- **Recently Modified Drafts:** Click any stat card to filter drafts by lifecycle bucket, or click any draft title to open its detail view.

---

## 2. Creating Drafts (`/drafts/new`)

You can create drafts in two ways:
1. **In the Web Studio (`/drafts/new`):**
   - Enter an internal **Title / Label**, optional **Topic** and **Target Audience**, your **LinkedIn Post Content**, and optional **Hook** / **CTA**.
   - Choose either:
     - **Save as Raw Draft (`GENERATED`):** Saves version `v1` at `GENERATED` so you can work through humanization and quality checks step by step.
     - **Save & Run Local Quality Audit (`PENDING_APPROVAL`):** Records your exact entered text cleanly through `HUMANIZED` and `QUALITY_CHECKED` local checks (length <= 3,000 chars, no unresolved placeholders like `TODO`/`[insert ...]`, generic cliché advisories) without rewriting or inventing claims, then moves it to `PENDING_APPROVAL`.
2. **From Antigravity Chat Skills (`scripts/save_draft.py`):**
   - Generate, humanize, and audit a post in chat using `linkedin-post-writer` or `linkedin-repurposer`, then stage it into `data/manual_studio.db`:
     ```powershell
     python scripts/save_draft.py --db-path data/manual_studio.db --title "Post Title" --content-file .\draft.txt
     ```

---

## 3. Editing, Humanization & Quality Checks (`/drafts/<id>`)

Each draft detail page shows current content, active version (`vN`), lifecycle state, creation/updated timestamps, humanization status, quality-check report, version diff comparison, approval history, and publication history.

- **Step 2 (`GENERATED` -> `HUMANIZED`):** Refine rhythm, clarity, and natural author voice without fabricating personal experiences or metrics, then click **Save Humanized Version**.
- **Step 3 (`HUMANIZED` -> `QUALITY_CHECKED` / `PENDING_APPROVAL`):** Click **Run Quality Audit & Submit for Approval** to run deterministic local checks. Blocking issues (such as unresolved placeholders or exceeding 3,000 characters) hold the draft at `QUALITY_CHECKED` until edited.
- **Editing & Version Comparison:** Editing creates a new `EDITED` version, recalculates SHA-256, compares line diffs against earlier versions, **invalidates any previous approval**, and **cancels any active scheduled slot** so edited text can never be scheduled or copied without re-approval.

---

## 4. Owner Approval & Rejection

Only the authenticated human owner can approve or reject drafts (`PENDING_APPROVAL`, `QUALITY_CHECKED`, or `EDITED`):
- **Approve Current Version:** Computes and verifies SHA-256 against the current version, records an active `APPROVED` decision with your username and timestamp, and unlocks scheduling, copying, and confirmation.
- **Reject Draft:** Deactivates approvals, cancels any queued reminder slot, and moves the draft to `REJECTED` (confirmation prompt included).

---

## 5. Scheduling & Content Calendar (`/calendar`)

Once a draft is **`APPROVED`**, you can assign it a target publishing slot:
- On `/drafts/<id>`, choose a future **Publication Date** and **Publication Time** in your configured timezone (`Asia/Kolkata` by default) and click **Schedule Manual Post**.
- Invalid dates, past timestamps, unknown timezones, and nonexistent DST spring-forward times are rejected server-side with clear messages.
- On `/calendar`:
  - Switch between **Monthly View**, **Weekly View**, and **Agenda View**.
  - Navigate between months or weeks and click **Today** to jump back.
  - Visually distinguish **Scheduled (`QUEUED`)**, **Overdue (`OVERDUE — Awaiting Manual Confirmation`)**, **Published**, **Cancelled**, and **Missed / Failed** posts.
  - Open any item directly from the calendar to copy text, reschedule, cancel, or confirm publication.

---

## 6. Copying Exact Approved Text

When a draft is `APPROVED` or `QUEUED` and passes live SHA-256 integrity verification, the **Exact Approved Text (Manual Copy & Publish)** box appears on `/drafts/<id>`:
- Displays the exact unmodified approved text in a read-only box alongside its verified version number and SHA-256 hash.
- Clicking **Copy Approved Text** copies the exact text character-for-character via the Clipboard API (or `execCommand("copy")` fallback if needed) and reports success **only** when the browser confirms it.
- Unapproved, edited, rejected, or hash-mismatched drafts never display the copy box.

---

## 7. Manually Publishing & Confirming Publication

1. Click **Copy Approved Text** on the draft detail page.
2. Open LinkedIn in your browser, paste the exact text, and publish your post manually.
3. Return to the draft detail page under **Confirm Manual Publication on LinkedIn**:
   - Check **"I confirm I manually published this approved post on LinkedIn."**
   - Optionally paste your live **`https://www.linkedin.com/...` post URL** (stored in the structured `manual.published_confirmed` audit event, never in automated URN columns).
   - Optionally adjust the actual local publication date/time (`Asia/Kolkata`) or add a note.
   - Click **Confirm Manually Published** -> transitions the draft cleanly to **`PUBLISHED`**.

---

## 8. Missed/Failed Posts & History (`/history`)

- If you skipped a scheduled window or aborted manual posting, use **Record Missed or Failed Manual Publication** on `/drafts/<id>` (`MANUAL_MISSED` or `MANUAL_FAILED`) so the calendar and history reflect the real outcome accurately.
- Visit **`/history`** at any time to inspect **Manual Publishing Outcomes** (status, confirmation code, scheduled vs published `Asia/Kolkata` times, confirmed owner, clickable LinkedIn URL, notes) and the **Sanitized Audit Log**.
