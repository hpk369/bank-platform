"""Case store: Postgres in the Space, a dict in tests. One row per event_id, so a duplicate or
replayed alert updates the same case instead of adding a second one."""

from __future__ import annotations

import json
import threading
from datetime import UTC, datetime
from typing import Any, Protocol

from space.contracts import case_summary

SCHEMA = """
CREATE TABLE IF NOT EXISTS cases (
    event_id      text PRIMARY KEY,
    lane          text NOT NULL CHECK (lane IN ('fraud', 'aml')),
    score         double precision NOT NULL,
    threshold     double precision NOT NULL,
    rules         text[] NOT NULL,
    alert         jsonb NOT NULL,
    produced_at   timestamptz NOT NULL,
    scored_at     timestamptz NOT NULL,
    first_seen_at timestamptz NOT NULL DEFAULT now(),
    updated_at    timestamptz NOT NULL DEFAULT now()
);
CREATE INDEX IF NOT EXISTS cases_scored_at_idx ON cases (scored_at DESC);
CREATE TABLE IF NOT EXISTS heartbeats (
    source      text PRIMARY KEY,
    lane        text NOT NULL,
    payload     jsonb NOT NULL,
    sent_at     timestamptz NOT NULL,
    received_at timestamptz NOT NULL DEFAULT now()
);
"""

# xmax = 0 only on a freshly inserted row: tells a new case from an update of a known one.
UPSERT_CASE = """
INSERT INTO cases (event_id, lane, score, threshold, rules, alert, produced_at, scored_at)
VALUES (%(event_id)s, %(lane)s, %(score)s, %(threshold)s, %(rules)s, %(alert)s,
        %(produced_at)s, %(scored_at)s)
ON CONFLICT (event_id) DO UPDATE SET
    lane = EXCLUDED.lane, score = EXCLUDED.score, threshold = EXCLUDED.threshold,
    rules = EXCLUDED.rules, alert = EXCLUDED.alert, produced_at = EXCLUDED.produced_at,
    scored_at = EXCLUDED.scored_at, updated_at = now()
RETURNING (xmax = 0) AS inserted
"""

UPSERT_HEARTBEAT = """
INSERT INTO heartbeats (source, lane, payload, sent_at)
VALUES (%(source)s, %(lane)s, %(payload)s, %(sent_at)s)
ON CONFLICT (source) DO UPDATE SET
    lane = EXCLUDED.lane, payload = EXCLUDED.payload, sent_at = EXCLUDED.sent_at,
    received_at = now()
WHERE heartbeats.sent_at <= EXCLUDED.sent_at
"""

LIST_CASES = """
SELECT alert FROM cases WHERE (%(lane)s::text IS NULL OR lane = %(lane)s)
ORDER BY scored_at DESC, event_id LIMIT %(limit)s
"""


class StoreError(RuntimeError):
    """The store is unreachable or refused a write. Messages never contain credentials."""


class Store(Protocol):
    def init_schema(self) -> None: ...
    def upsert_case(self, alert: dict[str, Any]) -> bool: ...
    def upsert_heartbeat(self, heartbeat: dict[str, Any]) -> None: ...
    def list_cases(self, limit: int, lane: str | None = None) -> list[dict[str, Any]]: ...
    def get_case(self, event_id: str) -> dict[str, Any] | None: ...
    def latest_heartbeat(self) -> dict[str, Any] | None: ...
    def ping(self) -> bool: ...


def _ts(value: str) -> datetime:
    return datetime.fromisoformat(value.replace("Z", "+00:00"))


class PgStore:
    """psycopg 3, one connection shared under a lock (the free Aiven plan has few connections)."""

    def __init__(self, dsn: str) -> None:
        self._dsn = dsn
        self._conn: Any = None
        self._lock = threading.Lock()

    def _connection(self) -> Any:
        import psycopg

        if self._conn is None or self._conn.closed:
            self._conn = psycopg.connect(self._dsn, autocommit=True, connect_timeout=10)
        return self._conn

    def _run(self, sql: str, params: dict[str, Any] | None = None) -> list[tuple[Any, ...]]:
        import psycopg

        with self._lock:
            try:
                with self._connection().cursor() as cur:
                    cur.execute(sql, params)
                    return list(cur.fetchall()) if cur.description else []
            except psycopg.Error as err:
                if self._conn is not None and self._conn.closed:
                    self._conn = None
                raise StoreError(f"postgres: {type(err).__name__}") from None

    def init_schema(self) -> None:
        self._run(SCHEMA)

    def upsert_case(self, alert: dict[str, Any]) -> bool:
        from psycopg.types.json import Jsonb

        rows = self._run(
            UPSERT_CASE,
            {
                "event_id": alert["event_id"],
                "lane": alert["lane"],
                "score": float(alert["score"]),
                "threshold": float(alert["threshold"]),
                "rules": list(alert["rules"]),
                "alert": Jsonb(alert),
                "produced_at": _ts(alert["produced_at"]),
                "scored_at": _ts(alert["scored_at"]),
            },
        )
        return bool(rows and rows[0][0])

    def upsert_heartbeat(self, heartbeat: dict[str, Any]) -> None:
        from psycopg.types.json import Jsonb

        self._run(
            UPSERT_HEARTBEAT,
            {
                "source": heartbeat["source"],
                "lane": heartbeat["lane"],
                "payload": Jsonb(heartbeat),
                "sent_at": _ts(heartbeat["sent_at"]),
            },
        )

    def list_cases(self, limit: int, lane: str | None = None) -> list[dict[str, Any]]:
        rows = self._run(LIST_CASES, {"lane": lane, "limit": limit})
        return [case_summary(_json(r[0])) for r in rows]

    def get_case(self, event_id: str) -> dict[str, Any] | None:
        rows = self._run("SELECT alert FROM cases WHERE event_id = %(id)s", {"id": event_id})
        return _json(rows[0][0]) if rows else None

    def latest_heartbeat(self) -> dict[str, Any] | None:
        rows = self._run(
            "SELECT payload, received_at FROM heartbeats ORDER BY sent_at DESC LIMIT 1"
        )
        if not rows:
            return None
        return _json(rows[0][0]) | {"received_at": rows[0][1].isoformat()}

    def ping(self) -> bool:
        try:
            self._run("SELECT 1")
        except StoreError:
            return False
        return True


def _json(value: Any) -> dict[str, Any]:
    data: dict[str, Any] = json.loads(value) if isinstance(value, str) else value
    return data


class MemoryStore:
    """Same behaviour as PgStore, in memory. Used by the tests and when DATABASE_URL is unset."""

    def __init__(self) -> None:
        self.cases: dict[str, dict[str, Any]] = {}
        self.heartbeats: dict[str, dict[str, Any]] = {}
        self.up = True

    def _check(self) -> None:
        if not self.up:
            raise StoreError("postgres: OperationalError")

    def init_schema(self) -> None:
        self._check()

    def upsert_case(self, alert: dict[str, Any]) -> bool:
        self._check()
        new = alert["event_id"] not in self.cases
        self.cases[alert["event_id"]] = alert
        return new

    def upsert_heartbeat(self, heartbeat: dict[str, Any]) -> None:
        self._check()
        old = self.heartbeats.get(heartbeat["source"])
        if old is None or _ts(old["sent_at"]) <= _ts(heartbeat["sent_at"]):
            now = datetime.now(UTC).isoformat()
            self.heartbeats[heartbeat["source"]] = heartbeat | {"received_at": now}

    def list_cases(self, limit: int, lane: str | None = None) -> list[dict[str, Any]]:
        self._check()
        rows = [a for a in self.cases.values() if lane is None or a["lane"] == lane]
        rows.sort(key=lambda a: (-_ts(a["scored_at"]).timestamp(), a["event_id"]))
        return [case_summary(a) for a in rows[:limit]]

    def get_case(self, event_id: str) -> dict[str, Any] | None:
        self._check()
        return self.cases.get(event_id)

    def latest_heartbeat(self) -> dict[str, Any] | None:
        self._check()
        if not self.heartbeats:
            return None
        return max(self.heartbeats.values(), key=lambda h: _ts(h["sent_at"]))

    def ping(self) -> bool:
        return self.up
