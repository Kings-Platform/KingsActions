import unittest
from unittest import mock

from loader import load

installer_inputs = load("installer-inputs/installer_inputs.py")


class InstallerInputsTests(unittest.TestCase):
    def test_both_present(self):
        self.assertEqual(installer_inputs.missing({"INSTALLER_APP_ID": "x", "INSTALLER_SIGNING_KEY": "k"}), [])

    def test_blank_values_are_missing(self):
        self.assertEqual(
            installer_inputs.missing({"INSTALLER_APP_ID": " ", "INSTALLER_SIGNING_KEY": ""}),
            ["the app-id input", "the release-signing-key secret"],
        )

    def test_main_fails_naming_what_is_missing_without_the_key(self):
        env = {"INSTALLER_APP_ID": "", "INSTALLER_SIGNING_KEY": "secret-value"}
        with mock.patch.dict(installer_inputs.os.environ, env, clear=True), \
                mock.patch("sys.stderr") as err, self.assertRaises(SystemExit):
            installer_inputs.main()
        written = "".join(c.args[0] for c in err.write.call_args_list)
        self.assertIn("::error title=installer::installer needs the app-id input", written)
        self.assertNotIn("secret-value", written)


if __name__ == "__main__":
    unittest.main()
