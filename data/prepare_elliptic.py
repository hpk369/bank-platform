"""Prepare the Elliptic Bitcoin dataset into feature/stream files and a label side table.

Input (Kaggle ellipticco/elliptic-data-set, found anywhere under data/raw/elliptic/):
  elliptic_txs_features.csv  no header: txId, time step, 93 local + 72 aggregated features
  elliptic_txs_classes.csv   txId, class ("1" illicit, "2" licit, "unknown")
  elliptic_txs_edgelist.csv  txId1, txId2 (funds flow txId1 -> txId2)

Output:
  data/out/elliptic_features.parquet  event_id, time_step, local_*, agg_*, graph features (no label)
  data/out/elliptic_replay.parquet    event_id, time_step for steps 35-49 (the chain-txns stream)
  data/out/elliptic_edges.parquet     src, dst, time_step (step at which the edge is revealed)
  labels/elliptic_labels.parquet      event_id, time_step, split, label (illicit/licit/unknown)

Graph features are label-free and computed in time order: an edge is revealed at the later
step of its two endpoints, and a transaction's features use only edges revealed up to its own
step. In Elliptic every edge joins two transactions of the same step, so label-based
neighbourhood features would need same-step test labels; they are deliberately not built
(BUILD-PLAN section 9).

Run: uv run python -m data.prepare_elliptic [--raw DIR] [--out DIR] [--labels DIR]
"""

from __future__ import annotations

import argparse
from collections import defaultdict
from pathlib import Path

import numpy as np
import pandas as pd

from data.common import (
    ELLIPTIC_AGG,
    ELLIPTIC_LOCAL,
    GRAPH_FEATURES,
    LABELS_DIR,
    OUT_DIR,
    RAW_DIR,
    assert_no_label_columns,
    load_constants,
    write_parquet,
)

FILES = {
    "features": "elliptic_txs_features.csv",
    "classes": "elliptic_txs_classes.csv",
    "edges": "elliptic_txs_edgelist.csv",
}
CLASS_NAMES = {"1": "illicit", "2": "licit", "unknown": "unknown"}


def find_file(raw_dir: Path, name: str) -> Path:
    matches = sorted(raw_dir.rglob(name))
    if len(matches) != 1:
        raise FileNotFoundError(
            f"expected exactly one {name} under {raw_dir}, found {len(matches)}"
        )
    return matches[0]


def read_features(path: Path) -> pd.DataFrame:
    df = pd.read_csv(path, header=None)
    expected = 2 + len(ELLIPTIC_LOCAL) + len(ELLIPTIC_AGG)
    if df.shape[1] != expected:
        raise ValueError(f"{path} has {df.shape[1]} columns, expected {expected}")
    df.columns = ["event_id", "time_step", *ELLIPTIC_LOCAL, *ELLIPTIC_AGG]
    df["event_id"] = df["event_id"].astype("int64").astype(str)
    df["time_step"] = df["time_step"].astype("int16")
    if df["event_id"].duplicated().any():
        raise ValueError(f"{path} has duplicate txIds")
    return df


def read_classes(path: Path) -> pd.DataFrame:
    df = pd.read_csv(path, dtype=str)
    df.columns = ["event_id", "class"]
    unknown = set(df["class"]) - set(CLASS_NAMES)
    if unknown:
        raise ValueError(f"{path} has unexpected class values {sorted(unknown)}")
    return pd.DataFrame({"event_id": df["event_id"], "label": df["class"].map(CLASS_NAMES)})


def read_edges(path: Path) -> pd.DataFrame:
    df = pd.read_csv(path, dtype=str)
    df.columns = ["src", "dst"]
    return df


def graph_features(nodes: pd.DataFrame, edges: pd.DataFrame) -> tuple[pd.DataFrame, pd.Series]:
    """Label-free graph features per node, using only edges revealed up to the node's step.

    ``nodes`` has event_id and time_step; ``edges`` has src and dst. Returns the features
    (indexed like ``nodes``) and each edge's reveal step (the later step of its endpoints).
    """
    step_of = dict(zip(nodes["event_id"], nodes["time_step"].astype(int), strict=True))
    unknown = (set(edges["src"]) | set(edges["dst"])) - step_of.keys()
    if unknown:
        raise ValueError(f"{len(unknown)} edge endpoints are not in the features file")

    reveal = pd.Series(
        np.maximum(edges["src"].map(step_of), edges["dst"].map(step_of)).astype("int16"),
        index=edges.index,
        name="time_step",
    )
    edges_by_step: dict[int, list[tuple[str, str]]] = defaultdict(list)
    for src, dst, step in zip(edges["src"], edges["dst"], reveal, strict=True):
        edges_by_step[int(step)].append((src, dst))
    nodes_by_step: dict[int, list[str]] = defaultdict(list)
    for node, step in step_of.items():
        nodes_by_step[step].append(node)

    out_adj: dict[str, set[str]] = defaultdict(set)
    in_adj: dict[str, set[str]] = defaultdict(set)
    rows: dict[str, tuple[int, int, int, int, int]] = {}
    for step in sorted(nodes_by_step):
        for src, dst in edges_by_step.get(step, []):
            out_adj[src].add(dst)
            in_adj[dst].add(src)
        for node in nodes_by_step[step]:
            outs, ins = out_adj.get(node, set()), in_adj.get(node, set())
            out2 = set(outs).union(*(out_adj.get(n, set()) for n in outs)) - {node}
            in2 = set(ins).union(*(in_adj.get(n, set()) for n in ins)) - {node}
            near = outs | ins
            both2 = set(near).union(
                *(out_adj.get(n, set()) | in_adj.get(n, set()) for n in near)
            ) - {node}
            rows[node] = (len(ins), len(outs), len(both2), len(out2), len(in2))

    feats = pd.DataFrame(
        [rows[n] for n in nodes["event_id"]], columns=GRAPH_FEATURES, index=nodes.index
    ).astype("int32")
    return feats, reveal


def prepare_elliptic(raw_dir: Path, out_dir: Path, labels_dir: Path) -> dict[str, int]:
    features = read_features(find_file(raw_dir, FILES["features"]))
    classes = read_classes(find_file(raw_dir, FILES["classes"]))
    edges = read_edges(find_file(raw_dir, FILES["edges"]))

    graph, reveal = graph_features(features[["event_id", "time_step"]], edges)
    features = pd.concat([features, graph], axis=1)
    assert_no_label_columns(features, "elliptic_features")
    write_parquet(features, out_dir / "elliptic_features.parquet")

    edges_out = edges.assign(time_step=reveal)
    write_parquet(edges_out, out_dir / "elliptic_edges.parquet")

    cfg = load_constants()["splits"]["elliptic"]
    lo, hi = cfg["replay_steps"]
    replay = features.loc[features["time_step"].between(lo, hi), ["event_id", "time_step"]]
    replay = replay.sort_values(["time_step", "event_id"], kind="mergesort")
    assert_no_label_columns(replay, "elliptic_replay")
    write_parquet(replay.reset_index(drop=True), out_dir / "elliptic_replay.parquet")

    train_lo, train_hi = cfg["train_steps"]
    labels = features[["event_id", "time_step"]].merge(classes, on="event_id", how="left")
    if labels["label"].isna().any():
        raise ValueError("some transactions have no row in the classes file")
    labels["split"] = np.where(
        labels["time_step"].between(train_lo, train_hi),
        "train",
        np.where(labels["time_step"].between(lo, hi), "replay", "none"),
    )
    write_parquet(
        labels[["event_id", "time_step", "split", "label"]], labels_dir / "elliptic_labels.parquet"
    )

    counts = {"transactions": len(features), "edges": len(edges), "replay": len(replay)}
    counts |= {f"labelled_{k}": int(v) for k, v in labels["label"].value_counts().items()}
    return counts


def main(argv: list[str] | None = None) -> None:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("--raw", type=Path, default=RAW_DIR / "elliptic")
    parser.add_argument("--out", type=Path, default=OUT_DIR)
    parser.add_argument("--labels", type=Path, default=LABELS_DIR)
    args = parser.parse_args(argv)
    counts = prepare_elliptic(args.raw, args.out, args.labels)
    print(" ".join(f"{k}={v}" for k, v in counts.items()))


if __name__ == "__main__":
    main()
