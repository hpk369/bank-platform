"""Prepare the ULB credit-card fraud dataset into stream files and a label side table.

Input:  data/raw/ulb/creditcard.csv (Kaggle mlg-ulb/creditcardfraud).
Output: data/out/ulb_{train,valid,replay}.parquet  event_id, source_time_s, amount, v1..v28
        labels/ulb_labels.parquet                  event_id, split, label (1 = labelled fraud)

Rows are sorted by Time (stable, so ties keep file order); the first 70% are train, the next
10% validation, the last 20% replay/test. Only the replay file is streamed. ``event_id`` is
``ulb-<row number in the original CSV>``, so every row can be traced back to the source.

Run: uv run python -m data.prepare_ulb [--raw PATH] [--out DIR] [--labels DIR]
"""

from __future__ import annotations

import argparse
from decimal import Decimal
from pathlib import Path

import numpy as np
import pandas as pd

from data.common import (
    LABELS_DIR,
    OUT_DIR,
    RAW_DIR,
    ULB_FEATURES,
    assert_no_label_columns,
    load_constants,
    write_parquet,
)

SOURCE_COLUMNS = ["Time", *[f"V{i}" for i in range(1, 29)], "Amount", "Class"]
SPLITS = ("train", "valid", "replay")


def split_bounds(n: int, train_frac: float, valid_frac: float) -> tuple[int, int]:
    """Row index where validation starts and where replay starts.

    Uses exact decimals: in binary floats 20 * (0.7 + 0.1) is 15.999..., which would shift a row.
    """
    train, valid = Decimal(str(train_frac)), Decimal(str(valid_frac))
    return int(n * train), int(n * (train + valid))


def prepare_ulb(raw_csv: Path, out_dir: Path, labels_dir: Path) -> dict[str, int]:
    raw = pd.read_csv(raw_csv)
    missing = [c for c in SOURCE_COLUMNS if c not in raw.columns]
    if missing:
        raise ValueError(f"{raw_csv} is missing columns {missing}")

    raw = raw[SOURCE_COLUMNS].copy()
    raw.insert(0, "event_id", [f"ulb-{i:06d}" for i in range(len(raw))])
    df = raw.sort_values("Time", kind="mergesort").reset_index(drop=True)

    cfg = load_constants()["splits"]["ulb"]
    train_end, valid_end = split_bounds(len(df), cfg["train_frac"], cfg["valid_frac"])
    position = np.arange(len(df))
    df["split"] = np.where(
        position < train_end, "train", np.where(position < valid_end, "valid", "replay")
    )

    features = df.rename(
        columns={"Time": "source_time_s", "Amount": "amount"}
        | {f"V{i}": f"v{i}" for i in range(1, 29)}
    )
    counts: dict[str, int] = {}
    for split in SPLITS:
        part = features.loc[features["split"] == split, ["event_id", *ULB_FEATURES]]
        assert_no_label_columns(part, f"ulb_{split}")
        write_parquet(part.reset_index(drop=True), out_dir / f"ulb_{split}.parquet")
        counts[split] = len(part)

    labels = pd.DataFrame(
        {
            "event_id": df["event_id"],
            "split": df["split"],
            "label": df["Class"].astype("int8"),
        }
    )
    write_parquet(labels, labels_dir / "ulb_labels.parquet")
    counts["rows"] = len(df)
    counts["labelled_fraud"] = int(labels["label"].sum())
    return counts


def main(argv: list[str] | None = None) -> None:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("--raw", type=Path, default=RAW_DIR / "ulb" / "creditcard.csv")
    parser.add_argument("--out", type=Path, default=OUT_DIR)
    parser.add_argument("--labels", type=Path, default=LABELS_DIR)
    args = parser.parse_args(argv)
    counts = prepare_ulb(args.raw, args.out, args.labels)
    print(" ".join(f"{k}={v}" for k, v in counts.items()))


if __name__ == "__main__":
    main()
