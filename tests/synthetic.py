"""Synthetic ULB-shaped data for model tests, generated at test time (never committed).

Fraud rows get a shifted V14/V4 and larger amounts so a model has something to learn; a few
legitimate rows repeat the same amount within seconds to exercise REPEAT_AMOUNT.
"""

from __future__ import annotations

from pathlib import Path

import numpy as np
import pandas as pd


def make_ulb_csv(path: Path, n: int = 6000, fraud_rate: float = 0.02, seed: int = 7) -> Path:
    rng = np.random.default_rng(seed)
    time = np.sort(rng.uniform(0, 172_800, n)).round()
    label = (rng.random(n) < fraud_rate).astype(int)
    v = rng.normal(0, 1, (n, 28))
    v[label == 1, 13] -= 4.0  # V14
    v[label == 1, 3] += 2.5  # V4
    amount = np.round(rng.lognormal(3.0, 1.2, n), 2)
    amount[label == 1] = np.round(amount[label == 1] * 3 + 50, 2)
    # card-testing style burst: the same small amount 6 times in 30 s, late in the data
    burst = np.arange(n - 400, n - 394)
    amount[burst] = 1.00
    time[burst] = time[n - 400] + np.arange(6) * 5
    df = pd.DataFrame(v, columns=[f"V{i}" for i in range(1, 29)])
    df.insert(0, "Time", time)
    df["Amount"] = amount
    df["Class"] = label
    df = df.sort_values("Time", kind="mergesort")
    path.parent.mkdir(parents=True, exist_ok=True)
    df.to_csv(path, index=False)
    return path
