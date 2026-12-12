"""prepare_ulb and prepare_elliptic on the synthetic fixtures: splits, columns, no labels."""

from __future__ import annotations

from pathlib import Path

import pandas as pd
import pytest

from data.common import (
    GRAPH_FEATURES,
    ULB_FEATURES,
    LabelLeakError,
    assert_no_label_columns,
    forbidden_label_names,
)
from data.prepare_elliptic import graph_features, prepare_elliptic
from data.prepare_ulb import prepare_ulb, split_bounds
from tests.conftest import ELLIPTIC_RAW, ULB_CSV, Prepared

# --- shared guard ---------------------------------------------------------------------------


def test_forbidden_names_come_from_contracts() -> None:
    names = forbidden_label_names()
    assert {"class", "label", "illicit", "is_fraud"} <= names


def test_guard_catches_label_column_any_case() -> None:
    with pytest.raises(LabelLeakError, match="Class"):
        assert_no_label_columns(pd.DataFrame({"event_id": ["a"], "Class": [1]}), "x")


# --- ULB ------------------------------------------------------------------------------------


def test_split_bounds() -> None:
    assert split_bounds(20, 0.7, 0.1) == (14, 16)
    assert split_bounds(284_807, 0.7, 0.1) == (199_364, 227_845)
    assert split_bounds(10, 0.7, 0.1) == (7, 8)


def test_ulb_counts(tmp_path: Path) -> None:
    counts = prepare_ulb(ULB_CSV, tmp_path / "out", tmp_path / "labels")
    assert counts == {"train": 14, "valid": 2, "replay": 4, "rows": 20, "labelled_fraud": 2}


def test_ulb_stream_files_have_no_label_and_exact_columns(prepared: Prepared) -> None:
    for split in ("train", "valid", "replay"):
        df = pd.read_parquet(prepared.out / f"ulb_{split}.parquet")
        assert list(df.columns) == ["event_id", *ULB_FEATURES]
        assert not {c.lower() for c in df.columns} & forbidden_label_names()


def test_ulb_sorted_by_time_and_split_in_order(prepared: Prepared) -> None:
    parts = [
        pd.read_parquet(prepared.out / f"ulb_{s}.parquet") for s in ("train", "valid", "replay")
    ]
    times = pd.concat(parts)["source_time_s"].tolist()
    assert times == sorted(times)
    assert parts[2]["source_time_s"].tolist() == [45.0, 50.0, 55.0, 60.0]
    assert parts[2]["source_time_s"].min() >= parts[1]["source_time_s"].max()


def test_ulb_event_ids_trace_back_to_source_rows(prepared: Prepared) -> None:
    raw = pd.read_csv(ULB_CSV)
    replay = pd.read_parquet(prepared.out / "ulb_replay.parquet")
    for _, row in replay.iterrows():
        src = raw.iloc[int(row["event_id"].split("-")[1])]
        assert src["Time"] == row["source_time_s"]
        assert src["Amount"] == row["amount"]
        assert src["V28"] == row["v28"]


def test_ulb_stable_sort_keeps_ties_in_file_order(prepared: Prepared) -> None:
    train = pd.read_parquet(prepared.out / "ulb_train.parquet")
    tied = train.loc[train["source_time_s"] == 3.0, "event_id"].tolist()
    assert tied == ["ulb-000002", "ulb-000003"]


def test_ulb_labels_side_table(prepared: Prepared) -> None:
    labels = pd.read_parquet(prepared.out.parent / "labels" / "ulb_labels.parquet")
    assert list(labels.columns) == ["event_id", "split", "label"]
    assert sorted(labels.loc[labels["label"] == 1, "event_id"]) == ["ulb-000006", "ulb-000017"]
    assert labels["split"].value_counts().to_dict() == {"train": 14, "replay": 4, "valid": 2}


def test_ulb_missing_column_rejected(tmp_path: Path) -> None:
    bad = tmp_path / "bad.csv"
    pd.read_csv(ULB_CSV).drop(columns=["V7"]).to_csv(bad, index=False)
    with pytest.raises(ValueError, match="V7"):
        prepare_ulb(bad, tmp_path / "out", tmp_path / "labels")


# --- Elliptic -------------------------------------------------------------------------------


def test_elliptic_counts(tmp_path: Path) -> None:
    counts = prepare_elliptic(ELLIPTIC_RAW, tmp_path / "out", tmp_path / "labels")
    assert counts == {
        "transactions": 11,
        "edges": 6,
        "replay": 5,
        "labelled_licit": 4,
        "labelled_unknown": 4,
        "labelled_illicit": 3,
    }


def test_elliptic_features_have_no_label(prepared: Prepared) -> None:
    for name in ("features", "replay", "edges"):
        df = pd.read_parquet(prepared.out / f"elliptic_{name}.parquet")
        assert not {c.lower() for c in df.columns} & forbidden_label_names()
    feats = pd.read_parquet(prepared.out / "elliptic_features.parquet")
    assert feats.shape[1] == 2 + 93 + 72 + len(GRAPH_FEATURES)


def test_elliptic_replay_is_steps_35_to_49_only(prepared: Prepared) -> None:
    replay = pd.read_parquet(prepared.out / "elliptic_replay.parquet")
    assert list(replay.columns) == ["event_id", "time_step"]
    assert replay["event_id"].tolist() == ["3501", "3502", "3503", "3601", "3602"]


def test_elliptic_labels_side_table(prepared: Prepared) -> None:
    labels = pd.read_parquet(prepared.labels / "elliptic_labels.parquet").set_index("event_id")
    assert labels.loc["101", "label"] == "illicit"
    assert labels.loc["102", "label"] == "licit"
    assert labels.loc["103", "label"] == "unknown"
    assert labels.loc["101", "split"] == "train"
    assert labels.loc["3601", "split"] == "replay"


def test_elliptic_graph_features_values(prepared: Prepared) -> None:
    f = pd.read_parquet(prepared.out / "elliptic_features.parquet").set_index("event_id")
    # 101 -> 102 -> 103 and 101 -> 104
    assert f.loc["101", GRAPH_FEATURES].tolist() == [0, 2, 3, 3, 0]
    assert f.loc["102", GRAPH_FEATURES].tolist() == [1, 1, 3, 1, 1]
    assert f.loc["103", GRAPH_FEATURES].tolist() == [1, 0, 2, 0, 2]
    # 3501 -> 3502 <- 3503
    assert f.loc["3502", GRAPH_FEATURES].tolist() == [2, 0, 2, 0, 2]
    assert f.loc["3501", GRAPH_FEATURES].tolist() == [0, 1, 2, 1, 0]
    assert f.loc["3601", GRAPH_FEATURES].tolist() == [0, 0, 0, 0, 0]


def test_graph_features_use_only_edges_revealed_by_the_nodes_step() -> None:
    nodes = pd.DataFrame({"event_id": ["a", "b", "c"], "time_step": [1, 2, 2]})
    edges = pd.DataFrame({"src": ["a", "b"], "dst": ["b", "c"]})
    feats, reveal = graph_features(nodes, edges)
    feats.index = nodes["event_id"]
    # a->b is revealed at step 2, so a (step 1) sees no edges.
    assert feats.loc["a"].tolist() == [0, 0, 0, 0, 0]
    assert feats.loc["b"].tolist() == [1, 1, 2, 1, 1]
    assert reveal.tolist() == [2, 2]


def test_graph_features_reject_unknown_endpoints() -> None:
    nodes = pd.DataFrame({"event_id": ["a"], "time_step": [1]})
    with pytest.raises(ValueError, match="not in the features file"):
        graph_features(nodes, pd.DataFrame({"src": ["a"], "dst": ["zzz"]}))


def test_elliptic_bad_feature_width_rejected(tmp_path: Path) -> None:
    raw = tmp_path / "raw"
    raw.mkdir()
    src = ELLIPTIC_RAW / "elliptic_bitcoin_dataset"
    for name in ("elliptic_txs_classes.csv", "elliptic_txs_edgelist.csv"):
        (raw / name).write_text((src / name).read_text())
    feats = pd.read_csv(src / "elliptic_txs_features.csv", header=None).iloc[:, :-1]
    feats.to_csv(raw / "elliptic_txs_features.csv", header=False, index=False)
    with pytest.raises(ValueError, match="columns"):
        prepare_elliptic(raw, tmp_path / "out", tmp_path / "labels")


def test_elliptic_unexpected_class_rejected(tmp_path: Path) -> None:
    raw = tmp_path / "raw"
    raw.mkdir()
    src = ELLIPTIC_RAW / "elliptic_bitcoin_dataset"
    for name in ("elliptic_txs_features.csv", "elliptic_txs_edgelist.csv"):
        (raw / name).write_text((src / name).read_text())
    (raw / "elliptic_txs_classes.csv").write_text("txId,class\n101,3\n")
    with pytest.raises(ValueError, match="class values"):
        prepare_elliptic(raw, tmp_path / "out", tmp_path / "labels")
