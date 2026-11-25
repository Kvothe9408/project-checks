# /// script
# requires-python = ">=3.11"
# dependencies = []
# ///
"""Secret scan: stops passwords, API keys and tokens from being saved to history.

It uses gitleaks, the standard open-source secret scanner. The exact version
is pinned below. The first time it runs on a computer, it downloads that
version from gitleaks's official GitHub releases, checks the download against
the fingerprint stored here, and keeps it in ~/.cache/projects-hub.

What it scans:
- When a commit is made: only the changes being committed.
- On GitHub: every commit in the pull request (a secret that was added and
  then removed is still in the history, so it still counts).
- With --all-history: every commit the project has ever had.
"""

from __future__ import annotations

import hashlib
import os
import platform
import subprocess
import sys
import tarfile
import tempfile
from pathlib import Path

from _common import pull_request_range

GITLEAKS_VERSION = "8.30.1"
# From gitleaks_8.30.1_checksums.txt on the gitleaks release page.
FINGERPRINTS = {
    "darwin_arm64": "b40ab0ae55c505963e365f271a8d3846efbc170aa17f2607f13df610a9aeb6a5",
    "darwin_x64": "dfe101a4db2255fc85120ac7f3d25e4342c3c20cf749f2c20a18081af1952709",
    "linux_arm64": "e4a487ee7ccd7d3a7f7ec08657610aa3606637dab924210b3aee62570fb4b080",
    "linux_x64": "551f6fc83ea457d62a0d98237cbad105af8d557003051f41f3e7ca7b3f2470eb",
}
LEAKS_FOUND = 99  # the exit code we ask gitleaks to use when it finds something


def computer_kind() -> str:
    system = {"Darwin": "darwin", "Linux": "linux"}.get(platform.system())
    machine = {
        "arm64": "arm64",
        "aarch64": "arm64",
        "x86_64": "x64",
        "AMD64": "x64",
    }.get(platform.machine())
    if not system or not machine:
        sys.exit(
            f"The secret scan doesn't support this kind of computer "
            f"({platform.system()} {platform.machine()}). Fix: ask the AI to add it "
            f"to checks/secret_scan.py in the Hub."
        )
    return f"{system}_{machine}"


def cache_folder() -> Path:
    base = os.environ.get("XDG_CACHE_HOME") or Path.home() / ".cache"
    return Path(base) / "projects-hub" / f"gitleaks-{GITLEAKS_VERSION}"


def gitleaks() -> Path:
    """Return the pinned gitleaks program, downloading it the first time."""
    program = cache_folder() / "gitleaks"
    if program.exists():
        return program

    kind = computer_kind()
    name = f"gitleaks_{GITLEAKS_VERSION}_{kind}.tar.gz"
    url = f"https://github.com/gitleaks/gitleaks/releases/download/v{GITLEAKS_VERSION}/{name}"
    print(
        f"First run on this computer: fetching gitleaks {GITLEAKS_VERSION} "
        f"from its official GitHub page (about 8 MB).",
        file=sys.stderr,
    )
    program.parent.mkdir(parents=True, exist_ok=True)
    with tempfile.TemporaryDirectory(dir=program.parent) as tmp:
        archive = Path(tmp) / name
        download = subprocess.run(
            ["curl", "--fail", "--silent", "--show-error", "--location",
             "--retry", "2", "--output", str(archive), url],
            check=False,
        )  # fmt: skip
        if download.returncode != 0:
            sys.exit(
                "The secret scan couldn't download gitleaks (see the message above).\n"
                "Fix: check the internet connection and try again."
            )
        fingerprint = hashlib.sha256(archive.read_bytes()).hexdigest()
        if fingerprint != FINGERPRINTS[kind]:
            sys.exit(
                "The downloaded gitleaks doesn't match the fingerprint stored in the "
                "Hub, so it wasn't used.\n"
                "Fix: try again later. If it keeps happening, ask the AI to investigate "
                "before going any further."
            )
        with tarfile.open(archive) as bundle:
            member = bundle.extractfile("gitleaks")
            if member is None:
                sys.exit("The gitleaks download didn't contain the program.")
            unpacked = Path(tmp) / "gitleaks"
            unpacked.write_bytes(member.read())
        unpacked.chmod(0o755)
        unpacked.replace(program)
    return program


def advice(on_github: bool) -> str:
    lines = [
        "",
        "The secret scan found something that looks like a password, API key or token.",
        "It's listed above (the secret itself is hidden).",
        "",
        "How to fix it:",
        "  - Put the value in the project's .env file, which is never saved to history,",
        "    and list only its name in .env.example.",
    ]
    if on_github:
        lines += [
            "  - The secret is already in this pull request's history, so deleting it in a",
            "    new commit isn't enough. Ask the AI to rewrite the branch without it.",
            "  - If it was a real key, treat it as leaked: create a new one at the provider",
            "    and cancel the old one.",
        ]
    else:
        lines += [
            "  - Remove it from the files in this commit, then commit again.",
            "    Nothing has been saved yet, so nothing has leaked.",
        ]
    lines += [
        "  - If it's a false alarm (not a real secret), add the 'Fingerprint' line shown",
        "    above to a file called .gitleaksignore in the project, and say why in the commit.",
    ]
    return "\n".join(lines)


def main(argv: list[str]) -> int:
    program = str(gitleaks())
    common = ["--redact", "--no-banner", "--verbose", "--exit-code", str(LEAKS_FOUND)]
    commit_range = pull_request_range()
    all_history = (
        "--all-history" in argv or os.environ.get("HUB_SECRET_SCAN") == "history"
    )

    if all_history:
        command = [program, "git", *common, "."]
    elif commit_range:
        first, last = commit_range
        command = [program, "git", *common, f"--log-opts={first}..{last}", "."]
    else:
        command = [program, "git", "--pre-commit", "--staged", *common, "."]

    result = subprocess.run(command, check=False)
    if result.returncode == LEAKS_FOUND:
        print(advice(on_github=bool(commit_range) or all_history))
        return 1
    if result.returncode != 0:
        print("\nThe secret scan couldn't run (see the message above).")
        return result.returncode
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
