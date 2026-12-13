# Aarya's Updates — Transformation of `linkedin-skills` into an Antigravity LinkedIn AI Content & Marketing Agent

## Overview

This document summarizes all updates requested and applied to transform the `linkedin-skills` repository into a self-contained, local, **draft-only** AI LinkedIn marketing and content creation toolkit for Antigravity on branch `feat/antigravity-linkedin-agent`.

---

## 1. Git Baseline & Branch Setup

- Initialized a Git repository in `e:\My Documents\Downloads\linkedin-skills`.
- Created an initial baseline commit (`chore: baseline before Antigravity draft-only transformation`) preserving the original repository state.
- Created and switched to the working feature branch `feat/antigravity-linkedin-agent` before making any destructive modifications.

---

## 2. Removed External Integrations, Scraping, Publishing & Obsolete Files

### A. Apify & Automated LinkedIn Extraction Removed
- Deleted `lib/apify_client.py` and `references/mcp-read-layer.md`.
- Deleted `scripts/check_actor_inputs.py`.
- Deleted automated monitoring/analytics skills:
  - `skills/linkedin-engager-analytics/`
  - `skills/linkedin-thread-monitor/`
- Deleted Apify test fixtures and test suites (`tests/fixtures/apify_engagers.json`, `apify_post.json`, `apify_profile_comments.json`, `engagers_pricing_post.json`, `tests/test_client_behaviour.py`, `tests/test_mcp_read_layer.py`, `tests/test_response_shapes.py`) and `evals/runs/2026-12-04-engager-icp/`.
- Renamed `tests/fixtures/apify_comments.json` to `tests/fixtures/sample_comment_thread.json` for manual-paste thread evaluations.
- Removed `APIFY_TOKEN` and all automated scraping/extraction instructions.

### B. Publora & Automated Publishing / Scheduling Removed
- Deleted `lib/publora_client.py`, `lib/backend_selector.py`, and `lib/url_parser.py`.
- Deleted `scripts/post_comment.py` and `scripts/schedule_post.py`.
- Deleted Publora test fixtures and tests (`tests/fixtures/publora_get_post.json`, `publora_platform_limits.json`, `tests/test_publora_shapes.py`, `tests/test_security_boundaries.py`).
- Removed `PUBLORA_API_KEY`, `LINKEDIN_PLATFORM_ID`, `LINKEDIN_SKILLS_CUSTOM_POSTER`, automated posting, scheduling, automated commenting, automated replying, automated reactions, and automated reposting.

### C. Pixfaro Image API & External AI Detector APIs Removed
- Deleted `lib/pixfaro_client.py` and `skills/linkedin-humanizer/sub-skills/illustration.md`.
- Deleted external detector API tooling and references:
  - `skills/linkedin-humanizer/scripts/test_detectors.py`
  - `skills/linkedin-humanizer/scripts/detectors.env.example`
  - `skills/linkedin-humanizer/sub-skills/detector-tester.md`
  - `skills/linkedin-humanizer/references/detector-list.md`
  - `tests/test_detector_tool.py`
  - `tests/test_pixfaro_client.py`
- Deleted `.env.example`, `lib/_env.py`, and `scripts/check_config.py`.
- Updated `requirements.txt` to zero third-party runtime dependencies (pure Python standard library only) and deleted `requirements-lock.txt`.

### D. Legacy Claude / Codex Marketplace Packaging Removed
- Removed `.codex-marketplace/`, `.codex-plugin/`, `.codexignore`, `.claude/`, `.claude-plugin/`, `.agents/plugins/`, and `scripts/sync_codex_marketplace.py`.

---

## 3. Retained & Rebuilt Skills (10 Draft-Only Skills)

All 10 skills were rewritten or updated to work **strictly with user-supplied text/information** and local memory, producing **draft-only** output for manual review:

1. **`skills/linkedin-content-planner/SKILL.md`** — Develops LinkedIn content strategies, 7-day/monthly calendars, pillar mixes (including Founders Edition), format mixes, and manual posting cadence recommendations without scheduling. Updated `references/example-plan-week.md` and `references/pillars-framework.md`.
2. **`skills/linkedin-post-writer/SKILL.md`** — Rebuilt around the **Unified 7-Step Content Generation Workflow**, 20 hook formulas (`F1-F20`), 10 founder angles (`A1-A10`), `[MY TAKE]` grounding, verbatim quotes, `--mode transcript`, `--mode pair`, and mandatory automatic humanization + quality audit. Updated `references/pair-mode.md` and `references/humanizer-checklist.md`.
3. **`skills/linkedin-humanizer/SKILL.md`** — Upgraded into the mandatory **Advanced Humanization Engine** (plus standalone modes) with natural writing refinement, author voice preservation, LinkedIn-specific humanization, and the **9-point Authenticity & Quality Audit** (`sub-skills/post-audit.md`). Updated `sub-skills/voice-profile.md`, `sub-skills/learn-from-edits.md`, `sub-skills/judge.md`, `sub-skills/rules-explainer.md`, `sub-skills/emoji-detector.md`, and `references/audit-checklist.md`.
4. **`skills/linkedin-repurposer/SKILL.md`** — Rebuilt to transform user-provided articles, notes, transcripts, documents, tweets, and newsletters into one or more native LinkedIn posts with alternative hooks and formats while preserving factual accuracy and running mandatory humanization + quality audit.
5. **`skills/linkedin-profile-optimizer/SKILL.md`** — Rewritten to audit and optimize headlines, 7-step About sections, Experience bullets, Featured items, and Skills using manually supplied profile text only.
6. **`skills/linkedin-employee-advocacy/SKILL.md`** — Rebuilt for employee advocacy strategy, internal content guidelines, brand-voice recommendations, employee-friendly post ideas, and internal communication templates (including draft-only reshare commentary starters, no automated reposting). Updated `references/governance-playbook.md`.
7. **`skills/linkedin-comment-drafter/SKILL.md`** — Rewritten to draft 1-3 thoughtful, tone-adapted, non-generic comment variants (or repost commentary drafts) from manually pasted post text and comments only. Updated `references/examples.md`.
8. **`skills/linkedin-reply-handler/SKILL.md`** — Retained and rewritten for manual-paste-only single comments and pasted comment threads, preserving LinkedIn's 2-level reply context and filtering low-value comments before drafting. Updated `references/threading-rules.md`, `references/filtering-rules.md`, and `references/examples.md`.
9. **`skills/linkedin-hook-extractor/SKILL.md`** — Retained and rewritten to reverse-engineer hook formulas (`F1-F20`), structure, AI-tell cautions, and blank reusable templates from manually pasted posts only. Updated `references/examples.md`.
10. **`skills/linkedin-interviewer/SKILL.md`** — Updated for local, non-scraping interviews that populate `story-bank.md` and generate 5-line post spines (`Moment`, `Number`, `Correction`, `Opposition`, `Ask`) without inventing experiences or metrics.

---

## 4. Unified 7-Step Content Generation Workflow & Mandatory Humanizer

Implemented across `references/operating-rules.md`, `skills/linkedin-post-writer/SKILL.md`, `skills/linkedin-repurposer/SKILL.md`, and `skills/linkedin-humanizer/`:

1. **Understand the objective** (topic, audience, message, tone, format).
2. **Develop the content strategy** (angle, central insight, structure/formula, distinct hook options).
3. **Generate the first draft** (grounded in user material and local memory).
4. **Automatically humanize (mandatory)** (`linkedin-humanizer` Passes 1-3: natural rhythm, paragraph flow, conversational clarity, author voice fit, AI-tell removal).
5. **Run the quality audit (mandatory)** (9-point Authenticity & Quality Audit: naturalness, consistency of author voice, clarity, originality, repetitive wording, generic AI-style patterns, factual accuracy, LinkedIn readability, professional credibility; plus clean-context `--mode judge` if `rubric.md` / `gold/` exist).
6. **Refine if necessary** (revise weaknesses while preserving intended meaning).
7. **Present the final draft package** (final post, suggested hook, suggested CTA, relevant hashtags, brief quality assessment, and optional alternative version when useful).

Explicit honesty safeguards enforced: never claim output is "human-written", never guarantee AI-detector bypass, and never strip technical provenance markers.

---

## 5. Local Libraries, Scripts, References & Antigravity Integration

- **Local Python stdlib helpers (`lib/`):**
  - Updated `lib/__init__.py` (inlined `utf8_stdio()`, removed external clients).
  - Updated `lib/approval.py` (`render_approval_card` formatted strictly for manual review and copy-paste).
  - Updated `lib/memory.py` (removed Publora reference in `quote_untrusted`).
  - Kept `lib/grounding.py`, `lib/judge.py`, and `lib/voice_stats.py` intact (pure stdlib).
- **Scripts (`scripts/`):**
  - Rewrote `scripts/selftest.py`, `scripts/check_frontmatter.py`, and `scripts/check_no_secrets.py`.
  - Updated `scripts/check_markdown_references.py` to recognize runtime `./linkedin-memory/` filenames (`rubric.md`, `voice-profile.md`, `story-bank.md`, etc.) while validating all relative repo `.md` paths.
- **Shared references (`references/`):**
  - Rewrote `operating-rules.md`, `precedence.md`, `untrusted-content.md`, `memory.md`, `voice-profile.md`, and `voice-rules.md`, and cleaned `founder-topics.md`.
- **Antigravity workspace configuration:**
  - Created `.agents/skills.json` pointing to `skills/` for project-level Antigravity discovery without altering global configuration outside the repository.
  - Updated `AGENTS.md`, `CLAUDE.md`, `SKILL.md`, `README.md`, `SECURITY.md`, and `.github/workflows/verify-references.yml`.
- **Tests & Evals:**
  - Rewrote/updated `tests/test_rules_loaded.py`, `tests/test_instruction_integrity.py` (including `DraftOnlyAndLocalBoundaries`), `tests/test_skill_contracts.py`, `tests/test_text_encoding.py`, `tests/test_author_memory.py`, `tests/test_memory.py`, `evals/run_evals.py`, and `evals/plugin_evals.py`.

---

## 6. Verification & Static Audit Status

- **Static term scan:** Verified no functional dependencies remain for Apify, `APIFY_TOKEN`, Publora, `PUBLORA_API_KEY`, Pixfaro, external detector APIs, automated scraping, or automated publishing/scheduling/commenting/replying/reposting.
- **`python3 scripts/selftest.py`:**
  - Python 3.14, stdlib `lib` imports, 10 loadable skills, and `.agents/skills.json` passed.
  - Offline unit suite (`unittest discover -s tests`): **107 tests ran and passed** (0 failures, 0 errors, 0 skipped).
  - `scripts/check_markdown_references.py`: **passed**.
  - `scripts/check_no_secrets.py`: **passed** (278 tracked files checked).
  - `scripts/check_frontmatter.py`: warned that optional `PyYAML` is not installed (frontmatter was checked via stdlib fallback in `tests/test_instruction_integrity.py`).
- **Not executed:** Live LLM behavioral evaluations in `evals/run_evals.py` and `evals/plugin_evals.py` were not run.
