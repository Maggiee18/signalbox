"""App keys. A key is 256 random bits, shown once. Only its SHA 256 hash is stored.

A fast hash is right here because a random key can't be guessed. Passwords are different:
people choose them, so owner.py uses a slow hash for those.
"""

import hashlib
import secrets
import uuid

from sqlalchemy import func, insert, select, update

from signalbox.db import app_keys, apps

PREFIX = "sbx_"
OLD_PREFIX = "nzr_"  # keys made before the project was renamed still work


def hash_key(key):
    return hashlib.sha256(key.encode()).hexdigest()


async def create_key(conn, app_id, key_id=None):
    key = PREFIX + secrets.token_urlsafe(32)
    await conn.execute(insert(app_keys).values(id=key_id or uuid.uuid4(), app_id=app_id, hint=key[:10],
                                               key_hash=hash_key(key)))
    return key


async def revoke_key(conn, hint):
    """Turn off the key whose first characters are `hint`. Returns how many were turned off."""
    result = await conn.execute(update(app_keys).where(app_keys.c.hint == hint, app_keys.c.revoked_at.is_(None))
                                .values(revoked_at=func.now()))
    return result.rowcount


async def revoke_key_by_id(conn, app_id, key_id):
    """Turn off one key, only if it belongs to this app."""
    result = await conn.execute(update(app_keys).where(
        app_keys.c.id == key_id, app_keys.c.app_id == app_id, app_keys.c.revoked_at.is_(None))
        .values(revoked_at=func.now()))
    return result.rowcount


async def app_for_key(conn, key):
    """The app a working key belongs to, or None. The key is the only thing that decides the app."""
    if not key.startswith((PREFIX, OLD_PREFIX)) or len(key) > 100:
        return None
    query = select(apps).join(app_keys, app_keys.c.app_id == apps.c.id).where(
        app_keys.c.key_hash == hash_key(key), app_keys.c.revoked_at.is_(None))
    return (await conn.execute(query)).one_or_none()
