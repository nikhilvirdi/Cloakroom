"""Tiny in-process fan-out that tells open Control Room pages something changed.

Events carry only a kind and opaque ids. A page that receives one re-fetches the affected
view through the authenticated API, so no sensitive content ever travels on the stream.
"""

from __future__ import annotations

import asyncio
from collections.abc import Iterator
from contextlib import contextmanager

EVENT_KINDS = frozenset({"approval", "timeline", "taint", "pin"})

BusEvent = tuple[str, dict[str, str]]


class EventBus:
    """Publish from the event loop; each subscriber has a small bounded queue."""

    def __init__(self, max_queue: int = 64) -> None:
        self._max = max_queue
        self._subscribers: set[asyncio.Queue[BusEvent]] = set()

    def publish(self, kind: str, **data: str) -> None:
        if kind not in EVENT_KINDS:
            raise ValueError("unknown event kind")
        for queue in list(self._subscribers):
            if queue.full():
                queue.get_nowait()  # a slow page loses its oldest hint, never blocks the kernel
            queue.put_nowait((kind, dict(data)))

    @contextmanager
    def subscribe(self) -> Iterator[asyncio.Queue[BusEvent]]:
        queue: asyncio.Queue[BusEvent] = asyncio.Queue(self._max)
        self._subscribers.add(queue)
        try:
            yield queue
        finally:
            self._subscribers.discard(queue)

    @property
    def subscribers(self) -> int:
        return len(self._subscribers)
