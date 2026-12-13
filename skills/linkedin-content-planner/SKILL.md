---
name: linkedin-content-planner
description: "Develop a LinkedIn content strategy and 7-day or monthly content calendar from themes, target audience, and pillars. Recommends formats, hook formulas, CTAs, and posting frequency without scheduling or auto-publishing. Use when planning a week or month of content, not for drafting a single post (use linkedin-post-writer)."
license: MIT
---

# LinkedIn Content Planner

Develop strategic LinkedIn content plans built around the 3-pillar discipline (Authority 40-50%, Personal Narrative 30-40%, Community 20-30%, plus optional Product/Offer 10-15%) or the Founders Edition pillar set. All plans recommend cadence and timing windows only — no automated scheduling or publishing.

## Before you start

These files are part of this skill, not background. Read them before planning:

- `../../references/voice-rules.md`: the voice rules every draft follows.
- `../../references/operating-rules.md`: draft-only boundaries, unified workflow, local helper scripts.
- `../../references/precedence.md`: which rule wins when two disagree.
- Local author memory (Voice Profile and Story Bank): run `python3 scripts/memory.py where` from the repository root (or `python3 <repo root>/scripts/memory.py where` from your working folder) and read the `(read)` paths it prints. Rules: `../../references/memory.md`.

## When to use

- User asks "plan my week", "build a content calendar", or "what should I post this month"
- User wants audience-specific themes, content pillars, formats, and posting frequency recommendations
- Before a launch week to align Product/Offer posts with educational and narrative pillars

## Input

- **Theme / business goals** (optional): e.g., "AI agents in production", "B2B pipeline growth"
- **Target audience (ICP):** e.g., "B2B SaaS founders, AI ops leaders, marketing VPs"
- **Pillar mix** (optional): defaults to 40% Authority / 30% Narrative / 20% Community / 10% Product
- **Recommended posting cadence** (optional): defaults to 3-5 posts/week (e.g. Tue/Wed/Thu/Fri)
- **Voice samples / Story Bank** (optional): read from local memory if filled

## Output

A markdown content strategy and calendar containing:

### 1. Strategy summary & content pillars
- Target audience positioning and core content themes
- Pillar distribution (3-5 pillars summing to 100%, none >60%)
- Recommended posting frequency (e.g., 3-5 posts/week with recommended local windows, never auto-scheduled)

### 2. Content calendar (7-day or multi-week)

| Day | Recommended window | Pillar | Format | Hook formula | 1-line angle | CTA type | Goal |
|---|---|---|---|---|---|---|---|
| Mon | — | (commenting day) | — | — | — | — | — |
| Tue | 8:00 AM local | Authority | Text | F7 Odd-Precision Money | "What 3 months of agent ops costs" | Question close | Saves |
| Wed | 9:30 AM local | Narrative | Text | F4 Time-Anchor Confession | "Why I stopped publishing for 4 weeks" | Mirror question | Comments |
| Thu | 8:00 AM local | Community | Carousel / Poll | F15 Explain-to-Kids | "3 steps to audit onboarding drop-off" | Save / vote | Saves |
| Fri | 9:00 AM local | Narrative | Text | F11 Emotional Cold-Open | "The night our first deploy failed" | Soft close | Likes |
| Sat/Sun | — | (off) | — | — | — | — | — |

The Goal column balances saves / comments / reposts / likes across the week.

### 3. Daily manual engagement targets
- **3-5 creator archetypes to engage** (e.g., peer founders, aspirational leaders, ICP prospects)
- **Comment pattern** to apply (answer closing question, data-first, missing-piece)
- **Suggested daily cadence:** 10-20 thoughtful manual comments per day

### 4. Weekly readiness check
- [ ] At least 1 vulnerability or lesson post (Narrative)
- [ ] At least 1 receipt/data or framework post (Authority)
- [ ] At most 1 Product/Offer post per week
- [ ] No pillar >60% of the week's posts
- [ ] No duplicate hook formula used twice in 7 days
- [ ] Goal mix balanced across saves, comments, reposts, and likes

## Rules

- **3 pillars minimum, 5 maximum.** More than 5 dilutes positioning.
- **Recommend 3-5 posts/week.** Posting 6+/week risks audience fatigue and reach cannibalization in 360Brew.
- **Vary formats across pillars.** Mix text-only, multi-image, carousels, polls, and short native video specs.
- **Tue/Wed/Thu** are strongest for B2B; avoid recommending Fri late afternoon or weekends for B2B offers.
- **Product/Offer pillar max 1 post/week.**
- **Draft-only:** Recommend posting times and frequency for the user's manual publishing workflow; never schedule or auto-publish posts.

## Formula -> pillar mapping

| Pillar | Preferred formulas |
|---|---|
| Authority | F7 Odd-Precision Money, F10 Contrarian Historical, F8 Paid-vs-Free, F5 Self-Proving Meta, F15 Explain-to-Kids |
| Narrative | F4 Time-Anchor Confession, F3 Year-over-Year Pivot, F9 Curiosity-Gap, F11 Emotional Cold-Open, F16 Status-Strip |
| Community | F6 Comment-Gate (use sparingly), F12 Permission Slip, F14 Named Gratitude, poll posts, spotlight mentions |
| Product/Offer | F2 R.I.P. Obituary (when pivoting category), F1 Anaphora (when framing product as fix), F13 Bait-and-Switch (upgrade announcements) |

## Founders edition (alternative pillar set)

When planning for a **founder** building trust with investors, hires, and design partners, swap the default mix for the founder set from `../../references/founder-topics.md`:

| Pillar | Share | Founder angles | Preferred formulas |
|---|---|---|---|
| **Conviction** (POV, category, product philosophy) | 30-40% | A1 Reprice, A7 Designed Serendipity, A8 Evasive-Sentence | F10, F18, F5 |
| **Building in public** (the real, unglamorous work) | 30-40% | A5 Unglamorous Bet, A6 Limit of Delegation, A9 Delegation Line | F7, F4, F17 |
| **The math** (how a founder actually decides) | 15-20% | A4 Scarce-Shots, A10 Learning Gate | F10, F18, F20 |
| **Proof** (relationships and wins, told narrowly) | 10-15% | A2 Content-to-Pipeline, A3 Audience of One | F9, F11, F5 |

Ask the user "founder plan or general plan?" when the audience is a founder building a company.

## Goal mix

Spread primary engagement goals across the week (`../../references/hook-formulas.md`):

| Goal | Formulas | Weekly target |
|---|---|---|
| Comments | F4, F10, F12, F9 | at least 1 |
| Reposts | F14, F2, F8 | at least 1 |
| Likes | F11, F13, F16 | at least 1 |
| Saves | F15, F7, F8 | at least 1 |

## Steps

**Story Bank & Voice Profile first.** Check the `(read)` paths printed by `scripts/memory.py where`. If `story-bank.md` has `filled: yes`, read it and anchor angles in real dated moments, receipts, and defended positions. If not filled, mention once that `linkedin-interviewer` can populate it, then plan from user-provided themes. If `voice-profile.md` has `filled: yes`, respect its pillars, audience, and CTA preferences; otherwise mention `linkedin-humanizer --mode profile` once.

1. **Gather inputs.** Ask the user for theme, target audience, goals, and preferred weekly cadence if missing.
2. **Validate pillar mix.** Ensure weights sum to 100% and no pillar exceeds 60%.
3. **Build each planned slot:**
   - Pillar (rotated to match mix)
   - Hook formula from that pillar's bank (no repeats within 7 days)
   - Format (varied across text, carousel, multi-image, poll)
   - Specific angle drawn from the Story Bank or user-provided material (never invent a figure)
   - Recommended manual posting window (audience-timezone aware)
4. **Add manual comment strategy.** Suggest 3-5 creator types and comment patterns per day.
5. **Run weekly readiness check** and present the plan as clean markdown (plus optional CSV/JSON table for the user's own Notion/Airtable tracker).

## Example

See `references/example-plan-week.md` for a worked 7-day plan.

## Files

- `SKILL.md` — this file
- `references/example-plan-week.md` — worked example
- `references/pillars-framework.md` — the 3-pillar discipline explained
- `../../references/founder-topics.md` — founders-edition angle library (A1-A10)
- `../../references/story-bank.md` — Story Bank template (filled copy lives in local memory)
- `../../references/voice-profile.md` — Voice Profile template

## Related skills

- `linkedin-interviewer` — populates the Story Bank the plan draws its angles from
- `linkedin-post-writer` — drafts each planned post through the 7-step workflow and mandatory humanizer
- `linkedin-comment-drafter` — drafts daily comments from user-supplied posts
- `linkedin-repurposer` — turns existing articles or notes into planned LinkedIn posts
