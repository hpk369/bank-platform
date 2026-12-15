"""Stage the console Space's files into a folder for upload (scripts/deploy_space.sh uses it).

The Space repo gets only what the console runs: space/ (app + static), the Kafka config helper,
and the topic constants and contracts. Never data, labels, models or .env.

Run: uv run python scripts/build_space.py build/space
"""

from __future__ import annotations

import shutil
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent

# (source relative to ROOT, destination relative to the staging folder)
FILES = [
    ("space/Dockerfile", "Dockerfile"),
    ("space/README.md", "README.md"),
    ("space/requirements.txt", "requirements.txt"),
    ("stream/__init__.py", "stream/__init__.py"),
    ("stream/common/__init__.py", "stream/common/__init__.py"),
    ("stream/common/kafka_conf.py", "stream/common/kafka_conf.py"),
    ("config/constants.yaml", "config/constants.yaml"),
]
GLOBS = [
    ("space", "*.py", "space"),
    ("space/static", "*", "space/static"),
    ("config/contracts", "*.yaml", "config/contracts"),
]


def plan() -> list[tuple[Path, str]]:
    files = [(ROOT / src, dest) for src, dest in FILES]
    for src_dir, pattern, dest_dir in GLOBS:
        for path in sorted((ROOT / src_dir).glob(pattern)):
            if path.is_file():
                files.append((path, f"{dest_dir}/{path.name}"))
    return files


def build(out: Path) -> list[str]:
    if out.exists():
        shutil.rmtree(out)
    written = []
    for src, dest in plan():
        target = out / dest
        target.parent.mkdir(parents=True, exist_ok=True)
        shutil.copyfile(src, target)
        written.append(dest)
    return written


def main(argv: list[str]) -> int:
    if len(argv) != 1:
        print("usage: build_space.py OUT_DIR", file=sys.stderr)
        return 2
    for dest in build(Path(argv[0])):
        print(dest)
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
