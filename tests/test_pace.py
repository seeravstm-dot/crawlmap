from __future__ import annotations

import asyncio

import pytest

from crawlmap.pace import Pace, Signal


async def visit(
    pace: Pace, seconds: float = 0.0, *, overload: bool = False, wait: float = 0
) -> None:
    ticket = await pace.enter()
    await asyncio.sleep(seconds)
    await pace.leave(ticket, overload=overload, retry_after=wait)


async def test_the_window_grows_to_the_ceiling() -> None:
    pace = Pace(6)
    assert pace.window == 2
    for _ in range(60):
        await visit(pace)
    assert pace.window == 6


async def test_an_overload_cuts_the_window_in_half() -> None:
    pace = Pace(16)
    pace.window = 12
    await visit(pace, overload=True)
    assert pace.window == 6
    assert pace.history[-1].signal is Signal.overload


async def test_one_wave_of_refusals_is_one_cut() -> None:
    pace = Pace(16)
    pace.window = 12
    await asyncio.gather(*(visit(pace, 0.01, overload=True) for _ in range(10)))
    assert pace.window == 6


async def test_a_sudden_slowdown_is_a_signal() -> None:
    pace = Pace(16)
    pace.window = 10
    for _ in range(5):
        await visit(pace, 0.01)
    before = pace.window
    await visit(pace, 0.4)
    assert pace.window == pytest.approx(before * 0.8)


async def test_never_more_than_the_window() -> None:
    pace = Pace(3)
    active = most = 0

    async def job() -> None:
        nonlocal active, most
        ticket = await pace.enter()
        active += 1
        most = max(most, active)
        await asyncio.sleep(0.001)
        active -= 1
        await pace.leave(ticket)

    await asyncio.gather(*(job() for _ in range(40)))
    assert most == 3
    assert pace.active == 0


async def test_retry_after_stops_everybody() -> None:
    pace = Pace(4)
    loop = asyncio.get_running_loop()
    await visit(pace, overload=True, wait=0.15)
    began = loop.time()
    await visit(pace)
    assert loop.time() - began >= 0.13


async def test_a_crawl_delay_spaces_the_starts() -> None:
    pace = Pace(4, delay=0.05)
    loop = asyncio.get_running_loop()
    began = loop.time()
    await asyncio.gather(*(visit(pace) for _ in range(4)))
    assert loop.time() - began >= 0.13
