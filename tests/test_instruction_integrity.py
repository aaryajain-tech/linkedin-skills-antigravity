"""Static integrity checks for skills, cross-references, formulas, and draft-only rules.

Offline. No credentials, no network, no optional third-party packages required.
"""
from __future__ import annotations

import json
import pathlib
import re
import unittest

ROOT = pathlib.Path(__file__).resolve().parent.parent
SKILLS = sorted(d for d in (ROOT / "skills").iterdir() if (d / "SKILL.md").is_file())
NAMES = {d.name for d in SKILLS}


def markdown(directory: pathlib.Path):
    return sorted(directory.rglob("*.md"))


def frontmatter(path: pathlib.Path) -> dict:
    text = path.read_text(encoding="utf-8")
    if not text.startswith("---"):
        return {}
    block = text.split("---", 2)[1]
    try:
        import yaml

        return yaml.safe_load(block) or {}
    except ImportError:
        out = {}
        for line in block.splitlines():
            if ":" in line and not line.startswith(" "):
                k, v = line.split(":", 1)
                out[k.strip()] = v.strip().strip('"').strip("'")
        return out


class CrossReferences(unittest.TestCase):
    def test_every_sibling_named_is_a_real_skill(self):
        dangling = {}
        for skill in SKILLS:
            for document in markdown(skill):
                for match in re.finditer(r"`(linkedin-[a-z][a-z-]*)`", document.read_text(encoding="utf-8")):
                    name = match.group(1)
                    if name not in NAMES and name != "linkedin-skills":
                        dangling.setdefault(name, set()).add(str(document.relative_to(ROOT)))
        self.assertEqual(
            dangling, {}, f"skills referenced that do not exist: { {k: sorted(v) for k, v in dangling.items()} }"
        )

    def test_files_sections_list_files_that_exist(self):
        missing = []
        for skill in SKILLS:
            text = (skill / "SKILL.md").read_text(encoding="utf-8")
            section = re.search(r"^## Files\n(.*?)(?=\n## |\Z)", text, re.S | re.M)
            if not section:
                continue
            for line in section.group(1).splitlines():
                entry = re.match(r"\s*-\s*`([^`]+)`", line)
                if entry and not entry.group(1).startswith(("http", "lib.")):
                    if not (skill / entry.group(1)).exists():
                        missing.append(f"{skill.name}: {entry.group(1)}")
        self.assertEqual(missing, [], "Files sections name things that are not there:\n  " + "\n  ".join(missing))


class HookFormulas(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.source = (ROOT / "references" / "hook-formulas.md").read_text(encoding="utf-8")
        cls.defined = {m.group(1) for m in re.finditer(r"^## (F\d+) ", cls.source, re.M)}

    def test_the_count_in_the_title_is_the_count_on_the_page(self):
        promised = re.search(r"^# (\d+) ", self.source, re.M)
        self.assertIsNotNone(promised)
        self.assertEqual(int(promised.group(1)), len(self.defined))

    def test_the_numbering_has_no_gaps(self):
        numbers = sorted(int(name[1:]) for name in self.defined)
        self.assertEqual(numbers, list(range(1, len(numbers) + 1)))

    def test_no_skill_cites_a_formula_that_does_not_exist(self):
        cited = set()
        for document in markdown(ROOT / "skills") + markdown(ROOT / "references"):
            if document.name == "hook-formulas.md":
                continue
            cited |= set(re.findall(r"\b(F\d{1,2})\b", document.read_text(encoding="utf-8")))
        self.assertEqual(sorted(cited - self.defined), [], "formulas cited but never defined")


class PlatformLimits(unittest.TestCase):
    def test_the_post_character_cap_matches(self):
        cap = 3000
        quoted = set()
        for document in markdown(ROOT / "skills") + [ROOT / "SKILL.md"]:
            text = document.read_text(encoding="utf-8")
            quoted |= {int(n.replace(",", "")) for n in re.findall(r"([\d,]{3,6})\s*(?:char|characters)\b", text)}
        over = sorted(n for n in quoted if n > cap)
        self.assertEqual(over, [], f"skills quote character counts above LinkedIn's {cap}: {over}")


class UserModelWiring(unittest.TestCase):
    SPINE = ("Moment", "Number", "Correction", "Opposition", "Ask")

    def consumers(self):
        related = (ROOT / "skills" / "linkedin-interviewer" / "SKILL.md").read_text(encoding="utf-8")
        related = related.split("## Related skills", 1)[1]
        return set(re.findall(r"`(linkedin-[a-z-]+)`", related))

    def test_the_interviewer_names_consumers_that_exist(self):
        unknown = sorted(self.consumers() - NAMES)
        self.assertEqual(unknown, [], f"interviewer points at skills that do not exist: {unknown}")

    def test_every_skill_the_interviewer_sends_material_to_reads_the_bank(self):
        deaf = []
        for name in sorted(self.consumers()):
            text = (ROOT / "skills" / name / "SKILL.md").read_text(encoding="utf-8")
            if "--mode profile" in text and "story-bank" not in text:
                continue
            if "story-bank.md" not in text:
                deaf.append(name)
        self.assertEqual(deaf, [], "named as bank consumers but never read it:\n  " + "\n  ".join(deaf))

    def test_the_spine_has_the_same_five_lines_on_both_sides(self):
        interviewer = (ROOT / "skills" / "linkedin-interviewer" / "SKILL.md").read_text(encoding="utf-8")
        writer = (ROOT / "skills" / "linkedin-post-writer" / "SKILL.md").read_text(encoding="utf-8")
        for line in self.SPINE:
            self.assertIn(f"**{line}**", interviewer)
            self.assertIn(line, writer)


class SkillConventions(unittest.TestCase):
    def test_every_description_is_within_the_hard_limit(self):
        too_long = []
        for skill in SKILLS:
            description = frontmatter(skill / "SKILL.md").get("description") or ""
            if len(description) > 510:
                too_long.append(f"{skill.name}: {len(description)} chars")
        self.assertEqual(too_long, [], "descriptions past 510-char limit:\n  " + "\n  ".join(too_long))

    def test_humanizer_description_makes_audit_discoverable(self):
        description = (frontmatter(ROOT / "skills" / "linkedin-humanizer" / "SKILL.md").get("description") or "").lower()
        self.assertIn("--mode audit", description)
        self.assertIn("audit", description)

    def test_no_description_uses_an_em_dash(self):
        offenders = [
            s.name for s in SKILLS if re.search(r"[—–]", frontmatter(s / "SKILL.md").get("description") or "")
        ]
        self.assertEqual(offenders, [], "em dashes are not allowed in description fields")

    def test_every_description_says_what_it_is_not_for(self):
        missing = [
            s.name
            for s in SKILLS
            if not re.search(r"\bnot\b", frontmatter(s / "SKILL.md").get("description") or "", re.I)
        ]
        self.assertEqual(missing, [], "descriptions missing 'Not for' boundary:\n  " + "\n  ".join(missing))

    def test_any_sibling_a_description_points_at_is_real(self):
        broken = []
        for skill in SKILLS:
            description = frontmatter(skill / "SKILL.md").get("description") or ""
            for named in re.findall(r"\(use (linkedin-[a-z-]+)", description):
                if named not in NAMES:
                    broken.append(f"{skill.name} -> {named}")
        self.assertEqual(broken, [], "sentinels pointing at missing skills:\n  " + "\n  ".join(broken))

    def test_skill_local_hard_rules_defer_to_the_global_voice_rules(self):
        missing = []
        for skill in SKILLS:
            text = (skill / "SKILL.md").read_text(encoding="utf-8")
            if "## Hard rules" in text and "Global voice rules" not in text:
                missing.append(skill.name)
        self.assertEqual(missing, [], "Hard rules missing Global voice rules link:\n  " + "\n  ".join(missing))

    def test_antigravity_skills_json_registers_skills(self):
        cfg = json.loads((ROOT / ".agents" / "skills.json").read_text(encoding="utf-8"))
        paths = [e.get("path") for e in cfg.get("entries", []) if isinstance(e, dict)]
        self.assertIn("skills", paths)


class DraftOnlyAndLocalBoundaries(unittest.TestCase):
    FORBIDDEN_TOKENS = (
        "APIFY_TOKEN",
        "PUBLORA_API_KEY",
        "LINKEDIN_PLATFORM_ID",
        "PIXFARO_TOKEN",
        "GPTZERO_API_KEY",
        "ORIGINALITY_API_KEY",
        "ZEROGPT_API_KEY",
        "SAPLING_API_KEY",
        "COPYLEAKS_API_KEY",
        "apify_client",
        "publora_client",
        "pixfaro_client",
    )

    def test_no_runtime_or_skill_file_references_removed_integrations(self):
        files = [
            *markdown(ROOT / "skills"),
            *markdown(ROOT / "references"),
            *(ROOT / "lib").rglob("*.py"),
            *(ROOT / "scripts").rglob("*.py"),
        ]
        hits = []
        for path in files:
            text = path.read_text(encoding="utf-8")
            for tok in self.FORBIDDEN_TOKENS:
                if tok in text:
                    hits.append(f"{path.relative_to(ROOT)}: {tok}")
        self.assertEqual(hits, [], "Removed external integrations still referenced:\n  " + "\n  ".join(hits))


class PersonalTemplates(unittest.TestCase):
    TEMPLATES = ("references/voice-profile.md", "references/story-bank.md")
    BLANK = re.compile(r"^\s*[-*]?\s*filled:\s*no\b", re.M | re.I)

    def test_the_shipped_templates_are_blank(self):
        for name in self.TEMPLATES:
            text = (ROOT / name).read_text(encoding="utf-8")
            self.assertRegex(text, self.BLANK, f"{name} is tracked with content in it")


if __name__ == "__main__":
    unittest.main()
