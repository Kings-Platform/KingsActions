import hashlib
import subprocess
import tempfile
import time
import unittest
import zipfile
from contextlib import redirect_stderr, redirect_stdout
from io import StringIO
from pathlib import Path

from loader import load

pack = load("assets-pack/assets_pack.py")


def write(root: Path, rel: str, text: str) -> None:
    path = root / rel
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(text, encoding="utf-8")


class AssetsPackTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.root = Path(self.tmp.name)
        subprocess.run(["git", "init", "-q"], cwd=self.root, check=True)
        write(self.root, "icons/b.svg", "<svg/>")
        write(self.root, "icons/a.svg", "<svg>a</svg>")
        write(self.root, "icons/sub/c.svg", "<svg>c</svg>")
        write(self.root, "icons/.gitkeep", "")
        write(self.root, "fonts/f.ttf", "font")
        write(self.root, "docs/readme.md", "x")
        write(self.root, "top.txt", "x")
        subprocess.run(["git", "add", "-A"], cwd=self.root, check=True)

    def tearDown(self):
        self.tmp.cleanup()

    def run_pack(self, **env):
        with redirect_stdout(StringIO()):
            return pack.pack(self.root, {"OUTPUT_DIR": "dist", **env})

    def test_one_zip_per_folder_plus_checksums(self):
        names = self.run_pack()
        self.assertEqual(names, ["fonts.zip", "icons.zip", "checksums.txt"])
        with zipfile.ZipFile(self.root / "dist" / "icons.zip") as archive:
            self.assertEqual(archive.namelist(), ["a.svg", "b.svg", "sub/c.svg"])

    def test_checksums_match_the_zips(self):
        self.run_pack()
        lines = (self.root / "dist" / "checksums.txt").read_text().splitlines()
        self.assertEqual(len(lines), 2)
        for line in lines:
            digest, name = line.split("  ")
            self.assertEqual(digest, hashlib.sha256((self.root / "dist" / name).read_bytes()).hexdigest())

    def test_zips_are_deterministic(self):
        self.run_pack()
        first = (self.root / "dist" / "icons.zip").read_bytes()
        for path in (self.root / "icons").rglob("*.svg"):
            path.touch()
        time.sleep(1.1)
        self.run_pack()
        self.assertEqual((self.root / "dist" / "icons.zip").read_bytes(), first)
        with zipfile.ZipFile(self.root / "dist" / "icons.zip") as archive:
            self.assertEqual({i.date_time for i in archive.infolist()}, {(1980, 1, 1, 0, 0, 0)})

    def test_explicit_folders(self):
        self.assertEqual(self.run_pack(FOLDERS="fonts"), ["fonts.zip", "checksums.txt"])

    def test_no_folder_fails(self):
        with redirect_stderr(StringIO()), self.assertRaises(SystemExit):
            self.run_pack(FOLDERS="nope")

    def test_outputs_are_written(self):
        out = self.root / "gh_output"
        self.run_pack(GITHUB_OUTPUT=str(out))
        text = out.read_text()
        self.assertIn(f"dist-dir={(self.root / 'dist').resolve()}", text)
        self.assertIn('files=["fonts.zip", "icons.zip", "checksums.txt"]', text)


if __name__ == "__main__":
    unittest.main()
