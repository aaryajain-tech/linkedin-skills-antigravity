#!/usr/bin/env python3
"""Offline self-test for the self-contained LinkedIn AI Content & Marketing Toolkit.

    python3 scripts/selftest.py

Checks:
  install    Python 3.10+, stdlib lib imports, 10 skills present, Antigravity .agents/skills.json
  tests      offline unit test suite and reference/frontmatter/secret checks
"""
from __future__ import annotations

import json
import os
import pathlib
import subprocess
import sys
import time

ROOT = pathlib.Path(__file__).resolve().parent.parent

GREEN, RED, YELLOW, GREY, BOLD, OFF = "\033[32m", "\033[31m", "\033[33m", "\033[90m", "\033[1m", "\033[0m"
if not sys.stdout.isatty() or os.getenv("NO_COLOR"):
    GREEN = RED = YELLOW = GREY = BOLD = OFF = ""

PASS, FAIL, WARN = f"{GREEN}pass{OFF}", f"{RED}FAIL{OFF}", f"{YELLOW}warn{OFF}"


def utf8_pipes() -> dict:
    return {
        "encoding": "utf-8",
        "errors": "replace",
        "env": {**os.environ, "PYTHONIOENCODING": "utf-8"},
    }


class Phase:
    def __init__(self, title: str):
        self.title = title
        self.rows: list[tuple[str, str, str]] = []
        print(f"\n{BOLD}{title}{OFF}")

    def add(self, mark: str, name: str, detail: str = "") -> None:
        self.rows.append((mark, name, detail))
        print(f"  [{mark}] {name:<34} {detail}")

    @property
    def failed(self) -> bool:
        return any(mark == FAIL for mark, _, _ in self.rows)


def phase_install(root: pathlib.Path) -> Phase:
    phase = Phase("Install & Structure")

    major, minor = sys.version_info[:2]
    ok = (major, minor) >= (3, 10)
    phase.add(PASS if ok else FAIL, "python", f"{major}.{minor} ({'3.10+ needed' if not ok else 'fine'})")

    try:
        result = subprocess.run(
            [
                sys.executable,
                "-c",
                "import lib; [getattr(lib, n) for n in "
                "('render_approval_card','grounding','judge','memory','voice_stats')]; print('ok')",
            ],
            cwd=root,
            capture_output=True,
            timeout=120,
            **utf8_pipes(),
        )
        phase.add(
            PASS if result.returncode == 0 else FAIL,
            "lib imports (stdlib only)",
            "local helpers resolve" if result.returncode == 0 else result.stderr.strip().splitlines()[-1][:80],
        )
    except Exception as exc:
        phase.add(FAIL, "lib imports (stdlib only)", f"{type(exc).__name__}: {exc}")

    skills = [d for d in (root / "skills").iterdir() if (d / "SKILL.md").is_file()] if (root / "skills").is_dir() else []
    phase.add(
        PASS if len(skills) == 10 else FAIL,
        "skills present",
        f"{len(skills)} loadable (expected 10)",
    )

    agy_skills = root / ".agents" / "skills.json"
    if agy_skills.is_file():
        try:
            data = json.loads(agy_skills.read_text(encoding="utf-8"))
            paths = [e.get("path") for e in data.get("entries", []) if isinstance(e, dict)]
            ok_agy = "skills" in paths
            phase.add(
                PASS if ok_agy else FAIL,
                "Antigravity skills.json",
                "points to skills/" if ok_agy else f"unexpected entries: {paths}",
            )
        except Exception as exc:
            phase.add(FAIL, "Antigravity skills.json", str(exc))
    else:
        phase.add(FAIL, "Antigravity skills.json", "missing .agents/skills.json")

    return phase


def phase_tests(root: pathlib.Path) -> Phase:
    phase = Phase("Tests & Static Checks")
    if not (root / "tests").is_dir():
        phase.add(WARN, "suite", "no tests/ directory")
        return phase

    started = time.time()
    result = subprocess.run(
        [sys.executable, "-m", "unittest", "discover", "-s", "tests", "-q"],
        cwd=root,
        capture_output=True,
        timeout=900,
        **utf8_pipes(),
    )
    tail = (result.stderr or result.stdout).strip().splitlines()
    count = next((line for line in tail if line.startswith("Ran ")), "ran")
    phase.add(PASS if result.returncode == 0 else FAIL, "offline unit suite", f"{count} in {time.time() - started:.1f}s")
    if result.returncode != 0:
        for line in tail:
            if line.startswith(("FAIL:", "ERROR:")):
                phase.add(FAIL, "  " + line.split(":", 1)[0].lower(), line.split(":", 1)[1].strip()[:70])

    for script, label in (
        ("check_frontmatter.py", "skill frontmatter"),
        ("check_markdown_references.py", "markdown references"),
        ("check_no_secrets.py", "no tracked credentials"),
    ):
        path = root / "scripts" / script
        if not path.is_file():
            continue
        run = subprocess.run([sys.executable, str(path)], cwd=root, capture_output=True, timeout=300, **utf8_pipes())
        mark = PASS if run.returncode == 0 else (WARN if run.returncode == 2 else FAIL)
        note = "" if run.returncode == 0 else (run.stdout or run.stderr).strip().splitlines()[0][:66]
        phase.add(mark, label, note or "clean")

    return phase


def main() -> int:
    root = pathlib.Path.cwd() if (pathlib.Path.cwd() / "lib").is_dir() else ROOT
    phases = [phase_install(root), phase_tests(root)]
    failed = [p.title for p in phases if p.failed]
    print(f"\n{BOLD}{'FAILED: ' + ', '.join(failed) if failed else 'All phases clean (100% local, draft-only)'}{OFF}")
    return len(failed)


if __name__ == "__main__":
    raise SystemExit(main())
