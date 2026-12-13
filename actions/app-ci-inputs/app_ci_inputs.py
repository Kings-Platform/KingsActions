import os
import sys


def missing(env) -> list[str]:
    if env.get("APP_CI", "").lower() != "true":
        return []
    names = {"APP_CI_RUNS_ON": "runs-on", "APP_CI_PACKAGE": "package"}
    return [f"the {label} input" for key, label in names.items() if not env.get(key, "").strip()]


def main() -> None:
    absent = missing(os.environ)
    if absent:
        print(f"::error title=ci::ci needs {' and '.join(absent)}", file=sys.stderr)
        sys.exit(1)
    print("CI inputs present.")


if __name__ == "__main__":
    main()
