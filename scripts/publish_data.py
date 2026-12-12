"""Upload prepared data to the private Hugging Face dataset repo (HF_DATASET_REPO).

You run this yourself, after `uv run python -m data.checks` passes. It refuses to upload if
the checks fail or if the repo is not private (licences for re-hosting are still open).

Uploads:  data/out/*.parquet -> out/,  labels/*.parquet -> labels/,
          data/manifest.json -> manifest.json,  data/DATA_CARD.md -> README.md

Run:
  uv run python scripts/publish_data.py --dry-run   # list what would be uploaded
  uv run python scripts/publish_data.py
"""

from __future__ import annotations

import argparse
import os
import sys
from pathlib import Path
from typing import Any, Protocol, cast

ROOT = Path(__file__).resolve().parent.parent
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from data.checks import PUBLISHED, Expected, run_checks  # noqa: E402
from data.common import LABELS_DIR, MANIFEST_PATH, OUT_DIR  # noqa: E402

DATA_CARD = ROOT / "data" / "DATA_CARD.md"


class HubLike(Protocol):
    def repo_info(self, repo_id: str, *, repo_type: str | None = ...) -> Any: ...
    def upload_folder(self, **kwargs: Any) -> Any: ...
    def upload_file(self, **kwargs: Any) -> Any: ...


class PublishError(RuntimeError):
    pass


def hub_api(token: str) -> HubLike:
    from huggingface_hub import HfApi

    return cast(HubLike, HfApi(token=token))


def plan_uploads(out_dir: Path, labels_dir: Path) -> list[tuple[Path, str]]:
    files = [(p, f"out/{p.name}") for p in sorted(out_dir.glob("*.parquet"))]
    files += [(p, f"labels/{p.name}") for p in sorted(labels_dir.glob("*.parquet"))]
    files += [(MANIFEST_PATH, "manifest.json"), (DATA_CARD, "README.md")]
    return files


def publish(
    env: dict[str, str],
    out_dir: Path = OUT_DIR,
    labels_dir: Path = LABELS_DIR,
    expected: Expected = PUBLISHED,
    dry_run: bool = False,
    api: HubLike | None = None,
) -> list[tuple[Path, str]]:
    repo_id = env.get("HF_DATASET_REPO", "").strip()
    if not repo_id:
        raise PublishError("missing environment variable: HF_DATASET_REPO")

    failed = [r for r in run_checks(out_dir, labels_dir, expected) if not r.ok]
    if failed:
        raise PublishError(f"data checks failed ({len(failed)}); run data.checks and fix first")

    uploads = plan_uploads(out_dir, labels_dir)
    missing = [str(p) for p, _ in uploads if not p.exists()]
    if missing:
        raise PublishError(f"missing files: {missing}")
    if dry_run:
        return uploads

    if api is None:
        token = env.get("HF_TOKEN", "").strip()
        if not token:
            raise PublishError("missing environment variable: HF_TOKEN")
        api = hub_api(token)
    info = api.repo_info(repo_id, repo_type="dataset")
    if not getattr(info, "private", False):
        raise PublishError(f"{repo_id} is not private; refusing to upload (licences are open)")

    message = "data: publish prepared ULB and Elliptic files"
    api.upload_folder(
        repo_id=repo_id,
        repo_type="dataset",
        folder_path=str(out_dir),
        path_in_repo="out",
        allow_patterns=["*.parquet"],
        commit_message=message,
    )
    api.upload_folder(
        repo_id=repo_id,
        repo_type="dataset",
        folder_path=str(labels_dir),
        path_in_repo="labels",
        allow_patterns=["*.parquet"],
        commit_message=message,
    )
    for path, dest in uploads[-2:]:
        api.upload_file(
            repo_id=repo_id,
            repo_type="dataset",
            path_or_fileobj=str(path),
            path_in_repo=dest,
            commit_message=message,
        )
    return uploads


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("--dry-run", action="store_true")
    args = parser.parse_args(argv)
    try:
        uploads = publish(dict(os.environ), dry_run=args.dry_run)
    except PublishError as err:
        print(f"error: {err}", file=sys.stderr)
        return 1
    verb = "would upload" if args.dry_run else "uploaded"
    for path, dest in uploads:
        print(f"{verb} {path.relative_to(ROOT)} -> {dest}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
