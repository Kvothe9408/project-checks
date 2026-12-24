"""Tests for the project rules hygiene check (checks/agents_hygiene.py)."""

from __future__ import annotations

import contextlib
import io
import os
import sys
import tempfile
import unittest
from pathlib import Path

HUB = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(HUB / "checks"))

import agents_hygiene


class AgentsHygieneRules(unittest.TestCase):
    def test_clean_agents_file_passes(self) -> None:
        text = (
            "# Project rules: Sample\n\n"
            "Ordinary work uses the Everyday band; economic math uses Top.\n"
            "Google Antigravity coordinates Claude Code and Codex.\n"
        )
        self.assertEqual(
            agents_hygiene.check_agents_file("AGENTS.md", text.encode("utf-8")),
            [],
        )

    def test_oversized_agents_file_is_blocked(self) -> None:
        raw = b"# Project rules\n" + (b"a" * 8_050)
        found = agents_hygiene.check_agents_file("AGENTS.md", raw)
        self.assertEqual(len(found), 1)
        self.assertIn("limit: 8,000 bytes", found[0].what)
        self.assertIn("Trim duplicated", found[0].fix)

    def test_exact_budget_boundary_passes(self) -> None:
        raw = b"x" * agents_hygiene.MAX_BYTES
        self.assertEqual(agents_hygiene.check_agents_file("AGENTS.md", raw), [])

    def test_concrete_model_names_are_blocked(self) -> None:
        samples = (
            "Run gemini-4-neon for core work.",
            "Do not use Gemini Carbon here.",
            "Switch to Opus 5.5 here.",
            "Avoid claude-fable-5-2 in prose.",
            "Call GPT-6.2 Astra on routine tasks.",
            "Use orchestrator-neon by default.",
        )
        for sample in samples:
            with self.subTest(sample=sample):
                found = agents_hygiene.check_agents_file(
                    "AGENTS.md", sample.encode("utf-8")
                )
                self.assertEqual(len(found), 1)
                self.assertIn("concrete AI model", found[0].what)

    def test_multiple_models_on_one_line_are_all_reported(self) -> None:
        found = agents_hygiene.check_agents_file(
            "AGENTS.md", b"Switch from Opus 5.5 to claude-fable-5-2.\n"
        )
        self.assertEqual(len(found), 2)

    def test_urls_with_model_strings_are_allowed(self) -> None:
        text = "Reference: https://example.invalid/posts/claude-opus-5-5-notes\n"
        self.assertEqual(
            agents_hygiene.check_agents_file("AGENTS.md", text.encode("utf-8")),
            [],
        )

    def test_ordinary_english_literary_words_are_allowed(self) -> None:
        text = (
            "This writing helper critiques a sonnet, a haiku, an Aesop fable, "
            "or a magnum opus without naming any AI model.\n"
        )
        self.assertEqual(
            agents_hygiene.check_agents_file("AGENTS.md", text.encode("utf-8")),
            [],
        )

    def test_hub_pointer_validation_when_hub_root_present(self) -> None:
        with tempfile.TemporaryDirectory() as folder:
            hub = Path(folder)
            (hub / "House Rules.md").write_text("# House Rules\n", encoding="utf-8")
            (hub / ".gitignore").write_text(
                "/reports/\n/Generated snapshot.md\n", encoding="utf-8"
            )
            (hub / "patterns").mkdir()
            (hub / "patterns" / "Valid.md").write_text("# Valid\n", encoding="utf-8")

            text = (
                "Good: `../_hub/House Rules.md` and `../_hub/patterns/Valid.md`\n"
                "Skipped placeholder: `../_hub/skills/<name>/SKILL.md`\n"
                "Skipped runtime: `_hub/reports/latest.md` and `_hub/Generated snapshot.md`\n"
                "Broken: `../_hub/patterns/Missing.md`\n"
            )
            found = agents_hygiene.check_agents_file(
                "AGENTS.md", text.encode("utf-8"), hub_root=hub
            )
            self.assertEqual(len(found), 1)
            self.assertIn("patterns/Missing.md", found[0].what)
            # Without hub_root (e.g. isolated single-repo CI), pointer check is skipped.
            self.assertEqual(
                agents_hygiene.check_agents_file(
                    "AGENTS.md", text.encode("utf-8"), hub_root=None
                ),
                [],
            )

    def test_find_hub_root_detects_hub_and_sibling_project(self) -> None:
        with tempfile.TemporaryDirectory() as folder:
            workspace = Path(folder)
            hub = workspace / "_hub"
            project = workspace / "demo-project"
            isolated = workspace / "standalone" / "repo"
            hub.mkdir(parents=True)
            project.mkdir(parents=True)
            isolated.mkdir(parents=True)
            (hub / "House Rules.md").write_text("# House Rules\n", encoding="utf-8")
            (hub / "Note Formats.md").write_text("# Note Formats\n", encoding="utf-8")

            self.assertEqual(agents_hygiene.find_hub_root(hub), hub.resolve())
            self.assertEqual(agents_hygiene.find_hub_root(project), hub.resolve())
            self.assertIsNone(agents_hygiene.find_hub_root(isolated))

    def test_main_checks_only_agents_md_and_reports_cleanly(self) -> None:
        with tempfile.TemporaryDirectory() as folder:
            root = Path(folder)
            good = root / "README.md"
            good.write_text("Mentions opus 5.5 in docs.\n", encoding="utf-8")
            bad = root / "AGENTS.md"
            bad.write_text("Use gpt-6.2 here.\n", encoding="utf-8")
            previous = os.getcwd()
            os.chdir(root)
            try:
                with contextlib.redirect_stdout(io.StringIO()) as out:
                    rc = agents_hygiene.main([str(good), str(bad)])
            finally:
                os.chdir(previous)
            self.assertEqual(rc, 1)
            self.assertIn("AGENTS.md", out.getvalue())
            self.assertNotIn("README.md", out.getvalue())

    def test_hub_agents_and_template_pass_when_present(self) -> None:
        if not (HUB / "House Rules.md").is_file():
            self.skipTest("Running in published public copy without Hub notes")
        for rel in ("AGENTS.md", "template/AGENTS.md"):
            path = HUB / rel
            with self.subTest(file=rel):
                self.assertEqual(
                    agents_hygiene.check_agents_file(
                        rel, path.read_bytes(), hub_root=HUB
                    ),
                    [],
                )


if __name__ == "__main__":
    unittest.main()
