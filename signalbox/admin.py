"""Owner commands. Run them on the server: python -m signalbox.admin --help"""

import argparse
import asyncio
import getpass
import re
import sys
import uuid
from decimal import Decimal

from sqlalchemy import insert, select, update
from sqlalchemy.exc import IntegrityError

from signalbox import authenticator, keys, limits, owner, providers, records, switching
from signalbox.app import make_redis
from signalbox.catalogue import GROQ_MODELS, catalogue
from signalbox.config import ConfigError, Settings
from signalbox.db import app_keys, apps, make_engine, owners

# The first three match the figures in Groq's rate limit table on 29 December 2026.
DEFAULT_LIMITS = {"requests_per_minute": 10, "requests_per_day": 100, "tokens_per_day": 200_000,
                  "cost_per_day_usd": Decimal("1"), "max_input_chars": 20_000}


class CommandError(Exception):
    pass


async def find(conn, name):
    row = (await conn.execute(select(apps).where(apps.c.name == name))).one_or_none()
    if not row:
        raise CommandError(f"There is no app called {name}.")
    return row


def check_known(models, known):
    unknown = [m for m in models if m not in known]
    if unknown:
        raise CommandError(f"Unknown model: {unknown[0]}. Known: {', '.join(known)}.")


async def check_model(settings, name):
    """One tiny call with invented text, to see what the provider really says about a model."""
    provider = "groq" if name in GROQ_MODELS or not name.startswith("fake/") else "fake"
    found = providers.providers(settings).get(provider)
    if not found:
        raise CommandError("The fake provider isn't switched on.")
    payload = {"model": name, "messages": [{"role": "user", "content": "Say hello."}], "max_tokens": 200}
    async with providers.make_client() as client:
        try:
            await providers.call(client, found, payload, settings.provider_timeout)
        except providers.ProviderFailure as exc:
            would = "switch to the backup" if exc.kind in switching.SWITCH_ON else "return the error without switching"
            return f"{name} failed: {exc.kind} ({exc.seen or 'no reply'}). Signalbox would {would}."
    return f"{name} answered."


async def create_app(conn, name, models, known, **chosen):
    if not re.fullmatch(r"[a-z0-9][a-z0-9-]{0,39}", name):
        raise CommandError("Use lowercase letters, numbers and hyphens for the name.")
    check_known(models, known)
    app_id = uuid.uuid4()
    try:
        await conn.execute(insert(apps).values(id=app_id, name=name, models=models, **{**DEFAULT_LIMITS, **chosen}))
    except IntegrityError:
        raise CommandError(f"An app called {name} already exists.") from None
    return app_id


def new_password():
    """Asked for with hidden typing, so it never lands in the terminal's history."""
    password = getpass.getpass(f"New password, at least {owner.SHORTEST_PASSWORD} characters: ")
    if not owner.SHORTEST_PASSWORD <= len(password) <= owner.LONGEST_PASSWORD:
        raise CommandError(f"Use {owner.SHORTEST_PASSWORD} to {owner.LONGEST_PASSWORD} characters.")
    if getpass.getpass("Type it again: ") != password:
        raise CommandError("The two passwords are different.")
    return password


async def set_authenticator(conn, settings):
    """Nothing is saved until the phone shows a right code, so a typing mistake can't lock the owner out."""
    if not (await conn.execute(select(owners.c.id))).one_or_none():
        raise CommandError("There is no owner yet. Use: create-owner")
    if not settings.login_secret:
        raise CommandError("Add a LOGIN_SECRET to .env first, then restart Signalbox.")
    salt = authenticator.new_salt()
    key = authenticator.in_fours(authenticator.setup_key(settings.login_secret, salt))
    code = await asyncio.to_thread(input, (
        f"In your authenticator app, choose to enter a setup key and type this one:\n\n  {key}\n\n"
        "Keep it private. Now type the 6 digit code the app shows: "))
    step = authenticator.matching_step(settings.login_secret, salt, code)
    if step is None:
        raise CommandError("That code isn't right, so nothing was changed. Check your phone's clock and try again.")
    await owner.set_authenticator(conn, salt, step)
    return "Set up the authenticator and signed out every browser. Your next sign in needs a new code."


async def command(args, conn, redis, settings):
    chosen = {k: getattr(args, k) for k in DEFAULT_LIMITS if getattr(args, k, None) is not None}
    if args.command == "create-app":
        await create_app(conn, args.name, args.model, catalogue(settings), **chosen)
        return f"Created {args.name}. Next: create-key {args.name}"
    if args.command == "set-limits":
        app = await find(conn, args.name)
        if not chosen:
            raise CommandError("Give at least one limit to change.")
        await conn.execute(update(apps).where(apps.c.id == app.id).values(**chosen))
        return f"Updated {args.name}."
    if args.command == "set-models":
        app = await find(conn, args.name)
        check_known(args.model, catalogue(settings))
        await conn.execute(update(apps).where(apps.c.id == app.id).values(models=args.model))
        return f"{args.name} may now ask for: {', '.join(args.model)}."
    if args.command == "set-backup":
        app = await find(conn, args.name)
        model = None if args.model == "none" else args.model
        if model is not None:
            check_known([model], catalogue(settings))
        await conn.execute(update(apps).where(apps.c.id == app.id).values(backup_model=model))
        return f"{args.name} now switches to {model} when its model fails." if model else f"{args.name} never switches."
    if args.command == "check-model":
        return await check_model(settings, args.model)
    if args.command == "create-key":
        key = await keys.create_key(conn, (await find(conn, args.name)).id)
        return f"{key}\nCopy it now. Only a hash is saved, so it can't be shown again."
    if args.command == "revoke-key":
        if not await keys.revoke_key(conn, args.hint):
            raise CommandError("No working key starts with that.")
        return "Revoked. It stops working from the next call."
    if args.command == "list":
        rows = await conn.execute(select(apps.c.name, apps.c.models, apps.c.backup_model, app_keys.c.hint,
                                         app_keys.c.revoked_at)
                                  .outerjoin(app_keys, app_keys.c.app_id == apps.c.id).order_by(apps.c.name))
        return "\n".join(f"{r.name}  {', '.join(r.models)}  backup {r.backup_model or 'none'}  key {r.hint or 'none'}"
                         f"{' (revoked)' if r.revoked_at else ''}" for r in rows) or "No apps yet."
    if args.command == "delete-app":
        app = await find(conn, args.name)
        if args.confirm != args.name:
            raise CommandError(f"This deletes everything for {args.name}. To go ahead add: --confirm {args.name}")
        await records.delete_app(conn, app.id)
        await limits.forget(redis, app.id)
        return f"Deleted {args.name}, its keys, records, totals and counters."
    if args.command == "create-owner":
        if not re.fullmatch(r"[^@\s]+@[^@\s]+", args.email):
            raise CommandError("That isn't an email address.")
        try:
            await owner.create(conn, args.email, new_password())
        except IntegrityError:
            raise CommandError("There is already an owner. To change the password use: set-password") from None
        return "Created the owner. You can sign in now."
    if args.command == "set-password":
        if not await owner.set_password(conn, new_password()):
            raise CommandError("There is no owner yet. Use: create-owner")
        return "Changed the password and signed out every browser."
    if args.command == "set-authenticator":
        return await set_authenticator(conn, settings)
    if args.command == "clean-up":
        return f"Rolled up and deleted {await records.clean_up(conn)} old records."
    raise CommandError("Unknown command.")


def parser():
    def positive(kind):
        def convert(value):
            try:
                number = kind(value)
                if 0 < number < 10**6 * (1000 if kind is int else 1):
                    return number
            except ArithmeticError:
                pass
            raise ValueError
        return convert

    root = argparse.ArgumentParser(prog="python -m signalbox.admin")
    sub = root.add_subparsers(dest="command", required=True)
    for name, about in (("create-app", "add an app"), ("set-limits", "change an app's limits"),
                        ("create-key", "make a key for an app"), ("delete-app", "delete an app and all its data")):
        p = sub.add_parser(name, help=about)
        p.add_argument("name")
        if name in ("create-app", "set-limits"):
            for limit, default in DEFAULT_LIMITS.items():
                p.add_argument("--" + limit.replace("_", "-"), type=positive(type(default)))
        if name == "create-app":
            p.add_argument("--model", action="append", required=True, help="an approved model; repeat for more")
        if name == "delete-app":
            p.add_argument("--confirm", help="type the app's name again")
    p = sub.add_parser("set-models", help="replace the models an app may ask for")
    p.add_argument("name")
    p.add_argument("--model", action="append", required=True, help="an approved model; repeat for more")
    p = sub.add_parser("set-backup", help="approve a backup model for when an app's model fails")
    p.add_argument("name")
    p.add_argument("model", help="a model name, or none")
    p = sub.add_parser("check-model", help="make one small real call to a model and show how it fails")
    p.add_argument("model")
    sub.add_parser("revoke-key", help="turn a key off").add_argument("hint", help="the key's first 10 characters")
    sub.add_parser("create-owner", help="make the one login for the dashboard").add_argument("email")
    sub.add_parser("set-password", help="change the owner's password, unlock it and sign out every browser")
    sub.add_parser("set-authenticator", help="set up the phone app for sign in codes, or replace a lost phone")
    sub.add_parser("list", help="show apps and keys")
    sub.add_parser("clean-up", help="roll up and delete records older than 30 days")
    return root


async def main(argv=None):
    args = parser().parse_args(argv)
    settings = Settings.from_env()
    engine, redis = make_engine(settings.database_url), make_redis(settings.redis_url)
    try:
        async with engine.begin() as conn:
            return await command(args, conn, redis, settings)
    finally:
        await redis.aclose()
        await engine.dispose()


if __name__ == "__main__":
    try:
        print(asyncio.run(main()))
    except (CommandError, ConfigError) as problem:
        sys.exit(str(problem))
