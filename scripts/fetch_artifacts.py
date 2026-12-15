"""Download what the VM jobs need from the private Hugging Face repos.

Runs on the VM (bootstrap.sh calls it; or `sudo p3-run python scripts/fetch_artifacts.py`):
  HF_MODEL_REPO   fraud/fraud_model.txt, fraud/fraud_meta.json -> FRAUD_MODEL_DIR
  HF_DATASET_REPO out/ulb_replay.parquet                       -> REPLAY_DIR

Never downloads labels: the label side tables stay off the scoring VM.
Env: HF_TOKEN (a read token is enough), HF_MODEL_REPO, HF_DATASET_REPO,
FRAUD_MODEL_DIR (default /data/models/fraud), REPLAY_DIR (default /data/out).
"""

from __future__ import annotations

import os
import shutil
import sys
from collections.abc import Callable, Mapping
from dataclasses import dataclass
from pathlib import Path

DEFAULT_MODEL_DIR = "/data/models/fraud"
DEFAULT_REPLAY_DIR = "/data/out"


@dataclass(frozen=True)
class Download:
    repo_env: str  # env var naming the repo
    repo_type: str  # "model" | "dataset"
    path_in_repo: str
    target_env: str  # env var naming the local directory
    target_default: str


DOWNLOADS = (
    Download(
        "HF_MODEL_REPO", "model", "fraud/fraud_model.txt", "FRAUD_MODEL_DIR", DEFAULT_MODEL_DIR
    ),
    Download(
        "HF_MODEL_REPO", "model", "fraud/fraud_meta.json", "FRAUD_MODEL_DIR", DEFAULT_MODEL_DIR
    ),
    Download(
        "HF_DATASET_REPO", "dataset", "out/ulb_replay.parquet", "REPLAY_DIR", DEFAULT_REPLAY_DIR
    ),
)

# (repo_id, filename, repo_type, token) -> local path of the downloaded file
Fetcher = Callable[[str, str, str, str], str]


class FetchError(RuntimeError):
    pass


def hub_fetcher(repo_id: str, filename: str, repo_type: str, token: str) -> str:
    from huggingface_hub import hf_hub_download

    return str(hf_hub_download(repo_id, filename, repo_type=repo_type, token=token))


def fetch(env: Mapping[str, str], fetcher: Fetcher = hub_fetcher) -> list[Path]:
    if any(d.path_in_repo.startswith("labels/") for d in DOWNLOADS):
        raise FetchError("refusing to download labels to the scoring VM")
    needed = {"HF_TOKEN", *(d.repo_env for d in DOWNLOADS)}
    missing = sorted(n for n in needed if not env.get(n, "").strip())
    if missing:
        raise FetchError(f"missing environment variables: {', '.join(missing)}")

    written = []
    for d in DOWNLOADS:
        src = fetcher(env[d.repo_env].strip(), d.path_in_repo, d.repo_type, env["HF_TOKEN"].strip())
        target_dir = Path(env.get(d.target_env, "").strip() or d.target_default)
        target_dir.mkdir(parents=True, exist_ok=True)
        dest = target_dir / Path(d.path_in_repo).name
        tmp = dest.with_name(dest.name + ".part")
        shutil.copyfile(src, tmp)
        os.replace(tmp, dest)  # atomic: a running job never reads a half-written file
        written.append(dest)
    return written


def main() -> int:
    try:
        written = fetch(os.environ)
    except FetchError as err:
        print(f"error: {err}", file=sys.stderr)
        return 1
    for path in written:
        print(f"fetched {path}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
