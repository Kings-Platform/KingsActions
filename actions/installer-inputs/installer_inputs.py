import os
import sys


def missing(env) -> list[str]:
    names = {"INSTALLER_APP_ID": "the app-id input", "INSTALLER_SIGNING_KEY": "the release-signing-key secret"}
    return [label for key, label in names.items() if not env.get(key, "").strip()]


def main() -> None:
    absent = missing(os.environ)
    if absent:
        print(f"::error title=installer::installer needs {' and '.join(absent)}", file=sys.stderr)
        sys.exit(1)
    print("Installer inputs present.")


if __name__ == "__main__":
    main()
