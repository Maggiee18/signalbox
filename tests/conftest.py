"""Starts real servers (Signalbox and the fake provider) against real PostgreSQL and Redis.

Set TEST_DATABASE_URL and TEST_REDIS_URL. Everything in that database is deleted first, so its name
must contain "test".
"""

import asyncio
import contextlib
import os
import re
import socket
import threading
import time
import uuid

import httpx
import psycopg
import pyotp
import pytest
import redis
import uvicorn
from alembic import command
from alembic.config import Config

from signalbox import admin, fake_provider
from signalbox.app import create_app
from signalbox.config import Settings

DATABASE_URL = os.environ.get("TEST_DATABASE_URL", "")
REDIS_URL = os.environ.get("TEST_REDIS_URL", "")
LOGIN_SECRET = "an invented secret, only for these tests"
if "test" not in DATABASE_URL.rsplit("/", 1)[-1] or not REDIS_URL:
    pytest.exit("Set TEST_REDIS_URL, and TEST_DATABASE_URL to a database with 'test' in its name.", 2)


def proxy_options(settings):
    """The real server's own choice of whose word to take about a visitor's address."""
    from signalbox.config import proxy_options
    return proxy_options(settings) if settings else {}


def free_port():
    with socket.socket() as s:
        s.bind(("127.0.0.1", 0))
        return s.getsockname()[1]


@contextlib.contextmanager
def serve(app):
    """Run an app on a real port in a background thread."""
    port = free_port()
    server = uvicorn.Server(uvicorn.Config(app, port=port, log_config=None, access_log=False,
                                           **proxy_options(getattr(app.state, "settings", None))))
    thread = threading.Thread(target=server.run, daemon=True)
    thread.start()
    while not server.started:
        assert thread.is_alive(), "the server didn't start"
        time.sleep(0.01)
    yield f"http://127.0.0.1:{port}"
    server.should_exit = server.force_exit = True  # don't wait for a fake call that is still sleeping
    thread.join(10)


@pytest.fixture(scope="session")
def database():
    with psycopg.connect(DATABASE_URL, autocommit=True) as conn:
        conn.execute("DROP SCHEMA public CASCADE")
        conn.execute("CREATE SCHEMA public")
        os.environ["DATABASE_URL"] = DATABASE_URL
        command.upgrade(Config("alembic.ini"), "head")
        yield conn


@pytest.fixture(scope="session")
def counters():
    store = redis.from_url(REDIS_URL, decode_responses=True)
    for key in store.scan_iter("signalbox:*"):
        store.delete(key)
    return store


@pytest.fixture(scope="session")
def fake():
    with serve(fake_provider.app) as url:
        yield f"{url}/v1"


@pytest.fixture(scope="session")
def make_settings(fake):
    def make(**changes):
        return Settings(**{"database_url": DATABASE_URL, "redis_url": REDIS_URL, "env": "test",
                           "login_secret": LOGIN_SECRET,
                           "fake_base_url": fake, "provider_timeout": 1.0, "main_timeout": 0.5, "backup_timeout": 0.5,
                           **changes})
    return make


@pytest.fixture(scope="session")
def signalbox_url(database, counters, make_settings):
    with serve(create_app(make_settings())) as url:
        yield url


@pytest.fixture
def cli(database, fake, monkeypatch):
    """Runs an owner command the way the terminal does."""
    for name, value in {"DATABASE_URL": DATABASE_URL, "REDIS_URL": REDIS_URL, "SIGNALBOX_ENV": "test",
                        "LOGIN_SECRET": LOGIN_SECRET,
                        "FAKE_BASE_URL": fake}.items():
        monkeypatch.setenv(name, value)
    return lambda *argv: asyncio.run(admin.main(argv))


class App:
    """One app with its own key, as LeadScout would be."""

    def __init__(self, cli, url, database, limits):
        self.name, self.url, self.database, self.cli = f"app-{uuid.uuid4().hex[:8]}", url, database, cli
        cli("create-app", self.name, *[f"--model=fake/{m}" for m in (
            "ok", "slow", "rate-limited", "broken", "echo-error", "retired", "bad-key", "redirect", "nonsense")],
            *[f"--{k.replace('_', '-')}={v}" for k, v in limits.items()])
        self.id = database.execute("SELECT id FROM apps WHERE name = %s", (self.name,)).fetchone()[0]
        self.key = cli("create-key", self.name).splitlines()[0]

    def spare(self, model="fake/backup"):
        """Approve a backup model."""
        self.cli("set-backup", self.name, model)
        return self

    def ask(self, text="hello", model="fake/ok", key=None, url=None, **fields):
        body = {"model": model, "messages": [{"role": "user", "content": text}], **fields}
        return httpx.post(f"{url or self.url}/v1/chat/completions", json=body, timeout=10,
                          headers={"Authorization": f"Bearer {key or self.key}"})

    def records(self):
        with self.database.cursor(row_factory=psycopg.rows.dict_row) as cur:
            return cur.execute("SELECT * FROM call_records WHERE app_id = %s ORDER BY created_at",
                               (self.id,)).fetchall()


@pytest.fixture
def new_app(cli, signalbox_url, database):
    return lambda **limits: App(cli, signalbox_url, database, limits)


def code(response):
    return response.json()["error"]["code"]


EMAIL, PASSWORD = "owner@example.com", "a long test password"


@pytest.fixture
def typed(monkeypatch):
    """Answers the hidden password prompt."""
    return lambda password: monkeypatch.setattr("getpass.getpass", lambda *_: password)


@pytest.fixture
def owner_account(cli, database, counters, typed):
    database.execute("DELETE FROM owners")
    for key in counters.scan_iter("signalbox:login:*"):
        counters.delete(key)
    typed(PASSWORD)
    cli("create-owner", EMAIL)


@pytest.fixture
def visitor(signalbox_url):
    """A browser that isn't signed in. Its Origin header is what a real page on this site would send."""
    clients = []

    def make(**kwargs):
        clients.append(httpx.Client(base_url=signalbox_url, headers={"Origin": signalbox_url}, timeout=10, **kwargs))
        return clients[-1]
    yield make
    for client in clients:
        client.close()


@pytest.fixture
def sign_in(owner_account, visitor):
    return lambda email=EMAIL, password=PASSWORD, headers=None, **more: visitor().post(
        "/api/login", json={"email": email, "password": password, **more}, headers=headers)


class Phone:
    """The owner's authenticator app. later=1 is the code it will show in 30 seconds."""

    def __init__(self, setup_key):
        self.setup_key = setup_key
        self.app = pyotp.TOTP(setup_key.replace(" ", ""))

    def code(self, later=0):
        return self.app.at(time.time() + 30 * later)


@pytest.fixture
def set_up_phone(cli, owner_account, monkeypatch):
    """Runs the setup command, and types the code that a phone would show for the key it prints."""
    def run(typed_code=None):
        phones = []

        def answer(prompt=""):
            phones.append(Phone(re.search(r"((?:[A-Z2-7]{4} ){7}[A-Z2-7]{4})", prompt)[1]))
            return typed_code or phones[0].code()
        monkeypatch.setattr("builtins.input", answer)
        cli("set-authenticator")
        return phones[0]
    return run


@pytest.fixture
def phone(set_up_phone):
    return set_up_phone()


@pytest.fixture
def owner(owner_account, visitor):
    """A signed in browser."""
    client = visitor()
    signed_in = client.post("/api/login", json={"email": EMAIL, "password": PASSWORD})
    client.headers["X-CSRF-Token"] = signed_in.json()["csrf_token"]
    return client
