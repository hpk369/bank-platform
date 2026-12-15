"""Upload the trained fraud model to the private Hugging Face model repo (HF_MODEL_REPO).

You run this yourself on the Mac after `make train-fraud`. The VM downloads the model from
there (scripts/fetch_artifacts.py), so it never needs the training data or the labels.
Refuses a repo that is not private.

Uploads:  models/artifacts/fraud_model.txt, fraud_meta.json -> fraud/

Run:
  uv run --env-file .env python scripts/publish_model.py --dry-run
  uv run --env-file .env python scripts/publish_model.py
"""

from __future__ import annotations

import argparse
import os
import sys
from pathlib import Path
from typing import Any, Protocol, cast

ROOT = Path(__file__).resolve().parent.parent
MODEL_DIR = ROOT / "models" / "artifacts"
MODEL_FILES = ("fraud_model.txt", "fraud_meta.json")


class HubLike(Protocol):
    def repo_info(self, repo_id: str, *, repo_type: str | None = ...) -> Any: ...
    def upload_file(self, **kwargs: Any) -> Any: ...


class PublishError(RuntimeError):
    pass


def hub_api(token: str) -> HubLike:
    from huggingface_hub import HfApi

    return cast(HubLike, HfApi(token=token))


def plan_uploads(model_dir: Path) -> list[tuple[Path, str]]:
    return [(model_dir / name, f"fraud/{name}") for name in MODEL_FILES]


def publish(
    env: dict[str, str],
    model_dir: Path = MODEL_DIR,
    dry_run: bool = False,
    api: HubLike | None = None,
) -> list[tuple[Path, str]]:
    repo_id = env.get("HF_MODEL_REPO", "").strip()
    if not repo_id:
        raise PublishError("missing environment variable: HF_MODEL_REPO")
    uploads = plan_uploads(model_dir)
    missing = [str(p) for p, _ in uploads if not p.exists()]
    if missing:
        raise PublishError(f"missing files: {missing}; run make train-fraud first")
    if dry_run:
        return uploads

    if api is None:
        token = env.get("HF_TOKEN", "").strip()
        if not token:
            raise PublishError("missing environment variable: HF_TOKEN")
        api = hub_api(token)
    info = api.repo_info(repo_id, repo_type="model")
    if not getattr(info, "private", False):
        raise PublishError(f"{repo_id} is not private; refusing to upload")
    for path, dest in uploads:
        api.upload_file(
            repo_id=repo_id,
            repo_type="model",
            path_or_fileobj=str(path),
            path_in_repo=dest,
            commit_message="model: publish fraud model bundle",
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
