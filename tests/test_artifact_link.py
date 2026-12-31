import contextlib
import io
import json
import os
import subprocess
import tempfile
import unittest
from pathlib import Path
from unittest import mock

import yaml

from loader import ACTIONS, load

artifact_link = load("artifact-link/artifact_link.py")

ACTION = ACTIONS / "artifact-link" / "action.yml"
URL = "https://github.com/o/r/actions/runs/1/artifacts/10"
HEAD = "a" * 40
MERGE = "b" * 40
ENV = {"ARTIFACT_URL": URL, "LINK_TEXT": "Evidências da regressão - 6.1.0 - #42", "LINK_TITLE": "Evidências",
       "LINK_KEY": "regression", "LINK_STATUS": "success", "LINK_NOTE": "", "PR_NUMBER": "7", "GH_TOKEN": "t",
       "GITHUB_REPOSITORY": "o/r", "GITHUB_SHA": MERGE}


def comment(body, user_type="Bot", comment_id=1):
    return {"id": comment_id, "body": body, "user": {"type": user_type}}


class Gh:
    """Stands in for `gh api`: serves the comments page by page and records every write."""

    def __init__(self, comments=(), fail_writes=False):
        self.comments, self.fail_writes, self.calls = list(comments), fail_writes, []

    def __call__(self, *args, body=None):
        self.calls.append((args, body))
        if args[0] == "-X":
            if self.fail_writes:
                raise subprocess.CalledProcessError(1, "gh", "", "Resource not accessible by integration")
            return {}
        page = int(args[0].split("&page=")[1])
        return self.comments[(page - 1) * 100:page * 100]

    @property
    def writes(self):
        return [call for call in self.calls if call[0][0] == "-X"]


class Run:
    """Runs main() against an event file, a summary file and a fake gh."""

    def __init__(self, test, comments=(), fail_writes=False, event_sha=HEAD, **env):
        tmp = tempfile.TemporaryDirectory()
        test.addCleanup(tmp.cleanup)
        self.dir = Path(tmp.name)
        self.event = self.dir / "event.json"
        self.event.write_text(json.dumps({"pull_request": {"head": {"sha": event_sha}}}) if event_sha else "{}", encoding="utf-8")
        self.summary = self.dir / "summary.md"
        self.gh = Gh(comments, fail_writes)
        self.env = {**ENV, "GITHUB_EVENT_PATH": str(self.event), "GITHUB_STEP_SUMMARY": str(self.summary), **env}

    def main(self):
        out = io.StringIO()
        with mock.patch.dict(os.environ, self.env, clear=True), mock.patch.object(artifact_link, "gh", self.gh), \
                mock.patch("sys.stdout", out), mock.patch.object(out, "reconfigure", create=True):
            self.code = artifact_link.main()
        self.stdout = out.getvalue()
        return self

    @property
    def summary_text(self):
        return self.summary.read_text(encoding="utf-8") if self.summary.exists() else ""


def posted_body(run):
    return run.gh.writes[-1][1]["body"]


class EscapeTests(unittest.TestCase):
    def test_pipe_brackets_and_newlines_cannot_break_the_table(self):
        out = artifact_link.escape("a | b] [c\nd")
        self.assertNotIn("\n", out)
        self.assertEqual(out, "a \\| b\\] \\[c d")

    def test_html_is_inert(self):
        self.assertEqual(artifact_link.escape("<img src=x>"), "&lt;img src=x&gt;")

    def test_a_hostile_text_stays_one_row_and_reads_back(self):
        row = artifact_link.make_row(URL, "x](https://evil) | y\n| z", HEAD, "success")
        body = artifact_link.render_comment("k", "T", "", [row])
        rows = artifact_link.parse_rows(body)
        self.assertEqual(len(body.splitlines()), 6)
        self.assertEqual(rows[0]["url"], URL)
        self.assertEqual(rows[0]["text"], row["text"])

    def test_title_and_note_are_escaped_in_the_comment_and_the_summary(self):
        row = artifact_link.make_row(URL, "t", HEAD, "")
        for text in (artifact_link.render_comment("k", "A|B\nC", "n|\nm", [row]), artifact_link.render_summary("A|B\nC", "n|\nm", row)):
            with self.subTest(text=text[:20]):
                self.assertIn("## A\\|B C", text)
                self.assertIn("n\\| m", text)


class UrlTests(unittest.TestCase):
    def test_only_https_is_accepted(self):
        for bad in ("http://x.com/a", "javascript:alert(1)", "ftp://x/y", "//x.com", "https://x.com/a b"):
            with self.subTest(url=bad), self.assertRaises(ValueError):
                artifact_link.clean_url(bad)

    def test_parentheses_and_pipes_cannot_close_the_link_or_split_a_cell(self):
        out = artifact_link.clean_url("https://x.com/a)b(c|d")
        self.assertNotRegex(out, r"[()|]")

    def test_a_normal_artifact_url_is_unchanged(self):
        self.assertEqual(artifact_link.clean_url(URL), URL)

    def test_main_fails_on_a_non_https_url_and_writes_nothing(self):
        run = Run(self, ARTIFACT_URL="http://x.com/a").main()
        self.assertEqual(run.code, 1)
        self.assertIn("::error", run.stdout)
        self.assertEqual((run.summary_text, run.gh.calls), ("", []))


class KeyTests(unittest.TestCase):
    def test_invalid_keys_fail_before_anything_is_written(self):
        for key in ("", "Upper", "a b", "a_b", "a-->", "a\nb"):
            with self.subTest(key=key):
                run = Run(self, LINK_KEY=key).main()
                self.assertEqual(run.code, 1)
                self.assertEqual((run.summary_text, run.gh.calls), ("", []))

    def test_valid_key_is_accepted(self):
        self.assertEqual(Run(self, LINK_KEY="regressao-6-1").main().code, 0)

    def test_a_key_that_is_a_prefix_of_another_does_not_match_its_comment(self):
        other = comment(artifact_link.marker("regression-x") + "\n| [t](https://x/y) | `abc1234` | - |")
        self.assertFalse(artifact_link.is_ours(other, "regression"))
        run = Run(self, comments=[other]).main()
        self.assertEqual(run.gh.writes[0][0][:2], ("-X", "POST"))


class StatusTests(unittest.TestCase):
    def test_known_statuses_are_in_portuguese(self):
        self.assertEqual(artifact_link.status_label("success"), "✅ Sucesso")
        self.assertEqual(artifact_link.status_label("failure"), "❌ Falha")
        self.assertEqual(artifact_link.status_label("cancelled"), "⚪ Cancelado")

    def test_empty_status_is_a_dash_and_unknown_is_escaped(self):
        self.assertEqual(artifact_link.status_label(""), "-")
        self.assertEqual(artifact_link.status_label("a|b"), "a\\|b")

    def test_an_unknown_status_with_a_pipe_still_reads_back(self):
        row = artifact_link.make_row(URL, "t", HEAD, "a|b")
        parsed = artifact_link.parse_rows(artifact_link.render_comment("k", "T", "", [row]))
        self.assertEqual(parsed[0]["status"], "a\\|b")

    def test_status_shows_beside_the_link_in_the_summary(self):
        run = Run(self, LINK_STATUS="failure").main()
        self.assertIn("- ❌ Falha", run.summary_text)


class RowsTests(unittest.TestCase):
    def row(self, url, text="t", sha=HEAD, status="success"):
        return artifact_link.make_row(url, text, sha, status)

    def test_newest_row_is_first(self):
        rows = artifact_link.merge_rows(self.row("https://x/3"), [self.row("https://x/2"), self.row("https://x/1")])
        self.assertEqual([r["url"] for r in rows], ["https://x/3", "https://x/2", "https://x/1"])

    def test_same_url_replaces_its_row_and_moves_to_the_top(self):
        earlier = [self.row("https://x/2"), self.row("https://x/1", status="failure")]
        rows = artifact_link.merge_rows(self.row("https://x/1", status="success"), earlier)
        self.assertEqual([r["url"] for r in rows], ["https://x/1", "https://x/2"])
        self.assertEqual(rows[0]["status"], "✅ Sucesso")

    def test_rows_are_capped_dropping_the_oldest(self):
        earlier = [self.row(f"https://x/{i}") for i in range(artifact_link.MAX_ROWS + 5)]
        rows = artifact_link.merge_rows(self.row("https://x/new"), earlier)
        self.assertEqual(len(rows), artifact_link.MAX_ROWS)
        self.assertEqual(rows[0]["url"], "https://x/new")
        self.assertEqual(rows[1]["url"], "https://x/0")

    def test_rows_survive_a_round_trip_through_the_comment(self):
        rows = [self.row(f"https://x/{i}", text=f"Round {i} | x", sha=HEAD) for i in range(3)]
        self.assertEqual(artifact_link.parse_rows(artifact_link.render_comment("k", "T", "note", rows)), rows)

    def test_prose_and_other_tables_are_not_read_as_rows(self):
        self.assertEqual(artifact_link.parse_rows("| a | b |\n|---|---|\nhello"), [])
        self.assertEqual(artifact_link.parse_rows(None), [])


class CommentFlowTests(unittest.TestCase):
    def test_first_run_creates_one_comment_with_marker_heading_and_row(self):
        run = Run(self, LINK_NOTE="Run of the regression").main()
        self.assertEqual(run.code, 0)
        args, body = run.gh.writes[0]
        self.assertEqual(args, ("-X", "POST", "repos/o/r/issues/7/comments"))
        text = body["body"]
        self.assertTrue(text.startswith("<!-- artifact-link: regression -->\n## Evidências\n\nRun of the regression\n"))
        self.assertIn(f"| [Evidências da regressão - 6.1.0 - #42]({URL}) | `{'a' * 7}` | ✅ Sucesso |", text)

    def test_the_text_is_used_as_given_with_no_suffix_added(self):
        text = posted_body(Run(self).main())
        self.assertIn("[Evidências da regressão - 6.1.0 - #42](", text)

    def test_second_round_edits_the_same_comment_with_the_new_row_on_top(self):
        first = Run(self).main()
        existing = comment(posted_body(first), comment_id=55)
        run = Run(self, comments=[existing], ARTIFACT_URL="https://github.com/o/r/actions/runs/2/artifacts/20", LINK_TEXT="Round 2").main()
        args, body = run.gh.writes[0]
        self.assertEqual(args, ("-X", "PATCH", "repos/o/r/issues/comments/55"))
        rows = artifact_link.parse_rows(body["body"])
        self.assertEqual([r["text"] for r in rows], ["Round 2", "Evidências da regressão - 6.1.0 - #42"])
        self.assertEqual(len(run.gh.writes), 1)

    def test_same_url_again_does_not_duplicate_its_row(self):
        existing = comment(posted_body(Run(self).main()), comment_id=55)
        run = Run(self, comments=[existing], LINK_STATUS="failure").main()
        rows = artifact_link.parse_rows(posted_body(run))
        self.assertEqual(len(rows), 1)
        self.assertEqual(rows[0]["status"], "❌ Falha")

    def test_the_commit_is_the_pr_head_not_the_merge_commit(self):
        text = posted_body(Run(self).main())
        self.assertIn("`aaaaaaa`", text)
        self.assertNotIn("bbbbbbb", text)

    def test_without_a_pr_event_the_commit_falls_back_to_github_sha(self):
        self.assertIn("`bbbbbbb`", posted_body(Run(self, event_sha="").main()))

    def test_a_person_pasting_the_marker_is_never_edited(self):
        pasted = comment(artifact_link.marker("regression") + "\nmine", user_type="User", comment_id=9)
        run = Run(self, comments=[pasted]).main()
        self.assertEqual(run.gh.writes[0][0][:2], ("-X", "POST"))
        self.assertTrue(all("comments/9" not in call[0][-1] for call in run.gh.writes))

    def test_a_bot_comment_without_the_marker_is_not_edited(self):
        run = Run(self, comments=[comment("some other bot comment")]).main()
        self.assertEqual(run.gh.writes[0][0][:2], ("-X", "POST"))

    def test_the_marker_is_found_on_a_later_page(self):
        filler = [comment("x", "User", i) for i in range(100)]
        ours = comment(posted_body(Run(self).main()), comment_id=777)
        run = Run(self, comments=filler + [ours]).main()
        self.assertEqual(run.gh.writes[0][0], ("-X", "PATCH", "repos/o/r/issues/comments/777"))

    def test_the_newest_matching_comment_wins(self):
        body = posted_body(Run(self).main())
        run = Run(self, comments=[comment(body, comment_id=1), comment(body, comment_id=2)]).main()
        self.assertEqual(run.gh.writes[0][0][2], "repos/o/r/issues/comments/2")


class SummaryTests(unittest.TestCase):
    def test_summary_has_the_heading_note_and_link(self):
        run = Run(self, LINK_NOTE="a note").main()
        self.assertEqual(run.summary_text, f"## Evidências\n\na note\n\n[Evidências da regressão - 6.1.0 - #42]({URL}) - ✅ Sucesso\n\n")

    def test_without_pr_number_only_the_summary_is_written(self):
        run = Run(self, PR_NUMBER="").main()
        self.assertEqual(run.code, 0)
        self.assertIn(URL, run.summary_text)
        self.assertEqual(run.gh.calls, [])

    def test_summary_is_written_before_the_comment_and_survives_a_refused_comment(self):
        run = Run(self, fail_writes=True).main()
        self.assertEqual(run.code, 1)
        self.assertIn(URL, run.summary_text)

    def test_summary_is_written_even_when_reading_the_comments_fails(self):
        run = Run(self)
        run.gh = mock.Mock(side_effect=subprocess.CalledProcessError(1, "gh", "", "boom"))
        run.main()
        self.assertEqual(run.code, 1)
        self.assertIn(URL, run.summary_text)

    def test_non_ascii_text_is_written_as_utf_8(self):
        run = Run(self).main()
        self.assertIn("Evidências da regressão".encode("utf-8"), run.summary.read_bytes())

    def test_a_non_numeric_pr_number_fails(self):
        run = Run(self, PR_NUMBER="7; rm").main()
        self.assertEqual((run.code, run.summary_text, run.gh.calls), (1, "", []))


class NoticeTests(unittest.TestCase):
    def test_the_link_is_an_annotation_of_the_run(self):
        run = Run(self).main()
        self.assertIn(f"::notice title=Evidências::Evidências da regressão - 6.1.0 - #42: {URL}\n", run.stdout)

    def test_it_is_written_without_a_pull_request_and_when_the_comment_is_refused(self):
        for options in ({"PR_NUMBER": ""}, {"fail_writes": True}):
            with self.subTest(options=options):
                self.assertIn(f": {URL}\n", Run(self, **options).main().stdout)

    def test_title_and_text_cannot_end_the_command_or_start_another(self):
        notice = artifact_link.render_notice("a: b, c::d", "50%\n::error::x", URL)
        self.assertEqual(notice, f"::notice title=a%3A b%2C c%3A%3Ad::50%25 ::error::x: {URL}")

    def test_an_encoded_url_reaches_the_reader_as_it_is(self):
        self.assertTrue(artifact_link.render_notice("t", "x", "https://h/a%0Ab").endswith(": https://h/a%250Ab"))


class EmptyUrlTests(unittest.TestCase):
    def test_an_empty_url_prints_a_notice_and_writes_nothing(self):
        for value in ("", "  "):
            with self.subTest(value=value):
                run = Run(self, ARTIFACT_URL=value).main()
                self.assertEqual(run.code, 0)
                self.assertIn("::notice", run.stdout)
                self.assertEqual((run.summary_text, run.gh.calls), ("", []))


class FailureTests(unittest.TestCase):
    def test_a_refused_comment_fails_naming_the_permission(self):
        run = Run(self, fail_writes=True).main()
        self.assertEqual(run.code, 1)
        self.assertIn("::error", run.stdout)
        self.assertIn("pull-requests: write", run.stdout)
        self.assertIn("Resource not accessible", run.stdout)


class GhTests(unittest.TestCase):
    def test_the_subprocess_is_decoded_and_fed_as_utf_8(self):
        done = subprocess.CompletedProcess([], 0, stdout="[]", stderr="")
        with mock.patch.object(artifact_link.subprocess, "run", return_value=done) as run:
            artifact_link.gh("-X", "POST", "x", body={"body": "ç"})
        self.assertEqual(run.call_args.kwargs["encoding"], "utf-8")
        self.assertEqual(run.call_args.args[0][-2:], ["--input", "-"])

    def test_a_failed_call_raises_with_its_stderr(self):
        done = subprocess.CompletedProcess([], 1, stdout="", stderr="403")
        with mock.patch.object(artifact_link.subprocess, "run", return_value=done), self.assertRaises(subprocess.CalledProcessError) as caught:
            artifact_link.gh("x")
        self.assertEqual(caught.exception.stderr, "403")


class ActionYamlTests(unittest.TestCase):
    data = yaml.safe_load(ACTION.read_text(encoding="utf-8"))

    def test_inputs_and_defaults(self):
        inputs = self.data["inputs"]
        for name in ("url", "text", "title", "key"):
            self.assertTrue(inputs[name]["required"], name)
        for name in ("status", "note", "pr-number", "github-token"):
            self.assertFalse(inputs[name]["required"], name)
        self.assertEqual(inputs["pr-number"]["default"], "${{ github.event.pull_request.number }}")
        self.assertEqual(inputs["github-token"]["default"], "${{ github.token }}")

    def test_the_step_is_one_line_calling_the_script_with_inputs_through_env(self):
        step = self.data["runs"]["steps"][0]
        self.assertEqual(step["shell"], "bash")
        self.assertEqual(len(step["run"].splitlines()), 1)
        self.assertNotIn("inputs.", step["run"].replace("github.action_path", ""))
        self.assertIn("artifact_link.py", step["run"])
        self.assertEqual(step["env"]["ARTIFACT_URL"], "${{ inputs.url }}")
        self.assertEqual(step["env"]["GH_TOKEN"], "${{ inputs.github-token }}")


if __name__ == "__main__":
    unittest.main()
