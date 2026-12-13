---
name: linkedin-humanizer
description: "Advanced LinkedIn humanization engine and mandatory quality gate. Improves natural rhythm, paragraph flow, author voice consistency, and LinkedIn credibility while removing AI-style tells and generic fluff. Includes `--mode audit` (9-point authenticity and quality audit), `profile`, `rubric-setup`, `judge`, and `learn`. Works 100% locally with user-supplied text. Not for drafting from scratch (use linkedin-post-writer) or promising AI-detector bypass."
license: MIT
---

# LinkedIn Humanizer (Advanced Humanization Engine)

Mandatory humanization and quality-audit stage for every generated LinkedIn post, plus standalone rewriting, voice-profile learning, and rubric-based judging. Works 100% locally using the AI model, user-supplied text, and local Python stdlib memory/statistics tools — with **zero** external detector APIs, zero scraping, and zero transmission of user drafts.

**Honesty and provenance rules:**
- Never claim content is "human-written" or guarantee it will pass AI detectors.
- Never strip technical provenance markers, falsify authorship, or misrepresent the origin of content.
- Focus on genuinely improving writing quality, clarity, professional credibility, and authentic author expression.

## Before you start

These files are part of this skill, not background. Read them before rewriting or auditing:

- `../../references/voice-rules.md`: the voice rules every draft follows.
- `../../references/operating-rules.md`: draft-only boundaries, unified 7-step workflow, local helper scripts.
- `../../references/precedence.md`: which rule wins when two disagree.
- Local author memory (for `--mode profile`, `rubric-setup`, `judge`, `learn`, and voice-matched rewrites): run `python3 scripts/memory.py where` from the repository root (or `python3 <repo root>/scripts/memory.py where` from your working folder) and read the `(read)` paths it prints. Rules: `../../references/memory.md`.

## When to use

- **Automatically (mandatory)** as Steps 4-6 of `linkedin-post-writer` and `linkedin-repurposer` before any post draft is presented.
- **Standalone rewrite** when a user pastes any draft (post, comment, reply, profile copy) to make it sound natural, clear, and authentic.
- **Quality audit (`--mode audit`)** for a structured 9-point review (`sub-skills/post-audit.md`).
- **Voice learning (`--mode profile`)** to build/update `voice-profile.md` from 3-6 writing samples supplied by the user (`sub-skills/voice-profile.md`).
- **Rubric & learning (`--mode rubric-setup`, `--mode judge`, `--mode learn`)** to build personal rules, judge in a clean context, and learn from user edits.

## Input

- Any draft text (post, comment, reply, profile section)
- Optional: user-supplied writing samples (or local `voice-profile.md`, `story-bank.md`, `rubric.md`, and `gold/` posts)

## Output

- **Humanized draft** with natural rhythm, flow, and authentic author voice preserved
- **Summary of edits** (what patterns were removed or tightened and why)
- **9-point Authenticity & Quality Audit** result (with automatic second revision pass if the prose still reads generic)
- **Reader-readability check** (clear/mixed/generic assessment — never an AI-detector percentage or pass guarantee)

## Modes

- **Default (Forensic + Strict + Natural Voice):** Mandatory LinkedIn humanization pass. Removes model leakage, AI-cluster vocabulary by paragraph density, reveal bridges, staccato stacks, stacked triads, excessive em dashes, formulaic hooks, and generic conclusions while restoring natural rhythm and matching the author's voice.
- **`--mode forensic`:** Minimum-touch cleanup of model artifacts, cutoff disclaimers, unfilled placeholders, and heavy em-dash overuse.
- **`--mode aesthetic`:** Opt-in maximum scrub (also removes single natural triads, passive voice, and conservative edge patterns).
- **`--mode audit`:** 9-point Authenticity & Quality Audit + 2026 LinkedIn heuristic review without rewriting (`sub-skills/post-audit.md`).
- **`--mode profile`:** Build or update `voice-profile.md` in local memory from 3-6 user-supplied writing samples (`sub-skills/voice-profile.md`).
- **`--mode rubric-setup`:** Propose `rubric.md` rules from user edits or hand-written posts; writes only on explicit user yes (`sub-skills/rubric-setup.md`).
- **`--mode judge`:** Clean-context evaluation against `rubric.md` and `gold/` posts, capped at 3 rounds (`sub-skills/judge.md`).
- **`--mode learn`:** Diff an approved draft against the user's posted/final text pasted back by the user, save to `gold/`, and propose dated rubric amendments (`sub-skills/learn-from-edits.md`).

## The four humanization passes

### Pass 1: SCRUB (natural writing & LinkedIn-specific cleanup)
Load `references/scrub-rules.md` when executing a scrub. Score vocabulary by **paragraph density** (3+ markers = rewrite paragraph; 2 = replace weakest; 1 = leave unless it is a reveal bridge, negative parallelism, or forensic leakage).

Remove:
- **Forensic leakage:** internal tool/citation tokens, cutoff disclaimers, unfilled `[Your Name]` / `202X-XX-XX` placeholders, em dashes above ~1 per 100 words.
- **Generic AI expressions & jargon:** AI-cluster vocabulary (significant, crucial, notably, comprehensive, insights, robust, leverage, foster, landscape, nuanced, multifaceted, holistic, streamline, elevate, empower), corporate filler adverbs (fundamentally, essentially, ultimately), nominalisations, and sentence-opening "-ing" clauses.
- **Formulaic hooks, bridges & conclusions:** "In today's fast-paced world", "Here's what/how", "Stop X, start Y", "The result?" / "Plot twist:", all 6 forms of negative parallelism ("It's not just X, it's Y"), stacked or interchangeable triads (keep at most 1 natural triad), "What do you think?" / "Let that sink in." / "Tag someone" bait.
- **LinkedIn slop signals:** excessive emojis (`sub-skills/emoji-detector.md`), unnecessary hashtags (>2), forced controversy, overly dramatic storytelling, generic motivational filler, and repetitive viral templates.

### Pass 2: RHYTHM & FLOW (natural voice without mechanical tricks)
Improve sentence rhythm, sentence-length variation, paragraph flow, transitions, and conversational clarity:
- Edit paragraphs that read machine-flat (every sentence identical in length/cadence) by varying structure naturally—e.g. pairing a longer clause-rich thought with a crisp follow-up.
- **Never manufacture seesaw rhythm** (no long/short/long/short mechanical alternation).
- **Ban staccato fragment stacks** ("Short. Punchy. Done.", "No X. No Y. Just Z.", "All the X. None of the Y.", one-word paragraphs, pseudo-Socratic "Why? Because..."). Cap standalone fragments at 2 per post total.
- Preserve LinkedIn mobile readability: 1-2 sentence paragraphs with blank lines between ideas. Target Flesch reading ease >55.

### Pass 3: AUTHENTIC VOICE & GROUNDING (never fabricate)
- **Adapt to the author's voice:** Read `voice-profile.md`, `gold/`, and `rubric.md` from local memory when present. Preserve the user's opinions, intended meaning, professional personality, and legitimate quirks (e.g., soft `..` pauses, lowercase starts if configured, single em dash, natural triad). Keep variety across posts so every post does not sound identical.
- **Specificity without invention:** Prefer concrete numbers with named referents, named entities, real observations, and flat, dated facts over vague praise or announced candor ("let me be honest", "real talk", "unpopular opinion:").
- **Never invent:** Do not fabricate personal stories, achievements, numbers, experiences, or opinions. If a concrete detail is missing, ask the user or leave `[MY TAKE]` / omit the unverified claim.

### Pass 4: 9-POINT AUTHENTICITY & QUALITY AUDIT + SELF-CHECK
Before returning any humanized draft, review it against all 9 audit criteria (`sub-skills/post-audit.md`):
1. Naturalness of language
2. Consistency of author voice
3. Clarity
4. Originality of expression
5. Repetitive wording
6. Generic AI-style patterns
7. Factual accuracy (strictly faithful to user-supplied inputs and Story Bank)
8. LinkedIn readability (fold, whitespace, length, no in-body links)
9. Professional credibility

Also run the over-correction guard: verify Pass 2 did not introduce staccato stacks, Pass 3 did not add unrequested hedges or sincerity announcements, and scrubbing did not flatten the author's tone into sterile prose. **If the writing still reads generic on any of the 9 criteria, revise it again before returning.**

## Non-negotiable rules

Global voice rules: `../../references/voice-rules.md`. Additional skill-specific rules:

- **Mandatory execution:** Every post generated by `linkedin-post-writer` or `linkedin-repurposer` must pass through this engine and the 9-point audit before presentation.
- **Scrub proportionally:** A clean draft gets light, targeted edits, not a forced quota of changes.
- **Never invent facts or opinions:** Missing numbers or views stay asked or marked `[MY TAKE]`, never fabricated.
- **Never misrepresent origin:** Never claim output is human-written, never guarantee detector evasion, and never strip provenance markers.
- **Zero external transmission:** Never send user drafts to external detector APIs or third-party services.

## Files

- `SKILL.md` — this file (humanization engine entry)
- `references/scrub-rules.md` — tiered regex patterns, density scoring, rhythm rules
- `references/voice-fingerprint.md` — preserving user voice while scrubbing
- `references/tier-rationale.md` — rationale and evidence behind Forensic / Strict / Aesthetic tiers
- `references/rules-explainer.md` — rule index with citations
- `references/emoji-patterns.md` — emoji frequency reference
- `references/audit-ai-tells.md` — blacklist and regex used in audit mode
- `references/audit-checklist.md` — pre-publish checklist
- `references/audit-examples.md` — worked audit examples
- `references/v3-changes.md` — V3 evidence calibration notes
- `references/examples.md` — worked humanization examples
- `sub-skills/post-audit.md` — 9-point Authenticity & Quality Audit workflow (`--mode audit`)
- `sub-skills/voice-profile.md` — build/update `voice-profile.md` from user samples (`--mode profile`)
- `sub-skills/rubric-setup.md` — build `rubric.md` from edits or hand-written posts (`--mode rubric-setup`)
- `sub-skills/judge.md` — clean-context judge workflow (`--mode judge`)
- `sub-skills/learn-from-edits.md` — learn rubric proposals from user edits (`--mode learn`)
- `sub-skills/emoji-detector.md` — emoji density check
- `sub-skills/rules-explainer.md` — explain/defend stylistic rules

## Related skills

- `linkedin-post-writer` — invokes this engine automatically in Steps 4-6
- `linkedin-repurposer` — invokes this engine automatically in Steps 4-6
- `linkedin-interviewer` — builds the Story Bank used for factual grounding
