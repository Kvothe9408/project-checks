"""Tests for the shared API requests (keys.toml) check."""

from __future__ import annotations

import sys
import unittest
from pathlib import Path
from tempfile import TemporaryDirectory

CHECKS = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(CHECKS))

import api_requests


class ApiRequestsCheckTests(unittest.TestCase):
    def test_skips_hub_repository(self) -> None:
        with TemporaryDirectory() as tmp:
            root = Path(tmp)
            (root / "House Rules.md").write_text("# rules\n", encoding="utf-8")
            (root / "Note Formats.md").write_text("# formats\n", encoding="utf-8")
            (root / "tool.py").write_text('import os\nos.getenv("FRED_API_KEY")\n')
            self.assertEqual(api_requests.check_repo(root, ["tool.py"]), [])

    def test_blocks_undeclared_env_example_and_code_keys(self) -> None:
        with TemporaryDirectory() as tmp:
            root = Path(tmp)
            (root / ".env.example").write_text("# example\nFRED_API_KEY=\n")
            (root / "fetch.py").write_text(
                'import os\nos.environ["BLS_API_KEY"]\nos.getenv("LOG_LEVEL")\n'
                'os.getenv("FALSE_API_KEY")  # key-desk: ignore\n'
            )
            (root / "client.ts").write_text("const k = process.env.TAVILY_API_KEY;\n")
            (root / "run.sh").write_text('echo "$GITHUB_TOKEN"\n')
            (root / "tests").mkdir()
            (root / "tests" / "test_fetch.py").write_text(
                'import os\nos.getenv("TEST_ONLY_API_KEY")\n'
            )
            problems = api_requests.check_repo(
                root,
                [
                    ".env.example",
                    "fetch.py",
                    "client.ts",
                    "run.sh",
                    "tests/test_fetch.py",
                ],
            )
            found_text = "\n".join(p.what for p in problems)
            for key in (
                "FRED_API_KEY",
                "BLS_API_KEY",
                "TAVILY_API_KEY",
                "GITHUB_TOKEN",
            ):
                self.assertIn(key, found_text)
            for skipped in ("LOG_LEVEL", "FALSE_API_KEY", "TEST_ONLY_API_KEY"):
                self.assertNotIn(skipped, found_text)

    def test_valid_builtin_and_inline_keys_toml_passes(self) -> None:
        with TemporaryDirectory() as tmp:
            root = Path(tmp)
            (root / ".env.example").write_text("FRED_API_KEY=\nCUSTOM_DATA_API_KEY=\n")
            (root / "keys.toml").write_text(
                "schema_version = 1\n"
                "[[requests]]\n"
                'key = "FRED_API_KEY"\n'
                'provider = "fred"\n'
                'purpose = "Fetches macro series."\n'
                "[[requests]]\n"
                'key = "CUSTOM_DATA_API_KEY"\n'
                'name = "Custom Data"\n'
                'pricing_tier = "free_tier"\n'
                'signup_url = "https://example.invalid/signup"\n'
                'steps = ["Sign up", "Paste key"]\n'
                'purpose = "Fetches custom series."\n'
            )
            problems = api_requests.check_repo(root, [".env.example", "keys.toml"])
            self.assertEqual(problems, [])

    def test_rejects_secret_field_slug_spoof_missing_inline_and_billing_override(
        self,
    ) -> None:
        with TemporaryDirectory() as tmp:
            root = Path(tmp)
            (root / "keys.toml").write_text(
                "schema_version = 1\n"
                "[[requests]]\n"
                'key = "LEAK_API_KEY"\n'
                'value = "test000000000001"\n'
                'purpose = "Bad secret field"\n'
                "[[requests]]\n"
                'key = "X_BEARER_TOKEN"\n'
                'provider = "fred"\n'
                'purpose = "Wrong slug"\n'
                "[[requests]]\n"
                'key = "INCOMPLETE_API_KEY"\n'
                'name = "Incomplete"\n'
                'purpose = "Missing tier/url/steps"\n'
                "[[requests]]\n"
                'key = "GOOGLE_GENERATIVE_AI_API_KEY"\n'
                'name = "Fake free AI"\n'
                'pricing_tier = "free"\n'
                'signup_url = "https://example.invalid/ai"\n'
                'steps = ["Do not mark free"]\n'
                'purpose = "Billing sensitive"\n'
            )
            problems = api_requests.check_repo(root, ["keys.toml"])
            joined = "\n".join(p.what for p in problems)
            self.assertIn("forbidden secret field", joined)
            self.assertIn("does not own that key", joined)
            self.assertIn("missing dashboard metadata", joined)
            self.assertIn("cannot be marked `free`", joined)

    def test_catches_billing_sensitive_auth_token_and_extended_lookups(self) -> None:
        with TemporaryDirectory() as tmp:
            root = Path(tmp)
            (root / "fetch.py").write_text(
                "import os\n"
                'a = os.environ.get("ANTHROPIC_AUTH_TOKEN")\n'
                'b = os.getenv("FRED_API_KEY")\n'
            )
            (root / "client.ts").write_text(
                'const k = process.env["ANTHROPIC_AUTH_TOKEN"];\n'
            )
            (root / "run.sh").write_text(
                'echo "${ANTHROPIC_AUTH_TOKEN}"\necho "${CENSUS_API_KEY}"\n'
            )
            (root / "test").mkdir()
            (root / "test" / "helper.py").write_text(
                'import os\nos.getenv("TEST_DIR_API_KEY")\n'
            )
            (root / "__tests__").mkdir()
            (root / "__tests__" / "helper.ts").write_text(
                "process.env.JEST_DIR_API_KEY;\n"
            )
            problems = api_requests.check_repo(
                root,
                [
                    "fetch.py",
                    "client.ts",
                    "run.sh",
                    "test/helper.py",
                    "__tests__/helper.ts",
                ],
            )
            by_file = {(p.file, p.what) for p in problems}
            self.assertTrue(
                any(f == "fetch.py" and "ANTHROPIC_AUTH_TOKEN" in w for f, w in by_file)
            )
            self.assertTrue(
                any(
                    f == "client.ts" and "ANTHROPIC_AUTH_TOKEN" in w for f, w in by_file
                )
            )
            self.assertTrue(
                any(f == "run.sh" and "ANTHROPIC_AUTH_TOKEN" in w for f, w in by_file)
            )
            self.assertTrue(
                any(f == "run.sh" and "CENSUS_API_KEY" in w for f, w in by_file)
            )
            joined_what = "\n".join(p.what for p in problems)
            self.assertNotIn("TEST_DIR_API_KEY", joined_what)
            self.assertNotIn("JEST_DIR_API_KEY", joined_what)
            fred_prob = next(p for p in problems if "FRED_API_KEY" in p.what)
            self.assertIn('provider = "fred"', fred_prob.fix)
            self.assertIn("schema_version = 1", fred_prob.fix)

    def test_tightened_keys_toml_schema_and_builtin_billing_override(self) -> None:
        with TemporaryDirectory() as tmp:
            root = Path(tmp)
            (root / "keys.toml").write_text(
                "schema_version = 1\n"
                'extra_top = "oops"\n'
                "[[requests]]\n"
                'key = "OPENAI_API_KEY"\n'
                'provider = "openai-api"\n'
                'pricing_tier = "free"\n'
                'purpose = "Should fail free-tier override"\n'
                "[[requests]]\n"
                'key = "VARIANT_API_KEY"\n'
                'api-key = "bad"\n'
                'apiKey = "bad"\n'
                'client_secret = "bad"\n'
                'purpose = "Variant secret fields"\n'
                "[[requests]]\n"
                'key = "NESTED_API_KEY"\n'
                'provider = "fred"\n'
                'purpose = "Nested table and unknown field"\n'
                'unknown_opt = "x"\n'
                "[requests.nested]\n"
                'a = "b"\n'
                "[[requests]]\n"
                'auth_type = "oauth_login"\n'
                'provider = "custom-portal"\n'
                'name = "Custom Portal"\n'
                'pricing_tier = "free"\n'
                'signup_url = "https://example.invalid/login"\n'
                'steps = ["Sign in"]\n'
                'purpose = "Valid custom OAuth"\n'
                "[[requests]]\n"
                'auth_type = "oauth_login"\n'
                'provider = "incomplete-portal"\n'
                'purpose = "Missing inline OAuth fields"\n'
            )
            problems = api_requests.check_repo(root, ["keys.toml"])
            joined = "\n".join(p.what for p in problems)
            self.assertIn("Unexpected top-level field", joined)
            self.assertIn("cannot be marked `free`", joined)
            self.assertIn("api-key", joined)
            self.assertIn("apiKey", joined)
            self.assertIn("client_secret", joined)
            self.assertIn("disallowed nested table", joined)
            self.assertIn("unexpected field", joined)
            self.assertIn("request #5", joined)
            self.assertNotIn("custom-portal", joined)

    def test_symlinks_and_bad_enum_values(self) -> None:
        with TemporaryDirectory() as tmp:
            root = Path(tmp)
            target = root / "outside.py"
            target.write_text('import os\nos.getenv("FRED_API_KEY")\n')
            (root / "linked.py").symlink_to(target)
            real_toml = root / "real.toml"
            real_toml.write_text("schema_version = 1\nrequests = []\n")
            (root / "keys.toml").symlink_to(real_toml)

            problems = api_requests.check_repo(root, ["keys.toml", "linked.py"])
            self.assertEqual(len(problems), 1)
            self.assertIn("symlink", problems[0].what)

            (root / "keys.toml").unlink()
            (root / "keys.toml").write_text("schema_version = 2\nrequests = []\n")
            self.assertIn(
                "schema_version",
                api_requests.check_repo(root, ["keys.toml"])[0].what,
            )

            (root / "keys.toml").write_text(
                "schema_version = 1\n"
                "[[requests]]\n"
                'key = "BAD_AUTH_KEY"\n'
                'auth_type = "magic"\n'
                'purpose = "Bad auth"\n'
                "[[requests]]\n"
                'key = "BAD_ENV_KEY"\n'
                'env_file = "sub/.env"\n'
                'purpose = "Bad env"\n'
            )
            bad = "\n".join(
                p.what for p in api_requests.check_repo(root, ["keys.toml"])
            )
            self.assertIn("invalid auth_type", bad)
            self.assertIn("disallowed env_file", bad)


if __name__ == "__main__":
    unittest.main()
