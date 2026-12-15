"""FastAPI console on port 7860: case queue, case JSON, health, and live new cases (SSE).

Env (Space secrets): DATABASE_URL, KAFKA_BOOTSTRAP, KAFKA_AUTH, KAFKA_SASL_MECHANISM,
KAFKA_USER, KAFKA_PASSWORD, KAFKA_CA_PEM (the CA file's contents).
Without DATABASE_URL the console keeps cases in memory (local try-out only).
"""

from __future__ import annotations

import asyncio
import logging
import os
import time
from collections.abc import AsyncIterator, Callable, Mapping
from contextlib import asynccontextmanager
from datetime import datetime
from pathlib import Path
from typing import Any

from fastapi import FastAPI, HTTPException, Query, Request
from fastapi.responses import FileResponse, JSONResponse, StreamingResponse
from fastapi.staticfiles import StaticFiles

from space.broadcast import Broadcaster, TooManySubscribers
from space.consumer import CaseConsumer, Status, confluent_consumer
from space.contracts import EVENT_ID
from space.settings import Settings, load_settings
from space.store import MemoryStore, PgStore, Store, StoreError

STATIC = Path(__file__).resolve().parent / "static"
log = logging.getLogger("console")


def heartbeat_view(hb: dict[str, Any] | None, now: float, stale_s: float) -> dict[str, Any] | None:
    if hb is None:
        return None
    sent = datetime.fromisoformat(str(hb["sent_at"]).replace("Z", "+00:00")).timestamp()
    age = max(0.0, now - sent)
    return {
        "source": hb["source"],
        "lane": hb["lane"],
        "age_s": round(age, 1),
        "stale": age > stale_s,
        "replay_run_id": hb.get("replay_run_id"),
        "position": hb.get("position"),
        "total": hb.get("total"),
        "msgs_per_s": hb.get("msgs_per_s"),
        "speed": hb.get("speed"),
    }


def create_app(
    store: Store,
    settings: Settings | None = None,
    consumer_factory: Callable[[Settings, Store, Broadcaster, Status], CaseConsumer | None]
    | None = None,
    clock: Callable[[], float] = time.time,
) -> FastAPI:
    settings = settings or load_settings()
    broadcaster = Broadcaster()
    status = Status()

    @asynccontextmanager
    async def lifespan(app: FastAPI) -> AsyncIterator[None]:
        broadcaster.attach(asyncio.get_running_loop())
        consumer = (
            consumer_factory(settings, store, broadcaster, status) if consumer_factory else None
        )
        if consumer is not None:
            consumer.start()
        yield
        if consumer is not None:
            consumer.stop()

    app = FastAPI(title="fincrime console", lifespan=lifespan, docs_url=None, redoc_url=None)
    app.state.status = status
    app.state.broadcaster = broadcaster
    app.mount("/static", StaticFiles(directory=STATIC), name="static")

    @app.exception_handler(StoreError)
    async def store_down(_: Request, __: StoreError) -> JSONResponse:
        return JSONResponse({"detail": "case store unavailable"}, status_code=503)

    @app.get("/", include_in_schema=False)
    def index() -> FileResponse:
        return FileResponse(STATIC / "index.html")

    @app.get("/api/cases")
    def list_cases(
        limit: int = Query(50, ge=1, le=200),
        lane: str | None = Query(None, pattern="^(fraud|aml)$"),
    ) -> dict[str, Any]:
        return {"cases": store.list_cases(limit, lane)}

    @app.get("/api/cases/{event_id}")
    def get_case(event_id: str) -> dict[str, Any]:
        if not EVENT_ID.match(event_id):
            raise HTTPException(404, "no such case")
        case = store.get_case(event_id)
        if case is None:
            raise HTTPException(404, "no such case")
        return case

    @app.get("/api/health")
    def health() -> dict[str, Any]:
        now = clock()
        postgres = store.ping()
        try:
            hb = heartbeat_view(store.latest_heartbeat(), now, settings.heartbeat_stale_s)
        except StoreError:
            hb = None
        kafka = status.kafka_ok(now)
        fresh = hb is not None and not hb["stale"]
        state = "ok" if (postgres and kafka and fresh) else ("degraded" if postgres else "down")
        return {
            "status": state,
            "postgres": postgres,
            "kafka": kafka,
            "heartbeat": hb,
            "stale_after_s": settings.heartbeat_stale_s,
            "counts": {
                "new_cases": status.cases_new,
                "updated_cases": status.cases_updated,
                "heartbeats": status.heartbeats,
                "rejected": status.rejected,
            },
        }

    @app.get("/api/stream")
    async def stream() -> StreamingResponse:
        try:
            q = broadcaster.open()
        except TooManySubscribers:
            raise HTTPException(503, "too many live connections") from None
        return StreamingResponse(
            broadcaster.events(q),
            media_type="text/event-stream",
            headers={"Cache-Control": "no-cache", "X-Accel-Buffering": "no"},
        )

    return app


def build_from_env(env: Mapping[str, str]) -> FastAPI:
    dsn = env.get("DATABASE_URL", "").strip()
    store: Store = PgStore(dsn) if dsn else MemoryStore()
    if not dsn:
        log.warning("DATABASE_URL is not set: cases are kept in memory only")

    factory = None
    if env.get("KAFKA_BOOTSTRAP", "").strip():

        def factory(
            settings: Settings, store: Store, broadcaster: Broadcaster, status: Status
        ) -> CaseConsumer:
            return CaseConsumer(
                settings, store, broadcaster, lambda: confluent_consumer(settings, env), status
            )
    else:
        log.warning("KAFKA_BOOTSTRAP is not set: no consumer, the health dot stays red")
    return create_app(store, consumer_factory=factory)


logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(name)s: %(message)s")
app = build_from_env(dict(os.environ))
