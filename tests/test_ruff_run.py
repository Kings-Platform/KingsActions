import unittest
import unittest.mock

from loader import load

ruff_run = load("python-ruff-lint/ruff_run.py")


class CommandsTests(unittest.TestCase):
    def test_lint_only_by_default_with_annotations(self):
        self.assertEqual(ruff_run.commands("ruff", ".", False), [["ruff", "check", "--output-format=github", "."]])

    def test_format_check_runs_after_the_lint(self):
        cmds = ruff_run.commands("ruff", "src", True)
        self.assertEqual(cmds[0][:2], ["ruff", "check"])
        self.assertEqual(cmds[1], ["ruff", "format", "--check", "--diff", "src"])


class MainTests(unittest.TestCase):
    def run_main(self, codes, check_format="false"):
        calls = []
        def fake_run(cmd, check):
            calls.append(cmd)
            return type("R", (), {"returncode": codes[len(calls) - 1]})()
        env = {"INPUTS_VERSION": "0.17.7", "INPUTS_PATH": ".", "INPUTS_FORMAT": check_format}
        with unittest.mock.patch.dict(ruff_run.os.environ, env), \
             unittest.mock.patch.object(ruff_run, "install", return_value="ruff"), \
             unittest.mock.patch.object(ruff_run.subprocess, "run", side_effect=fake_run):
            return ruff_run.main(), calls

    def test_a_lint_failure_fails_even_when_the_format_is_clean(self):
        code, calls = self.run_main([1, 0], "true")
        self.assertEqual((code, len(calls)), (1, 2))

    def test_a_format_failure_fails_even_when_the_lint_is_clean(self):
        self.assertEqual(self.run_main([0, 1], "true")[0], 1)

    def test_clean_lint_without_format_passes(self):
        code, calls = self.run_main([0])
        self.assertEqual((code, len(calls)), (0, 1))



if __name__ == "__main__":
    unittest.main()


class AliasTests(unittest.TestCase):
    def test_old_names_run_the_renamed_scripts(self):
        from loader import ACTIONS
        for old, new in (("ruff", "python-ruff-lint"), ("isort-fix", "python-isort-imports")):
            with self.subTest(old=old):
                alias = (ACTIONS / old / "action.yml").read_text(encoding="utf-8")
                self.assertIn(f"Deprecated alias of {new}", alias)
                self.assertIn(f"/../{new}/", alias)
