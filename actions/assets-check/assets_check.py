import os
import re
import subprocess
import sys
import xml.etree.ElementTree as ET
from pathlib import Path

AUTO_EXCLUDED = {"docs", "tests"}
# Fonts and other third-party assets ship with their own license or readme under the uppercase
# names their authors chose (LICENSE, OFL.txt, README.md); those skip the name pattern.
ALLOWED_NAMES = re.compile(r"(LICENSE|OFL|README)([-.].*)?")
# Raster formats are inert; an embedded SVG could carry its own script.
SAFE_DATA_URI = re.compile(r"^data:image/(png|jpe?g|gif|webp)[;,]", re.I)
CSS_URL = re.compile(r"url\(\s*['\"]?\s*([^'\")\s]*)", re.I)
CSS_IMPORT = re.compile(r"@import\s+(?:url\(\s*)?['\"]?\s*([^'\")\s;]*)", re.I)
ENTITY_DECLARATION = re.compile(r"<!ENTITY", re.I)
STYLESHEET_PI = re.compile(r"<\?xml-stylesheet", re.I)


class Report:
    def __init__(self, prefix: str = ""):
        self.errors = 0
        self.prefix = prefix

    def error(self, file: str, line: int, message: str) -> None:
        self.errors += 1
        print(f"::error file={self.prefix}{file},line={line}::{message}")


def lines_of(raw: str) -> list[str]:
    return [item.strip() for item in raw.splitlines() if item.strip()]


def tracked_files(root: Path) -> list[str]:
    result = subprocess.run(["git", "ls-files", "-z"], cwd=root, capture_output=True)
    if result.returncode == 0:
        return [n for n in result.stdout.decode("utf-8").split("\0") if n]
    return sorted(str(p.relative_to(root)) for p in root.rglob("*") if p.is_file())


def resolve_folders(files: list[str], raw: str) -> list[str]:
    requested = lines_of(raw)
    if requested and requested != ["auto"]:
        return [f.strip("/") for f in requested]
    tops = {f.split("/", 1)[0] for f in files if "/" in f}
    return sorted(t for t in tops if not t.startswith(".") and t not in AUTO_EXCLUDED)


def folder_files(files: list[str], folder: str) -> list[str]:
    prefix = folder + "/"
    return [f for f in files if f.startswith(prefix) and not Path(f).name.startswith(".")]


def text_of(path: Path) -> str | None:
    try:
        data = path.read_bytes()
    except OSError:
        return None
    if b"\0" in data:
        return None
    try:
        return data.decode("utf-8")
    except UnicodeDecodeError:
        return None


def check_conflicts(report: Report, rel: str, text: str) -> None:
    # `=======` alone is also a Markdown heading underline, so it counts only inside a conflict.
    inside = False
    for number, line in enumerate(text.splitlines(), start=1):
        if line.startswith("<<<<<<<") and line[7:8] in ("", " "):
            inside = True
            report.error(rel, number, "merge conflict marker")
        elif line.startswith(">>>>>>>") and line[7:8] in ("", " "):
            inside = False
            report.error(rel, number, "merge conflict marker")
        elif inside and line == "=======":
            report.error(rel, number, "merge conflict marker")


def is_external(target: str) -> bool:
    target = target.strip()
    return bool(target) and not target.startswith("#") and not SAFE_DATA_URI.match(target)


def css_externals(css: str) -> list[str]:
    found = CSS_URL.findall(css) + CSS_IMPORT.findall(css)
    return [target for target in found if is_external(target)]


def local_name(tag: str) -> str:
    return tag.rsplit("}", 1)[-1]


def check_element(report: Report, rel: str, element: ET.Element) -> None:
    name = local_name(element.tag).lower()
    if name == "script":
        report.error(rel, 1, "<script> is not allowed in an SVG")
    if name == "style" and element.text:
        for target in css_externals(element.text):
            report.error(rel, 1, f"external reference in <style>: {target}")
    for key, value in element.attrib.items():
        attribute = local_name(key).lower()
        if attribute.startswith("on"):
            report.error(rel, 1, f"event handler attribute: {attribute}")
        elif attribute == "href" and (is_external(value) or value.strip().lower().startswith("javascript:")):
            report.error(rel, 1, f"external reference: {value.strip()[:80]}")
        elif attribute != "href":
            for target in css_externals(value):
                report.error(rel, 1, f"external reference in {attribute}: {target}")


def check_svg(report: Report, rel: str, text: str) -> None:
    if ENTITY_DECLARATION.search(text):
        report.error(rel, 1, "entity declarations are not allowed in an SVG")
    if STYLESHEET_PI.search(text):
        report.error(rel, 1, "xml-stylesheet processing instruction is not allowed in an SVG")
    try:
        root = ET.fromstring(text)
    except ET.ParseError as error:
        report.error(rel, error.position[0], f"not well-formed XML: {error}")
        return
    if local_name(root.tag).lower() != "svg":
        report.error(rel, 1, f"root element is <{local_name(root.tag)}>, expected <svg>")
    for element in root.iter():
        check_element(report, rel, element)


def check_file(report: Report, root: Path, rel: str, folder: str, pattern: re.Pattern,
               max_bytes: float, conflicts: bool) -> None:
    name = rel[len(folder) + 1:].rsplit("/", 1)[-1]
    if not (ALLOWED_NAMES.fullmatch(name) or pattern.fullmatch(name)):
        report.error(rel, 1, f"file name does not match {pattern.pattern}")
    path = root / rel
    size = path.stat().st_size
    if size > max_bytes:
        report.error(rel, 1, f"{size / 1048576:.1f} MB is over the {max_bytes / 1048576:g} MB limit")
    if not (conflicts or rel.lower().endswith(".svg")):
        return
    if (text := text_of(path)) is None:
        return
    if conflicts:
        check_conflicts(report, rel, text)
    if rel.lower().endswith(".svg"):
        check_svg(report, rel, text)


def check(root: Path, env: dict[str, str]) -> int:
    root_dir = (env.get("ASSETS_ROOT") or ".").strip().strip("/")
    report = Report("" if root_dir in ("", ".") else root_dir + "/")
    pattern = re.compile(env.get("NAME_PATTERN") or r"^[a-z0-9]+(-[a-z0-9]+)*\.[a-z0-9]+$")
    max_bytes = float(env.get("MAX_SIZE_MB") or 5) * 1048576
    conflicts = env.get("CONFLICT_MARKERS", "true") == "true"
    root = root / root_dir
    files = tracked_files(root)
    folders = resolve_folders(files, env.get("FOLDERS", "auto"))
    if not folders:
        print("::warning title=assets-check::no asset folder found, nothing to check")
    checked = 0
    for folder in folders:
        members = folder_files(files, folder)
        if not members:
            report.error(folder, 1, "folder has no tracked files")
        for rel in members:
            checked += 1
            check_file(report, root, rel, folder, pattern, max_bytes, conflicts)
    print(f"{checked} file(s) in {len(folders)} folder(s), {report.errors} error(s)")
    return 1 if report.errors else 0


if __name__ == "__main__":
    sys.exit(check(Path("."), dict(os.environ)))
