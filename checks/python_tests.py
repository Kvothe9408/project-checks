# /// script
# requires-python = ">=3.11"
# dependencies = []
# ///
"""Python tests: runs the project's tests with pytest.

pre-commit only starts this check when Python files (or pyproject.toml or
uv.lock) are part of the change. It then stays quiet unless the project
actually has tests: files named test_something.py or something_test.py.

- A project with a pyproject.toml runs its tests in its own environment
  (`uv run pytest`), so pytest must be one of its tools.
- A project without one (like the Hub) uses the pytest version pinned below.
"""

from __future__ import annotations

import os
import subprocess
import sys
from pathlib import PurePosixPath

from _common import git, run_tool, uv

PYTEST = "pytest==9.2.0"
NO_TESTS_COLLECTED = 5  # pytest's exit code when it finds no tests


def has_tests() -> bool:
    # Files in history or about to be, plus new files Git isn't told to ignore
    # (pytest would find those too).
    for name in git(
        "ls-files", "-z", "--cached", "--others", "--exclude-standard"
    ).split("\0"):
        file = PurePosixPath(name).name
        if file.endswith(".py") and (
            file.startswith("test_") or file.endswith("_test.py")
        ):
            return True
    return False


def main(argv: list[str]) -> int:
    if not has_tests():
        return 0

    pytest_options = ["-q", "-p", "no:cacheprovider"]
    if os.path.exists("pyproject.toml"):
        has_pytest = subprocess.run(
            [uv(), "run", "--quiet", "python", "-c", "import pytest"],
            capture_output=True,
            check=False,
        )
        if has_pytest.returncode != 0:
            print(
                "This project has tests, but pytest isn't one of its tools yet.\n"
                "Fix: run 'uv add --dev pytest', add pytest to docs/Tooling.md,\n"
                "and commit again."
            )
            return 1
        result = subprocess.call([uv(), "run", "--quiet", "pytest", *pytest_options])
    else:
        result = run_tool(
            "--python", ">=3.11", "--from", PYTEST, "pytest", *pytest_options
        )

    if result == NO_TESTS_COLLECTED:
        return 0
    if result != 0:
        print(
            "\nSome tests failed (details above).\n"
            "Fix: ask the AI to find out why, fix the code or the test, and commit again."
        )
    return result


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
