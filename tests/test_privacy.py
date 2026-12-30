"""Plants invented personal details everywhere text can enter, then searches every log line, table and counter."""

import os
import subprocess
import sys
import time

import httpx
import pytest
from conftest import DATABASE_URL, REDIS_URL, free_port

PLANTED = ["9876501234", "planted.person@example.com", "Zebediah Quillfeather"]
TEXT = "echo: " + " ".join(PLANTED)


@pytest.fixture
def real_process(database, counters, fake, tmp_path):
    """Signalbox as it runs for real, with everything it prints saved to a file."""
    port, output = free_port(), tmp_path / "output.log"
    env = {**os.environ, "DATABASE_URL": DATABASE_URL, "REDIS_URL": REDIS_URL, "SIGNALBOX_ENV": "test",
           "FAKE_BASE_URL": fake, "PORT": str(port), "PROVIDER_TIMEOUT": "1"}
    with output.open("w") as out:
        process = subprocess.Popen([sys.executable, "-m", "signalbox"], env=env, stdout=out, stderr=subprocess.STDOUT)
        url = f"http://127.0.0.1:{port}"
        for _ in range(100):
            try:
                httpx.get(f"{url}/healthz")
                break
            except httpx.TransportError:
                time.sleep(0.1)
        yield url, output
        process.terminate()
        process.wait(10)


def test_no_planted_detail_or_key_is_kept_anywhere(real_process, new_app, database, counters):
    url, output = real_process
    app = new_app(requests_per_minute=100)
    reply = app.ask(TEXT, url=url)
    assert all(p in reply.json()["choices"][0]["message"]["content"] for p in PLANTED)  # the details did pass through
    for model in ("slow", "broken", "echo-error", "retired", "nonsense"):
        app.ask(TEXT, model=f"fake/{model}", url=url)
    app.spare()
    for model in ("broken", "retired", "nonsense"):  # answered by the backup
        assert app.ask(TEXT, model=f"fake/{model}", url=url).status_code == 200
    app.ask(TEXT, model=TEXT, url=url)          # as a model name
    app.ask(TEXT, url=url, **{TEXT: TEXT})      # as a field name
    app.ask(TEXT, url=url, temperature=TEXT)    # as a wrong value
    app.ask(TEXT, url=url, key="sbx_" + PLANTED[0])
    headers = {"Authorization": f"Bearer {app.key}"}
    httpx.get(f"{url}/{PLANTED[0]}", params={"q": TEXT}, headers=headers)
    httpx.post(f"{url}/v1/chat/completions", params={"q": TEXT}, content=TEXT, headers=headers)

    kept = output.read_text()
    assert kept.count('"event": "call"') >= 9  # logging was on, so silence isn't what passes this test
    tables = [t for (t,) in database.execute("SELECT tablename FROM pg_tables WHERE schemaname = 'public'").fetchall()]
    kept += "".join(str(database.execute(f'SELECT t::text FROM "{t}" t').fetchall()) for t in tables)
    for key in counters.scan_iter("*"):
        read = {"zset": lambda k: counters.zrange(k, 0, -1), "hash": counters.hgetall, "string": counters.get}
        kept += key + str(read[counters.type(key)](key))
    for secret in [*PLANTED, *PLANTED[2].split(), app.key]:
        assert secret not in kept


def test_a_crash_is_logged_without_its_text(capsys):
    import logging

    from signalbox import logs
    root = logging.getLogger()
    before = root.handlers[:], root.level
    try:
        logs.configure()
        try:
            raise ValueError(TEXT)
        except ValueError:
            logging.getLogger("signalbox.test").exception("crashed")
            logging.getLogger("some.library").error(f"bad input {TEXT}")
            logging.getLogger("uvicorn.error").error("odd value %s", TEXT)
    finally:
        root.handlers[:], root.level = before
    printed = capsys.readouterr().out
    assert "ValueError" in printed and "test_privacy.py" in printed
    assert not any(p in printed for p in PLANTED)
