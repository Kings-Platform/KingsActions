import os
import subprocess
import sys


def changed_files() -> list[str]:
    # --porcelain lists modified AND untracked files, unlike a bare `git diff`.
    status = subprocess.run(
        ["git", "status", "--porcelain"],
        capture_output=True,
        text=True,
        check=True,
    )
    return [line[3:] for line in status.stdout.splitlines() if line]


def main() -> None:
    target = sys.argv[1] if len(sys.argv) > 1 else "."

    subprocess.run([sys.executable, "-m", "isort", target], check=True)

    files = changed_files()
    n = len(files)
    changed = n > 0

    if changed:
        print(f"isort changed {n} file(s) in: {target}")
        for f in files:
            print(f"  - {f}")
    else:
        print("No imports out of order.")

    github_output = os.environ.get("GITHUB_OUTPUT")
    if github_output:
        with open(github_output, "a", encoding="utf-8") as f:
            f.write(f"changed={'true' if changed else 'false'}\n")
            f.write(f"count={n}\n")


if __name__ == "__main__":
    main()
