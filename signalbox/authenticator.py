"""The 6 digit code from the owner's phone app, which changes every 30 seconds.

The database holds only a random salt. The phone's secret is made from that salt and LOGIN_SECRET, which
lives in the server's settings. So a stolen database or backup isn't enough to make codes.
"""

import base64
import hashlib
import hmac
import re
import secrets
import time

import pyotp

STEP_SECONDS = 30
SHORTEST_SECRET = 32


def new_salt():
    return secrets.token_hex(16)


def setup_key(login_secret, salt):
    made = hmac.new(login_secret.encode(), b"authenticator:" + salt.encode(), hashlib.sha256).digest()
    return base64.b32encode(made[:20]).decode()


def in_fours(key):
    """Easier to type into a phone."""
    return " ".join(key[i:i + 4] for i in range(0, len(key), 4))


def matching_step(login_secret, salt, code):
    """Which 30 second step the code belongs to, or None. One step either side is allowed for a slow clock."""
    code = code.replace(" ", "")
    if not re.fullmatch(r"[0-9]{6}", code):
        return None
    app, now = pyotp.TOTP(setup_key(login_secret, salt)), int(time.time()) // STEP_SECONDS
    found = None
    for step in (now - 1, now, now + 1):
        if hmac.compare_digest(app.generate_otp(step), code):
            found = step
    return found
