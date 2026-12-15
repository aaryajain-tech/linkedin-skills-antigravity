# AI LinkedIn Marketing & Content Toolkit (Antigravity Edition)

A self-contained, local, **draft-only** toolkit of 10 Antigravity skills for planning, researching from user-provided information, writing, humanizing, and quality-auditing LinkedIn content in the author's authentic voice.

- **Zero external integrations:** No LinkedIn scraping, no automated collection, no automated publishing or scheduling, no external detector APIs, and no API keys required.
- **Python standard library only:** All local helper scripts (`scripts/memory.py`, `scripts/voice_stats.py`, `scripts/judge.py`, `scripts/selftest.py`) run with Python 3.10+ and zero runtime packages.
- **Draft-only by design:** Every post, comment, reply, and profile rewrite is delivered for manual user review and copy-paste.

---

## Antigravity Setup (Self-Contained Workspace)

This repository includes [`.agents/skills.json`](.agents/skills.json), which points Antigravity directly to `skills/`, and [`AGENTS.md`](AGENTS.md) for workspace conventions. Opening this repository as your Antigravity workspace discovers all 10 skills automatically without modifying your global configuration.

---

## The 10 Skills

| Skill | Purpose |
|---|---|
| **Content Planner** (`linkedin-content-planner`) | Builds LinkedIn strategies, content calendars, pillars (including Founders Edition), format mixes, and manual cadence recommendations without scheduling. |
| **Post Writer** (`linkedin-post-writer`) | Runs the unified 7-step content workflow using 20 hook formulas (`F1-F20`), founder angles (`A1-A10`), `[MY TAKE]` grounding, `--mode transcript`, `--mode pair`, and mandatory automatic humanization + quality audit. |
| **Humanizer** (`linkedin-humanizer`) | **Mandatory stage** on every generated post and available standalone. Improves natural rhythm, paragraph flow, author voice consistency, and LinkedIn credibility while removing AI tells. Includes `--mode audit` (9-point authenticity & quality audit), `profile`, `rubric-setup`, `judge`, and `learn`. |
| **Content Repurposer** (`linkedin-repurposer`) | Converts user-provided articles, notes, transcripts, documents, tweets, or newsletters into one or more native LinkedIn posts with alternative hooks and formats, running mandatory humanization + audit. |
| **Profile Optimizer** (`linkedin-profile-optimizer`) | Audits and rewrites headlines, About sections (7-step structure), Experience bullets, Featured items, and Skills using manually supplied profile text. |
| **Employee Advocacy** (`linkedin-employee-advocacy`) | Designs employee advocacy strategies, internal content guidelines, brand-voice guardrails, employee-friendly post prompts, and internal communication templates. |
| **Comment Drafter** (`linkedin-comment-drafter`) | Drafts thoughtful, tone-adapted, non-generic LinkedIn comments (or repost commentary starters) from manually pasted post text and comments. |
| **Reply Handler** (`linkedin-reply-handler`) | Drafts thoughtful replies to a manually pasted comment or full comment thread, handling LinkedIn's 2-level reply context and filtering generic praise/spam before drafting. |
| **Hook Extractor** (`linkedin-hook-extractor`) | Reverse-engineers hook formulas (`F1-F20`), structure, and reusable blank templates from manually pasted LinkedIn posts. |
| **Interviewer** (`linkedin-interviewer`) | Runs structured interviews to turn lived experiences into a local Story Bank (`story-bank.md`) or a 5-line post spine without ever inventing achievements or metrics. |

---

## Unified 7-Step Content Generation Workflow

Every post generated via `linkedin-post-writer` or `linkedin-repurposer` automatically follows this workflow:

1. **Understand the objective:** Topic, target audience, intended message, desired tone, and format.
2. **Develop the content strategy:** Angle, central insight, structure/formula (`F1-F20`), and distinct hook options.
3. **Generate the first draft:** Grounded strictly in user-supplied material, Story Bank, and Voice Profile (`[MY TAKE]` when opinion is missing; quotes verbatim).
4. **Automatically humanize (mandatory):** Refine sentence rhythm, paragraph flow, conversational clarity, author voice fit, and LinkedIn credibility while removing AI-sounding filler and templates.
5. **Run the quality audit (mandatory):** Evaluate against the **9-point Authenticity & Quality Audit** (naturalness, voice consistency, clarity, originality, repetitive wording, generic AI patterns, factual accuracy, LinkedIn readability, professional credibility) and local `rubric.md` (`--mode judge` if configured).
6. **Refine if necessary:** Fix weaknesses identified by the audit while preserving meaning and avoiding over-rewriting.
7. **Present the final draft package:** Final post, suggested hook, suggested CTA, relevant hashtags, brief quality assessment, and optional alternative version when useful.

---

## Local Author Memory

Personal files are never written inside `references/` (which keeps blank templates only). Run from the repository root or your working directory:

```bash
python3 scripts/memory.py where
python3 scripts/memory.py init
```

This creates a gitignored `./linkedin-memory/` folder containing:
- `voice-profile.md` — your writing fingerprint, audience, pillars, and hard rules
- `story-bank.md` — dated timeline, verified numbers/receipts, turning points, scars, and off-limits
- `rubric.md` & `rubric-pending.md` — personal rules (`rubric.md` changes only on your explicit `yes`)
- `gold/` — your approved/final posts used for deterministic stylometry (`scripts/voice_stats.py`) and judging (`scripts/judge.py`)
- `choices.md` — log of which hook angles you preferred

---

## Local Validation

Run from the repository root:

```bash
python3 scripts/selftest.py
python3 -m unittest discover -s tests
python3 scripts/check_markdown_references.py
python3 scripts/check_no_secrets.py
```

(Optional dev check with PyYAML installed: `python3 scripts/check_frontmatter.py`.)

---

## Two Self-Contained Editions (Phase 2)

This repository cleanly separates two independent personal workflows built on top of the Phase 1 skills and 9-point Humanizer pipeline:

| Feature | Manual Publishing Edition (`feat/linkedin-manual-studio`) | Automated Publishing Edition (`feat/antigravity-linkedin-agent`) |
|---|---|---|
| **LinkedIn Developer App / OAuth** | Not required | Required (`openid`, `profile`, verified `w_member_social`) |
| **API Tokens & Encryption Key** | Not required | Required (`TOKEN_ENCRYPTION_KEY`) |
| **Entrypoint** | `python -m app.manual_wsgi` (`127.0.0.1:8080`) | `python -m app.wsgi` + `python -m app.scheduler_cli` |
| **SQLite Database** | `data/manual_studio.db` | `data/linkedin_agent.db` |
| **Publishing Mechanism** | **100% Manual** (Copy exact approved text -> paste on LinkedIn -> confirm in studio) | Approval-gated backend `POST /rest/posts` scheduler |
| **Auto-Publishing on Schedule** | **Never** (overdue slots wait for explicit human confirmation) | Scheduler publishes `APPROVED` & `QUEUED` posts when due |

### Manual Publishing Edition (Manual Studio)
Manual Studio never connects to LinkedIn APIs, initializes OAuth/token managers, or starts background scheduler threads. It gives owners a private Flask dashboard for creating/editing drafts, running local quality checks, approving versions (SHA-256 locked), managing a monthly/weekly/agenda calendar (`Asia/Kolkata`), copying unmodified approved text, manually confirming publication, and viewing audit history.

- Setup & Operations: [`docs/MANUAL_STUDIO_SETUP.md`](docs/MANUAL_STUDIO_SETUP.md)
- Complete User Guide: [`docs/MANUAL_STUDIO_USER_GUIDE.md`](docs/MANUAL_STUDIO_USER_GUIDE.md)
- Quick launch (inside `.venv` after configuring `.env.manual` from [`.env.manual.example`](.env.manual.example)):
  ```bash
  python -m app.manual_wsgi
  ```
- Stage a chat draft into Manual Studio's `Pending Approval` queue:
  ```bash
  python3 scripts/save_draft.py --db-path data/manual_studio.db --title "Post Title" --content-file draft.txt
  ```

### Automated Publishing Edition (Approval-Based Backend)
If you want to connect your own personal LinkedIn account (`oauth`, single-process Flask owner approval console, `Asia/Kolkata` scheduler, and `POST /rest/posts` publishing), follow the complete walkthrough in [`LINKEDIN_INTEGRATION_GUIDE.md`](LINKEDIN_INTEGRATION_GUIDE.md) (plus [`docs/SETUP.md`](docs/SETUP.md) and [`docs/SECURITY.md`](docs/SECURITY.md)).

To send a finalized chat draft into the Automated Edition dashboard's `Pending Approval` queue without exposing any secrets to the AI layer:

```bash
python3 scripts/save_draft.py --title "Post Title" --content-file draft.txt
```

---

## License

MIT — see [`LICENSE`](LICENSE).
