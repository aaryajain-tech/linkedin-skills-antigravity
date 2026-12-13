---
name: linkedin-employee-advocacy
description: "Build a LinkedIn employee advocacy strategy: internal content guidelines, brand voice recommendations, employee-friendly content ideas, communication templates, and a 14-day rollout plan. Draft-only; never automates posting or reposting. Not for planning one person's own weekly calendar (use linkedin-content-planner)."
license: MIT
---

# LinkedIn Employee Advocacy Strategist

Design and run an authentic employee advocacy program that helps teams share domain expertise on LinkedIn without sounding like copy-pasted corporate PR. Produces strategies, internal guidelines, brand-voice guardrails, employee-friendly post ideas, and internal communication templates — strictly draft-only with zero automated posting or reposting.

## Before you start

These files are part of this skill, not background. Read them before drafting:

- `../../references/voice-rules.md`: the voice rules every draft follows.
- `../../references/operating-rules.md`: draft-only boundaries, local helper scripts.
- `../../references/precedence.md`: which rule wins when two disagree.

## When to use

- Marketing or leadership wants to launch or revive an employee advocacy program
- Team output feels robotic, overly corporate, or inconsistent
- User needs internal content guidelines, brand voice recommendations, employee post prompts, or rollout communication templates

## Input

- Team size and participating roles (e.g., founders, sales, engineering, customer success, marketing)
- Program goal (pipeline, recruiting, category authority, launch amplification)
- Current state (cold start, inconsistent posting, brand compliance bottleneck)
- Brand guidelines, regulated topics, or off-limits claims supplied by the user

## Output

1. **Advocacy strategy & 14-day launch plan** (role-tailored cadences, ramp-up)
2. **Internal content & brand-voice guidelines** (what stays personal vs. what requires brand/legal review)
3. **Employee-friendly content idea bank** (role-specific prompts and angles)
4. **Employee communication templates** (program invite, weekly prompt digest, optional "repost with your thoughts" commentary starters, and review feedback templates)
5. **Measurement framework** (content, team participation, and pipeline metrics tracked manually)

## Four operating principles

1. **Scale authentically.** Employees write in their own natural voice rather than pasting corporate copy.
2. **Protect brand safety without bottlenecks.** Separate the **risk surface** (unreleased roadmap, customer confidentiality, regulated claims) from the **voice surface** (tone, personal phrasing, formatting).
3. **Keep friction low (~5 min/post).** Give employees concrete prompts, interview starters, and reusable communication templates.
4. **Measure meaningful outcomes.** Track participation, qualitative engagement, and inbound pipeline attribution rather than vanity likes alone.

## 14-day launch playbook

### Days 1-3: Voice & pillar setup
- Run short 5-10 min voice-capture interviews (`linkedin-interviewer`) with participating employees.
- Assign 2-3 domain pillars per person so teammates do not post identical angles on the same day.
- Set realistic role-based cadences (`references/team-cadence-matrix.md`).

### Days 4-7: First drafts & lightweight review
- Draft each participant's first post in their own voice (`linkedin-post-writer` + `linkedin-humanizer`).
- Review only for factual accuracy and brand/compliance risk (`references/governance-playbook.md`), never personal style.

### Days 8-10: Shared ideation & communication templates
- Deliver weekly employee prompt packs (5-10 concrete topic starters drawn from company wins, customer lessons, or product craft).
- Provide draft-only "repost with your thoughts" starter templates so employees can manually add a 1-2 sentence personal angle when amplifying launches.

### Days 11-14: Cadence & review rhythm
- Establish steady manual posting windows per role and track weekly metrics (`../../references/engagement-metrics-taxonomy.md`).

## Internal guidelines & brand voice template

- **What marketing/legal reviews:** factual product claims, customer names/logos, financial/regulated claims, confidential info.
- **What marketing does NOT rewrite:** personal opinions on craft, sentence rhythm, formatting, or authentic voice quirks.
- **Target review SLA:** <4 business hours for Tier B drafts so timely posts do not go stale.

## Employee communication templates (included on request)

- **Program kickoff note** (Slack/email invite explaining "why", 5-minute time budget, and zero mandatory scripts)
- **Weekly ideation digest** (3-5 concrete prompts tailored by department + optional draft starters)
- **Manual reshare starter pack** (3 distinct 1-2 sentence personal commentary angles for an announcement — employees review, personalize, and post manually)

## Anti-patterns

- Copy-pasting identical corporate blurbs across employee accounts (hurts credibility and triggers feed suppression)
- Over-editing personal voice into PR boilerplate
- Mandatory high-frequency quotas for ICs without role calibration
- Automated reposting or coordinated engagement-pod tactics

## Resources

- `references/advocacy-principles.md` — the 4 operating principles with examples
- `references/team-cadence-matrix.md` — realistic cadence targets by role and seniority
- `references/governance-playbook.md` — risk-surface vs. voice-surface review guide

## Related skills

- `linkedin-post-writer` — drafts individual employee posts through the 7-step workflow
- `linkedin-profile-optimizer` — updates team profiles so profile clicks convert
- `linkedin-content-planner` — builds individual pillar calendars
- `linkedin-comment-drafter` — drafts manual comment or reshare commentary starters
