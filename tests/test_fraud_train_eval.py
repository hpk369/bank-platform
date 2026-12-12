"""models.train_fraud and models.evaluate_fraud on synthetic data."""

from __future__ import annotations

import json

import numpy as np
import pandas as pd
import pytest

from models import evaluate_fraud as ev
from models.train_fraud import choose_repeat_min_count, threshold_at_fpr
from stream import fraud_scoring as fs
from tests.conftest import TrainedFraud


def test_threshold_at_fpr_respects_budget() -> None:
    rng = np.random.default_rng(0)
    scores = rng.random(10_000)
    labels = (rng.random(10_000) < 0.01).astype(int)
    t = threshold_at_fpr(scores, labels, 0.001)
    fpr = (scores[labels == 0] >= t).mean()
    assert fpr <= 0.001
    # and it is the smallest such observed score
    lower = scores[scores < t].max()
    assert (scores[labels == 0] >= lower).mean() > 0.001


def test_threshold_with_ties() -> None:
    scores = np.array([0.1] * 990 + [0.5] * 5 + [0.9] * 5)
    labels = np.array([0] * 995 + [1] * 5)
    t = threshold_at_fpr(scores, labels, 0.001)  # 0.5 holds 5 legit rows: too many
    assert t == 0.9


def test_choose_repeat_min_count() -> None:
    counts = pd.Series([1] * 990 + [3] * 6 + [5] * 4)
    n, rates = choose_repeat_min_count(counts, [3, 4, 5], 0.005)
    assert n == 4 and rates == {"3": 0.01, "4": 0.004, "5": 0.004}
    n, _ = choose_repeat_min_count(counts, [3], 0.0)
    assert n == 3  # nothing within budget: fall back to the strictest candidate


def test_bundle_contents(trained_fraud: TrainedFraud) -> None:
    meta = json.loads((trained_fraud.model / fs.META_FILE).read_text())
    assert meta["features"] == fs.MODEL_FEATURES
    assert 0 < meta["threshold"] <= 1
    cal = meta["calibration"]
    assert cal["fitted_on"] == "valid" and np.all(np.diff(cal["y"]) >= 0)
    assert set(meta["legit_quantiles"]) == set(fs.QUANTILE_FEATURES)
    assert all(len(q) == fs.QUANTILE_POINTS for q in meta["legit_quantiles"].values())
    assert meta["rules"]["repeat_min_count"] in [3, 4, 5, 6, 8, 10]
    assert not list(trained_fraud.model.glob("*.pkl"))


def test_validation_fpr_within_target(trained_fraud: TrainedFraud) -> None:
    from models.train_fraud import load_split

    bundle = fs.load_bundle(trained_fraud.model)
    valid = load_split("valid", trained_fraud.out, trained_fraud.labels)
    score = bundle.score(fs.model_features(valid))
    legit = valid["label"].to_numpy() == 0
    assert (score[legit] >= bundle.threshold).mean() <= bundle.meta["target_fpr"]


def test_evaluate_and_render(trained_fraud: TrainedFraud) -> None:
    report = ev.evaluate(trained_fraud.out, trained_fraud.labels, trained_fraud.model)
    names = [m.name.split(" (")[0] for m in report["results"]]
    assert names == ["Rules only", "Model only", "Combined"]
    model = report["results"][1]
    assert model.pr_auc > report["results"][0].pr_auc  # planted signal: model wins
    combined = report["results"][2]
    assert combined.alerts_per_10k >= model.alerts_per_10k
    text = ev.render(report, generated_at="2026-12-12T00:00:00Z")
    assert text.startswith("# Fraud scorecard (ULB replay slice)")
    assert "The model beats the rules on PR-AUC" in text
    assert "| Model only (MODEL_HIGH) |" in text
    assert "2026-12-12T00:00:00Z" in text


def test_operating_point_binary_na_when_fpr_too_high() -> None:
    y = np.array([0] * 98 + [1] * 2)
    alert = np.array([True] * 10 + [False] * 88 + [True, False])
    m = ev.operating_point("Rules", y, alert.astype(float), alert, 0.001, True)
    assert m.recall_at_fpr is None
    assert m.precision == pytest.approx(1 / 11)
    assert m.alerts_per_10k == pytest.approx(1100.0)
