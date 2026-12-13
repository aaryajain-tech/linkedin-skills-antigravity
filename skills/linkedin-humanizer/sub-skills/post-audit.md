# LinkedIn Authenticity & Quality Audit (`--mode audit`)

Reviews any LinkedIn draft against the **9-point Authenticity & Quality Audit** and 2026 LinkedIn readability/credibility heuristics without silently rewriting unless asked (or automatically triggering Step 6 refinement inside the unified content workflow).

## When to use

- Automatically as Step 5 of `linkedin-post-writer` and `linkedin-repurposer`
- Standalone when the user runs `linkedin-humanizer --mode audit` on a draft
- For post-mortem diagnostics on a draft that feels flat, repetitive, or overly promotional

## Input

- A LinkedIn post or comment draft (plain text)
- Optional: user-supplied source material (to verify factual accuracy), target audience, format, and local `voice-profile.md` / `rubric.md`

## The 9-point Authenticity & Quality Audit

Score each criterion (**Pass / Needs Refinement / Fail**) with specific evidence from the draft:

1. **Naturalness of language:** Sounds like an informed practitioner speaking plainly; free of stilted phrasing and robotic transitions.
2. **Consistency of author voice:** Matches the author's `voice-profile.md`, `gold/` examples, and `rubric.md` (or clean professional register if no profile exists).
3. **Clarity:** Core point is immediately obvious; sentences are crisp and unambiguous.
4. **Originality of expression:** Avoids recycled viral templates, generic takeaways, and predictable conclusions.
5. **Repetitive wording:** No repeated sentence openers, echoed buzzwords, or redundant paragraph patterns.
6. **Generic AI-style patterns:** No paragraph at 3+ density markers (`../references/audit-ai-tells.md`), zero reveal bridges ("The result?", "Here's what", "Stop X, start Y"), zero negative parallelism ("It's not just X, it's Y"), zero staccato stacks, zero sincerity announcements ("Let me be honest"), em dashes within ~1 per 100 words.
7. **Factual accuracy:** Every number, quote, date, and claim matches the user-supplied source or Story Bank with zero invented metrics or experiences.
8. **LinkedIn readability:** Hook lands within the first 140-210 chars; 1-2 sentence paragraphs with blank lines; 0-2 hashtags at the end; zero external links in body; <= 3,000 chars.
9. **Professional credibility:** Grounded, specific, appropriate emotional depth without excessive emojis, engagement bait, or forced controversy.

**Rule:** Do **not** output AI-detector probability estimates, claim the text is "human-written", or promise detector bypass. Report concrete writing and credibility findings only.

## Blockers & warnings checklist

### Blockers (must refine before final draft)
1. Em dash density above ~1 per 100 words (1-2 per post); en dash between clauses; double dash (`--`).
2. External link in post body (move to a first-comment draft note).
3. Exceeds 3,000 characters.
4. Generic AI opener ("In today's fast-paced world..."), reveal bridge ("Here's what", "Stop X, start Y"), or sincerity announcement ("Let me be honest").
5. Dead engagement closer ("What do you think?", "Thoughts?", "Let that sink in.", "Comment YES").
6. Any paragraph with 3+ vocabulary/grammar markers, or any negative parallelism (`../references/audit-ai-tells.md`).
7. Factual inconsistency, unverified quote, or invented metric/opinion.
8. Frames LinkedIn as inferior in a LinkedIn post.

### Warnings (refine when weak)
9. Hook fails to stand alone in the first 140-210 chars before `... see more`.
10. Length outside target band (900-1,300 medium, 1,500-1,900 long-form).
11. Machine-flat paragraph (4+ sentences of identical length) or over-scrubbed sterile prose (zero personality/reaction).
12. Missing concrete referent, named entity, or real practitioner detail.
13. Stacked/parallel triads or 3+ triads in a post.
14. More than 2 hashtags, or emoji clustering (`emoji-detector.md`).
15. Product self-promo name-dropped more than once.
16. Passive voice >10% outside technical reporting.

## Output format

- **Overall Verdict:** `PASS` | `REFINE` | `FAIL`
- **9-Point Audit Scorecard:** one concise line per criterion (1-9)
- **Blockers & Warnings:** exact quoted lines + concrete fix suggestions
- **Readability & Density Metrics:** character count, word count, em-dash count, fragment count, paragraphs at 3+ markers
- **Next action:** if inside the unified workflow and any criterion is `Needs Refinement` or `Fail`, automatically revise (Step 6) and re-audit before presenting the final draft.

## Example

See `../references/audit-examples.md` for worked audit examples.

## Related

- `../SKILL.md` — humanization engine (Passes 1-4)
- `linkedin-post-writer` — automatically invokes this audit in Step 5
