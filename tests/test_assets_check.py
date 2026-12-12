import io
import subprocess
import tempfile
import unittest
from contextlib import redirect_stdout
from pathlib import Path

from loader import load

check = load("assets-check/assets_check.py")

SVG = '<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 1 1"><path d="M0 0h1v1z"/></svg>'


def write(root: Path, rel: str, text: str) -> None:
    path = root / rel
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(text, encoding="utf-8")


class AssetsCheckTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.root = Path(self.tmp.name)
        subprocess.run(["git", "init", "-q"], cwd=self.root, check=True)

    def tearDown(self):
        self.tmp.cleanup()

    def run_check(self, **env):
        subprocess.run(["git", "add", "-A"], cwd=self.root, check=True)
        out = io.StringIO()
        with redirect_stdout(out):
            code = check.check(self.root, env)
        return code, [l for l in out.getvalue().splitlines() if l.startswith("::error")]

    def svg_errors(self, text: str) -> list[str]:
        write(self.root, "icons/a.svg", text)
        return self.run_check()[1]

    def test_a_clean_repo_passes(self):
        write(self.root, "icons/home-outline.svg", SVG)
        write(self.root, "fonts/inter-regular.ttf", "x")
        self.assertEqual(self.run_check(), (0, []))

    def test_auto_skips_dot_folders_docs_tests_and_root_files(self):
        write(self.root, "icons/a.svg", SVG)
        for folder in (".github", "docs", "tests"):
            write(self.root, f"{folder}/Bad Name.svg", "<broken")
        write(self.root, "README.md", "x")
        self.assertEqual(self.run_check(), (0, []))

    def test_explicit_folders_limit_the_scope(self):
        write(self.root, "icons/a.svg", SVG)
        write(self.root, "other/Bad Name.svg", SVG)
        self.assertEqual(self.run_check(FOLDERS="icons"), (0, []))
        self.assertEqual(self.run_check(FOLDERS="icons\nother")[0], 1)

    def test_missing_explicit_folder_fails(self):
        write(self.root, "icons/a.svg", SVG)
        self.assertEqual(self.run_check(FOLDERS="nope")[0], 1)

    def test_no_folder_only_warns(self):
        write(self.root, "README.md", "x")
        self.assertEqual(self.run_check()[0], 0)

    def test_file_name_pattern(self):
        for name in ("Home.svg", "home_outline.svg", "home--x.svg", "home.svg.bak", "home"):
            with self.subTest(name=name):
                write(self.root, f"icons/{name}", SVG)
                self.assertEqual(self.run_check()[0], 1)
                (self.root / "icons" / name).unlink()

    def test_name_pattern_is_configurable_and_dot_files_are_skipped(self):
        write(self.root, "icons/Home_1.svg", SVG)
        write(self.root, "icons/.gitkeep", "")
        self.assertEqual(self.run_check(NAME_PATTERN=r"[A-Za-z0-9_]+\.svg"), (0, []))

    def test_license_and_readme_names_pass_the_name_check(self):
        for name in ("LICENSE", "LICENSE.txt", "OFL.txt", "OFL-FAQ.txt", "README.md"):
            write(self.root, f"fonts/inter/{name}", "text")
        write(self.root, "fonts/inter/inter-regular.ttf", "x")
        self.assertEqual(self.run_check(), (0, []))
        write(self.root, "fonts/inter/Notes.txt", "x")
        self.assertEqual(self.run_check()[0], 1)

    def test_root_points_at_a_subfolder(self):
        write(self.root, "resources/icons/a.svg", SVG)
        write(self.root, "resources/loose.txt", "x")
        write(self.root, "other/Bad Name.svg", SVG)
        self.assertEqual(self.run_check(ASSETS_ROOT="resources"), (0, []))
        write(self.root, "resources/icons/Bad.svg", SVG)
        code, errors = self.run_check(ASSETS_ROOT="resources/")
        self.assertEqual(code, 1)
        self.assertIn("file=resources/icons/Bad.svg,", errors[0])

    def test_size_limit(self):
        write(self.root, "images/big.png", "x" * 2048)
        self.assertEqual(self.run_check(MAX_SIZE_MB="1")[0], 0)
        self.assertEqual(self.run_check(MAX_SIZE_MB="0.001")[0], 1)

    def test_conflict_markers(self):
        write(self.root, "icons/a.svg", SVG)
        write(self.root, "icons/notes.txt", "<<<<<<< HEAD\na\n=======\nb\n>>>>>>> x\n")
        code, errors = self.run_check()
        self.assertEqual((code, len(errors)), (1, 3))
        self.assertEqual(self.run_check(CONFLICT_MARKERS="false"), (0, []))

    def test_svg_must_be_well_formed(self):
        errors = self.svg_errors('<svg xmlns="http://www.w3.org/2000/svg">\n<g></svg>')
        self.assertEqual(len(errors), 1)
        self.assertIn("file=icons/a.svg,line=2", errors[0])
        self.assertIn("not well-formed", errors[0])

    def test_svg_root_must_be_svg(self):
        self.assertIn("expected <svg>", self.svg_errors("<html/>")[0])

    def test_svg_script_and_handlers_are_rejected(self):
        ns = 'xmlns="http://www.w3.org/2000/svg"'
        self.assertIn("<script>", self.svg_errors(f"<svg {ns}><script>alert(1)</script></svg>")[0])
        self.assertIn("event handler", self.svg_errors(f'<svg {ns} onload="x()"/>')[0])
        self.assertIn("external reference", self.svg_errors(f'<svg {ns}><a href="javascript:x()"/></svg>')[0])

    def test_svg_external_references_are_rejected(self):
        ns = 'xmlns="http://www.w3.org/2000/svg" xmlns:xlink="http://www.w3.org/1999/xlink"'
        cases = [
            f'<svg {ns}><image href="https://x.test/a.png"/></svg>',
            f'<svg {ns}><use xlink:href="other.svg#a"/></svg>',
            f'<svg {ns}><rect style="fill:url(http://x.test/g)"/></svg>',
            f'<svg {ns}><rect fill="url(https://x.test/g)"/></svg>',
            f"<svg {ns}><style>@import url(https://x.test/a.css);</style></svg>",
            f"<svg {ns}><style>a{{background:url('//x.test/a.png')}}</style></svg>",
            f'<?xml-stylesheet href="a.css"?><svg {ns}/>',
            f'<svg {ns}><image href="data:image/svg+xml;base64,AAAA"/></svg>',
        ]
        for text in cases:
            with self.subTest(text=text):
                self.assertTrue(self.svg_errors(text))

    def test_svg_internal_references_pass(self):
        ns = 'xmlns="http://www.w3.org/2000/svg" xmlns:xlink="http://www.w3.org/1999/xlink"'
        text = (f'<svg {ns}><defs><linearGradient id="g"/></defs><use xlink:href="#g"/>'
                f'<rect fill="url(#g)" style="clip-path:url(#g)"/>'
                f'<image href="data:image/png;base64,AAAA"/></svg>')
        self.assertEqual(self.svg_errors(text), [])

    def test_svg_entity_declarations_are_rejected(self):
        text = '<!DOCTYPE svg [<!ENTITY a "b">]><svg xmlns="http://www.w3.org/2000/svg"/>'
        self.assertIn("entity", self.svg_errors(text)[0])


if __name__ == "__main__":
    unittest.main()
