import hashlib
import json
import os
import subprocess
import sys
import tempfile
import zipfile
from pathlib import Path


def write_output(name: str, value: str) -> None:
    github_output = os.environ.get("GITHUB_OUTPUT")
    if github_output:
        with open(github_output, "a", encoding="utf-8") as f:
            f.write(f"{name}={value}\n")


def installer_assets(release: dict) -> tuple[str, str] | None:
    """(zip name, manifest name) when the release ships an installer: a .zip next to latest.json."""
    names = [asset["name"] for asset in release.get("assets", [])]
    zips = [name for name in names if name.lower().endswith(".zip")]
    manifests = [name for name in names if name == "latest.json"]
    return (zips[0], manifests[0]) if zips and manifests else None


def choose_release(releases: list[dict], *, prereleases: bool, exclude_tag: str) -> dict | None:
    """The newest published release with an installer; releases come newest first."""
    for release in releases:
        if release.get("draft") or release["tag_name"] == exclude_tag:
            continue
        if release.get("prerelease") and not prereleases:
            continue
        if installer_assets(release):
            return release
    return None


def pick_exe(names: list[str]) -> str | None:
    exes = [name for name in names if name.lower().endswith(".exe") and not name.endswith("/")]
    return exes[0] if len(exes) == 1 else None


def sha256(path: Path) -> str:
    digest = hashlib.sha256()
    with open(path, "rb") as f:
        for chunk in iter(lambda: f.read(1 << 20), b""):
            digest.update(chunk)
    return digest.hexdigest()


def gh(*args: str) -> str:
    return subprocess.run(["gh", *args], check=True, capture_output=True, text=True).stdout


def fail(message: str) -> None:
    print(f"::error title=installer-previous::{message}", file=sys.stderr)
    sys.exit(1)


def none_found(reason: str) -> None:
    print(f"::notice title=installer-previous::{reason} The update test is skipped.")
    write_output("found", "false")
    write_output("setup-path", "")
    write_output("version", "")


def main() -> None:
    repo = os.environ["PREVIOUS_REPOSITORY"]
    prereleases = os.environ.get("PREVIOUS_PRERELEASES", "").lower() == "true"
    exclude = os.environ.get("PREVIOUS_EXCLUDE_TAG", "")
    out_dir = Path(os.environ.get("PREVIOUS_OUTPUT_DIR") or "previous-installer").resolve()

    releases = json.loads(gh("api", f"repos/{repo}/releases?per_page=50"))
    release = choose_release(releases, prereleases=prereleases, exclude_tag=exclude)
    if release is None:
        none_found("No published release with an installer (a .zip next to latest.json) was found.")
        return
    zip_name, manifest_name = installer_assets(release)
    tag = release["tag_name"]

    with tempfile.TemporaryDirectory() as tmp:
        for name in (zip_name, manifest_name):
            gh("release", "download", tag, "--repo", repo, "--pattern", name, "--dir", tmp, "--clobber")
        manifest = json.loads((Path(tmp) / manifest_name).read_text(encoding="utf-8"))
        archive = Path(tmp) / zip_name
        if manifest.get("sha256") and sha256(archive) != manifest["sha256"]:
            fail(f"the {zip_name} of release {tag} does not match the sha256 in its manifest.")
        out_dir.mkdir(parents=True, exist_ok=True)
        with zipfile.ZipFile(archive) as zf:
            member = pick_exe(zf.namelist())
            if member is None:
                fail(f"the {zip_name} of release {tag} must hold exactly one .exe, found {zf.namelist()}.")
            setup = out_dir / Path(member).name
            setup.write_bytes(zf.read(member))

    version = str(manifest.get("version") or tag)
    print(f"Previous installer: {setup} (release {tag}, version {version})")
    write_output("found", "true")
    write_output("setup-path", str(setup))
    write_output("version", version)


if __name__ == "__main__":
    main()
