"""Remembers which models are failing, so calls stop waiting on one that is down.

After 5 failures in 60 seconds a model is skipped for 30 seconds. Then exactly one call tests it: if that works
the model is back, and if it fails the wait starts again. The memory is in Redis, so every server process agrees.
Only model names, times and the kind of failure are kept.
"""

import logging
import uuid
from dataclasses import dataclass

from redis.exceptions import RedisError

log = logging.getLogger("signalbox.switching")

# Failures another model might not have. A bad request would fail anywhere, and the backup uses the same key.
SWITCH_ON = {"timeout", "unreachable", "rate_limited", "provider_error", "model_gone", "bad_reply"}
FAILURES, WINDOW_MS, SKIP_MS = 5, 60_000, 30_000
TEST_MS = 20_000  # longer than any call, so a second test starts only if the first one's server died
KEEP_MS = 600_000

NOW = "local t = redis.call('TIME') local now = t[1] * 1000 + math.floor(t[2] / 1000)\n"
CHECK = NOW + """
local wait = redis.call('HMGET', KEYS[1], 'until', 'reason')
if not wait[1] then return {'ready', ''} end
if now < tonumber(wait[1]) then return {'skip', wait[2]} end
if redis.call('SET', KEYS[2], '1', 'NX', 'PX', ARGV[1]) then return {'test', wait[2]} end
return {'skip', wait[2]}
"""
FAILED = NOW + """
redis.call('ZREMRANGEBYSCORE', KEYS[3], 0, now - ARGV[1])
redis.call('ZADD', KEYS[3], now, ARGV[2])
redis.call('PEXPIRE', KEYS[3], ARGV[1])
if ARGV[3] == 'test' or (ARGV[3] == 'ready' and redis.call('ZCARD', KEYS[3]) >= tonumber(ARGV[4])) then
  redis.call('HSET', KEYS[1], 'until', string.format('%.0f', now + ARGV[5]), 'reason', ARGV[6])
  redis.call('PEXPIRE', KEYS[1], ARGV[7])
  redis.call('DEL', KEYS[2], KEYS[3])
end
"""


@dataclass(frozen=True)
class Health:
    state: str        # ready, skip or test
    reason: str = ""  # the failure that started the wait

    @property
    def skip(self):
        return self.state == "skip"


def keys_for(model):
    return [f"signalbox:model:{model}:{part}" for part in ("skip", "test", "failures")]


async def check(redis, model):
    """Should this model be called? If the answer is "test", the caller holds the one test call."""
    try:
        found = await redis.eval(CHECK, 2, *keys_for(model)[:2], TEST_MS)
    except (RedisError, OSError) as exc:  # limits were just checked in Redis, so this is rare; call as normal
        log.warning("model check failed", extra={"model": model, "error_type": type(exc).__name__})
        return Health("ready")
    return Health(*(part.decode() for part in found))


async def report(redis, model, health, failure=None):
    """Remember how a call went. A success only matters when the model was being skipped or tested."""
    try:
        if failure in SWITCH_ON:
            await redis.eval(FAILED, 3, *keys_for(model), WINDOW_MS, uuid.uuid4().hex, health.state, FAILURES,
                             SKIP_MS, failure, KEEP_MS)
        elif health.state != "ready":  # it answered, even if only to refuse this request
            await redis.delete(*keys_for(model))
    except (RedisError, OSError) as exc:
        log.warning("model report failed", extra={"model": model, "error_type": type(exc).__name__})
