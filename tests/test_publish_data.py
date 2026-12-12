"""scripts/publish_data.py with a fake Hub client: guards and what gets uploaded."""

from __future__ import annotations

import importlib.util
import json
from pathlib import Path
from types import ModuleType, SimpleNamespace
from typing import Any

import pandas as pd
import pytest

from tests.conftest import FIXTURE_EXPECTED, Prepared

SCRIPT = Path(__file__).resolve().parent.parent / "scripts" / "publish_data.py"


def load_script() -> ModuleType:
    spec = importlib.util.spec_from_file_location("publish_data", SCRIPT)
    assert spec and spec.loader
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


pub = load_script()


class FakeHub:
    def __init__(self, private: bool = True) -> None:
        self.private = private
        self.folders: list[dict[str, Any]] = []
        self.files: list[dict[str, Any]] = []

    def repo_info(self, repo_id: str, *, repo_type: str | None = None) -> Any:
        assert repo_type == "dataset"
        return SimpleNamespace(private=self.private)

    def upload_folder(self, **kwargs: Any) -> None:
        self.folders.append(kwargs)

    def upload_file(self, **kwargs: Any) -> None:
        self.files.append(kwargs)


@pytest.fixture
def side_files(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    manifest = tmp_path / "manifest.json"
    manifest.write_text(json.dumps({"datasets": {}}))
    monkeypatch.setattr(pub, "MANIFEST_PATH", manifest)


ENV = {"HF_DATASET_REPO": "someone/fincrime-data"}


@pytest.mark.usefixtures("side_files")
def test_uploads_out_labels_manifest_and_card(prepared: Prepared) -> None:
    hub = FakeHub()
    uploads = pub.publish(ENV, prepared.out, prepared.labels, FIXTURE_EXPECTED, api=hub)
    assert [f["path_in_repo"] for f in hub.folders] == ["out", "labels"]
    assert all(f["allow_patterns"] == ["*.parquet"] for f in hub.folders)
    assert all(
        f["repo_type"] == "dataset" and f["repo_id"] == ENV["HF_DATASET_REPO"] for f in hub.folders
    )
    assert [f["path_in_repo"] for f in hub.files] == ["manifest.json", "README.md"]
    dests = [d for _, d in uploads]
    assert "out/ulb_replay.parquet" in dests and "labels/ulb_labels.parquet" in dests


@pytest.mark.usefixtures("side_files")
def test_refuses_public_repo(prepared: Prepared) -> None:
    hub = FakeHub(private=False)
    with pytest.raises(pub.PublishError, match="not private"):
        pub.publish(ENV, prepared.out, prepared.labels, FIXTURE_EXPECTED, api=hub)
    assert hub.folders == [] and hub.files == []


@pytest.mark.usefixtures("side_files")
def test_refuses_when_checks_fail(prepared: Prepared) -> None:
    path = prepared.out / "ulb_replay.parquet"
    pd.read_parquet(path).assign(Class=0).to_parquet(path, index=False)
    hub = FakeHub()
    with pytest.raises(pub.PublishError, match="checks failed"):
        pub.publish(ENV, prepared.out, prepared.labels, FIXTURE_EXPECTED, api=hub)
    assert hub.folders == []


@pytest.mark.usefixtures("side_files")
def test_dry_run_uploads_nothing(prepared: Prepared) -> None:
    hub = FakeHub()
    uploads = pub.publish(
        ENV, prepared.out, prepared.labels, FIXTURE_EXPECTED, dry_run=True, api=hub
    )
    assert uploads and hub.folders == [] and hub.files == []


def test_requires_repo_name(prepared: Prepared) -> None:
    with pytest.raises(pub.PublishError, match="HF_DATASET_REPO"):
        pub.publish({}, prepared.out, prepared.labels, FIXTURE_EXPECTED, api=FakeHub())


@pytest.mark.usefixtures("side_files")
def test_requires_token_without_injected_api(prepared: Prepared) -> None:
    with pytest.raises(pub.PublishError, match="HF_TOKEN"):
        pub.publish(ENV, prepared.out, prepared.labels, FIXTURE_EXPECTED)
