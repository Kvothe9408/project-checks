# /// script
# requires-python = ">=3.11"
# dependencies = []
# ///
"""Large-file guard: stops files over 5 MB from being saved to history.

It uses check-added-large-files from pre-commit's official collection of
checks (pre-commit-hooks), at the exact version pinned below.
"""

from __future__ import annotations

import sys

from _common import run_tool

PRE_COMMIT_HOOKS = "pre-commit-hooks==6.0.0"
LIMIT_KB = 5 * 1024  # 5 MB


def main(files: list[str]) -> int:
    if not files:
        return 0
    result = run_tool(
        "--from", PRE_COMMIT_HOOKS, "check-added-large-files",
        "--enforce-all", f"--maxkb={LIMIT_KB}", *files,
    )  # fmt: skip
    if result != 0:
        print(
            "\nThe file(s) above are bigger than 5 MB. Git keeps every version of every\n"
            "file forever, so large files make the project slow and heavy for good.\n"
            "\n"
            "How to fix it:\n"
            "  - Data files belong in the project's data/ folder, which history ignores.\n"
            "    Write down in the project's docs where the data comes from.\n"
            "  - Otherwise, ask the AI for a smaller version of the file.\n"
            "  - Then take the big file out of this commit (git rm --cached <file>)\n"
            "    and commit again."
        )
    return result


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
