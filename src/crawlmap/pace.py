"""How fast is polite? Ask the server.

The window of parallel requests grows by one per round while answers come back
quickly, and is cut in half when the server says 429 or 503, or lets a request time out.
TCP finds the capacity of a network the same way.
"""

from __future__ import annotations

import asyncio
from dataclasses import dataclass
from enum import StrEnum

START = 2.0
_SLOWER = 3.0
_NOTICEABLE = 0.25


class Signal(StrEnum):
    fine = "fine"
    slow = "slow"
    overload = "overload"


@dataclass(frozen=True, slots=True)
class Ticket:
    start: float


@dataclass(frozen=True, slots=True)
class Moment:
    at: float
    window: float
    signal: Signal


class Pace:
    def __init__(self, ceiling: int, *, delay: float = 0.0) -> None:
        self.ceiling = ceiling
        self.delay = delay
        self.window = min(START, float(ceiling))
        self.active = 0
        self.history: list[Moment] = []
        self._usual: float | None = None
        self._next = 0.0
        self._cut_at = -1.0
        self._changed = asyncio.Condition()
        self._loop = asyncio.get_running_loop()
        self._born = self._loop.time()

    async def enter(self) -> Ticket:
        async with self._changed:
            while True:
                now = self._loop.time()
                if self.active < int(self.window) and now >= self._next:
                    break
                if self.active < int(self.window):
                    # Only the clock is in the way.
                    self._changed.release()
                    try:
                        await asyncio.sleep(self._next - now)
                    finally:
                        await self._changed.acquire()
                else:
                    await self._changed.wait()
            self.active += 1
            self._next = max(self._next, now + self.delay)
            return Ticket(now)

    async def leave(
        self, ticket: Ticket, *, overload: bool = False, retry_after: float = 0.0
    ) -> None:
        async with self._changed:
            self.active -= 1
            now = self._loop.time()
            took = now - ticket.start
            if overload:
                self._next = max(self._next, now + retry_after)
                # Requests sent before the last cut say nothing about the new speed.
                if ticket.start > self._cut_at:
                    self._cut(now, 0.5, Signal.overload)
            elif self._is_slow(took):
                if ticket.start > self._cut_at:
                    self._cut(now, 0.8, Signal.slow)
            else:
                self.window = min(float(self.ceiling), self.window + 1 / self.window)
                self._note(now, Signal.fine)
            self._changed.notify_all()

    def _is_slow(self, took: float) -> bool:
        usual = self._usual
        if usual is None:
            self._usual = took
            return False
        # The usual time follows improvements at once and slowdowns gradually.
        self._usual = took if took < usual else usual + 0.05 * (took - usual)
        return took > max(_SLOWER * usual, usual + _NOTICEABLE)

    def _cut(self, now: float, factor: float, signal: Signal) -> None:
        self.window = max(1.0, self.window * factor)
        self._cut_at = now
        self._note(now, signal)

    def _note(self, now: float, signal: Signal) -> None:
        self.history.append(Moment(round(now - self._born, 3), round(self.window, 2), signal))
