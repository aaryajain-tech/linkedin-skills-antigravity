---
name: linkedin-profile-optimizer
description: "Optimize a LinkedIn profile from user-supplied profile text: headlines, About section (7-step structure), Experience descriptions, Featured items, Skills, positioning, and keyword relevance. Triggers on review my profile, rewrite my headline, fix my About, profile audit, LinkedIn bio. Not for writing feed posts (use linkedin-post-writer)."
license: MIT
---

# LinkedIn Profile Optimizer

Audit and rewrite the components of a LinkedIn profile (headline, About section, Experience descriptions, Featured, Skills, banner/photo guidance, custom URL, and recommendations) using **manually supplied profile information**. Strengthens professional positioning, keyword relevance, and reader clarity without fabricating experience or scraping profile URLs.

## Before you start

These files are part of this skill, not background. Read them before auditing:

- `../../references/voice-rules.md`: the voice rules every draft follows.
- `../../references/operating-rules.md`: draft-only boundaries, manual input rules, local helper scripts.
- `../../references/precedence.md`: which rule wins when two disagree.

## When to use

- User pastes their LinkedIn profile text (or resume/bio) and asks for a profile audit or rewrite
- User wants to optimize their headline, About section, or Experience descriptions
- User wants stronger positioning and keyword relevance for clients, job seeking, or authority

## Input

**Manually supplied profile information only.** Never attempt to scrape or fetch a LinkedIn profile URL. If the user provides only a URL, ask them to copy-paste their profile sections (or describe visual sections) before scoring anything.

- Profile text: headline, About, Experience entries, Skills, custom URL
- Optional visual descriptions: photo, banner, Featured items
- Positioning goal: **clients** / **job seeking** / **authority**
- Target keywords or ICP audience (optional; ask if unclear)

## Output

1. **Scorecard** (9 components rated Pass / Needs Work / Missing)
2. **Priority fixes** (ranked by conversion impact)
3. **Before -> After rewrites** (headline options, About section, Experience bullets, Featured plan, recommendation request templates)
4. **Keyword & positioning notes** (without stuffing or corporate buzzwords)

## Steps

1. **Intake.** Collect pasted profile text, positioning goal, and target audience/keywords. Flag any missing sections rather than guessing their contents.
2. **Score each of 9 components** against the criteria below and `references/`.
3. **Optimize headline** using `[What You Do] | [Who You Help] [Achieve What Result]` (up to 220 chars, keyword-relevant, clear value proposition). Offer 2-3 variations.
4. **Rewrite About section** with the 7-step structure (`references/about-section-templates.md`), verifying the opening hook fits in the first **265-275 chars** before `... see more`.
5. **Curate Featured** (3 items matched to goal):
   - **Clients:** lead magnet + case study with real metrics + booking/contact link
   - **Job seeking:** portfolio + work samples + flagship post
   - **Authority:** flagship post + media/talk feature + newsletter
6. **Improve Experience descriptions** as `action verb + specific outcome/metric` (using only metrics the user supplied or confirming placeholders `[ADD METRIC]`), plus 5+ relevant skills per role and top 3 pinned skills.
7. **Humanizer check.** Pass rewritten headline, About, and Experience copy through `linkedin-humanizer` to eliminate AI-sounding profile clichés ("passionate thought leader", "driven professional", "results-oriented", "leveraging synergies").
8. **Deliver before/after drafts** for manual copy-paste into LinkedIn.

## Nine-component scorecard

| # | Section | Pass criteria (2026) |
|---|---|---|
| 1 | **Photo** | >=400x400, face fills ~60% of frame, recent (<3 years), natural light |
| 2 | **Banner** | 1584x396, key text in right 2/3, high contrast, clear value prop + CTA |
| 3 | **Headline** | Uses ~220 chars cleanly; clear role + audience + concrete outcome + search keywords |
| 4 | **About** | 200-300 words, first-person, 7-step structure, hook in first 265-275 chars |
| 5 | **Featured** | 3 goal-matched items with clear titles and custom 1200x627 thumbnails |
| 6 | **Experience** | Bullets follow `action verb + specific result`, relevant skills tagged per role |
| 7 | **Skills** | Curated core skills (up to 50), top 3 pinned, aligned with target search keywords |
| 8 | **Custom URL** | Clean `linkedin.com/in/firstnamelastname` handle |
| 9 | **Recommendations** | At least 3 recent, project-specific recommendations from diverse stakeholders |

## Hard rules

Global voice rules: `../../references/voice-rules.md`. Additional skill-specific rules:

- **First person ("I help...")**, never third person ("Jane is a passionate...").
- **Never fabricate credentials, roles, metrics, or client results.** Use `[ADD METRIC]` when a number is missing.
- Never use profile clichés: "passionate thought leader", "driven professional", "results-oriented", "guru", "ninja".
- Break About copy into short, scannable paragraphs with whitespace.
- Never score or rewrite a section the user has not provided.

## Reference files

- `references/profile-headline-formulas.md` — 220-char headline formulas + examples
- `references/about-section-templates.md` — 7-step About structure with character budgets
- `references/featured-section-playbook.md` — goal-matched Featured section patterns
- `references/banner-photo-specs.md` — dimensions, composition, mobile test
- `references/experience-skills-rules.md` — Experience bullet rewriting, skills, URL, and recommendation templates

## Related skills

- `linkedin-content-planner` — align weekly content pillars with profile positioning
- `linkedin-post-writer` — draft flagship posts to pin in Featured
- `linkedin-humanizer` — scrub AI-sounding clichés from profile copy
