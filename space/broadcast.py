"""Fan new cases out to open SSE connections. The Kafka thread publishes; asyncio tasks read."""

from __future__ import annotations

import asyncio
import threading
from collections.abc import AsyncGenerator
from typing import Any

MAX_SUBSCRIBERS = 200
QUEUE_SIZE = 100


class TooManySubscribers(RuntimeError):
    pass


class Broadcaster:
    def __init__(self) -> None:
        self._loop: asyncio.AbstractEventLoop | None = None
        self._subs: set[asyncio.Queue[dict[str, Any]]] = set()
        self._lock = threading.Lock()

    def attach(self, loop: asyncio.AbstractEventLoop) -> None:
        self._loop = loop

    @property
    def subscribers(self) -> int:
        return len(self._subs)

    def publish(self, item: dict[str, Any]) -> None:
        """Thread-safe: hand the item to the event loop, which fans it out."""
        if self._loop is not None and not self._loop.is_closed():
            self._loop.call_soon_threadsafe(self._fanout, item)

    def _fanout(self, item: dict[str, Any]) -> None:
        with self._lock:
            subs = list(self._subs)
        for q in subs:
            if q.full():  # a slow browser loses its oldest pending case, never blocks others
                q.get_nowait()
            q.put_nowait(item)

    def open(self) -> asyncio.Queue[dict[str, Any]]:
        with self._lock:
            if len(self._subs) >= MAX_SUBSCRIBERS:
                raise TooManySubscribers
            q: asyncio.Queue[dict[str, Any]] = asyncio.Queue(QUEUE_SIZE)
            self._subs.add(q)
            return q

    def close(self, q: asyncio.Queue[dict[str, Any]]) -> None:
        with self._lock:
            self._subs.discard(q)

    async def events(
        self, q: asyncio.Queue[dict[str, Any]], keepalive_s: float = 15.0
    ) -> AsyncGenerator[str, None]:
        """Server-sent events: `event: case` per new case, a comment line as keep-alive."""
        import json

        try:
            while True:
                try:
                    item = await asyncio.wait_for(q.get(), timeout=keepalive_s)
                except TimeoutError:
                    yield ": keep-alive\n\n"
                    continue
                yield f"event: case\ndata: {json.dumps(item, separators=(',', ':'))}\n\n"
        finally:
            self.close(q)
