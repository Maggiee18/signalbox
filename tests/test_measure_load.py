"""The load test must report trouble honestly: failures, slow calls, and a server that falls behind."""

import asyncio

import httpx
import pytest

from scripts import measure_load as load

pytestmark = pytest.mark.anyio


@pytest.fixture
def anyio_backend():
    return "asyncio"


def client(answer):
    return httpx.AsyncClient(transport=httpx.MockTransport(answer), base_url="http://test/v1")


async def test_a_healthy_step_passes_and_sends_the_full_rate():
    async with client(lambda r: httpx.Response(200)) as c:
        step = await load.run_step(c, 50, 1)
    assert (step["calls"], step["failed"], step["passed"]) == (50, 0, True)


async def test_one_failed_call_fails_the_step():
    seen = []

    def answer(request):
        seen.append(1)
        return httpx.Response(503 if len(seen) == 10 else 200)

    async with client(answer) as c:
        step = await load.run_step(c, 50, 1)
    assert step["failed"] == 1 and not step["passed"]


async def test_a_lost_connection_counts_as_failed():
    def answer(request):
        raise httpx.ConnectError("gone")

    async with client(answer) as c:
        assert (await load.run_step(c, 20, 0.5))["failed"] == 10


async def test_slow_answers_fail_the_step_and_calls_are_not_held_back():
    async def slow(request):
        await asyncio.sleep(0.3)
        return httpx.Response(200)

    async with client(slow) as c:
        step = await load.run_step(c, 50, 1)
    # All 50 are still sent on time. Waiting for each answer would send about 3 and hide the problem.
    assert step["calls"] == 50 and step["took_s"] < 1.8
    assert step["95_percent_under_ms"] >= 300 and not step["passed"]


def fake_steps(limit, calls, held_limit=None):
    async def step(rate, seconds):
        calls.append((rate, seconds))
        top = held_limit if held_limit and seconds > 1 else limit
        return {"rate": rate, "passed": rate <= top, "processor_percent": rate / 2}
    return step


async def test_stops_at_the_first_failure_then_holds_the_best_rate():
    calls = []
    result = await load.find_highest(fake_steps(40, calls), [10, 20, 40, 80, 160], 1, 9)
    assert calls == [(10, 1), (20, 1), (40, 1), (80, 1), (40, 9)]
    assert result["highest_held_per_second"] == 40


async def test_a_rate_that_cannot_be_held_is_not_reported():
    result = await load.find_highest(fake_steps(40, [], held_limit=10), [10, 20, 40, 80], 1, 9)
    assert result["highest_held_per_second"] == 10


async def test_reports_zero_when_nothing_holds():
    result = await load.find_highest(fake_steps(5, []), [10, 20], 1, 9)
    assert result["highest_held_per_second"] == 0


@pytest.mark.parametrize("limit, expected", [(20, 40), (4, 0)])
async def test_the_all_day_rate_stays_within_the_servers_steady_processor_share(limit, expected):
    result = await load.find_highest(fake_steps(100, []), [10, 20, 40, 80], 1, 9, all_day_percent=limit)
    assert result["within_steady_processor_per_second"] == expected


def test_processor_share_counts_idle_and_waiting_as_free():
    # user nice system idle iowait irq softirq steal
    assert load.busy_percent([0] * 8, [30, 0, 10, 50, 10, 0, 0, 0]) == 40.0
    assert load.busy_percent([5] * 8, [5] * 8) == 0.0
