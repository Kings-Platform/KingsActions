import os
import sys
import zipfile
from pathlib import Path


def zip_target(source: Path) -> Path:
    # A folder name may contain dots, so the suffix is appended instead of replaced.
    return source.with_name(source.name + ".zip") if source.is_dir() else source.with_suffix(".zip")


def make_zip(source: Path, target: Path) -> None:
    with zipfile.ZipFile(target, "w", zipfile.ZIP_DEFLATED) as archive:
        if source.is_dir():
            for item in sorted(source.rglob("*")):
                archive.write(item, arcname=(Path(source.name) / item.relative_to(source)).as_posix())
        else:
            archive.write(source, arcname=source.name)


def main() -> None:
    source = Path(sys.argv[1])
    if not source.exists():
        print(f"::error title=to-zip::path not found: {source}", file=sys.stderr)
        sys.exit(1)

    target = zip_target(source)
    make_zip(source, target)

    size = target.stat().st_size / 1048576
    print(f"{source.name} compressed into {target.name} ({size:.1f} MB).")

    github_output = os.environ.get("GITHUB_OUTPUT")
    if github_output:
        with open(github_output, "a", encoding="utf-8") as f:
            f.write(f"zip-path={target}\n")


if __name__ == "__main__":
    main()
