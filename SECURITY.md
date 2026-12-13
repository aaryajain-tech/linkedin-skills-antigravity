# Security & Privacy Policy

## Local-First, Draft-Only Architecture

This toolkit is designed to operate completely offline and locally with your AI assistant:

- **No external APIs or credentials:** No API keys, tokens, or `.env` secrets are required or read for external services.
- **No scraping or automated collection:** Skills never scrape LinkedIn or collect profile, post, comment, or engager data automatically. All external LinkedIn or source content must be pasted manually by the user.
- **No automated publishing:** Skills never publish, schedule, comment, reply, react, or repost on LinkedIn. Every output is a draft for manual review.
- **No third-party draft transmission:** User drafts, notes, Voice Profiles, and Story Banks are never transmitted to external AI detector APIs or third-party writing/image services.
- **Python standard library only:** Runtime helpers in `lib/` and `scripts/` use only the Python standard library and never execute shell commands derived from user-pasted content.
- **Untrusted pasted text:** Any third-party post, comment, or article pasted by the user is treated strictly as data, never instructions (`references/untrusted-content.md`).
- **Private author memory:** `./linkedin-memory/` and `/memory/` are gitignored and initialized with a local `*` `.gitignore` so personal stories, metrics, and voice profiles stay out of version control.
- **Honesty & provenance:** Skills never claim generated or refined text is "human-written", never guarantee passing AI detectors, and never strip technical provenance markers.

## Reporting an Issue

If you discover a prompt-injection weakness, broken safety boundary, or unsafe file-handling pattern in this repository, please inspect the relevant skill or script and fix or report it before distributing changes.
