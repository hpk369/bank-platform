"""stream.fraud_scoring: features, rules, wording, evidence and alert shape."""

from __future__ import annotations

import json
import re
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

import numpy as np
import pandas as pd
import pytest
import yaml

from data.common import forbidden_label_names
from stream import fraud_scoring as fs
from tests.conftest import TrainedFraud

ROOT = Path(__file__).resolve().parent.parent
BANNED = re.compile(r"\b(fraudulent|criminal|guilty|launder\w*|is fraud)\b", re.IGNORECASE)


def card_rows(trained: TrainedFraud, n: int = 400) -> pd.DataFrame:
    df = pd.read_parquet(trained.out / "ulb_replay.parquet").tail(n).reset_index(drop=True)
    df["produced_at"] = pd.Timestamp("2026-12-12T10:00:00Z")
    df["repeat_count"] = fs.repeat_counts(df["amount"], df["source_time_s"], 60)
    return df


# --- features -------------------------------------------------------------------------------


def test_model_features() -> None:
    df = pd.DataFrame({"amount": [0.0, 99.0], "source_time_s": [3599.0, 90_000.0]})
    for c in fs.PCA:
        df[c] = 0.5
    X = fs.model_features(df)
    assert list(X.columns) == fs.MODEL_FEATURES
    assert X["log_amount"].tolist() == pytest.approx([0.0, np.log(100.0)])
    assert X["hour_of_day"].tolist() == [0.0, 1.0]  # 90,000 s = 25 h -> hour 1


def test_features_never_include_labels() -> None:
    assert not {f.lower() for f in fs.MODEL_FEATURES} & forbidden_label_names()


# --- REPEAT_AMOUNT --------------------------------------------------------------------------


def test_repeat_counts_window() -> None:
    amount = pd.Series([1.0, 1.0, 2.0, 1.0, 1.0])
    t = pd.Series([0.0, 30.0, 31.0, 60.0, 61.0])
    assert fs.repeat_counts(amount, t, 60).tolist() == [1, 2, 1, 3, 3]


def test_repeat_counts_cent_precision() -> None:
    amount = pd.Series([1.00, 1.001, 1.01])
    t = pd.Series([0.0, 1.0, 2.0])
    assert fs.repeat_counts(amount, t, 60).tolist() == [1, 2, 1]


def test_streaming_state_matches_offline() -> None:
    times = [0.0, 10.0, 20.0, 65.0, 70.0, 140.0, 141.0]
    offline, _ = fs.repeat_counts_for_group([], times, 60)
    a, state = fs.repeat_counts_for_group([], times[:3], 60)
    b, state = fs.repeat_counts_for_group(state, times[3:5], 60)
    c, state = fs.repeat_counts_for_group(state, times[5:], 60)
    assert a + b + c == offline == [1, 2, 3, 3, 4, 1, 2]
    assert state == [140.0, 141.0]


# --- wording --------------------------------------------------------------------------------


def test_relative_phrase_is_a_safe_lower_bound() -> None:
    q = np.linspace(0, 1000, fs.QUANTILE_POINTS).tolist()  # quantile i/1000 == i
    assert fs.relative_phrase(2000.0, q) == "higher than 99.9% of"
    assert fs.relative_phrase(-5.0, q) == "lower than 99.9% of"
    assert fs.relative_phrase(900.5, q) == "higher than 90.0% of"
    assert fs.relative_phrase(100.5, q) == "lower than 89.9% of"


def test_feature_notes_cover_every_feature() -> None:
    notes = yaml.safe_load((ROOT / "explain" / "feature_notes.yaml").read_text())
    assert {"log_amount", "hour_of_day", "pca"} <= set(notes["features"])
    assert {"MODEL_HIGH", "HIGH_AMOUNT", "REPEAT_AMOUNT"} == set(notes["rules"])
    for feature in fs.MODEL_FEATURES:
        assert fs.driver_label(feature)


def test_pca_wording_has_no_invented_meaning() -> None:
    notes = yaml.safe_load((ROOT / "explain" / "feature_notes.yaml").read_text())
    pca = notes["features"]["pca"]
    assert "anonymised PCA component" in pca["label"]
    assert "legitimate transactions in training" in pca["template"]


# --- alerts ---------------------------------------------------------------------------------


@pytest.fixture(scope="module")
def alerts(trained_fraud: TrainedFraud) -> list[dict[str, Any]]:
    bundle = fs.load_bundle(trained_fraud.model)
    out = fs.score_alerts(
        bundle, card_rows(trained_fraud), datetime(2026, 12, 12, 10, 0, 1, tzinfo=UTC)
    )
    assert out, "synthetic replay slice should raise some alerts"
    return out


def test_alert_matches_contract(alerts: list[dict[str, Any]]) -> None:
    contract = yaml.safe_load((ROOT / "config" / "contracts" / "alerts.yaml").read_text())
    names = [f["name"] for f in contract["fields"]]
    for a in alerts:
        assert list(a) == names
        assert a["lane"] == "fraud"
        assert a["rules"] and set(a["rules"]) <= {"MODEL_HIGH", "HIGH_AMOUNT", "REPEAT_AMOUNT"}
        assert a["produced_at"] == "2026-12-12T10:00:00.000Z"
        assert a["scored_at"] == "2026-12-12T10:00:01.000Z"


def test_every_alert_has_three_drivers_linked_to_evidence(alerts: list[dict[str, Any]]) -> None:
    for a in alerts:
        assert len(a["drivers"]) == 3
        ids = {item["id"] for item in a["evidence"]["items"]}
        for d in a["drivers"]:
            assert d["evidence_id"] in ids
            assert d["feature"] in fs.MODEL_FEATURES
            assert d["direction"] in ("raises", "lowers")
        contribs = [abs(d["contribution"]) for d in a["drivers"]]
        assert contribs == sorted(contribs, reverse=True)


def test_evidence_ids_are_sequential(alerts: list[dict[str, Any]]) -> None:
    for a in alerts:
        ev = a["evidence"]
        assert ev["case_id"] == a["event_id"] and ev["lane"] == "fraud"
        assert [i["id"] for i in ev["items"]] == [f"E{k}" for k in range(1, len(ev["items"]) + 1)]
        kinds = [i["kind"] for i in ev["items"]]
        assert kinds[0] == "score" and kinds.count("rule") == len(a["rules"])
        assert kinds.count("driver") == 3


def test_alert_numbers_appear_in_evidence_text(alerts: list[dict[str, Any]]) -> None:
    for a in alerts:
        text = " ".join(i["text"] for i in a["evidence"]["items"])
        assert f"{a['score']:.3f}" in text
        assert f"{a['threshold']:.3f}" in text


def test_no_labels_or_accusations_in_alerts(alerts: list[dict[str, Any]]) -> None:
    forbidden = forbidden_label_names()
    for a in alerts:
        blob = json.dumps(a)
        keys = set(re.findall(r'"([A-Za-z_]+)":', blob))
        assert not {k.lower() for k in keys} & forbidden
        assert not BANNED.search(blob)


def test_rules_fire_as_configured(trained_fraud: TrainedFraud) -> None:
    bundle = fs.load_bundle(trained_fraud.model)
    df = card_rows(trained_fraud)
    scores = bundle.score(fs.model_features(df))
    rules = fs.fired_rules(bundle, scores, df["amount"], df["repeat_count"])
    for r, s, amt, rep in zip(rules, scores, df["amount"], df["repeat_count"], strict=True):
        assert ("MODEL_HIGH" in r) == (s >= bundle.threshold)
        assert ("HIGH_AMOUNT" in r) == (amt > bundle.high_amount)
        assert ("REPEAT_AMOUNT" in r) == (rep >= bundle.repeat_min_count)


def test_repeat_amount_alert_wording(trained_fraud: TrainedFraud) -> None:
    bundle = fs.load_bundle(trained_fraud.model)
    df = card_rows(trained_fraud).head(1).assign(amount=1.0, repeat_count=bundle.repeat_min_count)
    (alert,) = fs.score_alerts(bundle, df)
    assert "REPEAT_AMOUNT" in alert["rules"]
    rule_text = next(
        i["text"] for i in alert["evidence"]["items"] if i["data"].get("rule") == "REPEAT_AMOUNT"
    )
    assert rule_text.startswith(
        f"The same amount 1.00 appeared {bundle.repeat_min_count} times within 60 seconds"
    )


def test_no_rule_no_alert(trained_fraud: TrainedFraud) -> None:
    bundle = fs.load_bundle(trained_fraud.model)
    assert fs.score_alerts(bundle, card_rows(trained_fraud).iloc[0:0]) == []


def test_kafka_rows_are_keyed_by_event_id(alerts: list[dict[str, Any]]) -> None:
    rows = fs.alerts_to_kafka_rows(alerts)
    assert rows["key"].tolist() == [a["event_id"] for a in alerts]
    assert json.loads(rows["value"].iloc[0]) == alerts[0]


def test_bundle_rejects_other_features(trained_fraud: TrainedFraud, tmp_path: Path) -> None:
    for name in (fs.MODEL_FILE, fs.META_FILE):
        (tmp_path / name).write_text((trained_fraud.model / name).read_text())
    meta = json.loads((tmp_path / fs.META_FILE).read_text())
    meta["features"] = ["amount"]
    (tmp_path / fs.META_FILE).write_text(json.dumps(meta))
    with pytest.raises(ValueError, match="different features"):
        fs.load_bundle(tmp_path)


def test_streaming_state_handles_late_rows() -> None:
    _, state = fs.repeat_counts_for_group([], [100.0, 120.0], 60)
    counts, state = fs.repeat_counts_for_group(state, [110.0], 60)  # late, inside the window
    assert counts == [2]  # window [50, 110]: 100 and 110; 120 is later
    assert state == [100.0, 110.0, 120.0]
