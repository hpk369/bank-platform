"""stream.replayer with a fake clock and producer: pacing, rate cap, loops, heartbeats, contract."""

from __future__ import annotations

import json
from datetime import datetime
from pathlib import Path
from typing import Any

import pandas as pd
import pytest
import yaml

from data.common import ULB_FEATURES, LabelLeakError, forbidden_label_names
from stream.replayer import CARD_FIELDS, ReplayConfig, Replayer, load_replay

ROOT = Path(__file__).resolve().parent.parent
START = 1_800_000_000.0


class FakeClock:
    def __init__(self, start: float = START) -> None:
        self.t = start

    def now(self) -> float:
        return self.t

    def sleep(self, seconds: float) -> None:
        assert seconds >= 0
        self.t += seconds


class FakeProducer:
    def __init__(self, clock: FakeClock) -> None:
        self.clock = clock
        self.sent: list[tuple[float, str, dict[str, Any], str]] = []
        self.flushed = False

    def produce(self, topic: str, value: bytes, key: bytes) -> None:
        self.sent.append((self.clock.now(), topic, json.loads(value), key.decode()))

    def poll(self, timeout: float) -> int:
        return 0

    def flush(self, timeout: float) -> int:
        self.flushed = True
        return 0

    def cards(self) -> list[tuple[float, dict[str, Any]]]:
        return [(t, m) for t, topic, m, _ in self.sent if topic == "card-txns"]

    def heartbeats(self) -> list[dict[str, Any]]:
        return [m for _, topic, m, _ in self.sent if topic == "ops-heartbeat"]


def frame(times: list[float]) -> pd.DataFrame:
    df = pd.DataFrame({"event_id": [f"ulb-{i:06d}" for i in range(len(times))]})
    df["source_time_s"] = times
    df["amount"] = 9.99
    for i in range(1, 29):
        df[f"v{i}"] = 0.1 * i
    return df


def run(times: list[float], **cfg: Any) -> FakeProducer:
    clock = FakeClock()
    producer = FakeProducer(clock)
    Replayer(frame(times), producer, ReplayConfig(**({"loop": False} | cfg)), clock).run()
    return producer


def epoch(iso: str) -> float:
    return datetime.fromisoformat(iso.replace("Z", "+00:00")).timestamp()


def test_paces_by_event_time_divided_by_speed() -> None:
    p = run([100.0, 110.0, 130.0], speed=10.0)
    assert [round(t - START, 3) for t, _ in p.cards()] == [0.0, 1.0, 3.0]


def test_event_time_keeps_dataset_seconds_at_any_speed() -> None:
    p = run([100.0, 110.0, 130.0], speed=10.0)
    times = [epoch(m["event_time"]) for _, m in p.cards()]
    assert [round(t - times[0], 3) for t in times] == [0.0, 10.0, 30.0]


def test_rate_cap() -> None:
    p = run([0.0] * 5, max_msgs_per_s=2.0)
    assert [round(t - START, 3) for t, _ in p.cards()] == [0.0, 0.5, 1.0, 1.5, 2.0]


def test_heartbeats_while_idle() -> None:
    p = run([0.0, 100.0], heartbeat_interval_s=10.0)
    hbs = p.heartbeats()
    assert len(hbs) >= 11  # start, every 10 s of the 100 s gap, and a final one
    assert hbs[-1]["position"] == 2 and hbs[-1]["sent_total"] == 2
    contract = yaml.safe_load((ROOT / "config" / "contracts" / "ops-heartbeat.yaml").read_text())
    assert list(hbs[-1]) == [f["name"] for f in contract["fields"]]
    assert {k for _, topic, _, k in p.sent if topic == "ops-heartbeat"} == {"replayer-fraud"}


def test_loops_with_new_run_id_and_forward_event_time() -> None:
    p = run([0.0, 50.0, 100.0], loop=True, limit=7, speed=100.0)
    cards = [m for _, m in p.cards()]
    assert len(cards) == 7
    runs = [m["replay_run_id"] for m in cards]
    assert len(set(runs)) == 3 and runs[:3] == [runs[0]] * 3
    times = [epoch(m["event_time"]) for m in cards]
    assert times == sorted(times)
    assert times[3] >= times[2] + 1.0  # next run starts after the previous run's last event
    assert p.flushed


def test_message_matches_contract_and_has_no_labels() -> None:
    p = run([0.0, 1.0])
    contract = yaml.safe_load((ROOT / "config" / "contracts" / "card-txns.yaml").read_text())
    expected = []
    for f in contract["fields"]:
        expected += [f"v{i}" for i in range(1, 29)] if f["name"] == "v1..v28" else [f["name"]]
    for _, m in p.cards():
        assert list(m) == expected == CARD_FIELDS
        assert m["dataset"] == "ulb-ccfraud"
        assert not {k.lower() for k in m} & forbidden_label_names()
    keys = [k for _, topic, _, k in p.sent if topic == "card-txns"]
    assert keys == ["ulb-000000", "ulb-000001"]


def test_extra_columns_are_not_sent() -> None:
    clock = FakeClock()
    producer = FakeProducer(clock)
    df = frame([0.0]).assign(note="not in the contract")
    Replayer(df, producer, ReplayConfig(loop=False), clock).run()
    ((_, msg),) = producer.cards()
    assert "note" not in msg and list(msg) == CARD_FIELDS


def test_refuses_a_file_with_labels(tmp_path: Path) -> None:
    path = tmp_path / "replay.parquet"
    frame([0.0]).assign(Class=0).to_parquet(path)
    with pytest.raises(LabelLeakError):
        load_replay(path)


def test_load_replay_sorts_by_time(tmp_path: Path) -> None:
    path = tmp_path / "replay.parquet"
    frame([5.0, 1.0, 3.0]).to_parquet(path)
    assert load_replay(path)["source_time_s"].tolist() == [1.0, 3.0, 5.0]
    assert set(ULB_FEATURES) <= set(load_replay(path).columns)


def test_stop_flag() -> None:
    clock = FakeClock()
    producer = FakeProducer(clock)
    sent: list[int] = []

    def stop() -> bool:
        sent.append(1)
        return len(producer.cards()) >= 2

    stats = Replayer(frame([0.0, 1.0, 2.0, 3.0]), producer, ReplayConfig(), clock, stop).run()
    assert stats.sent_total == 2 and producer.flushed


def test_empty_file_rejected() -> None:
    clock = FakeClock()
    with pytest.raises(ValueError, match="empty"):
        Replayer(frame([]), FakeProducer(clock), ReplayConfig(), clock).run()
