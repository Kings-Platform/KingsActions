import json
import os
import subprocess
import unittest
from unittest import mock

import yaml

from loader import ACTIONS, load

ci_self_update = load("ci-self-update/ci_self_update.py")

ACTION = ACTIONS / "ci-self-update" / "action.yml"
ENV = {"REPOSITORY": "o/r", "PR_NUMBER": "7", "MERGE_METHOD": "squash",
       "ALLOWED_AUTHORS": "kings-agent[bot]", "ALLOWED_PATHS": ".github/", "HEAD_SHA": "abc", "CHECK_RUN_ID": "99",
       "GITHUB_RUN_ID": "50", "NOT_WAITED": "title-recheck.yml,recheck.yml"}


def job(id, name, conclusion="success", status="completed"):
    return {"id": id, "name": name, "status": status, "conclusion": conclusion if status == "completed" else None}


def workflow_run(id, name, conclusion="success", status="completed", event="pull_request", workflow=None, path=None):
    return {**job(id, name, conclusion, status), "event": event, "workflow_id": workflow or name,
            "path": path or f".github/workflows/{name}.yml"}


THIS = workflow_run(50, "pr", status="in_progress")
OWN = job(99, "Self-update / Merge", status="in_progress")

def pull(author="kings-agent[bot]", title="[KTK-1][NONE] CI", draft=False, base="main", default="main"):
    return {"user": {"login": author}, "title": title, "draft": draft,
            "head": {"sha": "abc"}, "base": {"ref": base, "repo": {"default_branch": default}}}


class Gh:
    """Stands in for `gh`: answers the reads and records every call."""

    def __init__(self, pull_data, files, authors=("kings-agent[bot]",), runs=((THIS,),), jobs=((OWN,),)):
        self.pull_data, self.files, self.authors, self.calls = pull_data, files, list(authors), []
        # One list per read; the last one repeats.
        self.runs, self.jobs = list(runs), list(jobs)

    def __call__(self, *args, check=True):
        self.calls.append(args)
        if args[0] == "api" and args[1] == "--paginate" and "/actions/runs" in args[2]:
            reads = self.jobs if "/jobs?" in args[2] else self.runs
            return "\n".join(map(json.dumps, reads.pop(0) if len(reads) > 1 else reads[0]))
        if args[0] == "api" and args[1] == "--paginate" and "/commits" in args[2]:
            return "\n".join(self.authors)
        if args[0] == "api" and args[1] == "--paginate":
            return "\n".join(self.files)
        if args[0] == "api" and len(args) == 2:
            return json.dumps(self.pull_data)
        return ""


def run_main(pull_data, files, authors=("kings-agent[bot]",), runs=((THIS,),), jobs=((OWN,),), **env_extra):
    gh = Gh(pull_data, files, authors, runs, jobs)
    with mock.patch.dict(os.environ, {**ENV, **env_extra}), mock.patch.object(ci_self_update, "gh", gh), \
            mock.patch.object(ci_self_update.time, "sleep") as sleep, mock.patch("builtins.print") as printed:
        ci_self_update.main()
    gh.waits = [call.args[0] for call in sleep.call_args_list]
    gh.printed = [str(call.args[0]) for call in printed.call_args_list]
    return gh


class ReasonsTests(unittest.TestCase):
    ALLOWED = ["kings-agent[bot]"]

    def reasons(self, p, paths):
        return ci_self_update.reasons(p, paths, self.ALLOWED, [".github/"])

    def test_ci_only_pr_passes(self):
        self.assertEqual(self.reasons(pull(), [".github/workflows/a.yml", ".github/b.md"]), [])

    def test_a_file_outside_the_prefix_fails(self):
        found = self.reasons(pull(), [".github/a.yml", "src/app.py"])
        self.assertEqual(len(found), 1)
        self.assertIn("src/app.py", found[0])

    def test_a_lookalike_folder_fails(self):
        self.assertEqual(len(self.reasons(pull(), [".githubx/a.yml"])), 1)

    def test_a_prefix_without_the_slash_is_still_a_folder(self):
        for prefix, path, found in ((".github", ".github/a.yml", 0), (".github", ".github-x/a.yml", 1),
                                    (".github/workflows", ".github/workflows-src/a.yml", 1), ("README.md", "README.md", 0)):
            with self.subTest(prefix=prefix, path=path):
                self.assertEqual(len(ci_self_update.reasons(pull(), [path], self.ALLOWED, [prefix])), found)

    def test_no_prefix_allows_nothing(self):
        self.assertEqual(len(ci_self_update.reasons(pull(), [".github/a.yml"], self.ALLOWED, [])), 1)

    def test_several_prefixes(self):
        self.assertEqual(ci_self_update.reasons(pull(), ["docs/a.md", ".github/a.yml"], self.ALLOWED, [".github/", "docs/"]), [])
        self.assertEqual(len(ci_self_update.reasons(pull(), ["src/a.py"], self.ALLOWED, [".github/", "docs/"])), 1)

    def test_other_author_fails(self):
        self.assertIn("human", self.reasons(pull(author="human"), [".github/a.yml"])[0])

    def test_each_release_type_in_the_title_fails(self):
        for kind in ("MAJOR", "minor", "Patch"):
            with self.subTest(kind=kind):
                self.assertEqual(len(self.reasons(pull(title=f"[KTK-1][{kind}] x"), [".github/a.yml"])), 1)

    def test_none_title_is_fine(self):
        self.assertEqual(self.reasons(pull(title="[NONE] x"), [".github/a.yml"]), [])

    def test_no_changed_files_fails(self):
        found = self.reasons(pull(), [])
        self.assertEqual(len(found), 1)
        self.assertIn("no files", found[0])

    def test_every_reason_is_listed(self):
        self.assertEqual(len(self.reasons(pull(author="h", title="[MINOR] x"), ["a.py"])), 3)

    def test_long_list_of_files_is_cut(self):
        found = self.reasons(pull(), [f"f{i}.py" for i in range(9)])
        self.assertIn("e outros", found[0])


class MainTests(unittest.TestCase):
    def test_eligible_pr_merges_directly(self):
        gh = run_main(pull(), [".github/a.yml"])
        self.assertEqual(gh.calls[-1], ("pr", "merge", "7", "--squash", "--admin", "--match-head-commit", "abc", "-R", "o/r"))
        self.assertEqual(len(gh.calls), 6)
        self.assertFalse(any("--auto" in call for call in gh.calls))

    def test_the_runs_of_the_tested_commit_and_the_jobs_of_this_run_are_read_with_pagination(self):
        gh = run_main(pull(), [".github/a.yml"])
        self.assertEqual(gh.calls[-3:-1], [
            ("api", "--paginate", "repos/o/r/actions/runs?head_sha=abc&per_page=100",
             "--jq", ".workflow_runs[] | {id, name, path, event, workflow_id, status, conclusion}"),
            ("api", "--paginate", "repos/o/r/actions/runs/50/jobs?per_page=100", "--jq", ".jobs[] | {id, name, status, conclusion}"),
        ])

    def test_needs_a_number(self):
        with self.assertRaises(SystemExit):
            run_main(pull(), [], PR_NUMBER="")

    def test_merge_method_is_an_input(self):
        gh = run_main(pull(), [".github/a.yml"], MERGE_METHOD="rebase")
        self.assertIn("--rebase", gh.calls[-1])

    def test_bad_merge_method_fails(self):
        with self.assertRaises(SystemExit):
            run_main(pull(), [], MERGE_METHOD="fast")

    def test_allowed_authors_input(self):
        gh = run_main(pull(author="alice"), [".github/a.yml"], ALLOWED_AUTHORS="kings-agent[bot], alice")
        self.assertIn("--match-head-commit", gh.calls[-1])
        self.assertIn("--admin", gh.calls[-1])

    def test_draft_does_nothing(self):
        gh = run_main(pull(draft=True), [".github/a.yml"])
        self.assertEqual(len(gh.calls), 1)

    def test_ineligible_pr_is_left_alone_silently(self):
        for p, files in ((pull(), [".github/a.yml", "src/a.py"]), (pull(author="human"), [".github/a.yml"]),
                         (pull(title="[KTK-1][MINOR] x"), [".github/a.yml"])):
            with self.subTest(files=files):
                gh = run_main(p, files)
                self.assertEqual(len(gh.calls), 3)

    def test_pr_into_another_branch_is_skipped_without_reading_files(self):
        gh = run_main(pull(base="develop"), [".github/a.yml"])
        self.assertEqual(len(gh.calls), 1)
        self.assertFalse(any(call[:2] == ("pr", "merge") for call in gh.calls))

    def test_pr_into_the_default_branch_merges_even_when_it_is_not_main(self):
        gh = run_main(pull(base="trunk", default="trunk"), [".github/a.yml"])
        self.assertEqual(gh.calls[-1][:2], ("pr", "merge"))

    def test_empty_file_list_is_skipped(self):
        gh = run_main(pull(), [])
        self.assertEqual(len(gh.calls), 3)
        self.assertFalse(any(call[:2] == ("pr", "merge") for call in gh.calls))

    def test_unknown_base_is_an_error_and_merges_nothing(self):
        for data in ({**pull(), "base": None}, {**pull(), "base": {"ref": "main"}},
                     {**pull(), "base": {"ref": "main", "repo": {}}}, {**pull(), "base": {"repo": {"default_branch": "main"}}}):
            with self.subTest(base=data["base"]):
                gh = Gh(data, [".github/a.yml"])
                with mock.patch.dict(os.environ, ENV), mock.patch.object(ci_self_update, "gh", gh), mock.patch("builtins.print"):
                    with self.assertRaises(SystemExit):
                        ci_self_update.main()
                self.assertFalse(any(call[:2] == ("pr", "merge") for call in gh.calls))

    def test_files_are_read_with_pagination(self):
        gh = run_main(pull(), [".github/a.yml"])
        self.assertIn("--paginate", gh.calls[1])
        self.assertIn("previous_filename", gh.calls[1][-1])


class GateTests(unittest.TestCase):
    def merged(self, gh):
        return any(call[:2] == ("pr", "merge") for call in gh.calls)

    def test_a_commit_by_someone_else_blocks_the_merge(self):
        gh = run_main(pull(), [".github/a.yml"], authors=("kings-agent[bot]", "mallory"))
        self.assertFalse(self.merged(gh))

    def test_a_commit_with_no_account_blocks_the_merge(self):
        self.assertFalse(self.merged(run_main(pull(), [".github/a.yml"], authors=("kings-agent[bot]", "-"))))

    def test_strangers_are_named_in_the_reason(self):
        found = ci_self_update.reasons(pull(), [".github/a.yml"], ["kings-agent[bot]"], [".github/"], ["kings-agent[bot]", "mallory"])
        self.assertEqual(len(found), 1)
        self.assertIn("mallory", found[0])

    def test_commits_are_read_with_pagination(self):
        gh = run_main(pull(), [".github/a.yml"])
        self.assertTrue(any(call[1] == "--paginate" and "/commits" in call[2] for call in gh.calls))

    def test_a_head_that_moved_past_the_tested_commit_is_left_alone(self):
        gh = run_main(pull(), [".github/a.yml"], HEAD_SHA="older")
        self.assertFalse(self.merged(gh))
        self.assertEqual(len(gh.calls), 1)

    def test_no_tested_commit_merges_nothing(self):
        self.assertFalse(self.merged(run_main(pull(), [".github/a.yml"], HEAD_SHA="")))

    def test_the_merge_pins_the_tested_commit(self):
        gh = run_main(pull(), [".github/a.yml"])
        self.assertEqual(gh.calls[-1][gh.calls[-1].index("--match-head-commit") + 1], "abc")


class CheckTests(unittest.TestCase):
    def check(self, *runs, jobs=((OWN,),), **env):
        """One list of other runs per read; this run is always listed too."""
        gh = run_main(pull(), [".github/a.yml"], runs=[[THIS, *read] for read in runs or ([],)], jobs=jobs, **env)
        gh.merged = any(call[:2] == ("pr", "merge") for call in gh.calls)
        gh.reads = sum("/actions/runs?" in part for call in gh.calls for part in call)
        gh.warnings = [line for line in gh.printed if line.startswith("::warning")]
        return gh

    def assert_blocked_by(self, gh, name):
        self.assertEqual((gh.merged, gh.waits, len(gh.warnings)), (False, [], 1))
        self.assertIn(name, gh.warnings[0])

    def test_a_red_job_of_this_run_blocks_at_once_and_is_named(self):
        for conclusion in ("failure", "cancelled", "timed_out", "action_required"):
            with self.subTest(conclusion=conclusion):
                jobs = [job(1, "Result"), job(2, "Docs", conclusion), job(3, "Slow", status="queued"), OWN]
                gh = self.check(jobs=[jobs])
                self.assert_blocked_by(gh, "Docs")
                self.assertNotIn("Slow", gh.warnings[0])

    def test_a_red_run_of_another_workflow_blocks(self):
        for conclusion in ("failure", "cancelled", "timed_out", "startup_failure"):
            with self.subTest(conclusion=conclusion):
                self.assert_blocked_by(self.check([workflow_run(1, "docs", conclusion)]), "docs")

    def test_skipped_and_neutral_pass(self):
        gh = self.check([workflow_run(1, "a", "skipped"), workflow_run(2, "b", "neutral")],
                        jobs=[[job(1, "Eval", "skipped"), job(2, "Diff", "neutral"), OWN]])
        self.assertEqual((gh.merged, gh.warnings), (True, []))

    def test_its_own_job_is_not_waited_for(self):
        gh = self.check()
        self.assertEqual((gh.merged, gh.waits), (True, []))

    def test_the_same_job_name_in_two_workflows_hides_nothing(self):
        runs = [workflow_run(1, "Docs", "failure", workflow=1), workflow_run(2, "Docs", workflow=2)]
        self.assert_blocked_by(self.check(runs), "Docs")
        self.assert_blocked_by(self.check(runs[1:], jobs=[[job(3, "Docs", "failure"), job(4, "Docs"), OWN]]), "Docs")

    def test_a_newer_run_of_the_same_workflow_and_event_replaces_the_older(self):
        for conclusion in ("failure", "cancelled"):
            old, new = workflow_run(1, "docs", conclusion), workflow_run(2, "docs")
            for runs in ([old, new], [new, old]):
                with self.subTest(conclusion=conclusion, first=runs[0]["id"]):
                    self.assertTrue(self.check(runs).merged)
        self.assertFalse(self.check([workflow_run(2, "docs", "failure"), workflow_run(1, "docs")]).merged)

    def test_a_newer_skipped_run_does_not_hide_a_failure(self):
        self.assert_blocked_by(self.check([workflow_run(1, "docs", "failure"), workflow_run(2, "docs", "skipped")]), "docs")

    def test_each_event_of_a_workflow_counts(self):
        self.assert_blocked_by(self.check([workflow_run(1, "docs", "failure", event="push"), workflow_run(2, "docs")]), "docs")

    def test_this_run_replaces_the_earlier_ones_of_its_workflow_and_event(self):
        self.assertTrue(self.check([workflow_run(1, "pr", "cancelled")]).merged)
        self.assertFalse(self.check([workflow_run(1, "pr", "failure", event="push")]).merged)

    def test_a_pending_recheck_is_not_waited_for(self):
        for path in (".github/workflows/recheck.yml", ".github/workflows/title-recheck.yml@refs/heads/a/b"):
            with self.subTest(path=path):
                gh = self.check([workflow_run(1, "re", status="in_progress", path=path)])
                self.assertEqual((gh.merged, gh.waits), (True, []))

    def test_a_red_recheck_blocks(self):
        self.assert_blocked_by(self.check([workflow_run(1, "recheck", "failure")]), "recheck")

    def test_not_waited_is_an_input(self):
        pending = [workflow_run(1, "slow", status="in_progress")]
        self.assertTrue(self.check(pending, NOT_WAITED="other.yml, slow.yml").merged)

    def test_a_queued_run_with_no_job_is_waited_for(self):
        queued = [workflow_run(1, "docs", status="queued")]
        gh = self.check(queued, queued, [workflow_run(1, "docs")])
        self.assertEqual((gh.merged, gh.reads, gh.waits, gh.warnings), (True, 3, [10, 10], []))

    def test_a_pending_job_that_passes_is_merged(self):
        gh = self.check(jobs=[[job(1, "Docs", status="in_progress"), OWN], [job(1, "Docs"), OWN]])
        self.assertEqual((gh.merged, gh.waits), (True, [10]))

    def test_a_pending_run_that_fails_is_not_merged(self):
        gh = self.check([workflow_run(1, "docs", status="in_progress")], [workflow_run(1, "docs", "failure")])
        self.assertEqual((gh.merged, gh.waits), (False, [10]))
        self.assertIn("docs", gh.warnings[0])

    def test_it_stops_waiting_after_five_minutes(self):
        gh = self.check([workflow_run(1, "docs", status="in_progress")])
        self.assertEqual((gh.merged, gh.reads, sum(gh.waits)), (False, 31, 300))
        self.assertEqual(len(gh.warnings), 1)
        self.assertIn("unfinished", gh.warnings[0])
        self.assertIn("docs", gh.warnings[0])

    def assert_error(self, pattern, runs=((THIS,),), **env):
        gh = Gh(pull(), [".github/a.yml"], runs=runs)
        with mock.patch.dict(os.environ, {**ENV, **env}), mock.patch.object(ci_self_update, "gh", gh), \
                mock.patch.object(ci_self_update.time, "sleep"), mock.patch("builtins.print"):
            with self.assertRaisesRegex(SystemExit, pattern):
                ci_self_update.main()
        self.assertFalse(any(call[:2] == ("pr", "merge") for call in gh.calls))

    def test_no_run_id_or_job_id_is_an_error(self):
        for name in ("GITHUB_RUN_ID", "CHECK_RUN_ID"):
            with self.subTest(name=name):
                self.assert_error("::error.*are required", **{name: ""})

    def test_a_list_without_this_run_is_an_error(self):
        self.assert_error("::error.*not among the runs", runs=([workflow_run(1, "docs")],))

    def test_a_pr_that_does_not_qualify_reads_no_run(self):
        for data, files in ((pull(), ["src/a.py"]), (pull(draft=True), [".github/a.yml"]), (pull(base="develop"), [".github/a.yml"])):
            with self.subTest(files=files, draft=data["draft"]):
                gh = run_main(data, files, CHECK_RUN_ID="", GITHUB_RUN_ID="")
                self.assertFalse(any("/actions/" in part for call in gh.calls for part in call))


class GhTests(unittest.TestCase):
    def test_failure_raises(self):
        done = subprocess.CompletedProcess(["gh"], 1, "", "boom")
        with mock.patch.object(subprocess, "run", return_value=done), mock.patch("builtins.print"):
            with self.assertRaises(subprocess.CalledProcessError):
                ci_self_update.gh("pr", "merge")
            self.assertEqual(ci_self_update.gh("pr", "merge", check=False), "")

    def run_gh(self, *results):
        """Runs `gh` against these (exit code, stdout, stderr) answers; returns its output or error, the calls and the waits."""
        done = [subprocess.CompletedProcess(["gh"], *result) for result in results]
        with mock.patch.object(subprocess, "run", side_effect=done) as run, \
                mock.patch.object(ci_self_update.time, "sleep") as sleep, mock.patch("builtins.print"):
            try:
                out = ci_self_update.gh("pr", "merge")
            except subprocess.CalledProcessError as error:
                out = error
        return out, run.call_count, [call.args[0] for call in sleep.call_args_list]

    def test_a_temporary_failure_is_tried_again(self):
        for problem in ("gh: Bad Gateway (HTTP 502)", "HTTP 429: too many",
                        'non-200 OK status code: 502 Bad Gateway body: "<html>"', "non-200 OK status code: 429 Too Many Requests",
                        'Post "https://api.github.com/graphql": EOF', "stream error: stream ID 1; INTERNAL_ERROR; received from peer",
                        "http2: server sent GOAWAY", "write: broken pipe", "connect: network is unreachable", "API rate limit exceeded", "net/http: TLS handshake timeout",
                        "dial tcp: i/o timeout", "read: connection reset by peer", "error connecting to api.github.com", "unexpected EOF",
                        "GraphQL: Something went wrong while executing your query",
                        "GraphQL: Base branch was modified. Review and try the merge again. (mergePullRequest)"):
            with self.subTest(problem=problem):
                self.assertEqual(self.run_gh((1, "", problem), (0, "ok", "")), ("ok", 2, [5]))

    def test_it_gives_up_after_the_last_wait(self):
        out, calls, waits = self.run_gh(*[(1, "", "HTTP 503")] * 4)
        self.assertIsInstance(out, subprocess.CalledProcessError)
        self.assertEqual((calls, waits), (4, [5, 15, 30]))

    def test_the_error_stays_in_one_annotation(self):
        done = subprocess.CompletedProcess(["gh"], 1, "", "50% done\n::add-mask::x\n")
        with mock.patch.object(subprocess, "run", return_value=done), mock.patch("builtins.print") as printed:
            with self.assertRaises(subprocess.CalledProcessError):
                ci_self_update.gh("api")
        printed.assert_called_once_with("::error title=gh api::50%25 done%0A::add-mask::x")

    def test_a_refusal_is_not_tried_again(self):
        for problem in ("gh: Not Found (HTTP 404)", "HTTP 403: Resource not accessible by integration", "HTTP 401: Bad credentials",
                        "GraphQL: Head branch was modified. Review and try the merge again. (mergePullRequest)",
                        "the base branch policy prohibits the merge"):
            with self.subTest(problem=problem):
                out, calls, waits = self.run_gh((1, "", problem))
                self.assertIsInstance(out, subprocess.CalledProcessError)
                self.assertEqual((calls, waits), (1, []))


class ActionTests(unittest.TestCase):
    def test_the_action_takes_the_pr_number_and_names_no_required_check(self):
        action = yaml.safe_load(ACTION.read_text(encoding="utf-8"))
        self.assertTrue(action["inputs"]["pr-number"]["required"])
        self.assertTrue(action["inputs"]["allowed-authors"]["required"])
        self.assertNotIn("default", action["inputs"]["allowed-authors"])
        self.assertNotIn("required-check", action["inputs"])
        self.assertEqual(action["inputs"]["head-sha"]["default"], "${{ github.event.pull_request.head.sha }}")
        self.assertEqual(action["inputs"]["check-run-id"]["default"], "${{ job.check_run_id }}")
        self.assertEqual(action["runs"]["steps"][0]["env"]["CHECK_RUN_ID"], "${{ inputs.check-run-id }}")
        self.assertEqual(action["inputs"]["not-waited"]["default"], "title-recheck.yml,recheck.yml")
        self.assertEqual(action["runs"]["steps"][0]["env"]["NOT_WAITED"], "${{ inputs.not-waited }}")

    def test_no_organization_is_named(self):
        text = ACTION.read_text(encoding="utf-8") + (ACTIONS / "ci-self-update" / "ci_self_update.py").read_text(encoding="utf-8")
        self.assertNotRegex(text, r"(?i)kings-agent|maria|cacau")


if __name__ == "__main__":
    unittest.main()
