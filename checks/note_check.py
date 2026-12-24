# /// script
# requires-python = ">=3.11"
# dependencies = []
# ///
"""Note check: keeps a project's notes in the shapes the dashboard expects.

Three rules:
1. A note with a "type" property must follow the Hub's "Note Formats.md":
   status, session, decision and tool notes need all their properties,
   dates written as YYYY-MM-DD, and the listed options where there are some.
   Template placeholders such as {{DATE}} are accepted as values.
2. A change that adds a tool to (or removes one from) a project's list of
   software, such as pyproject.toml, must also edit docs/Tooling.md.
3. A session note that is new in a change (added, renamed, or turned into a
   session note) must be named "YYYY-MM-DD HHMM Short title.md": a real date,
   a real time on the 24-hour clock, a space and a title, with the date the
   same as the note's "date" property. Notes that were already session notes
   keep their names, and names with template placeholders are accepted.

Only the notes that are part of a change are checked. Every message says what
is wrong and how to fix it.
"""

from __future__ import annotations

import difflib
import json
import re
import sys
import tomllib
from collections.abc import Callable
from dataclasses import dataclass, field
from datetime import date, datetime
from pathlib import Path, PurePosixPath

from _common import git, git_or_none, pull_request_range

TOOLING_LIST = "docs/Tooling.md"


@dataclass(frozen=True)
class NoteKind:
    name: str
    required: tuple[str, ...]
    choices: dict[str, tuple[str, ...]] = field(default_factory=dict)
    dates: tuple[str, ...] = ()


# Copied from the Hub's "Note Formats.md". A test makes sure the two agree.
NOTE_KINDS = {
    "project-status": NoteKind(
        name="status note",
        required=(
            "project",
            "phase",
            "next_step",
            "waiting_on",
            "last_session",
            "last_tool",
        ),
        choices={
            "phase": (
                "Planning",
                "Building",
                "Testing",
                "Live",
                "Paused",
                "Retired",
            ),
            "waiting_on": ("owner", "Antigravity", "Claude", "Codex", "nobody"),
            "last_tool": ("Google Antigravity", "Claude Code", "Codex", "Owner"),
        },
        dates=("last_session",),
    ),
    "session": NoteKind(
        name="session note",
        required=("project", "date", "tool", "summary"),
        dates=("date",),
    ),
    "decision": NoteKind(
        name="decision note",
        required=("status", "date"),
        choices={"status": ("settled", "provisional", "open", "replaced")},
        dates=("date",),
    ),
    "tool": NoteKind(name="tool explanation", required=("used_by",)),
}
# Likely slips for a type name, beyond near-misses in spelling.
TYPE_SLIPS = {"status": "project-status", "project status": "project-status"}


@dataclass(frozen=True)
class Problem:
    file: str
    what: str
    fix: str


class PropertiesError(Exception):
    def __init__(self, what: str, fix: str):
        super().__init__(what)
        self.what = what
        self.fix = fix


# --- Reading the properties block at the top of a note ----------------------
# Notes use a small, simple part of YAML (the format of that block). This
# reader understands that part, so the check needs nothing installed.

KEY_LINE = re.compile(r"^([^\s#:'\"-][^:]*?)\s*:(?:\s+(.*))?$")
NOTHING = {"", "~", "null", "Null", "NULL"}


def clean_value(raw: str, line_number: int) -> str:
    """Remove quotes and trailing comments from a value."""
    raw = raw.strip()
    if raw[:1] in ('"', "'"):
        quote, out, i = raw[0], [], 1
        while i < len(raw):
            char = raw[i]
            if quote == "'" and char == "'" and raw[i + 1 : i + 2] == "'":
                out.append("'")
                i += 2
                continue
            if quote == '"' and char == "\\" and i + 1 < len(raw):
                out.append(raw[i + 1])
                i += 2
                continue
            if char == quote:
                rest = raw[i + 1 :].strip()
                if rest and not rest.startswith("#"):
                    raise PropertiesError(
                        f"Line {line_number} has text after the closing quote.",
                        "Put the whole value inside the quotes.",
                    )
                return "".join(out)
            out.append(char)
            i += 1
        raise PropertiesError(
            f"Line {line_number} opens a quote ({quote}) but never closes it.",
            "Add the closing quote at the end of the value.",
        )
    comment = re.search(r"\s#", raw)
    if comment:
        raw = raw[: comment.start()]
    raw = raw.strip()
    return "" if raw in NOTHING else raw


def read_properties(text: str) -> dict[str, str | list[str]] | None:
    """Return a note's properties, or None if it has no properties block."""
    lines = text.lstrip("﻿").replace("\r\n", "\n").split("\n")
    if lines[0].rstrip() != "---":
        return None
    end = next(
        (i for i in range(1, len(lines)) if lines[i].rstrip() in ("---", "...")), None
    )
    if end is None:
        raise PropertiesError(
            "The properties block at the top starts with a --- line but never ends.",
            "Add a line with just --- after the last property.",
        )

    props: dict[str, str | list[str]] = {}
    last_key: str | None = None  # the property that following lines may belong to
    block_key: str | None = None  # a long value written over several lines (| or >)
    block: list[str] = []

    for number, line in enumerate(lines[1:end], start=2):
        stripped = line.strip()
        if block_key is not None:
            if not stripped or line[:1] in (" ", "\t"):
                block.append(stripped)
                continue
            props[block_key] = " ".join(part for part in block if part)
            block_key = None
        if not stripped or stripped.startswith("#"):
            continue

        if stripped == "-" or stripped.startswith("- "):
            current = props.get(last_key) if last_key else None
            if last_key is None or (isinstance(current, str) and current != ""):
                raise PropertiesError(
                    f"Line {number} is a list item ('- ...') that doesn't belong to a property.",
                    "Put it under a property name on its own line, like 'used_by:'.",
                )
            if not isinstance(current, list):
                props[last_key] = current = []
            item = clean_value(stripped[1:], number)
            if item:
                current.append(item)
            continue

        if line[:1] in (" ", "\t"):
            current = props.get(last_key) if last_key else None
            if isinstance(current, str) and current:
                props[last_key] = f"{current} {clean_value(stripped, number)}"
                continue
            raise PropertiesError(
                f"Line {number} starts with spaces but doesn't continue a property.",
                "Remove the spaces at the start of the line.",
            )

        match = KEY_LINE.match(line)
        if not match:
            raise PropertiesError(
                f"Line {number} ('{stripped}') isn't in the form 'name: value'.",
                "Write each property on its own line as name, colon, space, value. "
                "If a value contains a colon followed by a space, put it in quotes.",
            )
        key = match.group(1).strip()
        if key in props:
            raise PropertiesError(
                f"The property '{key}' appears twice.", "Keep only one of them."
            )
        value = clean_value(match.group(2) or "", number)
        last_key = key
        if value in ("|", ">", "|-", ">-", "|+", ">+"):
            block_key, block, props[key], last_key = key, [], "", None
        elif value.startswith("[") and value.endswith("]"):
            props[key] = [
                item
                for part in value[1:-1].split(",")
                if (item := clean_value(part, number))
            ]
        else:
            props[key] = value

    if block_key is not None:
        props[block_key] = " ".join(part for part in block if part)
    return props


# --- Rule 1: notes follow Note Formats.md ------------------------------------


def is_placeholder(value: str | list[str]) -> bool:
    values = value if isinstance(value, list) else [value]
    return any("{{" in item and "}}" in item for item in values)


def one_of(options: tuple[str, ...] | list[str]) -> str:
    options = list(options)
    return (
        options[0]
        if len(options) == 1
        else ", ".join(options[:-1]) + " or " + options[-1]
    )


def is_real_date(value: str | None) -> bool:
    """Is this a real date, written as YYYY-MM-DD?"""
    if not value or not re.fullmatch(r"\d{4}-\d{2}-\d{2}", value):
        return False
    try:
        date.fromisoformat(value)
    except ValueError:
        return False
    return True


def check_value(
    key: str, value: str | list[str], kind: NoteKind
) -> tuple[str, str] | None:
    """Return (what's wrong, how to fix it) for one property, or None if it's fine."""
    if value == "" or value == []:
        return f"'{key}' is empty.", "Fill it in."
    if is_placeholder(value):
        return None
    if (key in kind.dates or key in kind.choices) and isinstance(value, list):
        return (
            f"'{key}' is a list, but it should be a single value.",
            "Keep just one value.",
        )
    if key in kind.dates and not is_real_date(value):
        return (
            f"'{key}' is '{value}', which isn't a date written as YYYY-MM-DD.",
            "Write it like 2026-11-23.",
        )
    if key in kind.choices:
        options = kind.choices[key]
        if value not in options:
            same_word = [
                option for option in options if option.lower() == value.lower()
            ]
            if same_word:
                return (
                    f"'{key}' is '{value}'.",
                    f"Write it exactly as '{same_word[0]}'.",
                )
            return (
                f"'{key}' is '{value}', which isn't one of the allowed values.",
                f"Change it to {one_of(options)}.",
            )
    return None


def missing_fix(key: str, kind: NoteKind) -> str:
    example = "YYYY-MM-DD" if key in kind.dates else "..."
    fix = f"Add a line '{key}: {example}' between the --- lines at the top"
    if key in kind.choices:
        fix += f", using {one_of(kind.choices[key])}"
    return fix + "."


def check_note(path: str, text: str) -> list[Problem]:
    """Check one note against Note Formats.md."""
    try:
        props = read_properties(text)
    except PropertiesError as error:
        return [Problem(path, error.what, error.fix)]
    if not props or "type" not in props:
        return []

    type_name = props["type"]
    if isinstance(type_name, list) or not type_name:
        return [
            Problem(
                path,
                "'type' is empty or a list.",
                f"Set it to one kind of note ({one_of(list(NOTE_KINDS))}), or remove the line.",
            )
        ]
    if is_placeholder(type_name):
        return []
    kind = NOTE_KINDS.get(type_name)
    if kind is None:
        guess = TYPE_SLIPS.get(type_name.lower()) or next(
            iter(
                difflib.get_close_matches(
                    type_name.lower(), NOTE_KINDS, n=1, cutoff=0.75
                )
            ),
            None,
        )
        if guess:
            return [
                Problem(
                    path,
                    f"'type' is '{type_name}', which isn't a kind of note in Note Formats.",
                    f"If this is a {NOTE_KINDS[guess].name}, change it to '{guess}'.",
                )
            ]
        return []  # a kind of note that Note Formats doesn't describe, such as "pattern"

    problems = []
    for key in kind.required:
        if key not in props:
            problems.append(
                Problem(path, f"'{key}' is missing.", missing_fix(key, kind))
            )
            continue
        wrong = check_value(key, props[key], kind)
        if wrong:
            problems.append(Problem(path, *wrong))
    return problems


# --- Rule 2: a new or removed tool means editing docs/Tooling.md -----------

REQUIREMENT_NAME = re.compile(r"^\s*([A-Za-z0-9][A-Za-z0-9._-]*)")


def is_software_list(path: str) -> bool:
    name = PurePosixPath(path).name
    return name in ("pyproject.toml", "package.json") or (
        name.startswith("requirements") and name.endswith(".txt")
    )


def normalise(name: str) -> str:
    return re.sub(r"[-_.]+", "-", name).lower()


def names_in(requirements) -> set[str]:
    names = set()
    for line in requirements:
        if not isinstance(line, str):
            continue
        line = line.split(" #", 1)[0].strip()
        if not line or line.startswith(("#", "-")):
            continue
        match = REQUIREMENT_NAME.match(line)
        if match:
            names.add(normalise(match.group(1)))
    return names


def software_names(path: str, text: str | None) -> set[str] | None:
    """The names of the tools a software list asks for. None if it can't be read."""
    if text is None:
        return set()
    name = PurePosixPath(path).name
    try:
        if name == "pyproject.toml":
            data = tomllib.loads(text)
            project, tool = data.get("project", {}), data.get("tool", {})
            wanted = list(project.get("dependencies", []))
            for group in project.get("optional-dependencies", {}).values():
                wanted += group
            for group in data.get("dependency-groups", {}).values():
                wanted += group
            wanted += tool.get("uv", {}).get("dev-dependencies", [])
            names = names_in(wanted)
            poetry = tool.get("poetry", {})
            names |= {
                normalise(n) for n in poetry.get("dependencies", {}) if n != "python"
            }
            for group in poetry.get("group", {}).values():
                names |= {normalise(n) for n in group.get("dependencies", {})}
            return names
        if name == "package.json":
            data = json.loads(text)
            sections = (
                "dependencies",
                "devDependencies",
                "peerDependencies",
                "optionalDependencies",
            )
            return {n.lower() for section in sections for n in data.get(section, {})}
        return names_in(text.splitlines())
    except (tomllib.TOMLDecodeError, json.JSONDecodeError, AttributeError, TypeError):
        return None


@dataclass
class Change:
    files: list[str]
    old: Callable[[str], str | None]
    new: Callable[[str], str | None]


def current_change() -> Change | None:
    """The change being checked: the commit being made, or a pull request on GitHub."""
    if git_or_none("rev-parse", "--git-dir") is None:
        return None
    commit_range = pull_request_range()
    if commit_range:
        first, last = commit_range
        base = git("merge-base", first, last).strip()
        files = git("diff", "--name-only", "-z", base, last).split("\0")
        return Change(
            [f for f in files if f],
            lambda path: git_or_none("show", f"{base}:{path}"),
            lambda path: git_or_none("show", f"{last}:{path}"),
        )
    has_history = git_or_none("rev-parse", "--verify", "--quiet", "HEAD") is not None
    files = git("diff", "--cached", "--name-only", "-z").split("\0")
    return Change(
        [f for f in files if f],
        (lambda path: git_or_none("show", f"HEAD:{path}"))
        if has_history
        else (lambda path: None),
        lambda path: git_or_none("show", f":{path}"),
    )


def describe(added: set[str], removed: set[str]) -> str:
    parts = []
    if added:
        parts.append("adds " + one_of(sorted(added)))
    if removed:
        parts.append("removes " + one_of(sorted(removed)))
    what = " and ".join(parts) if parts else "edits the list of software"
    return f"This change {what}, but doesn't edit {TOOLING_LIST}."


def check_tooling_list(change: Change) -> list[Problem]:
    if TOOLING_LIST in change.files:
        return []
    problems = []
    for path in change.files:
        if not is_software_list(path):
            continue
        old_text, new_text = change.old(path), change.new(path)
        old_names, new_names = (
            software_names(path, old_text),
            software_names(path, new_text),
        )
        if old_names is None or new_names is None:  # unreadable: count any edit
            added, removed, changed = set(), set(), old_text != new_text
        else:
            added, removed = new_names - old_names, old_names - new_names
            changed = bool(added or removed)
        if changed:
            problems.append(
                Problem(
                    path,
                    describe(added, removed),
                    f"Add a row to {TOOLING_LIST} for each new tool, saying what it does in "
                    "this project, and remove the rows of tools taken out. If the Hub's "
                    "tooling folder has no note for a new tool yet, propose one.",
                )
            )
    return problems


# --- Rule 3: a new session note is named by its date and time -------------

SESSION_NAME = "YYYY-MM-DD HHMM Short title.md"
GOOD_NAME = re.compile(r"\d{4}-\d{2}-\d{2} \d{4} .*\S.*", re.DOTALL)
# Any name, taken apart as far as it goes, to suggest a better one.
NAME_PARTS = re.compile(
    r"(?P<date>\d{4}-\d{1,2}-\d{1,2})?[\s_-]*"
    r"(?:(?P<time>\d{4})(?!\d)[\s_-]*)?"
    r"(?P<title>.*)",
    re.DOTALL,
)


def time_now() -> str:
    """The time on this computer's clock, written as HHMM."""
    return datetime.now().strftime("%H%M")


def is_real_time(value: str | None) -> bool:
    """Is this a real time on the 24-hour clock, written as HHMM (0000 to 2359)?"""
    return bool(
        value
        and re.fullmatch(r"\d{4}", value)
        and int(value[:2]) < 24
        and int(value[2:]) < 60
    )


def check_session_name(
    path: str, props: dict[str, str | list[str]], on_github: bool = False
) -> list[Problem]:
    """Check the name of one new session note.

    On the Mac, a suggested name uses the time on the clock, since the note was
    most likely just written. On GitHub, the clock belongs to a server (on UTC,
    often hours later), so the suggestion says HHMM instead.
    """
    name = PurePosixPath(path).name
    if is_placeholder(name):
        return []
    stem = name.removesuffix(".md")
    parts = NAME_PARTS.fullmatch(stem)
    named_date, named_time = parts["date"], parts["time"]
    title = parts["title"].strip()
    noted = props.get("date")
    noted_date = noted if isinstance(noted, str) and is_real_date(noted) else None

    issues = []
    if not named_date:
        issues.append(
            "The name doesn't start with a date."
            if named_time
            else "The name doesn't start with a date and time."
        )
    elif not is_real_date(named_date):
        issues.append(
            f"The name starts with '{named_date}', which isn't a real date "
            "written as YYYY-MM-DD."
        )
    elif noted_date and named_date != noted_date:
        issues.append(
            f"The date in the name ({named_date}) isn't the note's 'date' "
            f"property ({noted_date})."
        )
    if not named_time:
        if named_date:
            issues.append("The name has no time after the date.")
    elif not is_real_time(named_time):
        issues.append(
            f"The time in the name, {named_time}, isn't a real time on the "
            "24-hour clock."
        )
    if not title:
        issues.append("The name has no title after the date and time.")
    if not issues:
        if GOOD_NAME.fullmatch(stem):
            return []
        issues.append(
            "The date, time and title in the name aren't separated by spaces."
        )

    # The name to use: the note's own date, time and title where they're usable.
    keep_time = is_real_time(named_time)
    if is_real_date(named_date):
        fallback_date = named_date
    else:
        fallback_date = "YYYY-MM-DD" if on_github else date.today().isoformat()
    if keep_time:
        use_time = named_time
    else:
        use_time = "HHMM" if on_github else time_now()
    suggestion = f"{noted_date or fallback_date} {use_time} {title or 'Short title'}"
    fix = f"Rename it to '{suggestion}.md'"
    if not keep_time and on_github:
        fix += ", with HHMM the time the note was written (24-hour clock)"
    elif not keep_time:
        fix += " (the time is when the note is written, 24-hour clock)"
    if not title:
        fix += ", with a few words on what the session did instead of 'Short title'"
    if noted_date and is_real_date(named_date) and named_date != noted_date:
        fix += (
            ", or change its 'date' property if the date in the name is the right one"
        )
    what = " ".join(issues) + f" New session notes are named '{SESSION_NAME}'."
    return [Problem(path, what, fix + ".")]


def session_properties(text: str | None) -> dict[str, str | list[str]] | None:
    """A note's properties if it's a session note, otherwise None."""
    if text is None:
        return None
    try:
        props = read_properties(text)
    except PropertiesError:
        return None  # rule 1 reports this
    return props if props and props.get("type") == "session" else None


def check_session_names(change: Change) -> list[Problem]:
    """Session notes that are new in the change must be named by date and time.

    New means added, renamed, or turned into a session note (for example a
    draft given 'type: session'). Notes that were already session notes, and
    are only edited, keep their names.
    """
    on_github = pull_request_range() is not None
    problems = []
    for path in change.files:
        if PurePosixPath(path).suffix != ".md":
            continue
        props = session_properties(change.new(path))
        if props is None:  # not a session note now, or removed
            continue
        if session_properties(change.old(path)) is not None:  # already one before
            continue
        problems += check_session_name(path, props, on_github)
    return problems


# --- Putting it together ----------------------------------------------------


def report(problems: list[Problem]) -> int:
    if not problems:
        return 0
    files = list(dict.fromkeys(problem.file for problem in problems))
    count = len(problems)
    print(
        f"The note check found {count} problem{'s' if count > 1 else ''} "
        f"in {len(files)} file{'s' if len(files) > 1 else ''}."
    )
    for file in files:
        print(f"\n{file}")
        for problem in (p for p in problems if p.file == file):
            print(f"  - {problem.what}\n    Fix: {problem.fix}")
    if any(not problem.what.startswith("This change") for problem in problems):
        print(
            '\nThe shape of each kind of note is described in the Hub\'s "Note Formats.md".'
        )
    return 1


def main(files: list[str]) -> int:
    problems: list[Problem] = []
    for name in files:
        path = Path(name)
        if path.suffix == ".md" and path.is_file():
            problems += check_note(
                name, path.read_text(encoding="utf-8", errors="replace")
            )
    change = current_change()
    if change:
        problems += check_tooling_list(change)
        problems += check_session_names(change)
    return report(problems)


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
