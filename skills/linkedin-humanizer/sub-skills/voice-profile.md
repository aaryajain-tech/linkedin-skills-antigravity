# Sub-skill: Build / update the Voice & Brand Profile

Builds or refreshes the author's `voice-profile.md` in their local memory folder
(`../../../references/memory.md`) so every writing skill in this toolkit drafts
in the user's real voice instead of a generic voice. Works 100% locally from
user-supplied samples with no scraping or external APIs.

## When this runs

- User says "build my voice profile", "learn my voice", "set up my profile", or
  invokes `linkedin-humanizer --mode profile`.
- Offered the first time a writing skill runs and finds `filled: no`.

## Inputs (user-supplied only)

1. **Pasted writing samples (default).** Ask for 3-6 of the user's own real
   LinkedIn posts, comments, articles, or notes.
2. **Manual description.** The user can also state their niche, audience,
   preferred tone, and hard rules directly.

Never attempt to scrape or automatically retrieve posts from a LinkedIn profile URL.

## Steps

1. **Gather 3+ real samples** pasted by the user (or manual guidelines).
2. **Extract the voice fingerprint** directly from the samples:
   - sentence-length rhythm (short/medium/mixed, and how often a long line appears)
   - recurring openers and transitions they actually use
   - punctuation habits (soft `..` pause? occasional em dash? line breaks per idea?)
   - vocabulary they lean on, and any words/cliches they clearly avoid
   - emoji and hashtag behavior
3. **Confirm niche, ICP, and pillars** from the samples; confirm with the user
   rather than guessing.
4. **Capture hard rules and CTA/link style** the samples reveal or the user states.
5. **Write the profile to local memory.** Run
   `python3 "<repo root>/scripts/memory.py" init` from the working folder to
   create `./linkedin-memory/` if needed and check `voice-profile (write)`. Write
   there, starting from the `voice-profile (read)` copy if already filled, else
   from `../../../references/voice-profile.md`. Never edit the blank template
   inside `references/`. Copy 2-4 strongest lines verbatim into "Signature
   examples", and set `filled: yes`, `source: pasted` (or `manual`), and
   `updated: <today's date>`.
6. **Show the user the filled profile for confirmation** before saving, and note
   they can edit `voice-profile.md` by hand anytime.

## Hard rules

- Build the fingerprint from the user's ACTUAL samples. Never invent a voice.
- Preserve their genuine quirks (favorite phrases, natural rhythm).
- Be honest about sample coverage: with 3 samples, note it is a first pass that
  sharpens as more `gold/` posts accumulate.
- Never store secrets or sensitive third-party data you were not asked to save.

## Related

- Read by `linkedin-post-writer`, `linkedin-comment-drafter`,
  `linkedin-reply-handler`, `linkedin-repurposer`, and `linkedin-content-planner`.
