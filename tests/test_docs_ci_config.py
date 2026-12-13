import json
import os
import re
import tempfile
import unittest
from pathlib import Path
from unittest import mock

from loader import load

docs = load("docs-ci-config/docs_ci_config.py")
ACTION_DIR = Path(__file__).resolve().parent.parent / "actions" / "docs-ci-config"


class GlobToRegexTests(unittest.TestCase):
    def matches(self, glob, path):
        return re.search(docs.glob_to_regex(glob), path) is not None

    def test_folder_name_matches_at_any_depth_but_not_as_a_substring(self):
        self.assertTrue(self.matches("node_modules", "node_modules/a.md"))
        self.assertTrue(self.matches("node_modules", "./pkg/node_modules/a.md"))
        self.assertFalse(self.matches("node_modules", "my_node_modules2/a.md"))

    def test_double_star_crosses_folders_and_single_star_does_not(self):
        self.assertTrue(self.matches("drafts/**", "drafts/a/b.md"))
        self.assertTrue(self.matches("docs/*.md", "docs/a.md"))
        self.assertFalse(self.matches("docs/*.md", "docs/sub/a.md"))

    def test_dots_are_literal(self):
        self.assertFalse(self.matches("CHANGELOG.md", "CHANGELOGxmd"))


class ArgsTests(unittest.TestCase):
    def test_lychee_is_offline_with_fragments_and_paths_quoted(self):
        args = docs.lychee_args(["**/*.md"], [])
        self.assertEqual(args, "--offline --include-fragments --no-progress '**/*.md'")

    def test_exclude_becomes_exclude_path_regex(self):
        args = docs.lychee_args(["a.md"], ["drafts/**"])
        self.assertIn("--exclude-path '(^|/)drafts/.*'", args)

    def test_markdownlint_globs_negate_the_excludes(self):
        self.assertEqual(docs.markdownlint_globs(["**/*.md", "x/*.md"], ["old/**"]), "**/*.md\nx/*.md\n!old/**")


class ConfigChoiceTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.root = Path(self.tmp.name)

    def tearDown(self):
        self.tmp.cleanup()

    def test_default_when_the_caller_has_none(self):
        self.assertEqual(docs.markdownlint_config(self.root, "/d/default.jsonc"), "/d/default.jsonc")

    def test_caller_config_wins_for_every_supported_name(self):
        for name in docs.CALLER_CONFIGS:
            with self.subTest(name=name):
                path = self.root / name
                path.write_text("{}", encoding="utf-8")
                self.assertEqual(docs.markdownlint_config(self.root, "/d/default.jsonc"), "")
                path.unlink()

    def test_main_writes_the_three_outputs(self):
        out = self.root / "out"
        env = {
            "INPUTS_PATHS": "",
            "INPUTS_EXCLUDE": "old/**",
            "GITHUB_WORKSPACE": str(self.root),
            "GITHUB_OUTPUT": str(out),
            "DEFAULT_MARKDOWNLINT_CONFIG": "/d/default.jsonc",
        }
        with mock.patch.dict(os.environ, env):
            self.assertEqual(docs.main(), 0)
        text = out.read_text(encoding="utf-8")
        for name in ("lychee-args", "globs", "markdownlint-config"):
            self.assertIn(f"{name}<<EOF_{name}", text)
        self.assertIn("/d/default.jsonc", text)
        self.assertIn("!old/**", text)


class DefaultConfigTests(unittest.TestCase):
    def test_default_keeps_structure_rules_and_drops_noise(self):
        raw = (ACTION_DIR / "markdownlint.jsonc").read_text(encoding="utf-8")
        config = json.loads(re.sub(r"^\s*//.*$", "", raw, flags=re.M))
        self.assertIs(config["default"], True)
        for rule in ("MD013", "MD033", "MD041", "MD060"):
            self.assertIs(config[rule], False)
        self.assertEqual(config["MD024"], {"siblings_only": True})
        for rule in ("MD001", "MD004", "MD009", "MD040", "MD055", "MD056"):
            self.assertNotIn(rule, config)


if __name__ == "__main__":
    unittest.main()
