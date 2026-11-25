"""Small helpers shared by the Hub's checks."""

from __future__ import annotations

import os
import shutil
import subprocess


def uv() -> str:
    """The uv program that started this check (found by checks/run)."""
    return os.environ.get("HUB_CHECKS_UV") or shutil.which("uv") or "uv"


def run_tool(*args: str) -> int:
    """Run a Python tool at an exact version through uv (the same as `uvx`)."""
    return subprocess.call([uv(), "tool", "run", "--quiet", *args])


def git(*args: str) -> str:
    """Run a Git command and return what it prints."""
    return subprocess.run(
        ["git", *args], check=True, capture_output=True, text=True
    ).stdout


def git_or_none(*args: str) -> str | None:
    """Like git(), but returns None instead of failing (for example, a missing file)."""
    try:
        return git(*args)
    except subprocess.CalledProcessError:
        return None


def pull_request_range() -> tuple[str, str] | None:
    """On GitHub, pre-commit tells the checks which commits a pull request adds.

    Returns (from, to), or None when a commit is being made on a Mac.
    """
    from_ref = os.environ.get("PRE_COMMIT_FROM_REF")
    to_ref = os.environ.get("PRE_COMMIT_TO_REF")
    if from_ref and to_ref:
        return from_ref, to_ref
    return None
