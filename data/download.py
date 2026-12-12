"""Download the public datasets from Kaggle and record each file's sha256 in data/manifest.json.

You run this yourself; tests never call Kaggle. Credentials: the Kaggle client reads
``KAGGLE_API_TOKEN`` or ``~/.kaggle/access_token``; this script never reads or prints them.

Run:
  uv run python -m data.download                 # both datasets
  uv run python -m data.download --only ulb      # one dataset
  uv run python -m data.download --verify        # re-hash data/raw against the manifest
"""

from __future__ import annotations

import argparse
import hashlib
import json
import sys
from datetime import UTC, datetime
from pathlib import Path
from typing import Any, Protocol

from data.common import MANIFEST_PATH, RAW_DIR, ROOT

DATASETS = {
    "ulb": "mlg-ulb/creditcardfraud",
    "elliptic": "ellipticco/elliptic-data-set",
}


class KaggleLike(Protocol):
    def dataset_download_files(
        self,
        dataset: str,
        path: str | None = ...,
        force: bool = ...,
        quiet: bool = ...,
        unzip: bool = ...,
    ) -> Any: ...


def kaggle_api() -> KaggleLike:
    """Authenticated Kaggle client. Imported here, not at module level: importing the
    kaggle package tries to log in straight away."""
    from kaggle.api.kaggle_api_extended import KaggleApi

    api = KaggleApi()
    api.authenticate()
    return api  # type: ignore[no-any-return]


def sha256_file(path: Path, chunk: int = 1 << 20) -> str:
    digest = hashlib.sha256()
    with path.open("rb") as fh:
        while block := fh.read(chunk):
            digest.update(block)
    return digest.hexdigest()


def _rel(path: Path) -> str:
    try:
        return path.relative_to(ROOT).as_posix()
    except ValueError:
        return path.as_posix()


def file_entries(folder: Path) -> list[dict[str, Any]]:
    return [
        {"path": _rel(p), "bytes": p.stat().st_size, "sha256": sha256_file(p)}
        for p in sorted(folder.rglob("*"))
        if p.is_file() and not p.name.endswith(".zip")
    ]


def load_manifest(path: Path) -> dict[str, Any]:
    if not path.exists():
        return {"datasets": {}}
    data = json.loads(path.read_text())
    assert isinstance(data, dict)
    return data


def download(
    names: list[str],
    raw_dir: Path = RAW_DIR,
    manifest_path: Path = MANIFEST_PATH,
    api: KaggleLike | None = None,
) -> dict[str, Any]:
    """Download ``names`` into raw_dir/<name>/, unzip, and update the manifest."""
    unknown = sorted(set(names) - DATASETS.keys())
    if unknown:
        raise ValueError(f"unknown datasets {unknown}; choose from {sorted(DATASETS)}")
    api = api or kaggle_api()
    manifest = load_manifest(manifest_path)
    for name in names:
        dest = raw_dir / name
        dest.mkdir(parents=True, exist_ok=True)
        api.dataset_download_files(DATASETS[name], path=str(dest), quiet=False, unzip=True)
        for leftover in dest.glob("*.zip"):
            leftover.unlink()
        files = file_entries(dest)
        if not files:
            raise RuntimeError(f"Kaggle download of {DATASETS[name]} produced no files")
        manifest["datasets"][name] = {
            "source": f"https://www.kaggle.com/datasets/{DATASETS[name]}",
            "kaggle_slug": DATASETS[name],
            "downloaded_at": datetime.now(UTC).strftime("%Y-%m-%dT%H:%M:%SZ"),
            "files": files,
        }
    manifest_path.parent.mkdir(parents=True, exist_ok=True)
    manifest_path.write_text(json.dumps(manifest, indent=2, sort_keys=True) + "\n")
    return manifest


def verify(manifest_path: Path = MANIFEST_PATH, root: Path = ROOT) -> list[str]:
    """Return a list of problems (missing files, size or hash mismatches); empty when all match."""
    manifest = load_manifest(manifest_path)
    if not manifest["datasets"]:
        return [f"{_rel(manifest_path)} has no datasets; run the download first"]
    problems = []
    for name, entry in sorted(manifest["datasets"].items()):
        for f in entry["files"]:
            path = root / f["path"]
            if not path.exists():
                problems.append(f"{name}: missing {f['path']}")
            elif path.stat().st_size != f["bytes"] or sha256_file(path) != f["sha256"]:
                problems.append(f"{name}: {f['path']} differs from the manifest")
    return problems


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("--only", choices=sorted(DATASETS), action="append")
    parser.add_argument("--verify", action="store_true", help="check data/raw against the manifest")
    args = parser.parse_args(argv)
    if args.verify:
        problems = verify()
        for p in problems:
            print(f"FAIL {p}")
        print("manifest OK" if not problems else f"{len(problems)} problem(s)")
        return 1 if problems else 0
    manifest = download(args.only or sorted(DATASETS))
    for name, entry in sorted(manifest["datasets"].items()):
        for f in entry["files"]:
            print(f"{name}  {f['sha256'][:12]}  {f['bytes']:>12,}  {f['path']}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
