"""Check prepared data against the published dataset facts and the no-labels rule.

Prints one PASS or FAIL line per check and exits 1 if any check fails.

Run: uv run python -m data.checks [--out DIR] [--labels DIR] [--only ulb|elliptic]
"""

from __future__ import annotations

import argparse
import sys
from dataclasses import dataclass
from pathlib import Path
from typing import Any

import pandas as pd

from data.common import (
    ELLIPTIC_AGG,
    ELLIPTIC_LOCAL,
    GRAPH_FEATURES,
    LABELS_DIR,
    OUT_DIR,
    ULB_FEATURES,
    label_columns,
    load_constants,
)
from data.prepare_ulb import split_bounds


@dataclass(frozen=True)
class Expected:
    """Published figures (BUILD-PLAN section 6). Tests pass their own for the fixtures."""

    ulb_rows: int = 284_807
    ulb_fraud: int = 492
    elliptic_txns: int = 203_769
    elliptic_edges: int = 234_355
    elliptic_steps: int = 49
    elliptic_illicit: int = 4_545
    elliptic_licit: int = 42_019
    elliptic_unknown: int = 157_205


PUBLISHED = Expected()


@dataclass(frozen=True)
class Result:
    name: str
    ok: bool
    detail: str

    def line(self) -> str:
        return f"{'PASS' if self.ok else 'FAIL'}  {self.name}: {self.detail}"


def _eq(name: str, actual: Any, expected: Any) -> Result:
    return Result(name, actual == expected, f"{actual} (expected {expected})")


def _cols(name: str, actual: list[str], expected: list[str]) -> Result:
    if actual == expected:
        return Result(name, True, f"{len(actual)} columns as expected")
    missing = [c for c in expected if c not in actual]
    extra = [c for c in actual if c not in expected]
    detail = f"missing {missing}, unexpected {extra}" if missing or extra else "wrong order"
    return Result(name, False, detail)


def _no_labels(name: str, df: pd.DataFrame) -> Result:
    found = label_columns(df.columns)
    return Result(f"{name} has no label columns", not found, f"found {found}" if found else "none")


def _read(path: Path) -> pd.DataFrame | Result:
    if not path.exists():
        return Result(f"{path.name} exists", False, "missing; run the prepare script")
    return pd.read_parquet(path)


def check_ulb(out_dir: Path, labels_dir: Path, exp: Expected) -> list[Result]:
    parts: dict[str, pd.DataFrame] = {}
    results: list[Result] = []
    for split in ("train", "valid", "replay"):
        df = _read(out_dir / f"ulb_{split}.parquet")
        if isinstance(df, Result):
            return [df]
        parts[split] = df
    labels = _read(labels_dir / "ulb_labels.parquet")
    if isinstance(labels, Result):
        return [labels]

    total = sum(len(df) for df in parts.values())
    results.append(_eq("ULB rows", total, exp.ulb_rows))
    results.append(_eq("ULB labelled fraud", int(labels["label"].sum()), exp.ulb_fraud))
    cfg = load_constants()["splits"]["ulb"]
    train_end, valid_end = split_bounds(total, cfg["train_frac"], cfg["valid_frac"])
    sizes = {k: len(v) for k, v in parts.items()}
    expected_sizes = {
        "train": train_end,
        "valid": valid_end - train_end,
        "replay": total - valid_end,
    }
    results.append(_eq("ULB split sizes 70/10/20", sizes, expected_sizes))
    for split, df in parts.items():
        results.append(_cols(f"ulb_{split} columns", list(df.columns), ["event_id", *ULB_FEATURES]))
        results.append(_no_labels(f"ulb_{split}", df))
    ordered = (
        parts["train"]["source_time_s"].max() <= parts["valid"]["source_time_s"].min()
        and parts["valid"]["source_time_s"].max() <= parts["replay"]["source_time_s"].min()
    )
    results.append(Result("ULB splits in time order", bool(ordered), "train <= valid <= replay"))
    ids = pd.concat([df["event_id"] for df in parts.values()])
    results.append(Result("ULB event_id unique", ids.is_unique, f"{ids.nunique()} ids"))
    results.append(
        Result(
            "ULB labels cover every event once",
            set(ids) == set(labels["event_id"]) and labels["event_id"].is_unique,
            f"{len(labels)} label rows",
        )
    )
    return results


def check_elliptic(out_dir: Path, labels_dir: Path, exp: Expected) -> list[Result]:
    frames = {}
    for name in ("features", "replay", "edges"):
        df = _read(out_dir / f"elliptic_{name}.parquet")
        if isinstance(df, Result):
            return [df]
        frames[name] = df
    labels = _read(labels_dir / "elliptic_labels.parquet")
    if isinstance(labels, Result):
        return [labels]
    feats, replay, edges = frames["features"], frames["replay"], frames["edges"]

    results = [
        _eq("Elliptic transactions", len(feats), exp.elliptic_txns),
        _eq("Elliptic edges", len(edges), exp.elliptic_edges),
        _eq("Elliptic time steps", int(feats["time_step"].nunique()), exp.elliptic_steps),
    ]
    counts = labels["label"].value_counts()
    for label, expected in (
        ("illicit", exp.elliptic_illicit),
        ("licit", exp.elliptic_licit),
        ("unknown", exp.elliptic_unknown),
    ):
        results.append(_eq(f"Elliptic labelled {label}", int(counts.get(label, 0)), expected))

    cols = ["event_id", "time_step", *ELLIPTIC_LOCAL, *ELLIPTIC_AGG, *GRAPH_FEATURES]
    results.append(_cols("elliptic_features columns", list(feats.columns), cols))
    results.append(
        _cols("elliptic_replay columns", list(replay.columns), ["event_id", "time_step"])
    )
    for name, df in frames.items():
        results.append(_no_labels(f"elliptic_{name}", df))

    lo, hi = load_constants()["splits"]["elliptic"]["replay_steps"]
    in_range = bool(replay["time_step"].between(lo, hi).all())
    results.append(Result(f"elliptic_replay only steps {lo}-{hi}", in_range, f"{len(replay)} rows"))
    expected_replay = int(feats["time_step"].between(lo, hi).sum())
    results.append(
        _eq("elliptic_replay covers every replay-step txn", len(replay), expected_replay)
    )
    results.append(
        Result(
            "Elliptic event_id unique",
            feats["event_id"].is_unique,
            f"{feats['event_id'].nunique()} ids",
        )
    )
    known = set(feats["event_id"])
    dangling = int((~edges["src"].isin(known) | ~edges["dst"].isin(known)).sum())
    results.append(_eq("Elliptic edges with unknown endpoints", dangling, 0))
    step = feats.set_index("event_id")["time_step"]
    cross = int((edges["src"].map(step) != edges["dst"].map(step)).sum())
    results.append(_eq("Elliptic edges across time steps", cross, 0))
    results.append(
        Result(
            "Elliptic labels cover every txn once",
            set(labels["event_id"]) == known and labels["event_id"].is_unique,
            f"{len(labels)} label rows",
        )
    )
    return results


def run_checks(
    out_dir: Path = OUT_DIR,
    labels_dir: Path = LABELS_DIR,
    expected: Expected = PUBLISHED,
    lanes: tuple[str, ...] = ("ulb", "elliptic"),
) -> list[Result]:
    results: list[Result] = []
    if "ulb" in lanes:
        results += check_ulb(out_dir, labels_dir, expected)
    if "elliptic" in lanes:
        results += check_elliptic(out_dir, labels_dir, expected)
    return results


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("--out", type=Path, default=OUT_DIR)
    parser.add_argument("--labels", type=Path, default=LABELS_DIR)
    parser.add_argument("--only", choices=["ulb", "elliptic"])
    args = parser.parse_args(argv)
    lanes = (args.only,) if args.only else ("ulb", "elliptic")
    results = run_checks(args.out, args.labels, PUBLISHED, lanes)
    for r in results:
        print(r.line())
    failed = sum(not r.ok for r in results)
    print(f"{len(results) - failed} passed, {failed} failed")
    return 1 if failed else 0


if __name__ == "__main__":
    sys.exit(main())
