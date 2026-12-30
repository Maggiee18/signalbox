"""Request, token and cost limits for each app, counted in Redis.

The most a call could use is reserved before it is sent, then corrected to what it really used.
Counting only afterwards would let many calls at once all pass the check together.
The script runs inside Redis as one step, so two calls can never read the same old count.
"""

import time
import uuid
from dataclasses import dataclass

RESERVE = """
local clock = redis.call('TIME')
local now = clock[1] * 1000 + math.floor(clock[2] / 1000)
redis.call('ZREMRANGEBYSCORE', KEYS[1], 0, now - 60000)
if ARGV[9] == '1' and redis.call('ZCARD', KEYS[1]) >= tonumber(ARGV[2]) then
  local oldest = redis.call('ZRANGE', KEYS[1], 0, 0, 'WITHSCORES')
  return {'requests_per_minute', math.max(1, math.ceil((oldest[2] + 60000 - now) / 1000))}
end
local function used(key) return tonumber(redis.call('GET', key) or '0') end
if used(KEYS[2]) + ARGV[9] > tonumber(ARGV[3]) then return {'requests_per_day', tonumber(ARGV[8])} end
if used(KEYS[3]) + ARGV[4] > tonumber(ARGV[5]) then return {'tokens_per_day', tonumber(ARGV[8])} end
if used(KEYS[4]) + ARGV[6] > tonumber(ARGV[7]) then return {'cost_per_day', tonumber(ARGV[8])} end
if ARGV[9] == '1' then
  redis.call('ZADD', KEYS[1], now, ARGV[1])
  redis.call('PEXPIRE', KEYS[1], 60000)
end
redis.call('INCRBY', KEYS[2], ARGV[9])
redis.call('INCRBY', KEYS[3], ARGV[4])
redis.call('INCRBY', KEYS[4], ARGV[6])
for i = 2, 4 do redis.call('EXPIRE', KEYS[i], 172800) end
return {'ok', 0}
"""


class LimitReached(Exception):
    def __init__(self, limit, retry_after):
        super().__init__(limit)
        self.limit, self.retry_after = limit, retry_after


@dataclass(frozen=True)
class Reservation:
    day_keys: tuple
    tokens: int
    cost_micros: int


def keys_for(app_id, day):
    base = f"signalbox:{app_id}"
    return (f"{base}:minute", f"{base}:{day}:requests", f"{base}:{day}:tokens", f"{base}:{day}:cost")


async def reserve(redis, app, tokens, cost_micros, requests=1):
    """Count this call against the app's limits, or raise LimitReached. Redis errors are left to the caller,
    who must refuse the call. The backup's try has requests=0: the app asked once, so it counts once."""
    now = time.time()
    keys = keys_for(app.id, time.strftime("%Y%m%d", time.gmtime(now)))
    until_midnight = 86400 - int(now) % 86400
    result, retry_after = await redis.eval(
        RESERVE, len(keys), *keys, uuid.uuid4().hex, app.requests_per_minute, app.requests_per_day, tokens,
        app.tokens_per_day, cost_micros, int(app.cost_per_day_usd * 1_000_000), until_midnight, requests)
    result = result.decode() if isinstance(result, bytes) else result
    if result != "ok":
        raise LimitReached(result, int(retry_after))
    return Reservation(keys[2:], tokens, cost_micros)


async def settle(redis, reservation, tokens, cost_micros):
    """Replace the reserved amount with the real one. Zero means the call used nothing."""
    async with redis.pipeline(transaction=True) as pipe:
        for key, change in zip(reservation.day_keys, (tokens - reservation.tokens,
                                                      cost_micros - reservation.cost_micros), strict=True):
            pipe.incrby(key, change)
            pipe.expire(key, 172800)
        await pipe.execute()


async def forget(redis, app_id):
    """Delete every counter kept for an app."""
    async for key in redis.scan_iter(match=f"signalbox:{app_id}:*"):
        await redis.delete(key)
