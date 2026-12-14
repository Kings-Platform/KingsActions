import os
import uuid


def build_notes(
    title: str,
    *,
    ci_skipped: bool,
    actor: str,
    branch: str,
    commit: str,
    run_url: str,
    installer_test_skipped: bool = False,
) -> str:
    lines = []
    if ci_skipped:
        # The actor stays in backticks: a bare @name would notify that account.
        lines += [
            f"**Warning: CI was skipped for this build.** Its checks did not run. Run started by `{actor}`.",
            "",
        ]
    if installer_test_skipped:
        lines += [
            f"**Warning: the installer was not tested for this build.** It was never installed, started, updated or uninstalled. Run started by `{actor}`.",
            "",
        ]
    lines += [
        title,
        "",
        f"- Branch: `{branch}`",
        f"- Commit: `{commit}`",
        f"- Run: {run_url}",
    ]
    return "\n".join(lines) + "\n"


def main() -> None:
    env = os.environ
    notes = build_notes(
        env["NOTES_TITLE"],
        ci_skipped=env.get("NOTES_CI_SKIPPED", "").lower() == "true",
        installer_test_skipped=env.get("NOTES_INSTALLER_TEST_SKIPPED", "").lower() == "true",
        actor=env.get("NOTES_ACTOR", ""),
        branch=env.get("NOTES_BRANCH", ""),
        commit=env.get("NOTES_COMMIT", ""),
        run_url=env.get("NOTES_RUN_URL", ""),
    )
    print(notes)
    github_output = env.get("GITHUB_OUTPUT")
    if github_output:
        # A multi-line value needs a delimiter no line of it can match.
        delimiter = f"notes_{uuid.uuid4().hex}"
        with open(github_output, "a", encoding="utf-8") as f:
            f.write(f"notes<<{delimiter}\n{notes}{delimiter}\n")


if __name__ == "__main__":
    main()
