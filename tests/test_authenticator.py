"""The authenticator code: a second proof at sign in, from the owner's phone."""

from concurrent.futures import ThreadPoolExecutor

import httpx
import pytest
from conftest import EMAIL, PASSWORD, code, serve

from signalbox.admin import CommandError
from signalbox.app import create_app


def test_the_right_code_signs_in(phone, sign_in):
    assert sign_in(code=phone.code(1)).status_code == 200


def test_spaces_in_the_code_are_fine(phone, sign_in):
    now = phone.code(1)
    assert sign_in(code=f" {now[:3]} {now[3:]} ").status_code == 200


@pytest.mark.parametrize("wrong", ["", "000000x", "12345", "１２３４５６", "9" * 3000])
def test_a_wrong_code_is_refused(phone, sign_in, wrong):
    assert sign_in(code=wrong).status_code in (400, 401)


def test_leaving_the_code_out_is_refused(phone, sign_in):
    assert sign_in().status_code == 401


def test_an_old_or_future_code_is_refused(phone, sign_in):
    assert sign_in(code=phone.code(-3)).status_code == 401
    assert sign_in(code=phone.code(4)).status_code == 401


def test_a_code_works_once(phone, sign_in):
    used = phone.code(1)
    assert sign_in(code=used).status_code == 200
    assert sign_in(code=used).status_code == 401


def test_the_setup_code_cannot_be_used_again(phone, sign_in):
    assert sign_in(code=phone.code()).status_code == 401


def test_one_code_sent_many_times_together_works_once(phone, sign_in):
    used = phone.code(1)
    with ThreadPoolExecutor(4) as pool:
        answers = list(pool.map(lambda _: sign_in(code=used).status_code, range(4)))
    assert sorted(answers) == [200, 401, 401, 401]


def test_the_answer_does_not_say_which_part_was_wrong(phone, sign_in):
    bad_code = sign_in(code="000000")
    bad_password = sign_in(password="wrong password 1", code=phone.code(1))
    assert bad_code.status_code == bad_password.status_code == 401 and bad_code.json() == bad_password.json()


def test_five_wrong_codes_lock_the_login(phone, sign_in):
    assert [sign_in(code="000000").status_code for _ in range(5)] == [401] * 5
    locked = sign_in(code=phone.code(1))
    assert locked.status_code == 429 and code(locked) == "locked"


def test_the_code_alone_is_not_enough(phone, sign_in):
    assert sign_in(password="wrong password 1", code=phone.code(1)).status_code == 401


def test_the_setup_key_is_not_stored(phone, database):
    stored = str(database.execute("SELECT * FROM owners").fetchall())
    assert phone.setup_key.replace(" ", "") not in stored


def test_the_database_alone_cannot_make_codes(phone, make_settings):
    """A stolen database or backup is useless without LOGIN_SECRET, which is only on the server."""
    with serve(create_app(make_settings(login_secret="a different invented secret, just as long"))) as url:
        r = httpx.post(f"{url}/api/login", json={"email": EMAIL, "password": PASSWORD, "code": phone.code(1)})
    assert r.status_code == 401


def test_a_public_server_needs_the_authenticator(owner_account, make_settings):
    with serve(create_app(make_settings(env="production", groq_api_key="k", fake_base_url=""))) as url:
        r = httpx.post(f"{url}/api/login", json={"email": EMAIL, "password": PASSWORD})
    assert r.status_code == 403 and code(r) == "no_authenticator"


def test_a_wrong_code_at_setup_changes_nothing(set_up_phone, sign_in):
    with pytest.raises(CommandError):
        set_up_phone("000000")
    assert sign_in().status_code == 200  # still without a code, as before


def test_a_new_phone_replaces_the_old_one_and_signs_out_everyone(phone, set_up_phone, sign_in, visitor):
    old = sign_in(code=phone.code(1))
    new = set_up_phone()
    assert visitor(cookies=dict(old.cookies)).get("/api/session").status_code == 401
    assert sign_in(code=phone.code(1)).status_code == 401
    assert sign_in(code=new.code(1)).status_code == 200


def test_a_new_password_keeps_the_authenticator(phone, cli, typed, sign_in):
    typed("a different long password")
    cli("set-password")
    assert sign_in(password="a different long password").status_code == 401
    assert sign_in(password="a different long password", code=phone.code(1)).status_code == 200


def test_setup_needs_the_login_secret(owner_account, cli, monkeypatch):
    monkeypatch.setenv("LOGIN_SECRET", "")
    with pytest.raises(CommandError):
        cli("set-authenticator")
