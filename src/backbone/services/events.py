"""In-process event bus. Wakes long-polling agents (check_inbox) and live console views.

Events are published only after the transaction that produced them commits, so a woken
reader always finds the data. Single process only: run one server process per database.
"""

from __future__ import annotations

import asyncio
import logging
from collections.abc import AsyncIterator
from contextlib import asynccontextmanager
from dataclasses import dataclass, field
from typing import Any

from sqlalchemy.ext.asyncio import AsyncSession

log = logging.getLogger(__name__)


@dataclass(frozen=True)
class Event:
    type: str  # message.created | task.created | task.updated | context.updated | agent.updated | thread.*
    workspace_id: str
    data: dict[str, Any] = field(default_factory=dict)
    # Agents in that workspace this event is addressed to (for waking long-polls). Empty = nobody in particular.
    notify: frozenset[str] = frozenset()

    def concerns(self, workspace_id: str, agent_id: str) -> bool:
        return self.workspace_id == workspace_id and agent_id in self.notify

    def as_dict(self) -> dict[str, Any]:
        return {"type": self.type, **self.data}


def emit(session: AsyncSession, event: Event) -> None:
    """Queue an event on the session; Database.session() publishes it after commit."""
    session.info.setdefault("events", []).append(event)


class EventBus:
    def __init__(self, queue_size: int = 1000) -> None:
        self._subscribers: set[asyncio.Queue[Event]] = set()
        self._queue_size = queue_size

    def publish(self, events: list[Event]) -> None:
        for queue in list(self._subscribers):
            for ev in events:
                try:
                    queue.put_nowait(ev)
                except asyncio.QueueFull:
                    log.warning("event subscriber queue full; dropping event %s", ev.type)

    @asynccontextmanager
    async def subscribe(self) -> AsyncIterator[asyncio.Queue[Event]]:
        queue: asyncio.Queue[Event] = asyncio.Queue(self._queue_size)
        self._subscribers.add(queue)
        try:
            yield queue
        finally:
            self._subscribers.discard(queue)

    @property
    def subscriber_count(self) -> int:
        return len(self._subscribers)
