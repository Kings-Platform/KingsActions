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
        "workflow_ref": "org/repo/.github/workflows/pre-merge.yml@refs/heads/main", "rerun_workflow": "",
        "section": "Evidence", "status_property": "Status", "approved_status": "Approved", "pr_property": "",
        "skip_label": "no-evidence", "base": "", "skip_drafts": True, "require_evidence": False,
    }
    return {**base, **overrides}


def page(status="Approved", kind="status", ds=DS, extra=None, title="Login flow"):
    props = {
        "Name": {"type": "title", "title": [{"plain_text": title}]},
        "Status": {"type": kind, kind: {"name": status}},
    }
    props.update(extra or {})
    return {"parent": {"type": "data_source_id", "data_source_id": ds}, "properties": props}


def pr(body, labels=(), number=7, sha="abc", draft=False, repo="org/repo"):
    return {
        "number": number, "body": body, "html_url": f"https://github.com/org/repo/pull/{number}",
        "labels": [{"name": n} for n in labels], "head": {"sha": sha, "repo": {"full_name": repo}}, "draft": draft,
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

    def test_service_errors_are_raised_not_treated_as_not_approved(self):
        for status in (500, 429, 0):
            with self.subTest(status=status):
                ev = evaluator({})
                self.addCleanup(ev._patcher.stop)
                ec.request.side_effect = ec.HttpError(status, "boom")
                with self.assertRaises(ec.HttpError):
                    ev.evaluate_page(ID_A, PR_URL)

    def test_unauthorized_token_has_an_explicit_message(self):
        ev = evaluator({})
        self.addCleanup(ev._patcher.stop)
        ec.request.side_effect = ec.HttpError(401, "unauthorized")
        with self.assertRaisesRegex(ec.HttpError, "rejected the token"):
            ev.evaluate_page(ID_A, PR_URL)

    def test_ignored_row_shows_the_id_only(self):
        row = self.run_one(page(ds="99999999-0000-0000-0000-000000000000", title="Secret card"))
        self.assertEqual(row["title"], ID_A)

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

    def test_pr_property_does_not_match_a_longer_pr_number(self):
        for kind, value in (("rich_text", [{"plain_text": PR_URL + "7", "href": None}]),
                            ("rich_text", [{"plain_text": "x", "href": PR_URL + "0"}])):
            with self.subTest(value=value):
                row = self.run_one(page(extra={"PR": {"type": kind, kind: value}}), pr_property="PR")
                self.assertFalse(row["ok"])

    def test_pr_property_matches_inside_text_and_followed_by_a_path(self):
        extra = {"PR": {"type": "rich_text", "rich_text": [{"plain_text": f"see {PR_URL}/files.", "href": None}]}}
        self.assertTrue(self.run_one(page(extra=extra), pr_property="PR")["ok"])

    def test_pr_property_unreadable_is_not_approved(self):
        for extra in ({"PR": {"type": "relation", "relation": []}}, {"PR": {"type": "unsupported", "unsupported": {}}}, {}):
            with self.subTest(extra=extra):
                row = self.run_one(page(extra=extra), pr_property="PR")
                self.assertFalse(row["ok"])
                self.assertFalse(row["ignored"])
                self.assertIn("not readable", row["note"])


class EvaluatePrTests(unittest.TestCase):
    TWO = "## Evidence\nhttps://notion.so/aaaaaaaabbbbccccddddeeeeeeeeeeee\nhttps://notion.so/bbbbbbbbccccddddeeeeffffffffffff"

    def evaluate(self, pull, pages, **overrides):
        ev = evaluator(pages, **overrides)
        self.addCleanup(ev._patcher.stop)
        return ev.evaluate_pr(pull)

    def test_skip_label(self):
        self.assertEqual(self.evaluate(pr("", ["no-evidence"]), {}), ("pass", "Check skipped by label."))

    def test_no_link_passes_by_default(self):
        state, summary = self.evaluate(pr("## Evidence\nnothing"), {})
        self.assertEqual(state, "pass")
        self.assertIn("nothing to check", summary)

    def test_no_section_passes_by_default(self):
        self.assertEqual(self.evaluate(pr(""), {})[0], "pass")

    def test_no_link_fails_when_evidence_is_required(self):
        state, summary = self.evaluate(pr("## Evidence\nnothing"), {}, require_evidence=True)
        self.assertEqual(state, "fail")
        self.assertIn("No Notion evidence link", summary)

    def test_draft_is_not_evaluated(self):
        self.assertEqual(self.evaluate(pr(self.TWO, draft=True), {})[0], "draft")

    def test_draft_is_evaluated_when_skip_drafts_is_off(self):
        self.assertEqual(self.evaluate(pr(self.TWO, draft=True), {ID_A: page(), ID_B: page()}, skip_drafts=False)[0], "pass")

    def test_all_approved(self):
        state, summary = self.evaluate(pr(self.TWO), {ID_A: page(), ID_B: page(title="Other")})
        self.assertEqual(state, "pass")
        self.assertIn("| Login flow (`%s`) | Approved | yes |" % ID_A, summary)

    def test_one_pending_fails(self):
        state, summary = self.evaluate(pr(self.TWO), {ID_A: page(), ID_B: page(status="Draft")})
        self.assertEqual(state, "fail")
        self.assertIn("| no |", summary)

    def test_ignored_link_next_to_approved_evidence_passes(self):
        card = page(ds="99999999-0000-0000-0000-000000000000", title="Task card")
        state, summary = self.evaluate(pr(self.TWO), {ID_A: page(), ID_B: card})
        self.assertEqual(state, "pass")
        self.assertIn("Ignored (not an evidence)", summary)
        self.assertNotIn("Task card", summary)

    def test_unreadable_link_next_to_approved_evidence_passes(self):
        with mock.patch("builtins.print") as printed:
            state, summary = self.evaluate(pr(self.TWO), {ID_A: page()})
        self.assertEqual(state, "pass")
        self.assertIn("Ignored (not an evidence)", summary)
        self.assertIn("::warning", printed.call_args[0][0])

    def test_only_ignored_links_pass_by_default_and_fail_when_required(self):
        body = "## Evidence\nhttps://notion.so/bbbbbbbbccccddddeeeeffffffffffff"
        state, summary = self.evaluate(pr(body), {})
        self.assertEqual(state, "pass")
        self.assertIn("Ignored (not an evidence)", summary)
        state, summary = self.evaluate(pr(body), {}, require_evidence=True)
        self.assertEqual(state, "fail")
        self.assertIn("No evidence found", summary)

    def test_pending_evidence_still_fails_with_ignored_link(self):
        state, _ = self.evaluate(pr(self.TWO), {ID_A: page(status="Draft")})
        self.assertEqual(state, "fail")

    def test_pipe_in_title_is_escaped(self):
        table = ec.render_table([{"id": "i", "title": "a|b", "status": "Approved", "note": "", "ok": True}])
        self.assertIn("a\\|b", table)


class WorkflowFileTests(unittest.TestCase):
    def test_from_the_workflow_ref(self):
        self.assertEqual(ec.workflow_file("org/repo/.github/workflows/pre-merge.yml@refs/heads/main"), "pre-merge.yml")

    def test_override_wins_with_or_without_the_folder(self):
        ref = "org/repo/.github/workflows/pre-merge.yml@refs/heads/main"
        self.assertEqual(ec.workflow_file(ref, "gate.yml"), "gate.yml")
        self.assertEqual(ec.workflow_file(ref, ".github/workflows/gate.yml"), "gate.yml")


class FakeGitHub:
    """Routes the GitHub and Notion calls of a run; records the re-runs."""

    def __init__(self, prs, runs=None, notion=None, rerun_error=None):
        self.prs, self.runs, self.notion = prs, runs or {}, notion or {}
        self.rerun_error, self.reruns, self.run_queries = rerun_error, [], []

    def __call__(self, method, url, token, body=None, headers=None):
        if "api.notion.com" in url:
            return self.notion[url.rsplit("/", 1)[-1]]
        if method == "POST":
            self.reruns.append(url)
            if self.rerun_error:
                raise self.rerun_error
            return {}
        if "/actions/workflows/" in url:
            self.run_queries.append(url)
            sha = url.split("head_sha=")[1].split("&")[0]
            found = self.runs.get(sha, [])
            return {"workflow_runs": found if isinstance(found, list) else [found]}
        if "/pulls/" in url:
            return next(p for p in self.prs if url.endswith(f"/pulls/{p['number']}"))
        assert "/repos/org/repo/pulls?" in url, url
        return self.prs


def run_of(conclusion="failure", status="completed", run_id=100):
    return {"id": run_id, "status": status, "conclusion": conclusion}


BODY = "## Evidence\nhttps://notion.so/aaaaaaaabbbbccccddddeeeeeeeeeeee"


class PullRequestModeTests(unittest.TestCase):
    def run_pr(self, pull, notion=None, **overrides):
        fake = FakeGitHub([pull], notion=notion or {ID_A: page()})
        with tempfile.TemporaryDirectory() as tmp:
            event = Path(tmp) / "event.json"
            event.write_text(json.dumps({"pull_request": {"number": pull["number"], "body": "stale"}}))
            summary = Path(tmp) / "summary.md"
            with mock.patch.object(ec, "request", fake), mock.patch.dict("os.environ", {"GITHUB_STEP_SUMMARY": str(summary)}), \
                    mock.patch("builtins.print") as printed, mock.patch("sys.stderr"):
                code = ec.run(config(**overrides), "pull_request", str(event))
            text = summary.read_text() if summary.exists() else ""
        return code, text, [c.args[0] for c in printed.call_args_list]

    def test_approved_exits_zero_and_writes_the_table(self):
        code, summary, _ = self.run_pr(pr(BODY))
        self.assertEqual(code, 0)
        self.assertIn("| Login flow", summary)

    def test_pending_exits_one_with_an_error_annotation(self):
        code, summary, _ = self.run_pr(pr(BODY), notion={ID_A: page(status="In review")})
        self.assertEqual(code, 1)
        self.assertIn("| no |", summary)

    def test_reads_the_current_pr_not_the_event_snapshot(self):
        code, _, _ = self.run_pr(pr("## Evidence\nnothing"), require_evidence=True)
        self.assertEqual(code, 1)

    def test_no_evidence_passes_unless_required(self):
        self.assertEqual(self.run_pr(pr(""))[0], 0)
        self.assertEqual(self.run_pr(pr(""), require_evidence=True)[0], 1)

    def test_skip_label_passes(self):
        self.assertEqual(self.run_pr(pr(BODY, ["no-evidence"]), notion={})[0], 0)

    def test_draft_passes_with_a_notice_and_no_notion_call(self):
        code, _, printed = self.run_pr(pr(BODY, draft=True), notion={})
        self.assertEqual(code, 0)
        self.assertTrue(any(line.startswith("::notice") for line in printed))

    def test_notion_outage_is_a_job_error_not_a_verdict(self):
        pull = pr(BODY)

        def fake(method, url, token, body=None, headers=None):
            if "api.notion.com" in url:
                raise ec.HttpError(503, "down")
            return pull

        with tempfile.TemporaryDirectory() as tmp, mock.patch.object(ec, "request", fake), \
                mock.patch("builtins.print") as printed:
            event = Path(tmp) / "event.json"
            event.write_text(json.dumps({"pull_request": {"number": 7}}))
            self.assertEqual(ec.run(config(), "pull_request", str(event)), 1)
        self.assertTrue(any("service error" in c.args[0] for c in printed.call_args_list))

    def test_unsupported_event(self):
        with mock.patch("sys.stderr"):
            self.assertEqual(ec.run(config(), "push", ""), 1)


class RequestTests(unittest.TestCase):
    def call(self, side_effects):
        with mock.patch.object(ec.urllib.request, "urlopen", side_effect=side_effects), mock.patch.object(ec.time, "sleep"):
            return ec.request("GET", "https://x", "t")

    def http_error(self, code):
        return ec.urllib.error.HTTPError("https://x", code, "err", {}, None)

    def test_retries_5xx_then_succeeds(self):
        ok = mock.MagicMock()
        ok.__enter__.return_value.read.return_value = b'{"a": 1}'
        self.assertEqual(self.call([self.http_error(502), ok]), {"a": 1})

    def test_5xx_after_retries_raises(self):
        with self.assertRaises(ec.HttpError) as ctx:
            self.call([self.http_error(500)] * 3)
        self.assertEqual(ctx.exception.status, 500)

    def test_rate_limit_after_retries_raises(self):
        with self.assertRaises(ec.HttpError) as ctx:
            self.call([self.http_error(429)] * 3)
        self.assertEqual(ctx.exception.status, 429)

    def test_network_errors_and_timeouts_raise_status_zero(self):
        for error in (ec.urllib.error.URLError("dns"), TimeoutError("slow")):
            with self.subTest(error=error), self.assertRaises(ec.HttpError) as ctx:
                self.call([error] * 3)
            self.assertEqual(ctx.exception.status, 0)

    def test_4xx_is_not_retried(self):
        with mock.patch.object(ec.urllib.request, "urlopen", side_effect=self.http_error(404)) as urlopen, \
                mock.patch.object(ec.time, "sleep"), self.assertRaises(ec.HttpError):
            ec.request("GET", "https://x", "t")
        self.assertEqual(urlopen.call_count, 1)


class SweepTests(unittest.TestCase):
    def sweep(self, prs, runs=None, notion=None, rerun_error=None, **overrides):
        fake = FakeGitHub(prs, runs, notion if notion is not None else {ID_A: page()}, rerun_error)
        with mock.patch.object(ec, "request", fake), mock.patch("builtins.print"), mock.patch("sys.stderr"):
            code = ec.run(config(**overrides), "workflow_dispatch", "")
        return code, fake

    def test_reruns_a_failed_run_whose_evidence_is_now_approved(self):
        code, fake = self.sweep([pr(BODY, sha="s1")], {"s1": run_of("failure", run_id=55)})
        self.assertEqual(code, 0)
        self.assertEqual(len(fake.reruns), 1)
        self.assertTrue(fake.reruns[0].endswith("/actions/runs/55/rerun"))

    def test_reruns_a_green_run_whose_evidence_is_no_longer_approved(self):
        _, fake = self.sweep([pr(BODY, sha="s1")], {"s1": run_of("success")}, notion={ID_A: page(status="In review")})
        self.assertEqual(len(fake.reruns), 1)

    def test_leaves_runs_that_are_already_current(self):
        _, fake = self.sweep([pr(BODY, number=1, sha="s1"), pr(BODY, number=2, sha="s2")],
                             {"s1": run_of("success"), "s2": run_of("failure")}, notion={ID_A: page()})
        self.assertEqual(len(fake.reruns), 1)

    def test_reruns_every_stale_run_of_the_same_commit(self):
        runs = [run_of("success", run_id=60), run_of("failure", run_id=61), run_of("failure", run_id=62),
                run_of("cancelled", run_id=63)]
        _, fake = self.sweep([pr(BODY, sha="s1")], {"s1": runs})
        self.assertEqual(sorted(u.rsplit("/", 2)[-2] for u in fake.reruns), ["61", "62"])

    def test_waits_while_any_run_of_the_commit_is_in_progress(self):
        runs = [run_of("failure", run_id=70), run_of(None, status="in_progress", run_id=71)]
        _, fake = self.sweep([pr(BODY, sha="s1")], {"s1": runs})
        self.assertEqual(fake.reruns, [])

    def test_a_failing_pr_does_not_fail_the_sweep(self):
        code, fake = self.sweep([pr(BODY, sha="s1")], {"s1": run_of("failure")}, notion={ID_A: page(status="In review")})
        self.assertEqual((code, fake.reruns), (0, []))

    def test_run_in_progress_is_skipped(self):
        _, fake = self.sweep([pr(BODY, sha="s1")], {"s1": run_of(None, status="in_progress")})
        self.assertEqual(fake.reruns, [])

    def test_a_rerun_refused_for_being_in_progress_is_skipped(self):
        code, _ = self.sweep([pr(BODY, sha="s1")], {"s1": run_of("failure")}, rerun_error=ec.HttpError(409, "running"))
        self.assertEqual(code, 0)

    def test_a_run_too_old_to_rerun_is_a_warning(self):
        with mock.patch("builtins.print") as printed:
            fake = FakeGitHub([pr(BODY, sha="s1")], {"s1": run_of("failure")}, {ID_A: page()},
                              ec.HttpError(403, "This workflow run cannot be retried"))
            with mock.patch.object(ec, "request", fake):
                code = ec.run(config(), "schedule", "")
        self.assertEqual(code, 0)
        self.assertTrue(any("::warning" in c.args[0] and "cannot be re-run" in c.args[0] for c in printed.call_args_list))

    def test_missing_actions_write_is_an_error(self):
        code, _ = self.sweep([pr(BODY, sha="s1")], {"s1": run_of("failure")},
                             rerun_error=ec.HttpError(403, '{"message": "Resource not accessible by integration"}'))
        self.assertEqual(code, 1)

    def test_drafts_and_forks_are_not_evaluated_or_rerun(self):
        prs = [pr(BODY, number=1, sha="s1", draft=True), pr(BODY, number=2, sha="s2", repo="fork/repo")]
        code, fake = self.sweep(prs, {"s1": run_of(), "s2": run_of()}, notion={})
        self.assertEqual((code, fake.reruns, fake.run_queries), (0, [], []))

    def test_pr_without_a_run_is_skipped(self):
        code, fake = self.sweep([pr(BODY, sha="s1")], {})
        self.assertEqual((code, fake.reruns), (0, []))

    def test_looks_for_the_caller_workflow_pull_request_runs(self):
        _, fake = self.sweep([pr(BODY, sha="s1")], {})
        self.assertIn("/actions/workflows/pre-merge.yml/runs", fake.run_queries[0])
        self.assertIn("event=pull_request", fake.run_queries[0])
        self.assertIn("head_sha=s1", fake.run_queries[0])

    def test_rerun_workflow_input_overrides_the_caller(self):
        _, fake = self.sweep([pr(BODY, sha="s1")], {}, rerun_workflow="gate.yml")
        self.assertIn("/actions/workflows/gate.yml/runs", fake.run_queries[0])

    def test_base_filter(self):
        with mock.patch.object(ec, "request", return_value=[]) as req:
            ec.run(config(base="main"), "schedule", "")
        self.assertIn("base=main", req.call_args[0][1])

    def test_one_pr_erroring_does_not_stop_the_others_but_fails_the_job(self):
        prs = [pr(BODY, number=1, sha="s1"), pr("", number=2, sha="s2")]
        fake = FakeGitHub(prs, {"s1": run_of("failure"), "s2": run_of("failure")}, {})

        def routed(method, url, token, body=None, headers=None):
            if "api.notion.com" in url:
                raise ec.HttpError(500, "down")
            return fake(method, url, token, body, headers)

        with mock.patch.object(ec, "request", routed), mock.patch("builtins.print"), mock.patch("sys.stderr"):
            self.assertEqual(ec.run(config(), "schedule", ""), 1)
        self.assertEqual(len(fake.run_queries), 1)

    def test_notion_page_is_fetched_once_per_run(self):
        notion = mock.Mock(return_value=page())

        class Counting(FakeGitHub):
            def __call__(self, method, url, *args, **kwargs):
                if "api.notion.com" in url:
                    return notion()
                return super().__call__(method, url, *args, **kwargs)

        fake = Counting([pr(BODY, number=1), pr(BODY, number=2)])
        with mock.patch.object(ec, "request", fake), mock.patch("builtins.print"):
            ec.run(config(), "schedule", "")
        self.assertEqual(notion.call_count, 1)


if __name__ == "__main__":
    unittest.main()
