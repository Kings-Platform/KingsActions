import tempfile
import unittest
import zipfile
from pathlib import Path

from loader import load

to_zip = load("to-zip/to_zip.py")


class ToZipTests(unittest.TestCase):
    def test_file_is_zipped_next_to_it_with_its_name(self):
        with tempfile.TemporaryDirectory() as tmp:
            exe = Path(tmp) / "Demo.exe"
            exe.write_text("exe")
            target = to_zip.zip_target(exe)
            to_zip.make_zip(exe, target)
            self.assertEqual(target, Path(tmp) / "Demo.zip")
            with zipfile.ZipFile(target) as archive:
                self.assertEqual(archive.namelist(), ["Demo.exe"])

    def test_folder_keeps_its_name_as_top_level_entry(self):
        with tempfile.TemporaryDirectory() as tmp:
            folder = Path(tmp) / "Demo"
            (folder / "lib").mkdir(parents=True)
            (folder / "Demo.exe").write_text("exe")
            (folder / "lib" / "a.dll").write_text("dll")
            target = to_zip.zip_target(folder)
            to_zip.make_zip(folder, target)
            self.assertEqual(target, Path(tmp) / "Demo.zip")
            with zipfile.ZipFile(target) as archive:
                names = set(archive.namelist())
            self.assertIn("Demo/Demo.exe", names)
            self.assertIn("Demo/lib/a.dll", names)

    def test_folder_with_dots_keeps_the_full_name(self):
        with tempfile.TemporaryDirectory() as tmp:
            folder = Path(tmp) / "My.App"
            folder.mkdir()
            self.assertEqual(to_zip.zip_target(folder), Path(tmp) / "My.App.zip")


if __name__ == "__main__":
    unittest.main()
