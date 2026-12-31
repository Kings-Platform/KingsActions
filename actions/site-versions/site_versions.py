import html
import json
import os
import re
import subprocess
import sys
import tempfile
import time
import zipfile
from pathlib import Path, PurePosixPath
from urllib.parse import quote, urlsplit

ASSET = "site.zip"
TAG = re.compile(r"v?([0-9]+)\.([0-9]+)\.([0-9]+)")
VERSION = re.compile(r"([0-9]+)\.([0-9]+)")
# GitHub Pages refuses a published site above 1 GB.
SIZE_LIMIT = 1_000_000_000
SIZE_WARNING = SIZE_LIMIT * 8 // 10
WINDOWS = os.name == "nt"
# The release list can lag behind an upload.
LIST_RETRIES = 3
LIST_WAIT = 5


def fail(message: str) -> None:
    print(f"::error title=site-versions::{message}")
    sys.exit(1)


def warning(message: str) -> None:
    print(f"::warning title=site-versions::{message}")


def notice(message: str) -> None:
    print(f"::notice title=site-versions::{message}")


def write_line(variable: str, line: str) -> None:
    target = os.environ.get(variable)
    if target:
        with open(target, "a", encoding="utf-8") as handle:
            handle.write(line + "\n")


def write_output(name: str, value: str) -> None:
    write_line("GITHUB_OUTPUT", f"{name}={value}")


def gh(*args: str, failure: str) -> str:
    result = subprocess.run(
        ["gh", *args], check=False, capture_output=True, text=True, encoding="utf-8", errors="replace"
    )
    if result.returncode != 0:
        fail(f"{failure}: {' '.join(result.stderr.split())}")
    return result.stdout


def pages_url(repository: str) -> str:
    """The URL of the Pages site, ending in one slash."""
    answer = gh(
        "api", f"repos/{repository}/pages",
        failure=f"Reading the Pages URL of {repository} failed (the token needs `pages: read`)",
    )
    url = json.loads(answer).get("html_url")
    if not url:
        fail(f"GitHub Pages of {repository} has no URL yet; is Pages enabled?")
    return url.rstrip("/") + "/"


def version_of_tag(tag: str) -> str:
    match = TAG.fullmatch(tag)
    if not match:
        fail(f"tag '{tag}' is not X.Y.Z or vX.Y.Z, so it belongs to no version")
    return f"{int(match[1])}.{int(match[2])}"


def count_of(text: str) -> int:
    if not re.fullmatch(r"[0-9]+", text.strip()) or int(text) < 1:
        fail(f"versions must be a whole number, 1 or more, not '{text}'")
    return int(text)


def pinned_of(text: str) -> list[str]:
    pinned = []
    for item in re.split(r"[\s,]+", text.strip()):
        if not item:
            continue
        match = VERSION.fullmatch(item)
        if not match:
            fail(f"pinned-versions holds '{item}', which is not X.Y")
        pinned.append(f"{int(match[1])}.{int(match[2])}")
    return pinned


def prepare() -> None:
    version = version_of_tag(os.environ.get("TAG", ""))
    if os.environ.get("VERSIONS"):
        count_of(os.environ["VERSIONS"])
    url = f"{pages_url(os.environ['REPOSITORY'])}{version}/"
    write_line("GITHUB_ENV", f"SITE_VERSION={version}")
    write_line("GITHUB_ENV", f"SITE_URL={url}")
    print(f"Version {version} will be published at {url}")


def leaves_folder(name: str) -> bool:
    """A zip member name that could be written outside the folder it is extracted to, on some system."""
    path = PurePosixPath(name)
    return path.is_absolute() or ".." in path.parts or "\\" in name or re.match(r"[A-Za-z]:", name) is not None


def files_of(folder: Path) -> dict[str, Path]:
    return {
        path.relative_to(folder).as_posix(): path
        for root, _, names in os.walk(folder, followlinks=True)
        for path in (Path(root, name) for name in names)
        if path.is_file()
    }


def zip_files(files: dict[str, Path], archive: Path) -> None:
    """The same files give the same bytes."""
    with zipfile.ZipFile(archive, "w") as bundle:
        for name in sorted(files):
            info = zipfile.ZipInfo(name, date_time=(1980, 1, 1, 0, 0, 0))
            info.compress_type = zipfile.ZIP_DEFLATED
            info.external_attr = 0o100644 << 16
            bundle.writestr(info, files[name].read_bytes())


def attach() -> None:
    tag = os.environ.get("TAG", "")
    version_of_tag(tag)
    repository = os.environ["REPOSITORY"]
    given = os.environ.get("SITE_PATH", "")
    folder = Path(given)
    if not given or not (folder / "index.html").is_file():
        fail(f"site-path '{given}' has no index.html at its root")
    files = files_of(folder)
    # A zip that assemble refuses would block every later publish. A Windows runner can't write ':' at all.
    refused = sorted(name for name in files if leaves_folder(name) or ":" in name)
    if refused:
        fail(f"The site holds file names that can't be published (no ':' or '\\'): {', '.join(refused[:10])}")
    with tempfile.TemporaryDirectory() as tmp:
        archive = Path(tmp, ASSET)
        zip_files(files, archive)
        gh(
            "release", "upload", tag, str(archive), "--clobber", "--repo", repository,
            failure=f"Attaching {ASSET} to release {tag} failed. The release must exist and accept assets (not be "
            "immutable), and the job needs `contents: write`. Run the job again: the old asset is deleted before the "
            f"upload, so the release may be left without its {ASSET}",
        )
        print(f"Attached {ASSET} ({archive.stat().st_size / 1_000_000:.1f} MB) to release {tag}")


def json_items(text: str) -> list:
    """The items of every page: `gh api --paginate` may print one array per page."""
    decoder = json.JSONDecoder()
    items, index = [], 0
    text = text.strip()
    while index < len(text):
        page, index = decoder.raw_decode(text, index)
        items.extend(page)
        while index < len(text) and text[index].isspace():
            index += 1
    return items


def list_releases(repository: str) -> list[dict]:
    answer = gh(
        "api", "--paginate", f"repos/{repository}/releases?per_page=100",
        failure=f"Listing the releases of {repository} failed",
    )
    return json_items(answer)


def number(version: str) -> tuple[int, int]:
    major, minor = version.split(".")
    return int(major), int(minor)


def has_site(release: dict) -> bool:
    return any(a["name"] == ASSET and a.get("state", "uploaded") == "uploaded" for a in release.get("assets", []))


def versions_with_a_site(releases: list[dict]) -> tuple[dict[str, tuple[str, str]], list[str]]:
    """{X.Y: (tag used, tag of the highest patch)}, and the versions that have no site at all, newest first."""
    patches: dict[str, list[tuple[int, str, bool]]] = {}
    for release in releases:
        match = TAG.fullmatch(release.get("tag_name") or "")
        if not match or release.get("draft") or release.get("prerelease"):
            continue
        version = f"{int(match[1])}.{int(match[2])}"
        patches.setdefault(version, []).append((int(match[3]), match[0], has_site(release)))

    found: dict[str, tuple[str, str]] = {}
    without = []
    for version, entries in patches.items():
        ordered = sorted(entries, key=lambda entry: (entry[0], entry[2]), reverse=True)
        used = next((tag for _, tag, site in ordered if site), None)
        if used is None:
            without.append(version)
        else:
            found[version] = (used, ordered[0][1])
    return found, sorted(without, key=number, reverse=True)


def select(available: dict, count: int, pinned: list[str]) -> list[str]:
    """The newest `count` versions and the pinned ones, newest first."""
    missing = [version for version in pinned if version not in available]
    if missing:
        fail(f"Pinned version(s) without a published release holding {ASSET}: {', '.join(missing)}")
    newest = sorted(available, key=number, reverse=True)[:count]
    return sorted({*newest, *pinned}, key=number, reverse=True)


def extract(archive: Path, folder: Path, tag: str) -> None:
    try:
        with zipfile.ZipFile(archive) as bundle:
            for name in bundle.namelist():
                if leaves_folder(name):
                    fail(f"{ASSET} of release {tag} holds '{name}', which would be written outside its folder")
                if WINDOWS and ":" in name:
                    fail(f"{ASSET} of release {tag} holds '{name}', which a Windows runner can't write")
            if "index.html" not in bundle.namelist():
                fail(f"{ASSET} of release {tag} has no index.html at its root")
            bundle.extractall(folder)
    except zipfile.BadZipFile as error:
        fail(f"{ASSET} of release {tag} is not a valid zip: {error}")


def script_literal(value: object) -> str:
    """JSON that can't close the <script> element it is written in."""
    return json.dumps(value).replace("<", "\\u003c").replace(">", "\\u003e").replace("&", "\\u0026")


def redirect_page(target: str) -> str:
    link = html.escape(target)
    return f"""<!doctype html>
<html lang="en">
<head>
<meta charset="utf-8">
<title>Redirecting</title>
<link rel="canonical" href="{link}">
<script>location.replace({script_literal(target)} + location.search + location.hash)</script>
<meta http-equiv="refresh" content="0; url={link}">
</head>
<body><a href="{link}">This page moved</a></body>
</html>
"""


def redirect_target(page: PurePosixPath, latest: str) -> str:
    """The URL, relative to the root copy of `page`, of the same page in the latest version."""
    path = f"{latest}/{page.as_posix()}"
    if page.name == "index.html":
        path = path.removesuffix("index.html")
    return "../" * (len(page.parts) - 1) + quote(path)


def keep_old_links(site: Path, latest: str, versions: list[str]) -> None:
    source = site / latest
    for path in sorted(source.rglob("*")):
        if not path.is_file():
            continue
        page = PurePosixPath(path.relative_to(source).as_posix())
        is_page = page.suffix.lower() in (".html", ".htm")
        # Root copies never replace a published version, nor the two files the root has of its own.
        if page.parts[0] in versions or page.as_posix() in ("404.html", "versions.json"):
            continue
        if not is_page and len(page.parts) > 1:
            continue
        copy = site / page
        copy.parent.mkdir(parents=True, exist_ok=True)
        if is_page:
            copy.write_text(redirect_page(redirect_target(page, latest)), encoding="utf-8")
        else:
            copy.write_bytes(path.read_bytes())


def not_found_page(base: str, latest: str, versions: list[str]) -> str:
    """GitHub Pages serves the root 404.html at any depth, so every URL in it is absolute."""
    home = html.escape(f"{base}{latest}/")
    return f"""<!doctype html>
<html lang="en">
<head>
<meta charset="utf-8">
<meta name="viewport" content="width=device-width, initial-scale=1">
<title>Page not found</title>
<style>body {{ font-family: system-ui, sans-serif; margin: 4rem auto; max-width: 36rem; padding: 0 1rem }}</style>
</head>
<body>
<h1>Page not found</h1>
<p id="message">This page does not exist.</p>
<p><a id="version" hidden></a></p>
<p><a href="{home}">Go to the latest version ({html.escape(latest)})</a></p>
<script>
(function () {{
  var base = {script_literal(base)}, latest = {script_literal(latest)}, published = {script_literal(versions)};
  var path = location.pathname;
  if (path.toLowerCase().indexOf(base.toLowerCase()) !== 0) return;
  var rest = path.slice(base.length);
  var first = rest.split("/")[0];
  var message = document.getElementById("message");
  if (published.indexOf(first) !== -1) {{
    message.textContent = "Page not found in version " + first + ".";
    if (first !== latest) {{
      var link = document.getElementById("version");
      link.href = base + first + "/";
      link.textContent = "Go to the home of version " + first;
      link.hidden = false;
    }}
  }} else if (/^[0-9]+\\.[0-9]+$/.test(first)) {{
    message.textContent = "Version " + first + " is not published.";
  }} else {{
    location.replace(base + latest + "/" + rest + location.search + location.hash);
  }}
}})();
</script>
</body>
</html>
"""


def folder_size(folder: Path) -> int:
    return sum(path.stat().st_size for path in folder.rglob("*") if path.is_file())


def report(rows: list[tuple[str, str, int]], total: int) -> None:
    print("Published versions:")
    for version, tag, size in rows:
        print(f"  {version}  release {tag}  {size / 1_000_000:.1f} MB")
    print(f"  total with the root files: {total / 1_000_000:.1f} MB")
    table = ["### Published site versions", "", "| Version | Release | MB |", "| --- | --- | ---: |"]
    table += [f"| {version} | {tag} | {size / 1_000_000:.1f} |" for version, tag, size in rows]
    write_line("GITHUB_STEP_SUMMARY", "\n".join(table))


def releases_with(repository: str, tag: str) -> list[dict]:
    """The releases, listed again while the one of `tag` or its site is not in the list."""
    for attempt in range(LIST_RETRIES + 1):
        releases = list_releases(repository)
        if not tag or any(r.get("tag_name") == tag and has_site(r) for r in releases):
            return releases
        if attempt < LIST_RETRIES:
            time.sleep(LIST_WAIT)
    fail(f"Release {tag} with its {ASSET} is not in the releases of {repository}")


def left_out(tag: str, releases: list[dict], available: dict, versions: list[str]) -> str:
    """Why the site of release `tag` is not in what gets published; empty when it is."""
    release = next(r for r in releases if r.get("tag_name") == tag)
    if release.get("draft"):
        return "it is a draft"
    if release.get("prerelease"):
        return "it is a pre-release"
    if not TAG.fullmatch(tag):
        return "its tag is not X.Y.Z or vX.Y.Z"
    version = version_of_tag(tag)
    used = available[version][0]
    if used != tag:
        return f"version {version} is published from release {used}"
    if version not in versions:
        return f"version {version} is older than the newest {len(versions)} and is not pinned"
    return ""


def assemble() -> None:
    repository = os.environ["REPOSITORY"]
    count = count_of(os.environ.get("VERSIONS", ""))
    pinned = pinned_of(os.environ.get("PINNED_VERSIONS", ""))
    site = Path(os.environ.get("DESTINATION") or Path(os.environ["RUNNER_TEMP"], "site-versions")).resolve()
    if site.exists() and (not site.is_dir() or any(site.iterdir())):
        fail(f"destination '{site}' must not exist or be an empty folder")

    base = urlsplit(pages_url(repository)).path
    given = os.environ.get("TAG", "")
    releases = releases_with(repository, given)
    available, without = versions_with_a_site(releases)
    if without:
        notice(f"Skipped, no release of them has a {ASSET}: {', '.join(without)}")
    versions = select(available, count, pinned)
    reason = left_out(given, releases, available, versions) if given else ""
    if reason:
        warning(f"The site of release {given} is not published: {reason}")
    if not versions:
        fail(f"No published release of {repository} has a {ASSET}; publish one with `tag` first")
    latest = versions[0]

    site.mkdir(parents=True, exist_ok=True)
    rows = []
    with tempfile.TemporaryDirectory() as tmp:
        for version in versions:
            tag, newest = available[version]
            if tag != newest:
                notice(f"Version {version}: release {newest} has no {ASSET}, using {tag}")
            downloads = Path(tmp, version)
            gh(
                "release", "download", tag, "--repo", repository, "--pattern", ASSET, "--dir", str(downloads),
                failure=f"Downloading {ASSET} of release {tag} failed",
            )
            extract(downloads / ASSET, site / version, tag)
            rows.append((version, tag, folder_size(site / version)))

    entries = [
        {
            "version": version,
            "title": tag.removeprefix("v"),
            "aliases": ["latest"] if version == latest else [],
            "release": tag,
        }
        for version, tag, _ in rows
    ]
    (site / "versions.json").write_text(json.dumps(entries, indent=2) + "\n", encoding="utf-8")
    keep_old_links(site, latest, versions)
    (site / "404.html").write_text(not_found_page(base, latest, versions), encoding="utf-8")

    total = folder_size(site)
    report(rows, total)
    if total > SIZE_LIMIT:
        fail(f"The site has {total / 1_000_000:.0f} MB and GitHub Pages takes up to 1 GB; lower `versions`")
    if total > SIZE_WARNING:
        print(
            f"::warning title=site-versions::The site has {total / 1_000_000:.0f} MB of the 1 GB GitHub Pages takes; "
            "lower `versions` before it stops fitting"
        )

    write_output("path", str(site))
    write_output("latest", latest)
    write_output("versions", " ".join(versions))


MODES = {"prepare": prepare, "attach": attach, "assemble": assemble}


def main() -> None:
    mode = os.environ.get("MODE", "")
    if mode not in MODES:
        fail(f"mode must be one of {', '.join(MODES)}, not '{mode}'")
    MODES[mode]()


if __name__ == "__main__":
    # The console of a Windows runner uses a code page that can't encode everything gh prints.
    sys.stdout.reconfigure(errors="replace")
    main()
