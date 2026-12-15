# Operating rules

How every skill in this toolkit works: manual user-supplied inputs, the unified
7-step content generation workflow, mandatory humanization, local author memory,
and strict draft-only output. Every `skills/*/SKILL.md` tells the agent to read
this file before it starts. Voice rules live in `voice-rules.md`, rule
conflicts are settled by `precedence.md`, user-pasted external text is governed
by `untrusted-content.md`, and local author memory rules live in `memory.md`.

Contents
- Draft-only operating boundary
- Manual input rule
- Unified 7-step content generation workflow
- Running local helper scripts
- Character and layout limits

## Draft-only operating boundary

This toolkit is **100% local and draft-only**:

- **No automated data collection:** Never scrape LinkedIn, never extract
  profiles/posts/comments automatically, and never assume access to private
  LinkedIn data.
- **No automated publishing or engagement:** Never publish posts, schedule posts,
  post comments or replies, add reactions, or repost automatically.
- **No external draft transmission:** Never send user drafts, notes, or voice
  profiles to external detector APIs or third-party writing/image services.
- **Manual review required:** Every output is a draft for the user to review,
  edit, and copy-paste into LinkedIn manually.

## Manual input rule

All skills work exclusively with information supplied directly by the user:
text, notes, documents, articles, transcripts, pasted LinkedIn posts, pasted
LinkedIn comments/threads, pasted LinkedIn profile text, writing samples,
business context, and brand guidelines.

If required information is missing (for example, the user pasted only a URL
without post or profile text, or has not provided a real figure/story), **ask
the user to provide or paste it** before proceeding. Never fabricate facts,
numbers, quotes, or personal experiences.

## Unified 7-step content generation workflow

Every post-generating workflow (`linkedin-post-writer` and
`linkedin-repurposer`) follows this coherent sequence:

1. **Understand the objective:** Identify topic, target audience, intended
   message, desired tone, and content format.
2. **Develop the content strategy:** Choose the angle, central insight,
   structure/hook formula, and compelling hook.
3. **Generate the first draft:** Write the draft grounded strictly in user-supplied
   material and local memory (`voice-profile.md`, `story-bank.md`, `gold/`).
4. **Automatically humanize (mandatory):** Pass the draft through the
   `linkedin-humanizer` engine to improve natural rhythm, author voice fit,
   narrative flow, and LinkedIn credibility while removing generic AI-sounding
   patterns.
5. **Run the quality audit (mandatory):** Evaluate the humanized draft against
   the 9-point authenticity and quality audit (naturalness, voice consistency,
   clarity, originality, repetition, AI patterns, factual accuracy, LinkedIn
   readability, professional credibility) and local `rubric.md` (via
   `linkedin-humanizer --mode judge` when a rubric or gold posts exist).
6. **Refine if necessary:** Fix weaknesses found during the audit without
   over-rewriting or distorting the author's intended meaning.
7. **Present the final draft package:** Deliver the final LinkedIn post,
   suggested hook, suggested CTA (where appropriate), relevant hashtags (where
   appropriate), brief quality assessment, and an optional alternative version
   when useful.

## Running local helper scripts

All scripts and libraries use the Python standard library only and run locally
with zero network access. Below, `$B` is the repository root (two folders up
from `skills/<name>/`).

```bash
# Where the author's memory is, and which Voice Profile and Story Bank to read
python3 "$B/scripts/memory.py" where

# Initialize a local ./linkedin-memory/ folder in the working directory
python3 "$B/scripts/memory.py" init

# Deterministic stylometry comparing a draft against approved gold posts
python3 "$B/scripts/voice_stats.py" --draft draft.md

# Build a clean-context judge brief and check the verdict
python3 "$B/scripts/judge.py" prompt --draft draft.md
python3 "$B/scripts/judge.py" check --verdict answer.txt --round 1

# Optional Phase 2 bridge: save a finalized, placeholder-free post into local SQLite at PENDING_APPROVAL
# (Pure stdlib, reads zero credentials, never approves, schedules, or publishes)
python3 "$B/scripts/save_draft.py" --title "Draft title" --content-file draft.txt
```

## Character and layout limits

- **LinkedIn post hard cap:** 3,000 characters (sweet spot: 900-1,300 chars for
  medium posts; 1,500-1,900 chars for structured long-form).
- **Mobile fold:** First 140-210 characters appear before `... see more`.
- **Comments:** 200-350 characters (LinkedIn hard limit: 1,250 characters).
- **Replies:** 150-300 characters.
- **External links:** Keep external links out of the post body; place them in a
  first-comment draft note instead.
