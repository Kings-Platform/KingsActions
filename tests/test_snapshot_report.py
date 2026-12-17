import contextlib
import io
import json
import tempfile
import unittest
from pathlib import Path

from loader import load

report = load("snapshot-report/snapshot_report.py")


def story(story_id, status, **paths):
    return {"id": story_id, "status": status, **paths}


def write_report(directory, stories, version=1):
    path = Path(directory) / "snapshot-report.json"
    path.write_text(json.dumps({"version": version, "baselines": "tests/snapshots", "stories": stories}))
    return str(path)


class LoadReportTests(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.dir = tmp.name

    def test_reads_stories_and_normalizes_windows_paths(self):
        path = write_report(self.dir, [story("ds_button/primary", "changed", expected="a\\b.png", obtained="c.png", diff="d.png")])
        loaded = report.load_report(path)
        self.assertEqual(loaded["stories"][0]["expected"], "a/b.png")
        self.assertEqual(loaded["baselines"], "tests/snapshots")

    def test_missing_file_is_a_report_error(self):
        with self.assertRaisesRegex(report.ReportError, "not found"):
            report.load_report(str(Path(self.dir) / "nope.json"))

    def test_rejects_wrong_version_status_id_and_paths(self):
        cases = {
            "version": write_report(self.dir, [], version=2),
            "status": write_report(self.dir, [story("a", "weird")]),
            "id": write_report(self.dir, [story("a b; rm", "same")]),
            "dotdot id": write_report(self.dir, [story("a/../b", "same")]),
            "escaping path": write_report(self.dir, [story("a", "new", obtained="../x.png")]),
            "absolute path": write_report(self.dir, [story("a", "new", obtained="/etc/x.png")]),
            "drive path": write_report(self.dir, [story("a", "new", obtained="C:/x.png")]),
        }
        for name, path in cases.items():
            with self.subTest(case=name), self.assertRaises(report.ReportError):
                report.load_report(path)

    def test_invalid_json(self):
        path = Path(self.dir) / "r.json"
        path.write_text("{")
        with self.assertRaisesRegex(report.ReportError, "not valid JSON"):
            report.load_report(str(path))


class ClassifyTests(unittest.TestCase):
    def groups(self, *pairs):
        return report.classify({"stories": [story(i, s) for i, s in pairs]})

    def test_all_same(self):
        self.assertEqual(report.outcome(self.groups(("a", "same"), ("b", "same"))), "same")

    def test_empty_report_is_same(self):
        self.assertEqual(report.outcome(self.groups()), "same")

    def test_only_new(self):
        groups = self.groups(("a", "same"), ("b", "new"))
        self.assertEqual(report.outcome(groups), "new")
        self.assertEqual(report.ids_of(groups["new"]), ["b"])

    def test_changed_or_error_wins_over_new(self):
        for status in ("changed", "error"):
            with self.subTest(status=status):
                self.assertEqual(report.outcome(self.groups(("a", "new"), ("b", status))), "changed")

    def test_artifact_paths_skip_same_stories(self):
        groups = report.classify({"stories": [story("a", "same", obtained="s.png"), story("b", "changed", expected="e.png", diff="d.png")]})
        self.assertEqual(report.artifact_paths(groups), ["d.png", "e.png"])


class CommentTests(unittest.TestCase):
    def changes(self):
        groups = report.classify({"stories": [story("ds/a", "changed"), story("ds/b", "new"), story("ds/c", "error")]})
        urls = {"ds/a": {"expected": "http://x/e.png", "obtained": "http://x/o.png", "diff": "http://x/d.png"}}
        return report.render_changes(groups, urls, "http://run")

    def test_changes_comment_has_marker_checkbox_and_ids(self):
        body = self.changes()
        self.assertTrue(report.is_sticky(body))
        self.assertFalse(report.checkbox_checked(body))
        self.assertTrue(report.has_pending_checkbox(body))
        self.assertEqual(report.parse_marker_ids(body), ["ds/a", "ds/c", "ds/b"])
        self.assertIn("![expected](http://x/e.png)", body)

    def test_ticking_the_box_is_detected(self):
        ticked = self.changes().replace("- [ ] Aceitar", "- [x] Aceitar")
        self.assertTrue(report.checkbox_checked(ticked))
        self.assertFalse(report.has_pending_checkbox(ticked))
        self.assertTrue(report.checkbox_checked(self.changes().replace("- [ ] Aceitar", "- [X] Aceitar")))

    def test_marker_ids_drop_unsafe_values(self):
        self.assertEqual(report.parse_marker_ids("<!-- snapshot-ids: a, b;rm ,c/d -->"), ["a", "c/d"])
        self.assertEqual(report.parse_marker_ids("no marker"), [])
        self.assertEqual(report.parse_marker_ids("<!-- snapshot-ids:  -->"), [])

    def test_long_lists_are_truncated(self):
        stories = [story(f"s{i}", "changed") for i in range(report.MAX_STORIES_SHOWN + 5)]
        body = report.render_changes(report.classify({"stories": stories}), {}, "http://run")
        self.assertIn("e mais 5", body)
        self.assertEqual(len(report.parse_marker_ids(body)), len(stories))

    def test_new_comment_has_no_checkbox(self):
        body = report.render_new(report.classify({"stories": [story("a", "new")]}), {}, "http://run")
        self.assertTrue(report.is_sticky(body))
        self.assertIn("Novos (1)", body)
        self.assertFalse(report.has_pending_checkbox(body))

    def test_round_line_links_the_short_sha_in_sao_paulo_time(self):
        from datetime import datetime, timezone
        line = report.render_round("f65edbc1234", "http://c/f65edbc1234", datetime(2026, 12, 17, 9, 57, tzinfo=timezone.utc))
        self.assertEqual(line, "Rodada de [`f65edbc`](http://c/f65edbc1234), 17/12 06:57")
        self.assertEqual(report.render_round("", "http://c/", datetime.now(timezone.utc)), "")

    def test_every_published_comment_shows_its_round(self):
        groups = report.classify({"stories": [story("a", "changed")]})
        new = report.classify({"stories": [story("a", "new")]})
        for body in (report.render_changes(groups, {}, "http://run", "Rodada X"),
                     report.render_new(new, {}, "http://run", "Rodada X"), report.render_clean("Rodada X")):
            self.assertIn("\nRodada X\n", body)
            self.assertTrue(body.startswith(report.MARKER))

    def test_a_new_run_resets_a_ticked_box(self):
        # The comment is rebuilt on every push, so a tick given to older images never carries over.
        self.assertTrue(report.has_pending_checkbox(self.changes()))
        self.assertFalse(report.checkbox_checked(self.changes()))

    def test_accepted_comment(self):
        body = report.render_accepted(["a", "b"], "0123456789abc")
        self.assertIn("aceitas no commit 0123456", body)
        self.assertTrue(report.is_sticky(body))
        self.assertEqual(report.parse_marker_ids(body), [])
        self.assertFalse(report.has_pending_checkbox(body))


class GuardTests(unittest.TestCase):
    STICKY = "<!-- ui-snapshot -->\n- [x] Aceitar as alterações acima <!-- snapshot-ids: a,b -->"
    PREVIOUS = "<!-- ui-snapshot -->\n- [ ] Aceitar as alterações acima <!-- snapshot-ids: a,b -->"

    def comment(self, **override):
        args = dict(event_name="issue_comment", permission="write", sticky_body=self.STICKY, sticky_is_bot=True,
                    previous_body=self.PREVIOUS, head_repo="o/r", repo="o/r", head_branch="feat/x")
        return report.decide(**{**args, **override})

    def label(self, **override):
        args = dict(event_name="pull_request", permission="maintain", label="snapshots:accept", sticky_body=self.PREVIOUS,
                    sticky_is_bot=True, head_repo="o/r", repo="o/r", head_branch="feat/x")
        return report.decide(**{**args, **override})

    def test_ticked_checkbox_by_a_writer_is_allowed(self):
        self.assertEqual(self.comment(), {"allowed": True, "reason": "", "mode": "ids", "ids": ["a", "b"]})

    def test_roles(self):
        for role, allowed in (("admin", True), ("maintain", True), ("write", True), ("triage", False), ("read", False), ("none", False), ("", False)):
            with self.subTest(role=role):
                self.assertEqual(self.comment(permission=role)["allowed"], allowed)

    def test_comment_must_be_the_bots_sticky_comment(self):
        self.assertFalse(self.comment(sticky_is_bot=False)["allowed"])
        self.assertFalse(self.comment(sticky_body=self.STICKY.replace("<!-- ui-snapshot -->", ""))["allowed"])

    def test_checkbox_must_be_checked_and_just_ticked(self):
        self.assertFalse(self.comment(sticky_body=self.PREVIOUS)["allowed"])
        self.assertFalse(self.comment(previous_body=self.STICKY)["allowed"])

    def test_comment_without_ids_is_rejected(self):
        self.assertFalse(self.comment(sticky_body="<!-- ui-snapshot -->\n- [x] Aceitar as alterações acima")["allowed"])

    def test_forks_are_rejected(self):
        self.assertFalse(self.comment(head_repo="someone/r")["allowed"])
        self.assertFalse(self.comment(head_repo="")["allowed"])

    def test_protected_branches_are_rejected(self):
        for branch, allowed in (("main", False), ("develop", False), ("epic/ui", False), ("epic/a/b", False), ("feat/epic", True), ("mainline", True)):
            with self.subTest(branch=branch):
                self.assertEqual(self.comment(head_branch=branch)["allowed"], allowed)

    def test_accept_label_takes_the_ids_from_the_sticky_comment(self):
        self.assertEqual(self.label(), {"allowed": True, "reason": "", "mode": "ids", "ids": ["a", "b"]})
        self.assertFalse(self.label(sticky_is_bot=False)["allowed"])
        self.assertFalse(self.label(sticky_body="")["allowed"])

    def test_all_label_needs_no_comment(self):
        decision = self.label(label="snapshots:all", sticky_body="", sticky_is_bot=False)
        self.assertEqual((decision["allowed"], decision["mode"], decision["ids"]), (True, "all", []))

    def test_all_label_still_checks_actor_and_branch(self):
        self.assertFalse(self.label(label="snapshots:all", permission="read")["allowed"])
        self.assertFalse(self.label(label="snapshots:all", head_branch="main")["allowed"])

    def test_other_labels_are_ignored(self):
        self.assertFalse(self.label(label="bug")["allowed"])


class PendingModeTests(unittest.TestCase):
    def test_fails_and_tells_how_to_accept(self):
        with contextlib.redirect_stdout(io.StringIO()) as out:
            code = report.main(["snapshot_report.py", "pending"])
        self.assertEqual(code, 1)
        self.assertIn("::error::UI snapshots differ from the baselines", out.getvalue())
        self.assertIn("snapshots:accept", out.getvalue())


class GhTests(unittest.TestCase):
    def test_gh_output_is_decoded_as_utf8(self):
        from unittest import mock
        done = mock.Mock(stdout='{"body": "altera\u00e7\u00f5es"}')
        with mock.patch.object(report.subprocess, "run", return_value=done) as run:
            self.assertEqual(report.gh("x")["body"], "altera\u00e7\u00f5es")
        self.assertEqual(run.call_args.kwargs["encoding"], "utf-8")



class PublishSameTests(unittest.TestCase):
    def publish(self, sticky_body):
        from unittest import mock
        with tempfile.TemporaryDirectory() as directory:
            env = {"GITHUB_REPOSITORY": "o/r", "PR_NUMBER": "1", "GH_TOKEN": "t",
                   "REPORT": write_report(directory, [story("a", "same")])}
            sticky = {"id": 9, "body": sticky_body} if sticky_body is not None else None
            with mock.patch.dict(report.os.environ, env), \
                 mock.patch.object(report, "current_round", return_value="Rodada nova"), \
                 mock.patch.object(report, "find_sticky", return_value=sticky), \
                 mock.patch.object(report, "gh") as gh:
                self.assertEqual(report.mode_publish(), 0)
        return gh

    def test_a_passing_round_rewrites_an_older_comment(self):
        for old in (report.render_clean("Rodada velha"), report.render_accepted(["a"], "0123456789")):
            gh = self.publish(old)
            self.assertEqual(gh.call_args.kwargs["body"]["body"], report.render_clean("Rodada nova"))

    def test_same_text_or_no_comment_makes_no_call(self):
        self.assertFalse(self.publish(report.render_clean("Rodada nova")).called)
        self.assertFalse(self.publish(None).called)

if __name__ == "__main__":
    unittest.main()

