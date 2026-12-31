"""What is the highest steady load this server can take? Uses the fake provider, so it is free and repeatable.

Run it with scripts/load_test.sh, which starts a separate copy of Signalbox for it. Calls are sent on a fixed
schedule, whether or not earlier ones have finished, because real callers don't wait for each other. The rate goes
up until a step fails, then the best rate is held for longer. A step passes when every call succeeds and 95% finish
within the target.
"""

import argparse
import asyncio
import json
import os
import platform
import statistics
import time
from datetime import UTC, datetime
from pathlib import Path

import httpx

TARGET_MS = 50
RATES = [5, 10, 20, 30, 40, 60, 80, 100, 130, 160, 200, 250, 300]  # calls a second
# About the size of a LeadScout call
BODY = {"model": "fake/ok", "max_tokens": 700, "messages": [{"role": "user", "content": "word " * 1200}]}


def percentile(values, share):
    ordered = sorted(values)
    return ordered[max(0, -(-len(ordered) * share // 100) - 1)]


def processor_times():
    """The whole server's processor time, not just this program's."""
    return [int(n) for n in Path("/proc/stat").read_text().split("\n")[0].split()[1:9]]


def busy_percent(before, after):
    spent = [b - a for a, b in zip(before, after, strict=True)]
    total = sum(spent)
    return round(100 * (total - spent[3] - spent[4]) / total, 1) if total else 0.0  # 3 and 4 are idle and waiting


async def run_step(client, rate, seconds):
    times, failed = [], 0

    async def call(due):
        nonlocal failed
        try:
            ok = (await client.post("/chat/completions", json=BODY)).status_code == 200
        except httpx.HTTPError:
            ok = False
        failed += not ok
        # Counted from when it was due, so falling behind shows up as slowness
        times.append((time.perf_counter() - due) * 1000)

    start, before = time.perf_counter(), processor_times()
    async with asyncio.TaskGroup() as group:
        for i in range(round(rate * seconds)):
            due = start + i / rate
            await asyncio.sleep(max(0, due - time.perf_counter()))
            group.create_task(call(due))
    slow = percentile(times, 95)
    return {"rate": rate, "calls": len(times), "failed": failed, "took_s": round(time.perf_counter() - start, 1),
            "typical_ms": round(statistics.median(times), 1), "95_percent_under_ms": round(slow, 1),
            "slowest_ms": round(max(times), 1), "processor_percent": busy_percent(before, processor_times()),
            "passed": failed == 0 and slow < TARGET_MS}


async def find_highest(step, rates, step_seconds, hold_seconds, all_day_percent=20):
    steps, holds = [], []
    for rate in rates:
        steps.append(await step(rate, step_seconds))
        if not steps[-1]["passed"]:
            break
    good = [s["rate"] for s in steps if s["passed"]]
    held = 0
    for rate in reversed(good):
        holds.append(await step(rate, hold_seconds))
        if holds[-1]["passed"]:
            held = rate
            break
    cheap = [s["rate"] for s in steps if s["passed"] and s["rate"] <= held
             and s["processor_percent"] <= all_day_percent]
    return {"highest_held_per_second": held, "held_for_seconds": hold_seconds,
            "within_steady_processor_per_second": max(cheap, default=0), "steady_processor_percent": all_day_percent,
            "steps": steps, "holds": holds}


async def main():
    args = argparse.ArgumentParser(description=__doc__)
    args.add_argument("--signalbox", default="http://127.0.0.1:8080/v1")
    args.add_argument("--rates", type=int, nargs="+", default=RATES)
    args.add_argument("--step-seconds", type=float, default=30)
    args.add_argument("--hold-seconds", type=float, default=600)
    args.add_argument("--all-day-percent", type=float, default=20, help="processor share the server can use all day")
    args = args.parse_args()
    headers = {"Authorization": f"Bearer {os.environ['SIGNALBOX_KEY']}"}
    async with httpx.AsyncClient(base_url=args.signalbox, headers=headers, timeout=30,
                                 limits=httpx.Limits(max_connections=None, max_keepalive_connections=100)) as client:
        await run_step(client, 5, 4)  # opens connections, not counted

        async def step(rate, seconds):
            found = await run_step(client, rate, seconds)
            word = "ok  " if found["passed"] else "FAIL"
            print(f"{word} {rate} a second for {seconds:g} s: {found['failed']} failed, "
                  f"95% under {found['95_percent_under_ms']} ms, processor {found['processor_percent']}%", flush=True)
            return found

        result = await find_highest(step, args.rates, args.step_seconds, args.hold_seconds, args.all_day_percent)
    result = {"measured_at": datetime.now(UTC).isoformat(timespec="seconds"),
              "machine": f"{platform.system()} {platform.machine()}, {os.cpu_count()} processors",
              "target_ms": TARGET_MS} | result
    print("RESULT " + json.dumps(result))


if __name__ == "__main__":
    asyncio.run(main())
