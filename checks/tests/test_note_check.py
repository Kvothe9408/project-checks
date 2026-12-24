"""Tests for the note check (checks/note_check.py)."""

from __future__ import annotations

import contextlib
import io
import os
import re
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path
from unittest import mock

HUB = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(HUB / "checks"))

import note_check

GOOD_STATUS = """\
type: project-status
project: Test Project
phase: Planning
next_step: Write the overview
waiting_on: owner
last_session: 2026-11-23
last_tool: Claude Code"""


def note(properties: str, body: str = "\n# Title\n") -> str:
    return f"---\n{properties}\n---\n{body}"


def problems(text: str) -> list[note_check.Problem]:
    return note_check.check_note("note.md", text)


class NoteRules(unittest.TestCase):
    def test_good_status_note_passes(self):
        self.assertEqual(problems(note(GOOD_STATUS)), [])

    def test_good_session_decision_and_tool_notes_pass(self):
        for properties in (
            "type: session\nproject: X\ndate: 2026-11-23\ntool: Codex\nsummary: Did a thing",
            "type: decision\nstatus: settled\ndate: 2026-11-23",
            "type: tool\nused_by: all projects",
        ):
            with self.subTest(properties=properties):
                self.assertEqual(problems(note(properties)), [])

    def test_missing_property_says_how_to_add_it(self):
        found = problems(note(GOOD_STATUS.replace("last_session: 2026-11-23\n", "")))
        self.assertEqual(len(found), 1)
        self.assertIn("'last_session' is missing", found[0].what)
        self.assertIn("last_session: YYYY-MM-DD", found[0].fix)

    def test_missing_choice_property_lists_the_options(self):
        found = problems(note("type: decision\ndate: 2026-11-23"))
        self.assertEqual(len(found), 1)
        self.assertIn("settled, provisional, open or replaced", found[0].fix)

    def test_empty_property(self):
        found = problems(
            note(GOOD_STATUS.replace("next_step: Write the overview", "next_step:"))
        )
        self.assertEqual([p.what for p in found], ["'next_step' is empty."])

    def test_value_not_in_the_list(self):
        found = problems(
            note(GOOD_STATUS.replace("phase: Planning", "phase: In progress"))
        )
        self.assertEqual(len(found), 1)
        self.assertIn("isn't one of the allowed values", found[0].what)
        self.assertIn(
            "Planning, Building, Testing, Live, Paused or Retired", found[0].fix
        )

    def test_retired_phase_and_antigravity_tool_pass(self):
        retired = (
            GOOD_STATUS.replace("phase: Planning", "phase: Retired")
            .replace("waiting_on: owner", "waiting_on: Antigravity")
            .replace("last_tool: Claude Code", "last_tool: Google Antigravity")
        )
        self.assertEqual(problems(note(retired)), [])

    def test_wrong_capitals_get_the_exact_spelling(self):
        found = problems(
            note(GOOD_STATUS.replace("waiting_on: owner", "waiting_on: Owner"))
        )
        self.assertEqual(found[0].fix, "Write it exactly as 'owner'.")

    def test_dates_must_be_real_and_written_yyyy_mm_dd(self):
        for bad in ("23 Nov 2026", "2026-2-3", "2026-02-30"):
            with self.subTest(date=bad):
                found = problems(note(f"type: decision\nstatus: settled\ndate: {bad}"))
                self.assertEqual(len(found), 1)
                self.assertIn("YYYY-MM-DD", found[0].what)

    def test_template_placeholders_pass(self):
        text = note(
            GOOD_STATUS.replace("Test Project", '"{{PROJECT_NAME}}"').replace(
                "2026-11-23", '"{{DATE}}"'
            )
        )
        self.assertEqual(problems(text), [])

    def test_list_values(self):
        self.assertEqual(
            problems(note("type: tool\nused_by:\n  - Test Project\n  - Hub")), []
        )
        self.assertEqual(problems(note("type: tool\nused_by: [Test Project, Hub]")), [])
        found = problems(note("type: decision\nstatus:\n  - settled\ndate: 2026-11-23"))
        self.assertIn("should be a single value", found[0].what)

    def test_quotes_and_comments(self):
        properties = (
            "type: decision   # a comment\n"
            "status: 'settled'\n"
            'date: "2026-11-23"  # another comment'
        )
        self.assertEqual(problems(note(properties)), [])

    def test_notes_without_a_type_are_ignored(self):
        self.assertEqual(problems("# Just a note\n\nNo properties here.\n"), [])
        self.assertEqual(problems(note("tags: [x]")), [])

    def test_kinds_not_in_note_formats_are_ignored(self):
        self.assertEqual(
            problems(note("type: pattern\nstatus: candidate for shared code")), []
        )

    def test_likely_slips_in_the_type_are_reported(self):
        for slip, meant in (
            ("decison", "decision"),
            ("status", "project-status"),
            ("tools", "tool"),
        ):
            with self.subTest(slip=slip):
                found = problems(note(f"type: {slip}"))
                self.assertEqual(len(found), 1)
                self.assertIn(f"change it to '{meant}'", found[0].fix)

    def test_broken_properties_blocks(self):
        cases = {
            "---\ntype: tool\nused_by: all\n# no closing line\n": "never ends",
            note("type: tool\nused_by all projects"): "isn't in the form 'name: value'",
            note("type: tool\nused_by: x\nused_by: y"): "appears twice",
            note("type: tool\nused_by: 'unclosed"): "never closes",
            note("- stray\ntype: tool"): "doesn't belong to a property",
        }
        for text, expected in cases.items():
            with self.subTest(expected=expected):
                found = problems(text)
                self.assertEqual(len(found), 1)
                self.assertIn(expected, found[0].what)

    def test_every_problem_says_how_to_fix_it(self):
        text = note("type: project-status\nphase: Soon\nlast_session: yesterday")
        for problem in problems(text):
            self.assertTrue(problem.fix, problem)


class RealNotes(unittest.TestCase):
    def test_every_note_in_the_hub_passes_including_the_template(self):
        notes = [p for p in HUB.rglob("*.md") if ".git" not in p.parts]
        self.assertIn(HUB / "template" / "docs" / "Status.md", notes)
        for path in notes:
            with self.subTest(note=str(path.relative_to(HUB))):
                self.assertEqual(note_check.check_note(str(path), path.read_text()), [])

    def test_the_examples_in_note_formats_pass(self):
        for kind, properties in documented_kinds().items():
            lines = [f"type: {kind}"] + [
                f"{key}: {value}" for key, (value, _) in properties.items()
            ]
            with self.subTest(kind=kind):
                self.assertEqual(problems(note("\n".join(lines))), [])


def documented_kinds() -> dict[str, dict[str, tuple[str, str]]]:
    """The example properties blocks in Note Formats.md: {type: {name: (value, comment)}}."""
    text = (HUB / "Note Formats.md").read_text()
    kinds = {}
    for block in re.findall(r"```\n(.*?)```", text, re.DOTALL):
        lines = block.splitlines()
        if not lines or lines[0] != "---":
            continue
        properties = {}
        for line in lines[1 : lines.index("---", 1)]:
            name, _, rest = line.partition(":")
            value, _, comment = rest.partition("#")
            properties[name.strip()] = (value.strip(), comment.strip())
        kinds[properties.pop("type")[0]] = properties
    return kinds


class InStepWithNoteFormats(unittest.TestCase):
    def test_same_kinds_and_properties(self):
        documented = documented_kinds()
        self.assertEqual(set(documented), set(note_check.NOTE_KINDS))
        for kind, rules in note_check.NOTE_KINDS.items():
            with self.subTest(kind=kind):
                self.assertEqual(set(documented[kind]), set(rules.required))

    def test_same_allowed_values(self):
        documented = documented_kinds()
        for kind, rules in note_check.NOTE_KINDS.items():
            for key, options in rules.choices.items():
                comment = documented[kind][key][1]
                listed = tuple(
                    part.strip() for part in comment.replace(" or ", ", ").split(",")
                )
                with self.subTest(kind=kind, key=key):
                    self.assertEqual(listed, options)


class SoftwareNames(unittest.TestCase):
    def test_pyproject(self):
        text = """
[project]
dependencies = ["pandas>=2.0", "Requests[socks]==2.32"]
[project.optional-dependencies]
charts = ["matplotlib"]
[dependency-groups]
dev = ["pytest>=9", {include-group = "charts"}]
[tool.uv]
dev-dependencies = ["ruff"]
"""
        self.assertEqual(
            note_check.software_names("pyproject.toml", text),
            {"pandas", "requests", "matplotlib", "pytest", "ruff"},
        )

    def test_requirements_and_package_json(self):
        self.assertEqual(
            note_check.software_names(
                "requirements-dev.txt",
                "# tools\npandas==2.2  # data\n-r base.txt\nNumPy\n",
            ),
            {"pandas", "numpy"},
        )
        self.assertEqual(
            note_check.software_names(
                "web/package.json",
                '{"dependencies": {"React": "1"}, "devDependencies": {"vite": "2"}}',
            ),
            {"react", "vite"},
        )

    def test_unreadable_and_missing_files(self):
        self.assertIsNone(note_check.software_names("pyproject.toml", "[project"))
        self.assertEqual(note_check.software_names("pyproject.toml", None), set())


class ThrowawayRepository(unittest.TestCase):
    """Base for tests that make commits in a throwaway Git repository,
    isolated from your own Git settings."""

    def setUp(self):
        self.folder = tempfile.TemporaryDirectory()
        self.addCleanup(self.folder.cleanup)
        clean = {
            k: v
            for k, v in os.environ.items()
            if not k.startswith(("GIT_", "PRE_COMMIT_"))
        }
        clean.update(
            GIT_CONFIG_GLOBAL=os.devnull,
            GIT_CONFIG_NOSYSTEM="1",
            GIT_AUTHOR_NAME="Test",
            GIT_AUTHOR_EMAIL="test@example.invalid",
            GIT_COMMITTER_NAME="Test",
            GIT_COMMITTER_EMAIL="test@example.invalid",
        )
        environment = mock.patch.dict(os.environ, clean, clear=True)
        environment.start()
        self.addCleanup(environment.stop)
        previous = os.getcwd()
        os.chdir(self.folder.name)
        self.addCleanup(os.chdir, previous)
        self.git("init", "-q", "-b", "main")

    def git(self, *args):
        return subprocess.run(
            ["git", *args], check=True, capture_output=True, text=True
        ).stdout

    def write(self, name, text):
        Path(name).parent.mkdir(parents=True, exist_ok=True)
        Path(name).write_text(text)


class ToolingListRule(ThrowawayRepository):
    def setUp(self):
        super().setUp()
        self.write("docs/Tooling.md", "| Tool | What it does |\n")
        self.write(
            "pyproject.toml", '[project]\nname = "x"\ndependencies = ["pandas>=2.0"]\n'
        )
        self.git("add", "-A")
        self.git("commit", "-q", "-m", "start")

    def staged_problems(self):
        return note_check.check_tooling_list(note_check.current_change())

    def test_new_tool_without_a_tooling_edit_is_blocked(self):
        self.write(
            "pyproject.toml",
            '[project]\nname = "x"\ndependencies = ["pandas>=2.0", "numpy"]\n',
        )
        self.git("add", "pyproject.toml")
        found = self.staged_problems()
        self.assertEqual(len(found), 1)
        self.assertIn("adds numpy", found[0].what)
        self.assertIn("docs/Tooling.md", found[0].fix)

    def test_new_tool_with_a_tooling_edit_passes(self):
        self.write(
            "pyproject.toml",
            '[project]\nname = "x"\ndependencies = ["pandas>=2.0", "numpy"]\n',
        )
        self.write(
            "docs/Tooling.md", "| Tool | What it does |\n| [[numpy]] | Maths |\n"
        )
        self.git("add", "-A")
        self.assertEqual(self.staged_problems(), [])

    def test_version_changes_and_settings_dont_count(self):
        self.write(
            "pyproject.toml",
            '[project]\nname = "x"\ndependencies = ["pandas>=2.2"]\n[tool.ruff]\nline-length = 100\n',
        )
        self.git("add", "-A")
        self.assertEqual(self.staged_problems(), [])

    def test_removing_a_tool_counts(self):
        self.write("pyproject.toml", '[project]\nname = "x"\ndependencies = []\n')
        self.git("add", "-A")
        self.assertIn("removes pandas", self.staged_problems()[0].what)

    def test_pull_request_range_on_github(self):
        self.git("switch", "-q", "-c", "feature")
        self.write("requirements.txt", "requests\n")
        self.git("add", "-A")
        self.git("commit", "-q", "-m", "add requests")
        with mock.patch.dict(
            os.environ, PRE_COMMIT_FROM_REF="main", PRE_COMMIT_TO_REF="feature"
        ):
            found = note_check.check_tooling_list(note_check.current_change())
        self.assertEqual([p.file for p in found], ["requirements.txt"])

    def test_first_commit_of_a_new_project(self):
        self.git("update-ref", "-d", "HEAD")  # pretend nothing has been committed yet
        self.assertEqual(self.staged_problems(), [])  # Tooling.md is part of it


OLD_STYLE = "docs/sessions/2026-11-20 First steps.md"  # named before times were added


def session(day: str = "2026-11-24", summary: str = "Did a thing") -> str:
    return note(
        f"type: session\nproject: X\ndate: {day}\ntool: Claude Code\nsummary: {summary}"
    )


class SessionNoteNames(ThrowawayRepository):
    def setUp(self):
        super().setUp()
        self.write(OLD_STYLE, session("2026-11-20"))
        self.git("add", "-A")
        self.git("commit", "-q", "-m", "start")
        clock = mock.patch.object(note_check, "time_now", return_value="1430")
        self.clock = clock.start()  # the Mac's clock says 14:30
        self.addCleanup(clock.stop)

    def add_session(self, name, text=None):
        self.write(f"docs/sessions/{name}", text or session())
        self.git("add", "-A")

    def staged_problems(self):
        return note_check.check_session_names(note_check.current_change())

    def test_new_note_with_date_and_time_passes(self):
        for name in (
            "2026-11-24 1430 Model tiers.md",
            "2026-11-24 0000 Just after midnight.md",
            "2026-11-24 2359 Just before midnight.md",
        ):
            with self.subTest(name=name):
                self.add_session(name)
                self.assertEqual(self.staged_problems(), [])

    def test_on_the_mac_a_note_without_a_time_gets_a_name_with_the_time_now(self):
        self.add_session("2026-11-24 Model tiers.md")
        found = self.staged_problems()
        self.assertEqual(len(found), 1)
        self.assertEqual(found[0].file, "docs/sessions/2026-11-24 Model tiers.md")
        self.assertIn("no time", found[0].what)
        self.assertIn("YYYY-MM-DD HHMM Short title.md", found[0].what)
        self.assertEqual(
            found[0].fix,
            "Rename it to '2026-11-24 1430 Model tiers.md' "
            "(the time is when the note is written, 24-hour clock).",
        )

    def test_on_github_a_note_without_a_time_gets_hhmm_not_the_servers_time(self):
        self.git("switch", "-q", "-c", "feature")
        self.add_session("2026-11-24 Model tiers.md")
        self.add_session("Evening.md", session("yesterday"))  # no usable date either
        self.git("commit", "-q", "-m", "two sessions")
        with mock.patch.dict(
            os.environ, PRE_COMMIT_FROM_REF="main", PRE_COMMIT_TO_REF="feature"
        ):
            found = note_check.check_session_names(note_check.current_change())
        fixes = {Path(p.file).name: p.fix for p in found}
        self.assertEqual(
            fixes,
            {
                "2026-11-24 Model tiers.md": "Rename it to '2026-11-24 HHMM Model "
                "tiers.md', with HHMM the time the note was written (24-hour clock).",
                "Evening.md": "Rename it to 'YYYY-MM-DD HHMM Evening.md', "
                "with HHMM the time the note was written (24-hour clock).",
            },
        )
        self.clock.assert_not_called()

    def test_times_must_be_real(self):
        for bad in ("2460", "2400", "0960"):
            with self.subTest(time=bad):
                self.git("reset", "-q", "--hard")
                self.git("clean", "-fdq")
                self.add_session(f"2026-11-24 {bad} Model tiers.md")
                found = self.staged_problems()
                self.assertEqual(len(found), 1)
                self.assertIn(f"{bad}, isn't a real time", found[0].what)
                self.assertIn("'2026-11-24 1430 Model tiers.md'", found[0].fix)

    def test_date_in_the_name_must_be_the_date_property(self):
        self.add_session("2026-11-23 1430 Model tiers.md", session("2026-11-24"))
        found = self.staged_problems()
        self.assertEqual(len(found), 1)
        self.assertIn(
            "(2026-11-23) isn't the note's 'date' property (2026-11-24)", found[0].what
        )
        self.assertIn("Rename it to '2026-11-24 1430 Model tiers.md'", found[0].fix)
        self.assertIn("or change its 'date' property", found[0].fix)

    def test_other_shapes_of_name(self):
        cases = {
            "2026-02-30 1430 Model tiers.md": "isn't a real date",
            "Model tiers.md": "doesn't start with a date",
            "2026-11-24 1430.md": "no title",
            "2026-11-24_1430_Model tiers.md": "aren't separated by spaces",
        }
        for name, expected in cases.items():
            with self.subTest(name=name):
                self.git("reset", "-q", "--hard")
                self.git("clean", "-fdq")
                self.add_session(name)
                found = self.staged_problems()
                self.assertEqual(len(found), 1)
                self.assertIn(expected, found[0].what)
                self.assertTrue(
                    found[0].fix.startswith("Rename it to '2026-11-24 1430 ")
                )

    def test_edited_old_style_note_passes(self):
        self.write(OLD_STYLE, session("2026-11-20", summary="Did a thing, then more"))
        self.git("add", "-A")
        self.assertEqual(self.staged_problems(), [])

    def test_existing_file_that_becomes_a_session_note_is_checked(self):
        draft = "docs/sessions/2026-11-24 Draft.md"
        for before in (
            "# Draft\n\nNo properties yet.\n",  # a plain draft
            note("tags: [draft]"),  # properties, but no type
            note("type: pattern\nstatus: open"),  # another kind of note
            note("type: tool\nused_by all projects"),  # properties that can't be read
        ):
            with self.subTest(before=before):
                self.write(draft, before)
                self.git("add", "-A")
                self.git("commit", "-q", "-m", "a draft")
                self.write(draft, session())  # now it's a session note
                self.git("add", "-A")
                found = self.staged_problems()
                self.git("reset", "-q", "--hard")
                self.assertEqual([p.file for p in found], [draft])
                self.assertIn("'2026-11-24 1430 Draft.md'", found[0].fix)

    def test_renamed_note_is_checked(self):
        self.git("mv", OLD_STYLE, "docs/sessions/2026-11-20 Renamed.md")
        found = self.staged_problems()
        self.assertEqual(
            [p.file for p in found], ["docs/sessions/2026-11-20 Renamed.md"]
        )
        self.assertIn("'2026-11-20 1430 Renamed.md'", found[0].fix)

        self.git(
            "mv",
            "docs/sessions/2026-11-20 Renamed.md",
            "docs/sessions/2026-11-20 0900 First steps.md",
        )
        self.assertEqual(self.staged_problems(), [])

    def test_other_notes_are_unaffected(self):
        self.write(
            "docs/decisions/0001 Something.md",
            note("type: decision\nstatus: settled\ndate: 2026-11-24"),
        )
        self.write(
            "docs/sessions/_About this folder.md", "# Sessions\n\nNo properties.\n"
        )
        self.write("docs/sessions/Ideas.md", note("type: pattern\nstatus: open"))
        self.git("add", "-A")
        self.assertEqual(self.staged_problems(), [])

    def test_template_placeholders_pass(self):
        self.add_session("{{DATE}} 0900 First session.md", session('"{{DATE}}"'))
        self.add_session("2026-11-24 0900 First session.md", session('"{{DATE}}"'))
        self.assertEqual(self.staged_problems(), [])

    def test_pull_request_range_on_github(self):
        self.git("switch", "-q", "-c", "feature")
        self.write(
            OLD_STYLE, session("2026-11-20", summary="Edited in the pull request")
        )
        self.add_session("2026-11-24 0905 Morning.md")
        self.add_session("2026-11-24 Afternoon.md")
        self.git("commit", "-q", "-m", "two sessions")
        with mock.patch.dict(
            os.environ, PRE_COMMIT_FROM_REF="main", PRE_COMMIT_TO_REF="feature"
        ):
            found = note_check.check_session_names(note_check.current_change())
        self.assertEqual(
            [p.file for p in found], ["docs/sessions/2026-11-24 Afternoon.md"]
        )

    def test_the_note_check_reports_it(self):
        self.add_session("2026-11-24 Model tiers.md")
        with contextlib.redirect_stdout(io.StringIO()) as printed:
            result = note_check.main(["docs/sessions/2026-11-24 Model tiers.md"])
        self.assertEqual(result, 1)
        self.assertIn(
            "Rename it to '2026-11-24 1430 Model tiers.md'", printed.getvalue()
        )


if __name__ == "__main__":
    unittest.main()
