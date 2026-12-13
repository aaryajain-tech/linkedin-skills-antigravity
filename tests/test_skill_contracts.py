"""Every `lib.*` call a SKILL.md or reference doc mentions must resolve in `lib`.

Offline. No credentials, no network.
"""
from __future__ import annotations

import inspect
import pathlib
import re
import unittest

ROOT = pathlib.Path(__file__).resolve().parent.parent

CALL = re.compile(r"\blib\.(?:([a-z_]+)\.)?([a-z_]+)\s*\(([^()]*(?:\([^()]*\)[^()]*)*)\)")
KEYWORD = re.compile(r"(?:^|,)\s*([a-z_][a-z0-9_]*)\s*=")


def documents() -> list[pathlib.Path]:
    docs = sorted(ROOT.joinpath("skills").rglob("*.md"))
    root_skill = ROOT / "SKILL.md"
    if root_skill.is_file():
        docs.append(root_skill)
    return docs


def documented_calls():
    for document in documents():
        for match in CALL.finditer(document.read_text(encoding="utf-8")):
            yield document, match.group(1), match.group(2), KEYWORD.findall(match.group(3))


class SkillContracts(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        import lib

        cls.lib = lib
        cls.calls = list(documented_calls())

    def resolve(self, submod, name):
        target = getattr(self.lib, submod, None) if submod else self.lib
        if target is None:
            return None
        return getattr(target, name, None)

    def test_documentation_calls_local_helpers(self):
        self.assertGreaterEqual(len(self.calls), 5)

    def test_every_documented_function_exists(self):
        missing = sorted({
            f"{document.relative_to(ROOT)}: lib.{f'{submod}.' if submod else ''}{name}()"
            for document, submod, name, _ in self.calls
            if not callable(self.resolve(submod, name))
        })
        self.assertEqual(missing, [], "documents call missing helpers:\n  " + "\n  ".join(missing))

    def test_every_documented_keyword_is_accepted(self):
        problems = []
        for document, submod, name, keywords in self.calls:
            function = self.resolve(submod, name)
            if not callable(function):
                continue
            try:
                signature = inspect.signature(function)
            except (TypeError, ValueError):
                continue
            if any(p.kind is p.VAR_KEYWORD for p in signature.parameters.values()):
                continue
            accepted = set(signature.parameters) - {"self"}
            for keyword in keywords:
                if keyword not in accepted:
                    problems.append(
                        f"{document.relative_to(ROOT)}: lib.{f'{submod}.' if submod else ''}{name}({keyword}=...) "
                        f"is not accepted; it takes {sorted(accepted)}"
                    )
        self.assertEqual(problems, [], "documents pass unknown kwargs:\n  " + "\n  ".join(problems))


if __name__ == "__main__":
    unittest.main()
