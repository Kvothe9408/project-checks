# /// script
# requires-python = ">=3.11"
# dependencies = []
# ///
"""API requests check: ensures new API keys are registered in keys.toml.

Runs on changed `.env.example`, `keys.toml`, and non-test source files
(`.py`, `.js`, `.ts`, `.jsx`, `.tsx`, `.sh`). Whenever a commit or pull request
introduces a credential key name, `keys.toml` must declare it with either a
known built-in Key Desk provider slug or inline `name`, `pricing_tier`,
`signup_url`, and `steps`, so the dashboard always shows pricing and setup
guides before merge.

Skipped automatically on the Hub repository itself (no project keys live there).
Add `# key-desk: ignore` (or `// key-desk: ignore`) on a line to skip a false alarm.
"""

from __future__ import annotations

import ast
import re
import sys
import tomllib
from dataclasses import dataclass
from pathlib import Path

SCHEMA_VERSION = 1
KEY_NAME_RE = re.compile(r"^[A-Z][A-Z0-9_]{1,63}$")
PROVIDER_ID_RE = re.compile(r"^[a-z0-9][a-z0-9-]{1,47}$")
ALLOWED_ENV_FILES = frozenset({".env", ".env.local"})
VALID_AUTH_TYPES = frozenset({"api_key", "token", "oauth_login"})
VALID_PRICING_TIERS = frozenset(
    {"free", "free_tier", "included_credit", "paid_payg", "unknown"}
)
AUTO_SHARE_TIERS = frozenset({"free", "free_tier"})
ALLOWED_TOP_LEVEL_FIELDS = frozenset({"schema_version", "requests"})
ALLOWED_REQUEST_FIELDS = frozenset(
    {
        "key",
        "provider",
        "auth_type",
        "required",
        "purpose",
        "env_file",
        "name",
        "pricing_tier",
        "pricing_summary",
        "spend_cap_note",
        "signup_url",
        "docs_url",
        "key_format_hint",
        "steps",
    }
)
NORMALIZED_SECRET_FIELDS = frozenset(
    {
        "value",
        "secret",
        "apikey",
        "token",
        "password",
        "clientsecret",
        "accesstoken",
        "authtoken",
    }
)

BILLING_SENSITIVE_KEYS = frozenset(
    {
        "ANTHROPIC_API_KEY",
        "ANTHROPIC_AUTH_TOKEN",
        "CLAUDE_API_KEY",
        "OPENAI_API_KEY",
        "CODEX_API_KEY",
        "GEMINI_API_KEY",
        "GOOGLE_API_KEY",
        "GOOGLE_GENERATIVE_AI_API_KEY",
        "OPENROUTER_API_KEY",
    }
)

# Mirrors Key Desk's built-in catalog so this check runs standalone.
BUILTIN_PROVIDER_ENV_VARS: dict[str, tuple[str, ...]] = {
    "fred": ("FRED_API_KEY",),
    "bls": ("BLS_API_KEY",),
    "bea": ("BEA_API_KEY",),
    "census": ("CENSUS_API_KEY",),
    "sec-edgar": ("SEC_EDGAR_USER_AGENT",),
    "alpha-vantage": ("ALPHA_VANTAGE_API_KEY",),
    "polygon": ("POLYGON_API_KEY",),
    "finnhub": ("FINNHUB_API_KEY",),
    "google-ai-studio": ("GEMINI_API_KEY", "GOOGLE_API_KEY"),
    "openrouter": ("OPENROUTER_API_KEY",),
    "anthropic-api": ("ANTHROPIC_API_KEY",),
    "openai-api": ("OPENAI_API_KEY",),
    "huggingface": ("HF_TOKEN", "HUGGINGFACE_HUB_TOKEN"),
    "github-pat": ("GITHUB_TOKEN",),
    "semantic-scholar": ("SEMANTIC_SCHOLAR_API_KEY",),
    "tavily": ("TAVILY_API_KEY",),
    "x-api": ("X_BEARER_TOKEN", "TWITTER_BEARER_TOKEN"),
    "resend": ("RESEND_API_KEY",),
    "telegram-bot": ("TELEGRAM_BOT_TOKEN",),
    "google-workspace-oauth": (),
    "x-web-session": (),
    "substack-session": (),
}

BUILTIN_ENV_TO_PROVIDER: dict[str, str] = {
    env_var: slug
    for slug, env_vars in BUILTIN_PROVIDER_ENV_VARS.items()
    for env_var in env_vars
}

ENV_EXAMPLE_RE = re.compile(r"^\s*(?:export\s+)?([A-Z][A-Z0-9_]{1,63})\s*=")
JS_PROCESS_ENV_DOT_RE = re.compile(r"\bprocess\.env\.([A-Z][A-Z0-9_]{1,63})\b")
JS_PROCESS_ENV_IDX_RE = re.compile(
    r"\bprocess\.env\[\s*['\"]([A-Z][A-Z0-9_]{1,63})['\"]\s*\]"
)
SHELL_VAR_RE = re.compile(r"(?<![A-Za-z0-9_])\$\{?([A-Z][A-Z0-9_]{1,63})\}?")

CREDENTIAL_SUFFIXES = (
    "_API_KEY",
    "_API_TOKEN",
    "_ACCESS_TOKEN",
    "_AUTH_TOKEN",
    "_BEARER_TOKEN",
    "_BOT_TOKEN",
    "_SECRET_KEY",
    "_CLIENT_SECRET",
)
EXACT_CREDENTIAL_VARS = BILLING_SENSITIVE_KEYS | frozenset(BUILTIN_ENV_TO_PROVIDER)
SKIP_DIR_PARTS = frozenset(
    {"test", "tests", "__tests__", "node_modules", ".venv", "venv", "dist", "build"}
)


@dataclass(frozen=True)
class Problem:
    file: str
    what: str
    fix: str


def is_credential_env_var(name: str) -> bool:
    return name in EXACT_CREDENTIAL_VARS or name.endswith(CREDENTIAL_SUFFIXES)


def is_valid_http_url(url: str) -> bool:
    return url.startswith(("https://", "http://"))


def _is_secret_field_name(name: str) -> bool:
    normalized = re.sub(r"[-_]", "", name.lower())
    return normalized in NORMALIZED_SECRET_FIELDS


def _is_test_or_skipped_path(rel_path: Path) -> bool:
    if any(part in SKIP_DIR_PARTS for part in rel_path.parts[:-1]):
        return True
    name = rel_path.name
    return (
        name.startswith("test_")
        or name.endswith("_test.py")
        or ".test." in name
        or ".spec." in name
    )


def validate_keys_toml(path: Path) -> tuple[set[str], list[Problem]]:
    """Validate keys.toml and return (declared_key_names, problems)."""
    display = path.as_posix()
    if path.is_symlink():
        return set(), [
            Problem(
                display,
                "keys.toml is a symlink.",
                "Replace it with a regular tracked keys.toml file.",
            )
        ]
    try:
        parsed = tomllib.loads(path.read_text(encoding="utf-8"))
    except (OSError, UnicodeDecodeError, tomllib.TOMLDecodeError) as exc:
        return set(), [
            Problem(
                display, f"Could not parse keys.toml: {exc}", "Fix the TOML syntax."
            )
        ]

    problems: list[Problem] = []
    extra_top = sorted(k for k in parsed if str(k) not in ALLOWED_TOP_LEVEL_FIELDS)
    if extra_top:
        secret_top = [k for k in extra_top if _is_secret_field_name(str(k))]
        if secret_top:
            problems.append(
                Problem(
                    display,
                    f"Top-level keys.toml contains forbidden secret field(s): "
                    f"{', '.join(secret_top)}.",
                    "Never put secret values in keys.toml — remove those fields and "
                    "keep real values strictly in Git-ignored `.env`.",
                )
            )
        other_top = [k for k in extra_top if k not in secret_top]
        if other_top:
            problems.append(
                Problem(
                    display,
                    f"Unexpected top-level field(s) in keys.toml: {', '.join(other_top)}.",
                    "Use only `schema_version = 1` and `[[requests]]` tables.",
                )
            )

    version = parsed.get("schema_version")
    if isinstance(version, bool) or version != SCHEMA_VERSION:
        problems.append(
            Problem(
                display,
                f"schema_version is {version!r} (expected {SCHEMA_VERSION}).",
                "Set `schema_version = 1` at the top of keys.toml.",
            )
        )
        return set(), problems

    raw_requests = parsed.get("requests")
    if not isinstance(raw_requests, list):
        problems.append(
            Problem(
                display,
                "Missing or invalid `requests` list.",
                "Add one or more `[[requests]]` tables.",
            )
        )
        return set(), problems

    declared: set[str] = set()
    for idx, item in enumerate(raw_requests, start=1):
        if not isinstance(item, dict):
            problems.append(
                Problem(
                    display,
                    f"Request #{idx} is not a TOML table.",
                    "Write each entry under `[[requests]]`.",
                )
            )
            continue

        forbidden = sorted(k for k in item if _is_secret_field_name(str(k)))
        if forbidden:
            problems.append(
                Problem(
                    display,
                    f"Request #{idx} contains forbidden secret field(s): "
                    f"{', '.join(forbidden)}.",
                    "Never put secret values in keys.toml — remove those fields and "
                    "keep real values strictly in Git-ignored `.env`.",
                )
            )
            continue

        nested = sorted(k for k, v in item.items() if isinstance(v, dict))
        if nested:
            problems.append(
                Problem(
                    display,
                    f"Request #{idx} contains disallowed nested table(s): "
                    f"{', '.join(nested)}.",
                    "Keep each `[[requests]]` entry flat using only the documented fields.",
                )
            )

        unknown = sorted(
            k for k in item if str(k) not in ALLOWED_REQUEST_FIELDS and k not in nested
        )
        if unknown:
            problems.append(
                Problem(
                    display,
                    f"Request #{idx} contains unexpected field(s): {', '.join(unknown)}.",
                    "Use only the documented `keys.toml` fields "
                    f"({', '.join(sorted(ALLOWED_REQUEST_FIELDS))}).",
                )
            )

        auth_type = str(item.get("auth_type", "api_key")).strip() or "api_key"
        if auth_type not in VALID_AUTH_TYPES:
            problems.append(
                Problem(
                    display,
                    f"Request #{idx} has invalid auth_type {auth_type!r}.",
                    "Use 'api_key', 'token', or 'oauth_login'.",
                )
            )
            continue

        env_file = str(item.get("env_file", ".env")).strip() or ".env"
        if env_file not in ALLOWED_ENV_FILES:
            problems.append(
                Problem(
                    display,
                    f"Request #{idx} has disallowed env_file {env_file!r}.",
                    "Use '.env' or '.env.local' only (no folder paths).",
                )
            )
            continue

        purpose = str(item.get("purpose", "")).strip()
        if not purpose:
            problems.append(
                Problem(
                    display,
                    f"Request #{idx} is missing a `purpose` description.",
                    'Add a short plain-English `purpose = "..."` line.',
                )
            )

        provider = str(item.get("provider", "")).strip()
        if auth_type == "oauth_login":
            if not provider or not PROVIDER_ID_RE.match(provider):
                problems.append(
                    Problem(
                        display,
                        f"OAuth request #{idx} needs a valid lowercase `provider` slug.",
                        'Set e.g. `provider = "google-workspace-oauth"`.',
                    )
                )
                continue
            if provider not in BUILTIN_PROVIDER_ENV_VARS:
                problems.extend(_check_inline_fields(display, idx, "", item))
            continue

        key_name = str(item.get("key", "")).strip()
        if not KEY_NAME_RE.match(key_name):
            problems.append(
                Problem(
                    display,
                    f"Request #{idx} has an invalid `key` name.",
                    "Use UPPER_SNAKE_CASE (2–64 chars), e.g. `FRED_API_KEY`.",
                )
            )
            continue

        declared.add(key_name)
        if provider and provider in BUILTIN_PROVIDER_ENV_VARS:
            allowed_vars = BUILTIN_PROVIDER_ENV_VARS[provider]
            if key_name not in allowed_vars:
                problems.append(
                    Problem(
                        display,
                        f"Request #{idx} pairs `{key_name}` with provider "
                        f"`{provider}`, which does not own that key.",
                        "Use the matching built-in provider slug, or omit `provider` "
                        "and supply inline `name`, `pricing_tier`, `signup_url`, `steps`.",
                    )
                )
            else:
                raw_tier = str(item.get("pricing_tier", "")).strip()
                if key_name in BILLING_SENSITIVE_KEYS and raw_tier in AUTO_SHARE_TIERS:
                    problems.append(
                        Problem(
                            display,
                            f"Billing-sensitive key `{key_name}` cannot be marked `{raw_tier}`.",
                            "Remove `pricing_tier` to use the built-in card, or use "
                            "`included_credit`, `paid_payg`, or `unknown` instead.",
                        )
                    )
        else:
            problems.extend(_check_inline_fields(display, idx, key_name, item))

    return declared, problems


def _check_inline_fields(
    display: str, idx: int, key_name: str, item: dict[str, object]
) -> list[Problem]:
    problems: list[Problem] = []
    label = f"`{key_name}`" if key_name else f"request #{idx}"
    name = str(item.get("name", "")).strip()
    tier = str(item.get("pricing_tier", "")).strip()
    signup_url = str(item.get("signup_url", "")).strip()
    steps = item.get("steps")

    missing = []
    if not name:
        missing.append("name")
    if tier not in VALID_PRICING_TIERS:
        missing.append(
            "pricing_tier (free, free_tier, included_credit, paid_payg, or unknown)"
        )
    if not signup_url or not is_valid_http_url(signup_url):
        missing.append("signup_url (starting with https:// or http://)")
    if (
        not isinstance(steps, list)
        or not steps
        or not all(isinstance(s, str) and s.strip() for s in steps)
    ):
        missing.append("steps (non-empty list of plain-English strings)")

    if missing:
        problems.append(
            Problem(
                display,
                f"Entry for {label} is missing dashboard metadata: {', '.join(missing)}.",
                "Either set a matching built-in `provider` slug or fill in "
                "`name`, `pricing_tier`, `signup_url`, and `steps`.",
            )
        )
    elif key_name in BILLING_SENSITIVE_KEYS and tier in AUTO_SHARE_TIERS:
        problems.append(
            Problem(
                display,
                f"Billing-sensitive key `{key_name}` cannot be marked `{tier}`.",
                "Use `included_credit`, `paid_payg`, or `unknown` instead.",
            )
        )
    return problems


def _extract_python_keys(path: Path, text: str) -> list[tuple[str, int]]:
    lines = text.splitlines()
    try:
        tree = ast.parse(text, filename=str(path))
    except (SyntaxError, ValueError, RecursionError):
        return []
    found: list[tuple[str, int]] = []
    for node in ast.walk(tree):
        lineno = getattr(node, "lineno", 1)
        if 1 <= lineno <= len(lines) and "key-desk: ignore" in lines[lineno - 1]:
            continue
        if isinstance(node, ast.Call) and node.args:
            first = node.args[0]
            if not (isinstance(first, ast.Constant) and isinstance(first.value, str)):
                continue
            var = first.value
            func = node.func
            is_getenv = (
                isinstance(func, ast.Attribute)
                and func.attr == "getenv"
                and isinstance(func.value, ast.Name)
                and func.value.id == "os"
            )
            is_environ_get = (
                isinstance(func, ast.Attribute)
                and func.attr == "get"
                and isinstance(func.value, ast.Attribute)
                and func.value.attr == "environ"
                and isinstance(func.value.value, ast.Name)
                and func.value.value.id == "os"
            )
            if (is_getenv or is_environ_get) and KEY_NAME_RE.match(var):
                found.append((var, lineno))
        elif (
            isinstance(node, ast.Subscript)
            and isinstance(node.value, ast.Attribute)
            and node.value.attr == "environ"
            and isinstance(node.value.value, ast.Name)
            and node.value.value.id == "os"
            and isinstance(node.slice, ast.Constant)
            and isinstance(node.slice.value, str)
            and KEY_NAME_RE.match(node.slice.value)
        ):
            found.append((node.slice.value, lineno))
    return found


def _extract_env_example_keys(text: str) -> list[tuple[str, int]]:
    found: list[tuple[str, int]] = []
    for lineno, line in enumerate(text.splitlines(), start=1):
        if line.lstrip().startswith("#") or "key-desk: ignore" in line:
            continue
        match = ENV_EXAMPLE_RE.match(line)
        if match:
            found.append((match.group(1), lineno))
    return found


def _extract_regex_keys(
    text: str, patterns: tuple[re.Pattern[str], ...]
) -> list[tuple[str, int]]:
    found: list[tuple[str, int]] = []
    for lineno, line in enumerate(text.splitlines(), start=1):
        if "key-desk: ignore" in line:
            continue
        for pat in patterns:
            for match in pat.finditer(line):
                found.append((match.group(1), lineno))
    return found


def check_repo(root: Path, changed_files: list[str]) -> list[Problem]:
    """Check changed files against `root/keys.toml`."""
    # Skip on the Hub repository itself.
    if (root / "House Rules.md").is_file() and (root / "Note Formats.md").is_file():
        return []

    problems: list[Problem] = []
    declared: set[str] = set()
    keys_toml = root / "keys.toml"
    if keys_toml.exists() or keys_toml.is_symlink():
        declared, toml_problems = validate_keys_toml(keys_toml)
        problems.extend(toml_problems)

    missing_reported: set[tuple[str, str]] = set()
    for raw_name in changed_files:
        rel = Path(raw_name)
        if rel == Path("keys.toml") or _is_test_or_skipped_path(rel):
            continue
        fpath = root / rel
        if not fpath.is_file() or fpath.is_symlink():
            continue
        try:
            text = fpath.read_text(encoding="utf-8", errors="replace")
        except OSError:
            continue

        if rel.name == ".env.example":
            hits = _extract_env_example_keys(text)
        elif fpath.suffix.lower() == ".py":
            hits = [
                (k, ln)
                for k, ln in _extract_python_keys(fpath, text)
                if is_credential_env_var(k)
            ]
        elif fpath.suffix.lower() == ".sh":
            hits = [
                (k, ln)
                for k, ln in _extract_regex_keys(text, (SHELL_VAR_RE,))
                if is_credential_env_var(k)
            ]
        elif fpath.suffix.lower() in {".js", ".ts", ".jsx", ".tsx"}:
            hits = [
                (k, ln)
                for k, ln in _extract_regex_keys(
                    text, (JS_PROCESS_ENV_DOT_RE, JS_PROCESS_ENV_IDX_RE)
                )
                if is_credential_env_var(k)
            ]
        else:
            continue

        for key_name, lineno in hits:
            if key_name in declared or (raw_name, key_name) in missing_reported:
                continue
            missing_reported.add((raw_name, key_name))
            known_slug = BUILTIN_ENV_TO_PROVIDER.get(key_name)
            provider_hint = (
                f'`provider = "{known_slug}"`'
                if known_slug
                else '`provider = "..."` (or inline `name`, `pricing_tier`, '
                "`signup_url`, `steps`)"
            )
            hint = (
                f"Add `schema_version = 1` (if new) and `[[requests]]` with "
                f'`key = "{key_name}"`, {provider_hint}, and `purpose` to `keys.toml` '
                "(or mark the line with `key-desk: ignore` if it is not a real API key)."
            )
            problems.append(
                Problem(
                    raw_name,
                    f"Line {lineno} uses `{key_name}`, which is not declared in `keys.toml`.",
                    hint,
                )
            )
    return problems


def report(problems: list[Problem]) -> int:
    if not problems:
        return 0
    files = list(dict.fromkeys(p.file for p in problems))
    count = len(problems)
    print(
        f"The API requests check found {count} problem"
        f"{'s' if count > 1 else ''} in {len(files)} file"
        f"{'s' if len(files) > 1 else ''}."
    )
    for file in files:
        print(f"\n{file}")
        for problem in (p for p in problems if p.file == file):
            print(f"  - {problem.what}\n    Fix: {problem.fix}")
    return 1


def main(files: list[str]) -> int:
    return report(check_repo(Path.cwd(), files))


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
