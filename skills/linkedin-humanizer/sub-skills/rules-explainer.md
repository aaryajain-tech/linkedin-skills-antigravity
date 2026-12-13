# LinkedIn Rules Explainer

Educational reference explaining why each rule in `linkedin-humanizer` exists and which tier it belongs to: **Forensic** (model leakage), **Strict** (corporate filler and reach-negative patterns), or **Aesthetic** (defendable literary/technical style choices).

## When to use

- Explaining why a rule was applied during humanization or quality audit
- Reviewing whether a flagged pattern (e.g. a single em dash, a natural rule of three, passive voice in technical prose, or "robust" in statistics) should stay
- Teaching a team which rules reflect real quality signals vs. personal brand taste

## Input

- A specific rule name ("em dashes", "rule of three", "robust", "passive voice")
- A flagged passage from `--mode audit`
- A request to walk through the three-tier taxonomy

## Output

For each rule:
- **The rule** (what gets flagged)
- **Tier** (`forensic` / `strict` / `aesthetic`)
- **Summary** (why it is flagged)
- **Famous human example** (when defendable)
- **Defense strength** (`low` / `medium` / `high`)
- **Citation** (when available)

## The three tiers

### Forensic — real model/template leakage
Patterns no writer produces intentionally: tool citation tokens (`oaicite`, `contentReference`, `turn0search0`), knowledge-cutoff disclaimers, or unfilled template placeholders (`[Your Name]`, `202X-XX-XX`). **Defense strength: zero.**

### Strict — corporate filler and slop patterns
Patterns that hurt readability, credibility, or LinkedIn engagement regardless of authorship: dense corporate verbs (leverage, utilize, harness, foster), filler adverbs (fundamentally, essentially, ultimately), filler openers ("In today's fast-paced world"), engagement-bait closers ("What do you think?"), and negative parallelism ("It's not just X, it's Y").

### Aesthetic — stylistic patterns with legitimate human use
Patterns that should not be banned blindly without context: a single em dash (Emily Dickinson, Cormac McCarthy, Joan Didion), one natural rule of three (Lincoln, Churchill), passive voice in scientific/legal writing (Watson & Crick), technical "robust" (Peter Huber, *Robust Statistics*), and smart quotes from standard word processors.

## Non-negotiable rules

- Do not conflate tiers: a `[oaicite]` artifact and a single em dash are not the same category.
- Personal voice rules in `voice-profile.md` or `rubric.md` override aesthetic defenses.
- Never claim that passing or failing any rule guarantees passing an external AI detector.

## Files

- `../references/rules-explainer.md` — full table of 15 rules organized by tier with examples and citations

## Related skills

- `linkedin-humanizer` — applies the rules in Passes 1-4
- `post-audit.md` (sibling) — runs the 9-point pre-publish quality audit
