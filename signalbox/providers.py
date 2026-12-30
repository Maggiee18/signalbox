"""Calls a model provider and sorts whatever goes wrong into a few known kinds.

A provider's error text can quote the message that caused it, so that text is dropped here
and never reaches a log, the database or the app.
"""

import asyncio
import re
from dataclasses import dataclass, field

import httpx

from signalbox.config import GROQ_BASE_URL

# kind: (status Signalbox returns, message the app sees)
FAILURES = {
    "timeout": (504, "The model provider took too long to answer."),
    "unreachable": (502, "The model provider could not be reached."),
    "rate_limited": (429, "The model provider's limit was reached. Try again shortly."),
    "provider_error": (502, "The model provider had an error."),
    "model_gone": (502, "The model provider no longer offers this model."),
    "key_rejected": (502, "The model provider rejected Signalbox's key."),
    "bad_request": (400, "The model provider refused the request as invalid."),
    "bad_reply": (502, "The model provider's reply could not be read."),
}
# After these, the provider may still have done the work, so the reserved tokens stay counted.
MAYBE_USED = {"timeout", "unreachable", "bad_reply"}
GONE_CODES = {"model_not_found", "model_decommissioned"}


class ProviderFailure(Exception):
    def __init__(self, kind, retry_after=None, seen=""):
        super().__init__(kind)
        self.kind, self.retry_after, self.seen = kind, retry_after, seen


@dataclass(frozen=True)
class Provider:
    base_url: str
    api_key: str = field(repr=False)


def providers(settings):
    """Addresses come only from here. No request can add or change one."""
    found = {"groq": Provider(GROQ_BASE_URL, settings.groq_api_key)}
    if settings.fake_base_url:
        found["fake"] = Provider(settings.fake_base_url, "fake-key")
    return found


def make_client():
    # No redirects, and no proxy settings from the environment: calls go where the server settings say.
    return httpx.AsyncClient(follow_redirects=False, trust_env=False,
                             limits=httpx.Limits(max_connections=100, max_keepalive_connections=20))


def _code(body):
    """The provider's short error code, or None if it is missing or could be anything else, such as someone's text."""
    code = body["error"].get("code") if isinstance(body.get("error"), dict) else None
    return code if isinstance(code, str) and re.fullmatch(r"[a-z_]{1,60}", code) else None


def classify(status, body):
    code = _code(body)
    if status == 429:
        return "rate_limited"
    if status in (401, 403):
        return "key_rejected"
    if status == 404 or (status == 400 and code in GONE_CODES):
        return "model_gone"
    if 400 <= status < 498:
        return "bad_request"
    return "provider_error"


def _json_object(response):
    try:
        body = response.json()
    except (ValueError, RecursionError):
        return {}
    return body if isinstance(body, dict) else {}


def _retry_after(response):
    value = response.headers.get("retry-after", "")
    return min(int(value), 86400) if value.isascii() and value.isdigit() else None


async def call(client, provider, payload, seconds):
    """Send one request. Returns the reply as a dict, or raises ProviderFailure."""
    try:
        async with asyncio.timeout(seconds):  # covers the whole call, not each read
            response = await client.post(f"{provider.base_url}/chat/completions", json=payload, timeout=seconds,
                                         headers={"Authorization": f"Bearer {provider.api_key}"})
    except (TimeoutError, httpx.TimeoutException):
        raise ProviderFailure("timeout") from None  # "from None" drops the original, which holds the request
    except httpx.HTTPError:
        raise ProviderFailure("unreachable") from None
    body = _json_object(response)
    if response.status_code != 200:
        raise ProviderFailure(classify(response.status_code, body), _retry_after(response),
                              f"HTTP {response.status_code}, code {_code(body)}")
    if not isinstance(body.get("choices"), list) or not body["choices"]:
        raise ProviderFailure("bad_reply")
    return body


def usage(body):
    """(prompt tokens, completion tokens), or None when the provider didn't say."""
    counts = body.get("usage")
    if not isinstance(counts, dict):
        return None
    pair = (counts.get("prompt_tokens"), counts.get("completion_tokens"))
    return pair if all(type(n) is int and 0 <= n < 2**31 for n in pair) else None
