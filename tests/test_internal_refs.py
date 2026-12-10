import re
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
REF_RE = re.compile(r"Kings-Platform/KingsActions/[\w./-]+@v(\d+)(?:\.\d+\.\d+)?\b")


def files_with_refs():
    yield from (ROOT / ".github" / "workflows").glob("*.yml")
    yield from (ROOT / "actions").rglob("action.yml")
    yield ROOT / "README.md"


class InternalRefTests(unittest.TestCase):
    """The version is no longer written in a file: the major being released is whatever the
    internal references say, so they must all agree. A PR that releases a new major bumps them all."""

    def test_every_internal_reference_points_to_the_same_major(self):
        majors: dict[str, set[str]] = {}
        for path in files_with_refs():
            for major in REF_RE.findall(path.read_text(encoding="utf-8")):
                majors.setdefault(major, set()).add(str(path.relative_to(ROOT)))
        self.assertTrue(majors, "no internal reference found")
        self.assertEqual(len(majors), 1, f"internal references disagree on the major: {majors}")

    def test_no_reference_uses_main_or_an_exact_version(self):
        for path in files_with_refs():
            with self.subTest(path=str(path.relative_to(ROOT))):
                text = path.read_text(encoding="utf-8")
                self.assertNotRegex(text, r"Kings-Platform/KingsActions/[\w./-]+@(main|v\d+\.\d+)")


if __name__ == "__main__":
    unittest.main()
