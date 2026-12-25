"""Tests that the Hub's check settings agree with each other."""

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

import ci_run
from ci_run import CHECKS_URL, OLD_HUB_URL, hub_version_in

# The public copy and the private Hub, as GitHub names them (owner/repository).
PUBLIC_COPY = CHECKS_URL.removeprefix("https://github.com/")
PRIVATE_HUB = OLD_HUB_URL.removeprefix("https://github.com/")


def values_of(text: str, key: str) -> list[str]:
    """Every value of `key:` in a workflow or settings file, read whole (comments
    left out), so that checks-v3.1 never matches checks-v3.10."""
    line = re.compile(rf"^\s*(?:-\s*)?{key}:\s*['\"]?([^'\"\s#]+)['\"]?\s*(?:#.*)?$")
    return [found.group(1) for row in text.splitlines() if (found := line.match(row))]


def hooks_in(path: Path) -> dict[str, dict[str, str]]:
    """Read the hook settings (id, entry, files, ...) from a pre-commit file."""
    hooks: dict[str, dict[str, str]] = {}
    current = None
    for line in path.read_text().splitlines():
        stripped = line.strip()
        if not stripped or stripped.startswith("#"):
            continue
        hook_id = re.match(r"^-\s+id:\s*(\S+)$", stripped)
        if hook_id:
            current = hooks.setdefault(hook_id.group(1), {})
        elif current is not None and re.match(r"^[a-z_]+:\s", stripped):
            key, value = stripped.split(":", 1)
            current[key] = value.strip()
    return hooks


class Setup(unittest.TestCase):
    def test_hub_checks_itself_with_the_same_hooks_it_shares(self):
        shared = hooks_in(HUB / ".pre-commit-hooks.yaml")
        own = hooks_in(HUB / ".pre-commit-config.yaml")
        self.assertEqual(
            list(shared),
            [
                "secret-scan",
                "large-files",
                "note-check",
                "agents-hygiene",
                "api-requests",
                "python-tidy",
                "python-tests",
            ],
        )
        self.assertEqual(own, shared)

    def test_every_hook_has_a_script(self):
        for hook in hooks_in(HUB / ".pre-commit-hooks.yaml").values():
            name = hook["entry"].split()[1].replace("-", "_")
            self.assertTrue((HUB / "checks" / f"{name}.py").is_file(), name)

    def test_template_uses_every_shared_hook(self):
        template = (HUB / "template" / ".pre-commit-config.yaml").read_text()
        for hook_id in hooks_in(HUB / ".pre-commit-hooks.yaml"):
            self.assertIn(f"- id: {hook_id}", template)

    def test_one_version_everywhere(self):
        """The template and the reusable workflow must all name the same version,
        and fetch it from the public copy."""
        version = hub_version_in(
            (HUB / "template" / ".pre-commit-config.yaml").read_text()
        )
        self.assertIsNotNone(
            version, "the template doesn't fetch the checks from their public copy"
        )
        self.assertRegex(
            version, r"^checks-v\d+\.\d+$"
        )  # needs a dot, or pre-commit warns
        template_workflow = (
            HUB / "template" / ".github" / "workflows" / "checks.yml"
        ).read_text()
        self.assertEqual(
            values_of(template_workflow, "uses"),
            [f"{PUBLIC_COPY}/.github/workflows/checks.yml@{version}"],
        )
        reusable = (HUB / ".github" / "workflows" / "checks.yml").read_text()
        self.assertEqual(
            [use for use in values_of(reusable, "uses") if "/run-checks@" in use],
            [f"{PUBLIC_COPY}/.github/actions/run-checks@{version}"],
        )
        self.assertEqual(values_of(reusable, "version"), [version])
        # Every version named anywhere in them, comments included, is this one.
        for name in (
            "template/.pre-commit-config.yaml",
            "template/.github/workflows/checks.yml",
            "template/AGENTS.md",
            ".github/workflows/checks.yml",
        ):
            with self.subTest(file=name):
                named = re.findall(r"checks-v\d+\.\d+", (HUB / name).read_text())
                self.assertTrue(named)
                self.assertEqual(set(named), {version})

    def test_versions_are_compared_whole(self):
        self.assertEqual(
            values_of("  version: checks-v3.10\n", "version"), ["checks-v3.10"]
        )
        self.assertEqual(
            values_of("      - uses: a/b@checks-v3.1  # note\n", "uses"),
            ["a/b@checks-v3.1"],
        )
        self.assertEqual(values_of("#   uses: a/b@checks-v3.1\n", "uses"), [])

    def test_a_local_copy_can_hold_just_the_chosen_files(self):
        """The New-project test tries only the files that would be published."""
        with tempfile.TemporaryDirectory() as folder:
            work = Path(folder)
            (work / "note.txt").write_text("a note\n")
            (work / "run").write_text("#!/bin/sh\n")
            (work / "run").chmod(0o755)
            settings = ci_run.local_hub_copy(
                "checks-v9.9",
                work / "out",
                {"checks/run": work / "run", "docs/note.txt": work / "note.txt"},
            )
            clean = {k: v for k, v in os.environ.items() if not k.startswith("GIT_")}
            listed = subprocess.run(
                ["git", "-C", str(work / "out" / "project-checks"),
                 "ls-tree", "-r", "checks-v9.9"],
                env=clean, capture_output=True, text=True, check=True,
            ).stdout  # fmt: skip
        self.assertEqual(
            [(line.split()[0], line.split("\t")[1]) for line in listed.splitlines()],
            [("100755", "checks/run"), ("100644", "docs/note.txt")],
        )
        self.assertEqual(settings["GIT_CONFIG_VALUE_0"], CHECKS_URL)

    def test_nothing_a_project_uses_points_at_the_private_hub(self):
        for name in (
            "template/.pre-commit-config.yaml",
            "template/.github/workflows/checks.yml",
            ".github/workflows/checks.yml",
            ".github/actions/run-checks/action.yml",
            ".pre-commit-hooks.yaml",
        ):
            with self.subTest(file=name):
                self.assertNotIn(PRIVATE_HUB, (HUB / name).read_text())

    def test_finding_the_version(self):
        config = f"repos:\n  - repo: {CHECKS_URL}\n    rev: checks-v3.1\n"
        self.assertEqual(hub_version_in(config), "checks-v3.1")
        self.assertIsNone(hub_version_in("repos:\n  - repo: local\n    hooks: []\n"))
        # Up to checks-v2.0 the checks came from the private Hub itself.
        old = f"repos:\n  - repo: {OLD_HUB_URL}.git\n    rev: checks-v2.0\n"
        self.assertIsNone(hub_version_in(old))

    def test_finding_the_private_hubs_address(self):
        for address in (
            OLD_HUB_URL,
            f"'{OLD_HUB_URL}.git'  # the old address",
            OLD_HUB_URL.upper().replace("HTTPS", "https") + "/",
            f"ssh://github.com/{PRIVATE_HUB}.git",
        ):
            with self.subTest(address=address):
                config = f"repos:\n  - repo: {address}\n    rev: checks-v2.0\n"
                self.assertTrue(ci_run.names_private_hub(config))
        for config in (
            f"repos:\n  - repo: {CHECKS_URL}\n    rev: checks-v3.0\n",
            f"repos:\n  # - repo: {OLD_HUB_URL}\n  - repo: local\n",
            f"repos:\n  - repo: {OLD_HUB_URL}-notes\n    rev: v1\n",
        ):
            with self.subTest(config=config):
                self.assertFalse(ci_run.names_private_hub(config))

    def test_the_private_hubs_address_gets_a_clear_message_on_github(self):
        public = f"  - repo: {CHECKS_URL}\n    rev: checks-v3.0\n    hooks: []\n"
        private = f"  - repo: {OLD_HUB_URL}\n    rev: checks-v2.0\n    hooks: []\n"
        half_moved = {
            "only the private Hub": private,
            "both, the public copy first": public + private,
            "both, the private Hub first": private + public,
        }
        previous = os.getcwd()
        for name, entries in half_moved.items():
            with self.subTest(config=name), tempfile.TemporaryDirectory() as folder:
                Path(folder, ".pre-commit-config.yaml").write_text("repos:\n" + entries)
                os.chdir(folder)
                try:
                    with (
                        mock.patch.dict(os.environ, HUB_CHECKS_VERSION="checks-v3.0"),
                        mock.patch.object(ci_run.subprocess, "call") as runs,
                        mock.patch.object(ci_run, "local_hub_copy") as copies,
                        contextlib.redirect_stdout(io.StringIO()) as printed,
                    ):
                        result = ci_run.main()
                finally:
                    os.chdir(previous)
                self.assertEqual(result, 1)
                runs.assert_not_called()  # the checks don't start
                copies.assert_not_called()
                self.assertIn("still has a repo: line for the", printed.getvalue())
                self.assertIn(
                    f"change that repo: line to {CHECKS_URL}", printed.getvalue()
                )


if __name__ == "__main__":
    unittest.main()
