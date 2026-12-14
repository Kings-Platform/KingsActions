import hashlib
import tempfile
import unittest
from pathlib import Path

from loader import load

inno = load("inno-setup/inno_setup.py")

GUID = "A1B2C3D4-0000-4000-8000-000000000000"
ARGS = dict(
    dist_path=r"C:\work\dist\Demo",
    app_name="Demo",
    version="1.2.3",
    publisher="Acme",
    app_id=GUID,
    exe_name="",
    output_dir=r"C:\work\dist\installer",
)


def render(**overrides) -> str:
    return inno.render_iss(**{**ARGS, **overrides})[0]


class RenderIssTests(unittest.TestCase):
    def test_per_user_install_directives(self):
        text = render()
        for line in (
            "PrivilegesRequired=lowest",
            'DefaultDirName="{localappdata}\\Programs\\Demo"',
            "DisableProgramGroupPage=yes",
            "CloseApplications=yes",
            'AppMutex="DemoMutex"',
            "Compression=lzma2",
            "SolidCompression=yes",
            'UninstallDisplayIcon="{app}\\Demo.exe"',
            'AppVersion="1.2.3"',
            'AppPublisher="Acme"',
        ):
            self.assertIn(line, text)

    def test_app_id_is_escaped_as_a_literal_brace(self):
        self.assertIn(f"AppId={{{{{GUID}}}", render())
        self.assertIn(f"AppId={{{{{GUID}}}", render(app_id="{" + GUID + "}"))

    def test_files_shortcuts_and_run_entries(self):
        text = render()
        self.assertIn('Source: "C:\\work\\dist\\Demo\\*"; DestDir: "{app}"', text)
        self.assertIn('Name: "{autoprograms}\\Demo"; Filename: "{app}\\Demo.exe"', text)
        self.assertIn('Flags: nowait skipifnotsilent', text)
        self.assertIn('Flags: nowait postinstall skipifsilent', text)

    def test_code_section_waits_for_the_mutex(self):
        text = render()
        self.assertIn("[Code]", text)
        self.assertIn("function InitializeSetup(): Boolean;", text)
        self.assertIn("CheckForMutexes('DemoMutex') and (Tries < 150)", text)
        self.assertIn('AppMutex="DemoMutex"', text)

    def test_mutex_wait_seconds_sets_the_poll_count(self):
        self.assertIn("(Tries < 300)", render(mutex_wait_seconds=30))
        self.assertIn("(Tries < 0)", render(mutex_wait_seconds=0))
        self.fails(mutex_wait_seconds=-1)

    def test_mutex_name_is_a_pascal_literal_in_code(self):
        text = render(app_name="Bob's {App}")
        self.assertIn("CheckForMutexes('Bob''s {App}Mutex')", text)
        self.assertIn('AppMutex="Bob\'s {{App}Mutex"', text)

    def test_silent_run_passes_the_relaunch_args(self):
        text = render()
        self.assertIn('Filename: "{app}\\Demo.exe"; Parameters: "--relaunched"; Flags: nowait skipifnotsilent', text)
        self.assertIn('Filename: "{app}\\Demo.exe"; Description: "Launch Demo"; Flags: nowait postinstall skipifsilent', text)
        self.assertIn('Parameters: "--updated {{x}"', render(relaunch_args="--updated {x}"))

    def test_empty_relaunch_args_drop_the_parameters(self):
        text = render(relaunch_args="")
        self.assertNotIn("Parameters:", text)
        self.assertIn('Filename: "{app}\\Demo.exe"; Flags: nowait skipifnotsilent', text)
        self.fails(relaunch_args='--a "b"')

    def test_desktop_icon_on_adds_task_and_shortcut(self):
        text = render()
        self.assertIn("[Tasks]", text)
        self.assertIn('Name: "{autodesktop}\\Demo"', text)
        self.assertIn("Tasks: desktopicon", text)

    def test_desktop_icon_off_drops_task_and_shortcut(self):
        text = render(desktop_icon=False)
        self.assertNotIn("[Tasks]", text)
        self.assertNotIn("desktopicon", text)
        self.assertNotIn("autodesktop", text)

    def test_icon_is_optional(self):
        self.assertNotIn("SetupIconFile", render())
        self.assertIn('SetupIconFile="C:\\a\\icon.ico"', render(icon="C:\\a\\icon.ico"))

    def test_names_with_spaces_and_apostrophes(self):
        text = render(app_name="Bob's Demo App", exe_name="bob demo.exe", publisher="O'Neil & Co")
        self.assertIn('AppName="Bob\'s Demo App"', text)
        self.assertIn('AppMutex="Bob\'s Demo AppMutex"', text)
        self.assertIn('Filename: "{app}\\bob demo.exe"', text)
        self.assertIn('AppPublisher="O\'Neil & Co"', text)
        self.assertIn('Description: "Launch Bob\'s Demo App"', text)
        self.assertNotIn("@@", text)

    def test_installer_file_name_is_safe(self):
        _, name = inno.render_iss(**{**ARGS, "app_name": "Bob's Demo App"})
        self.assertEqual(name, "Bob's-Demo-App-1.2.3-setup.exe")

    def test_ampersand_is_doubled_in_the_run_description_only(self):
        text = render(app_name="R&D Tool")
        self.assertIn('Description: "Launch R&&D Tool"', text)
        self.assertIn('AppName="R&D Tool"', text)

    def test_output_dir_and_icon_are_not_brace_escaped(self):
        self.fails(output_dir="C:\\out{x}")
        self.fails(icon="C:\\a{b}.ico")

    def test_installer_name_drops_braces(self):
        _, name = inno.render_iss(**{**ARGS, "app_name": "A{B}"})
        self.assertEqual(name, "AB-1.2.3-setup.exe")

    def fails(self, **overrides):
        with self.assertRaises(SystemExit):
            render(**overrides)

    def test_braces_are_escaped(self):
        self.assertIn('AppPublisher="A {{B}"', render(publisher="A {B}"))

    def test_default_exe_name_is_the_app_name(self):
        self.assertIn('Filename: "{app}\\Demo.exe"', render(exe_name=""))
        self.assertIn('Filename: "{app}\\Run.exe"', render(exe_name="Run.exe"))


class ValidationTests(unittest.TestCase):
    def fails(self, **overrides):
        with self.assertRaises(SystemExit):
            render(**overrides)

    def test_missing_app_id_exits_with_an_error(self):
        self.fails(app_id="")

    def test_app_id_must_be_a_guid(self):
        self.fails(app_id="not-a-guid")

    def test_comma_in_app_name_is_rejected(self):
        self.fails(app_name="Foo, Bar")

    def test_required_fields(self):
        for field in ("app_name", "version", "publisher"):
            with self.subTest(field=field):
                self.fails(**{field: ""})

    def test_double_quote_and_path_characters_are_rejected(self):
        self.fails(app_name='My "App"')
        self.fails(app_name="a\\b")
        self.fails(publisher='Ac"me')
        self.fails(exe_name="sub/Demo.exe")


class CommandTests(unittest.TestCase):
    def test_iscc_command_line(self):
        cmd = inno.iscc_command(Path("C:/Inno/ISCC.exe"), Path("out/installer.iss"))
        self.assertEqual(cmd, [str(Path("C:/Inno/ISCC.exe")), "/Qp", str(Path("out/installer.iss"))])

    def test_choco_command_pins_the_version_only_when_given(self):
        self.assertEqual(inno.choco_command(), ["choco", "install", "innosetup", "-y", "--no-progress"])
        self.assertEqual(inno.choco_command("6.4.3")[-2:], ["--version", "6.4.3"])

    def test_choco_force_is_added_on_request(self):
        self.assertEqual(inno.choco_command("6.4.3", force=True)[-1], "--force")
        self.assertIn(3010, inno.CHOCO_OK_CODES)
        self.assertIn(1641, inno.CHOCO_OK_CODES)

    def test_parse_seconds(self):
        self.assertEqual(inno.parse_seconds(""), 15)
        self.assertEqual(inno.parse_seconds(" 30 "), 30)
        with self.assertRaises(SystemExit):
            inno.parse_seconds("soon")

    def test_parse_bool(self):
        self.assertTrue(inno.parse_bool("true"))
        self.assertFalse(inno.parse_bool("False"))

    def test_file_sha256_reads_the_whole_file(self):
        with tempfile.TemporaryDirectory() as folder:
            path = Path(folder) / "setup.exe"
            path.write_bytes(b"abc" * 500_000)
            self.assertEqual(inno.file_sha256(path), hashlib.sha256(b"abc" * 500_000).hexdigest())


if __name__ == "__main__":
    unittest.main()
