"""Fraud lane scoring shared by training, evaluation and the Spark job.

Pure pandas/numpy plus LightGBM, so it is unit-tested without Spark or Kafka.

* Features: ``log_amount``, ``hour_of_day`` (dataset clock), ``v1..v28``. No label ever.
* Model bundle (``FRAUD_MODEL_DIR``, default ``models/artifacts``): ``fraud_model.txt``
  (LightGBM) and ``fraud_meta.json`` (isotonic calibration points, thresholds, rule cuts and
  quantiles of legitimate training transactions). No pickles.
* Drivers: LightGBM's built-in TreeSHAP (``pred_contrib=True``), top 3 by absolute size.
* Rules: ``MODEL_HIGH`` (score >= threshold), ``HIGH_AMOUNT`` (amount above the training
  99.9th percentile) and ``REPEAT_AMOUNT`` (the same amount, to the cent, at least N times in a
  60 s event-time window: a card-testing style pattern; ULB has no card ID).
* Evidence: JSON items ``E1..En``. Every number a case note may quote is pre-formatted here.
"""

from __future__ import annotations

import bisect
import json
import math
import os
from collections.abc import Iterable, Sequence
from dataclasses import dataclass
from datetime import UTC, datetime
from functools import cache
from pathlib import Path
from typing import Any

import lightgbm as lgb
import numpy as np
import pandas as pd
import yaml

ROOT = Path(__file__).resolve().parent.parent
FEATURE_NOTES = ROOT / "explain" / "feature_notes.yaml"
DEFAULT_MODEL_DIR = ROOT / "models" / "artifacts"
MODEL_FILE = "fraud_model.txt"
META_FILE = "fraud_meta.json"

PCA = [f"v{i}" for i in range(1, 29)]
MODEL_FEATURES = ["log_amount", "hour_of_day", *PCA]
QUANTILE_FEATURES = ["amount", *PCA]
QUANTILE_POINTS = 1001  # 0.1% resolution
SECONDS_PER_HOUR = 3600


# --- features -------------------------------------------------------------------------------


def model_features(df: pd.DataFrame) -> pd.DataFrame:
    """Model inputs from card-txns fields (``amount``, ``source_time_s``, ``v1..v28``)."""
    out = pd.DataFrame(index=df.index)
    out["log_amount"] = np.log1p(df["amount"].astype("float64").clip(lower=0))
    out["hour_of_day"] = (df["source_time_s"].astype("float64") // SECONDS_PER_HOUR) % 24
    for col in PCA:
        out[col] = df[col].astype("float64")
    return out


def legit_quantiles(df: pd.DataFrame) -> dict[str, list[float]]:
    """Quantiles (0, 0.1%, ..., 100%) of each describable feature over the given rows."""
    probs = np.linspace(0, 1, QUANTILE_POINTS)
    return {c: np.quantile(df[c].astype("float64"), probs).tolist() for c in QUANTILE_FEATURES}


# --- rules ----------------------------------------------------------------------------------


def amount_cents(amount: pd.Series) -> pd.Series:
    return (amount.astype("float64") * 100).round().astype("int64")


def repeat_counts_for_group(
    previous_times: Sequence[float], times: Sequence[float], window_s: float
) -> tuple[list[int], list[float]]:
    """Counts for one amount: for each new time, how many times in ``[t - window_s, t]`` have
    been seen so far, itself included. Late rows (inside the Spark watermark) are handled by
    keeping the state sorted. Returns the counts and the times still inside the window of the
    latest time seen (the state to keep)."""
    kept = sorted(float(x) for x in previous_times)
    counts: list[int] = []
    for t in times:
        t = float(t)
        bisect.insort(kept, t)
        counts.append(bisect.bisect_right(kept, t) - bisect.bisect_left(kept, t - window_s))
    if not kept:
        return counts, []
    return counts, kept[bisect.bisect_left(kept, kept[-1] - window_s) :]


def repeat_counts(amount: pd.Series, time_s: pd.Series, window_s: float) -> pd.Series:
    """Offline REPEAT_AMOUNT counts for a whole frame (same semantics as the streaming state)."""
    frame = pd.DataFrame({"cents": amount_cents(amount), "t": time_s.astype("float64")})
    frame = frame.sort_values("t", kind="mergesort")
    result = pd.Series(0, index=frame.index, dtype="int64")
    for _, group in frame.groupby("cents", sort=False):
        counts, _ = repeat_counts_for_group([], group["t"].tolist(), window_s)
        result.loc[group.index] = counts
    return result.reindex(amount.index)


# --- model bundle ---------------------------------------------------------------------------


@dataclass(frozen=True)
class FraudBundle:
    booster: lgb.Booster
    meta: dict[str, Any]

    @property
    def threshold(self) -> float:
        return float(self.meta["threshold"])

    @property
    def high_amount(self) -> float:
        return float(self.meta["rules"]["high_amount"])

    @property
    def repeat_min_count(self) -> int:
        return int(self.meta["rules"]["repeat_min_count"])

    @property
    def repeat_window_s(self) -> float:
        return float(self.meta["rules"]["repeat_window_s"])

    def raw_score(self, X: pd.DataFrame) -> np.ndarray:
        return np.asarray(self.booster.predict(X[MODEL_FEATURES]), dtype="float64")

    def calibrate(self, raw: np.ndarray) -> np.ndarray:
        cal = self.meta["calibration"]
        return np.asarray(np.interp(raw, cal["x"], cal["y"]), dtype="float64")

    def score(self, X: pd.DataFrame) -> np.ndarray:
        return self.calibrate(self.raw_score(X))

    def contributions(self, X: pd.DataFrame) -> np.ndarray:
        """TreeSHAP contributions in log-odds, one column per model feature (bias dropped)."""
        contrib = np.asarray(self.booster.predict(X[MODEL_FEATURES], pred_contrib=True))
        return contrib[:, : len(MODEL_FEATURES)]


def save_bundle(booster: lgb.Booster, meta: dict[str, Any], model_dir: Path) -> None:
    model_dir.mkdir(parents=True, exist_ok=True)
    booster.save_model(str(model_dir / MODEL_FILE))
    (model_dir / META_FILE).write_text(json.dumps(meta, indent=1, sort_keys=True) + "\n")


def load_bundle(model_dir: Path | str | None = None) -> FraudBundle:
    model_dir = Path(model_dir or os.environ.get("FRAUD_MODEL_DIR") or DEFAULT_MODEL_DIR)
    booster = lgb.Booster(model_file=str(model_dir / MODEL_FILE))
    meta = json.loads((model_dir / META_FILE).read_text())
    if meta.get("features") != MODEL_FEATURES:
        raise ValueError(f"{model_dir / META_FILE} was trained on different features")
    return FraudBundle(booster, meta)


@cache
def cached_bundle(model_dir: str) -> FraudBundle:
    """One bundle per Python worker process (Spark reuses workers across batches)."""
    return load_bundle(model_dir)


@cache
def feature_notes() -> dict[str, Any]:
    notes = yaml.safe_load(FEATURE_NOTES.read_text())
    assert isinstance(notes, dict)
    return notes


# --- wording --------------------------------------------------------------------------------


def fmt_amount(x: float) -> str:
    return f"{x:.2f}"


def fmt_value(x: float) -> str:
    return f"{x:.2f}"


def fmt_score(x: float) -> str:
    return f"{x:.3f}"


def relative_phrase(value: float, quantiles: Sequence[float]) -> str:
    """'higher than P% of' / 'lower than P% of', P a safe lower bound at 0.1% resolution."""
    q = np.asarray(quantiles)
    steps = len(q) - 1
    # k quantile points strictly below the value means it exceeds quantile (k-1)/steps, so at
    # least (k-1)/steps of the data lies below it; the same reasoning from the top for "above".
    k_below = int(np.searchsorted(q, value, side="left"))
    k_above = len(q) - int(np.searchsorted(q, value, side="right"))
    below = max(k_below - 1, 0) / steps * 100
    above = max(k_above - 1, 0) / steps * 100
    words = feature_notes()["relative"]
    if below >= above:
        return str(words["higher"].format(pct=_pct(below)))
    return str(words["lower"].format(pct=_pct(above)))


def _pct(p: float) -> str:
    p = min(max(p, 0.0), 99.9)
    return f"{math.floor(p * 10) / 10:.1f}"


def driver_text(feature: str, row: pd.Series, quantiles: dict[str, list[float]]) -> str:
    notes = feature_notes()["features"]
    if feature == "log_amount":
        n = notes["log_amount"]
        rel = relative_phrase(float(row["amount"]), quantiles["amount"])
        return str(n["template"].format(value=fmt_amount(row["amount"]), relative=rel))
    if feature == "hour_of_day":
        return str(notes["hour_of_day"]["template"].format(value=int(row["hour_of_day"])))
    n_str = feature[1:]
    rel = relative_phrase(float(row[feature]), quantiles[feature])
    return str(
        notes["pca"]["template"].format(n=n_str, value=fmt_value(row[feature]), relative=rel)
    )


def driver_label(feature: str) -> str:
    notes = feature_notes()["features"]
    if feature in ("log_amount", "hour_of_day"):
        return str(notes[feature]["label"])
    return str(notes["pca"]["label"].format(n=feature[1:]))


def driver_value(feature: str, row: pd.Series) -> float:
    if feature == "log_amount":
        return round(float(row["amount"]), 2)
    if feature == "hour_of_day":
        return float(int(row["hour_of_day"]))
    return round(float(row[feature]), 2)


# --- alerts ---------------------------------------------------------------------------------


def iso(ts: Any) -> str:
    """ISO 8601 UTC with milliseconds and a Z suffix."""
    stamp = pd.Timestamp(ts)
    stamp = stamp.tz_localize("UTC") if stamp.tzinfo is None else stamp.tz_convert("UTC")
    return str(stamp.strftime("%Y-%m-%dT%H:%M:%S.%f"))[:-3] + "Z"


def fired_rules(
    bundle: FraudBundle, score: np.ndarray, amount: pd.Series, repeat: pd.Series
) -> list[list[str]]:
    model = score >= bundle.threshold
    high = amount.to_numpy(dtype="float64") > bundle.high_amount
    rep = repeat.to_numpy(dtype="int64") >= bundle.repeat_min_count
    out = []
    for m, h, r in zip(model, high, rep, strict=True):
        rules = []
        if m:
            rules.append("MODEL_HIGH")
        if h:
            rules.append("HIGH_AMOUNT")
        if r:
            rules.append("REPEAT_AMOUNT")
        out.append(rules)
    return out


def build_alert(
    bundle: FraudBundle,
    row: pd.Series,
    score: float,
    contrib: np.ndarray,
    rules: list[str],
    scored_at: datetime,
) -> dict[str, Any]:
    notes = feature_notes()
    quantiles = bundle.meta["legit_quantiles"]
    items: list[dict[str, Any]] = []

    def add(kind: str, text: str, data: dict[str, Any]) -> str:
        eid = f"E{len(items) + 1}"
        items.append({"id": eid, "kind": kind, "text": text, "data": data})
        return eid

    s, thr = fmt_score(score), fmt_score(bundle.threshold)
    add("score", f"Model score {s} against a threshold of {thr}", {"score": s, "threshold": thr})
    for rule in rules:
        tpl = notes["rules"][rule]
        if rule == "MODEL_HIGH":
            text = tpl.format(score=s, threshold=thr)
        elif rule == "HIGH_AMOUNT":
            text = tpl.format(amount=fmt_amount(row["amount"]), cut=fmt_amount(bundle.high_amount))
        else:
            text = tpl.format(
                amount=fmt_amount(row["amount"]),
                count=int(row["repeat_count"]),
                window=int(bundle.repeat_window_s),
                min_count=bundle.repeat_min_count,
            )
        add("rule", text, {"rule": rule})

    drivers = []
    for idx in np.argsort(-np.abs(contrib), kind="stable")[:3]:
        feature = MODEL_FEATURES[idx]
        c = float(contrib[idx])
        direction = "raises" if c >= 0 else "lowers"
        text = f"{driver_text(feature, row, quantiles)}; {notes['direction'][direction]}"
        eid = add("driver", text, {"feature": feature, "direction": direction})
        drivers.append(
            {
                "feature": feature,
                "display_name": driver_label(feature),
                "value": driver_value(feature, row),
                "contribution": round(c, 4),
                "direction": direction,
                "evidence_id": eid,
                "text": text,
            }
        )

    add("field", f"Amount {fmt_amount(row['amount'])}", {"field": "amount"})
    add(
        "field",
        f"Dataset time {int(row['source_time_s'])} seconds after the first transaction "
        "in the dataset",
        {"field": "source_time_s"},
    )
    add("context", str(notes["dataset"]), {})

    evidence = {
        "version": 1,
        "case_id": str(row["event_id"]),
        "lane": "fraud",
        "dataset": "ulb-ccfraud",
        "items": items,
    }
    return {
        "event_id": str(row["event_id"]),
        "lane": "fraud",
        "score": round(float(score), 6),
        "threshold": round(bundle.threshold, 6),
        "rules": rules,
        "drivers": drivers,
        "evidence": evidence,
        "produced_at": iso(row["produced_at"]),
        "scored_at": iso(scored_at),
    }


def score_alerts(
    bundle: FraudBundle, pdf: pd.DataFrame, scored_at: datetime | None = None
) -> list[dict[str, Any]]:
    """Alerts for the rows of ``pdf`` where any rule fires.

    ``pdf`` holds card-txns fields plus ``produced_at`` and ``repeat_count``.
    """
    if pdf.empty:
        return []
    scored_at = scored_at or datetime.now(UTC)
    X = model_features(pdf)
    scores = bundle.score(X)
    rules = fired_rules(bundle, scores, pdf["amount"], pdf["repeat_count"])
    hits = [i for i, r in enumerate(rules) if r]
    if not hits:
        return []
    contrib = bundle.contributions(X.iloc[hits])
    rows = pdf.iloc[hits].assign(hour_of_day=X["hour_of_day"].iloc[hits].to_numpy())
    return [
        build_alert(bundle, rows.iloc[k], float(scores[i]), contrib[k], rules[i], scored_at)
        for k, i in enumerate(hits)
    ]


def alerts_to_kafka_rows(alerts: Iterable[dict[str, Any]]) -> pd.DataFrame:
    rows = [(a["event_id"], json.dumps(a, separators=(",", ":"))) for a in alerts]
    return pd.DataFrame(rows, columns=["key", "value"])
