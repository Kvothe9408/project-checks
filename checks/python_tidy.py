# /// script
# requires-python = ">=3.11"
# dependencies = []
# ///
"""Python tidiness: Ruff checks Python code for common mistakes and lays it out
in the standard style. pre-commit only starts this check when Python files are
part of the change, so projects without Python code never see it.

Ruff fixes what it safely can by itself. If it changed anything, the commit
stops so the tidied files can be looked over and committed.
"""

from __future__ import annotations

import hashlib
import sys
from pathlib import Path

from _common import run_tool

RUFF = "ruff==0.17.4"


def fingerprints(files: list[str]) -> dict[str, str]:
    return {
        name: hashlib.sha256(Path(name).read_bytes()).hexdigest()
        for name in files
        if Path(name).exists()
    }


def has_own_ruff_settings() -> bool:
    """Does the project choose its own Ruff rules (in ruff.toml or pyproject.toml)?"""
    if Path("ruff.toml").exists() or Path(".ruff.toml").exists():
        return True
    pyproject = Path("pyproject.toml")
    return pyproject.exists() and "[tool.ruff" in pyproject.read_text(errors="replace")


def main(files: list[str]) -> int:
    if not files:
        return 0
    # Without settings of its own, a project gets Ruff's standard rules, never
    # someone's personal Ruff settings, so every computer gives the same result.
    options = ["--no-cache", "--force-exclude"]
    if not has_own_ruff_settings():
        options.append("--isolated")
    before = fingerprints(files)
    checked = run_tool("--from", RUFF, "ruff", "check", "--fix", *options, *files)
    formatted = run_tool("--from", RUFF, "ruff", "format", *options, *files)
    changed = sorted(
        name
        for name, print_ in fingerprints(files).items()
        if before.get(name) != print_
    )

    if changed:
        print(
            "\nRuff tidied these files: " + ", ".join(changed) + "\n"
            "Fix: look over the changes, add them to the commit (git add) and commit again."
        )
    if checked != 0:
        print(
            "\nRuff found problems it can't fix by itself (listed above, with file and line).\n"
            "Fix: ask the AI to fix them, then commit again."
        )
    if formatted != 0:
        print("\nRuff couldn't lay out a file (see the message above).")
    return 1 if (changed or checked or formatted) else 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
