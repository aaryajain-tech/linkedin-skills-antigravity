# Examples — LinkedIn Comment Drafter

## Example invocation (manual paste)

> User: "Draft a thoughtful, practitioner-tone comment on this post I'm reading:
> Author: Maya Lin
> Post: 'We moved our entire onboarding checklist out of PDFs into an interactive 4-step workflow and support tickets dropped in week one. Curious — what's the highest-leverage onboarding change you've shipped this year?'"
>
> Skill: [Detects closing question, reads Story Bank for any real onboarding metric or asks if missing, drafts 2-3 non-generic variants using T2 Answer-the-Closing-Question and T1 Missing-Piece, runs humanizer pass]
>
> Skill returns:
> - **Option 1 (T2 Answer-the-Closing-Question, Practitioner tone):** "Maya, moving our day-one setup from a 12-page doc to three 90-second checklists cut setup calls by half in Q2. The real unlock wasn't the format though.. it was forcing each step to end with a single test the user could run themselves. Did you see ticket drops across all tiers or mostly self-serve?" (298 chars)
> - **Option 2 (T1 Missing-Piece, Analytical tone):** ...
> - Draft-only note for manual review and copy-paste into LinkedIn.
