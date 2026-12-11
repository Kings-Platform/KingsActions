import io
import shutil
import subprocess
import tempfile
import unittest
from contextlib import redirect_stdout
from pathlib import Path
from unittest import mock

from loader import load

lint = load("shell-lint/shell_lint.py")


def write(root: Path, rel: str, text: str) -> None:
    path = root / rel
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(text, encoding="utf-8")


class ShellLintTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.root = Path(self.tmp.name)

    def tearDown(self):
        self.tmp.cleanup()

    def run_lint(self, **env):
        base = {"SYNTAX_CHECK": "false", "SHELLCHECK_SEVERITY": ""}
        out = io.StringIO()
        with redirect_stdout(out):
            code = lint.lint(self.root, {**base, **env})
        return code, [l for l in out.getvalue().splitlines() if l.startswith("::error")]

    def test_a_clean_repo_passes(self):
        write(self.root, "a.sh", "#!/bin/bash\nprintf 'ok\\n'\n")
        self.assertEqual(self.run_lint(), (0, []))

    def test_shell_files_by_extension_and_shebang(self):
        self.assertTrue(lint.is_shell("x.bash", ""))
        self.assertTrue(lint.is_shell("bin/tool", "#!/usr/bin/env bash\n"))
        self.assertTrue(lint.is_shell("bin/tool", "#!/bin/sh\n"))
        self.assertFalse(lint.is_shell("bin/tool", "#!/usr/bin/env python3\n"))
        self.assertFalse(lint.is_shell("x.py", "#!/bin/bash\n"))

    def test_bash32_preset_flags_each_construct(self):
        body = ["declare -A map", "mapfile -t l < f", "readarray l", "echo ${x,,}", "echo ${x^^}",
                "local -n ref=x", "cmd &>> log", "# declare -A in a comment", "echo -e 'x'"]
        write(self.root, "a.sh", "#!/bin/bash\n" + "\n".join(body) + "\n")
        code, errors = self.run_lint(BASH32_PORTABLE="true")
        self.assertEqual(code, 1)
        self.assertEqual([e.split("::")[1] for e in errors], [f"error file=a.sh,line={n}" for n in range(2, 9)])

    def test_echo_e_is_optional(self):
        write(self.root, "a.sh", "echo -e 'x'\necho -n x\n")
        self.assertEqual(self.run_lint()[0], 0)
        self.assertEqual(self.run_lint(FORBID_ECHO_E="true")[1],
                         ["::error file=a.sh,line=1::echo -e is not portable: use printf"])

    def test_custom_forbidden_patterns(self):
        write(self.root, "a.sh", "eval \"$x\"\n")
        self.assertEqual(self.run_lint(FORBIDDEN="\\beval\\b\n")[1],
                         ["::error file=a.sh,line=1::forbidden pattern: \\beval\\b"])

    def test_shebang_is_enforced_only_when_given(self):
        write(self.root, "a.sh", "#!/bin/sh\n")
        self.assertEqual(self.run_lint()[0], 0)
        self.assertEqual(self.run_lint(SHEBANG="^#!/bin/bash$")[1],
                         ["::error file=a.sh,line=1::shebang must match ^#!/bin/bash$"])

    def test_conflict_markers_in_any_text_file(self):
        write(self.root, "doc.md", "Title\n=======\n")
        write(self.root, "x.txt", "a\n<<<<<<< HEAD\nb\n=======\nc\n>>>>>>> branch\n")
        code, errors = self.run_lint()
        self.assertEqual(code, 1)
        self.assertEqual([e.split("::")[1] for e in errors],
                         ["error file=x.txt,line=2", "error file=x.txt,line=4", "error file=x.txt,line=6"])
        self.assertEqual(self.run_lint(CONFLICT_MARKERS="false")[0], 0)

    def test_paths_and_exclude(self):
        write(self.root, "src/a.sh", "declare -A m\n")
        write(self.root, "node_modules/b.sh", "declare -A m\n")
        write(self.root, "other/c.sh", "declare -A m\n")
        errors = self.run_lint(BASH32_PORTABLE="true", PATHS="src\n", EXCLUDE="node_modules")[1]
        self.assertEqual(len(errors), 1)
        self.assertIn("src/a.sh", errors[0])
        self.assertTrue(lint.selected("x/y.sh", ["**/*.sh"], []))
        self.assertFalse(lint.selected("node_modules/y.sh", ["."], ["node_modules"]))

    def test_only_tracked_files_in_a_git_repo(self):
        if not shutil.which("git"):
            self.skipTest("git not installed")
        subprocess.run(["git", "init", "-q"], cwd=self.root, check=True)
        write(self.root, "tracked.sh", "declare -A m\n")
        write(self.root, "untracked.sh", "declare -A m\n")
        subprocess.run(["git", "add", "tracked.sh"], cwd=self.root, check=True)
        errors = self.run_lint(BASH32_PORTABLE="true")[1]
        self.assertEqual(len(errors), 1)
        self.assertIn("tracked.sh", errors[0])

    @unittest.skipUnless(shutil.which("bash"), "bash not installed")
    def test_syntax_errors_with_real_bash(self):
        write(self.root, "ok.sh", "if true; then :; fi\n")
        write(self.root, "bad.sh", "echo ok\nif true; then\n")
        code, errors = self.run_lint(SYNTAX_CHECK="true")
        self.assertEqual(code, 1)
        self.assertTrue(errors)
        self.assertTrue(all("file=bad.sh" in e and "-n:" in e for e in errors))

    def test_macos_adds_system_bash(self):
        with mock.patch.object(lint.sys, "platform", "darwin"), \
             mock.patch.object(lint.shutil, "which", return_value="/opt/homebrew/bin/bash"), \
             mock.patch.object(lint.os.path, "exists", return_value=True):
            self.assertEqual(lint.interpreters("bash"), ["bash", "/bin/bash"])
        with mock.patch.object(lint.sys, "platform", "linux"), \
             mock.patch.object(lint.shutil, "which", return_value="/usr/bin/bash"):
            self.assertEqual(lint.interpreters("bash"), ["bash"])

    def test_shellcheck_output_becomes_annotations(self):
        write(self.root, "a.sh", "echo $x\n")
        output = "a.sh:1:6: warning: Double quote to prevent globbing. [SC2086]\n"
        done = subprocess.CompletedProcess([], 1, stdout=output, stderr="")
        with mock.patch.object(lint.shutil, "which", return_value="/usr/bin/shellcheck"), \
             mock.patch.object(lint.subprocess, "run", side_effect=[subprocess.CompletedProcess([], 1, b""), done]) as run:
            code, errors = self.run_lint(SHELLCHECK_SEVERITY="warning")
        self.assertEqual(code, 1)
        self.assertEqual(errors, ["::error file=a.sh,line=1::shellcheck warning: Double quote to prevent globbing. [SC2086]"])
        self.assertIn("-S", run.call_args.args[0])
        self.assertIn("--shell=bash", run.call_args.args[0])


if __name__ == "__main__":
    unittest.main()
