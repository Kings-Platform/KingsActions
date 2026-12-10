import tempfile
import unittest
from pathlib import Path
from unittest import mock

from loader import load

build = load("build/build.py")


class ResolvePythonTests(unittest.TestCase):
    def resolve(self, folder):
        with tempfile.TemporaryDirectory() as tmp, mock.patch.object(build.platform, "system", return_value="Linux"):
            root = Path(tmp)
            if folder:
                python = root / folder / "bin" / "python"
                python.parent.mkdir(parents=True)
                python.touch()
            return build.resolve_python(root), str(root / folder / "bin" / "python")

    def test_finds_venv_and_dot_venv(self):
        for folder in ("venv", ".venv"):
            with self.subTest(folder=folder):
                found, expected = self.resolve(folder)
                self.assertEqual(found, expected)

    def test_falls_back_to_the_running_python(self):
        found, _ = self.resolve("")
        self.assertEqual(found, build.sys.executable)


if __name__ == "__main__":
    unittest.main()
