# project-checks

Automatic checks that catch common mistakes before they're saved. A set of projects shares them:

- **Secret scan:** stops passwords, API keys and tokens from being saved to history, with [gitleaks](https://github.com/gitleaks/gitleaks).
- **Large-file guard:** stops files over 5 MB.
- **Note check:** keeps the projects' notes in their agreed shapes.
- **Project rules hygiene:** keeps `AGENTS.md` within its 8,000-byte budget, band-only (no concrete AI model names), and free of broken Hub links when checked alongside the Hub.
- **API requests:** ensures every uncommented name added to `.env.example` (mark non-secrets like `PORT=` with `# key-desk: ignore`) and every credential lookup in non-test code is registered in `keys.toml` with pricing tags, signup links, and setup steps (never secret values or extra fields).
- **Python tidiness:** common Python mistakes and untidy layout, with [Ruff](https://docs.astral.sh/ruff/).
- **Python tests:** runs a project's tests, with [pytest](https://docs.pytest.org/).

They run before every commit, through [pre-commit](https://pre-commit.com), and on GitHub for every pull request. Each check's settings and tool versions are at the top of its script in `checks/`, and every message says what's wrong and how to fix it.

## Don't edit this repository

It's a published copy. The master copy is kept in a private repository, where the checks are changed and tested. Each released version is then published here, with the same version tag, such as `checks-v5.0`. A change made here directly would be lost, so propose it in the master copy instead.

A version never changes once it's published: its tag is never moved. A mistake is fixed in a new version.

## How a project uses it

Two files in the project, naming the same version (the newest is listed under this repository's tags).

`.pre-commit-config.yaml`, for the checks before each commit:

```yaml
repos:
  - repo: https://github.com/Kvothe9408/project-checks
    rev: checks-vX.Y
    hooks:
      - id: secret-scan
      - id: large-files
      - id: note-check
      - id: agents-hygiene
      - id: api-requests
      - id: python-tidy
      - id: python-tests
```

`.github/workflows/checks.yml`, for the checks on every pull request:

```yaml
name: Checks

on:
  pull_request:

permissions:
  contents: read

jobs:
  shared-checks:
    uses: Kvothe9408/project-checks/.github/workflows/checks.yml@checks-vX.Y
```

Then, once per copy of the project, run `pre-commit install` to turn on the checks before each commit; `pre-commit run --all-files` runs them on every file. A computer needs [pre-commit](https://pre-commit.com) and [uv](https://docs.astral.sh/uv/); the checks fetch every other tool they use, at pinned versions, the first time they run. If a GitHub organization limits which outside actions it allows, it must allow `Kvothe9408/project-checks`.

The checks' own tests (`checks/tests/`) are run in the master copy, where the files they compare against are kept, so some of them can't run here.
