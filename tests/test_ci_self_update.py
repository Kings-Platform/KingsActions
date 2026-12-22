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
       "ALLOWED_AUTHORS": "kings-agent[bot]", "ALLOWED_PATHS": ".github/", "HEAD_SHA": "abc"}


def pull(author="kings-agent[bot]", title="[KTK-1][NONE] CI", draft=False, base="main", default="main"):
    return {"user": {"login": author}, "title": title, "draft": draft,
            "head": {"sha": "abc"}, "base": {"ref": base, "repo": {"default_branch": default}}}


class Gh:
    """Stands in for `gh`: answers the reads and records every call."""

    def __init__(self, pull_data, files, authors=("kings-agent[bot]",)):
        self.pull_data, self.files, self.authors, self.calls = pull_data, files, list(authors), []

    def __call__(self, *args, check=True):
        self.calls.append(args)
        if args[0] == "api" and args[1] == "--paginate" and "/commits" in args[2]:
            return "\n".join(self.authors)
        if args[0] == "api" and args[1] == "--paginate":
            return "\n".join(self.files)
        if args[0] == "api" and len(args) == 2:
            return json.dumps(self.pull_data)
        return ""


def run_main(pull_data, files, authors=("kings-agent[bot]",), **env_extra):
    gh = Gh(pull_data, files, authors)
    with mock.patch.dict(os.environ, {**ENV, **env_extra}), mock.patch.object(ci_self_update, "gh", gh), mock.patch("builtins.print"):
        ci_self_update.main()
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
        self.assertEqual(len(gh.calls), 4)
        self.assertFalse(any("--auto" in call for call in gh.calls))

    def test_no_check_is_read(self):
        gh = run_main(pull(), [".github/a.yml"])
        self.assertFalse(any("check-runs" in part for call in gh.calls for part in call))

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
    def test_the_action_takes_the_pr_number_and_reads_no_check(self):
        action = yaml.safe_load(ACTION.read_text(encoding="utf-8"))
        self.assertTrue(action["inputs"]["pr-number"]["required"])
        self.assertTrue(action["inputs"]["allowed-authors"]["required"])
        self.assertNotIn("default", action["inputs"]["allowed-authors"])
        self.assertNotIn("required-check", action["inputs"])
        self.assertEqual(action["inputs"]["head-sha"]["default"], "${{ github.event.pull_request.head.sha }}")

    def test_no_organization_is_named(self):
        text = ACTION.read_text(encoding="utf-8") + (ACTIONS / "ci-self-update" / "ci_self_update.py").read_text(encoding="utf-8")
        self.assertNotRegex(text, r"(?i)kings-agent|maria|cacau")


if __name__ == "__main__":
    unittest.main()
