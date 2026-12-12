"""data.download with a fake Kaggle client: files land in data/raw, manifest hashes match."""

from __future__ import annotations

import hashlib
import json
import subprocess
import sys
import zipfile
from pathlib import Path
from typing import Any

import pytest

from data import download as dl
from data.common import ROOT
from tests.conftest import FIXTURES


class FakeKaggle:
    """Writes a zip like the real client, then unzips it, using the fixture CSVs."""

    def __init__(self) -> None:
        self.calls: list[str] = []

    def dataset_download_files(
        self,
        dataset: str,
        path: str | None = None,
        force: bool = False,
        quiet: bool = True,
        unzip: bool = False,
    ) -> Any:
        assert path is not None
        self.calls.append(dataset)
        src = FIXTURES / ("ulb" if dataset == dl.DATASETS["ulb"] else "elliptic")
        zpath = Path(path) / (dataset.split("/")[1] + ".zip")
        with zipfile.ZipFile(zpath, "w") as zf:
            for f in sorted(src.rglob("*.csv")):
                zf.write(f, f.relative_to(src).as_posix())
        if unzip:
            with zipfile.ZipFile(zpath) as zf:
                zf.extractall(path)
        return None


def test_module_does_not_import_kaggle() -> None:
    code = "import sys, data.download; assert 'kaggle' not in sys.modules"
    subprocess.run([sys.executable, "-c", code], check=True, cwd=ROOT)


def test_download_writes_files_and_manifest(tmp_path: Path) -> None:
    api = FakeKaggle()
    manifest_path = tmp_path / "manifest.json"
    manifest = dl.download(["ulb", "elliptic"], tmp_path / "raw", manifest_path, api=api)
    assert api.calls == ["mlg-ulb/creditcardfraud", "ellipticco/elliptic-data-set"]
    assert not list((tmp_path / "raw").rglob("*.zip"))
    assert json.loads(manifest_path.read_text()) == manifest
    ulb = manifest["datasets"]["ulb"]
    assert ulb["kaggle_slug"] == "mlg-ulb/creditcardfraud"
    (entry,) = ulb["files"]
    path = tmp_path / "raw" / "ulb" / "creditcard.csv"
    assert entry["path"].endswith("ulb/creditcard.csv")
    assert entry["sha256"] == hashlib.sha256(path.read_bytes()).hexdigest()
    assert entry["bytes"] == path.stat().st_size
    assert len(manifest["datasets"]["elliptic"]["files"]) == 3


def test_download_one_keeps_other_manifest_entries(tmp_path: Path) -> None:
    manifest_path = tmp_path / "manifest.json"
    dl.download(["ulb", "elliptic"], tmp_path / "raw", manifest_path, api=FakeKaggle())
    manifest = dl.download(["ulb"], tmp_path / "raw", manifest_path, api=FakeKaggle())
    assert set(manifest["datasets"]) == {"ulb", "elliptic"}


def test_unknown_dataset_rejected(tmp_path: Path) -> None:
    with pytest.raises(ValueError, match="unknown datasets"):
        dl.download(["paysim"], tmp_path, tmp_path / "m.json", api=FakeKaggle())


def test_verify_detects_changes(tmp_path: Path) -> None:
    manifest_path = tmp_path / "manifest.json"
    raw = tmp_path / "raw"
    dl.download(["ulb"], raw, manifest_path, api=FakeKaggle())
    root = Path("/")  # manifest paths are absolute outside the repo root
    assert dl.verify(manifest_path, root) == []
    csv = raw / "ulb" / "creditcard.csv"
    csv.write_text(csv.read_text() + "\n")
    assert dl.verify(manifest_path, root) == [f"ulb: {csv.as_posix()} differs from the manifest"]
    csv.unlink()
    assert dl.verify(manifest_path, root) == [f"ulb: missing {csv.as_posix()}"]


def test_verify_without_manifest(tmp_path: Path) -> None:
    assert "no datasets" in dl.verify(tmp_path / "none.json", tmp_path)[0]
