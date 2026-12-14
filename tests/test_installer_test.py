import json
import os
import subprocess
import tempfile
import unittest
from pathlib import Path
from unittest import mock

from loader import load

script = load("installer-test/installer_test.py")
Config = script.Config

STYLE_DOCUMENT = 0x00CF0000  # WS_OVERLAPPEDWINDOW: caption, system menu, minimise and maximise boxes
STYLE_DIALOG = 0x80C80000  # WS_POPUP | WS_CAPTION | WS_SYSMENU: no minimise or maximise box


def config(**kwargs):
    base = {"setup": "s.exe", "app_name": "My App", "exe_name": "My App.exe", "version": "1.0.0", "app_id": "A1B2C3D4-0000-4000-8000-000000000000"}
    return Config(**{**base, **kwargs})


def window(**kwargs):
    base = {"class_name": "Qt6QWindowIcon", "title": "My App", "style": STYLE_DOCUMENT, "ex_style": 0, "owned": False, "width": 800, "height": 600, "process": r"C:\inst\My App.exe", "text": [], "hung": False}
    return {**base, **kwargs}


class ClassifyTests(unittest.TestCase):
    def kind(self, cfg=None, **kwargs):
        return script.classify_window(window(**kwargs), cfg or config())[0]

    def test_a_titled_document_window_is_the_main_window(self):
        self.assertEqual(self.kind(), "main")

    def test_a_native_error_dialog_is_an_error_whatever_its_title(self):
        # What a frozen executable shows when it cannot start: a plain MessageBox.
        self.assertEqual(self.kind(class_name="#32770", title="My App"), "error")

    def test_a_titled_error_is_an_error_even_in_a_qt_window(self):
        self.assertEqual(self.kind(title="Error"), "error")
        self.assertEqual(self.kind(title="Fatal error in launcher"), "error")
        self.assertEqual(self.kind(title="Cannot load resources"), "error")

    def test_a_dialog_with_the_app_title_is_an_error_unless_allowed(self):
        box = {"title": "My App", "style": STYLE_DIALOG}
        self.assertEqual(self.kind(**box), "error")
        self.assertEqual(self.kind(config(allow_dialog="^My App$"), **box), "other")

    def test_an_owned_or_modal_window_is_dialog_like(self):
        self.assertEqual(self.kind(owned=True), "error")
        self.assertEqual(self.kind(ex_style=script.WS_EX_DLGMODALFRAME), "error")

    def test_window_title_marks_the_main_window_even_when_it_looks_like_a_dialog(self):
        self.assertEqual(self.kind(config(window_title="^My App$"), style=STYLE_DIALOG), "main")

    def test_the_error_pattern_can_be_replaced(self):
        self.assertEqual(self.kind(config(error_title=r"\bboom\b"), title="Error"), "main")

    def test_dialog_body_that_reads_like_an_error_is_an_error(self):
        box = window(title="My App", style=STYLE_DIALOG, text=["Required file is missing"])
        self.assertEqual(script.classify_window(box, config()), ("error", "dialog text says it is an error"))

    def test_windows_error_reporting_is_always_an_error(self):
        kind, why = script.classify_window(window(process=r"C:\Windows\System32\WerFault.exe", title="My App"), config())
        self.assertEqual((kind, why), ("error", "Windows Error Reporting dialog"))

    def test_helpers_and_untitled_windows_are_not_the_app(self):
        self.assertEqual(self.kind(class_name="IME"), "other")
        self.assertEqual(self.kind(title=""), "other")
        self.assertEqual(self.kind(width=0), "other")


class AssessTests(unittest.TestCase):
    def test_collects_each_kind_and_the_hung_main_window(self):
        windows = [window(), window(class_name="#32770", title="x"), window(title="", hung=True), window(hung=True, title="Other")]
        result = script.assess(windows, config())
        self.assertEqual((len(result.mains), len(result.errors), len(result.others)), (2, 1, 1))
        self.assertEqual([w["title"] for w in result.hung], ["Other"])


class FootprintTests(unittest.TestCase):
    good = {
        "entries": [{"hive": "HKCU", "values": {"DisplayVersion": "1.0.0", "InstallLocation": "C:\\u\\Programs\\My App\\"}}],
        "expected_version": "1.0.0",
        "app_name": "My App",
        "install_dir": "C:\\u\\Programs\\My App",
        "exe_exists": True,
        "dir_exists": True,
        "shortcut_exists": True,
        "machine_dirs_found": [],
        "machine_names": {"Something else"},
    }

    def problems(self, **kwargs):
        return script.footprint_problems(**{**self.good, **kwargs})

    def test_a_per_user_install_has_no_problem(self):
        self.assertEqual(self.problems(), [])

    def test_each_promise_is_checked(self):
        cases = {
            "wrong version": ({"entries": [{"hive": "HKCU", "values": {"DisplayVersion": "0.9"}}]}, "DisplayVersion '0.9', expected '1.0.0'"),
            "no entry": ({"entries": []}, "no uninstall entry in HKCU"),
            "machine entry": ({"entries": self.good["entries"] + [{"hive": "HKLM", "values": {}}]}, "HKLM"),
            "machine name": ({"machine_names": {"My App"}}, "HKLM lists an app named"),
            "program files": ({"machine_dirs_found": ["C:\\Program Files\\My App"]}, "Program Files"),
            "shortcut": ({"shortcut_exists": False}, "Start menu shortcut"),
            "no folder": ({"dir_exists": False}, "install folder does not exist"),
            "no exe": ({"exe_exists": False}, "executable is missing"),
            "other folder": ({"entries": [{"hive": "HKCU", "values": {"DisplayVersion": "1.0.0", "InstallLocation": "D:\\x"}}]}, "points to"),
        }
        for label, (override, expected) in cases.items():
            with self.subTest(label):
                self.assertTrue(any(expected in p for p in self.problems(**override)), self.problems(**override))


class HelperTests(unittest.TestCase):
    def test_uninstall_key_is_the_braced_guid_with_is1(self):
        self.assertEqual(script.uninstall_key("A1B2C3D4-0000-4000-8000-000000000000"), "{A1B2C3D4-0000-4000-8000-000000000000}_is1")
        self.assertEqual(script.uninstall_key("{A1B2C3D4-0000-4000-8000-000000000000}"), "{A1B2C3D4-0000-4000-8000-000000000000}_is1")

    def test_expand_replaces_percent_names_on_any_os(self):
        self.assertEqual(script.expand(r"%AppData%\x\%NOPE%", {"APPDATA": r"C:\a"}), r"C:\a\x\%NOPE%")

    def test_expected_paths_are_per_user(self):
        env = {"LOCALAPPDATA": r"C:\u\Local", "APPDATA": r"C:\u\Roaming", "ProgramFiles": r"C:\Program Files"}
        paths = script.expected_paths("My App", env)
        self.assertTrue(paths["install_dir"].endswith("My App"))
        self.assertIn("Programs", paths["install_dir"])
        self.assertTrue(paths["shortcut"].endswith("My App.lnk"))
        self.assertEqual(len(paths["machine_dirs"]), 1)

    def test_exit_codes_are_named(self):
        self.assertIn("access violation", script.describe_exit(-1073741819))
        self.assertIn("DLL was not found", script.describe_exit(0xC0000135))
        self.assertEqual(script.describe_exit(1), "1")

    def test_inno_log_keeps_the_lines_that_explain_a_failure(self):
        log = "Starting\nDefaulting to Cancel for suppressed message box\nGot EAbort exception\nDone\n"
        self.assertEqual(len(script.inno_log_problems(log)), 2)

    def test_events_are_filtered_by_the_executable(self):
        xml = (
            "<?xml version='1.0'?><Event xmlns='http://schemas.microsoft.com/win/2004/08/events/event'><System>"
            "<Provider Name='Application Error'/><EventID>1000</EventID></System><EventData>"
            "<Data>Faulting application name: My App.exe</Data></EventData></Event>"
            "<Event xmlns='http://schemas.microsoft.com/win/2004/08/events/event'><System><Provider Name='Application Error'/>"
            "<EventID>1000</EventID></System><EventData><Data>Faulting application name: other.exe</Data></EventData></Event>"
        )
        found = script.matching_events(xml, "My App.exe")
        self.assertEqual(len(found), 1)
        self.assertIn("Application Error (event 1000)", found[0])
        self.assertEqual(script.matching_events("", "x.exe"), [])


class ConfigTests(unittest.TestCase):
    def test_from_env_reads_the_inputs_and_defaults_the_exe_name(self):
        env = {"INSTALLER_TEST_APP_NAME": "My App", "INSTALLER_TEST_SETUP": "a.exe", "INSTALLER_TEST_ERROR_TITLE": "", "INSTALLER_TEST_ALIVE_SECONDS": "7"}
        cfg = Config.from_env(env)
        self.assertEqual((cfg.exe_name, cfg.alive_seconds, cfg.error_title), ("My App.exe", 7, script.DEFAULT_ERROR_TITLE))

    def test_validate_names_every_problem(self):
        problems = Config(setup="", app_name="", exe_name="", version="", app_id="", window_title="(", alive_seconds=0).validate()
        text = " ".join(problems)
        for expected in ("'setup' is required", "'app-name' is required", "'version' is required", "'app-id' is required", "window-title", "alive-seconds"):
            self.assertIn(expected, text)

    def test_validate_checks_that_the_installers_exist(self):
        with tempfile.TemporaryDirectory() as tmp:
            real = Path(tmp) / "a.exe"
            real.write_bytes(b"x")
            ok = config(setup=str(real), previous_setup=str(real))
            self.assertEqual(ok.validate(), [])
            self.assertIn("previous-setup", " ".join(config(setup=str(real), previous_setup=str(Path(tmp) / "no.exe")).validate()))


class ResolveTests(unittest.TestCase):
    def test_a_pattern_resolves_to_its_single_match(self):
        with tempfile.TemporaryDirectory() as tmp:
            (Path(tmp) / "My-App-1.0.0-setup.exe").write_bytes(b"x")
            self.assertEqual(script.resolve_single(f"{tmp}/*-setup.exe"), str(Path(tmp) / "My-App-1.0.0-setup.exe"))

    def test_zero_or_many_matches_are_left_for_validation(self):
        with tempfile.TemporaryDirectory() as tmp:
            self.assertEqual(script.resolve_single(f"{tmp}/*.exe"), f"{tmp}/*.exe")
            (Path(tmp) / "a.exe").write_bytes(b"x")
            (Path(tmp) / "b.exe").write_bytes(b"x")
            self.assertEqual(script.resolve_single(f"{tmp}/*.exe"), f"{tmp}/*.exe")

    def test_a_plain_path_is_untouched(self):
        self.assertEqual(script.resolve_single("dist/a.exe"), "dist/a.exe")


class FlagsTests(unittest.TestCase):
    def test_flags_split_on_spaces(self):
        self.assertEqual(script.setup_flags("/VERYSILENT /NORESTART"), ["/VERYSILENT", "/NORESTART"])

    def test_a_git_bash_rewritten_first_flag_is_restored(self):
        mangled = "C:/Program Files/Git/VERYSILENT /SUPPRESSMSGBOXES /NORESTART /CLOSEAPPLICATIONS"
        self.assertEqual(script.setup_flags(mangled), ["/VERYSILENT", "/SUPPRESSMSGBOXES", "/NORESTART", "/CLOSEAPPLICATIONS"])


class StepsTests(unittest.TestCase):
    def test_the_first_failure_skips_the_rest_and_names_the_step(self):
        steps = script.Steps()
        steps.run("install", lambda: "ok")

        def boom():
            raise script.StepFailure("it crashed")

        steps.run("start", boom)
        steps.run("uninstall", lambda: "never")
        steps.skip("update", "no previous installer")
        self.assertEqual([r["status"] for r in steps.rows], ["passed", "failed", "skipped", "skipped"])
        self.assertEqual(steps.failures()[0]["detail"], "it crashed")
        self.assertEqual(steps.rows[3]["detail"], "an earlier step failed")

    def test_a_surprise_is_a_failed_step_not_a_crash(self):
        steps = script.Steps()
        steps.run("start", lambda: 1 / 0)
        self.assertIn("ZeroDivisionError", steps.rows[0]["detail"])

    def test_table_has_one_row_per_step(self):
        steps = script.Steps()
        steps.run("install", lambda: "a | b")
        steps.skip("update", "no previous installer")
        table = script.render_table(steps.rows)
        self.assertEqual(len(table.splitlines()), 4)
        self.assertIn("a \\| b", table)


class FakeApi:
    """A machine with one app process and a list of windows, to drive Run.watch without Windows."""

    def __init__(self, install_dir, windows, alive=True):
        self.install_dir, self.windows, self.alive, self.events = install_dir, windows, alive, ""
        self.shots = []

    def processes(self):
        return {10: str(Path(self.install_dir) / "My App.exe")} if self.alive else {}

    def top_level_windows(self):
        return self.windows

    def application_events(self, since):
        return self.events

    def screenshot(self, script_path, target):
        self.shots.append(target.name)
        return True

    def terminate(self, pid):
        self.alive = False


class WatchTests(unittest.TestCase):
    def make(self, windows, alive=True, **kwargs):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        env = {"LOCALAPPDATA": str(Path(tmp.name) / "Local"), "APPDATA": str(Path(tmp.name) / "Roaming")}
        patcher = mock.patch.dict(os.environ, env)
        patcher.start()
        self.addCleanup(patcher.stop)
        sleeper = mock.patch.object(script.time, "sleep")
        sleeper.start()
        self.addCleanup(sleeper.stop)
        cfg = config(report_dir=str(Path(tmp.name) / "report"), alive_seconds=1, **kwargs)
        run = script.Run(cfg, None)
        for w in windows:
            w["process"] = str(Path(run.install_dir) / "My App.exe") if w["process"].endswith("My App.exe") else w["process"]
        run.api = FakeApi(run.install_dir, windows, alive)
        return run

    def test_a_running_app_with_a_titled_window_passes(self):
        run = self.make([window()])
        self.assertEqual(len(run.watch(0, "start").mains), 1)

    def test_an_error_dialog_fails_and_is_screenshotted(self):
        run = self.make([window(), window(class_name="#32770", title="My App", text=["Failed to load python313.dll"])])
        with self.assertRaises(script.StepFailure) as raised:
            run.watch(0, "start")
        self.assertIn("python313.dll", str(raised.exception))
        self.assertIn("screenshot-start-failure.png", run.api.shots)

    def test_an_app_that_is_gone_reports_its_exit_code(self):
        run = self.make([], alive=False)
        process = mock.Mock()
        process.poll.return_value = 3221225477
        with self.assertRaises(script.StepFailure) as raised:
            run.watch(0, "start", process)
        self.assertIn("0xC0000005 (access violation)", str(raised.exception))

    def test_alive_without_any_window_fails(self):
        run = self.make([])
        with self.assertRaises(script.StepFailure) as raised:
            run.watch(0, "start")
        self.assertIn("no main window", str(raised.exception))

    def test_a_hung_window_fails(self):
        run = self.make([window(hung=True)])
        with self.assertRaises(script.StepFailure) as raised:
            run.watch(0, "start")
        self.assertIn("not responding", str(raised.exception))

    def test_an_application_error_event_fails_an_app_that_looked_fine(self):
        run = self.make([window()])
        run.api.events = (
            "<Event xmlns='http://schemas.microsoft.com/win/2004/08/events/event'><System><Provider Name='Application Error'/>"
            "<EventID>1000</EventID></System><EventData><Data>Faulting application name: My App.exe</Data></EventData></Event>"
        )
        with self.assertRaises(script.StepFailure) as raised:
            run.watch(0, "start")
        self.assertIn("Application Error", str(raised.exception))

    def test_stderr_of_the_app_goes_into_the_failure(self):
        run = self.make([], alive=False)
        (run.report / "app-stderr.log").write_text("ModuleNotFoundError: no module named x", encoding="utf-8")
        with self.assertRaises(script.StepFailure) as raised:
            run.watch(0, "start")
        self.assertIn("ModuleNotFoundError", str(raised.exception))


class PublishTests(unittest.TestCase):
    def test_writes_json_and_the_job_summary(self):
        rows = [{"step": "install", "status": "passed", "seconds": 1.5, "detail": "ok"}]
        with tempfile.TemporaryDirectory() as tmp:
            summary = Path(tmp) / "summary.md"
            with mock.patch.dict(os.environ, {"GITHUB_STEP_SUMMARY": str(summary)}), mock.patch("builtins.print"):
                script.publish(rows, Path(tmp))
            self.assertEqual(json.loads((Path(tmp) / "installer-test.json").read_text())[0]["step"], "install")
            self.assertIn("| `install` |", summary.read_text())


class MainTests(unittest.TestCase):
    def test_a_bad_configuration_fails_before_touching_the_machine(self):
        with mock.patch.dict(os.environ, {}, clear=True), mock.patch("sys.stderr") as err, self.assertRaises(SystemExit) as raised:
            script.main()
        self.assertEqual(raised.exception.code, 1)
        self.assertIn("::error title=installer-test::'setup' is required", "".join(c.args[0] for c in err.write.call_args_list))


if __name__ == "__main__":
    unittest.main()
