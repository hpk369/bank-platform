"""Paths, constants and the no-labels guard shared by the data scripts."""

from __future__ import annotations

from collections.abc import Iterable
from pathlib import Path
from typing import Any

import pandas as pd
import yaml

ROOT = Path(__file__).resolve().parent.parent
CONFIG = ROOT / "config"
RAW_DIR = ROOT / "data" / "raw"
OUT_DIR = ROOT / "data" / "out"
LABELS_DIR = ROOT / "labels"
MANIFEST_PATH = ROOT / "data" / "manifest.json"

ULB_FEATURES = ["source_time_s", "amount", *[f"v{i}" for i in range(1, 29)]]
"""Columns of every ULB stream/training file after event_id (the card-txns payload fields)."""

ELLIPTIC_LOCAL = [f"local_{i}" for i in range(1, 94)]
ELLIPTIC_AGG = [f"agg_{i}" for i in range(1, 73)]
GRAPH_FEATURES = ["in_degree", "out_degree", "reach_2hop", "out_reach_2hop", "in_reach_2hop"]


class LabelLeakError(AssertionError):
    """A stream or feature file carries a label column."""


def load_constants() -> dict[str, Any]:
    data = yaml.safe_load((CONFIG / "constants.yaml").read_text())
    assert isinstance(data, dict)
    return data


def forbidden_label_names() -> frozenset[str]:
    """Union of `forbidden_fields` across all topic contracts, lower-cased."""
    names: set[str] = set()
    for path in sorted((CONFIG / "contracts").glob("*.yaml")):
        contract = yaml.safe_load(path.read_text())
        names |= {str(n).lower() for n in contract.get("forbidden_fields", [])}
    return frozenset(names)


def label_columns(columns: Iterable[str]) -> list[str]:
    forbidden = forbidden_label_names()
    return [c for c in columns if str(c).lower() in forbidden]


def assert_no_label_columns(df: pd.DataFrame, what: str) -> None:
    found = label_columns(df.columns)
    if found:
        raise LabelLeakError(f"{what} has label columns {found}; labels belong in labels/ only")


def write_parquet(df: pd.DataFrame, path: Path) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    df.to_parquet(path, index=False)
