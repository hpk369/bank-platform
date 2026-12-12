"""Replay the ULB replay slice into Kafka at event-time pace, and send heartbeats.

* Reads ``data/out/ulb_replay.parquet`` (no labels; refuses a file that has any).
* Message = the card-txns contract: ``event_id``, ``event_time``, ``source_time_s``,
  ``amount``, ``v1..v28``, ``replay_run_id``, ``dataset``. Keyed by ``event_id``.
* ``event_time`` = run anchor + the original offset (seconds since the slice's first row), so
  event-time windows mean real dataset seconds at any speed. Wall-clock pacing divides the
  offsets by ``SPEED``; sends are also capped at ``max_msgs_per_s`` (Aiven throughput cap).
* At the end of the file it loops with a new ``replay_run_id``; the next anchor is never
  earlier than the previous run's last event_time, so event time keeps moving forward.
* Heartbeat to ``ops-heartbeat`` every ``heartbeat_interval_s``, also while waiting.

Run: uv run python -m stream.replayer [--speed 10] [--once] [--limit 1000]
"""

from __future__ import annotations

import argparse
import json
import signal
import time
import uuid
from collections.abc import Callable, Iterator
from dataclasses import dataclass, field
from datetime import UTC, datetime
from pathlib import Path
from typing import Any, Protocol

import pandas as pd

from data.common import OUT_DIR, ULB_FEATURES, assert_no_label_columns, load_constants

CARD_FIELDS = ["event_id", "event_time", *ULB_FEATURES, "replay_run_id", "dataset"]
DATASET = "ulb-ccfraud"


class ProducerLike(Protocol):
    def produce(self, topic: str, value: bytes, key: bytes) -> None: ...
    def poll(self, timeout: float) -> int: ...
    def flush(self, timeout: float) -> int: ...


class Clock(Protocol):
    def now(self) -> float: ...
    def sleep(self, seconds: float) -> None: ...


class SystemClock:
    def now(self) -> float:
        return time.time()

    def sleep(self, seconds: float) -> None:
        time.sleep(seconds)


@dataclass
class ReplayConfig:
    speed: float = 1.0
    max_msgs_per_s: float = 100.0
    heartbeat_interval_s: float = 10.0
    loop: bool = True
    limit: int | None = None
    card_topic: str = "card-txns"
    heartbeat_topic: str = "ops-heartbeat"
    lane: str = "fraud"


@dataclass
class ReplayStats:
    sent_total: int = 0
    runs: list[str] = field(default_factory=list)
    heartbeats: int = 0
    last_event_time: float | None = None


def iso_utc(epoch_s: float) -> str:
    return datetime.fromtimestamp(epoch_s, UTC).strftime("%Y-%m-%dT%H:%M:%S.%f")[:-3] + "Z"


def new_run_id(now: float) -> str:
    stamp = datetime.fromtimestamp(now, UTC).strftime("%Y%m%dT%H%M%SZ")
    return f"run-{stamp}-{uuid.uuid4().hex[:6]}"


def load_replay(path: Path) -> pd.DataFrame:
    df = pd.read_parquet(path)
    assert_no_label_columns(df, str(path))
    missing = [c for c in ["event_id", *ULB_FEATURES] if c not in df.columns]
    if missing:
        raise ValueError(f"{path} is missing columns {missing}")
    return df.sort_values("source_time_s", kind="mergesort").reset_index(drop=True)


def card_message(row: dict[str, Any], event_time: float, run_id: str) -> dict[str, Any]:
    """Build a card-txns message from contract fields only (anything else in the row is dropped)."""
    msg: dict[str, Any] = {"event_id": str(row["event_id"]), "event_time": iso_utc(event_time)}
    for col in ULB_FEATURES:
        msg[col] = float(row[col])
    msg["replay_run_id"] = run_id
    msg["dataset"] = DATASET
    return msg


class Replayer:
    def __init__(
        self,
        df: pd.DataFrame,
        producer: ProducerLike,
        cfg: ReplayConfig,
        clock: Clock | None = None,
        should_stop: Callable[[], bool] = lambda: False,
    ) -> None:
        self.df = df
        self.rows = df.to_dict("records")
        self.producer = producer
        self.cfg = cfg
        self.clock = clock or SystemClock()
        self.should_stop = should_stop
        self.stats = ReplayStats()
        self.run_id = ""
        self.position = 0
        self._next_heartbeat = 0.0
        self._hb_sent_at_last = 0
        self._hb_time_last = 0.0

    # -- heartbeats --------------------------------------------------------------------------

    def _heartbeat(self, now: float) -> None:
        elapsed = max(now - self._hb_time_last, 1e-9)
        source = f"replayer-{self.cfg.lane}"
        msg: dict[str, Any] = {
            "source": source,
            "lane": self.cfg.lane,
            "replay_run_id": self.run_id,
            "position": self.position,
            "total": len(self.rows),
            "sent_total": self.stats.sent_total,
            "msgs_per_s": round((self.stats.sent_total - self._hb_sent_at_last) / elapsed, 2),
            "last_event_time": (
                iso_utc(self.stats.last_event_time) if self.stats.last_event_time else None
            ),
            "speed": self.cfg.speed,
            "sent_at": iso_utc(now),
        }
        self.producer.produce(
            self.cfg.heartbeat_topic, value=json.dumps(msg).encode(), key=source.encode()
        )
        self.producer.poll(0)
        self.stats.heartbeats += 1
        self._hb_sent_at_last, self._hb_time_last = self.stats.sent_total, now
        self._next_heartbeat = now + self.cfg.heartbeat_interval_s

    def _wait_until(self, due: float) -> None:
        """Sleep until `due`, sending heartbeats on schedule while waiting."""
        while True:
            now = self.clock.now()
            if now >= self._next_heartbeat:
                self._heartbeat(now)
            if now >= due or self.should_stop():
                return
            self.clock.sleep(min(due, self._next_heartbeat) - now)

    # -- main loop ---------------------------------------------------------------------------

    def _runs(self) -> Iterator[int]:
        k = 0
        while True:
            yield k
            k += 1
            if not self.cfg.loop:
                return

    def run(self) -> ReplayStats:
        if not self.rows:
            raise ValueError("replay file is empty")
        t0 = float(self.rows[0]["source_time_s"])
        min_gap = 1.0 / self.cfg.max_msgs_per_s
        start = self.clock.now()
        self._hb_time_last = start
        self._heartbeat(start)
        last_send = -float("inf")
        for _ in self._runs():
            wall_start = self.clock.now()
            anchor = wall_start
            if self.stats.last_event_time is not None:
                anchor = max(anchor, self.stats.last_event_time + 1.0)
            self.run_id = new_run_id(wall_start)
            self.stats.runs.append(self.run_id)
            for position, row in enumerate(self.rows):
                self.position = position
                if self.should_stop() or (
                    self.cfg.limit is not None and self.stats.sent_total >= self.cfg.limit
                ):
                    return self._finish()
                offset = float(row["source_time_s"]) - t0
                due = max(wall_start + offset / self.cfg.speed, last_send + min_gap)
                self._wait_until(due)
                event_time = anchor + offset
                msg = card_message(row, event_time, self.run_id)
                self.producer.produce(
                    self.cfg.card_topic,
                    value=json.dumps(msg, separators=(",", ":")).encode(),
                    key=msg["event_id"].encode(),
                )
                self.producer.poll(0)
                last_send = self.clock.now()
                self.stats.sent_total += 1
                self.stats.last_event_time = event_time
            self.position = len(self.rows)
        return self._finish()

    def _finish(self) -> ReplayStats:
        self._heartbeat(self.clock.now())
        self.producer.flush(30)
        return self.stats


def make_producer() -> ProducerLike:
    from confluent_kafka import Producer

    from stream.common.kafka_conf import kafka_client_conf

    conf = kafka_client_conf("confluent") | {
        "acks": "all",
        "enable.idempotence": True,
        "linger.ms": 50,
        "compression.type": "lz4",
    }
    return Producer(conf)


def main(argv: list[str] | None = None) -> None:
    const = load_constants()
    replay = const["replay"]
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("--file", type=Path, default=OUT_DIR / "ulb_replay.parquet")
    parser.add_argument("--speed", type=float, default=float(replay["speed"]))
    parser.add_argument("--max-msgs-per-s", type=float, default=float(replay["max_msgs_per_s"]))
    parser.add_argument("--once", action="store_true", help="stop at the end of the file")
    parser.add_argument("--limit", type=int, help="stop after this many messages")
    args = parser.parse_args(argv)

    stop = {"flag": False}

    def handle(signum: int, _frame: object) -> None:
        stop["flag"] = True

    signal.signal(signal.SIGTERM, handle)
    signal.signal(signal.SIGINT, handle)

    cfg = ReplayConfig(
        speed=args.speed,
        max_msgs_per_s=args.max_msgs_per_s,
        heartbeat_interval_s=float(replay["heartbeat_interval_s"]),
        loop=not args.once,
        limit=args.limit,
        card_topic=const["topics"]["card_txns"],
        heartbeat_topic=const["topics"]["ops_heartbeat"],
    )
    replayer = Replayer(
        load_replay(args.file), make_producer(), cfg, should_stop=lambda: stop["flag"]
    )
    stats = replayer.run()
    print(f"sent={stats.sent_total} runs={len(stats.runs)} heartbeats={stats.heartbeats}")


if __name__ == "__main__":
    main()
