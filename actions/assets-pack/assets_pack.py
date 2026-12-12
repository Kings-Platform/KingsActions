import hashlib
import json
import os
import subprocess
import sys
import zipfile
from pathlib import Path

AUTO_EXCLUDED = {"docs", "tests"}
# The earliest timestamp a zip entry can hold.
FIXED_TIME = (1980, 1, 1, 0, 0, 0)
FILE_MODE = 0o644 << 16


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
    return sorted(f for f in files if f.startswith(prefix) and not Path(f).name.startswith("."))


def build_zip(root: Path, folder: str, members: list[str], target: Path) -> None:
    with zipfile.ZipFile(target, "w", zipfile.ZIP_DEFLATED, compresslevel=9) as archive:
        for rel in members:
            info = zipfile.ZipInfo(rel[len(folder) + 1:], FIXED_TIME)
            info.compress_type = zipfile.ZIP_DEFLATED
            info.create_system = 3
            info.external_attr = FILE_MODE
            archive.writestr(info, (root / rel).read_bytes(), compresslevel=9)


def sha256(path: Path) -> str:
    return hashlib.sha256(path.read_bytes()).hexdigest()


def pack(root: Path, env: dict[str, str]) -> list[str]:
    out = (root / (env.get("OUTPUT_DIR") or "assets-dist")).resolve()
    out.mkdir(parents=True, exist_ok=True)
    files = tracked_files(root)
    names = []
    for folder in resolve_folders(files, env.get("FOLDERS", "auto")):
        members = folder_files(files, folder)
        if not members:
            print(f"::warning title=assets-pack::{folder} has no tracked files, skipped")
            continue
        target = out / f"{folder}.zip"
        build_zip(root, folder, members, target)
        names.append(target.name)
        print(f"{target.name}: {len(members)} file(s)")
    if not names:
        print("::error title=assets-pack::no asset folder to pack", file=sys.stderr)
        sys.exit(1)
    names.sort()
    (out / "checksums.txt").write_text("".join(f"{sha256(out / n)}  {n}\n" for n in names), encoding="utf-8")
    names.append("checksums.txt")

    if github_output := env.get("GITHUB_OUTPUT"):
        with open(github_output, "a", encoding="utf-8") as f:
            f.write(f"dist-dir={out}\nfiles={json.dumps(names)}\n")
    return names


if __name__ == "__main__":
    pack(Path("."), dict(os.environ))
