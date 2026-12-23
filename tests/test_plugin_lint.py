import io
import json
import tempfile
import unittest
from contextlib import redirect_stdout
from pathlib import Path

from loader import load

lint = load("plugin-lint/plugin_lint.py")


def write(root: Path, rel: str, text: str) -> None:
    path = root / rel
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(text, encoding="utf-8")


SKILL = "---\nname: {name}\ndescription: Does {name}.\n---\n\nBody.\n"
AGENT = "---\nname: {name}\ndescription: Helps.\ntools: Read, Grep\n{extra}---\n\nBody.\n"


class PluginLintTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.root = Path(self.tmp.name)
        write(self.root, ".claude-plugin/marketplace.json", json.dumps({
            "name": "m", "plugins": [
                {"name": "core", "source": "./plugins/core"},
                {"name": "remote", "source": {"source": "github", "repo": "o/r"}},
            ]}))
        self.plugin = self.root / "plugins/core"
        write(self.plugin, ".claude-plugin/plugin.json", '{"name": "core"}\n')
        write(self.plugin, "skills/review/SKILL.md", SKILL.format(name="review"))
        write(self.plugin, "agents/helper.md", AGENT.format(name="helper", extra=""))

    def tearDown(self):
        self.tmp.cleanup()

    def run_lint(self, names=()):
        out = io.StringIO()
        with redirect_stdout(out):
            code = lint.lint(self.root, list(names))
        return code, [line for line in out.getvalue().splitlines() if line.startswith("::error")]

    def test_a_clean_plugin_passes(self):
        self.assertEqual(self.run_lint(), (0, []))

    def test_a_frontmatter_that_is_not_valid_yaml_fails(self):
        for value in ("Stops when blocked: ask first", "`x` runs", '"Open" and more', "'It's open'"):
            for rel, tools in (("skills/review/SKILL.md", ""), ("agents/helper.md", "tools: Read\n")):
                with self.subTest(value=value, file=rel):
                    path = self.plugin / rel
                    before = path.read_text(encoding="utf-8")
                    name = "review" if "review" in rel else "helper"
                    write(self.plugin, rel, f"---\nname: {name}\ndescription: {value}\n{tools}---\n\nBody: `x`.\n")
                    code, errors = self.run_lint()
                    path.write_text(before, encoding="utf-8")
                    self.assertEqual((code, len(errors)), (1, 1), errors)
                    self.assertIn("frontmatter is not valid YAML", errors[0])
                    self.assertIn("line=3::", errors[0])

    def test_the_line_counts_blank_lines_and_indented_markers(self):
        write(self.plugin, "skills/review/SKILL.md", "---\n\n\nname: review\ndescription: Stops: now\n ---\n\nBody: `x`: y\n")
        code, errors = self.run_lint()
        self.assertEqual((code, len(errors)), (1, 1), errors)
        self.assertIn("line=5::", errors[0])

    def test_a_value_yaml_can_read_passes(self):
        for value in ("'Stops: it''s blocked #1'", '"Stops: \\"now\\" #1"', ">-\n  Stops: now #1", "See https://x.y/z#a",
                      "At 10:30, C# too", "First line\n  second line", "|\n  a: b", "2026-02-30"):
            with self.subTest(value=value):
                write(self.plugin, "skills/review/SKILL.md",
                      f"---\nname: review\ndescription: {value}\nmetadata:\n  owner: me\nallowed-tools: [Read, Grep]\n---\n")
                self.assertEqual(self.run_lint(), (0, []))

    def test_no_plugin_fails(self):
        self.tmp.cleanup()
        self.root.mkdir()
        self.assertEqual(self.run_lint()[0], 1)

    def test_skill_name_must_match_folder(self):
        write(self.plugin, "skills/review/SKILL.md", SKILL.format(name="other"))
        code, errors = self.run_lint()
        self.assertEqual(code, 1)
        self.assertEqual(errors, ["::error file=plugins/core/skills/review/SKILL.md,line=2::skill name 'other' must match its folder 'review'"])

    def test_skill_needs_description_and_frontmatter(self):
        write(self.plugin, "skills/a/SKILL.md", "---\nname: a\ndescription:\n---\n")
        write(self.plugin, "skills/b/SKILL.md", "# no frontmatter\n")
        _, errors = self.run_lint()
        self.assertEqual(len(errors), 2)
        self.assertIn("skill has no description", errors[0])
        self.assertIn("no YAML frontmatter", errors[1])

    def test_block_scalar_description_counts(self):
        write(self.plugin, "skills/a/SKILL.md", "---\nname: a\ndescription: >\n  Folded\n  text.\n---\n")
        self.assertEqual(self.run_lint(), (0, []))

    def test_agent_checks(self):
        write(self.plugin, "agents/bad.md", "---\nname: wrong\ntools:\nmodel: gpt\n---\n")
        _, errors = self.run_lint()
        messages = [e.split("::")[2] for e in errors]
        self.assertEqual(messages, [
            "agent name 'wrong' must match its file name 'bad'",
            "agent has no description",
            "agent has no tools",
            "agent model 'gpt' must be one of ['fable', 'haiku', 'inherit', 'opus', 'sonnet'] or a claude- model id",
        ])

    def test_agent_models_and_tool_lists(self):
        write(self.plugin, "agents/a.md", AGENT.format(name="a", extra="model: sonnet\n"))
        write(self.plugin, "agents/b.md", AGENT.format(name="b", extra="model: claude-opus-4-1\n"))
        write(self.plugin, "agents/c.md", "---\nname: c\ndescription: x\ntools:\n  - Read\n---\n")
        self.assertEqual(self.run_lint(), (0, []))

    def test_relative_links(self):
        write(self.plugin, "skills/review/ref.md", "x\n")
        write(self.plugin, "skills/review/SKILL.md", SKILL.format(name="review") + (
            "[ok](ref.md#part) [web](https://x.y) [anchor](#top) [mail](mailto:a@b)\n"
            "`[code](nope.md)`\n"
            "```\n[fenced](nope.md)\n```\n"
            "[broken](missing.md)\n"))
        _, errors = self.run_lint()
        self.assertEqual(errors, ["::error file=plugins/core/skills/review/SKILL.md,line=12::broken link: missing.md"])

    def test_plugin_root_paths(self):
        write(self.plugin, "scripts/run.py", "")
        write(self.plugin, "hooks/hooks.json",
              '{"command": "python3 ${CLAUDE_PLUGIN_ROOT}/scripts/run.py"}\n'
              '{"command": "${CLAUDE_PLUGIN_ROOT}/scripts/gone.sh"}\n'
              '{"command": "${CLAUDE_PLUGIN_ROOT}/scripts/*.sh"}\n'
              '{"command": "python3 \\"${CLAUDE_PLUGIN_ROOT}/scripts/run.py\\" --hook"}\n')
        _, errors = self.run_lint()
        self.assertEqual(errors, ["::error file=plugins/core/hooks/hooks.json,line=2::${CLAUDE_PLUGIN_ROOT}/scripts/gone.sh does not exist"])

    def test_root_plugin_is_found(self):
        write(self.root, ".claude-plugin/plugin.json", '{"name": "solo"}\n')
        write(self.root, "skills/x/SKILL.md", SKILL.format(name="y"))
        _, errors = self.run_lint()
        self.assertEqual(len(errors), 1)
        self.assertIn("skills/x/SKILL.md", errors[0])

    def test_private_names_are_reported_without_the_name(self):
        write(self.plugin, "skills/review/notes.txt", "fine\nWorks at ACME corp\n")
        code, errors = self.run_lint(["acme", "Globex"])
        self.assertEqual(code, 1)
        self.assertEqual(errors, ["::error file=plugins/core/skills/review/notes.txt,line=2::private name found"])
        self.assertNotIn("acme", errors[0].lower().replace("plugins/core", ""))

    def test_main_masks_names(self):
        out = io.StringIO()
        import os
        from unittest import mock
        with mock.patch.dict(os.environ, {"PLUGIN_PATH": str(self.root), "PRIVATE_NAMES": "a1, b2\nc3"}), \
                redirect_stdout(out), self.assertRaises(SystemExit) as exit_:
            lint.main()
        self.assertEqual(exit_.exception.code, 0)
        self.assertEqual(out.getvalue().splitlines()[:3], ["::add-mask::a1", "::add-mask::b2", "::add-mask::c3"])



class TrackedFilesTests(unittest.TestCase):
    def test_only_tracked_files_are_scanned_in_a_git_repo(self):
        import subprocess
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            subprocess.run(["git", "init", "-q"], cwd=root, check=True)
            write(root, "tracked.md", "secret\n")
            write(root, "untracked.md", "secret\n")
            subprocess.run(["git", "add", "tracked.md"], cwd=root, check=True)
            report = lint.Report(root)
            out = io.StringIO()
            with redirect_stdout(out):
                lint.check_private_names(report, root, ["SECRET"])
            self.assertEqual(out.getvalue(), "::error file=tracked.md,line=1::private name found\n")


if __name__ == "__main__":
    unittest.main()
