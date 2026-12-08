"""One upstream poll task per subscribed Yahoo instrument."""

import asyncio
from dataclasses import dataclass, field
from datetime import UTC, datetime
from decimal import Decimal
from time import monotonic
from typing import Any

from app.market_feeds import FeedUnavailable
from app.markets import Instrument, market_session
from app.pricing import PriceService

Message = dict[str, Any]
Queue = asyncio.Queue[Message]


def offer(queue: Queue, message: Message) -> None:
    if queue.full():
        queue.get_nowait()
    queue.put_nowait(message)


@dataclass
class ActiveSymbol:
    listeners: set[Queue] = field(default_factory=set)
    task: asyncio.Task[None] | None = None
    latest: Message | None = None


class MarketStream:
    def __init__(self, prices: PriceService, poll_seconds: float = 8) -> None:
        self.prices = prices
        self.poll_seconds = poll_seconds
        self.active: dict[str, ActiveSymbol] = {}
        self.connections = 0

    def subscribe(self, item: Instrument, queue: Queue) -> None:
        state = self.active.get(item.symbol)
        if state is None:
            state = ActiveSymbol()
            self.active[item.symbol] = state
            state.task = asyncio.create_task(self._poll(item, state))
        state.listeners.add(queue)
        if state.latest is not None:
            offer(queue, state.latest)

    def unsubscribe(self, symbol: str, queue: Queue) -> None:
        state = self.active.get(symbol)
        if state is not None:
            state.listeners.discard(queue)
            if not state.listeners:
                self.active.pop(symbol)
                if state.task is not None:
                    state.task.cancel()

    @staticmethod
    def _publish(state: ActiveSymbol, message: Message) -> None:
        state.latest = message
        for listener in state.listeners:
            offer(listener, message)

    async def _poll(self, item: Instrument, state: ActiveSymbol) -> None:
        last_success = monotonic()
        previous: Decimal | None = None
        while state.listeners:
            session = market_session(item, datetime.now(UTC))
            if session.status != "open":
                self._publish(state, {"type": "status", "symbol": item.symbol, "status": session.status})
                previous = None
                last_success = monotonic()
                await asyncio.sleep(25)
                continue
            try:
                observation = await self.prices.yahoo_observation(item)
            except (FeedUnavailable, TimeoutError):
                status = "stale" if monotonic() - last_success > 30 else "waiting"
                self._publish(state, {"type": "status", "symbol": item.symbol, "status": status})
            else:
                last_success = monotonic()
                if previous is not None and previous != observation.last:
                    midpoint = max(observation.low, min(observation.high, (previous + observation.last) / 2))
                    self._tick(item, state, midpoint, True)
                    await asyncio.sleep(min(0.75, self.poll_seconds / 4))
                self._tick(item, state, observation.last, False)
                previous = observation.last
            await asyncio.sleep(self.poll_seconds)

    def _tick(self, item: Instrument, state: ActiveSymbol, price: Decimal, synthetic: bool) -> None:
        self._publish(state, {"type": "tick", "symbol": item.symbol, "at": int(datetime.now(UTC).timestamp()),
                              "price": str(price), "synthetic": synthetic})

    async def close(self) -> None:
        tasks = [state.task for state in self.active.values() if state.task is not None]
        for task in tasks:
            task.cancel()
        if tasks:
            await asyncio.gather(*tasks, return_exceptions=True)
        self.active.clear()
