import io
import os
import tempfile
import unittest
from contextlib import redirect_stdout
from pathlib import Path
from unittest import mock

from loader import load

check = load("dev-dependency-check/dev_dependency_check.py")

DEFAULTS = "-dev\n\\.dev\\d*\n"


class DevDependencyCheckTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.path = Path(self.tmp.name) / "pyproject.toml"

    def tearDown(self):
        self.tmp.cleanup()

    def run_main(self, toml: str, **env):
        self.path.write_text(toml, encoding="utf-8")
        values = {"PYPROJECT": str(self.path), "PATTERNS": DEFAULTS, "EXTRA_PATTERNS": "", "BASE_REF": "", "BASE_REFS": "main\nrelease/*"}
        values.update(env)
        out = io.StringIO()
        with redirect_stdout(out), mock.patch.dict(os.environ, values):
            try:
                check.main()
                code = 0
            except SystemExit as exit_:
                code = exit_.code
        return code, out.getvalue()

    def test_defaults_flag_dash_dev_and_dot_dev_forms(self):
        code, out = self.run_main(
            '[project]\nname = "x"\ndependencies = ["a==1.2.0-dev.3", "b>=2.0.0.dev1", "c>=1.0"]\n'
        )
        self.assertEqual(code, 1)
        self.assertIn("dependencies: 'a==1.2.0-dev.3' pins a pre-release version", out)
        self.assertIn("dependencies: 'b>=2.0.0.dev1' pins a pre-release version", out)
        self.assertNotIn("'c>=1.0'", out)

    def test_optional_dependencies_are_checked_and_named_by_group(self):
        code, out = self.run_main(
            '[project]\nname = "x"\n[project.optional-dependencies]\ntest = ["pytest", "lib==3.0.dev2"]\n'
        )
        self.assertEqual(code, 1)
        self.assertIn("optional-dependencies.test: 'lib==3.0.dev2'", out)

    def test_name_extras_and_marker_never_match(self):
        code, _ = self.run_main(
            '[project]\nname = "x"\ndependencies = ["devtools>=1.0", "dev-tools[extra]==2.0", "z>=1; python_version < \'3.13\'"]\n'
        )
        self.assertEqual(code, 0)

    def test_patterns_replace_the_defaults(self):
        toml = '[project]\nname = "x"\ndependencies = ["a==1.0-dev.1", "b==1.0.charlie"]\n'
        code, out = self.run_main(toml, PATTERNS="\\.charlie")
        self.assertEqual(code, 1)
        self.assertIn("'b==1.0.charlie'", out)
        self.assertNotIn("'a==1.0-dev.1'", out)

    def test_extra_patterns_add_to_the_defaults(self):
        toml = '[project]\nname = "x"\ndependencies = ["a==1.0-dev.1", "b==1.0.charlie"]\n'
        code, out = self.run_main(toml, EXTRA_PATTERNS="\\.charlie")
        self.assertEqual(code, 1)
        self.assertIn("'a==1.0-dev.1'", out)
        self.assertIn("'b==1.0.charlie'", out)

    def test_no_dependencies_passes(self):
        code, out = self.run_main('[project]\nname = "x"\n')
        self.assertEqual(code, 0)
        self.assertIn("0 pre-release dependencies found", out)

    def test_clean_dependencies_pass(self):
        code, _ = self.run_main('[project]\nname = "x"\ndependencies = ["a>=1.0", "b==2.1.3"]\n')
        self.assertEqual(code, 0)

    def test_unguarded_base_is_skipped_even_with_a_dev_dependency(self):
        toml = '[project]\nname = "x"\ndependencies = ["a==1.0-dev.1"]\n'
        code, out = self.run_main(toml, BASE_REF="develop")
        self.assertEqual(code, 0)
        self.assertIn("skipped", out)

    def test_guarded_bases_run(self):
        toml = '[project]\nname = "x"\ndependencies = ["a==1.0-dev.1"]\n'
        for base in ("main", "release/1.2"):
            with self.subTest(base=base):
                self.assertEqual(self.run_main(toml, BASE_REF=base)[0], 1)


if __name__ == "__main__":
    unittest.main()
