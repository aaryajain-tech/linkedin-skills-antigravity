"""Text I/O states its encoding, so the toolkit behaves the same on Windows.

Offline. No credentials, no network.
"""
from __future__ import annotations

import ast
import os
import pathlib
import subprocess
import sys
import unittest

ROOT = pathlib.Path(__file__).resolve().parent.parent
SKIP_DIRS = {"venv", "testing", "marketing", "node_modules"}
MODE_CHARS = set("rwxabt+")


def sources() -> list[pathlib.Path]:
    found = []
    for folder, dirs, files in os.walk(ROOT):
        dirs[:] = [d for d in dirs if not d.startswith(".") and d not in SKIP_DIRS]
        found += [pathlib.Path(folder, name) for name in files if name.endswith(".py")]
    return sorted(found)


def unencoded_text_io(tree: ast.AST):
    for node in ast.walk(tree):
        if not isinstance(node, ast.Call) or any(k.arg == "encoding" for k in node.keywords):
            continue
        func = node.func
        name = func.attr if isinstance(func, ast.Attribute) else getattr(func, "id", None)
        if name in ("read_text", "write_text"):
            yield node.lineno, name
        elif name == "open":
            builtin = isinstance(func, ast.Name)
            args = node.args[1:] if builtin else node.args
            mode = args[0] if args else next((k.value for k in node.keywords if k.arg == "mode"), None)
            if mode is None:
                if builtin:
                    yield node.lineno, "open"
            elif isinstance(mode, ast.Constant) and isinstance(mode.value, str) \
                    and set(mode.value) <= MODE_CHARS and "b" not in mode.value:
                yield node.lineno, "open"


def run_with_cp1252_pipes(args: list[str], **kwargs) -> subprocess.CompletedProcess:
    env = {**os.environ, "PYTHONIOENCODING": "cp1252"}
    return subprocess.run([sys.executable, *args], cwd=ROOT, env=env, capture_output=True, timeout=120, **kwargs)


class TextIOStatesItsEncoding(unittest.TestCase):
    def test_every_text_mode_file_call_names_an_encoding(self):
        offenders = [
            f"{path.relative_to(ROOT)}:{line} {call}()"
            for path in sources()
            for line, call in unencoded_text_io(ast.parse(path.read_text(encoding="utf-8")))
        ]
        self.assertEqual(offenders, [], 'pass encoding="utf-8": Windows would read these as cp1252')

    def test_importing_lib_lets_a_cp1252_pipe_print_draft_card(self):
        code = (
            "import lib; print(lib.render_approval_card("
            "kind='comment', preview_text='Fair point \\u2014 we saw the same'))"
        )
        run = run_with_cp1252_pipes(["-c", code])
        self.assertEqual(run.returncode, 0, run.stderr.decode("utf-8", "replace")[-300:])
        out = run.stdout.decode("utf-8")
        self.assertIn("Draft ready for review", out)
        self.assertIn("Fair point — we saw the same", out)


if __name__ == "__main__":
    unittest.main()
