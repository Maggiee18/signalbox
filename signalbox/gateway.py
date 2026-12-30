"""POST /v1/chat/completions: check the key, the request and the limits, call the model, record the result."""

import logging
import time
from dataclasses import dataclass, field
from decimal import Decimal
from typing import Annotated, Literal

from fastapi import APIRouter, Request
from fastapi.responses import JSONResponse
from pydantic import BaseModel, ConfigDict, Field, ValidationError
from redis.exceptions import RedisError
from sqlalchemy.exc import SQLAlchemyError

from signalbox import keys, limits, providers, records, switching

log = logging.getLogger("signalbox.gateway")
router = APIRouter()

UNSUPPORTED = {"stream": "Streaming replies are", "tools": "Tools are", "tool_choice": "Tools are",
               "functions": "Tools are", "n": "More than one reply is"}


class Message(BaseModel):
    model_config = ConfigDict(extra="forbid", strict=True)
    role: Literal["system", "user", "assistant"]
    content: str  # text only, so images are refused


class ChatRequest(BaseModel):
    """The only fields an app may send. Anything else is refused, not quietly passed on."""
    model_config = ConfigDict(extra="forbid", strict=True)
    model: Annotated[str, Field(max_length=100)]
    messages: Annotated[list[Message], Field(min_length=1, max_length=100)]
    temperature: Annotated[float, Field(ge=0, le=2, allow_inf_nan=False)] | None = None
    max_tokens: Annotated[int, Field(ge=1)] | None = None
    reasoning_effort: Literal["low", "medium", "high"] | None = None


class Refused(Exception):
    def __init__(self, http_status, status, message, retry_after=None):
        super().__init__(status)
        self.http_status, self.status, self.message, self.retry_after = http_status, status, message, retry_after


@dataclass
class Call:
    """What will be recorded about one call. It has no place for message or reply text."""
    model: str | None = None
    status: str = "ok"
    http_status: int = 200
    prompt_tokens: int | None = None
    completion_tokens: int | None = None
    provider_ms: int | None = None
    cost_micros: int | None = None
    switched_from: str | None = None
    switch_reason: str | None = None
    started: float = field(default_factory=time.perf_counter)


def error_reply(refused):
    headers = {"Retry-After": str(refused.retry_after)} if refused.retry_after else None
    return JSONResponse({"error": {"message": refused.message, "type": "signalbox_error", "code": refused.status}},
                        refused.http_status, headers)


async def find_app(state, request):
    scheme, _, key = request.headers.get("authorization", "").partition(" ")
    if scheme.lower() == "bearer" and key:
        try:
            async with state.engine.connect() as conn:
                app = await keys.app_for_key(conn, key.strip())
        except (SQLAlchemyError, OSError) as exc:
            log.error("key check failed", extra={"error_type": type(exc).__name__})
            raise Refused(503, "keys_unavailable", "Signalbox can't check keys right now.") from None
        if app:
            return app
    raise Refused(401, "invalid_key", "The Signalbox key is missing, wrong or revoked.")


async def read_body(request, limit):
    body = bytearray()
    async for chunk in request.stream():
        body += chunk
        if len(body) > limit:
            raise Refused(413, "too_large", "The request is too large.")
    return bytes(body)


def parse(body):
    try:
        return ChatRequest.model_validate_json(body)
    except ValidationError as exc:
        first = exc.errors(include_url=False, include_input=False, include_context=False)[0]
        name = str(first["loc"][0]) if first["loc"] else ""
        if first["type"] == "extra_forbidden" and name in UNSUPPORTED:
            message = f"{UNSUPPORTED[name]} not supported."
        else:
            message = f"{'.'.join(map(str, first['loc'])) or 'body'}: {first['msg']}"
        raise Refused(400, "invalid_request", message) from None


def most_tokens(chat, max_tokens):
    """The most tokens a call could use. A token is never smaller than one byte of text; the extra
    allows for the wrapping a provider adds around messages."""
    return 300 + sum(20 + len(m.content.encode()) for m in chat.messages), max_tokens


async def reserve(state, app, model, most, requests=1):
    try:
        return await limits.reserve(state.redis, app, sum(most), model.cost_micros(*most), requests)
    except limits.LimitReached as exc:
        raise Refused(429, "limit_reached", f"This app's {exc.limit.replace('_', ' ')} limit was reached.",
                      exc.retry_after) from None
    except (RedisError, OSError) as exc:
        log.error("limit check failed", extra={"error_type": type(exc).__name__})
        raise Refused(503, "limits_unavailable", "Signalbox can't check limits, so this call was refused.") from None


async def settle(state, reservation, tokens, cost_micros):
    try:
        await limits.settle(state.redis, reservation, tokens, cost_micros)
    except (RedisError, OSError) as exc:  # the higher reserved amount stays, which is the safe side
        log.error("limit correction failed", extra={"error_type": type(exc).__name__})


async def run(state, app, request, call):
    chat = parse(await read_body(request, state.settings.max_body_bytes))
    model = state.catalogue.get(chat.model) if chat.model in app.models else None
    if not model:
        raise Refused(403, "model_not_allowed", "This app is not approved to use that model.")
    call.model = chat.model
    if sum(len(m.content) for m in chat.messages) > app.max_input_chars:
        raise Refused(413, "too_large", "The messages are too long for this app's limit.")
    max_tokens = min(chat.max_tokens or state.settings.default_output_tokens, state.settings.max_output_tokens)
    most = most_tokens(chat, max_tokens)
    payload = {**chat.model_dump(exclude_none=True), "max_tokens": max_tokens}

    # The limits come first, so a refused call never uses up a failing model's one test
    reservation = await reserve(state, app, model, most)
    backup = app.backup_model if app.backup_model in state.catalogue and app.backup_model != chat.model else None
    health, spare = await switching.check(state.redis, chat.model), None
    if backup and health.skip:
        spare = await switching.check(state.redis, backup)
        if spare.skip:  # both are failing, so the main model is still worth a try
            backup = None
    if backup and health.skip:
        await settle(state, reservation, 0, 0)
        failure, reason = None, health.reason
    else:
        seconds = state.settings.main_timeout if backup else state.settings.provider_timeout
        try:
            return JSONResponse(await attempt(state, model, payload, seconds, reservation, health, call))
        except providers.ProviderFailure as exc:
            failure, reason = exc, exc.kind
        if not backup or reason not in switching.SWITCH_ON:
            raise refusal(failure)
        spare = await switching.check(state.redis, backup)
        if spare.skip:
            raise refusal(failure)

    model = state.catalogue[backup]
    try:
        reservation = await reserve(state, app, model, most, requests=0)
    except Refused as exc:
        # no room left for a second try, so report what went wrong with the first
        raise refusal(failure) if failure and exc.status == "limit_reached" else exc from None
    call.model, call.switched_from, call.switch_reason = backup, chat.model, reason
    left = state.settings.main_timeout + state.settings.backup_timeout - (call.provider_ms or 0) / 1000
    try:
        return JSONResponse(await attempt(state, model, {**payload, "model": backup}, left, reservation, spare, call))
    except providers.ProviderFailure as exc:
        raise refusal(exc) from None


def refusal(failure):
    http_status, message = providers.FAILURES[failure.kind]
    return Refused(http_status, failure.kind, message, failure.retry_after)


async def attempt(state, model, payload, seconds, reservation, health, call):
    """One call to one model: correct the limits, note the model's health, and pass on any ProviderFailure."""
    sent, failure = time.perf_counter(), None
    try:
        reply = await providers.call(state.http, state.providers[model.provider], payload, seconds)
    except providers.ProviderFailure as exc:
        failure = exc
    call.provider_ms = (call.provider_ms or 0) + ms_since(sent)
    await switching.report(state.redis, payload["model"], health, failure and failure.kind)
    if failure:
        if failure.kind not in providers.MAYBE_USED:
            await settle(state, reservation, 0, 0)
        raise failure
    used = providers.usage(reply)
    if used:
        call.prompt_tokens, call.completion_tokens = used
        call.cost_micros = model.cost_micros(*used)
        await settle(state, reservation, sum(used), call.cost_micros)
    return reply


def ms_since(start):
    return round((time.perf_counter() - start) * 1000)


async def record(state, app, call):
    """Save the call. If that fails the app still gets its reply, and the log says a record is missing."""
    total_ms = ms_since(call.started)
    log.info("call", extra={"app": app.name, "model": call.model, "status": call.status,
                            "http_status": call.http_status, "total_ms": total_ms, "provider_ms": call.provider_ms,
                            "switched_from": call.switched_from, "switch_reason": call.switch_reason})
    try:
        async with state.engine.begin() as conn:
            await records.save(conn, app_id=app.id, model=call.model, status=call.status,
                               http_status=call.http_status, prompt_tokens=call.prompt_tokens,
                               completion_tokens=call.completion_tokens, total_ms=total_ms,
                               provider_ms=call.provider_ms, switched=call.switched_from is not None,
                               switched_from=call.switched_from, switch_reason=call.switch_reason,
                               cost_usd=None if call.cost_micros is None else Decimal(call.cost_micros) / 1_000_000)
    except (SQLAlchemyError, OSError) as exc:
        log.warning("record not saved", extra={"app": app.name, "error_type": type(exc).__name__})


@router.post("/v1/chat/completions")
async def chat_completions(request: Request):
    state, call = request.app.state, Call()
    try:
        app = await find_app(state, request)
    except Refused as refused:
        return error_reply(refused)
    try:
        response = await run(state, app, request, call)
    except Refused as refused:
        call.status, call.http_status = refused.status, refused.http_status
        response = error_reply(refused)
    await record(state, app, call)
    return response
