"""Console Space: contract checks, the Kafka consumer, the API and the staged Space folder.
No Kafka or Postgres: a fake consumer and MemoryStore stand in."""

from __future__ import annotations

import asyncio
import copy
import json
from pathlib import Path
from typing import Any

import pytest
from fastapi.testclient import TestClient

from space.app import create_app, heartbeat_view
from space.broadcast import Broadcaster
from space.consumer import CaseConsumer, Status
from space.contracts import alert_problems, case_summary, heartbeat_problems
from space.settings import Settings, load_settings
from space.store import MemoryStore

ROOT = Path(__file__).resolve().parent.parent
SETTINGS = load_settings()


@pytest.fixture(scope="session")
def real_alerts(trained_fraud: Any) -> list[dict[str, Any]]:
    """Alerts exactly as the Spark job writes them (scoring core on synthetic ULB data)."""
    import pandas as pd

    from stream.fraud_scoring import alerts_to_kafka_rows, load_bundle, repeat_counts, score_alerts

    df = pd.read_parquet(trained_fraud.out / "ulb_replay.parquet")
    df["produced_at"] = pd.Timestamp("2026-12-15T10:00:00Z")
    df["repeat_count"] = repeat_counts(df["amount"], df["source_time_s"], 60)
    rows = alerts_to_kafka_rows(score_alerts(load_bundle(trained_fraud.model), df))
    alerts = [json.loads(v) for v in rows["value"]]
    assert len(alerts) >= 3
    return alerts


def heartbeat(sent_at: str = "2026-12-15T10:00:00+00:00", position: int = 10) -> dict[str, Any]:
    return {
        "source": "replayer-fraud",
        "lane": "fraud",
        "replay_run_id": "run-1",
        "position": position,
        "total": 100,
        "sent_total": position,
        "msgs_per_s": 2.5,
        "last_event_time": sent_at,
        "speed": 20.0,
        "sent_at": sent_at,
    }


# -- contracts -----------------------------------------------------------------------------


def test_real_alerts_pass_the_contract(real_alerts: list[dict[str, Any]]) -> None:
    for alert in real_alerts:
        assert alert_problems(alert) == []


@pytest.mark.parametrize(
    ("mutate", "expected"),
    [
        (lambda a: a.update(lane="crypto"), "lane not in"),
        (lambda a: a.pop("evidence"), "missing evidence"),
        (lambda a: a.update(score=1.5), "score outside"),
        (lambda a: a.update(drivers=a["drivers"][:2]), "2 drivers"),
        (lambda a: a["drivers"][0].update(evidence_id="E99"), "missing evidence ID"),
        (lambda a: a["evidence"].update(is_fraud=1), "label-like keys"),
        (lambda a: a.update(event_id="../etc/passwd"), "event_id"),
        (lambda a: a.update(scored_at="yesterday"), "not a timestamp"),
        (lambda a: a.update(rules=["<script>"]), "bad rule name"),
        (lambda a: a["evidence"]["items"][0].update(text="x" * 401), "too long"),
    ],
)
def test_bad_alerts_are_rejected(
    real_alerts: list[dict[str, Any]], mutate: Any, expected: str
) -> None:
    alert = copy.deepcopy(real_alerts[0])
    mutate(alert)
    assert any(expected in p for p in alert_problems(alert)), alert_problems(alert)


def test_heartbeat_contract() -> None:
    assert heartbeat_problems(heartbeat()) == []
    assert any("missing sent_at" in p for p in heartbeat_problems(heartbeat() | {"sent_at": None}))
    assert any("label-like" in p for p in heartbeat_problems(heartbeat() | {"label": 1}))
    assert heartbeat_problems([1]) == ["not a JSON object"]


def test_case_summary_has_no_evidence(real_alerts: list[dict[str, Any]]) -> None:
    summary = case_summary(real_alerts[0])
    assert "evidence" not in summary and summary["top_driver"]


# -- consumer --------------------------------------------------------------------------------


class Msg:
    def __init__(self, topic: str, value: Any, error: Any = None) -> None:
        self._topic = topic
        self._value = value if isinstance(value, bytes) else json.dumps(value).encode()
        self._error = error

    def topic(self) -> str:
        return self._topic

    def value(self) -> bytes:
        return self._value

    def error(self) -> Any:
        return self._error


class FakeKafka:
    def __init__(self, messages: list[Msg | None]) -> None:
        self.messages = list(messages)
        self.committed: list[Msg] = []
        self.closed = False
        self.topics: list[str] = []

    def subscribe(self, topics: list[str]) -> None:
        self.topics = topics

    def poll(self, timeout: float) -> Msg | None:
        return self.messages.pop(0) if self.messages else None

    def commit(self, *, message: Any, asynchronous: bool) -> None:
        self.committed.append(message)

    def close(self) -> None:
        self.closed = True


class RecordingBroadcaster(Broadcaster):
    def __init__(self) -> None:
        super().__init__()
        self.published: list[dict[str, Any]] = []

    def publish(self, item: dict[str, Any]) -> None:
        self.published.append(item)


def make_consumer(
    messages: list[Msg | None], store: MemoryStore | None = None
) -> tuple[CaseConsumer, FakeKafka, MemoryStore, RecordingBroadcaster]:
    kafka = FakeKafka(messages)
    store = store or MemoryStore()
    bc = RecordingBroadcaster()
    consumer = CaseConsumer(SETTINGS, store, bc, lambda: kafka, sleep=lambda _s: None)
    return consumer, kafka, store, bc


def test_consumer_stores_cases_once_and_publishes_only_new_ones(
    real_alerts: list[dict[str, Any]],
) -> None:
    a, b = real_alerts[0], real_alerts[1]
    msgs: list[Msg | None] = [Msg("alerts", a), Msg("alerts", b), Msg("alerts", a), None]
    consumer, kafka, store, bc = make_consumer(msgs)
    consumer.run(max_polls=4)
    assert set(store.cases) == {a["event_id"], b["event_id"]}
    assert [p["event_id"] for p in bc.published] == [a["event_id"], b["event_id"]]
    assert consumer.status.cases_new == 2 and consumer.status.cases_updated == 1
    assert len(kafka.committed) == 3 and kafka.closed
    assert kafka.topics == ["alerts", "ops-heartbeat"]


def test_consumer_skips_bad_messages_but_commits_them(real_alerts: list[dict[str, Any]]) -> None:
    leaky = copy.deepcopy(real_alerts[0]) | {"label": 1}
    msgs: list[Msg | None] = [
        Msg("alerts", b"not json"),
        Msg("alerts", leaky),
        Msg("alerts", b"x" * 70_000),
        Msg("ops-heartbeat", {"source": "x"}),
    ]
    consumer, kafka, store, bc = make_consumer(msgs)
    consumer.run(max_polls=4)
    assert store.cases == {} and store.heartbeats == {} and bc.published == []
    assert consumer.status.rejected == 4
    assert len(kafka.committed) == 4  # poison messages are skipped, not retried forever


def test_consumer_keeps_the_newest_heartbeat() -> None:
    newer = heartbeat("2026-12-15T10:00:10+00:00", position=20)
    older = heartbeat("2026-12-15T10:00:00+00:00", position=10)
    consumer, _, store, _ = make_consumer(
        [Msg("ops-heartbeat", newer), Msg("ops-heartbeat", older)]
    )
    consumer.run(max_polls=2)
    assert store.latest_heartbeat()["position"] == 20  # type: ignore[index]


def test_consumer_retries_until_the_store_is_back(real_alerts: list[dict[str, Any]]) -> None:
    store = MemoryStore()
    store.up = False
    sleeps: list[float] = []
    kafka = FakeKafka([Msg("alerts", real_alerts[0])])

    def sleep(s: float) -> None:
        sleeps.append(s)
        if len(sleeps) == 3:
            store.up = True  # Postgres powers back on

    consumer = CaseConsumer(SETTINGS, store, RecordingBroadcaster(), lambda: kafka, sleep=sleep)
    consumer.handle_until_stored(kafka.poll(1))  # type: ignore[arg-type]
    assert sleeps == [1.0, 2.0, 4.0]
    assert real_alerts[0]["event_id"] in store.cases and consumer.status.store_ok


def test_kafka_errors_mark_kafka_down() -> None:
    consumer, kafka, _, _ = make_consumer([Msg("alerts", b"", error="broker down")])
    consumer.clock = lambda: 1000.0
    consumer.run(max_polls=1)
    assert not consumer.status.kafka_ok(1001.0)
    assert kafka.committed == []


# -- API -----------------------------------------------------------------------------------


def client_with(
    store: MemoryStore, status_poll_at: float | None = None, now: float = 0.0
) -> TestClient:
    app = create_app(store, settings=SETTINGS, clock=lambda: now)
    if status_poll_at is not None:
        status: Status = app.state.status
        status.kafka_configured, status.last_poll_at = True, status_poll_at
    return TestClient(app)


def test_cases_routes(real_alerts: list[dict[str, Any]]) -> None:
    store = MemoryStore()
    for a in real_alerts[:5]:
        store.upsert_case(a)
    c = client_with(store)
    listed = c.get("/api/cases?limit=3").json()["cases"]
    assert len(listed) == 3 and "evidence" not in listed[0]
    assert c.get("/api/cases?lane=aml").json() == {"cases": []}
    assert c.get("/api/cases?lane=other").status_code == 422
    one = c.get(f"/api/cases/{real_alerts[0]['event_id']}").json()
    assert one["evidence"]["items"][0]["id"] == "E1"
    assert c.get("/api/cases/ulb-does-not-exist").status_code == 404
    assert c.get("/api/cases/bad%20id%3Cscript%3E").status_code == 404


def test_store_down_returns_503(real_alerts: list[dict[str, Any]]) -> None:
    store = MemoryStore()
    store.up = False
    c = client_with(store)
    r = c.get("/api/cases")
    assert r.status_code == 503 and r.json() == {"detail": "case store unavailable"}


def test_health_green_when_everything_is_fresh() -> None:
    store = MemoryStore()
    store.upsert_heartbeat(heartbeat("2026-12-15T10:00:00+00:00"))
    now = 1_797_328_810.0  # 2026-12-15T10:00:10Z
    h = client_with(store, status_poll_at=now - 1, now=now).get("/api/health").json()
    assert h["status"] == "ok" and h["postgres"] and h["kafka"]
    assert h["heartbeat"]["age_s"] == 10.0 and not h["heartbeat"]["stale"]


def test_health_degraded_when_heartbeat_is_stale() -> None:
    store = MemoryStore()
    store.upsert_heartbeat(heartbeat("2026-12-15T10:00:00+00:00"))
    now = 1_797_328_831.0  # 31 s later
    h = client_with(store, status_poll_at=now, now=now).get("/api/health").json()
    assert h["status"] == "degraded" and h["heartbeat"]["stale"]


def test_health_down_without_postgres_or_kafka() -> None:
    store = MemoryStore()
    store.up = False
    h = client_with(store).get("/api/health").json()
    assert h == h | {"status": "down", "postgres": False, "kafka": False, "heartbeat": None}


def test_index_and_static_are_served() -> None:
    c = client_with(MemoryStore())
    page = c.get("/")
    assert page.status_code == 200 and "fincrime console" in page.text
    assert "no real customers" in page.text.lower() or "No real customers" in page.text
    js = c.get("/static/app.js").text
    assert "innerHTML" not in js and "textContent" in js


def test_page_and_script_never_use_accusing_words() -> None:
    text = " ".join(p.read_text().lower() for p in (ROOT / "space" / "static").iterdir())
    for word in ("fraudulent", "fraudster", "criminal", "guilty", "launder"):
        assert word not in text


def test_heartbeat_view_handles_missing() -> None:
    assert heartbeat_view(None, 0.0, 30.0) is None


# -- SSE -----------------------------------------------------------------------------------


def test_sse_delivers_published_cases_and_keepalives() -> None:
    async def scenario() -> list[str]:
        bc = Broadcaster()
        bc.attach(asyncio.get_running_loop())
        q = bc.open()
        events = bc.events(q, keepalive_s=0.05)
        first = await events.__anext__()  # nothing published yet: keep-alive
        bc.publish({"event_id": "ulb-1", "lane": "fraud"})
        second = await events.__anext__()
        await events.aclose()
        assert bc.subscribers == 0
        return [first, second]

    first, second = asyncio.run(scenario())
    assert first == ": keep-alive\n\n"
    assert second.startswith("event: case\ndata: ") and '"ulb-1"' in second


def test_sse_caps_subscribers(monkeypatch: pytest.MonkeyPatch) -> None:
    import space.broadcast as b

    monkeypatch.setattr(b, "MAX_SUBSCRIBERS", 1)
    bc = Broadcaster()
    bc.open()
    with pytest.raises(b.TooManySubscribers):
        bc.open()


# -- packaging -----------------------------------------------------------------------------


def test_space_folder_has_only_what_the_console_runs(tmp_path: Path) -> None:
    import importlib.util

    spec = importlib.util.spec_from_file_location(
        "build_space", ROOT / "scripts" / "build_space.py"
    )
    assert spec and spec.loader
    build_space = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(build_space)
    written = build_space.build(tmp_path / "space")
    assert {
        "Dockerfile",
        "README.md",
        "requirements.txt",
        "space/app.py",
        "space/static/index.html",
        "stream/common/kafka_conf.py",
        "config/constants.yaml",
        "config/contracts/alerts.yaml",
    } <= set(written)
    for name in written:
        assert not name.startswith(("data/", "labels/", "models/")) and ".env" not in name
    readme = (tmp_path / "space" / "README.md").read_text()
    assert readme.startswith("---\n") and "sdk: docker" in readme and "app_port: 7860" in readme


def test_space_requirements_match_the_lock() -> None:
    lock = (ROOT / "uv.lock").read_text()
    for line in (ROOT / "space" / "requirements.txt").read_text().splitlines():
        if not line or line.startswith("#"):
            continue
        name, version = line.split("==")
        name = name.split("[")[0]
        assert f'name = "{name}"\nversion = "{version}"' in lock, line


def test_dockerfile_runs_one_worker_on_7860() -> None:
    text = (ROOT / "space" / "Dockerfile").read_text()
    assert '"--port", "7860"' in text and '"--workers", "1"' in text and "USER user" in text


def test_settings_from_constants() -> None:
    assert Settings("alerts", "ops-heartbeat", 30.0) == SETTINGS
