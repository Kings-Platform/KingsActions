import hashlib
import os
import re
import shutil
import subprocess
import sys
from pathlib import Path

TEMPLATE = Path(__file__).with_name("installer.iss.template")
GUID = re.compile(r"[0-9A-Fa-f]{8}(-[0-9A-Fa-f]{4}){3}-[0-9A-Fa-f]{12}")
# Characters that cannot be part of a folder or shortcut name, plus the quote the .iss wraps values in.
INVALID_NAME_CHARS = re.compile(r'[\\/:*?"<>|\x00-\x1f]')
INVALID_VALUE_CHARS = re.compile(r'["\x00-\x1f]')
# Directives that Inno does not expand constants in: '{' is literal there, so it is rejected instead of escaped.
NO_CONSTANT_VALUES = ("output-dir", "icon")
CHOCO_OK_CODES = (0, 1641, 3010)  # 1641/3010: success, reboot requested
ISCC_DIRS = ("ProgramFiles(x86)", "ProgramFiles", "LOCALAPPDATA")

TASKS = '[Tasks]\nName: "desktopicon"; Description: "Create a desktop shortcut"; GroupDescription: "Shortcuts:"\n'
DESKTOP_ICON = 'Name: "{autodesktop}\\@@APP_NAME@@"; Filename: "{app}\\@@EXE_NAME@@"; Tasks: desktopicon\n'


def fail(message: str) -> None:
    print(f"::error title=inno-setup::{message}", file=sys.stderr)
    sys.exit(1)


def escape(value: str) -> str:
    """Inno treats '{' as the start of a constant; '{{' is a literal brace."""
    return value.replace("{", "{{")


def validate(app_name: str, version: str, publisher: str, app_id: str, exe_name: str) -> str:
    """Checks the inputs and returns the AppId in the form the .iss expects."""
    for label, value in (("app-name", app_name), ("version", version), ("publisher", publisher)):
        if not value:
            fail(f"'{label}' is required.")
        if INVALID_VALUE_CHARS.search(value):
            fail(f"'{label}' must not contain double quotes or control characters.")
    if "," in app_name:
        fail("'app-name' must not contain a comma: it is also the AppMutex name, and Inno reads commas there as a list.")
    if INVALID_NAME_CHARS.search(app_name):
        fail("'app-name' is used as a folder and shortcut name: it must not contain \\ / : * ? \" < > |")
    if INVALID_NAME_CHARS.search(exe_name):
        fail("'exe-name' must be a file name inside the folder, without a path.")
    guid = app_id.strip().strip("{}")
    if not guid:
        fail("'app-id' is required: a stable GUID that stays the same in every release, so the installer upgrades in place.")
    if not GUID.fullmatch(guid):
        fail(f"'app-id' must be a GUID like A1B2C3D4-0000-4000-8000-000000000000, got '{app_id}'.")
    return "{{" + guid + "}"


def safe_file_name(value: str) -> str:
    return re.sub(r"\s+", "-", re.sub(r"[{}]", "", INVALID_NAME_CHARS.sub("", value)).strip())


def render_iss(
    *,
    dist_path: str,
    app_name: str,
    version: str,
    publisher: str,
    app_id: str,
    exe_name: str,
    output_dir: str,
    icon: str = "",
    desktop_icon: bool = True,
    mutex_wait_seconds: int = 15,
    relaunch_args: str = "--relaunched",
    template: str | None = None,
) -> tuple[str, str]:
    """Returns (.iss text, installer file name)."""
    text = template if template is not None else TEMPLATE.read_text(encoding="utf-8")
    exe_name = exe_name or f"{app_name}.exe"
    guid = validate(app_name, version, publisher, app_id, exe_name)
    for label, value in (("output-dir", output_dir), ("icon", icon)):
        if "{" in value:
            fail(f"'{label}' must not contain '{{': Inno Setup does not expand it in this value.")
    if mutex_wait_seconds < 0:
        fail("'mutex-wait-seconds' must be a non-negative number of seconds.")
    if INVALID_VALUE_CHARS.search(relaunch_args):
        fail("'relaunch-args' must not contain double quotes or control characters.")
    base = f"{safe_file_name(app_name)}-{safe_file_name(version)}-setup"
    values = {
        "SETUP_ICON": f'SetupIconFile="{icon}"\n' if icon else "",
        "TASKS": TASKS if desktop_icon else "",
        "DESKTOP_ICON": DESKTOP_ICON if desktop_icon else "",
        "APP_ID": guid,
        "APP_NAME": escape(app_name),
        # '&' marks a keyboard accelerator in wizard text; '&&' is a literal ampersand.
        "APP_LABEL": escape(app_name).replace("&", "&&"),
        "VERSION": escape(version),
        "PUBLISHER": escape(publisher),
        "MUTEX": escape(f"{app_name}Mutex"),
        # Pascal string literal: a quote is doubled; braces are not constants in [Code].
        "MUTEX_CODE": f"{app_name}Mutex".replace("'", "''"),
        "WAIT_TRIES": str(mutex_wait_seconds * 10),
        "RELAUNCH_PARAMS": f'Parameters: "{escape(relaunch_args)}"; ' if relaunch_args else "",
        "EXE_NAME": escape(exe_name),
        "DIST_PATH": escape(dist_path),
        "OUTPUT_DIR": output_dir,
        "OUTPUT_BASE": base,
    }
    # Fragments first: they carry placeholders of their own.
    for key in ("SETUP_ICON", "TASKS", "DESKTOP_ICON", *values.keys()):
        text = text.replace(f"@@{key}@@", values[key])
    return text, f"{base}.exe"


def find_iscc() -> Path | None:
    on_path = shutil.which("ISCC")
    if on_path:
        return Path(on_path)
    for var in ISCC_DIRS:
        base = os.environ.get(var)
        if not base:
            continue
        candidates = (Path(base) / "Inno Setup 6" / "ISCC.exe", Path(base) / "Programs" / "Inno Setup 6" / "ISCC.exe")
        for candidate in candidates:
            if candidate.is_file():
                return candidate
    return None


def choco_command(inno_version: str = "", force: bool = False) -> list[str]:
    cmd = ["choco", "install", "innosetup", "-y", "--no-progress"]
    if inno_version:
        cmd += ["--version", inno_version]
    if force:
        # Installing a pinned version over another one already present is refused without --force.
        cmd.append("--force")
    return cmd


def ensure_iscc(inno_version: str = "") -> Path:
    found = find_iscc()
    if found and not inno_version:
        return found
    print("Installing Inno Setup...")
    result = subprocess.run(choco_command(inno_version, force=bool(found)))
    if result.returncode not in CHOCO_OK_CODES:
        fail(f"choco install innosetup failed with exit code {result.returncode}.")
    found = find_iscc()
    if not found:
        fail("ISCC.exe not found after installing Inno Setup.")
    return found


def iscc_command(iscc: Path, iss: Path) -> list[str]:
    # /Qp: quiet mode with progress messages (errors and warnings are still printed).
    return [str(iscc), "/Qp", str(iss)]


def file_sha256(path: Path) -> str:
    digest = hashlib.sha256()
    with path.open("rb") as stream:
        for chunk in iter(lambda: stream.read(1 << 20), b""):
            digest.update(chunk)
    return digest.hexdigest()


def parse_seconds(value: str) -> int:
    try:
        return int(value.strip() or "15")
    except ValueError:
        fail(f"'mutex-wait-seconds' must be a whole number, got '{value}'.")


def parse_bool(value: str) -> bool:
    return value.strip().lower() not in ("false", "0", "no", "off")


def main() -> None:
    env = os.environ
    dist = Path(env.get("INNO_DIST_PATH", "")).resolve()
    app_name = env.get("INNO_APP_NAME", "").strip()
    exe_name = env.get("INNO_EXE_NAME", "").strip() or f"{app_name}.exe"
    version = env.get("INNO_VERSION", "").strip()
    publisher = env.get("INNO_PUBLISHER", "").strip()
    app_id = env.get("INNO_APP_ID", "")
    validate(app_name, version, publisher, app_id, exe_name)
    if not dist.is_dir():
        fail(f"'dist-path' is not a folder: {dist}")
    if not (dist / exe_name).is_file():
        fail(f"'{exe_name}' not found in {dist}. Set 'exe-name' if the executable has another name.")
    icon = env.get("INNO_ICON", "").strip()
    if icon and not Path(icon).is_file():
        fail(f"'icon' not found: {icon}")

    output_dir = Path(env.get("INNO_OUTPUT_DIR") or "dist/installer").resolve()
    output_dir.mkdir(parents=True, exist_ok=True)
    text, installer_name = render_iss(
        dist_path=str(dist),
        app_name=app_name,
        version=version,
        publisher=publisher,
        app_id=app_id,
        exe_name=exe_name,
        output_dir=str(output_dir),
        icon=str(Path(icon).resolve()) if icon else "",
        desktop_icon=parse_bool(env.get("INNO_DESKTOP_ICON") or "true"),
        mutex_wait_seconds=parse_seconds(env.get("INNO_MUTEX_WAIT_SECONDS", "")),
        relaunch_args=env.get("INNO_RELAUNCH_ARGS", "--relaunched").strip(),
    )
    iss = output_dir / "installer.iss"
    # Inno Setup reads a BOM-less file as the ANSI code page: the BOM keeps non-ASCII names intact.
    iss.write_text(text, encoding="utf-8-sig")

    iscc = ensure_iscc(env.get("INNO_INNO_VERSION", "").strip())
    subprocess.run(iscc_command(iscc, iss), check=True)

    installer = output_dir / installer_name
    if not installer.is_file():
        fail(f"installer not found after ISCC: {installer}")
    print(f"Installer: {installer}")
    github_output = env.get("GITHUB_OUTPUT")
    if github_output:
        with open(github_output, "a", encoding="utf-8") as f:
            f.write(f"installer-path={installer}\ninstaller-name={installer.name}\ninstaller-sha256={file_sha256(installer)}\n")


if __name__ == "__main__":
    main()
