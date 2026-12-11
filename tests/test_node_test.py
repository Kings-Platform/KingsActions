import io
import shutil
import subprocess
import tempfile
import unittest
from contextlib import redirect_stdout
from pathlib import Path
from unittest import mock

from loader import load

node = load("node-test/node_test.py")


def write(root: Path, rel: str, text: str = "") -> None:
    path = root / rel
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(text, encoding="utf-8")


class NodeTestTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.root = Path(self.tmp.name)

    def tearDown(self):
        self.tmp.cleanup()

    def test_test_files_follow_node_defaults(self):
        for name in ["a.test.js", "b-test.mjs", "c_test.cjs", "test-d.js", "test.js", "test/e.js",
                     "helper.js", "node_modules/x.test.js", "notes.md"]:
            write(self.root, name)
        found = sorted(str(p.relative_to(self.root)) for p in node.test_files(self.root))
        self.assertEqual(found, ["a.test.js", "b-test.mjs", "c_test.cjs", "test-d.js", "test.js", "test/e.js"])

    def test_no_test_files_skips(self):
        out = io.StringIO()
        with redirect_stdout(out):
            self.assertEqual(node.main({"TESTS_DIR": str(self.root)}), 0)
        self.assertIn("skipped", out.getvalue())

    def test_runs_node_test_on_the_files(self):
        write(self.root, "a.test.js")
        with mock.patch.object(node.subprocess, "run", return_value=subprocess.CompletedProcess([], 1)) as run:
            self.assertEqual(node.main({"TESTS_DIR": str(self.root)}), 1)
        self.assertEqual(run.call_args.args[0][:2], ["node", "--test"])

    @unittest.skipUnless(shutil.which("node"), "node not installed")
    def test_check_syntax_with_real_node(self):
        write(self.root, "ok.js", "const a = 1;\n")
        write(self.root, "bad.js", "const = ;\n")
        out = io.StringIO()
        with redirect_stdout(out), mock.patch("sys.stderr", io.StringIO()):
            self.assertEqual(node.check_syntax([str(self.root)]), 1)
        self.assertIn("bad.js", out.getvalue())


if __name__ == "__main__":
    unittest.main()
