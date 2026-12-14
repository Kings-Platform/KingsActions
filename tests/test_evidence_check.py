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
        "rerun_job": "", "pr_number": "", "wait_seconds": 0,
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


class WorkflowFilesTests(unittest.TestCase):
    def test_list_with_commas_newlines_and_folders(self):
        ref = "org/repo/.github/workflows/pre-merge.yml@refs/heads/main"
        self.assertEqual(ec.workflow_files(ref, "pr.yml, .github/workflows/pre-merge.yml"), ["pr.yml", "pre-merge.yml"])
        self.assertEqual(ec.workflow_files(ref, "pr.yml\npre-merge.yml\n"), ["pr.yml", "pre-merge.yml"])

    def test_empty_override_is_the_running_workflow(self):
        self.assertEqual(ec.workflow_files("org/repo/.github/workflows/pre-merge.yml@refs/heads/main"), ["pre-merge.yml"])
        self.assertEqual(ec.workflow_files("org/repo/.github/workflows/pre-merge.yml@x", " , "), ["pre-merge.yml"])


class FindJobTests(unittest.TestCase):
    def names(self, wanted, *names):
        job = ec.find_job([{"id": i, "name": n} for i, n in enumerate(names)], wanted)
        return job["name"] if job else None

    def test_every_shape_the_job_can_have(self):
        for name in ("Evidence", "Evidence / evidence", "pipeline / Evidence / evidence", "pipeline / Evidence"):
            with self.subTest(name=name):
                self.assertEqual(self.names("Evidence", "Verify", "Tests (ubuntu-latest)", name), name)

    def test_case_is_ignored_so_the_old_layout_matches(self):
        self.assertEqual(self.names("Evidence", "evidence / evidence"), "evidence / evidence")

    def test_a_longer_name_is_matched_whole(self):
        self.assertEqual(self.names("Evidence / evidence", "Evidence / evidence"), "Evidence / evidence")
        self.assertIsNone(self.names("Evidence / other", "Evidence / evidence"))

    def test_no_partial_segment(self):
        self.assertIsNone(self.names("Evidence", "Evidence gate", "Not Evidence"))

    def test_outermost_wins(self):
        self.assertEqual(self.names("Evidence", "Evidence / Evidence", "Evidence"), "Evidence")

    def test_missing(self):
        self.assertIsNone(self.names("Evidence", "Verify"))


class WorkflowFileTests(unittest.TestCase):
    def test_from_the_workflow_ref(self):
        self.assertEqual(ec.workflow_file("org/repo/.github/workflows/pre-merge.yml@refs/heads/main"), "pre-merge.yml")

    def test_override_wins_with_or_without_the_folder(self):
        ref = "org/repo/.github/workflows/pre-merge.yml@refs/heads/main"
        self.assertEqual(ec.workflow_file(ref, "gate.yml"), "gate.yml")
        self.assertEqual(ec.workflow_file(ref, ".github/workflows/gate.yml"), "gate.yml")


class FakeGitHub:
    """Routes the GitHub and Notion calls of a run; records the re-runs."""

    def __init__(self, prs, runs=None, notion=None, rerun_error=None, jobs=None):
        # `runs` is {sha: runs}, or {workflow file: {sha: runs}} when a test names several files;
        # a file missing from that dict does not exist (404). `jobs` is {run id: jobs}.
        self.prs, self.runs, self.notion = prs, runs or {}, notion or {}
        self.rerun_error, self.reruns, self.run_queries, self.jobs = rerun_error, [], [], jobs or {}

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
            by_sha = self.runs
            if any(key.endswith(".yml") for key in self.runs):
                file = url.split("/actions/workflows/")[1].split("/")[0]
                if file not in self.runs:
                    raise ec.HttpError(404, "Not Found")
                by_sha = self.runs[file]
            found = by_sha.get(sha, [])
            return {"workflow_runs": found if isinstance(found, list) else [found]}
        if "/jobs?" in url:
            return {"jobs": self.jobs[int(url.split("/actions/runs/")[1].split("/")[0])]}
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


def job_of(name="Evidence / evidence", conclusion="failure", job_id=900):
    return {"id": job_id, "name": name, "status": "completed", "conclusion": conclusion}


class JobSweepTests(unittest.TestCase):
    """rerun-job: the sweep judges and re-runs one job of the run, never the whole run."""

    def sweep(self, prs, runs, jobs, notion=None, **overrides):
        overrides.setdefault("rerun_job", "Evidence")
        fake = FakeGitHub(prs, runs, notion if notion is not None else {ID_A: page()}, jobs=jobs)
        with mock.patch.object(ec, "request", fake), mock.patch("builtins.print") as printed, mock.patch("sys.stderr"):
            code = ec.run(config(**overrides), "workflow_dispatch", "")
        return code, fake, [c.args[0] for c in printed.call_args_list]

    def test_reruns_only_the_job_when_the_run_failed_for_another_reason(self):
        # The run is red because of the tests, the evidence job is red but the evidence is now approved.
        jobs = {55: [job_of("Verify", "success", 1), job_of("Tests", "failure", 2), job_of("Evidence / evidence", "failure", 3)]}
        code, fake, _ = self.sweep([pr(BODY, sha="s1")], {"s1": run_of("failure", run_id=55)}, jobs)
        self.assertEqual(code, 0)
        self.assertEqual([u.split("/repos/org/repo")[1] for u in fake.reruns], ["/actions/jobs/3/rerun"])

    def test_a_green_job_of_an_unapproved_evidence_is_rerun_even_if_the_run_is_green(self):
        jobs = {55: [job_of(conclusion="success")]}
        _, fake, _ = self.sweep([pr(BODY, sha="s1")], {"s1": run_of("success", run_id=55)}, jobs,
                                notion={ID_A: page(status="In review")})
        self.assertEqual(len(fake.reruns), 1)

    def test_a_current_job_is_left_alone_whatever_the_run_says(self):
        jobs = {55: [job_of(conclusion="success")]}
        _, fake, _ = self.sweep([pr(BODY, sha="s1")], {"s1": run_of("failure", run_id=55)}, jobs)
        self.assertEqual(fake.reruns, [])

    def test_a_job_skipped_by_an_earlier_failure_is_left_alone(self):
        jobs = {55: [job_of(conclusion="skipped")]}
        _, fake, _ = self.sweep([pr(BODY, sha="s1")], {"s1": run_of("failure", run_id=55)}, jobs)
        self.assertEqual(fake.reruns, [])

    def test_the_name_with_a_workflow_prefix_is_found(self):
        jobs = {55: [job_of("pipeline / Evidence / evidence")]}
        _, fake, _ = self.sweep([pr(BODY, sha="s1")], {"s1": run_of("failure", run_id=55)}, jobs)
        self.assertEqual(len(fake.reruns), 1)

    def test_a_run_without_the_job_is_a_warning_not_an_error(self):
        jobs = {55: [job_of("Verify", "failure")]}
        code, fake, printed = self.sweep([pr(BODY, sha="s1")], {"s1": run_of("failure", run_id=55)}, jobs)
        self.assertEqual((code, fake.reruns), (0, []))
        self.assertTrue(any("::warning" in line and "no job named 'Evidence'" in line for line in printed))

    def test_a_run_in_progress_is_skipped_without_listing_jobs(self):
        _, fake, _ = self.sweep([pr(BODY, sha="s1")], {"s1": run_of(None, status="in_progress", run_id=55)}, {})
        self.assertEqual(fake.reruns, [])

    def test_jobs_are_read_for_the_latest_attempt(self):
        seen = []
        fake = FakeGitHub([pr(BODY, sha="s1")], {"s1": run_of("failure", run_id=55)}, {ID_A: page()}, jobs={55: [job_of()]})

        def spy(method, url, *args, **kwargs):
            seen.append(url)
            return fake(method, url, *args, **kwargs)

        with mock.patch.object(ec, "request", spy), mock.patch("builtins.print"):
            ec.run(config(rerun_job="Evidence"), "workflow_dispatch", "")
        self.assertTrue(any("/actions/runs/55/jobs?filter=latest" in url for url in seen))

    def test_without_rerun_job_the_whole_run_is_still_rerun(self):
        _, fake, _ = self.sweep([pr(BODY, sha="s1")], {"s1": run_of("failure", run_id=55)}, {}, rerun_job="")
        self.assertTrue(fake.reruns[0].endswith("/actions/runs/55/rerun"))

    def test_job_rerun_refused_for_a_run_in_progress_is_skipped(self):
        fake = FakeGitHub([pr(BODY, sha="s1")], {"s1": run_of("failure", run_id=55)}, {ID_A: page()}, jobs={55: [job_of()]},
                          rerun_error=ec.HttpError(409, "running"))
        with mock.patch.object(ec, "request", fake), mock.patch("builtins.print"):
            self.assertEqual(ec.run(config(rerun_job="Evidence"), "workflow_dispatch", ""), 0)

    def test_missing_actions_write_is_still_an_error(self):
        fake = FakeGitHub([pr(BODY, sha="s1")], {"s1": run_of("failure", run_id=55)}, {ID_A: page()}, jobs={55: [job_of()]},
                          rerun_error=ec.HttpError(403, '{"message": "Resource not accessible by integration"}'))
        with mock.patch.object(ec, "request", fake), mock.patch("builtins.print"), mock.patch("sys.stderr"):
            self.assertEqual(ec.run(config(rerun_job="Evidence"), "workflow_dispatch", ""), 1)


class LayoutListTests(unittest.TestCase):
    """rerun-workflow as a list: branches on the old layout (pre-merge.yml) and on the new one (pr.yml)."""

    def sweep(self, prs, runs, jobs=None, **overrides):
        fake = FakeGitHub(prs, runs, {ID_A: page()}, jobs=jobs)
        overrides = {"rerun_job": "Evidence", **overrides}
        with mock.patch.object(ec, "request", fake), mock.patch("builtins.print"), mock.patch("sys.stderr"):
            code = ec.run(config(rerun_workflow="pr.yml, pre-merge.yml", **overrides), "workflow_dispatch", "")
        return code, fake

    def test_a_pr_on_the_old_layout_is_served_through_its_pre_merge_run(self):
        # pr.yml exists in the repo but this commit never ran it; the old run's job is `evidence / evidence`.
        runs = {"pr.yml": {}, "pre-merge.yml": {"s1": run_of("failure", run_id=10)}}
        code, fake = self.sweep([pr(BODY, sha="s1")], runs, {10: [job_of("evidence / evidence", "failure", 7)]})
        self.assertEqual(code, 0)
        self.assertEqual([u.rsplit("/actions/", 1)[1] for u in fake.reruns], ["jobs/7/rerun"])

    def test_a_pr_on_the_new_layout_is_served_through_its_pr_run(self):
        runs = {"pr.yml": {"s2": run_of("failure", run_id=20)}, "pre-merge.yml": {}}
        _, fake = self.sweep([pr(BODY, sha="s2")], runs, {20: [job_of("Evidence / evidence", "failure", 8)]})
        self.assertEqual([u.rsplit("/actions/", 1)[1] for u in fake.reruns], ["jobs/8/rerun"])

    def test_each_pr_is_served_by_the_layout_of_its_own_branch(self):
        runs = {"pr.yml": {"new": run_of("failure", run_id=20)}, "pre-merge.yml": {"old": run_of("failure", run_id=10)}}
        jobs = {20: [job_of(job_id=8)], 10: [job_of("evidence / evidence", job_id=7)]}
        _, fake = self.sweep([pr(BODY, number=1, sha="old"), pr(BODY, number=2, sha="new")], runs, jobs)
        self.assertEqual(sorted(u.rsplit("/actions/", 1)[1] for u in fake.reruns), ["jobs/7/rerun", "jobs/8/rerun"])

    def test_a_workflow_that_does_not_exist_yet_has_no_runs(self):
        runs = {"pre-merge.yml": {"s1": run_of("failure", run_id=10)}}
        code, fake = self.sweep([pr(BODY, sha="s1")], runs, {10: [job_of(job_id=7)]})
        self.assertEqual((code, len(fake.reruns)), (0, 1))

    def test_no_run_in_any_file_is_skipped(self):
        code, fake = self.sweep([pr(BODY, sha="s1")], {"pr.yml": {}, "pre-merge.yml": {}})
        self.assertEqual((code, fake.reruns), (0, []))

    def test_both_files_are_queried(self):
        _, fake = self.sweep([pr(BODY, sha="s1")], {"pr.yml": {}, "pre-merge.yml": {}})
        self.assertEqual([("pr.yml" in q, "pre-merge.yml" in q) for q in fake.run_queries], [(True, False), (False, True)])

    def test_whole_run_mode_also_serves_a_list(self):
        runs = {"pr.yml": {"s1": run_of("failure", run_id=20)}, "pre-merge.yml": {}}
        _, fake = self.sweep([pr(BODY, sha="s1")], runs, rerun_job="")
        self.assertTrue(fake.reruns[0].endswith("/actions/runs/20/rerun"))

    def test_a_single_missing_file_is_still_an_error(self):
        fake = FakeGitHub([pr(BODY, sha="s1")], {"other.yml": {}}, {ID_A: page()})
        with mock.patch.object(ec, "request", fake), mock.patch("builtins.print"), mock.patch("sys.stderr"):
            self.assertEqual(ec.run(config(rerun_workflow="pr.yml"), "workflow_dispatch", ""), 1)


class SinglePrTests(unittest.TestCase):
    """pr-number: the helper that follows a description edit sweeps just that PR, on a pull_request event."""

    def go(self, pull, runs, jobs, state="open", notion=None, event="pull_request", **overrides):
        pull = {**pull, "state": state}
        other = pr(BODY, number=99, sha="other")
        fake = FakeGitHub([pull, other], runs, notion if notion is not None else {ID_A: page()}, jobs=jobs)
        cfg = config(pr_number=str(pull["number"]), rerun_workflow="pr.yml", rerun_job="Evidence", **overrides)
        with mock.patch.object(ec, "request", fake), mock.patch.object(ec.time, "sleep") as sleep, \
                mock.patch("builtins.print"), mock.patch("sys.stderr"):
            code = ec.run(cfg, event, "")
        return code, fake, sleep

    def test_only_that_pr_is_swept_and_the_event_is_not_evaluated_as_a_gate(self):
        runs = {"s1": run_of("failure", run_id=5), "other": run_of("failure", run_id=6)}
        code, fake, _ = self.go(pr(BODY, sha="s1"), runs, {5: [job_of(job_id=3)]})
        self.assertEqual(code, 0)
        self.assertEqual([u.rsplit("/actions/", 1)[1] for u in fake.reruns], ["jobs/3/rerun"])
        self.assertEqual(len(fake.run_queries), 1)

    def test_a_description_edit_that_removes_the_approval_reruns_the_job(self):
        _, fake, _ = self.go(pr("## Evidence\nnothing", sha="s1"), {"s1": run_of("success", run_id=5)},
                             {5: [job_of(conclusion="success")]}, require_evidence=True)
        self.assertEqual(len(fake.reruns), 1)

    def test_an_edit_that_keeps_the_verdict_reruns_nothing(self):
        _, fake, _ = self.go(pr(BODY, sha="s1"), {"s1": run_of("success", run_id=5)}, {5: [job_of(conclusion="success")]})
        self.assertEqual(fake.reruns, [])

    def test_a_label_changed_since_the_run_is_read_live(self):
        pull = pr(BODY, labels=["no-evidence"], sha="s1")
        _, fake, _ = self.go(pull, {"s1": run_of("failure", run_id=5)}, {5: [job_of(conclusion="failure")]},
                             notion={ID_A: page(status="In review")})
        self.assertEqual(len(fake.reruns), 1)

    def test_a_closed_pr_is_not_swept(self):
        _, fake, _ = self.go(pr(BODY, sha="s1"), {"s1": run_of("failure", run_id=5)}, {5: [job_of()]}, state="closed")
        self.assertEqual((fake.reruns, fake.run_queries), ([], []))

    def test_waits_for_a_run_in_progress_then_judges_it(self):
        fake_runs = [[run_of(None, status="in_progress", run_id=5)], [run_of("failure", run_id=5)]]

        class Waiting(FakeGitHub):
            def __call__(self, method, url, *args, **kwargs):
                if "/actions/workflows/" in url:
                    self.run_queries.append(url)
                    return {"workflow_runs": fake_runs.pop(0) if len(fake_runs) > 1 else fake_runs[0]}
                return super().__call__(method, url, *args, **kwargs)

        fake = Waiting([pr(BODY, sha="s1", number=7)], {}, {ID_A: page()}, jobs={5: [job_of(job_id=3)]})
        cfg = config(pr_number="7", rerun_workflow="pr.yml", rerun_job="Evidence", wait_seconds=60)
        with mock.patch.object(ec, "request", fake), mock.patch.object(ec.time, "sleep") as sleep, mock.patch("builtins.print"):
            self.assertEqual(ec.run(cfg, "pull_request", ""), 0)
        sleep.assert_called_once_with(ec.POLL_SECONDS)
        self.assertEqual(len(fake.reruns), 1)

    def test_gives_up_waiting_after_the_bound(self):
        _, fake, sleep = self.go(pr(BODY, sha="s1"), {"s1": run_of(None, status="in_progress")}, {},
                                 wait_seconds=30)
        self.assertEqual(sleep.call_count, 2)
        self.assertEqual(fake.reruns, [])

    def test_no_wait_by_default(self):
        _, _, sleep = self.go(pr(BODY, sha="s1"), {"s1": run_of(None, status="in_progress")}, {})
        sleep.assert_not_called()

    def waiting(self, polls, jobs, error_at=None, **overrides):
        """Sweeps PR 7 while each run listing returns the next of `polls` (the last one repeats)."""
        seen = []

        class Scripted(FakeGitHub):
            def __call__(self, method, url, *args, **kwargs):
                if "/actions/workflows/" in url:
                    self.run_queries.append(url)
                    if error_at is not None and len(self.run_queries) > error_at:
                        raise ec.HttpError(500, "boom")
                    return {"workflow_runs": polls[min(len(self.run_queries), len(polls)) - 1]}
                return super().__call__(method, url, *args, **kwargs)

        fake = Scripted([pr(BODY, sha="s1", number=7)], {}, {ID_A: page()}, jobs=jobs)
        cfg = config(pr_number="7", rerun_workflow="pr.yml", rerun_job="Evidence", **{"wait_seconds": 60, **overrides})
        with mock.patch.object(ec, "request", fake), mock.patch.object(ec.time, "sleep") as sleep, \
                mock.patch("builtins.print") as printed, mock.patch("sys.stderr"):
            code = ec.run(cfg, "pull_request", "")
        seen.extend(call.args[0] for call in printed.call_args_list)
        return code, fake, sleep, seen

    def test_a_run_in_progress_that_ends_with_a_stale_failure_has_its_evidence_job_rerun(self):
        # Evidence ends in seconds and failed before the approval; the run finishes red later.
        polls = [[run_of(None, status="in_progress", run_id=5)], [run_of(None, status="in_progress", run_id=5)],
                 [run_of("failure", run_id=5)]]
        code, fake, sleep, _ = self.waiting(polls, {5: [job_of(job_id=3, conclusion="failure")]})
        self.assertEqual(code, 0)
        self.assertEqual(sleep.call_count, 2)
        self.assertEqual([u.rsplit("/actions/", 1)[1] for u in fake.reruns], ["jobs/3/rerun"])

    def test_two_runs_of_the_same_commit_are_both_judged_after_the_wait(self):
        done = [run_of("failure", run_id=5), run_of("failure", run_id=6)]
        polls = [[run_of("failure", run_id=5), run_of(None, status="in_progress", run_id=6)], done]
        jobs = {5: [job_of(job_id=3, conclusion="failure")], 6: [job_of(job_id=4, conclusion="failure")]}
        _, fake, sleep, _ = self.waiting(polls, jobs)
        self.assertEqual(sleep.call_count, 1)
        self.assertEqual(sorted(u.rsplit("/actions/", 1)[1] for u in fake.reruns), ["jobs/3/rerun", "jobs/4/rerun"])

    def test_a_run_that_never_finishes_ends_with_a_warning_and_no_rerun(self):
        code, fake, sleep, printed = self.waiting([[run_of(None, status="in_progress", run_id=5)]], {}, wait_seconds=30)
        self.assertEqual((code, fake.reruns, sleep.call_count), (0, [], 2))
        warning = next(line for line in printed if line.startswith("::warning"))
        self.assertIn("PR #7: a run is still in progress after 30s", warning)

    def test_an_api_error_while_waiting_fails_the_job(self):
        polls = [[run_of(None, status="in_progress", run_id=5)]]
        code, fake, _, _ = self.waiting(polls, {}, error_at=1)
        self.assertEqual((code, fake.reruns), (1, []))

    def test_wait_seconds_defaults_to_the_shared_deadline_and_zero_disables_it(self):
        env = {"NOTION_TOKEN": "n", "GITHUB_TOKEN": "g", "GITHUB_REPOSITORY": "org/repo", "DATA_SOURCE_ID": DS}
        for extra, expected in (({}, 1200), ({"WAIT_SECONDS": ""}, 1200), ({"WAIT_SECONDS": "0"}, 0), ({"WAIT_SECONDS": "90"}, 90)):
            with mock.patch.dict("os.environ", {**env, **extra}, clear=True):
                self.assertEqual(ec.config_from_env()["wait_seconds"], expected)

    def test_the_action_and_the_reusable_workflow_take_the_default_without_an_input(self):
        root = Path(__file__).resolve().parent.parent
        action = (root / "actions/evidence-check/action.yml").read_text()
        self.assertIn(f"default: '{ec.DEFAULT_WAIT_SECONDS}'", action.split("  wait-seconds:")[1].split("\n\n")[0])
        self.assertNotIn("wait-seconds", (root / ".github/workflows/evidence-check.yml").read_text())

    def test_without_pr_number_a_pull_request_event_still_evaluates_the_gate(self):
        # The default behaviour: inside the PR workflow the job is the gate, not a sweep.
        fake = FakeGitHub([pr(BODY)], notion={ID_A: page(status="In review")})
        with tempfile.TemporaryDirectory() as tmp, mock.patch.object(ec, "request", fake), \
                mock.patch("builtins.print"), mock.patch("sys.stderr"):
            event = Path(tmp) / "event.json"
            event.write_text(json.dumps({"pull_request": {"number": 7}}))
            self.assertEqual(ec.run(config(), "pull_request", str(event)), 1)
        self.assertEqual(fake.run_queries, [])


class FullSweepWaitTests(unittest.TestCase):
    """The sweep the Notion webhook dispatches: no pr-number, every open PR."""

    def sweep(self, prs, polls, jobs, wait_seconds=60, on_sleep=None, notion=None):
        """`polls` is {sha: [listing, ...]}: each query of a sha returns the next listing, the last one repeats."""
        count = {}

        class Scripted(FakeGitHub):
            def __call__(self, method, url, *args, **kwargs):
                if "/actions/workflows/" in url:
                    self.run_queries.append(url)
                    sha = url.split("head_sha=")[1].split("&")[0]
                    count[sha] = count.get(sha, 0) + 1
                    listings = polls[sha]
                    listing = listings[min(count[sha], len(listings)) - 1]
                    if isinstance(listing, Exception):
                        raise listing
                    return {"workflow_runs": listing}
                return super().__call__(method, url, *args, **kwargs)

        fake = Scripted(prs, {}, notion if notion is not None else {ID_A: page()}, jobs=jobs)
        cfg = config(rerun_workflow="pr.yml", rerun_job="Evidence", wait_seconds=wait_seconds)
        with mock.patch.object(ec, "request", fake), mock.patch.object(ec.time, "sleep", side_effect=on_sleep) as sleep, \
                mock.patch("builtins.print") as printed, mock.patch("sys.stderr"):
            code = ec.run(cfg, "workflow_dispatch", "")
        return code, fake, sleep, [c.args[0] for c in printed.call_args_list]

    def reruns(self, fake):
        return sorted(u.rsplit("/actions/", 1)[1] for u in fake.reruns)

    def test_a_finished_pr_is_corrected_before_the_wait_and_only_the_running_one_is_polled(self):
        running = [run_of(None, status="in_progress", run_id=6)]
        polls = {"s1": [[run_of("failure", run_id=5)]], "s2": [running, running, [run_of("failure", run_id=6)]]}
        jobs = {5: [job_of(job_id=3)], 6: [job_of(job_id=4)]}
        code, fake, sleep, _ = self.sweep([pr(BODY, number=1, sha="s1"), pr(BODY, number=2, sha="s2")], polls, jobs)
        self.assertEqual((code, self.reruns(fake)), (0, ["jobs/3/rerun", "jobs/4/rerun"]))
        self.assertEqual(fake.reruns[0].rsplit("/actions/", 1)[1], "jobs/3/rerun")
        self.assertEqual(sleep.call_count, 2)
        self.assertEqual(sum("head_sha=s1" in q for q in fake.run_queries), 1)

    def test_the_failed_evidence_of_a_running_run_is_rerun_once_it_finishes(self):
        # The case of an approval that arrives while the PR's run is still in Tests.
        polls = {"s1": [[run_of(None, status="in_progress", run_id=5)], [run_of("failure", run_id=5)]]}
        code, fake, _, _ = self.sweep([pr(BODY, sha="s1")], polls, {5: [job_of(job_id=3, conclusion="failure")]})
        self.assertEqual((code, self.reruns(fake)), (0, ["jobs/3/rerun"]))

    def test_one_deadline_is_shared_by_every_pr_still_waiting(self):
        running = {"s1": [[run_of(None, status="in_progress", run_id=5)]], "s2": [[run_of(None, status="in_progress", run_id=6)]]}
        code, fake, sleep, printed = self.sweep([pr(BODY, number=1, sha="s1"), pr(BODY, number=2, sha="s2")], running, {},
                                                wait_seconds=45)
        self.assertEqual((code, fake.reruns, sleep.call_count), (0, [], 3))
        warnings = [line for line in printed if line.startswith("::warning")]
        self.assertEqual([("PR #1" in w, "PR #2" in w) for w in warnings], [(True, False), (False, True)])

    def test_a_push_during_the_wait_makes_the_new_commit_the_one_judged(self):
        prs = [pr(BODY, sha="old")]
        polls = {"old": [[run_of(None, status="in_progress", run_id=5)]], "new": [[run_of("failure", run_id=8)]]}

        def push(_):
            prs[0]["head"]["sha"] = "new"

        code, fake, _, _ = self.sweep(prs, polls, {8: [job_of(job_id=9)]}, on_sleep=push)
        self.assertEqual((code, self.reruns(fake)), (0, ["jobs/9/rerun"]))

    def test_a_pr_closed_or_made_draft_during_the_wait_is_dropped(self):
        prs = [pr(BODY, number=1, sha="s1"), pr(BODY, number=2, sha="s2")]
        running = [run_of(None, status="in_progress")]

        def change(_):
            prs[0]["state"] = "closed"
            prs[1]["draft"] = True

        code, fake, _, _ = self.sweep(prs, {"s1": [running], "s2": [running]}, {}, on_sleep=change)
        self.assertEqual((code, fake.reruns), (0, []))

    def test_an_api_error_while_waiting_fails_the_job_and_keeps_the_others(self):
        running = [run_of(None, status="in_progress", run_id=5)]
        polls = {"s1": [running, ec.HttpError(500, "boom")], "s2": [running, [run_of("failure", run_id=6)]]}
        prs = [pr(BODY, number=1, sha="s1"), pr(BODY, number=2, sha="s2")]
        code, fake, _, _ = self.sweep(prs, polls, {6: [job_of(job_id=4)]})
        self.assertEqual(code, 1)
        self.assertEqual(self.reruns(fake), ["jobs/4/rerun"])

    def test_zero_disables_the_wait(self):
        polls = {"s1": [[run_of(None, status="in_progress", run_id=5)]]}
        code, fake, sleep, _ = self.sweep([pr(BODY, sha="s1")], polls, {}, wait_seconds=0)
        self.assertEqual((code, fake.reruns, sleep.call_count), (0, [], 0))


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
