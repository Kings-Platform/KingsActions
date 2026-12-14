"""Installs the real Windows installer, starts the installed app, optionally updates over a running
previous version, and uninstalls it, failing with the name of the step that broke.

The Windows calls live in windows_api.py (imported only by main()); everything decided here is plain
Python so it runs under unit tests on any OS.
"""

import glob
import json
import os
import re
import shutil
import subprocess
import sys
import time
import xml.etree.ElementTree as ET
from dataclasses import dataclass, field
from datetime import datetime, timezone
from pathlib import Path

SILENT_INSTALL = ["/VERYSILENT", "/SUPPRESSMSGBOXES", "/NORESTART"]
DEFAULT_UPDATE_ARGS = "/VERYSILENT /SUPPRESSMSGBOXES /NORESTART /CLOSEAPPLICATIONS"
# What a dialog or window title says when it is reporting a failure rather than being the app.
DEFAULT_ERROR_TITLE = (
    r"(?i)\b(error|fatal|exception|traceback|failed|failure|cannot|can't|unable|crash(ed)?|"
    r"stopped working|not responding|missing|not found|could not|couldn't)\b"
)
DIALOG_CLASS = "#32770"
IGNORED_CLASSES = {"IME", "MSCTFIME UI", "tooltips_class32"}
WER_PROCESSES = {"werfault.exe", "wermgr.exe", "werfaultsecure.exe"}
WS_MINIMIZEBOX, WS_MAXIMIZEBOX, WS_EX_DLGMODALFRAME = 0x00020000, 0x00010000, 0x00000001
CRASH_CODES = {
    0xC0000005: "access violation",
    0xC000007B: "bad image format (a 32/64-bit mix-up or a broken DLL)",
    0xC0000135: "a required DLL was not found",
    0xC0000142: "a DLL failed to initialise",
    0xC0000409: "stack buffer overrun",
    0xC000041D: "unhandled exception in a callback",
}
INNO_PROBLEM = re.compile(r"(Got EAbort|Defaulting to (Cancel|No)|Setup aborted|Fatal|Exception|Error|Failed|Rolling back)", re.I)
XML_DECLARATION = re.compile(r"<\?xml[^>]*\?>")


class StepFailure(Exception):
    """A step that did not hold; the message names what was seen, the step name is added by the runner."""


@dataclass
class Config:
    setup: str
    app_name: str
    exe_name: str
    version: str
    app_id: str
    previous_setup: str = ""
    window_title: str = ""
    allow_dialog: str = ""
    error_title: str = DEFAULT_ERROR_TITLE
    alive_seconds: int = 15
    update_timeout: int = 120
    step_timeout: int = 180
    user_data_dir: str = ""
    app_log: str = ""
    report_dir: str = "installer-test-report"
    update_args: str = DEFAULT_UPDATE_ARGS
    update_exit_delay: int = 2

    @classmethod
    def from_env(cls, env=None) -> "Config":
        env = os.environ if env is None else env

        def get(name, default=""):
            return (env.get(f"INSTALLER_TEST_{name}") or default).strip()

        app_name = get("APP_NAME")
        return cls(
            setup=resolve_single(get("SETUP")),
            app_name=app_name,
            exe_name=get("EXE_NAME") or f"{app_name}.exe",
            version=get("VERSION"),
            app_id=get("APP_ID"),
            previous_setup=resolve_single(get("PREVIOUS_SETUP")),
            window_title=get("WINDOW_TITLE"),
            allow_dialog=get("ALLOW_DIALOG"),
            error_title=get("ERROR_TITLE", DEFAULT_ERROR_TITLE),
            alive_seconds=int(get("ALIVE_SECONDS", "15")),
            update_timeout=int(get("UPDATE_TIMEOUT", "120")),
            step_timeout=int(get("STEP_TIMEOUT", "180")),
            user_data_dir=get("USER_DATA_DIR"),
            app_log=get("APP_LOG"),
            report_dir=get("REPORT_DIR", "installer-test-report"),
            update_args=get("UPDATE_ARGS", DEFAULT_UPDATE_ARGS),
            update_exit_delay=int(get("UPDATE_EXIT_DELAY", "2")),
        )

    def validate(self) -> list[str]:
        problems = []
        for label, value in (("setup", self.setup), ("app-name", self.app_name), ("version", self.version), ("app-id", self.app_id)):
            if not value:
                problems.append(f"'{label}' is required.")
        if self.setup and not Path(self.setup).is_file():
            problems.append(f"'setup' is not a file: {self.setup} (a pattern must match exactly one file)")
        if self.previous_setup and not Path(self.previous_setup).is_file():
            problems.append(f"'previous-setup' is not a file: {self.previous_setup}")
        for label, pattern in (("window-title", self.window_title), ("allow-dialog", self.allow_dialog), ("error-title", self.error_title)):
            try:
                re.compile(pattern)
            except re.error as error:
                problems.append(f"'{label}' is not a valid regular expression: {error}")
        if self.alive_seconds < 1:
            problems.append("'alive-seconds' must be at least 1.")
        return problems


# ---------------------------------------------------------------- pure logic


def norm(path: str) -> str:
    return path.replace("/", "\\").lower().rstrip("\\")


def is_under(path: str, folder: str) -> bool:
    return norm(path).startswith(norm(folder) + "\\")


def file_name(path: str) -> str:
    return re.split(r"[\\/]", path)[-1].lower()


MSYS_ROOT = re.compile(r"[A-Za-z]:/Program Files(?: \(x86\))?/Git/")


def setup_flags(value: str) -> list[str]:
    """Splits the updater's flags. Git Bash rewrites an environment value that starts with '/' into
    'C:/Program Files/Git/...' before Python sees it; the prefix goes back to '/' before splitting,
    since it has a space in it."""
    return MSYS_ROOT.sub("/", value).split()


def resolve_single(pattern: str) -> str:
    """The one file a glob pattern matches; anything else is returned as written so validation reports it."""
    if not any(char in pattern for char in "*?["):
        return pattern
    matches = glob.glob(pattern)
    return matches[0] if len(matches) == 1 else pattern


def expand(value: str, env=None) -> str:
    """Expands %NAME% the way Windows does, on any OS; an unknown name is left as written."""
    env = os.environ if env is None else env
    lookup = {key.upper(): val for key, val in env.items()}
    return re.sub(r"%([^%]+)%", lambda m: lookup.get(m.group(1).upper(), m.group(0)), value)


def uninstall_key(app_id: str) -> str:
    """Name of the uninstall registry key Inno Setup writes for an AppId."""
    return "{" + app_id.strip().strip("{}") + "}_is1"


def expected_paths(app_name: str, env=None) -> dict:
    env = os.environ if env is None else env
    local, roaming = env.get("LOCALAPPDATA", ""), env.get("APPDATA", "")
    machine = [env.get(var, "") for var in ("ProgramFiles", "ProgramFiles(x86)", "ProgramW6432")]
    return {
        "install_dir": str(Path(local) / "Programs" / app_name),
        "shortcut": str(Path(roaming) / "Microsoft" / "Windows" / "Start Menu" / "Programs" / f"{app_name}.lnk"),
        "machine_dirs": sorted({str(Path(base) / app_name) for base in machine if base}),
        "user_data_dir": str(Path(roaming) / app_name),
    }


def describe_exit(code: int) -> str:
    unsigned = code & 0xFFFFFFFF
    if unsigned in CRASH_CODES:
        return f"0x{unsigned:08X} ({CRASH_CODES[unsigned]})"
    if unsigned >= 0xC0000000:
        return f"0x{unsigned:08X} (a Windows crash status)"
    return str(code)


def footprint_problems(
    *,
    entries: list[dict],
    expected_version: str,
    app_name: str,
    install_dir: str,
    exe_exists: bool,
    dir_exists: bool,
    shortcut_exists: bool,
    machine_dirs_found: list[str],
    machine_names: set[str],
) -> list[str]:
    """What is wrong with a per-user install, one sentence each; empty when it is the footprint we promise."""
    problems = []
    if not dir_exists:
        problems.append(f"the install folder does not exist: {install_dir}")
    elif not exe_exists:
        problems.append(f"the app executable is missing from the install folder: {install_dir}")
    user = [entry for entry in entries if entry["hive"] == "HKCU"]
    machine = [entry for entry in entries if entry["hive"] == "HKLM"]
    if not user:
        problems.append("no uninstall entry in HKCU for this app-id (Apps & features would not list it)")
    else:
        shown = user[0]["values"].get("DisplayVersion")
        if shown != expected_version:
            problems.append(f"the uninstall entry says DisplayVersion '{shown}', expected '{expected_version}'")
        location = str(user[0]["values"].get("InstallLocation", "")).rstrip("\\").lower()
        if location and location != install_dir.rstrip("\\").lower():
            problems.append(f"the uninstall entry points to '{location}', not to '{install_dir}'")
    if machine:
        problems.append("a machine-wide uninstall entry exists in HKLM: the install is not per-user")
    if app_name in machine_names:
        problems.append(f"HKLM lists an app named '{app_name}': the install is not per-user")
    if machine_dirs_found:
        problems.append(f"files were put under Program Files: {', '.join(machine_dirs_found)}")
    if not shortcut_exists:
        problems.append("the Start menu shortcut was not created")
    return problems


def is_dialog_like(window: dict) -> bool:
    """A window that is not a document window: no minimise or maximise box, a modal frame or an owner."""
    style = window.get("style", 0)
    return bool(window.get("owned")) or bool(window.get("ex_style", 0) & WS_EX_DLGMODALFRAME) or not (style & (WS_MINIMIZEBOX | WS_MAXIMIZEBOX))


def classify_window(window: dict, config: Config) -> tuple[str, str]:
    """('main' | 'error' | 'other', why) for one visible top-level window of the app or of Windows Error Reporting."""
    title, class_name = window.get("title", ""), window.get("class_name", "")
    process = file_name(window.get("process", ""))
    if process in WER_PROCESSES:
        return "error", "Windows Error Reporting dialog"
    if class_name in IGNORED_CLASSES or window.get("width", 1) <= 0 or window.get("height", 1) <= 0:
        return "other", "helper window"
    if config.window_title and re.search(config.window_title, title):
        return "main", "title matches window-title"
    if config.allow_dialog and re.search(config.allow_dialog, title):
        return "other", "title matches allow-dialog"
    if class_name == DIALOG_CLASS:
        return "error", "native Windows dialog (class #32770)"
    if re.search(config.error_title, title):
        return "error", "title says it is an error"
    body = " ".join(window.get("text", []))
    if body and is_dialog_like(window) and re.search(config.error_title, body):
        return "error", "dialog text says it is an error"
    if is_dialog_like(window):
        return "error", "unexpected dialog (no minimise or maximise box); set window-title or allow-dialog if it is expected"
    if not title:
        return "other", "window without a title"
    return "main", "document window with a title"


@dataclass
class Assessment:
    mains: list = field(default_factory=list)
    errors: list = field(default_factory=list)
    others: list = field(default_factory=list)
    hung: list = field(default_factory=list)


def assess(windows: list[dict], config: Config) -> Assessment:
    result = Assessment()
    for window in windows:
        kind, why = classify_window(window, config)
        entry = {**window, "why": why}
        getattr(result, {"main": "mains", "error": "errors", "other": "others"}[kind]).append(entry)
        if kind == "main" and window.get("hung"):
            result.hung.append(entry)
    return result


def describe_window(window: dict) -> str:
    text = f" saying '{' | '.join(window['text'])[:300]}'" if window.get("text") else ""
    return f"'{window.get('title', '')}' (class {window.get('class_name')}, {window.get('why', '')}){text}"


def inno_log_problems(log_text: str, limit: int = 8) -> list[str]:
    """The lines of an Inno Setup log that explain a failure."""
    found = [line.strip() for line in log_text.splitlines() if INNO_PROBLEM.search(line)]
    return found[-limit:]


def matching_events(xml_text: str, exe_name: str) -> list[str]:
    """One line per Application Error / Hang / WER event that mentions the executable."""
    lines = []
    body = XML_DECLARATION.sub("", xml_text)
    root = ET.fromstring(f"<events>{body}</events>") if body.strip() else []
    for event in root:
        text = " ".join(part.strip() for part in event.itertext() if part.strip())
        if exe_name.lower() in text.lower():
            system = event.find("{*}System")
            provider = system.find("{*}Provider").get("Name") if system is not None else "?"
            event_id = system.find("{*}EventID").text if system is not None else "?"
            lines.append(f"{provider} (event {event_id}): {text[:300]}")
    return lines


def render_table(rows: list[dict]) -> str:
    icons = {"passed": "✅", "failed": "❌", "skipped": "⏭️"}
    lines = ["| Step | Result | Seconds | Detail |", "|---|---|---|---|"]
    for row in rows:
        detail = str(row["detail"]).replace("|", "\\|").replace("\n", " ")
        lines.append(f"| `{row['step']}` | {icons.get(row['status'], '')} {row['status']} | {row['seconds']:.1f} | {detail} |")
    return "\n".join(lines)


class Steps:
    """Runs steps in order; after the first failure the rest are recorded as skipped."""

    def __init__(self, clock=time.monotonic):
        self.rows: list[dict] = []
        self.clock = clock
        self.failed = False

    def run(self, name: str, fn) -> None:
        if self.failed:
            self.rows.append({"step": name, "status": "skipped", "seconds": 0.0, "detail": "an earlier step failed"})
            return
        start = self.clock()
        try:
            detail = fn() or ""
            status = "passed"
        except StepFailure as failure:
            detail, status, self.failed = str(failure), "failed", True
        except Exception as error:  # noqa: BLE001 - any surprise is a failed step, never a missing row
            detail, status, self.failed = f"unexpected {type(error).__name__}: {error}", "failed", True
        self.rows.append({"step": name, "status": status, "seconds": self.clock() - start, "detail": detail})

    def skip(self, name: str, detail: str) -> None:
        detail = "an earlier step failed" if self.failed else detail
        self.rows.append({"step": name, "status": "skipped", "seconds": 0.0, "detail": detail})

    def failures(self) -> list[dict]:
        return [row for row in self.rows if row["status"] == "failed"]


# ---------------------------------------------------------------- the flow


class Run:
    def __init__(self, config: Config, api):
        self.config, self.api = config, api
        paths = expected_paths(config.app_name)
        self.install_dir = paths["install_dir"]
        self.shortcut = paths["shortcut"]
        self.machine_dirs = paths["machine_dirs"]
        self.user_data = Path(expand(config.user_data_dir) if config.user_data_dir else paths["user_data_dir"])
        self.report = Path(config.report_dir).resolve()
        self.report.mkdir(parents=True, exist_ok=True)
        self.key = uninstall_key(config.app_id)
        self.exe = str(Path(self.install_dir) / config.exe_name)
        self.started_utc = datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%S.000Z")
        self.sentinel = self.user_data / "installer-test-sentinel.txt"
        self.user_data_existed = self.user_data.exists()
        self.snapshot: dict[str, int] = {}
        self.app: subprocess.Popen | None = None

    # -- helpers
    def say(self, text: str) -> None:
        print(text, flush=True)

    def entries(self) -> list[dict]:
        return self.api.read_uninstall_entries(self.key)

    def running(self) -> list[int]:
        return [pid for pid, path in self.api.processes().items() if is_under(path, self.install_dir)]

    def stop_app(self) -> None:
        for _ in range(3):
            pids = self.running()
            for pid in pids:
                self.api.terminate(pid)
            for pid, path in self.api.processes().items():
                if file_name(path) in WER_PROCESSES:
                    self.api.terminate(pid)
            if not pids:
                return
            time.sleep(1)

    def screenshot(self, name: str) -> None:
        if not self.api.screenshot(Path(__file__).with_name("screenshot.ps1"), self.report / f"{name}.png"):
            print(f"::notice title=installer-test::could not take the screenshot '{name}'")

    def dump_windows(self, name: str, windows: list[dict]) -> None:
        (self.report / f"windows-{name}.json").write_text(json.dumps(windows, indent=2), encoding="utf-8")

    def run_setup(self, label: str, command: list[str], log: Path) -> int:
        self.say(f"$ {' '.join(command)}")
        process = subprocess.Popen(command)
        try:
            return process.wait(timeout=self.config.step_timeout)
        except subprocess.TimeoutExpired:
            process.kill()
            raise StepFailure(f"{label} did not finish in {self.config.step_timeout}s; log tail: {self.log_tail(log)}")

    def log_tail(self, log: Path) -> str:
        if not log.is_file():
            return "no log was written"
        problems = inno_log_problems(log.read_text(encoding="utf-8", errors="replace"))
        return " / ".join(problems) or "no error line in the log"

    def silent_install(self, setup: str, label: str) -> None:
        log = self.report / f"{label}.log"
        code = self.run_setup(label, [setup, *SILENT_INSTALL, f"/LOG={log}"], log)
        if code != 0:
            raise StepFailure(f"{label}: the installer exited with code {code}. {self.log_tail(log)}")
        # A silent install relaunches the app; the test starts its own, so let that one settle and stop it.
        time.sleep(3)
        self.stop_app()

    def watch(self, seconds: int, tag: str, process=None) -> Assessment:
        """Watches the installed app for `seconds`: alive, with a title window, and no error window."""
        deadline = time.monotonic() + seconds
        started = time.monotonic()
        last = Assessment()
        while True:
            pids = self.running()
            if not pids:
                code = process.poll() if process is not None else None
                how = f"exited with code {describe_exit(code)}" if code is not None else "is not running"
                raise StepFailure(f"the app {how} {time.monotonic() - started:.1f}s after it started. {self.evidence()}")
            windows = [
                w for w in self.api.top_level_windows()
                if is_under(w["process"], self.install_dir) or file_name(w["process"]) in WER_PROCESSES
            ]
            last = assess(windows, self.config)
            if last.errors:
                self.dump_windows(tag, windows)
                self.screenshot(f"screenshot-{tag}-failure")
                shown = "; ".join(describe_window(w) for w in last.errors)
                raise StepFailure(f"an error window is showing: {shown}. {self.evidence()}")
            if time.monotonic() >= deadline:
                break
            time.sleep(1)
        self.dump_windows(tag, windows)
        if last.hung:
            raise StepFailure(f"the window is not responding: {describe_window(last.hung[0])}")
        if not last.mains:
            seen = "; ".join(describe_window(w) for w in last.others) or "no visible window at all"
            raise StepFailure(f"the app stayed alive {seconds}s but showed no main window with a title ({seen}). {self.evidence()}")
        self.screenshot(f"screenshot-{tag}")
        events = matching_events(self.api.application_events(self.started_utc), self.config.exe_name)
        if events:
            raise StepFailure(f"Windows logged an Application Error for the app: {events[0]}")
        return last

    def evidence(self) -> str:
        """The last words of the app, when it left any."""
        parts = []
        stderr = self.report / "app-stderr.log"
        if stderr.is_file() and stderr.stat().st_size:
            parts.append(f"stderr: {stderr.read_text(encoding='utf-8', errors='replace').strip()[-400:]}")
        events = matching_events(self.api.application_events(self.started_utc), self.config.exe_name)
        if events:
            parts.append(f"event log: {events[0]}")
        return " ".join(parts) or "No stderr output or Application Error event."

    def collect_app_log(self) -> None:
        if self.config.app_log:
            source = Path(expand(self.config.app_log))
            if source.is_file():
                shutil.copy(source, self.report / f"app-{source.name}")
            else:
                print(f"::notice title=installer-test::app-log not found: {source}")

    def start_app(self) -> subprocess.Popen:
        stderr = open(self.report / "app-stderr.log", "wb")
        stdout = open(self.report / "app-stdout.log", "wb")
        return subprocess.Popen([self.exe], cwd=self.install_dir, stdout=stdout, stderr=stderr, stdin=subprocess.DEVNULL)

    # -- steps
    def step_install(self) -> str:
        if self.entries():
            raise StepFailure("the app is already installed on this machine: the test needs a clean one")
        self.silent_install(self.config.setup, "install")
        problems = footprint_problems(
            entries=self.entries(),
            expected_version=self.config.version,
            app_name=self.config.app_name,
            install_dir=self.install_dir,
            exe_exists=Path(self.exe).is_file(),
            dir_exists=Path(self.install_dir).is_dir(),
            shortcut_exists=Path(self.shortcut).is_file(),
            machine_dirs_found=[d for d in self.machine_dirs if Path(d).exists()],
            machine_names=self.api.hklm_display_names(),
        )
        if problems:
            raise StepFailure("; ".join(problems))
        return f"per-user install of {self.config.version} in {self.install_dir}"

    def step_start(self) -> str:
        self.user_data.mkdir(parents=True, exist_ok=True)
        self.sentinel.write_text("installer-test", encoding="utf-8")
        self.started_utc = datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%S.000Z")
        self.app = self.start_app()
        try:
            result = self.watch(self.config.alive_seconds, "start", self.app)
        finally:
            self.collect_app_log()
        title = result.mains[0]["title"]
        self.stop_app()
        return f"alive {self.config.alive_seconds}s, window '{title}'"

    def reset_install(self) -> None:
        self.stop_app()
        self.uninstall_quietly()
        if self.entries() or Path(self.install_dir).exists():
            raise StepFailure("could not clear the previous install before the update test")

    def step_update(self) -> str:
        config = self.config
        self.reset_install()
        self.silent_install(config.previous_setup, "update-install-previous")
        entry = next((e for e in self.entries() if e["hive"] == "HKCU"), None)
        old = entry["values"].get("DisplayVersion") if entry else None
        if not old:
            raise StepFailure("the previous installer left no uninstall entry with a DisplayVersion")
        if old == config.version:
            raise StepFailure(f"the previous installer is the same version ({old}): an update cannot be proven")
        self.started_utc = datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%S.000Z")
        old_app = self.start_app()
        self.watch(min(config.alive_seconds, 5), "update-previous", old_app)

        log = self.report / "update.log"
        command = [config.setup, *setup_flags(config.update_args), f"/LOG={log}"]
        self.say(f"$ {' '.join(command)}  (while {old} is running)")
        setup = self.api.launch_detached(command, stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
        # What the app does once it has started its updater: quit.
        time.sleep(config.update_exit_delay)
        windows = [w for w in self.api.top_level_windows() if is_under(w["process"], self.install_dir)]
        for window in windows:
            self.api.close_window(window["hwnd"])
        for _ in range(10):
            if not self.running():
                break
            time.sleep(1)
        if self.running():
            print("::notice title=installer-test::the previous version ignored WM_CLOSE and was terminated")
            self.stop_app()

        deadline = time.monotonic() + config.update_timeout
        version = None
        while time.monotonic() < deadline:
            entry = next((e for e in self.entries() if e["hive"] == "HKCU"), None)
            version = entry["values"].get("DisplayVersion") if entry else None
            if version == config.version and self.running():
                break
            if setup.poll() not in (None, 0) and version != config.version:
                raise StepFailure(f"the update installer exited with code {setup.returncode} and the version is still {version}. {self.log_tail(log)}")
            time.sleep(1)
        else:
            raise StepFailure(
                f"after {config.update_timeout}s the version is '{version}' (expected '{config.version}') and the app "
                f"{'is' if self.running() else 'is not'} running. {self.log_tail(log)}"
            )
        self.started_utc = datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%S.000Z")
        result = self.watch(config.alive_seconds, "update-relaunched")
        self.stop_app()
        return f"{old} -> {config.version}, relaunched with window '{result.mains[0]['title']}'"

    def files_under(self, folder: Path) -> dict[str, int]:
        return {str(p.relative_to(folder)): p.stat().st_size for p in folder.rglob("*") if p.is_file()} if folder.is_dir() else {}

    def step_uninstall(self) -> str:
        installed = Path(self.install_dir)
        uninstallers = sorted(installed.glob("unins*.exe"))
        if not uninstallers:
            raise StepFailure(f"no uninstaller (unins*.exe) in {installed}")
        self.snapshot = self.files_under(self.user_data)
        log = self.report / "uninstall.log"
        code = self.run_setup("uninstall", [str(uninstallers[0]), *SILENT_INSTALL, f"/LOG={log}"], log)
        if code != 0:
            raise StepFailure(f"the uninstaller exited with code {code}. {self.log_tail(log)}")
        # The uninstaller hands the deletion to a temporary copy of itself, so the folder goes a moment later.
        deadline = time.monotonic() + 60
        while installed.exists() and time.monotonic() < deadline:
            time.sleep(1)
        problems = []
        if installed.exists():
            left = [str(p.relative_to(installed)) for p in installed.rglob("*") if p.is_file()][:10]
            problems.append(f"the install folder is still there with {left or 'empty folders'}")
        if self.entries():
            problems.append("the uninstall entry is still in the registry")
        if Path(self.shortcut).exists():
            problems.append("the Start menu shortcut is still there")
        gone = [name for name in self.snapshot if not (self.user_data / name).exists()]
        if gone:
            problems.append(f"user data outside the install folder was deleted: {gone[:10]}")
        elif not self.sentinel.exists():
            problems.append("the user data sentinel was deleted")
        if problems:
            raise StepFailure("; ".join(problems))
        return f"folder and entry gone, {len(self.snapshot)} user data files untouched"

    # -- cleanup
    def uninstall_quietly(self) -> None:
        uninstallers = sorted(Path(self.install_dir).glob("unins*.exe"))
        if not uninstallers:
            return
        try:
            subprocess.run([str(uninstallers[0]), *SILENT_INSTALL], timeout=120, check=False)
        except subprocess.SubprocessError:
            pass
        deadline = time.monotonic() + 60
        while Path(self.install_dir).exists() and time.monotonic() < deadline:
            time.sleep(1)

    def cleanup(self) -> None:
        try:
            self.stop_app()
            (self.report / "events.xml").write_text(self.api.application_events(self.started_utc), encoding="utf-8")
            if self.entries() or Path(self.install_dir).exists():
                self.uninstall_quietly()
            self.sentinel.unlink(missing_ok=True)
            if not self.user_data_existed and self.user_data.is_dir() and not any(self.user_data.iterdir()):
                self.user_data.rmdir()
        except Exception as error:  # noqa: BLE001 - cleanup must never hide the verdict
            print(f"::warning title=installer-test::cleanup problem: {error}")


def publish(rows: list[dict], report: Path) -> None:
    table = render_table(rows)
    print(f"\n{table}\n")
    (report / "installer-test.json").write_text(json.dumps(rows, indent=2), encoding="utf-8")
    summary = os.environ.get("GITHUB_STEP_SUMMARY")
    if summary:
        with open(summary, "a", encoding="utf-8") as f:
            f.write(f"### Installer test\n\n{table}\n")


def main() -> None:
    config = Config.from_env()
    problems = config.validate()
    if problems:
        for problem in problems:
            print(f"::error title=installer-test::{problem}", file=sys.stderr)
        sys.exit(1)
    if sys.platform != "win32":
        print("::error title=installer-test::this action needs a Windows runner.", file=sys.stderr)
        sys.exit(1)
    import windows_api

    run = Run(config, windows_api)
    steps = Steps()
    try:
        steps.run("install", run.step_install)
        steps.run("start", run.step_start)
        if config.previous_setup:
            steps.run("update", run.step_update)
        else:
            print("::notice title=installer-test::no previous installer: the update test was skipped")
            steps.skip("update", "no previous installer to update from")
        steps.run("uninstall", run.step_uninstall)
    finally:
        run.cleanup()
        publish(steps.rows, run.report)
    for row in steps.failures():
        print(f"::error title=installer-test::step '{row['step']}' failed: {row['detail']}", file=sys.stderr)
    sys.exit(1 if steps.failures() else 0)


if __name__ == "__main__":
    main()
