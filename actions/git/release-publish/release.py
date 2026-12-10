import json
import os
import subprocess


def gh(*args: str, check: bool = True) -> subprocess.CompletedProcess:
    result = subprocess.run(["gh", *args], capture_output=True, text=True)
    if check and result.returncode != 0:
        # Output is captured, so without this the job log shows only the exit status.
        print(f"::error title=gh {args[0]}::{result.stderr.strip() or result.stdout.strip()}")
        raise subprocess.CalledProcessError(result.returncode, result.args, result.stdout, result.stderr)
    return result


def release_exists(tag: str) -> bool:
    return gh("release", "view", tag, check=False).returncode == 0


def create_release(tag: str, *, draft: bool, prerelease: bool, target: str, notes: str) -> None:
    args = ["release", "create", tag, "--title", tag, "--notes", notes]
    if draft:
        args.append("--draft")
    if prerelease:
        args.append("--prerelease")
    if target:
        args += ["--target", target]
    gh(*args)


def pr_body_for_current_commit() -> str | None:
    sha = os.environ["GITHUB_SHA"]
    repo = os.environ["GITHUB_REPOSITORY"]
    result = gh("api", f"repos/{repo}/commits/{sha}/pulls", check=False)
    if result.returncode != 0:
        return None
    prs = json.loads(result.stdout)
    return prs[0]["body"] if prs else None


def current_notes(tag: str) -> str:
    result = gh("release", "view", tag, "--json", "body")
    return json.loads(result.stdout).get("body") or ""


def main() -> None:
    env = os.environ
    tag = env.get("RELEASE_TAG_PREFIX", "") + env["RELEASE_VERSION"] + env.get("RELEASE_TAG_SUFFIX", "")
    asset_path = env.get("RELEASE_ASSET_PATH", "")
    draft = env.get("RELEASE_DRAFT", "").lower() == "true"
    prerelease = env.get("RELEASE_PRERELEASE", "").lower() == "true"
    target = env.get("RELEASE_TARGET", "")
    notes = env.get("RELEASE_NOTES", "")

    if release_exists(tag):
        print(f"Release {tag} already exists, reusing it...")
    else:
        kind = " (draft)" if draft else " (pre-release)" if prerelease else ""
        print(f"Release {tag} not found. Creating{kind}...")
        create_release(tag, draft=draft, prerelease=prerelease, target=target, notes=notes)

    # Given notes are the final description; the PR body only fills in when nobody set one.
    if not notes and not current_notes(tag).strip():
        body = pr_body_for_current_commit()
        if body:
            gh("release", "edit", tag, "--notes", body)
            print("Release notes filled with the merged PR body.")
        else:
            print("No PR found for this commit; notes stay empty.")

    if asset_path:
        print(f"Uploading {asset_path} to release {tag}...")
        gh("release", "upload", tag, asset_path, "--clobber")
        print(f"Asset uploaded to release {tag}.")
    else:
        print("No asset given; release has no attached file.")


if __name__ == "__main__":
    main()
