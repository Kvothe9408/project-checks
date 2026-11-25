# /// script
# requires-python = ">=3.11"
# dependencies = []
# ///
"""Runs the shared checks on GitHub. Called by .github/actions/run-checks.

Projects fetch the checks from their public copy (CHECKS_URL below). By the
time this script runs, GitHub has already downloaded the checks at the version
the project's workflow names, because this script is one of their files. So it
gives pre-commit a local copy of exactly these files, labelled with the version
the project asks for, rather than letting pre-commit download them a second
time. pre-commit then runs exactly the same checks it runs on the Mac. (The
Hub's New-project test uses the same local copy to try the template before a
version is published.)

On a pull request it checks the pull request's changes. Otherwise (for
example a manual run) it checks every file and the whole history.
"""

from __future__ import annotations

import os
import re
import shutil
import subprocess
import sys
import tempfile
from pathlib import Path

PRE_COMMIT = "pre-commit==4.7.0"
# Where projects fetch the checks from: the public copy, which is published
# from the private Hub and never edited directly.
CHECKS_URL = "https://github.com/Kvothe9408/project-checks"
# Where they came from up to checks-v2.0: the private Hub itself. The owner's
# own Mac can fetch it for any project, with the owner's own access. GitHub's
# workflow can't, outside the owner's own account, and nor can a teammate.
OLD_HUB_URL = "https://github.com/Kvothe9408/projects-hub"
# The folder that holds these checks: the Hub, or the public copy made from it.
HUB_ROOT = Path(__file__).resolve().parents[1]


def hub_version_in(config_text: str) -> str | None:
    """The version of the shared checks a .pre-commit-config.yaml asks for, when
    it fetches them from their public copy."""
    lines = config_text.splitlines()
    repo_line = re.compile(
        r"^\s*-?\s*repo:\s*['\"]?" + re.escape(CHECKS_URL) + r"(\.git)?['\"]?\s*(#.*)?$"
    )
    for i, line in enumerate(lines):
        if repo_line.match(line):
            for following in lines[i + 1 :]:
                rev = re.match(r"^\s*rev:\s*['\"]?([^'\"\s#]+)", following)
                if rev:
                    return rev.group(1)
                if re.match(r"^\s*-\s*repo:", following):
                    break
    return None


def names_private_hub(config_text: str) -> bool:
    """Whether any "repo:" line of a .pre-commit-config.yaml still names the
    private Hub, however its address is written (with .git, in capitals, or as
    an SSH address), and even next to an entry for the public copy."""
    hub = OLD_HUB_URL.removeprefix("https://github.com/").lower()
    for line in config_text.splitlines():
        repo = re.match(r"^\s*-?\s*repo:\s*['\"]?([^'\"\s#]+)", line)
        address = repo.group(1).lower().rstrip("/") if repo else ""
        if address.removesuffix(".git").endswith(hub):
            return True
    return False


def quiet_git(*args: str, cwd: Path) -> None:
    """Git, isolated from personal settings, for building the local copy."""
    env = {k: v for k, v in os.environ.items() if not k.startswith("GIT_")}
    env.update(GIT_CONFIG_GLOBAL=os.devnull, GIT_CONFIG_NOSYSTEM="1")
    subprocess.run(
        ["git", "-c", "user.name=Hub checks", "-c", "user.email=checks@example.invalid",
         "-c", "commit.gpgsign=false", "-c", "tag.gpgsign=false", *args],
        cwd=cwd, env=env, check=True, capture_output=True,
    )  # fmt: skip


def local_hub_copy(
    version: str, workdir: Path, files: dict[str, Path] | None = None
) -> dict[str, str]:
    """Make a Git copy of these files labelled `version`, and point the public
    copy's GitHub address at it. Returns the settings to give pre-commit.

    `files` ({path in the copy: file}) limits the copy to exactly those files:
    the Hub's New-project test uses it to try only what would be published."""
    copy = workdir / "project-checks"
    if files is None:
        shutil.copytree(HUB_ROOT, copy, ignore=shutil.ignore_patterns(".git"))
    else:
        for path, source in files.items():
            (copy / path).parent.mkdir(parents=True, exist_ok=True)
            shutil.copy2(source, copy / path)
    quiet_git("init", "-q", "-b", "main", cwd=copy)
    quiet_git("add", "-A", cwd=copy)
    quiet_git("commit", "-q", "-m", f"Checks at {version}", cwd=copy)
    quiet_git("tag", version, cwd=copy)
    key = f"url.{copy.as_uri()}.insteadOf"
    # Git reads settings from these variables, and pre-commit passes them on.
    return {
        "GIT_CONFIG_COUNT": "2",
        "GIT_CONFIG_KEY_0": key,
        "GIT_CONFIG_VALUE_0": CHECKS_URL,
        "GIT_CONFIG_KEY_1": key,
        "GIT_CONFIG_VALUE_1": CHECKS_URL + ".git",
    }


def pre_commit() -> list[str]:
    """The pinned pre-commit, through uv."""
    uv = shutil.which("uv") or "uv"
    return [uv, "tool", "run", "--quiet", "--from", PRE_COMMIT, "pre-commit"]


def main() -> int:
    version = os.environ.get("HUB_CHECKS_VERSION", "").strip()
    first = os.environ.get("HUB_CHECKS_FROM", "").strip()
    last = os.environ.get("HUB_CHECKS_TO", "").strip()

    config = Path(".pre-commit-config.yaml")
    if not config.exists():
        print(
            "This project has no .pre-commit-config.yaml, so there are no checks to run.\n"
            "Fix: copy it from the Hub's template/ folder."
        )
        return 1

    env = dict(os.environ)
    config_text = config.read_text()
    if names_private_hub(config_text):
        print(
            "This project's .pre-commit-config.yaml still has a repo: line for the\n"
            f"private Hub ({OLD_HUB_URL}),\n"
            "but .github/workflows/checks.yml runs the checks from their public copy.\n"
            f"Fix: change that repo: line to {CHECKS_URL}\n"
            "(or delete the private Hub's entry, if the file has one for the public\n"
            "copy already), and make both files name the same version."
        )
        return 1
    wanted = hub_version_in(config_text)
    if wanted:
        if version and wanted != version:
            print(
                f"This project's .pre-commit-config.yaml asks for the Hub's checks {wanted},\n"
                f"but .github/workflows/checks.yml runs {version}.\n"
                "Fix: make both files name the same version."
            )
            return 1
        workdir = Path(tempfile.mkdtemp(dir=os.environ.get("RUNNER_TEMP")))
        env.update(local_hub_copy(wanted, workdir))
        print(f"Running the Hub's shared checks, version {wanted}.")
    else:
        print("Running this repository's own checks (the Hub checking itself).")

    command = [*pre_commit(), "run", "--show-diff-on-failure", "--color=always"]
    if first and last:
        command += ["--from-ref", first, "--to-ref", last]
    else:
        command += ["--all-files"]
        env["HUB_SECRET_SCAN"] = "history"
    sys.stdout.flush()
    return subprocess.call(command, env=env)


if __name__ == "__main__":
    sys.exit(main())
