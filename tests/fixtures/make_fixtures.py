"""Regenerate the tiny synthetic fixtures in this folder: python3 tests/fixtures/make_fixtures.py

They are made up and only mimic the *shape* of the real files (column layout, header style,
class codes). No real rows are committed: raw data never goes into git.
"""

from __future__ import annotations

import csv
from pathlib import Path

HERE = Path(__file__).resolve().parent

# ULB: 20 rows, deliberately out of Time order (with one tie) so sorting is exercised.
ULB_TIMES = [0, 5, 3, 3, 10, 8, 12, 15, 14, 20, 22, 21, 30, 31, 40, 35, 50, 45, 60, 55]
ULB_FRAUD_ROWS = {6, 17}


def write_ulb() -> None:
    header = ["Time", *[f"V{i}" for i in range(1, 29)], "Amount", "Class"]
    path = HERE / "ulb" / "creditcard.csv"
    path.parent.mkdir(exist_ok=True)
    with path.open("w", newline="") as fh:
        w = csv.writer(fh, quoting=csv.QUOTE_NONNUMERIC)
        w.writerow(header)
        for row, t in enumerate(ULB_TIMES):
            vs = [round((row - 10) * 0.1 + i * 0.01, 4) for i in range(1, 29)]
            amount = round(10.0 + row * 7.5, 2)
            w.writerow([float(t), *vs, amount, "1" if row in ULB_FRAUD_ROWS else "0"])


# Elliptic: 11 transactions over steps 1, 2 (train) and 35, 36 (replay); edges within a step.
ELLIPTIC_NODES = {
    101: (1, "1"),
    102: (1, "2"),
    103: (1, "unknown"),
    104: (1, "2"),
    201: (2, "1"),
    202: (2, "unknown"),
    3501: (35, "1"),
    3502: (35, "2"),
    3503: (35, "unknown"),
    3601: (36, "unknown"),
    3602: (36, "2"),
}
ELLIPTIC_EDGES = [(101, 102), (102, 103), (101, 104), (201, 202), (3501, 3502), (3503, 3502)]


def write_elliptic() -> None:
    folder = HERE / "elliptic" / "elliptic_bitcoin_dataset"
    folder.mkdir(parents=True, exist_ok=True)
    with (folder / "elliptic_txs_features.csv").open("w", newline="") as fh:
        w = csv.writer(fh)
        for k, (tx, (step, _)) in enumerate(ELLIPTIC_NODES.items()):
            w.writerow([tx, step, *[round((k + 1) * 0.001 * j, 6) for j in range(1, 166)]])
    with (folder / "elliptic_txs_classes.csv").open("w", newline="") as fh:
        w = csv.writer(fh)
        w.writerow(["txId", "class"])
        for tx, (_, cls) in ELLIPTIC_NODES.items():
            w.writerow([tx, cls])
    with (folder / "elliptic_txs_edgelist.csv").open("w", newline="") as fh:
        w = csv.writer(fh)
        w.writerow(["txId1", "txId2"])
        w.writerows(ELLIPTIC_EDGES)


if __name__ == "__main__":
    write_ulb()
    write_elliptic()
