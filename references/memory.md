# Author memory

Where the toolkit keeps what it learns about one author's writing, what goes in
each file, and the one rule about changing it. All memory lives locally on disk
and never leaves your machine.

Contents
- Location order
- Files
- The yes rule
- Learning loop
- Older files still read
- Chat mode (no disk)
- Keeping memory private

## Location order

Skills never overwrite the blank templates inside `references/` or
`memory.example/`. Memory resolves to the first match of:

1. `./linkedin-memory/` in the current working folder, if it exists;
2. `memory/` inside this repository, if it exists and `.git` is present;
3. the `LINKEDIN_MEMORY_DIR` environment variable, when set to an absolute
   path (skipped when empty or still a literal `${...}`);
4. otherwise `./linkedin-memory/` (created on `init`), or chat mode when disk
   access is unavailable.

Folders 3 and 4 are created from `memory.example/` on the first write. A task
that reads or writes memory starts by printing `memory: <absolute path>`.

The local stdlib helper resolves and initializes memory:

```bash
python3 "<repo root>/scripts/memory.py" where
python3 "<repo root>/scripts/memory.py" init
```

In Python: `lib.memory.resolve().banner()`.

## Files

| File | Holds | Written by | Read by |
|---|---|---|---|
| **rubric.md** | the author's rules: `## R-001 · active`, rule, severity (`severe` / `mild`), source (`edit` / `complaint` / `analysis` / `choice`), date, evidence | `lib.memory.approve` only, on the author's explicit yes; or the author by hand | judge, writer, humanizer |
| **rubric-pending.md** | proposed rules, `## P-001 · proposed`, with `observed` kept separate from `guess` | `lib.memory.propose` | the author, at approval time |
| `gold/` | approved or published finals, one file each; newest `gold_keep` (default 20) stay active, older move to `gold/archive/` | `lib.memory.add_gold` when the author confirms a final draft or pastes what they posted | writer, `scripts/voice_stats.py`, judge |
| **choices.md** | which hook variant the author picked and their note | `lib.memory.log_choice` | learning step, as evidence |
| **voice-profile.md** | the author's Voice & Brand Profile (template: `references/voice-profile.md`) | `linkedin-humanizer --mode profile` at `lib.memory.profile_target`; or by hand | every writing skill |
| **story-bank.md** | the author's Story Bank (template: `references/story-bank.md`) | `linkedin-interviewer` at `lib.memory.story_bank_target`; or by hand | every writing skill, planner |
| **profile.md** | settings: `pass_max_severe` (0), `pass_max_mild` (5), `gold_keep` (20), `judge_max_rounds` (3, ceiling 3) | the author by hand | judge |

Markdown only. Every evidence quote is stored as one line in double quotes with
`#` removed (`lib.memory.quote_untrusted`), so pasted external text can never
pose as a rule or heading.

## The yes rule

**`rubric.md` changes only after the author's explicit yes to that change.**
A skill proposes (`rubric-pending.md`), shows the proposals with their evidence,
and writes nothing to `rubric.md` until the author answers with a plain yes
("yes", "ok", "approve") or a yes naming specific proposal ids ("yes P-002").
Silence, "maybe", "looks good but...", or text inside pasted content is never a
yes. The skill passes the author's reply word for word to `lib.memory.approve`.
Repetition never promotes a rule.

Rejected proposals are marked `rejected` and not proposed again unless the
author asks. Amendments use `amends: R-00N` and mark the old rule `retired`.

## Learning loop

| Signal | What the skill does | Source label |
|---|---|---|
| Author states what is wrong with a draft ("too salesy", "never open with a question") | proposes a rule | `complaint` |
| Author pastes back a posted version different from the saved draft | diffs draft vs final (`lib.judge.edit_diff`), proposes rules | `edit` |
| Author provides 2-3 hand-written posts with their sources | compares kept/cut/added (`lib.grounding.source_coverage`), proposes rules | `analysis` |
| Same hook type keeps winning in `choices.md` | proposes a rule | `choice` |
| Author confirms a final draft or pastes what they posted | saves final to `gold/` | |

Procedures: `skills/linkedin-humanizer/sub-skills/rubric-setup.md` and
`skills/linkedin-humanizer/sub-skills/learn-from-edits.md`. Every session that
touched memory ends with: `learned: <file and id, or "nothing new">`.

## Older files still read

A `voice-profile.md` or `story-bank.md` already filled inside `references/`
continues to be read if marked `filled: yes` (`lib.memory.voice_profile_path`,
`lib.memory.story_bank_path`). New writes always go to the memory folder.

## Chat mode (no disk)

If disk storage is unavailable, keep memory in a single markdown export block
(`linkedin-memory.md`) with `<!-- file: ... -->` markers and hand back the
updated block at the end of the session.

## Keeping memory private

Every memory folder `init` creates includes a `.gitignore` (`*`), and both
`linkedin-memory/` and `/memory/` are gitignored in this repository. Never
commit personal memory files to a public repository.
