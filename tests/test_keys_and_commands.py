"""App keys and the owner's commands."""

import hashlib

import pytest
from conftest import code

from signalbox.admin import CommandError


def test_a_working_key_gets_a_reply(new_app):
    assert new_app().ask().status_code == 200


def test_wrong_or_missing_key_is_refused(new_app):
    app = new_app()
    for key in ("sbx_wrong", "sk-something", app.key + "x", app.key[:-1]):
        r = app.ask(key=key)
        assert r.status_code == 401 and code(r) == "invalid_key"
    assert app.records() == []


def test_a_key_made_under_the_old_name_still_works(new_app, database):
    app = new_app()
    old = "nzr_" + "a" * 43
    database.execute("UPDATE app_keys SET key_hash = %s WHERE app_id = %s",
                     (hashlib.sha256(old.encode()).hexdigest(), app.id))
    assert app.ask(key=old).status_code == 200


def test_revoked_key_stops_at_once_and_others_keep_working(new_app, cli):
    app = new_app()
    second = cli("create-key", app.name).splitlines()[0]
    assert "Revoked" in cli("revoke-key", app.key[:10])
    assert app.ask().status_code == 401
    assert app.ask(key=second).status_code == 200
    with pytest.raises(CommandError):
        cli("revoke-key", app.key[:10])


def test_only_the_hash_is_stored(new_app, database, cli):
    app = new_app()
    row = database.execute("SELECT key_hash, hint FROM app_keys WHERE app_id = %s", (app.id,)).fetchone()
    assert row == (hashlib.sha256(app.key.encode()).hexdigest(), app.key[:10])
    assert app.key not in cli("list") and app.key[:10] in cli("list")


@pytest.mark.parametrize("argv", [("create-app", "Bad Name", "--model=fake/ok"),
                                  ("create-app", "fine", "--model=unknown/model"),
                                  ("create-key", "nobody"), ("set-limits", "nobody", "--requests-per-day=5")])
def test_commands_explain_mistakes(cli, argv):
    with pytest.raises(CommandError):
        cli(*argv)


@pytest.mark.parametrize("value", ["0", "-5", "nan", "lots"])
def test_limits_must_be_positive_numbers(cli, new_app, value):
    with pytest.raises(SystemExit):
        cli("set-limits", new_app().name, f"--cost-per-day-usd={value}")


def test_the_same_name_twice_is_refused(cli, new_app):
    with pytest.raises(CommandError):
        cli("create-app", new_app().name, "--model=fake/ok")


def test_changed_limits_apply_to_the_next_call(cli, new_app):
    app = new_app(requests_per_day=1)
    assert [app.ask().status_code, app.ask().status_code] == [200, 429]
    cli("set-limits", app.name, "--requests-per-day=5")
    assert app.ask().status_code == 200


def test_delete_app_removes_everything_and_only_that_app(cli, new_app, database, counters):
    gone, kept = new_app(), new_app()
    gone.ask()
    kept.ask()
    database.execute("INSERT INTO daily_totals VALUES (%s, '2026-01-01', 'm', 1, 0, 0, 1, 1, 0, 1, 1)", (gone.id,))
    with pytest.raises(CommandError):
        cli("delete-app", gone.name)  # needs --confirm
    cli("delete-app", gone.name, "--confirm", gone.name)
    for table, column in (("apps", "id"), ("app_keys", "app_id"), ("call_records", "app_id"),
                          ("daily_totals", "app_id")):
        assert database.execute(f"SELECT count(*) FROM {table} WHERE {column} = %s", (gone.id,)).fetchone()[0] == 0
    assert list(counters.scan_iter(f"signalbox:{gone.id}:*")) == []
    assert gone.ask().status_code == 401
    assert kept.ask().status_code == 200 and len(kept.records()) == 2
