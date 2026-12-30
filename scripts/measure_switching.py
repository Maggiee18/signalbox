"""How many calls still succeed while the main model is down? Uses the fake provider, so it is free and repeatable.

Each fake main model fails every time, in its own way. The same calls are made by an app with a backup model
and by one without. Both are fresh apps made for this. See README for the commands.
"""

import argparse
import json
import os
import statistics
import time
from concurrent.futures import ThreadPoolExecutor
from datetime import UTC, datetime
from pathlib import Path

import httpx

# How the main model fails, and the fake model that does it
OUTAGES = {"has an error": "fake/broken", "reached its rate limit": "fake/rate-limited",
           "was retired": "fake/retired", "never answers": "fake/slow"}


def main():
    args = argparse.ArgumentParser(description=__doc__)
    args.add_argument("--signalbox", default="http://127.0.0.1:8080/v1")
    args.add_argument("--calls", type=int, default=100, help="calls for each kind of outage")
    args.add_argument("--save", type=Path)
    args = args.parse_args()
    with_backup, without = os.environ["KEY_WITH_BACKUP"], os.environ["KEY_WITHOUT_BACKUP"]

    with httpx.Client(timeout=30) as client:
        def ask(key, model):
            start = time.perf_counter()
            reply = client.post(f"{args.signalbox}/chat/completions", headers={"Authorization": f"Bearer {key}"},
                                json={"model": model, "messages": [{"role": "user", "content": "invented text"}]})
            return reply.status_code == 200, (time.perf_counter() - start) * 1000

        def run(key, model, calls):
            with ThreadPoolExecutor(5) as pool:  # five at a time
                results = list(pool.map(lambda _: ask(key, model), range(calls)))
            times = [ms for _, ms in results]
            return {"calls": calls, "succeeded": sum(ok for ok, _ in results),
                    "typical_ms": round(statistics.median(times)), "slowest_ms": round(max(times))}

        found = {name: {"with_backup": run(with_backup, model, args.calls)} for name, model in OUTAGES.items()}
        for name, model in OUTAGES.items():
            found[name]["without_backup"] = run(without, model, 5)  # few, because a silent model takes 18 s each
    result = {"measured_at": datetime.now(UTC).isoformat(timespec="seconds"), "main_model": found}
    for side in ("with_backup", "without_backup"):
        rows = [f[side] for f in found.values()]
        result[f"succeeded_{side}_percent"] = 100 * sum(r["succeeded"] for r in rows) / sum(r["calls"] for r in rows)
    print(json.dumps(result, indent=2))
    if args.save:
        args.save.parent.mkdir(parents=True, exist_ok=True)
        args.save.write_text(json.dumps(result, indent=2) + "\n", encoding="utf-8")


if __name__ == "__main__":
    main()
