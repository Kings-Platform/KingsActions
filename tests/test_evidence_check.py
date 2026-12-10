import json
import tempfile
import unittest
from pathlib import Path
from unittest import mock

from loader import load

ec = load("evidence-check/evidence_check.py")

DS = "11111111-2222-3333-4444-555555555555"
ID_A = "aaaaaaaabbbbccccddddeeeeeeeeeeee"
ID_B = "bbbbbbbbccccddddeeeeffffffffffff"
PR_URL = "https://github.com/org/repo/pull/7"


def config(**overrides):
    base = {
        "notion_token": "n", "github_token": "g", "repository": "org/repo", "data_source_id": DS,
        "check_name": "evidence-approved", "section": "Evidence", "status_property": "Status",
        "approved_status": "Approved", "pr_property": "", "skip_label": "no-evidence", "base": "", "skip_drafts": True,
    }
    return {**base, **overrides}


def page(status="Approved", kind="status", ds=DS, extra=None, title="Login flow"):
    props = {
        "Name": {"type": "title", "title": [{"plain_text": title}]},
        "Status": {"type": kind, kind: {"name": status}},
    }
    props.update(extra or {})
    return {"parent": {"type": "data_source_id", "data_source_id": ds}, "properties": props}


def pr(body, labels=(), number=7, sha="abc", draft=False):
    return {
        "number": number, "body": body, "html_url": f"https://github.com/org/repo/pull/{number}",
        "labels": [{"name": n} for n in labels], "head": {"sha": sha}, "draft": draft,
    }


def evaluator(pages, **overrides):
    ev = ec.Evaluator(config(**overrides))

    def fake(method, url, token, body=None, headers=None):
        page_id = url.rsplit("/", 1)[-1]
        if page_id not in pages:
            raise ec.HttpError(404, "missing")
        return pages[page_id]

    patcher = mock.patch.object(ec, "request", side_effect=fake)
    patcher.start()
    ev._patcher = patcher
    return ev


class ExtractionTests(unittest.TestCase):
    def ids(self, body, section="Evidence"):
        return ec.extract_page_ids(body, section)

    def test_links_with_and_without_dashes(self):
        body = (
            "## Evidence\n"
            "- [A](https://www.notion.so/Login-flow-aaaaaaaabbbbccccddddeeeeeeeeeeee)\n"
            "- https://app.notion.com/p/bbbbbbbb-cccc-dddd-eeee-ffffffffffff?pvs=4\n"
        )
        self.assertEqual(self.ids(body), [ID_A, ID_B])

    def test_duplicates_and_non_notion_links_are_ignored(self):
        body = (
            "## Evidence\nhttps://notion.so/aaaaaaaabbbbccccddddeeeeeeeeeeee "
            "https://notion.so/aaaaaaaabbbbccccddddeeeeeeeeeeee https://example.com/bbbbbbbbccccddddeeeeffffffffffff\n"
        )
        self.assertEqual(self.ids(body), [ID_A])

    def test_view_id_in_query_is_not_a_page(self):
        body = "## Evidence\nhttps://notion.so/ws/db?v=bbbbbbbbccccddddeeeeffffffffffff\n"
        self.assertEqual(self.ids(body), [])

    def test_only_the_section_counts(self):
        body = (
            "## Overview\nhttps://notion.so/bbbbbbbbccccddddeeeeffffffffffff\n"
            "## Evidence\nhttps://notion.so/aaaaaaaabbbbccccddddeeeeeeeeeeee\n"
            "## Notes\nhttps://notion.so/bbbbbbbbccccddddeeeeffffffffffff\n"
        )
        self.assertEqual(self.ids(body), [ID_A])

    def test_subheading_stays_inside_section(self):
        body = "# Evidence\n### Screens\nhttps://notion.so/aaaaaaaabbbbccccddddeeeeeeeeeeee\n"
        self.assertEqual(self.ids(body), [ID_A])

    def test_custom_heading_is_case_insensitive(self):
        body = "## evidencias\nhttps://notion.so/aaaaaaaabbbbccccddddeeeeeeeeeeee\n"
        self.assertEqual(self.ids(body, "Evidencias"), [ID_A])

    def test_missing_section_or_empty_body(self):
        self.assertEqual(self.ids("## Other\nhttps://notion.so/aaaaaaaabbbbccccddddeeeeeeeeeeee"), [])
        self.assertEqual(self.ids(None), [])


class EvaluatePageTests(unittest.TestCase):
    def run_one(self, notion_page, **overrides):
        ev = evaluator({ID_A: notion_page}, **overrides)
        self.addCleanup(ev._patcher.stop)
        return ev.evaluate_page(ID_A, PR_URL)

    def test_status_property_approved(self):
        row = self.run_one(page())
        self.assertTrue(row["ok"])
        self.assertEqual(row["title"], "Login flow")

    def test_select_property_approved(self):
        self.assertTrue(self.run_one(page(kind="select"))["ok"])

    def test_pending_is_not_ok(self):
        row = self.run_one(page(status="In review"))
        self.assertFalse(row["ok"])
        self.assertEqual(row["status"], "In review")

    def test_custom_approved_value(self):
        self.assertTrue(self.run_one(page(status="Aprovada"), approved_status="Aprovada")["ok"])

    def test_wrong_data_source(self):
        row = self.run_one(page(ds="99999999-0000-0000-0000-000000000000"))
        self.assertFalse(row["ok"])
        self.assertTrue(row["ignored"])
        self.assertIn("not in the evidence database", row["note"])

    def test_data_source_id_without_dashes_matches(self):
        self.assertTrue(self.run_one(page(), data_source_id=DS.replace("-", ""))["ok"])

    def test_missing_status_property(self):
        self.assertFalse(self.run_one(page(), status_property="Estado")["ok"])

    def test_page_not_found(self):
        ev = evaluator({})
        self.addCleanup(ev._patcher.stop)
        row = ev.evaluate_page(ID_A, PR_URL)
        self.assertFalse(row["ok"])
        self.assertTrue(row["ignored"])
        self.assertIn("not found", row["note"])

    def test_server_error_is_not_ignored(self):
        ev = evaluator({})
        self.addCleanup(ev._patcher.stop)
        ec.request.side_effect = ec.HttpError(500, "boom")
        row = ev.evaluate_page(ID_A, PR_URL)
        self.assertFalse(row["ok"])
        self.assertFalse(row["ignored"])

    def test_unique_id_is_shown_before_the_title(self):
        extra = {"ID": {"type": "unique_id", "unique_id": {"prefix": "EVD", "number": 7}}}
        self.assertEqual(self.run_one(page(extra=extra))["title"], "EVD-7 — Login flow")

    def test_unique_id_without_prefix(self):
        extra = {"ID": {"type": "unique_id", "unique_id": {"prefix": None, "number": 7}}}
        self.assertEqual(self.run_one(page(extra=extra))["title"], "7 — Login flow")

    def test_pr_property_matches_rich_text(self):
        extra = {"PR": {"type": "rich_text", "rich_text": [{"plain_text": PR_URL, "href": None}]}}
        self.assertTrue(self.run_one(page(extra=extra), pr_property="PR")["ok"])

    def test_pr_property_matches_url_type(self):
        extra = {"PR": {"type": "url", "url": PR_URL + "/"}}
        self.assertTrue(self.run_one(page(extra=extra), pr_property="PR")["ok"])

    def test_pr_property_points_to_another_pr(self):
        extra = {"PR": {"type": "url", "url": "https://github.com/org/repo/pull/8"}}
        row = self.run_one(page(extra=extra), pr_property="PR")
        self.assertFalse(row["ok"])

    def test_pr_property_unreadable_is_skipped_with_warning(self):
        for extra in ({"PR": {"type": "relation", "relation": []}}, {"PR": {"type": "unsupported", "unsupported": {}}}, {}):
            with self.subTest(extra=extra), mock.patch("builtins.print") as printed:
                row = self.run_one(page(extra=extra), pr_property="PR")
                self.assertTrue(row["ok"])
                self.assertIn("::warning", printed.call_args[0][0])


class EvaluatePrTests(unittest.TestCase):
    def evaluate(self, pull, pages, **overrides):
        ev = evaluator(pages, **overrides)
        self.addCleanup(ev._patcher.stop)
        return ev.evaluate_pr(pull)

    def test_skip_label(self):
        self.assertEqual(self.evaluate(pr("", ["no-evidence"]), {}), ("success", "Check skipped by label."))

    def test_no_link_fails(self):
        conclusion, summary = self.evaluate(pr("## Evidence\nnothing"), {})
        self.assertEqual(conclusion, "failure")
        self.assertIn("No Notion evidence link", summary)

    def test_all_approved(self):
        body = "## Evidence\nhttps://notion.so/aaaaaaaabbbbccccddddeeeeeeeeeeee\nhttps://notion.so/bbbbbbbbccccddddeeeeffffffffffff"
        conclusion, summary = self.evaluate(pr(body), {ID_A: page(), ID_B: page(title="Other")})
        self.assertEqual(conclusion, "success")
        self.assertIn("| Login flow (`%s`) | Approved | yes |" % ID_A, summary)

    def test_one_pending_fails(self):
        body = "## Evidence\nhttps://notion.so/aaaaaaaabbbbccccddddeeeeeeeeeeee\nhttps://notion.so/bbbbbbbbccccddddeeeeffffffffffff"
        conclusion, summary = self.evaluate(pr(body), {ID_A: page(), ID_B: page(status="Draft")})
        self.assertEqual(conclusion, "failure")
        self.assertIn("| no |", summary)

    def test_ignored_link_next_to_approved_evidence_succeeds(self):
        body = "## Evidence\nhttps://notion.so/aaaaaaaabbbbccccddddeeeeeeeeeeee\nhttps://notion.so/bbbbbbbbccccddddeeeeffffffffffff"
        card = page(ds="99999999-0000-0000-0000-000000000000", title="Task card")
        conclusion, summary = self.evaluate(pr(body), {ID_A: page(), ID_B: card})
        self.assertEqual(conclusion, "success")
        self.assertIn("Ignored (not an evidence)", summary)
        self.assertIn("Task card", summary)
        self.assertNotIn("| Task card", summary)

    def test_unreadable_link_next_to_approved_evidence_succeeds(self):
        body = "## Evidence\nhttps://notion.so/aaaaaaaabbbbccccddddeeeeeeeeeeee\nhttps://notion.so/bbbbbbbbccccddddeeeeffffffffffff"
        with mock.patch("builtins.print") as printed:
            conclusion, summary = self.evaluate(pr(body), {ID_A: page()})
        self.assertEqual(conclusion, "success")
        self.assertIn("Ignored (not an evidence)", summary)
        self.assertIn("::warning", printed.call_args[0][0])

    def test_only_ignored_links_fail(self):
        body = "## Evidence\nhttps://notion.so/bbbbbbbbccccddddeeeeffffffffffff"
        conclusion, summary = self.evaluate(pr(body), {})
        self.assertEqual(conclusion, "failure")
        self.assertIn("No evidence found", summary)
        self.assertIn("Ignored (not an evidence)", summary)

    def test_pending_evidence_still_fails_with_ignored_link(self):
        body = "## Evidence\nhttps://notion.so/aaaaaaaabbbbccccddddeeeeeeeeeeee\nhttps://notion.so/bbbbbbbbccccddddeeeeffffffffffff"
        conclusion, _ = self.evaluate(pr(body), {ID_A: page(status="Draft")})
        self.assertEqual(conclusion, "failure")


class CheckRunTests(unittest.TestCase):
    def test_payload(self):
        payload = ec.check_run_payload("evidence-approved", "abc", "success", "x" * 70000)
        self.assertEqual(payload["head_sha"], "abc")
        self.assertEqual(payload["status"], "completed")
        self.assertEqual(payload["conclusion"], "success")
        self.assertLessEqual(len(payload["output"]["summary"]), ec.SUMMARY_LIMIT)

    def test_pipe_in_title_is_escaped(self):
        table = ec.render_table([{"id": "i", "title": "a|b", "status": "Approved", "note": "", "ok": True}])
        self.assertIn("a\\|b", table)


class RunTests(unittest.TestCase):
    BODY = "## Evidence\nhttps://notion.so/aaaaaaaabbbbccccddddeeeeeeeeeeee"

    def fake_api(self, open_prs, notion_pages, posted):
        def fake(method, url, token, body=None, headers=None):
            if "api.notion.com" in url:
                return notion_pages[url.rsplit("/", 1)[-1]]
            if method == "POST":
                posted.append(body)
                return {}
            self.assertIn("/repos/org/repo/pulls", url)
            return open_prs
        return fake

    def test_pr_mode_reads_the_event_payload(self):
        posted = []
        with tempfile.TemporaryDirectory() as tmp:
            event = Path(tmp) / "event.json"
            event.write_text(json.dumps({"pull_request": pr(self.BODY, sha="sha1")}))
            with mock.patch.object(ec, "request", self.fake_api([], {ID_A: page()}, posted)):
                self.assertEqual(ec.run(config(), "pull_request", str(event)), 0)
        self.assertEqual([(p["head_sha"], p["conclusion"]) for p in posted], [("sha1", "success")])

    def test_sweep_publishes_one_check_per_open_pr(self):
        posted = []
        open_prs = [pr(self.BODY, number=1, sha="s1"), pr("", number=2, sha="s2"), pr("", ["no-evidence"], number=3, sha="s3")]
        for event in ("schedule", "workflow_dispatch"):
            posted.clear()
            with mock.patch.object(ec, "request", self.fake_api(open_prs, {ID_A: page(status="Draft")}, posted)):
                self.assertEqual(ec.run(config(), event, ""), 0)
            self.assertEqual([(p["head_sha"], p["conclusion"]) for p in posted],
                             [("s1", "failure"), ("s2", "failure"), ("s3", "success")])

    def test_sweep_passes_base_filter(self):
        with mock.patch.object(ec, "request", return_value=[]) as req:
            ec.run(config(base="main"), "schedule", "")
        self.assertIn("base=main", req.call_args[0][1])

    def test_sweep_keeps_going_when_one_check_run_fails(self):
        calls = []

        def fake(method, url, token, body=None, headers=None):
            if method == "GET":
                return [pr("", ["no-evidence"], number=1, sha="s1"), pr("", ["no-evidence"], number=2, sha="s2")]
            calls.append(body["head_sha"])
            if body["head_sha"] == "s1":
                raise ec.HttpError(403, "forbidden")
            return {}

        with mock.patch.object(ec, "request", fake), mock.patch("sys.stderr"):
            self.assertEqual(ec.run(config(), "schedule", ""), 1)
        self.assertEqual(calls, ["s1", "s2"])

    def test_draft_in_pr_mode_is_neutral_without_notion_calls(self):
        posted, notion = [], mock.Mock()

        def fake(method, url, token, body=None, headers=None):
            if "api.notion.com" in url:
                return notion()
            posted.append(body)
            return {}

        with tempfile.TemporaryDirectory() as tmp:
            event = Path(tmp) / "event.json"
            event.write_text(json.dumps({"pull_request": pr(self.BODY, sha="sha1", draft=True)}))
            with mock.patch.object(ec, "request", fake):
                self.assertEqual(ec.run(config(), "pull_request", str(event)), 0)
        notion.assert_not_called()
        self.assertEqual([(p["head_sha"], p["conclusion"]) for p in posted], [("sha1", "neutral")])
        self.assertEqual(posted[0]["output"]["title"], "Draft — not evaluated")
        self.assertIn("ready for review", posted[0]["output"]["summary"])

    def test_sweep_with_mixed_draft_and_ready_prs(self):
        posted = []
        open_prs = [pr(self.BODY, number=1, sha="s1", draft=True), pr(self.BODY, number=2, sha="s2"),
                    pr("", number=3, sha="s3", draft=True)]
        with mock.patch.object(ec, "request", self.fake_api(open_prs, {ID_A: page()}, posted)):
            self.assertEqual(ec.run(config(), "schedule", ""), 0)
        self.assertEqual([(p["head_sha"], p["conclusion"]) for p in posted],
                         [("s1", "neutral"), ("s2", "success"), ("s3", "neutral")])

    def test_skip_drafts_false_evaluates_drafts(self):
        posted = []
        with mock.patch.object(ec, "request", self.fake_api([pr(self.BODY, sha="s1", draft=True)], {ID_A: page()}, posted)):
            self.assertEqual(ec.run(config(skip_drafts=False), "schedule", ""), 0)
        self.assertEqual([(p["head_sha"], p["conclusion"]) for p in posted], [("s1", "success")])

    def test_unsupported_event(self):
        with mock.patch("sys.stderr"):
            self.assertEqual(ec.run(config(), "push", ""), 1)

    def test_notion_page_is_fetched_once_per_run(self):
        posted = []
        notion = mock.Mock(return_value=page())
        open_prs = [pr(self.BODY, number=1), pr(self.BODY, number=2)]

        def fake(method, url, token, body=None, headers=None):
            if "api.notion.com" in url:
                return notion()
            return posted.append(body) or {} if method == "POST" else open_prs

        with mock.patch.object(ec, "request", fake):
            ec.run(config(), "schedule", "")
        self.assertEqual(notion.call_count, 1)


if __name__ == "__main__":
    unittest.main()
