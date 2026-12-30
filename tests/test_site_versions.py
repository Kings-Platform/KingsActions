import io
import json
import os
import re
import shutil
import subprocess
import tempfile
import unittest
import zipfile
from contextlib import redirect_stdout
from pathlib import Path
from subprocess import CompletedProcess
from unittest import mock

from loader import load

module = load("site-versions/site_versions.py")
ACTIONS = Path(__file__).resolve().parent.parent / "actions"

NODE = shutil.which("node")


def release(tag, site=True, draft=False, prerelease=False, state="uploaded"):
    assets = [{"name": "site.zip", "state": state}] if site else [{"name": "app.zip", "state": "uploaded"}]
    return {"tag_name": tag, "draft": draft, "prerelease": prerelease, "assets": assets}


def pages(tag):
    return {
        "index.html": f"<h1>{tag}</h1>",
        "guide/index.html": "guide",
        "guide/deep/page.html": "deep",
        "api.html": "api",
        "404.html": "their own",
        "llms.txt": "llms",
        "sitemap.xml": "<urlset/>",
        "assets/app.css": "body {}",
    }


class FakeGh:
    """Stands in for subprocess.run: the Pages settings, the releases and their site.zip."""

    def __init__(self, releases=(), sites=None, url="https://kings-platform.github.io/Demo/", per_page=100, failing=()):
        self.releases = list(releases)
        self.sites = sites or {}
        self.url = url
        self.per_page = per_page
        self.failing = set(failing)
        self.calls = []
        self.uploaded = {}

    def __call__(self, argv, **_):
        self.calls.append(argv)
        command = argv[1] if argv[1] == "api" else argv[2]
        if command in self.failing:
            return CompletedProcess(argv, 1, "", "HTTP 403: Resource not accessible\nby integration")
        out = ""
        if argv[1] == "api" and argv[-1].endswith("/pages"):
            out = json.dumps({"html_url": self.url})
        elif argv[1] == "api":
            size = self.per_page
            out = "".join(json.dumps(self.releases[i:i + size]) + "\n" for i in range(0, len(self.releases), size))
        elif command == "download":
            tag, folder = argv[3], Path(argv[argv.index("--dir") + 1])
            folder.mkdir(parents=True)
            with zipfile.ZipFile(folder / "site.zip", "w") as bundle:
                for name, text in self.sites.get(tag, pages(tag)).items():
                    bundle.writestr(name, text)
        elif command == "upload":
            self.uploaded[argv[3]] = Path(argv[4]).read_bytes()
        return CompletedProcess(argv, 0, out, "")


class Case(unittest.TestCase):
    def setUp(self):
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.tmp = Path(folder.name).resolve()
        self.site = self.tmp / "out"
        self.runs = 0

    def run_mode(self, mode, fake, **overrides):
        self.runs += 1
        files = {name: self.tmp / f"{name}-{self.runs}" for name in ("GITHUB_ENV", "GITHUB_OUTPUT", "GITHUB_STEP_SUMMARY")}
        env = {
            "MODE": mode,
            "REPOSITORY": "Kings-Platform/Demo",
            "DESTINATION": str(self.site),
            "RUNNER_TEMP": str(self.tmp),
            **{name: str(path) for name, path in files.items()},
            **overrides,
        }
        out = io.StringIO()
        with redirect_stdout(out), mock.patch.dict(os.environ, env), mock.patch.object(module.subprocess, "run", fake):
            try:
                module.main()
                code = 0
            except SystemExit as exit_:
                code = exit_.code
        self.written = {name: path.read_text() if path.exists() else "" for name, path in files.items()}
        return code, out.getvalue()

    def assemble(self, releases, versions="2", fake=None, **overrides):
        self.site = self.tmp / f"out-{self.runs}"
        return self.run_mode("assemble", fake or FakeGh(releases), VERSIONS=versions, **overrides)

    def published(self):
        return [entry["version"] for entry in json.loads((self.site / "versions.json").read_text())]


class PrepareTests(Case):
    def test_it_exports_the_version_and_its_url_with_one_trailing_slash(self):
        for url in ("https://kings-platform.github.io/Demo/", "https://kings-platform.github.io/Demo"):
            code, _ = self.run_mode("prepare", FakeGh(url=url), TAG="v2.2.7")
            self.assertEqual(code, 0)
            self.assertEqual(
                self.written["GITHUB_ENV"], "SITE_VERSION=2.2\nSITE_URL=https://kings-platform.github.io/Demo/2.2/\n"
            )

    def test_a_tag_that_is_no_version_is_an_error(self):
        for tag in ("1.2.3-general", "v2", "1.2", "release-1.2.3", ""):
            with self.subTest(tag=tag):
                code, out = self.run_mode("prepare", FakeGh(), TAG=tag)
                self.assertEqual(code, 1)
                self.assertIn("is not X.Y.Z", out)
                self.assertEqual(self.written["GITHUB_ENV"], "")

    def test_a_wrong_count_stops_before_the_build(self):
        code, out = self.run_mode("prepare", FakeGh(), TAG="1.0.0", VERSIONS="all")
        self.assertEqual(code, 1)
        self.assertIn("versions must be", out)

    def test_a_refused_pages_read_names_the_permission(self):
        code, out = self.run_mode("prepare", FakeGh(failing={"api"}), TAG="1.0.0")
        self.assertEqual(code, 1)
        self.assertIn("`pages: read`", out)

    def test_an_unknown_mode_is_an_error(self):
        code, out = self.run_mode("publish", FakeGh())
        self.assertEqual(code, 1)
        self.assertIn("mode must be", out)


class AttachTests(Case):
    def build(self, name, mtime):
        folder = self.tmp / name
        for path, text in pages("x").items():
            (folder / path).parent.mkdir(parents=True, exist_ok=True)
            (folder / path).write_text(text)
            os.utime(folder / path, (mtime, mtime))
        return folder

    def test_the_zip_holds_the_files_at_its_root_and_replaces_the_asset(self):
        fake = FakeGh()
        code, _ = self.run_mode("attach", fake, TAG="v1.2.0", SITE_PATH=str(self.build("a", 1_000_000_000)))
        self.assertEqual(code, 0)
        upload = fake.calls[-1]
        self.assertEqual(upload[1:4], ["release", "upload", "v1.2.0"])
        self.assertIn("--clobber", upload)
        self.assertEqual(upload[upload.index("--repo") + 1], "Kings-Platform/Demo")
        self.assertEqual(Path(upload[4]).name, "site.zip")
        with zipfile.ZipFile(io.BytesIO(fake.uploaded["v1.2.0"])) as bundle:
            self.assertEqual(bundle.namelist(), sorted(pages("x")))
            self.assertEqual(bundle.read("guide/deep/page.html"), b"deep")

    def test_the_same_files_give_the_same_zip(self):
        fake = FakeGh()
        self.run_mode("attach", fake, TAG="1.0.0", SITE_PATH=str(self.build("a", 1_000_000_000)))
        self.run_mode("attach", fake, TAG="1.0.1", SITE_PATH=str(self.build("b", 1_700_000_000)))
        self.assertEqual(fake.uploaded["1.0.0"], fake.uploaded["1.0.1"])

    def test_a_refused_upload_says_what_the_job_needs(self):
        folder = str(self.build("a", 1_000_000_000))
        code, out = self.run_mode("attach", FakeGh(failing={"upload"}), TAG="1.0.0", SITE_PATH=folder)
        self.assertEqual(code, 1)
        self.assertIn("::error title=site-versions::", out)
        self.assertIn("`contents: write`", out)
        self.assertIn("Resource not accessible by integration", out)
        self.assertIn("Run the job again", out)
        self.assertIn("without its site.zip", out)

    @unittest.skipIf(os.name == "nt", "Windows can't create these files")
    def test_names_that_could_never_be_assembled_stop_before_the_upload(self):
        for name in ("Action: site.html", "a\\b.html", "C:x.html", "guide/a:b.css"):
            with self.subTest(name=name):
                folder = self.build(f"site{self.runs}", 1_000_000_000)
                (folder / name).write_text("x")
                fake = FakeGh()
                code, out = self.run_mode("attach", fake, TAG="1.0.0", SITE_PATH=str(folder))
                self.assertEqual(code, 1)
                self.assertIn(name, out)
                self.assertEqual(fake.calls, [])

    def test_a_folder_without_an_index_is_not_attached(self):
        fake = FakeGh()
        code, out = self.run_mode("attach", fake, TAG="1.0.0", SITE_PATH=str(self.tmp))
        self.assertEqual(code, 1)
        self.assertIn("no index.html", out)
        self.assertEqual(fake.calls, [])


class SelectionTests(Case):
    def test_only_published_releases_with_a_version_tag_count(self):
        releases = [
            release("9.0.0", draft=True),
            release("8.0.0", prerelease=True),
            release("7.0.0-general"),
            release("v7"),
            release("x6.0.0"),
            release("v2.0.0"),
            release("1.0.0"),
        ]
        code, _ = self.assemble(releases, versions="9")
        self.assertEqual(code, 0)
        self.assertEqual(self.published(), ["2.0", "1.0"])

    def test_a_version_is_its_highest_patch_that_has_a_site(self):
        releases = [
            release("2.1.9"), release("2.1.10"), release("2.1.11", site=False), release("2.1.12", state="starter"),
        ]
        code, out = self.assemble(releases)
        self.assertEqual(code, 0)
        self.assertEqual((self.site / "2.1" / "index.html").read_text(), "<h1>2.1.10</h1>")
        self.assertIn("::notice title=site-versions::Version 2.1: release 2.1.12 has no site.zip, using 2.1.10", out)

    def test_versions_are_ordered_as_numbers(self):
        code, _ = self.assemble([release("2.9.0"), release("2.10.0"), release("10.0.0")])
        self.assertEqual(code, 0)
        self.assertEqual(self.published(), ["10.0", "2.10"])

    def test_a_version_without_a_site_is_skipped_and_takes_no_slot(self):
        releases = [release("3.0.0", site=False), release("2.0.0"), release("1.0.0"), release("0.9.0")]
        code, out = self.assemble(releases)
        self.assertEqual(code, 0)
        self.assertEqual(self.published(), ["2.0", "1.0"])
        self.assertIn("has a site.zip: 3.0", out)

    def test_the_skipped_versions_are_listed_newest_first(self):
        releases = [release("2.9.0", site=False), release("2.10.0", site=False), release("1.0.0")]
        _, out = self.assemble(releases)
        self.assertIn("has a site.zip: 2.10, 2.9", out)

    def test_releases_of_every_page_are_read(self):
        releases = [release("1.0.0"), release("2.0.0"), release("3.0.0")]
        fake = FakeGh(releases, per_page=1)
        self.assemble(releases, versions="9", fake=fake)
        self.assertEqual(self.published(), ["3.0", "2.0", "1.0"])
        self.assertIn("--paginate", fake.calls[1])

    def test_pinned_versions_are_kept_besides_the_newest(self):
        releases = [release(f"{major}.0.0") for major in (1, 2, 3, 4)]
        code, _ = self.assemble(releases, PINNED_VERSIONS="1.0, 4.0")
        self.assertEqual(code, 0)
        self.assertEqual(self.published(), ["4.0", "3.0", "1.0"])
        entries = json.loads((self.site / "versions.json").read_text())
        self.assertEqual([entry["aliases"] for entry in entries], [["latest"], [], []])

    def test_a_pinned_version_without_a_site_is_an_error(self):
        code, out = self.assemble([release("2.0.0"), release("1.0.0", site=False)], PINNED_VERSIONS="1.0")
        self.assertEqual(code, 1)
        self.assertIn("Pinned version(s)", out)
        self.assertIn("1.0", out)

    def test_a_pinned_version_must_be_x_y(self):
        code, out = self.assemble([release("2.0.0")], PINNED_VERSIONS="2.0.0")
        self.assertEqual(code, 1)
        self.assertIn("is not X.Y", out)

    def test_no_version_at_all_is_an_error(self):
        for releases in ([], [release("1.0.0", site=False)]):
            code, out = self.assemble(releases)
            self.assertEqual(code, 1)
            self.assertIn("publish one with `tag` first", out)

    def test_the_count_must_be_one_or_more(self):
        for text in ("0", "-1", "two", ""):
            with self.subTest(versions=text):
                code, out = self.assemble([release("1.0.0")], versions=text)
                self.assertEqual(code, 1)
                self.assertIn("versions must be", out)


class AssembleTests(Case):
    releases = (release("v2.2.0"), release("v2.1.6"))

    def test_versions_json_is_in_the_format_of_mike(self):
        code, _ = self.assemble(self.releases)
        self.assertEqual(code, 0)
        self.assertEqual(
            json.loads((self.site / "versions.json").read_text()),
            [
                {"version": "2.2", "title": "2.2.0", "aliases": ["latest"], "release": "v2.2.0"},
                {"version": "2.1", "title": "2.1.6", "aliases": [], "release": "v2.1.6"},
            ],
        )
        self.assertIn(f"path={self.site}\n", self.written["GITHUB_OUTPUT"])
        self.assertIn("latest=2.2\n", self.written["GITHUB_OUTPUT"])
        self.assertIn("versions=2.2 2.1\n", self.written["GITHUB_OUTPUT"])
        self.assertIn("| 2.1 | v2.1.6 | 0.0 |", self.written["GITHUB_STEP_SUMMARY"])

    def test_old_links_redirect_to_the_same_page_of_the_latest(self):
        self.assemble(self.releases)
        for page, target in (
            ("index.html", "2.2/"),
            ("guide/index.html", "../2.2/guide/"),
            ("guide/deep/page.html", "../../2.2/guide/deep/page.html"),
            ("api.html", "2.2/api.html"),
        ):
            with self.subTest(page=page):
                stub = (self.site / page).read_text()
                self.assertIn(f'<link rel="canonical" href="{target}">', stub)
                self.assertIn(f'content="0; url={target}"', stub)
                self.assertIn(f'location.replace("{target}" + location.search + location.hash)', stub)
                self.assertIn(f'<a href="{target}">', stub)

    def test_the_top_level_files_that_are_not_pages_are_copied_to_the_root(self):
        self.assemble(self.releases)
        self.assertEqual((self.site / "llms.txt").read_text(), "llms")
        self.assertEqual((self.site / "sitemap.xml").read_text(), "<urlset/>")
        self.assertFalse((self.site / "assets").exists())
        self.assertNotIn("their own", (self.site / "404.html").read_text())

    def test_a_page_folder_named_like_a_version_does_not_replace_it(self):
        sites = {"v2.2.0": {**pages("v2.2.0"), "2.1/index.html": "a page of 2.2", "versions.json": "[]"}}
        self.assemble(self.releases, fake=FakeGh(self.releases, sites))
        self.assertEqual((self.site / "2.1" / "index.html").read_text(), "<h1>v2.1.6</h1>")
        self.assertEqual(self.published(), ["2.2", "2.1"])

    def test_page_names_are_escaped_in_the_stub(self):
        sites = {"1.0.0": {"index.html": "x", 'a "<b>&.html': "y"}}
        self.assemble([release("1.0.0")], fake=FakeGh([release("1.0.0")], sites))
        stub = (self.site / 'a "<b>&.html').read_text()
        self.assertIn('href="1.0/a%20%22%3Cb%3E%26.html"', stub)

    def test_a_member_that_leaves_the_folder_is_refused(self):
        for name in ("../evil.html", "/evil.html", "a/../../evil.html", "..\\evil.html", "C:/evil.html", "C:evil.html"):
            with self.subTest(name=name):
                sites = {"1.0.0": {"index.html": "x", name: "evil"}}
                code, out = self.assemble([release("1.0.0")], fake=FakeGh([release("1.0.0")], sites))
                self.assertEqual(code, 1)
                self.assertIn("outside its folder", out)
                self.assertFalse((self.tmp / "evil.html").exists())

    @unittest.skipIf(os.name == "nt", "Windows can't write this file")
    def test_a_colon_in_a_name_is_accepted_except_on_windows(self):
        sites = {"1.0.0": {"index.html": "x", "Action: site.html": "y"}}
        fake = FakeGh([release("1.0.0")], sites)
        code, out = self.assemble([release("1.0.0")], fake=fake)
        self.assertEqual(code, 0, out)
        self.assertEqual((self.site / "1.0" / "Action: site.html").read_text(), "y")
        self.assertIn('href="1.0/Action%3A%20site.html"', (self.site / "Action: site.html").read_text())
        with mock.patch.object(module, "WINDOWS", True):
            code, out = self.assemble([release("1.0.0")], fake=fake)
        self.assertEqual(code, 1)
        self.assertIn("a Windows runner can't write", out)

    def test_a_zip_without_an_index_at_its_root_is_refused(self):
        sites = {"1.0.0": {"site/index.html": "x"}}
        code, out = self.assemble([release("1.0.0")], fake=FakeGh([release("1.0.0")], sites))
        self.assertEqual(code, 1)
        self.assertIn("no index.html at its root", out)

    def test_the_destination_must_be_empty(self):
        (self.tmp / "used").mkdir()
        (self.tmp / "used" / "file").write_text("x")
        code, out = self.run_mode("assemble", FakeGh(self.releases), VERSIONS="1", DESTINATION=str(self.tmp / "used"))
        self.assertEqual(code, 1)
        self.assertIn("must not exist or be an empty folder", out)

    def test_the_default_destination_is_in_the_runner_temp(self):
        code, _ = self.run_mode("assemble", FakeGh(self.releases), VERSIONS="1", DESTINATION="")
        self.assertEqual(code, 0)
        self.assertTrue((self.tmp / "site-versions" / "versions.json").is_file())

    def test_a_site_over_the_pages_limit_is_an_error_and_near_it_a_warning(self):
        self.assemble(self.releases)
        size = module.folder_size(self.site)
        with mock.patch.object(module, "SIZE_LIMIT", size - 1):
            code, out = self.assemble(self.releases)
            self.assertEqual(code, 1)
            self.assertIn("lower `versions`", out)
            self.assertEqual(self.written["GITHUB_OUTPUT"], "")
        with mock.patch.object(module, "SIZE_WARNING", size - 1):
            code, out = self.assemble(self.releases)
            self.assertEqual(code, 0)
            self.assertIn("::warning title=site-versions::", out)

    def test_the_limits_are_those_of_github_pages(self):
        self.assertEqual((module.SIZE_LIMIT, module.SIZE_WARNING), (1_000_000_000, 800_000_000))


class PublishedTagTests(Case):
    """A run with a tag must not end green, and silent, without that tag's site."""

    def publish(self, tag, *lists, **env):
        fake = FakeGh(lists[-1])
        pending = list(lists)

        def run(argv, **kwargs):
            if "--paginate" in argv:
                fake.releases = pending.pop(0) if len(pending) > 1 else pending[0]
            return fake(argv, **kwargs)

        self.site = self.tmp / f"out-{self.runs}"
        with mock.patch.object(module.time, "sleep") as sleep:
            code, out = self.run_mode("assemble", run, TAG=tag, VERSIONS=env.pop("VERSIONS", "2"), **env)
        listed = sum("--paginate" in call for call in fake.calls)
        return code, out, listed, [call.args[0] for call in sleep.call_args_list]

    def test_the_list_is_read_again_until_it_holds_the_release_and_its_site(self):
        old = [release("1.0.0")]
        code, out, listed, waits = self.publish(
            "1.1.0", old, [*old, release("1.1.0", site=False)], [*old, release("1.1.0")]
        )
        self.assertEqual(code, 0, out)
        self.assertEqual((listed, waits), (3, [5, 5]))
        self.assertEqual(self.published(), ["1.1", "1.0"])
        self.assertNotIn("::warning", out)

    def test_a_release_that_never_shows_up_is_an_error(self):
        code, out, listed, waits = self.publish("1.1.0", [release("1.0.0")])
        self.assertEqual(code, 1)
        self.assertEqual((listed, waits), (4, [5, 5, 5]))
        self.assertIn("Release 1.1.0 with its site.zip is not in the releases", out)

    def test_a_tag_that_is_left_out_warns_why(self):
        for tag, releases, reason in (
            ("2.0.0", [release("2.0.0", prerelease=True), release("1.0.0")], "it is a pre-release"),
            ("2.0.0", [release("2.0.0", draft=True), release("1.0.0")], "it is a draft"),
            ("1.0.0", [release("1.0.1"), release("1.0.0")], "version 1.0 is published from release 1.0.1"),
            ("1.0.0", [release("3.0.0"), release("2.0.0"), release("1.0.0")], "version 1.0 is older than the newest 2"),
        ):
            with self.subTest(reason=reason):
                code, out, _, _ = self.publish(tag, releases)
                self.assertEqual(code, 0, out)
                self.assertIn(f"::warning title=site-versions::The site of release {tag} is not published: {reason}", out)

    def test_a_published_or_pinned_tag_and_a_republish_warn_nothing(self):
        releases = [release("3.0.0"), release("2.0.0"), release("1.0.0")]
        for tag, env in (("3.0.0", {}), ("1.0.0", {"PINNED_VERSIONS": "1.0"}), ("", {})):
            with self.subTest(tag=tag):
                code, out, listed, _ = self.publish(tag, releases, **env)
                self.assertEqual((code, listed), (0, 1), out)
                self.assertNotIn("::warning", out)


class WiringTests(unittest.TestCase):
    """The scripts read their inputs from the environment; a name that doesn't match the step is silently empty."""

    # Set by the runner, not by the step.
    RUNNER = frozenset({"GITHUB_ENV", "GITHUB_OUTPUT", "GITHUB_STEP_SUMMARY", "RUNNER_TEMP"})
    # Read by gh and by Python, not by the script.
    TOOLS = frozenset({"GH_TOKEN", "PYTHONUTF8", "WIKI_TOKEN", "GITHUB_SERVER_URL"})

    def action(self, name):
        import yaml

        return yaml.safe_load((ACTIONS / name / "action.yml").read_text(encoding="utf-8"))

    def reads(self, script):
        text = (ACTIONS / script).read_text(encoding="utf-8")
        return set(re.findall(r"""os\.environ(?:\.get\(|\[)\s*["'](\w+)["']""", text))

    def test_every_variable_a_script_reads_is_in_the_env_of_each_step(self):
        for name, script in (("site-versions", "site_versions.py"), ("wiki-checkout", "wiki_checkout.py")):
            read = self.reads(f"{name}/{script}") - self.RUNNER
            for step in self.action(name)["runs"]["steps"]:
                with self.subTest(action=name, step=step["id"]):
                    self.assertEqual(read - set(step["env"]), set())
                    self.assertEqual(set(step["env"]) - read - self.TOOLS, set())

    def test_each_variable_comes_from_its_input(self):
        renamed = {"GH_TOKEN": "token", "WIKI_TOKEN": "token"}
        for name in ("site-versions", "wiki-checkout"):
            action = self.action(name)
            for step in action["runs"]["steps"]:
                env = {k: v for k, v in step["env"].items() if k not in ("PYTHONUTF8", "GITHUB_SERVER_URL")}
                for variable, value in env.items():
                    with self.subTest(action=name, variable=variable):
                        given = renamed.get(variable, variable.lower().replace("_", "-"))
                        self.assertEqual(value, f"${{{{ inputs.{given} }}}}")
                with self.subTest(action=name):
                    self.assertEqual(len(env), len(action["inputs"]))

    def test_the_date_reaches_the_wiki_script(self):
        self.assertEqual(self.action("wiki-checkout")["runs"]["steps"][0]["env"]["DATE"], "${{ inputs.date }}")

    def test_the_windows_step_differs_only_in_the_python_it_calls(self):
        unix, windows = self.action("site-versions")["runs"]["steps"]
        own = ("id", "name", "if", "run")
        self.assertEqual({k: v for k, v in unix.items() if k not in own}, {k: v for k, v in windows.items() if k not in own})
        self.assertEqual(unix["run"].replace("python3 ", "python ", 1), windows["run"])
        self.assertNotEqual(unix["run"], windows["run"])
        self.assertEqual((unix["if"], windows["if"]), ("runner.os != 'Windows'", "runner.os == 'Windows'"))

    def test_each_output_reads_both_steps(self):
        for name, output in self.action("site-versions")["outputs"].items():
            self.assertEqual(
                output["value"], f"${{{{ steps.unix.outputs.{name} || steps.windows.outputs.{name} }}}}"
            )

    def test_site_publish_gives_each_mode_what_it_needs(self):
        given = {
            step["with"]["mode"]: step["with"]
            for step in self.action("site-publish")["runs"]["steps"]
            if "/site-versions@" in step.get("uses", "")
        }
        token, tag = "${{ inputs.token }}", "${{ inputs.tag }}"
        self.assertEqual(given, {
            "prepare": {"mode": "prepare", "tag": tag, "versions": "${{ inputs.versions }}", "token": token},
            "attach": {"mode": "attach", "tag": tag, "site-path": "${{ steps.build.outputs.path }}", "token": token},
            "assemble": {
                "mode": "assemble", "tag": tag, "versions": "${{ inputs.versions }}",
                "pinned-versions": "${{ inputs.pinned-versions }}", "token": token,
            },
        })


class NotFoundTests(Case):
    def page(self, url):
        releases = [release("2.2.0"), release("2.1.0")]
        self.assemble(releases, fake=FakeGh(releases, url=url))
        return (self.site / "404.html").read_text()

    def open(self, page, path):
        script = re.search(r"<script>(.*)</script>", page, re.DOTALL)[1]
        harness = """
const [script, pathname] = JSON.parse(require("fs").readFileSync(0, "utf8"));
const seen = { message: {}, version: { hidden: true }, redirect: null };
const location = { pathname, search: "?q=1", hash: "#top", replace: (url) => { seen.redirect = url; } };
const document = { getElementById: (id) => seen[id] };
new Function("location", "document", script)(location, document);
console.log(JSON.stringify(seen));
"""
        result = subprocess.run(
            [NODE, "-e", harness], input=json.dumps([script, path]), capture_output=True, text=True, check=True
        )
        return json.loads(result.stdout)

    def test_every_url_is_absolute_from_the_path_of_the_pages_url(self):
        self.assertIn('href="/Demo/2.2/"', self.page("https://kings-platform.github.io/Demo/"))
        self.assertIn('href="/2.2/"', self.page("https://docs.example.com/"))

    def test_the_values_are_escaped(self):
        # `</script ` closes the element as much as `</script>` does.
        page = self.page('https://example.com/a"</script <b>/')
        self.assertEqual(page.count("</script"), 1)
        self.assertNotIn('a"<', page)

    @unittest.skipIf(NODE is None, "node not installed")
    def test_the_three_cases_with_and_without_a_base_folder(self):
        for url, base in (("https://docs.example.com/", "/"), ("https://o.github.io/repo/", "/repo/")):
            page = self.page(url)
            with self.subTest(base=base, case="published version"):
                seen = self.open(page, f"{base}2.1/missing/")
                self.assertIsNone(seen["redirect"])
                self.assertEqual(seen["message"]["textContent"], "Page not found in version 2.1.")
                self.assertEqual(seen["version"]["href"], f"{base}2.1/")
                self.assertFalse(seen["version"]["hidden"])
            with self.subTest(base=base, case="latest version"):
                seen = self.open(page, f"{base}2.2/missing/")
                self.assertIsNone(seen["redirect"])
                self.assertTrue(seen["version"]["hidden"])
            with self.subTest(base=base, case="unpublished version"):
                seen = self.open(page, f"{base}1.0/guide/")
                self.assertIsNone(seen["redirect"])
                self.assertEqual(seen["message"]["textContent"], "Version 1.0 is not published.")
            with self.subTest(base=base, case="old link"):
                seen = self.open(page, f"{base}guide/missing.html")
                self.assertEqual(seen["redirect"], f"{base}2.2/guide/missing.html?q=1#top")
                after = self.open(page, f"{base}2.2/guide/missing.html")
                self.assertIsNone(after["redirect"])

    @unittest.skipIf(NODE is None, "node not installed")
    def test_a_path_outside_the_site_stays_on_the_message(self):
        self.assertIsNone(self.open(self.page("https://o.github.io/repo/"), "/other/page")["redirect"])


if __name__ == "__main__":
    unittest.main()
