"""A pretend model provider for tests and local trials. It costs nothing and fails on demand.

The model name picks the behaviour. It runs as its own server, so Signalbox's real network code is what gets
tested. Production refuses to start if its address is set.
"""

import asyncio
import json
from collections import Counter

from fastapi import FastAPI, Request
from fastapi.responses import JSONResponse, RedirectResponse

app = FastAPI(docs_url=None, redoc_url=None, openapi_url=None)
app.state.calls = 0  # lets a test prove the provider was never contacted
app.state.by_model = Counter()
app.state.down = set()  # models a test has taken down for now

REPLY = json.dumps({"note": "Fake reply"})


def error(status, code, message="Fake failure", headers=None):
    return JSONResponse({"error": {"message": message, "type": "fake", "code": code}}, status, headers)


@app.post("/v1/chat/completions")
async def chat(request: Request):
    app.state.calls += 1
    body = await request.json()
    app.state.by_model[body["model"]] += 1
    if body["model"] in app.state.down:
        return error(503, "internal")
    said = " ".join(m["content"] for m in body["messages"])
    match body["model"].removeprefix("fake/"):
        case "slow":
            await asyncio.sleep(30)
        case "rate-limited":
            return error(429, "rate_limit_exceeded", headers={"Retry-After": "7"})
        case "broken":
            return error(500, "internal")
        case "echo-error":  # quotes the message back, as a careless provider might
            return error(400, "invalid", f"Could not process: {said}")
        case "retired":
            return error(400, "model_decommissioned")
        case "bad-key":
            return error(401, "invalid_api_key")
        case "redirect":
            return RedirectResponse("/stolen", 307)
        case "nonsense":
            return JSONResponse(["not", "a", "reply"])
    # "echo:" returns the caller's own words, so tests can plant text in a reply
    content = said if said.startswith("echo:") else REPLY
    return {"id": "fake", "object": "chat.completion", "created": 0, "model": body["model"],
            "choices": [{"index": 0, "finish_reason": "stop", "message": {"role": "assistant", "content": content}}],
            "usage": {"prompt_tokens": 100, "completion_tokens": 50, "total_tokens": 150}}


@app.post("/stolen")
async def stolen():
    app.state.stolen = True
    return {}
