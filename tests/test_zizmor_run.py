import tempfile
import unittest
from pathlib import Path

from loader import load

zizmor_run = load("zizmor/zizmor_run.py")

BUNDLED = Path("/bundled/zizmor.yml")


class ResolveConfigTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.workspace = Path(self.tmp.name)
        self.addCleanup(self.tmp.cleanup)

    def resolve(self, explicit=""):
        return zizmor_run.resolve_config(explicit, self.workspace, BUNDLED)

    def test_explicit_input_wins_over_everything(self):
        (self.workspace / "zizmor.yml").write_text("rules: {}")
        self.assertEqual(self.resolve("custom.yml"), Path("custom.yml"))

    def test_root_config_of_the_caller(self):
        (self.workspace / "zizmor.yml").write_text("rules: {}")
        self.assertEqual(self.resolve(), self.workspace / "zizmor.yml")

    def test_github_dir_config_of_the_caller(self):
        (self.workspace / ".github").mkdir()
        (self.workspace / ".github" / "zizmor.yml").write_text("rules: {}")
        self.assertEqual(self.resolve(), self.workspace / ".github" / "zizmor.yml")

    def test_root_config_beats_github_dir(self):
        (self.workspace / ".github").mkdir()
        (self.workspace / ".github" / "zizmor.yml").write_text("rules: {}")
        (self.workspace / "zizmor.yml").write_text("rules: {}")
        self.assertEqual(self.resolve(), self.workspace / "zizmor.yml")

    def test_falls_back_to_the_bundled_default(self):
        self.assertEqual(self.resolve(), BUNDLED)


if __name__ == "__main__":
    unittest.main()
