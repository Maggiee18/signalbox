"""The owner's login. One account, made by a command on the server. There is no signup page.

Passwords use Argon2id, which is slow and needs a lot of memory on purpose, so a stolen hash is expensive
to guess. Session tokens are 256 random bits, so a fast hash is enough for those.
"""

import asyncio
import hashlib
import hmac
import secrets
import uuid
from typing import Annotated
from urllib.parse import urlsplit

from argon2 import PasswordHasher
from argon2.exceptions import Argon2Error, InvalidHashError
from fastapi import APIRouter, Depends, Request
from fastapi.responses import JSONResponse
from pydantic import BaseModel, ConfigDict, ValidationError
from redis.exceptions import RedisError
from sqlalchemy import delete, insert, text, update

from signalbox import authenticator
from signalbox.db import owners, sessions
from signalbox.gateway import Refused, read_body

router = APIRouter(prefix="/api")

SHORTEST_PASSWORD, LONGEST_PASSWORD = 12, 128
TRIES_BEFORE_LOCK, LOCK_MINUTES = 5, 15
TRIES_PER_MINUTE = 10  # from one address
SESSION_HOURS, IDLE_MINUTES = 12, 60

hasher = PasswordHasher()  # Argon2id with the library's recommended cost
# Checked when the email is unknown, so both kinds of wrong answer take the same time.
NOBODY = hasher.hash(secrets.token_urlsafe(32))

# Counts the try before the password is checked, in one step. Guesses sent together can't all slip past.
COUNT_TRY = text("""
UPDATE owners SET
    failed_logins = CASE WHEN locked_until IS NULL THEN failed_logins + 1 ELSE 1 END,
    locked_until = CASE WHEN locked_until IS NULL AND failed_logins + 1 >= :tries
                        THEN now() + make_interval(mins => :minutes) END
WHERE email = :email AND (locked_until IS NULL OR locked_until <= now())
RETURNING id, password_hash, code_salt
""")

# Uses up the code in the same step that clears the mistakes, so one code can't sign in twice.
FINISH_LOGIN = text("""
UPDATE owners SET failed_logins = 0, locked_until = NULL, code_step = COALESCE(CAST(:step AS bigint), code_step)
WHERE id = :id AND code_salt IS NOT DISTINCT FROM CAST(:salt AS text)
  AND (CAST(:step AS bigint) IS NULL OR code_step IS NULL OR code_step < CAST(:step AS bigint))
""")

FIND_SESSION = text("""
SELECT o.email, s.last_seen_at < now() - interval '1 minute' AS stale
FROM sessions s JOIN owners o ON o.id = s.owner_id
WHERE s.token_hash = :token_hash AND s.expires_at > now()
  AND s.last_seen_at > now() - make_interval(mins => :idle)
""")


class Login(BaseModel):
    model_config = ConfigDict(extra="forbid", strict=True, hide_input_in_errors=True)
    email: str
    password: str
    code: str = ""


def verify(password_hash, password):
    try:
        return hasher.verify(password_hash, password)
    except (Argon2Error, InvalidHashError):
        return False


async def create(conn, email, password):
    await conn.execute(insert(owners).values(id=uuid.uuid4(), email=email.lower(), password_hash=hasher.hash(password)))


async def set_password(conn, password):
    """Also unlocks the account and ends every session. Returns 0 if there is no owner."""
    await conn.execute(delete(sessions))
    changed = await conn.execute(update(owners).values(password_hash=hasher.hash(password), failed_logins=0,
                                                       locked_until=None))
    return changed.rowcount


async def set_authenticator(conn, salt, step):
    """Replaces any earlier phone and ends every session. The code typed at setup is already used up."""
    await conn.execute(delete(sessions))
    await conn.execute(update(owners).values(code_salt=salt, code_step=step))


def token_hash(token):
    return hashlib.sha256(token.encode()).hexdigest()


def csrf_token(token):
    """Made from the session token, so there is nothing extra to store. Another site can't read either one."""
    return hmac.new(token.encode(), b"csrf", hashlib.sha256).hexdigest()


def cookie_name(settings):
    # Browsers accept a __Host- cookie only over HTTPS and only from this exact host
    return "__Host-signalbox_session" if settings.env == "production" else "signalbox_session"


def check_origin(request):
    """Browsers say which site sent a change. Only pages served by Signalbox itself may make one."""
    origin = request.headers.get("origin")
    if origin is not None and urlsplit(origin).netloc != request.headers.get("host"):
        raise Refused(403, "wrong_site", "That request came from another site.")


async def count_address(state, address):
    key = f"signalbox:login:{address}"
    try:
        async with state.redis.pipeline(transaction=True) as pipe:
            pipe.set(key, 0, ex=60, nx=True)
            pipe.incr(key)
            tries = (await pipe.execute())[1]
    except (RedisError, OSError):
        raise Refused(503, "limits_unavailable", "Signalbox can't count sign in tries right now.") from None
    if tries > TRIES_PER_MINUTE:
        raise Refused(429, "too_many_tries", "Too many tries. Wait a minute.", 60)


@router.post("/login")
async def login(request: Request):
    check_origin(request)
    if request.headers.get("content-type", "").split(";")[0].strip() != "application/json":
        raise Refused(415, "invalid_request", "Send JSON.")
    try:
        sent = Login.model_validate_json(await read_body(request, 4096))
    except ValidationError:
        raise Refused(400, "invalid_request", "Send an email and a password.") from None
    state = request.app.state
    await count_address(state, request.client.host)

    email = sent.email.strip().lower()
    async with state.engine.begin() as conn:  # saved before the password is checked
        found = (await conn.execute(COUNT_TRY, {"email": email, "tries": TRIES_BEFORE_LOCK,
                                                "minutes": LOCK_MINUTES})).one_or_none()
        known = found or (await conn.execute(owners.select().where(owners.c.email == email))).one_or_none()
    if known and not found:
        raise Refused(429, "locked", f"Too many wrong passwords. Try again in {LOCK_MINUTES} minutes.",
                      LOCK_MINUTES * 60)
    right = len(sent.password) <= LONGEST_PASSWORD and await asyncio.to_thread(
        verify, found.password_hash if found else NOBODY, sent.password)
    # One answer for every mistake, so nobody learns that they guessed the password
    wrong = Refused(401, "wrong_login", "Wrong email, password or code.")
    if not (found and right):
        raise wrong
    step = None
    if found.code_salt:
        if not state.settings.login_secret:
            raise Refused(503, "login_unavailable", "LOGIN_SECRET is missing from the server's settings.")
        step = authenticator.matching_step(state.settings.login_secret, found.code_salt, sent.code)
        if step is None:
            raise wrong
    elif state.settings.env == "production":
        raise Refused(403, "no_authenticator", "Set up an authenticator app first, with the set-authenticator "
                                               "command on the server.")

    token = secrets.token_urlsafe(32)
    async with state.engine.begin() as conn:
        finished = await conn.execute(FINISH_LOGIN, {"id": found.id, "salt": found.code_salt, "step": step})
        if not finished.rowcount:
            raise wrong
        await conn.execute(text("DELETE FROM sessions WHERE expires_at < now()"))
        await conn.execute(text("INSERT INTO sessions (token_hash, owner_id, expires_at) "
                                "VALUES (:token_hash, :owner_id, now() + make_interval(hours => :hours))"),
                           {"token_hash": token_hash(token), "owner_id": found.id, "hours": SESSION_HOURS})
    reply = JSONResponse({"email": email, "csrf_token": csrf_token(token)})
    reply.set_cookie(cookie_name(state.settings), token, max_age=SESSION_HOURS * 3600, httponly=True,
                     samesite="strict", secure=state.settings.env == "production")
    return reply


async def signed_in(request: Request):
    """Every dashboard route depends on this. It returns the session, or refuses."""
    token = request.cookies.get(cookie_name(request.app.state.settings), "")
    async with request.app.state.engine.begin() as conn:
        found = (await conn.execute(FIND_SESSION, {"token_hash": token_hash(token),
                                                   "idle": IDLE_MINUTES})).one_or_none()
        if not found:
            raise Refused(401, "signed_out", "Sign in first.")
        if found.stale:
            await conn.execute(text("UPDATE sessions SET last_seen_at = now() WHERE token_hash = :h"),
                               {"h": token_hash(token)})
    return {"email": found.email, "csrf_token": csrf_token(token), "token_hash": token_hash(token)}


Session = Annotated[dict, Depends(signed_in)]


async def may_change(request: Request, session: Session):
    """For every route that changes something: signed in, from our own page, with the CSRF token."""
    check_origin(request)
    if not hmac.compare_digest(request.headers.get("x-csrf-token", "").encode(), session["csrf_token"].encode()):
        raise Refused(403, "bad_csrf_token", "Reload the page and try again.")
    return session


ChangingSession = Annotated[dict, Depends(may_change)]


@router.get("/session")
async def session(session: Session):
    return {"email": session["email"], "csrf_token": session["csrf_token"]}


@router.post("/logout")
async def logout(request: Request, session: ChangingSession):
    async with request.app.state.engine.begin() as conn:
        await conn.execute(delete(sessions).where(sessions.c.token_hash == session["token_hash"]))
    reply = JSONResponse({"signed_out": True})
    reply.delete_cookie(cookie_name(request.app.state.settings), httponly=True, samesite="strict",
                        secure=request.app.state.settings.env == "production")
    return reply
