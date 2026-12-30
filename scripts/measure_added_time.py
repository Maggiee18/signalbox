"""How much time does Signalbox add to a call? Uses the fake provider, so it is free and repeatable.

Run it where Signalbox and the fake provider run (see README). It sends the same request straight to the fake
provider and through Signalbox, taking turns so both see the same conditions. The added time of a call is its
time through Signalbox minus the typical direct time.
"""

import argparse
import json
import os
import platform
import statistics
import time
from datetime import UTC, datetime
from pathlib import Path

import httpx

TARGET_MS = 50


def percentile(values, share):
    ordered = sorted(values)
    return ordered[max(0, -(-len(ordered) * share // 100) - 1)]


def main():
    args = argparse.ArgumentParser(description=__doc__)
    args.add_argument("--signalbox", default="http://127.0.0.1:8080/v1")
    args.add_argument("--fake", required=True, help="the fake provider's address, ending in /v1")
    args.add_argument("--calls", type=int, default=1000)
    args.add_argument("--save", type=Path)
    args = args.parse_args()
    key = os.environ["SIGNALBOX_KEY"]  # an app allowed enough calls and approved for fake/ok

    # About the size of a LeadScout call
    body = {"model": "fake/ok", "max_tokens": 700, "messages": [{"role": "user", "content": "word " * 1200}]}
    times = {"direct": [], "signalbox": []}
    with httpx.Client(timeout=30, headers={"Authorization": f"Bearer {key}"}) as client:
        for i in range(args.calls + 20):
            for name, url in (("direct", args.fake), ("signalbox", args.signalbox)):
                start = time.perf_counter()
                client.post(f"{url}/chat/completions", json=body).raise_for_status()
                if i >= 20:  # the first calls open connections, so they are not counted
                    times[name].append((time.perf_counter() - start) * 1000)
    direct = statistics.median(times["direct"])
    added = [t - direct for t in times["signalbox"]]
    result = {"measured_at": datetime.now(UTC).isoformat(timespec="seconds"), "calls": args.calls,
              "machine": f"{platform.system()} {platform.machine()}, {os.cpu_count()} processors",
              "direct_typical_ms": round(direct, 1), "added_typical_ms": round(statistics.median(added), 1),
              "added_95_percent_under_ms": round(percentile(added, 95), 1), "added_slowest_ms": round(max(added), 1),
              "target_ms": TARGET_MS, "target_met": percentile(added, 95) < TARGET_MS}
    print(json.dumps(result, indent=2))
    if args.save:
        args.save.parent.mkdir(parents=True, exist_ok=True)
        args.save.write_text(json.dumps(result, indent=2) + "\n", encoding="utf-8")


if __name__ == "__main__":
    main()
