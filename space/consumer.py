"""Background Kafka consumer: alerts -> cases, ops-heartbeat -> heartbeats.

Offsets are committed only after a message is stored, so a restart (the Space sleeps, Postgres
powers off) re-reads at most the messages that weren't stored yet; the upsert makes that safe.
"""

from __future__ import annotations

import json
import logging
import threading
import time
from collections.abc import Callable, Mapping
from dataclasses import dataclass
from typing import Any, Protocol, cast

from space.broadcast import Broadcaster
from space.contracts import alert_problems, case_summary, heartbeat_problems
from space.settings import Settings
from space.store import Store, StoreError

log = logging.getLogger("console.consumer")


class MessageLike(Protocol):
    def topic(self) -> str | None: ...
    def value(self) -> bytes | None: ...
    def error(self) -> Any: ...


class ConsumerLike(Protocol):
    def subscribe(self, topics: list[str]) -> None: ...
    def poll(self, timeout: float) -> MessageLike | None: ...
    def commit(self, *, message: Any, asynchronous: bool) -> Any: ...
    def close(self) -> None: ...


@dataclass
class Status:
    kafka_configured: bool = False
    last_poll_at: float = 0.0
    last_kafka_error_at: float = 0.0
    store_ok: bool = False
    cases_new: int = 0
    cases_updated: int = 0
    heartbeats: int = 0
    rejected: int = 0

    def kafka_ok(self, now: float, window_s: float = 30.0) -> bool:
        recent_poll = now - self.last_poll_at < window_s
        recent_error = now - self.last_kafka_error_at < window_s
        return self.kafka_configured and recent_poll and not recent_error


def confluent_consumer(settings: Settings, env: Mapping[str, str]) -> ConsumerLike:
    from confluent_kafka import Consumer

    from stream.common.kafka_conf import kafka_client_conf

    conf = kafka_client_conf("confluent", env) | {
        "group.id": settings.consumer_group,
        "auto.offset.reset": "earliest",
        "enable.auto.commit": False,
        "client.id": "fincrime-console",
    }
    return cast(ConsumerLike, Consumer(conf))


class CaseConsumer:
    def __init__(
        self,
        settings: Settings,
        store: Store,
        broadcaster: Broadcaster,
        make_consumer: Callable[[], ConsumerLike],
        status: Status | None = None,
        clock: Callable[[], float] = time.time,
        sleep: Callable[[float], None] = time.sleep,
    ) -> None:
        self.settings, self.store, self.broadcaster = settings, store, broadcaster
        self.make_consumer = make_consumer
        self.status = status or Status()
        self.status.kafka_configured = True
        self.clock, self.sleep = clock, sleep
        self._stop = threading.Event()
        self._thread: threading.Thread | None = None

    # -- one message -----------------------------------------------------------------------

    def handle(self, msg: MessageLike) -> None:
        """Validate and store one message. Raises StoreError if it couldn't be stored."""
        raw = msg.value() or b""
        if len(raw) > self.settings.max_message_bytes:
            self.status.rejected += 1
            log.warning("rejected a %d-byte message on %s", len(raw), msg.topic())
            return
        try:
            data = json.loads(raw)
        except ValueError:
            self.status.rejected += 1
            log.warning("rejected a non-JSON message on %s", msg.topic())
            return
        if msg.topic() == self.settings.alerts_topic:
            problems = alert_problems(data)
            if problems:
                self.status.rejected += 1
                log.warning("rejected alert: %s", "; ".join(problems[:3]))
                return
            if self.store.upsert_case(data):
                self.status.cases_new += 1
                self.broadcaster.publish(case_summary(data))
            else:
                self.status.cases_updated += 1
        elif msg.topic() == self.settings.heartbeat_topic:
            problems = heartbeat_problems(data)
            if problems:
                self.status.rejected += 1
                log.warning("rejected heartbeat: %s", "; ".join(problems[:3]))
                return
            self.store.upsert_heartbeat(data)
            self.status.heartbeats += 1

    def handle_until_stored(self, msg: MessageLike) -> bool:
        """Retry the store with backoff until it works or we're stopping. True if handled."""
        delay = 1.0
        while not self._stop.is_set():
            try:
                self.handle(msg)
                self.status.store_ok = True
                return True
            except StoreError as err:
                self.status.store_ok = False
                log.warning("store unavailable (%s); retrying in %.0f s", err, delay)
                self.sleep(delay)
                delay = min(delay * 2, 30.0)
        return False

    # -- loop ------------------------------------------------------------------------------

    def init_store(self) -> None:
        delay = 1.0
        while not self._stop.is_set():
            try:
                self.store.init_schema()
                self.status.store_ok = True
                return
            except StoreError as err:
                self.status.store_ok = False
                log.warning("store not ready (%s); retrying in %.0f s", err, delay)
                self.sleep(delay)
                delay = min(delay * 2, 30.0)

    def run(self, max_polls: int | None = None) -> None:
        self.init_store()
        consumer = self.make_consumer()
        consumer.subscribe([self.settings.alerts_topic, self.settings.heartbeat_topic])
        polls = 0
        try:
            while not self._stop.is_set() and (max_polls is None or polls < max_polls):
                polls += 1
                msg = consumer.poll(1.0)
                self.status.last_poll_at = self.clock()
                if msg is None:
                    continue
                if msg.error():
                    self.status.last_kafka_error_at = self.clock()
                    log.warning("kafka: %s", msg.error())
                    continue
                if self.handle_until_stored(msg):
                    consumer.commit(message=msg, asynchronous=True)
        finally:
            consumer.close()

    def start(self) -> None:
        self._thread = threading.Thread(target=self._run_forever, name="case-consumer", daemon=True)
        self._thread.start()

    def _run_forever(self) -> None:
        while not self._stop.is_set():
            try:
                self.run()
            except Exception:  # keep the console up; the health dot shows Kafka as down
                self.status.last_kafka_error_at = self.clock()
                log.exception("consumer crashed; restarting in 10 s")
                self._stop.wait(10)

    def stop(self) -> None:
        self._stop.set()
        if self._thread is not None:
            self._thread.join(timeout=5)
