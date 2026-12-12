"""Train the fraud model on the ULB train split and fit everything on validation.

* LightGBM on ``log_amount``, ``hour_of_day`` (dataset clock), ``v1..v28``; class weight
  ``scale_pos_weight`` = legitimate / labelled-fraud rows in train; early stopping on
  validation average precision.
* Isotonic calibration fitted on validation; threshold on validation at 0.1% FPR.
* Rule cuts: ``HIGH_AMOUNT`` = 99.9th percentile of all training amounts (label-free);
  ``REPEAT_AMOUNT`` min count = smallest candidate whose fire rate on validation is within budget.
* Quantiles of legitimate training rows, so drivers can be worded relatively.

Writes ``fraud_model.txt`` and ``fraud_meta.json`` to ``--out`` (default models/artifacts/,
gitignored). Labels are read here (training) and never shipped to the scoring jobs.

Run: uv run python -m models.train_fraud
"""

from __future__ import annotations

import argparse
import hashlib
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

import lightgbm as lgb
import numpy as np
import pandas as pd
from sklearn.isotonic import IsotonicRegression
from sklearn.metrics import average_precision_score

from data.common import LABELS_DIR, MANIFEST_PATH, OUT_DIR, load_constants
from stream.fraud_scoring import (
    DEFAULT_MODEL_DIR,
    MODEL_FEATURES,
    legit_quantiles,
    model_features,
    repeat_counts,
    save_bundle,
)

PARAMS: dict[str, Any] = {
    "objective": "binary",
    "learning_rate": 0.05,
    "num_leaves": 31,
    "min_child_samples": 50,
    "feature_fraction": 0.8,
    "bagging_fraction": 0.8,
    "bagging_freq": 1,
    "lambda_l2": 1.0,
    "metric": "average_precision",
    "seed": 42,
    "deterministic": True,
    "force_col_wise": True,
    "num_threads": 2,
    "verbosity": -1,
}
MAX_ROUNDS = 2000
EARLY_STOP = 100


def load_split(split: str, out_dir: Path, labels_dir: Path) -> pd.DataFrame:
    """Features for one split joined to its labels (training and evaluation only)."""
    df = pd.read_parquet(out_dir / f"ulb_{split}.parquet")
    labels = pd.read_parquet(labels_dir / "ulb_labels.parquet")
    labels = labels.loc[labels["split"] == split, ["event_id", "label"]]
    merged = df.merge(labels, on="event_id", how="left", validate="one_to_one")
    if merged["label"].isna().any():
        raise ValueError(f"ulb_{split} has rows without labels")
    return merged


def threshold_at_fpr(scores: np.ndarray, labels: np.ndarray, target_fpr: float) -> float:
    """Smallest score t (from the observed scores) with FPR(score >= t) <= target_fpr."""
    legit = np.sort(scores[labels == 0])[::-1]
    allowed = int(np.floor(target_fpr * len(legit)))
    if allowed >= len(legit):
        return float(scores.min())
    cut = legit[allowed]  # at most `allowed` legitimate scores are strictly above this
    above = np.unique(scores[scores > cut])
    return float(above[0]) if len(above) else float(np.nextafter(cut, np.inf))


def choose_repeat_min_count(
    counts: pd.Series, candidates: list[int], max_rate: float
) -> tuple[int, dict[str, float]]:
    rates = {str(n): float((counts >= n).mean()) for n in candidates}
    within = [n for n in candidates if rates[str(n)] <= max_rate]
    return (min(within) if within else max(candidates)), rates


def file_sha256(path: Path) -> str | None:
    return hashlib.sha256(path.read_bytes()).hexdigest() if path.exists() else None


def train(
    out_dir: Path = OUT_DIR,
    labels_dir: Path = LABELS_DIR,
    model_dir: Path = DEFAULT_MODEL_DIR,
    params: dict[str, Any] | None = None,
) -> dict[str, Any]:
    cfg = load_constants()["thresholds"]["fraud"]
    train_df = load_split("train", out_dir, labels_dir)
    valid_df = load_split("valid", out_dir, labels_dir)
    y_train = train_df["label"].to_numpy(dtype="int8")
    y_valid = valid_df["label"].to_numpy(dtype="int8")
    if y_train.sum() == 0 or y_valid.sum() == 0:
        raise ValueError("train and validation both need labelled fraud rows")
    X_train, X_valid = model_features(train_df), model_features(valid_df)

    p = dict(PARAMS | (params or {}))
    p["scale_pos_weight"] = float((y_train == 0).sum() / y_train.sum())
    booster = lgb.train(
        p,
        lgb.Dataset(X_train[MODEL_FEATURES], y_train),
        num_boost_round=MAX_ROUNDS,
        valid_sets=[lgb.Dataset(X_valid[MODEL_FEATURES], y_valid)],
        callbacks=[lgb.early_stopping(EARLY_STOP, verbose=False)],
    )

    raw_valid = np.asarray(
        booster.predict(X_valid[MODEL_FEATURES], num_iteration=booster.best_iteration)
    )
    iso = IsotonicRegression(y_min=0.0, y_max=1.0, out_of_bounds="clip").fit(raw_valid, y_valid)
    cal_x = iso.X_thresholds_.tolist()
    cal_y = iso.y_thresholds_.tolist()
    valid_scores = np.interp(raw_valid, cal_x, cal_y)
    threshold = threshold_at_fpr(valid_scores, y_valid, cfg["target_fpr"])

    high_amount = float(np.quantile(train_df["amount"], cfg["high_amount_quantile"]))
    repeat_valid = repeat_counts(
        valid_df["amount"], valid_df["source_time_s"], cfg["repeat_window_s"]
    )
    repeat_min, repeat_rates = choose_repeat_min_count(
        repeat_valid, cfg["repeat_min_count_candidates"], cfg["repeat_max_fire_rate"]
    )

    model_dir.mkdir(parents=True, exist_ok=True)
    # Keep only the best iteration so every later predict() uses it without extra arguments.
    booster = lgb.Booster(model_str=booster.model_to_string(num_iteration=booster.best_iteration))
    meta: dict[str, Any] = {
        "version": 1,
        "features": MODEL_FEATURES,
        "threshold": threshold,
        "target_fpr": cfg["target_fpr"],
        "calibration": {"method": "isotonic", "fitted_on": "valid", "x": cal_x, "y": cal_y},
        "rules": {
            "high_amount": high_amount,
            "high_amount_quantile": cfg["high_amount_quantile"],
            "repeat_window_s": cfg["repeat_window_s"],
            "repeat_min_count": repeat_min,
            "repeat_fire_rate_valid": repeat_rates,
        },
        "legit_quantiles": legit_quantiles(train_df.loc[train_df["label"] == 0]),
        "training": {
            "trained_at": datetime.now(UTC).strftime("%Y-%m-%dT%H:%M:%SZ"),
            "lightgbm_version": lgb.__version__,
            "best_iteration": int(booster.current_iteration()),
            "scale_pos_weight": p["scale_pos_weight"],
            "train_rows": len(train_df),
            "valid_rows": len(valid_df),
            "valid_average_precision": float(average_precision_score(y_valid, valid_scores)),
            "data_manifest_sha256": file_sha256(MANIFEST_PATH),
        },
    }
    save_bundle(booster, meta, model_dir)
    return meta


def main(argv: list[str] | None = None) -> None:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("--data", type=Path, default=OUT_DIR)
    parser.add_argument("--labels", type=Path, default=LABELS_DIR)
    parser.add_argument("--out", type=Path, default=DEFAULT_MODEL_DIR)
    args = parser.parse_args(argv)
    meta = train(args.data, args.labels, args.out)
    t, r = meta["training"], meta["rules"]
    print(
        f"trees={t['best_iteration']} valid_AP={t['valid_average_precision']:.4f} "
        f"threshold={meta['threshold']:.4f} high_amount={r['high_amount']:.2f} "
        f"repeat_min_count={r['repeat_min_count']} -> {args.out}"
    )


if __name__ == "__main__":
    main()
