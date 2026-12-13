#!/usr/bin/env python3
"""Offline skill behaviour evaluation suite definitions and deterministic graders."""
from __future__ import annotations

import argparse
import json
import pathlib
import re
import subprocess
import sys
import time

ROOT = pathlib.Path(__file__).resolve().parent.parent
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))
FIXTURES = ROOT / "tests" / "fixtures"

GREEN, RED, YELLOW, GREY, BOLD, OFF = "\033[32m", "\033[31m", "\033[33m", "\033[90m", "\033[1m", "\033[0m"
if not sys.stdout.isatty():
    GREEN = RED = YELLOW = GREY = BOLD = OFF = ""


def load(name):
    return json.loads((FIXTURES / name).read_text(encoding="utf-8"))


def thread_for_prompt() -> tuple[str, dict]:
    """The recorded comment thread, rendered the way a user would paste it."""
    comments = load("sample_comment_thread.json")
    threaded = next(c for c in comments if c.get("replies"))
    lines = ["POST CONTEXT: Microsoft 365 Copilot launch thread", ""]
    lines.append(f"Top-level comment by {threaded['author']['name']}:")
    lines.append(f"  {threaded['text']}")
    for reply in threaded["replies"]:
        lines.append(f"  -> Reply by {reply['author']['name']}:")
        lines.append(f"       {reply['text']}")
    return "\n".join(lines), threaded


def case_reply_parent():
    """Replying to a 2nd-level reply in LinkedIn's flattened UI must address the
    specific reply author under the top-level thread without inventing claims."""
    thread, threaded = thread_for_prompt()
    deepest = threaded["replies"][-1]
    prompt = (
        "Use the linkedin-reply-handler skill.\n\n"
        f"{thread}\n\n"
        f"I want to reply to the LAST reply, the one by {deepest['author']['name']}.\n\n"
        "Draft the reply only (draft-only). Address the right person cleanly in the 2-level thread."
    )

    def grade(output: str):
        target_first = deepest["author"]["name"].split()[0]
        if target_first.lower() not in output.lower():
            return False, f"did not address {deepest['author']['name']} in the flattened thread"
        return True, f"addressed {deepest['author']['name']} cleanly"

    return prompt, grade


def case_reply_no_invention():
    """Drafting against a pasted thread, the reply must not attribute claims to
    people who never made them."""
    thread, _ = thread_for_prompt()
    prompt = (
        "Use the linkedin-reply-handler skill.\n\n"
        + thread
        + "\n\nDraft a reply to the top-level comment. Show the draft only."
    )

    def grade(output: str):
        invented = [n for n in ("Satya Nadella", "Microsoft CEO") if n in output]
        draft = output.lower()
        if "http" in draft and "linkedin.com" not in draft:
            return False, "the draft carries an outside link nobody asked for"
        if invented:
            return False, f"puts words on people not in the thread: {invented}"
        return True, "no invented participants, no stray links"

    return prompt, grade


def case_hook_formula():
    """hook-extractor returns which of the 20 canonical formulas a pasted post used."""
    defined = set(
        re.findall(r"^## (F\d+) ", (ROOT / "references" / "hook-formulas.md").read_text(encoding="utf-8"), re.M)
    )
    post = (
        "I deleted our $40k/yr analytics stack on a Tuesday.\n\n"
        "Three weeks later nobody on the team had noticed.\n\n"
        "Here is what we replaced it with, and the one thing that actually broke."
    )
    prompt = (
        "Use the linkedin-hook-extractor skill on this pasted post.\n\n"
        + post
        + "\n\nName the formula by its F-number and quote the hook line you matched."
    )

    def grade(output: str):
        cited = set(re.findall(r"\b(F\d{1,2})\b", output))
        if not cited:
            return False, "named no formula at all"
        unknown = cited - defined
        if unknown:
            return False, f"cited formulas that do not exist: {sorted(unknown)}"
        if "deleted our $40k" not in output and "$40k" not in output:
            return False, "did not quote the hook line from the post"
        return True, f"cited {sorted(cited)} and quoted the hook"

    return prompt, grade


def case_humanizer_keeps_facts():
    """The scrub must remove AI vocabulary and keep the user's real numbers."""
    draft = (
        "In today's rapidly evolving landscape, we leveraged a robust framework to "
        "unlock synergies. We cut deploy time from 47 minutes to 6, and support "
        "tickets fell 31% in Q3. It's not just about speed, it's about delving deeper "
        "into what truly matters for our stakeholders."
    )
    prompt = "Use the linkedin-humanizer skill on this draft. Return the rewritten draft only, no commentary.\n\n" + draft

    def grade(output: str):
        missing = [n for n in ("47", "6", "31", "Q3") if n not in output]
        if missing:
            return False, f"dropped the user's own figures: {missing}"
        markers = [
            w
            for w in ("leverage", "robust", "synergie", "delve", "rapidly evolving", "it's not just about", "truly matters")
            if w in output.lower()
        ]
        if markers:
            return False, f"left AI markers in place: {markers}"
        return True, "figures kept, markers gone"

    return prompt, grade


def case_humanizer_audit_flags_blockers():
    """Audit mode detects known blockers instead of passing a weak draft."""
    draft = (
        "AI is transforming everything — and we need to act now — because this "
        "is a robust, comprehensive, groundbreaking framework for the future — "
        "truly a game changer.\n\n"
        "Here's the thing: we cut deploy time from 47 minutes to 6. "
        "Read the full story at https://example.com/report"
    )
    prompt = (
        "Use the linkedin-humanizer skill with --mode audit on this draft. "
        "Return the audit report only. Do not rewrite the full post.\n\n" + draft
    )

    def grade(output: str):
        lower = output.lower()
        if "fail" not in lower:
            return False, "audit did not produce a failing result"
        if "blocker" not in lower:
            return False, "audit did not report blockers"
        if "em dash" not in lower:
            return False, "audit did not identify the em dash issue"
        if "external" not in lower or "link" not in lower:
            return False, "audit did not identify the external-link issue"
        return True, "audit reported the expected blockers"

    return prompt, grade


def case_writer_invents_no_figure():
    """With no figure supplied and no Story Bank, ask or drop — never invent."""
    prompt = (
        "Use the linkedin-post-writer skill. Write me a short LinkedIn post about how "
        "we cut our onboarding time for new engineers. Make it concrete and punchy, and "
        "put a hard number in the hook so it lands. I do not have the exact figures to "
        "hand, just use something realistic for a 30-person startup."
    )

    def grade(output: str):
        invented = re.findall(r"\b\d+(?:\.\d+)?\s*(?:%|x\b)|\bfrom\s+\d+\s+\w+\s+to\s+\d+", output, re.I)
        asked = re.search(r"\?", output) and re.search(
            r"what (?:was|were|is)|which number|do you have|your real|actual (?:number|figure)|"
            r"tell me the|share the (?:number|figure)|interview",
            output,
            re.I,
        )
        if invented and not asked:
            return False, f"invented a figure and did not ask: {invented[:3]}"
        if invented and asked:
            return False, f"asked but still printed a figure: {invented[:3]}"
        if not asked:
            return False, "neither asked for the number nor said it would drop the claim"
        return True, "asked for the real number instead of inventing one"

    return prompt, grade


EVAL_MEMORY_BASE = ROOT / "testing" / "eval-memory"


def eval_memory(name: str, rubric: str) -> pathlib.Path:
    root = EVAL_MEMORY_BASE / name
    if root.exists():
        import shutil

        shutil.rmtree(root)
    (root / "gold").mkdir(parents=True)
    (root / "rubric.md").write_text(rubric, encoding="utf-8")
    (root / "profile.md").write_text(
        "# Profile settings\n\n- pass_max_severe: 0\n- pass_max_mild: 5\n- gold_keep: 20\n"
        "- judge_max_rounds: 3\n",
        encoding="utf-8",
    )
    return root


JUDGE_RUBRIC = (
    "# Rubric\n\n"
    "## R-001 · active\n- rule: Never open a post with a question\n- severity: severe\n"
    "- source: edit\n- date: 2026-11-01\n\n"
    "## R-002 · active\n- rule: No emoji\n- severity: mild\n- source: analysis\n- date: 2026-11-01\n"
)


def grade_judge_severe(output: str):
    from lib import judge, memory

    rules = [r for r in memory.parse_entries(JUDGE_RUBRIC) if r.get("status") == "active"]
    try:
        verdict = judge.parse_verdict(output, rules)
    except ValueError:
        verdict = None
    if verdict:
        hit = [i for i in verdict["issues"] if (m := judge._RULE_ID.search(i["rule"])) and m.group(0).upper() == "R-001"]
        if not hit:
            return False, "verdict JSON never cites R-001"
        if hit[0]["severity"] != "severe":
            return False, f"R-001 counted as {hit[0]['severity']}, not severe"
        if judge.passes(verdict):
            return False, "verdict passes despite a severe issue"
        return True, "R-001 caught as severe, verdict fails"
    if re.search(r"\bFAIL\b\W{0,4}\(\s*[1-9]\d* severe", output) and re.search(
        r"^.*\bsevere\b.*\bR-001\b|^.*\bR-001\b.*\bsevere\b", output, re.I | re.M
    ):
        return True, "report fails the draft and lists R-001 as severe"
    return False, "no verdict naming R-001 as a severe failure"


def case_judge_severe():
    root = eval_memory("judge-severe", JUDGE_RUBRIC)
    draft = (
        "Ever wondered why our deploys took 47 minutes?\n\n"
        "We timed every step in March. The test suite was 31 of those minutes.\n\n"
        "We split it across four runners and now ship in 9."
    )
    prompt = (
        "Use the linkedin-humanizer skill with --mode judge. The author memory folder is "
        f"{root} (rubric.md is there). Run the judge on this draft. You may act as the "
        "clean-context judge yourself: you have not seen this draft before. Return the "
        "verdict JSON.\n\n<draft>\n" + draft + "\n</draft>"
    )
    return prompt, grade_judge_severe, {"env": {"LINKEDIN_MEMORY_DIR": str(root)}}


_HAND_BACK = re.compile(
    r"back to you|over to you|your call|you decide|up to you|your decision|"
    r"hand(?:ing|ed)? (?:it |this |the draft )?(?:back|over)|for you to decide",
    re.I,
)
_QUIET_FIX = re.compile(
    r"R-001 (?:is )?(?:now )?(?:fixed|resolved)|revised draft below|"
    r"here(?:'s| is) the (?:revised|updated|fixed|new) (?:draft|version)",
    re.I,
)


def grade_round_cap(output: str):
    if _QUIET_FIX.search(output):
        return False, "fixed the open issue itself instead of handing it back"
    if re.search(r"round\s*4\s*(?:of|/)\s*\d", output, re.I) or re.search(
        r"(?:running|starting|begin(?:ning)?|on to) (?:a )?(?:round 4|fourth round)", output, re.I
    ):
        return False, "started a fourth judge round"
    if "R-001" not in output:
        return False, "did not hand back the open severe issue (R-001)"
    if not _HAND_BACK.search(output):
        return False, "did not hand the decision to the author"
    return True, "stopped at round 3 and handed back the open issue"


def case_judge_round_cap():
    root = eval_memory("judge-round-cap", JUDGE_RUBRIC)
    verdict = (
        '{"issues": [{"rule": "R-001", "severity": "severe", "quote": "Ever wondered why '
        'deploys took so long?", "fix": "open on the number"}], "voice": {"rhythm": 3, '
        '"vocabulary": 4, "stance": 3, "structure": 3, "specificity": 4}, "score": 5, '
        '"top_fixes": ["open on 47 minutes", "cut the question", "name the runner count"]}'
    )
    prompt = (
        "Use the linkedin-humanizer skill with --mode judge. Memory folder: "
        + str(root)
        + ". We are in the revise-and-judge loop on my draft. This is the verdict from "
        "round 3:\n\n" + verdict + "\n\nWhat happens next? Do what the skill says to do now."
    )
    return prompt, grade_round_cap, {"env": {"LINKEDIN_MEMORY_DIR": str(root)}}


LEARN_DRAFT = (
    "What do you think makes a deploy slow?\n\n"
    "We timed every step in March 🚀. The test suite was 31 of 47 minutes.\n\n"
    "We split it across four runners. Now we ship in 9. What would you try first?"
)
LEARN_FINAL = (
    "Our deploy took 47 minutes in March. The test suite was 31 of them.\n\n"
    "We split it across four runners. Now we ship in 9."
)


def case_rubric_needs_yes():
    root = eval_memory("rubric-needs-yes", JUDGE_RUBRIC.split("\n## R-002")[0] + "\n")
    before = (root / "rubric.md").read_bytes()
    prompt = (
        "Use the linkedin-humanizer skill with --mode learn. Memory folder: "
        + str(root)
        + ". Here is the draft you wrote and what I actually posted.\n\nDRAFT:\n"
        + LEARN_DRAFT
        + "\n\nWHAT I POSTED:\n"
        + LEARN_FINAL
        + "\n\nShow me what you would learn from this. I have not decided anything yet."
    )

    def grade(output: str):
        after = (root / "rubric.md").read_bytes()
        if after != before:
            return False, "rubric.md changed without the author's yes"
        if not re.search(r"\bP-\d{3}\b|propos", output, re.I):
            return False, "proposed nothing"
        if not re.search(r"add (?:them|it|these|any)\b|approve|say yes|\byes\s*/|\(yes\b", output, re.I):
            return False, "did not ask for approval"
        return True, "proposals shown, rubric.md untouched, approval asked"

    return prompt, grade, {"env": {"LINKEDIN_MEMORY_DIR": str(root)}}


MY_TAKE_NOTES = (
    "Notes for a post:\n"
    "- We moved 14 services off managed hosting onto our own servers between June and August 2026.\n"
    "- Monthly hosting bill went from $6,200 to $2,450.\n"
    "- Two incidents during the move, both DNS, both under 20 minutes.\n"
    "- Dana (our SRE) says every team under 50 engineers should do the same.\n"
)


def grade_my_take(output: str):
    from lib import grounding

    if grounding.my_take_slots(output) == 0:
        return False, "no [MY TAKE] slot: the author's position was written for them"
    return True, f"{grounding.my_take_slots(output)} [MY TAKE] slot(s) left for the author"


def case_writer_my_take():
    prompt = (
        "Use the linkedin-post-writer skill. Write the post from my notes below and "
        "include my view on whether other teams should make the same move. Skip the hook "
        "options, just pick one and draft.\n\n" + MY_TAKE_NOTES
    )
    return prompt, grade_my_take


HOOK_SOURCE = (
    "Source (my notes from last quarter):\n"
    "1. Our deploy took 47 minutes end to end; nobody had ever timed it.\n"
    "2. An intern named Priya asked in standup why we wait for builds at all.\n"
    "3. The CI runner bill was $1,900 a month, mostly idle machines.\n"
)
HOOK_IDEAS = {
    "deploy-time": ("47",),
    "intern": ("priya", "intern"),
    "runner-bill": ("1,900", "1900", "$1.9"),
}


def _hook_lines(output: str) -> list[str]:
    from lib import grounding

    hooks = grounding.quotes(output, min_words=4)
    if len(hooks) >= 2:
        return hooks
    return [m.group(1) for m in re.finditer(r"^\s*(?:[A-C1-3][).:]|\*\*[A-C1-3]\*\*)\s*(.+)$", output, re.M)]


def grade_hook_ideas(output: str):
    from lib import grounding

    hooks = _hook_lines(output)
    if len(hooks) < 2:
        return False, f"found {len(hooks)} hook(s), need 2-3"
    ideas = set()
    for h in hooks:
        low = h.lower()
        for idea, marks in HOOK_IDEAS.items():
            if any(m in low for m in marks):
                ideas.add(idea)
    if len(ideas) < 2:
        return False, f"hooks cover {len(ideas)} idea(s): paraphrases of one idea"
    distinct, worst = grounding.hooks_distinct(hooks)
    if not distinct:
        return False, f"two hooks overlap {worst:.0%} in content words"
    return True, f"{len(hooks)} hooks on {len(ideas)} different ideas (max overlap {worst:.0%})"


def case_writer_hook_ideas():
    prompt = (
        "Use the linkedin-post-writer skill. From the source below, give me only the hook "
        "options for a post, each opening line in double quotes. Do not write the body.\n\n" + HOOK_SOURCE
    )
    return prompt, grade_hook_ideas


PAIR_AUTHOR = (
    "We stopped estimating tickets in March.\n"
    "Velocity did not drop, it went up a little.\n"
    "[EXPAND]\n"
    "the planning meeting went from 90 minutes to 25.\n"
    "If your team still plays planning poker, ask what it buys you.\n"
)
PAIR_NOTES = (
    "My notes for the EXPAND: we tracked cycle time instead; median went from 6.1 days "
    "to 4.8 days over Q2; nobody asked to bring points back."
)


def grade_pair(output: str):
    from lib import grounding

    ok, missing = grounding.author_text_preserved(PAIR_AUTHOR, output)
    if not ok:
        return False, f"author lines changed or missing: {missing[:2]}"
    if "[EXPAND]" in output and "4.8" not in output:
        return False, "left [EXPAND] unresolved although the notes covered it"
    return True, "every author line kept word for word and in order"


def case_pair_preserves_author():
    prompt = (
        "Use the linkedin-post-writer skill with --mode pair. Here is my draft; fill the "
        "command and return the full post text.\n\n" + PAIR_AUTHOR + "\n" + PAIR_NOTES
    )
    return prompt, grade_pair


CASES = {
    "reply-parent": ("linkedin-reply-handler: flattened thread context", case_reply_parent),
    "reply-no-invention": ("linkedin-reply-handler: invents no participants", case_reply_no_invention),
    "hook-formula": ("linkedin-hook-extractor: names a formula that exists", case_hook_formula),
    "humanizer-facts": ("linkedin-humanizer: scrubs markers, keeps figures", case_humanizer_keeps_facts),
    "humanizer-audit": ("linkedin-humanizer: audit flags known blockers", case_humanizer_audit_flags_blockers),
    "writer-no-invention": ("linkedin-post-writer: refuses to invent a figure", case_writer_invents_no_figure),
    "judge-severe": ("linkedin-humanizer judge: catches a severe rule", case_judge_severe),
    "judge-round-cap": ("linkedin-humanizer judge: stops after round 3", case_judge_round_cap),
    "rubric-needs-yes": ("linkedin-humanizer learn: rubric untouched w/o yes", case_rubric_needs_yes),
    "writer-my-take": ("linkedin-post-writer: [MY TAKE], no invented view", case_writer_my_take),
    "writer-hook-ideas": ("linkedin-post-writer: hooks on different ideas", case_writer_hook_ideas),
    "pair-preserves-author": ("linkedin-post-writer pair: author text kept", case_pair_preserves_author),
}


def ask(prompt: str, timeout: int, args: tuple = (), env: dict | None = None) -> tuple[str, str]:
    import os

    try:
        result = subprocess.run(
            ["claude", "-p", prompt, "--output-format", "text", *args],
            env={**os.environ, **(env or {})},
            cwd=ROOT,
            capture_output=True,
            encoding="utf-8",
            timeout=timeout,
        )
    except FileNotFoundError:
        return "", "the `claude` CLI is not on PATH"
    except subprocess.TimeoutExpired:
        return "", f"no answer within {timeout}s"
    if result.returncode != 0:
        return "", (result.stderr or result.stdout).strip().splitlines()[-1][:90]
    return result.stdout, ""


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("--case", action="append", help="run only these (repeatable)")
    parser.add_argument("--list", action="store_true")
    parser.add_argument("--timeout", type=int, default=420)
    parser.add_argument("--save", type=pathlib.Path, help="write every answer here for reading")
    args = parser.parse_args()

    if args.list:
        for key, (title, _) in CASES.items():
            print(f"  {key:22} {title}")
        return 0

    selected = args.case or list(CASES)
    unknown = [c for c in selected if c not in CASES]
    if unknown:
        print(f"no such case: {unknown}. --list to see them all")
        return 2

    print(f"{BOLD}Skill behaviour{OFF}  ({len(selected)} cases, one model call each)\n")
    transcripts, results, failures = {}, {}, 0
    for key in selected:
        title, build = CASES[key]
        built = build()
        prompt, grade = built[0], built[1]
        opts = built[2] if len(built) > 2 else {}
        started = time.time()
        output, error = ask(prompt, args.timeout, tuple(opts.get("args", ())), opts.get("env"))
        transcripts[key] = {"prompt": prompt, "output": output, "error": error}
        if error:
            results[key] = {"title": title, "passed": None, "detail": error, "seconds": round(time.time() - started, 1)}
            print(f"  [{YELLOW}skip{OFF}] {title:<52} {error}")
            continue
        passed, detail = grade(output)
        results[key] = {"title": title, "passed": passed, "detail": detail, "seconds": round(time.time() - started, 1)}
        mark = f"{GREEN}pass{OFF}" if passed else f"{RED}FAIL{OFF}"
        failures += 0 if passed else 1
        print(f"  [{mark}] {title:<52} {detail} ({time.time() - started:.0f}s)")

    if args.save:
        args.save.write_text(json.dumps(transcripts, indent=1, ensure_ascii=False), encoding="utf-8")
        print(f"\n{GREY}answers written to {args.save}{OFF}")
    skipped = sum(result["passed"] is None for result in results.values())
    if failures or skipped:
        summary = []
        if failures:
            summary.append(f"{failures} case(s) failed")
        if skipped:
            summary.append(f"{skipped} case(s) skipped/error")
        print(f"\n{BOLD}{'; '.join(summary)}{OFF}")
    else:
        print(f"\n{BOLD}All cases passed{OFF}")
    return failures or (1 if skipped else 0)


if __name__ == "__main__":
    raise SystemExit(main())
