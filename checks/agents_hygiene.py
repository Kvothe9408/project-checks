# /// script
# requires-python = ">=3.11"
# dependencies = []
# ///
"""Project rules hygiene check: keeps every AGENTS.md lean, band-only, and linked.

Three rules (checked on any AGENTS.md in the change):
1. Size budget: AGENTS.md must stay at or below 8,000 bytes so always-loaded
   instructions never bloat context windows or hit truncation cutoffs.
2. No concrete AI model names: active instruction files name bands (Routine,
   Everyday, Top, Special) rather than concrete model names (ignoring URLs).
3. Valid Hub links: when the sibling Hub folder (../_hub) or Hub root itself
   is present on disk, every concrete backticked `_hub/<path>` pointer must
   resolve to an existing file or directory (skipping templates/placeholders
   and runtime-generated reports).
"""

from __future__ import annotations

import re
import sys
from dataclasses import dataclass
from pathlib import Path

MAX_BYTES = 8_000

# Project-safe model-name detector: requires a `claude-` prefix or version
# number for literary words (`opus`, `fable`, `sonnet`, `haiku`) so ordinary
# English phrases like "write a haiku" in a project AGENTS.md never false-alarm.
MODEL_NAME_RE = re.compile(
    r"\b(?:"
    r"gemini[- ](?:4[- ])?(?:neon|carbon|hydrogen)"
    r"|orchestrator-neon"
    r"|claude[- ](?:opus|fable|sonnet|haiku)(?:[- ]\d+(?:[.-]\d+)*)?"
    r"|(?:opus|fable|sonnet|haiku)[- ]\d+(?:\.\d+)*"
    r"|gpt-\d+(?:\.\d+)?(?:[- ](?:astra|sol))?"
    r")\b",
    re.IGNORECASE,
)
URL_RE = re.compile(r"https?://[^\s)>]+")
HUB_PATH_RE = re.compile(r"`(?:~/Projects/|\.\./)?_hub/([^`\n]+)`")


def gitignored_hub_entries(hub_root: Path) -> set[str]:
    """Read root-level gitignored entries from `hub_root/.gitignore`."""
    gitignore = hub_root / ".gitignore"
    if not gitignore.is_file():
        return set()
    entries: set[str] = set()
    for line in gitignore.read_text(encoding="utf-8", errors="replace").splitlines():
        stripped = line.strip()
        if not stripped or stripped.startswith(("#", "!")):
            continue
        cleaned = stripped.lstrip("/").rstrip("/")
        if cleaned:
            entries.add(cleaned)
    return entries


@dataclass(frozen=True)
class Problem:
    file: str
    what: str
    fix: str


def find_hub_root(cwd: Path | None = None) -> Path | None:
    """Locate the Hub folder if it is reachable from `cwd`, else None."""
    here = (cwd or Path.cwd()).resolve()
    if (here / "House Rules.md").is_file() and (here / "Note Formats.md").is_file():
        return here
    sibling = here.parent / "_hub"
    if (sibling / "House Rules.md").is_file() and (
        sibling / "Note Formats.md"
    ).is_file():
        return sibling
    return None


def find_model_name_leaks(text: str) -> list[tuple[int, str]]:
    """Return (line_number, matched_text) for any concrete AI model name."""
    leaks: list[tuple[int, str]] = []
    for line_no, line in enumerate(text.splitlines(), start=1):
        cleaned = URL_RE.sub("", line)
        for match in MODEL_NAME_RE.finditer(cleaned):
            leaks.append((line_no, match.group(0)))
    return leaks


def find_broken_hub_pointers(hub_root: Path, text: str) -> list[tuple[int, str]]:
    """Return (line_number, relative_path) for any missing concrete Hub path."""
    ignored = gitignored_hub_entries(hub_root) | {"reports"}
    broken: list[tuple[int, str]] = []
    for line_no, line in enumerate(text.splitlines(), start=1):
        for match in HUB_PATH_RE.finditer(line):
            raw = match.group(1).strip()
            if any(token in raw for token in ("<", ">", "*", "...", "{{", "}}")):
                continue
            rel = raw.rstrip("/")
            if not rel:
                continue
            top = rel.split("/", 1)[0]
            if rel in ignored or top in ignored:
                continue
            if not (hub_root / rel).exists():
                first_word = rel.split()[0]
                if (hub_root / first_word).exists():
                    continue
                broken.append((line_no, raw))
    return broken


def check_agents_file(
    display_path: str,
    raw_bytes: bytes,
    *,
    hub_root: Path | None = None,
    max_bytes: int = MAX_BYTES,
) -> list[Problem]:
    """Run all hygiene checks on one AGENTS.md file."""
    problems: list[Problem] = []
    size = len(raw_bytes)
    if size > max_bytes:
        problems.append(
            Problem(
                display_path,
                f"File is {size:,} bytes (limit: {max_bytes:,} bytes).",
                "Trim duplicated Hub prose or move long project details into docs/.",
            )
        )

    text = raw_bytes.decode("utf-8", errors="replace")
    for line_no, matched in find_model_name_leaks(text):
        problems.append(
            Problem(
                display_path,
                f"Line {line_no} names a concrete AI model ({matched!r}).",
                "Name the band (Routine, Everyday, Top or Special) instead of a model.",
            )
        )

    if hub_root is not None:
        for line_no, missing in find_broken_hub_pointers(hub_root, text):
            problems.append(
                Problem(
                    display_path,
                    f"Line {line_no} points to missing Hub path '_hub/{missing}'.",
                    "Update the path to an existing Hub file or remove the broken link.",
                )
            )
    return problems


def report(problems: list[Problem]) -> int:
    if not problems:
        return 0
    files = list(dict.fromkeys(problem.file for problem in problems))
    count = len(problems)
    print(
        f"The project rules hygiene check found {count} problem"
        f"{'s' if count > 1 else ''} in {len(files)} file"
        f"{'s' if len(files) > 1 else ''}."
    )
    for file in files:
        print(f"\n{file}")
        for problem in (p for p in problems if p.file == file):
            print(f"  - {problem.what}\n    Fix: {problem.fix}")
    return 1


def main(files: list[str]) -> int:
    hub_root = find_hub_root()
    problems: list[Problem] = []
    for name in files:
        path = Path(name)
        if path.name != "AGENTS.md" or not path.is_file():
            continue
        problems += check_agents_file(name, path.read_bytes(), hub_root=hub_root)
    return report(problems)


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
