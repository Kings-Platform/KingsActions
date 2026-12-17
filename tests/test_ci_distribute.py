import base64
import hashlib
import json
import os
import re
import subprocess
import tempfile
import unittest
from pathlib import Path
from unittest import mock
from urllib.parse import unquote

import yaml

from loader import ACTIONS, load

dist = load("ci-distribute/ci_distribute.py")

ACTION = ACTIONS / "ci-distribute" / "action.yml"
ENV = {
    "SOURCE_DIR": "callers", "OWNER": "o", "ALLOWED_PATHS": ".github/", "BRANCH": "ci/distribute", "PR_TITLE": "Update CI",
    "LABELS": "", "NOTIFY": "", "WAIT_MINUTES": "0", "REPOSITORY": "o/central",
}
WORKFLOW = ".github/workflows/pr.yml"
CALLER = f"callers/app/{WORKFLOW}"


def blob_sha(data: bytes) -> str:
    return hashlib.sha1(b"blob %d\0" % len(data) + data).hexdigest()


class Central:
    """A real git repository standing for the central one."""

    def __init__(self, folder: str):
        self.path = Path(folder)
        self.git("init", "-q", "-b", "main")
        self.git("config", "user.name", "t")
        self.git("config", "user.email", "t@example.com")

    def git(self, *args: str) -> str:
        return subprocess.run(["git", *args], cwd=self.path, check=True, capture_output=True, text=True).stdout.strip()

    def commit(self, files: dict[str, bytes | str | None], executable: tuple[str, ...] = ()) -> str:
        for name, data in files.items():
            path = self.path / name
            if data is None:
                path.unlink()
                continue
            path.parent.mkdir(parents=True, exist_ok=True)
            path.write_bytes(data if isinstance(data, bytes) else data.encode())
            path.chmod(0o755 if name in executable else 0o644)
        self.git("add", "-A")
        self.git("commit", "-q", "-m", "change")
        return self.git("rev-parse", "HEAD")

    def shallow_clone(self, folder: str) -> Path:
        subprocess.run(["git", "clone", "-q", "--depth", "1", f"file://{self.path}", folder], check=True, capture_output=True)
        return Path(folder)


class Target:
    """A target repository: just enough of the Git Data API to read it and to push a commit."""

    def __init__(self, files: dict[str, bytes] | None = None, labels=("ci",)):
        self.default, self.labels = "main", set(labels)
        self.blobs, self.trees, self.commits, self.refs = {}, {}, {}, {}
        self.prs, self.states, self.writes = [], {}, []
        self.fail = self.truncated = False
        self.past: set[str] = set()  # paths an earlier commit of the default branch had
        self.refs["main"] = self.add_commit(self.make_tree({path: ("100644", self.put(data)) for path, data in (files or {}).items()}), [], "init")

    def put(self, data: bytes) -> str:
        sha = blob_sha(data)
        self.blobs[sha] = data
        return sha

    def make_tree(self, entries: dict) -> str:
        tree = "t" + hashlib.sha1(repr(sorted(entries.items())).encode()).hexdigest()[:10]
        self.trees[tree] = entries
        return tree

    def add_commit(self, tree: str, parents: list[str], message: str) -> str:
        sha = f"c{len(self.commits) + 1}"
        self.commits[sha] = {"tree": tree, "parents": parents, "message": message}
        return sha

    def tip(self, branch: str = "main") -> str:
        return self.refs[branch]

    def files(self, branch: str = "main") -> dict[str, tuple[str, bytes]]:
        return {path: (mode, self.blobs[sha]) for path, (mode, sha) in self.trees[self.commits[self.refs[branch]]["tree"]].items()}

    def foreign_commit(self, branch: str = "ci/distribute", message: str = "hand edit") -> None:
        self.refs[branch] = self.add_commit(self.commits[self.tip()]["tree"], [self.tip()], message)

    def open_pr(self, head: str = "ci/distribute") -> int:
        self.prs.append({"number": 40 + len(self.prs), "head": head, "base": "main", "labels": []})
        return self.prs[-1]["number"]

    def ahead(self, base: str, head: str) -> list[str]:
        seen, stack = set(), [self.refs[base]]
        while stack:
            sha = stack.pop()
            if sha not in seen:
                seen.add(sha)
                stack.extend(self.commits[sha]["parents"])
        out, stack = [], [self.refs[head]]
        while stack:
            sha = stack.pop()
            if sha not in seen:
                seen.add(sha)
                out.append(sha)
                stack.extend(self.commits[sha]["parents"])
        return out

    def handle(self, method: str, tail: str, body: dict | None, repo: str):
        if method != "GET":
            self.writes.append((method, tail, body))
        if tail == "":
            return {"default_branch": self.default}
        if tail.startswith("branches/"):
            return self.refs.get(unquote(tail.split("/", 1)[1]), "")
        if tail.startswith("git/commits/"):
            commit = self.commits[tail.rsplit("/", 1)[1]]
            return {"tree": {"sha": commit["tree"]}, "parents": [{"sha": sha} for sha in commit["parents"]]}
        if tail.startswith("git/trees/"):
            tree = self.trees[tail.split("/")[2].split("?")[0]]
            return {"truncated": self.truncated, "tree": [{"path": p, "type": "blob", "mode": m, "sha": s} for p, (m, s) in tree.items()]}
        if tail == "git/blobs":
            return {"sha": self.put(base64.b64decode(body["content"]))}
        if tail == "git/trees":
            entries = dict(self.trees[body["base_tree"]])
            for entry in body["tree"]:
                if entry["sha"] is None:
                    entries.pop(entry["path"], None)
                else:
                    entries[entry["path"]] = (entry["mode"], entry["sha"])
            return {"sha": self.make_tree(entries)}
        if tail == "git/commits":
            return {"sha": self.add_commit(body["tree"], body["parents"], body["message"])}
        if tail == "git/refs":
            self.refs[body["ref"].removeprefix("refs/heads/")] = body["sha"]
            return {}
        if tail.startswith("git/refs/heads/"):
            self.refs[unquote(tail.removeprefix("git/refs/heads/"))] = body["sha"]
            return {}
        if tail.startswith("compare/"):
            base, head = (unquote(part) for part in tail.removeprefix("compare/").split("...", 1))
            commits = self.ahead(base, head)
            return {"total_commits": len(commits), "commits": [{"commit": {"message": self.commits[sha]["message"]}} for sha in commits]}
        if tail.startswith("commits?"):
            path = unquote(re.search(r"path=([^&]+)", tail).group(1))
            return [{"sha": "x"}] if path in self.past or path in self.files() else []
        if tail.startswith("labels"):
            return "\n".join(sorted(self.labels))
        if tail.startswith("pulls?"):
            return "\n".join(f"{pr['number']}\t{pr['head']}\to/app" for pr in self.prs if pr["base"] == "main")
        if tail == "pulls":
            self.prs.append({"number": 40 + len(self.prs), "head": body["head"], "base": body["base"], "labels": [], "draft": body["draft"], "body": body["body"], "title": body["title"]})
            return {"number": self.prs[-1]["number"]}
        if tail.startswith("pulls/") and method == "PATCH":
            self.prs[int(tail.split("/")[1]) - 40].update(body)
            return {}
        if tail.startswith("pulls/"):
            queue = self.states.get(int(tail.split("/")[1]), ["open"])
            return queue.pop(0) if len(queue) > 1 else queue[0]
        if tail.endswith("/labels"):
            self.prs[int(tail.split("/")[1]) - 40]["labels"] = body["labels"]
            return {}
        raise AssertionError(f"unexpected call: {method} {tail}")


class Hub:
    """Stands in for `gh`: the target repositories by name and the central repository's pull request comments."""

    def __init__(self, targets: dict[str, Target] | None = None, central_prs=("7",)):
        self.targets = targets or {}
        self.central_prs, self.comments, self.calls, self.touched = list(central_prs), [], [], set()

    def __call__(self, *args, check=True, body=None):
        self.calls.append((args, body))
        words, method, jq, path = list(args[1:]), "", "", ""
        while words:
            word = words.pop(0)
            if word == "--method":
                method = words.pop(0)
            elif word == "--jq":
                jq = words.pop(0)
            elif word != "--paginate":
                path = word
        method = method or ("POST" if body is not None else "GET")
        repo, tail = re.match(r"repos/([^/]+/[^/?]+)/?(.*)", path).groups()
        self.touched.add(repo)
        if repo == "o/central":
            return self.central(method, tail, body, jq)
        target = self.targets[repo]
        if target.fail:
            if check:
                raise subprocess.CalledProcessError(1, "gh", "", "HTTP 403: no access\nsecond line")
            return ""
        out = target.handle(method, tail, body, repo)
        return out if isinstance(out, str) else json.dumps(out)

    def central(self, method: str, tail: str, body: dict | None, jq: str) -> str:
        if tail.endswith("/pulls"):
            return "\n".join(self.central_prs)
        if method == "GET":
            marker = re.search(r'contains\("(.*?)"\)', jq).group(1)
            return "\n".join(str(c["id"]) for c in self.comments if marker in c["body"])
        if method == "PATCH":
            next(c for c in self.comments if c["id"] == int(tail.rsplit("/", 1)[1]))["body"] = body["body"]
            return ""
        self.comments.append({"id": 100 + len(self.comments), "body": body["body"]})
        return ""

    def writes(self, repo: str = "o/app") -> list:
        return self.targets[repo].writes


class Clock:
    def __init__(self):
        self.now = 0.0
        self.slept = 0

    def monotonic(self) -> float:
        return self.now

    def sleep(self, seconds: float) -> None:
        self.now += seconds
        self.slept += 1


def run(central: Central, hub: Hub, workspace=None, **env) -> Hub:
    with tempfile.TemporaryDirectory() as folder:
        output, summary = Path(folder) / "out", Path(folder) / "summary"
        full = {**ENV, "GITHUB_WORKSPACE": str(workspace or central.path), "SHA": central.git("rev-parse", "HEAD"),
                "GITHUB_OUTPUT": str(output), "GITHUB_STEP_SUMMARY": str(summary), **env}
        hub.clock = Clock()
        with mock.patch.dict(os.environ, full), mock.patch.object(dist, "gh", hub), mock.patch.object(dist.time, "sleep", hub.clock.sleep), \
                mock.patch.object(dist.time, "monotonic", hub.clock.monotonic), mock.patch("builtins.print") as out:
            try:
                dist.main()
                hub.code, hub.message = 0, ""
            except SystemExit as exit_:
                hub.code, hub.message = 1, str(exit_.code)
        hub.pull_requests = json.loads(dict(line.split("=", 1) for line in output.read_text().splitlines())["pull-requests"]) if output.exists() else None
        hub.summary = summary.read_text(encoding="utf-8") if summary.exists() else ""
        hub.printed = "\n".join(str(call.args[0]) for call in out.call_args_list)
    return hub


class Base(unittest.TestCase):
    def setUp(self):
        self._folder = tempfile.TemporaryDirectory()
        self.addCleanup(self._folder.cleanup)
        self.central = Central(self._folder.name)

    def comment(self, hub: Hub) -> str:
        self.assertEqual(len(hub.comments), 1)
        return hub.comments[0]["body"]


class NothingToDoTests(Base):
    def test_no_difference_changes_nothing_and_exits_clean(self):
        self.central.commit({CALLER: "v1"})
        hub = run(self.central, Hub({"o/app": Target({WORKFLOW: b"v1"})}))
        self.assertEqual((hub.code, hub.pull_requests, hub.writes(), hub.comments), (0, [], [], []))
        self.assertIn("Já está em dia", hub.summary)

    def test_a_folder_without_files_and_a_file_under_the_source_dir_itself_are_ignored(self):
        self.central.commit({"callers/README.md": "x", "callers/app/.github/.keep": "v1"})
        hub = run(self.central, Hub({"o/app": Target({".github/.keep": b"v1"})}))
        self.assertEqual(hub.code, 0)
        self.assertEqual(hub.touched, {"o/central", "o/app"})


class ChangeTests(Base):
    def test_a_new_file_is_added_in_one_commit_on_the_default_tip(self):
        self.central.commit({CALLER: "v1"})
        app = Target({"README.md": b"hi"})
        tip = app.tip()
        hub = run(self.central, Hub({"o/app": app}))
        self.assertEqual(hub.code, 0)
        self.assertEqual(app.files("ci/distribute"), {"README.md": ("100644", b"hi"), WORKFLOW: ("100644", b"v1")})
        self.assertEqual(app.commits[app.tip("ci/distribute")]["parents"], [tip])
        self.assertEqual(app.tip(), tip)
        self.assertTrue(app.commits[app.tip("ci/distribute")]["message"].endswith(dist.TRAILER))
        self.assertEqual(hub.pull_requests, [{"repository": "o/app", "number": 40, "url": "https://github.com/o/app/pull/40", "state": "open"}])

    def test_the_pr_is_ready_in_portuguese_and_links_the_central_pr(self):
        self.central.commit({CALLER: "v1"})
        app = Target()
        run(self.central, Hub({"o/app": app}), GITHUB_SERVER_URL="https://example.test")
        pr = app.prs[0]
        self.assertEqual((pr["title"], pr["head"], pr["base"], pr["draft"]), ("Update CI", "ci/distribute", "main", False))
        self.assertIn("cópia oficial", pr["body"])
        self.assertIn(f"- `{WORKFLOW}` (novo)", pr["body"])
        self.assertIn("https://example.test/o/central/pull/7", pr["body"])

    def test_without_a_central_pr_the_body_links_the_commit(self):
        sha = self.central.commit({CALLER: "v1"})
        app = Target()
        run(self.central, Hub({"o/app": app}, central_prs=()))
        self.assertIn(f"/commit/{sha}", app.prs[0]["body"])

    def test_an_older_distributed_version_is_updated(self):
        self.central.commit({CALLER: "v1"})
        self.central.commit({CALLER: "v2"})
        app = Target({WORKFLOW: b"v1"})
        hub = run(self.central, Hub({"o/app": app}))
        self.assertEqual(hub.code, 0)
        self.assertEqual(app.files("ci/distribute")[WORKFLOW][1], b"v2")
        self.assertIn("(atualizado)", app.prs[0]["body"])

    def test_a_target_several_versions_behind_is_updated_straight_to_the_latest(self):
        for version in ("v1", "v2", "v3", "v4"):
            self.central.commit({CALLER: version})
        app = Target({WORKFLOW: b"v2"})
        run(self.central, Hub({"o/app": app}))
        self.assertEqual(app.files("ci/distribute")[WORKFLOW][1], b"v4")

    def test_an_executable_keeps_its_mode_and_binary_and_utf8_content_survive(self):
        binary = bytes(range(256)) + b"\x00\xff"
        self.central.commit({"callers/app/.github/run.sh": "#!/bin/sh\necho ação\n", "callers/app/.github/logo.bin": binary, CALLER: "v1"},
                            executable=("callers/app/.github/run.sh",))
        app = Target()
        run(self.central, Hub({"o/app": app}))
        files = app.files("ci/distribute")
        self.assertEqual(files[".github/run.sh"], ("100755", "#!/bin/sh\necho ação\n".encode()))
        self.assertEqual(files[".github/logo.bin"], ("100644", binary))
        self.assertEqual(files[WORKFLOW][0], "100644")

    def test_each_repository_gets_its_own_pr(self):
        self.central.commit({CALLER: "v1", "callers/web/.github/ci.yml": "w1"})
        app, web = Target(), Target()
        hub = run(self.central, Hub({"o/app": app, "o/web": web}))
        self.assertEqual([p["repository"] for p in hub.pull_requests], ["o/app", "o/web"])
        self.assertEqual(web.files("ci/distribute")[".github/ci.yml"][1], b"w1")


class DriftTests(Base):
    def test_a_file_edited_in_the_target_is_never_overwritten_and_is_reported(self):
        self.central.commit({CALLER: "v1"})
        self.central.commit({CALLER: "v2"})
        app = Target({WORKFLOW: b"edited by hand"})
        hub = run(self.central, Hub({"o/app": app}))
        self.assertEqual((hub.code, hub.writes(), hub.pull_requests), (1, [], []))
        self.assertIn(f"`{WORKFLOW}`", self.comment(hub))
        self.assertIn("Divergência", self.comment(hub))
        self.assertIn("Divergência", hub.summary)

    def test_a_file_deleted_in_the_target_after_it_was_distributed_is_drift_not_a_new_file(self):
        self.central.commit({CALLER: "v1"})
        self.central.commit({CALLER: "v2"})
        app = Target()
        app.past.add(WORKFLOW)
        hub = run(self.central, Hub({"o/app": app}))
        self.assertEqual((hub.code, hub.writes()), (1, []))
        self.assertIn("Divergência", self.comment(hub))

    def test_a_new_file_whose_first_version_never_reached_the_target_is_added(self):
        self.central.commit({CALLER: "v1"})
        self.central.commit({CALLER: "v2"})
        app = Target()
        hub = run(self.central, Hub({"o/app": app}))
        self.assertEqual((hub.code, app.files("ci/distribute")[WORKFLOW][1]), (0, b"v2"))

    def test_drift_in_one_file_does_not_stop_the_other_files(self):
        self.central.commit({CALLER: "v1", "callers/app/.github/b.yml": "b1"})
        self.central.commit({CALLER: "v2", "callers/app/.github/b.yml": "b2"})
        app = Target({WORKFLOW: b"edited", ".github/b.yml": b"b1"})
        hub = run(self.central, Hub({"o/app": app}))
        self.assertEqual(hub.code, 1)
        files = app.files("ci/distribute")
        self.assertEqual((files[".github/b.yml"][1], files[WORKFLOW][1]), (b"b2", b"edited"))


class CentralDeletionTests(Base):
    def setUp(self):
        super().setUp()
        self.central.commit({CALLER: "v1", "callers/app/.github/old.yml": "o1"})
        self.central.commit({"callers/app/.github/old.yml": None})

    def test_a_removed_file_with_a_distributed_content_is_deleted_in_the_target(self):
        app = Target({WORKFLOW: b"v1", ".github/old.yml": b"o1"})
        hub = run(self.central, Hub({"o/app": app}))
        self.assertEqual(hub.code, 0)
        self.assertEqual(list(app.files("ci/distribute")), [WORKFLOW])
        self.assertIn("(removido)", app.prs[0]["body"])

    def test_a_removed_file_with_unknown_content_is_drift_and_stays(self):
        app = Target({WORKFLOW: b"v1", ".github/old.yml": b"mine"})
        hub = run(self.central, Hub({"o/app": app}))
        self.assertEqual((hub.code, hub.writes()), (1, []))
        self.assertIn("old.yml", self.comment(hub))

    def test_a_removed_file_already_absent_is_nothing(self):
        hub = run(self.central, Hub({"o/app": Target({WORKFLOW: b"v1"})}))
        self.assertEqual((hub.code, hub.writes(), hub.comments), (0, [], []))

    def test_a_removed_file_outside_allowed_paths_is_never_deleted(self):
        self.central.commit({"callers/app/scripts/x.sh": "s1"})
        self.central.commit({"callers/app/scripts/x.sh": None})
        app = Target({WORKFLOW: b"v1", "scripts/x.sh": b"s1"})
        hub = run(self.central, Hub({"o/app": app}))
        self.assertEqual((hub.code, app.writes), (0, []))

    def test_a_vanished_repository_folder_is_left_alone_entirely(self):
        self.central.commit({"callers/web/.github/ci.yml": "w1"})
        self.central.commit({CALLER: None, "callers/web/.github/ci.yml": "w2"})
        hub = run(self.central, Hub({"o/app": Target({WORKFLOW: b"v1"}), "o/web": Target({".github/ci.yml": b"w1"})}))
        self.assertNotIn("o/app", hub.touched)
        self.assertEqual([p["repository"] for p in hub.pull_requests], ["o/web"])


class ValidationTests(Base):
    def test_a_path_outside_allowed_paths_is_an_error_before_anything_is_called(self):
        self.central.commit({CALLER: "v1", "callers/app/scripts/deploy.sh": "x"})
        hub = run(self.central, Hub({"o/app": Target()}))
        self.assertEqual(hub.code, 1)
        self.assertIn("outside allowed-paths", hub.message)
        self.assertEqual(hub.calls, [])

    def test_allowed_paths_is_a_list_of_prefixes(self):
        self.central.commit({CALLER: "v1", "callers/app/scripts/deploy.sh": "x"})
        app = Target()
        hub = run(self.central, Hub({"o/app": app}), ALLOWED_PATHS=".github/, scripts/")
        self.assertEqual(hub.code, 0)
        self.assertIn("scripts/deploy.sh", app.files("ci/distribute"))

    def test_an_invalid_repository_name_is_an_error_before_anything_is_called(self):
        self.central.commit({"callers/bad name/.github/x.yml": "x"})
        hub = run(self.central, Hub())
        self.assertIn("not a valid repository name", hub.message)
        self.assertEqual(hub.calls, [])

    def test_a_symlink_is_not_distributed(self):
        self.central.commit({CALLER: "v1"})
        (self.central.path / "callers/app/.github/link").symlink_to("workflows")
        self.central.commit({})
        hub = run(self.central, Hub())
        self.assertIn("mode 120000", hub.message)

    def test_a_shallow_clone_is_refused(self):
        self.central.commit({CALLER: "v1"})
        self.central.commit({CALLER: "v2"})
        with tempfile.TemporaryDirectory() as folder:
            clone = self.central.shallow_clone(f"{folder}/clone")
            hub = run(self.central, Hub(), workspace=clone)
        self.assertIn("shallow clone", hub.message)
        self.assertEqual(hub.calls, [])

    def test_wait_minutes_must_be_a_number(self):
        self.central.commit({CALLER: "v1"})
        self.assertIn("wait-minutes", run(self.central, Hub(), WAIT_MINUTES="soon").message)


class FailureTests(Base):
    def test_a_failing_repository_is_reported_and_the_others_go_on(self):
        self.central.commit({CALLER: "v1", "callers/web/.github/ci.yml": "w1"})
        app, web = Target(), Target()
        app.fail = True
        hub = run(self.central, Hub({"o/app": app, "o/web": web}))
        self.assertEqual(hub.code, 1)
        self.assertEqual([p["repository"] for p in hub.pull_requests], ["o/web"])
        self.assertIn("Falhou: HTTP 403: no access", self.comment(hub))
        self.assertNotIn("second line", self.comment(hub))

    def test_a_truncated_tree_fails_that_repository(self):
        self.central.commit({CALLER: "v1"})
        app = Target()
        app.truncated = True
        hub = run(self.central, Hub({"o/app": app}))
        self.assertEqual((hub.code, app.writes), (1, []))
        self.assertIn("too large", self.comment(hub))

    def test_a_missing_label_fails_that_repository_before_anything_is_written(self):
        self.central.commit({CALLER: "v1"})
        app = Target(labels=("other",))
        hub = run(self.central, Hub({"o/app": app}), LABELS="ci")
        self.assertEqual((hub.code, app.writes), (1, []))
        self.assertIn("label not found: ci", self.comment(hub))

    def test_labels_are_applied(self):
        self.central.commit({CALLER: "v1"})
        app = Target(labels=("ci", "bot"))
        run(self.central, Hub({"o/app": app}), LABELS="ci, bot")
        self.assertEqual(app.prs[0]["labels"], ["ci", "bot"])


class BranchTests(Base):
    def setUp(self):
        super().setUp()
        self.central.commit({CALLER: "v1"})

    def test_a_branch_with_a_foreign_commit_is_blocked_and_untouched(self):
        app = Target()
        app.foreign_commit()
        before = app.tip("ci/distribute")
        hub = run(self.central, Hub({"o/app": app}))
        self.assertEqual((hub.code, hub.pull_requests), (1, []))
        self.assertEqual(app.tip("ci/distribute"), before)
        self.assertEqual(app.writes, [])
        self.assertIn("nada foi alterado", self.comment(hub))

    def test_a_foreign_commit_below_one_of_ours_blocks_too(self):
        app = Target()
        app.foreign_commit()
        app.refs["ci/distribute"] = app.add_commit(app.commits[app.tip("ci/distribute")]["tree"], [app.tip("ci/distribute")], f"x\n\n{dist.TRAILER}")
        self.assertEqual(run(self.central, Hub({"o/app": app})).code, 1)
        self.assertEqual(app.writes, [])

    def test_a_branch_made_only_by_this_action_is_moved_with_force(self):
        self.central.commit({CALLER: "v2"})
        app = Target({WORKFLOW: b"v1"})
        run(self.central, Hub({"o/app": app}))
        self.assertEqual(app.files("ci/distribute")[WORKFLOW][1], b"v2")
        self.central.commit({CALLER: "v3"})
        hub = run(self.central, Hub({"o/app": app}))
        patch = [w for w in app.writes if w[0] == "PATCH" and w[1].startswith("git/")]
        self.assertEqual((hub.code, len(patch), patch[0][2]["force"]), (0, 1, True))
        self.assertEqual(app.files("ci/distribute")[WORKFLOW][1], b"v3")
        self.assertEqual(app.commits[app.tip("ci/distribute")]["parents"], [app.tip()])

    def test_a_leftover_branch_already_merged_is_reused(self):
        app = Target()
        app.refs["ci/distribute"] = app.tip()
        hub = run(self.central, Hub({"o/app": app}))
        self.assertEqual(hub.code, 0)
        self.assertEqual(app.files("ci/distribute")[WORKFLOW][1], b"v1")

    def test_a_branch_name_is_quoted_in_api_paths(self):
        app = Target()
        hub = run(self.central, Hub({"o/app": app}), BRANCH="ci/x y")
        paths = [args[1] for args, _ in hub.calls if args[1].startswith("repos/o/app/branches/")]
        self.assertIn("repos/o/app/branches/ci%2Fx%20y", paths)

    def test_nothing_to_change_leaves_a_leftover_pr_and_its_foreign_branch_alone(self):
        app = Target({WORKFLOW: b"v1"})
        app.foreign_commit()
        app.open_pr()
        hub = run(self.central, Hub({"o/app": app}))
        self.assertEqual((hub.code, app.writes), (0, []))
        self.assertIn("left as it is", hub.printed)


class IdempotenceTests(Base):
    def test_a_rerun_neither_pushes_nor_opens_another_pr(self):
        self.central.commit({CALLER: "v1"})
        app = Target()
        run(self.central, Hub({"o/app": app}))
        commits, tip = len(app.commits), app.tip("ci/distribute")
        hub = run(self.central, Hub({"o/app": app}))
        self.assertEqual((len(app.commits), app.tip("ci/distribute"), len(app.prs)), (commits, tip, 1))
        self.assertEqual([w for w in app.writes if w[0] == "PATCH" and w[1].startswith("git/")], [])
        self.assertEqual(hub.pull_requests[0]["number"], 40)

    def test_an_open_pr_of_the_branch_is_reused(self):
        self.central.commit({CALLER: "v1"})
        app = Target()
        number = app.open_pr()
        hub = run(self.central, Hub({"o/app": app}))
        self.assertEqual((len(app.prs), hub.pull_requests[0]["number"]), (1, number))
        self.assertIn(f"`{WORKFLOW}` (novo)", app.prs[0]["body"])


class WaitTests(Base):
    def setUp(self):
        super().setUp()
        self.central.commit({CALLER: "v1"})

    def polls(self, hub) -> int:
        return len([a for a, _ in hub.calls if re.match(r"repos/o/app/pulls/\d+$", a[1])])

    def test_a_merged_pr_ends_the_wait_and_exits_clean(self):
        app = Target()
        app.states[40] = ["open", "open", "merged"]
        hub = run(self.central, Hub({"o/app": app}), WAIT_MINUTES="30")
        self.assertEqual((hub.code, hub.pull_requests[0]["state"], hub.clock.slept, hub.comments), (0, "merged", 2, []))
        self.assertIn("PR integrado", hub.summary)

    def test_a_closed_pr_is_a_problem(self):
        app = Target()
        app.states[40] = ["closed"]
        hub = run(self.central, Hub({"o/app": app}), WAIT_MINUTES="30")
        self.assertEqual((hub.code, hub.pull_requests[0]["state"]), (1, "closed"))
        self.assertIn("fechado sem merge", self.comment(hub))

    def test_the_wait_is_bounded_and_a_pr_still_open_is_a_problem(self):
        hub = run(self.central, Hub({"o/app": Target()}), WAIT_MINUTES="2")
        self.assertEqual((hub.code, hub.pull_requests[0]["state"], hub.clock.slept), (1, "open", 4))
        self.assertIn("não integrado", self.comment(hub))

    def test_no_wait_never_polls_and_an_open_pr_is_fine(self):
        hub = run(self.central, Hub({"o/app": Target()}), WAIT_MINUTES="0")
        self.assertEqual((hub.code, self.polls(hub), hub.comments), (0, 0, []))
        self.assertIn("PR aberto", hub.summary)

    def test_an_unreadable_poll_counts_as_open(self):
        with mock.patch.object(dist, "gh", return_value=""):
            self.assertEqual(dist.pull_state("o/app", "1"), "open")


class ReportTests(Base):
    def setUp(self):
        super().setUp()
        self.central.commit({CALLER: "v1"})
        self.central.commit({CALLER: "v2"})

    def drifted(self):
        return Hub({"o/app": Target({WORKFLOW: b"edited"})})

    def test_the_comment_mentions_the_notify_target_and_has_a_hidden_marker_with_the_sha(self):
        hub = run(self.central, self.drifted(), NOTIFY="@org/team")
        body = self.comment(hub)
        self.assertTrue(body.startswith(f"<!-- ci-distribute:{self.central.git('rev-parse', 'HEAD')} -->"))
        self.assertIn("@org/team ", body)
        self.assertIn("| Repositório | O que aconteceu | Link |", body)

    def test_a_rerun_updates_the_same_comment(self):
        hub = self.drifted()
        run(self.central, hub)
        run(self.central, hub, NOTIFY="gui")
        self.assertIn("@gui ", self.comment(hub))
        self.assertEqual(len([1 for args, _ in hub.calls if "PATCH" in args]), 1)

    def test_a_new_commit_gets_its_own_comment(self):
        hub = self.drifted()
        run(self.central, hub)
        self.central.commit({CALLER: "v3"})
        run(self.central, hub)
        self.assertEqual(len(hub.comments), 2)

    def test_no_central_pr_means_no_comment_but_warnings_and_exit_1(self):
        hub = run(self.central, Hub({"o/app": Target({WORKFLOW: b"edited"})}, central_prs=()))
        self.assertEqual((hub.code, hub.comments), (1, []))
        self.assertIn("report comment skipped", hub.printed)
        self.assertIn("::warning title=ci-distribute::o/app", hub.printed)

    def test_all_good_writes_the_summary_but_no_comment(self):
        hub = run(self.central, Hub({"o/app": Target({WORKFLOW: b"v1"})}))
        self.assertEqual((hub.code, hub.comments), (0, []))
        self.assertIn("| o/app |", hub.summary)

    def test_a_pipe_in_a_cell_does_not_break_the_table(self):
        self.assertEqual(dist.cell("a | b\nc"), "a \\| b c")


class GhTests(unittest.TestCase):
    def test_failure_raises_or_returns_nothing(self):
        done = subprocess.CompletedProcess(["gh"], 1, "error body", "boom")
        with mock.patch.object(subprocess, "run", return_value=done), mock.patch("builtins.print"):
            with self.assertRaises(subprocess.CalledProcessError):
                dist.gh("api", "x")
            self.assertEqual(dist.gh("api", "x", check=False), "")

    def test_a_body_goes_through_stdin_never_the_command_line(self):
        done = subprocess.CompletedProcess(["gh"], 0, "{}", "")
        with mock.patch.object(subprocess, "run", return_value=done) as run_:
            dist.gh("api", "x", body={"a": ["b"]})
        self.assertEqual(run_.call_args.args[0][-2:], ["--input", "-"])
        self.assertEqual(run_.call_args.kwargs["input"], '{"a": ["b"]}')
        self.assertNotIn("shell", run_.call_args.kwargs)


class ActionTests(unittest.TestCase):
    def setUp(self):
        self.action = yaml.safe_load(ACTION.read_text(encoding="utf-8"))

    def test_inputs_and_outputs(self):
        inputs = self.action["inputs"]
        self.assertTrue(inputs["github-token"]["required"] and inputs["title"]["required"])
        self.assertEqual((inputs["source-dir"]["default"], inputs["allowed-paths"]["default"], inputs["branch"]["default"], inputs["wait-minutes"]["default"]),
                         ("callers", ".github/", "ci/distribute", "30"))
        self.assertEqual(set(self.action["outputs"]), {"pull-requests"})

    def test_every_env_the_script_reads_is_passed(self):
        env = set(self.action["runs"]["steps"][0]["env"])
        read = set(re.findall(r'env(?:\.get)?[\[(]"([A-Z_]+)"', (ACTIONS / "ci-distribute" / "ci_distribute.py").read_text(encoding="utf-8")))
        self.assertEqual(read - {"GITHUB_WORKSPACE", "GITHUB_SERVER_URL", "GITHUB_STEP_SUMMARY", "GITHUB_OUTPUT"} - env, set())

    def test_no_organization_is_named(self):
        text = ACTION.read_text(encoding="utf-8") + (ACTIONS / "ci-distribute" / "ci_distribute.py").read_text(encoding="utf-8")
        self.assertNotRegex(text, r"(?i)kings|maria|cacau|ktk")


if __name__ == "__main__":
    unittest.main()
