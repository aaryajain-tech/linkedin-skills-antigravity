---
name: linkedin-post-writer
description: "Draft a new LinkedIn post from a topic, notes, or transcript using the unified 7-step content workflow and 20 proven hook formulas plus founder angles. Automatically runs linkedin-humanizer and a 9-point quality audit on every post before returning a draft-only package for manual review. Not for auditing an existing finished draft (use linkedin-humanizer --mode audit)."
license: MIT
---

# LinkedIn Post Writer

Generate high-quality, authentic LinkedIn posts using the **Unified 7-Step Content Generation Workflow**, 20 proven hook formulas (`F1-F20`), and founder angles (`A1-A10`). Every post passes automatically through `linkedin-humanizer` and the 9-point authenticity and quality audit before being delivered as a draft-only package.

## Before you start

These files are part of this skill, not background. Read them before drafting:

- `../../references/voice-rules.md`: the voice rules every draft follows.
- `../../references/operating-rules.md`: draft-only boundaries, unified 7-step workflow, local helper scripts.
- `../../references/precedence.md`: which rule wins when two disagree.
- Local author memory (`voice-profile.md`, `story-bank.md`, `rubric.md`, `gold/`): run `python3 scripts/memory.py where` from the repository root (or `python3 <repo root>/scripts/memory.py where` from your working folder) and read the `(read)` paths it prints. Rules: `../../references/memory.md`.

## When to use

- User says "write me a LinkedIn post about X"
- User has notes, a rough angle, or a voice-memo transcript and wants a polished draft
- User wants storytelling, educational, conversational, or thought-leadership posts adapted to a target audience
- User wants `--mode pair` assistance on a draft they are writing themselves

## Formulas this skill can use

| Code | Formula | Reference eng | Best for |
|---|---|---|---|
| F1 | Platform Risk Anaphora | 4,240 | Category/platform posts, product-as-fix |
| F2 | R.I.P. Obituary | 3,822 | Era-ending claims, industry pivots |
| F3 | Year-over-Year Pivot | 494, 3.74x | Identity shifts, founder reflection |
| F4 | Time-Anchor Confession | 1,519+ | Vulnerability, voice reset, ICP re-targeting (2026 caveats apply) |
| F5 | Self-Proving Meta | 1,082 / 435 comments | Commitment-based posts, tests in public |
| F6 | Comment-Gate Lead Magnet | 717-3,008 | List building (real deliverable only, 2026 caveats apply) |
| F7 | Odd-Precision Money Ledger | 1,755, 9.4x | Founder build-log, cost breakdowns (number-first) |
| F8 | Paid-vs-Free Reversal | 550, 19.64x | Free framework give-away |
| F9 | Curiosity-Gap Teaser | 306, 4.25x | Emergent behavior, behind-the-scenes (pay off in 2 lines) |
| F10 | Contrarian + Historical Receipts | 3,083 | Sacred-cow takes, AI/tech cycles |
| F11 | Emotional Cold-Open | high-reach* | Real story with emotional stakes (likes) |
| F12 | Permission Slip | comment-heavy* | Encouragement, reassurance (comments; needs dated fact) |
| F13 | Bait-and-Switch Reversal | high-reach* | Policy/process change that is an upgrade (likes) |
| F14 | Named Gratitude / Tribute | repost-heavy* | Thanking mentors / team / departing colleague (reposts) |
| F15 | Explain-to-Kids | save-heavy* | Demystifying jargon (saves) |
| F16 | Status-Strip Humility | like-heavy* | Senior voice wanting warmth not distance (likes) |
| F17 | Controlled A/B Anecdote | structural | One-variable comparison, delegation/AI takes (comments) |
| F18 | False-Binary Dissolve | structural | "Both obvious answers fail" strategy takes (comments/reposts) |
| F19 | Anecdote-Meets-Evidence Bridge | structural | Personal noticing + a data stack (comments/saves) |
| F20 | Diverging-Curves Close | structural | Two trajectories that diverge, quotable maxim (reposts) |

\* F11-F16 reach values are absolute 2026-corpus reach, not baseline multipliers like F1-F10. See `../../references/hook-formulas.md` and `references/reach-caveats-2026.md`.

### Pick by goal first

| Goal | Reach for |
|---|---|
| Comments | F17, F10, F4, F12, F9 |
| Reposts | F14, F2, F8 |
| Likes | F11, F13, F16 |
| Saves | F15, F7, F8 |

## Modes

- **default:** Unified 7-step workflow from topic, notes, or interview spine.
- **`--mode transcript`:** Voice memo or call transcript in; post built on the author's own phrases (`references/source-grounding.md` §4).
- **`--mode pair`:** Author writes the plan and sentences; skill fills only `[FIND: ...]`, `[EXPAND]`, `[CHART: ...]` without rewriting the author's lines (`references/pair-mode.md`).

## Unified 7-step workflow

**Pre-flight (local memory & grounding):**
- Read `voice-profile.md`, `story-bank.md`, active `rubric.md`, and the newest posts in `gold/` if present. Severe rubric rules act as hard rules; mild ones as preferences.
- Keep quotes word for word (`lib.grounding.unverified_quotes`). Insert `[MY TAKE]` wherever the author's opinion is needed and missing from the source (`references/source-grounding.md`). Never invent numbers, experiences, or achievements.
- **Founder mode:** If the author is a founder, consult `../../references/founder-topics.md` (A1-A10) before picking a formula.
- **Interview spine:** If `linkedin-interviewer --mode post` supplied a 5-line spine (`Moment`, `Number`, `Correction`, `Opposition`, `Ask`), build directly on it without re-asking for fields already supplied.

### Step 1: Understand the objective
- Identify the **topic**, **target audience**, **intended message**, **desired tone**, and **content format** (short 300-500 / medium 900-1,300 / long 1,500-1,900 chars; text, carousel outline, or multi-image story). Ask for missing context if needed.

### Step 2: Develop the content strategy
- Choose the **angle** and **central insight**.
- Offer **2-3 hooks built on distinct ideas** from the user's source (`lib.grounding.hooks_distinct` checks distinctiveness; optionally log picks with `lib.memory.log_choice`).
- Select the **hook formula** (`F1-F20`) matching the engagement goal (comments, reposts, likes, saves), honoring 2026 caveats (`references/reach-caveats-2026.md`). Never open with a question (-34% median likes); prefer a specific number or concrete statement in line 1.

### Step 3: Generate the first draft
- Write the full draft respecting:
  - Hook in first 140-210 chars (before `... see more`).
  - Target length picked in Step 1 (default 900-1,300 chars; hard LinkedIn limit 3,000 chars).
  - 1-2 sentence paragraphs with blank lines between ideas.
  - At most one contrast and one natural triad; zero reveal bridges ("The result?", "Plot twist:", "Here's what/how").
  - Zero external links in body (move any link to a first-comment draft note).
  - `[MY TAKE]` wherever the author's opinion is missing, and verbatim quotes only.

### Step 4: Automatically humanize (mandatory)
- Automatically pass the draft through `linkedin-humanizer` (`../../skills/linkedin-humanizer/SKILL.md` and `references/humanizer-checklist.md`):
  - Improve sentence rhythm, paragraph flow, conversational tone, transitions, and vocabulary choices.
  - Adapt to the author's `voice-profile.md` and `gold/` samples while preserving their intended meaning and opinions.
  - Remove AI-cluster vocabulary by paragraph density, excessive em dashes (>1 per 100 words), reveal bridges, staccato fragment stacks, stacked triads, sincerity announcements, and generic motivational fluff.

### Step 5: Run the quality audit (mandatory)
- Evaluate the humanized draft against the **9-point Authenticity & Quality Audit** (`../linkedin-humanizer/sub-skills/post-audit.md`):
  1. Naturalness of language
  2. Consistency of author voice
  3. Clarity
  4. Originality of expression
  5. Repetitive wording
  6. Generic AI-style patterns
  7. Factual accuracy (matches user-supplied facts/Story Bank only)
  8. LinkedIn readability (fold, spacing, length, no in-body links)
  9. Professional credibility
- If `rubric.md` or `gold/` exists, also run `linkedin-humanizer --mode judge` in a clean context (capped at 3 rounds; in `--mode pair`, judge reports only without touching author lines).

### Step 6: Refine if necessary
- Revise any weaknesses identified during Step 5 while preserving the author's intended meaning and avoiding unnecessary over-rewriting. If the draft still sounds generic, revise once more before presenting.

### Step 7: Present the final draft package (draft-only)
Present clearly (using `lib.approval.render_approval_card` or structured markdown) with:
1. **Final LinkedIn post** (ensure zero unresolved `[MY TAKE]` placeholders remain before manual posting; flag any open `[MY TAKE]` clearly for the user to fill)
2. **Suggested hook** (plus 1-line rationale and formula used)
3. **Suggested CTA** (specific closing question or clean landing, where appropriate)
4. **Relevant hashtags** (0-2 niche hashtags at the end, where appropriate)
5. **Brief quality assessment** (summary of the 9-point audit + judge result if run + char count + recommended manual posting window)
6. **Optional alternative version** (e.g., tighter or slightly different angle/tone when useful)

If the user confirms the draft as final (or pastes back what they posted later), save it locally via `lib.memory.add_gold(root, final_text, source="approved")` and invite `linkedin-humanizer --mode learn` if they edited it. If the user asks to send the finished, placeholder-free draft into the local Phase 2 approval dashboard queue, save it strictly at `PENDING_APPROVAL` using `python3 scripts/save_draft.py --title "..." --content-file ...` (reads zero secrets and never approves, schedules, or publishes). **Never auto-publish, schedule, or transmit drafts externally.**

## Hard rules

Global voice rules: `../../references/voice-rules.md`. Additional skill-specific rules:

- Never write the author's opinion for them. Missing opinion -> `[MY TAKE]`.
- Quotes are copied word for word from the user's source, or not quoted at all.
- Never frame LinkedIn as inferior in a LinkedIn post.
- Do not name-drop the user's product as self-promo (one natural mention max when directly earned).
- Include at least one concrete stake, receipt, or moment grounded in user-supplied material.
- Natural rhythm, not manufactured seesaw variance (at most 2 standalone fragments per post).
- **Mandatory humanization:** Never present a generated post without running Steps 4-6 first.

## Anti-patterns (skill will refuse)

- All-caps first line ("THIS CHANGED EVERYTHING.")
- Question as the first line (invert to a number or statement; move question to the close)
- "Here's what / here's how" or "Stop X, start Y" openers; "The result?" / "Plot twist:" reveal bridges
- Announced candor ("Let me be honest", "Confession:") with no dated fact
- "Comment X to get Y" engagement bait
- Em dashes above ~1 per 100 words
- "In today's fast-paced world" openers
- Rule-of-three lists without receipts
- "Game-changer", "deep dive", "leverage", "fundamentally"
- External links in the body

## Resources

- `../../references/hook-formulas.md` — all 20 formula skeletons and 2026 reach notes
- `../../references/founder-topics.md` — 10 founder angles (A1-A10)
- `../../references/algorithm-heuristics.md` — 2026 LinkedIn heuristics (timing, format, length)
- `references/humanizer-checklist.md` — V3 scrub and audit checklist
- `references/source-grounding.md` — distinct hook variants, `[MY TAKE]`, verbatim quotes, `--mode transcript`
- `references/pair-mode.md` — `--mode pair` bracket command rules
- `references/reach-caveats-2026.md` — 2026 formula caveats
- `../../references/memory.md` — local author memory rules

## Related skills

- `linkedin-humanizer` — mandatory humanization engine + `--mode audit` + `--mode judge`
- `linkedin-interviewer` — populates Story Bank or builds a 5-line post spine
- `linkedin-repurposer` — adapts existing articles, notes, or transcripts
- `linkedin-hook-extractor` — extracts hook formulas from manually pasted posts
