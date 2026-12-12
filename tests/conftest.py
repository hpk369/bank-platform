"""Shared fixtures: run the prepare scripts on the tiny synthetic inputs in tests/fixtures/."""

from __future__ import annotations

from dataclasses import dataclass
from pathlib import Path

import pytest

from data.checks import Expected
from data.prepare_elliptic import prepare_elliptic
from data.prepare_ulb import prepare_ulb

FIXTURES = Path(__file__).resolve().parent / "fixtures"
ULB_CSV = FIXTURES / "ulb" / "creditcard.csv"
ELLIPTIC_RAW = FIXTURES / "elliptic"

FIXTURE_EXPECTED = Expected(
    ulb_rows=20,
    ulb_fraud=2,
    elliptic_txns=11,
    elliptic_edges=6,
    elliptic_steps=4,
    elliptic_illicit=3,
    elliptic_licit=4,
    elliptic_unknown=4,
)


@dataclass
class Prepared:
    out: Path
    labels: Path


@pytest.fixture
def prepared(tmp_path: Path) -> Prepared:
    out, labels = tmp_path / "out", tmp_path / "labels"
    prepare_ulb(ULB_CSV, out, labels)
    prepare_elliptic(ELLIPTIC_RAW, out, labels)
    return Prepared(out, labels)


@dataclass
class TrainedFraud:
    out: Path
    labels: Path
    model: Path


@pytest.fixture(scope="session")
def trained_fraud(tmp_path_factory: pytest.TempPathFactory) -> TrainedFraud:
    """Synthetic ULB data, prepared and trained once per test session."""
    from models.train_fraud import train
    from tests.synthetic import make_ulb_csv

    root = tmp_path_factory.mktemp("fraud")
    csv = make_ulb_csv(root / "raw" / "creditcard.csv")
    out, labels, model = root / "out", root / "labels", root / "model"
    prepare_ulb(csv, out, labels)
    train(out, labels, model, params={"learning_rate": 0.1})
    return TrainedFraud(out, labels, model)
