"""scripts/publish_model.py and scripts/fetch_artifacts.py with fake Hub clients."""

from __future__ import annotations

import importlib.util
import sys
from pathlib import Path
from types import ModuleType, SimpleNamespace
from typing import Any

import pytest

SCRIPTS = Path(__file__).resolve().parent.parent / "scripts"


def load(name: str) -> ModuleType:
    spec = importlib.util.spec_from_file_location(name, SCRIPTS / f"{name}.py")
    assert spec and spec.loader
    module = importlib.util.module_from_spec(spec)
    sys.modules[name] = module  # dataclasses look the module up by name
    spec.loader.exec_module(module)
    return module


pub = load("publish_model")
fetch_mod = load("fetch_artifacts")


class FakeHub:
    def __init__(self, private: bool = True) -> None:
        self.private = private
        self.files: list[dict[str, Any]] = []

    def repo_info(self, repo_id: str, *, repo_type: str | None = None) -> Any:
        assert repo_type == "model"
        return SimpleNamespace(private=self.private)

    def upload_file(self, **kwargs: Any) -> None:
        self.files.append(kwargs)


@pytest.fixture
def model_dir(tmp_path: Path) -> Path:
    d = tmp_path / "artifacts"
    d.mkdir()
    (d / "fraud_model.txt").write_text("tree")
    (d / "fraud_meta.json").write_text("{}")
    return d


def test_publish_model_uploads_both_files_to_fraud_folder(model_dir: Path) -> None:
    hub = FakeHub()
    pub.publish({"HF_MODEL_REPO": "me/fincrime-models"}, model_dir=model_dir, api=hub)
    assert [f["path_in_repo"] for f in hub.files] == [
        "fraud/fraud_model.txt",
        "fraud/fraud_meta.json",
    ]
    assert {f["repo_type"] for f in hub.files} == {"model"}


def test_publish_model_refuses_public_repo(model_dir: Path) -> None:
    hub = FakeHub(private=False)
    with pytest.raises(pub.PublishError, match="not private"):
        pub.publish({"HF_MODEL_REPO": "me/m"}, model_dir=model_dir, api=hub)
    assert hub.files == []


def test_publish_model_needs_trained_files(tmp_path: Path) -> None:
    with pytest.raises(pub.PublishError, match="make train-fraud"):
        pub.publish({"HF_MODEL_REPO": "me/m"}, model_dir=tmp_path, dry_run=True)


def test_publish_model_needs_repo_name(model_dir: Path) -> None:
    with pytest.raises(pub.PublishError, match="HF_MODEL_REPO"):
        pub.publish({}, model_dir=model_dir, dry_run=True)


def fake_fetcher(tmp: Path) -> tuple[Any, list[tuple[str, str, str]]]:
    calls: list[tuple[str, str, str]] = []

    def fetcher(repo_id: str, filename: str, repo_type: str, token: str) -> str:
        calls.append((repo_id, filename, repo_type))
        src = tmp / "cache" / filename
        src.parent.mkdir(parents=True, exist_ok=True)
        src.write_text(f"content of {filename}")
        return str(src)

    return fetcher, calls


def env_for(tmp: Path) -> dict[str, str]:
    return {
        "HF_TOKEN": "t",
        "HF_MODEL_REPO": "me/models",
        "HF_DATASET_REPO": "me/data",
        "FRAUD_MODEL_DIR": str(tmp / "models"),
        "REPLAY_DIR": str(tmp / "out"),
    }


def test_fetch_places_model_and_replay_file(tmp_path: Path) -> None:
    fetcher, calls = fake_fetcher(tmp_path)
    written = fetch_mod.fetch(env_for(tmp_path), fetcher)
    assert {p.name for p in written} == {"fraud_model.txt", "fraud_meta.json", "ulb_replay.parquet"}
    assert (
        tmp_path / "models" / "fraud_meta.json"
    ).read_text() == "content of fraud/fraud_meta.json"
    assert (tmp_path / "out" / "ulb_replay.parquet").exists()
    assert ("me/data", "out/ulb_replay.parquet", "dataset") in calls
    assert not list(tmp_path.rglob("*.part"))


def test_fetch_never_asks_for_labels(tmp_path: Path) -> None:
    fetcher, calls = fake_fetcher(tmp_path)
    fetch_mod.fetch(env_for(tmp_path), fetcher)
    assert all("label" not in name for _, name, _ in calls)
    assert all("label" not in d.path_in_repo for d in fetch_mod.DOWNLOADS)


def test_fetch_names_missing_variables_without_values(tmp_path: Path) -> None:
    fetcher, calls = fake_fetcher(tmp_path)
    env = env_for(tmp_path) | {"HF_TOKEN": "secret-value", "HF_DATASET_REPO": ""}
    with pytest.raises(fetch_mod.FetchError) as err:
        fetch_mod.fetch(env, fetcher)
    assert "HF_DATASET_REPO" in str(err.value) and "secret-value" not in str(err.value)
    assert calls == []
