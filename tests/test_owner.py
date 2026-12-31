"""Owner login: one account, a slow password hash, lockout, expiring sessions and CSRF tokens."""

import json
import re
from concurrent.futures import ThreadPoolExecutor

import httpx
import pytest
from conftest import EMAIL, PASSWORD, code, serve

from signalbox.admin import CommandError
from signalbox.app import PAGES, create_app
from signalbox.owner import NOBODY


def test_right_password_signs_in(owner, visitor):
    assert visitor().get("/api/session").status_code == 401
    me = owner.get("/api/session")
    assert me.status_code == 200 and me.json()["email"] == EMAIL


def test_wrong_email_and_wrong_password_look_the_same(sign_in):
    one, two = sign_in(password="wrong password 1"), sign_in(email="nobody@example.com")
    assert one.status_code == two.status_code == 401 and one.json() == two.json()


def test_only_hashes_are_stored(owner, database):
    stored = database.execute("SELECT password_hash FROM owners").fetchone()[0]
    assert stored.startswith("$argon2id$") and PASSWORD not in stored
    token = owner.cookies["signalbox_session"]
    assert token not in str(database.execute("SELECT * FROM sessions").fetchall())


def test_there_is_one_owner_and_no_signup(cli, owner_account, visitor, typed):
    typed("another long password")
    with pytest.raises(CommandError):
        cli("create-owner", "second@example.com")
    for path in ("/api/signup", "/api/register", "/api/owner"):
        assert visitor().post(path, json={}).status_code in (404, 405)


def test_short_password_is_refused(cli, database, typed):
    database.execute("DELETE FROM owners")
    typed("short")
    with pytest.raises(CommandError):
        cli("create-owner", EMAIL)


def test_five_wrong_passwords_lock_the_account(sign_in, database):
    assert [sign_in(password=f"wrong {i}").status_code for i in range(5)] == [401] * 5
    assert sign_in().status_code == 401
    database.execute("UPDATE owners SET locked_until = now() - interval '1 second'")
    assert sign_in().status_code == 200


def test_a_locked_login_looks_like_any_wrong_one(sign_in, monkeypatch):
    """Otherwise five tries would tell a stranger whether an email belongs to the owner."""
    nobody = sign_in(email="nobody@example.com")
    for i in range(5):
        sign_in(password=f"wrong {i}")
    checked = []
    monkeypatch.setattr("signalbox.owner.verify", lambda *a: checked.append(a[0]) or True)
    locked = sign_in()
    assert (locked.status_code, locked.json()) == (nobody.status_code, nobody.json())
    assert checked == [NOBODY]  # the same slow work, but never against the real password


def test_guesses_sent_together_cannot_pass_the_lock(sign_in, monkeypatch):
    checked = []
    real = __import__("signalbox.owner", fromlist=["x"]).verify
    monkeypatch.setattr("signalbox.owner.verify", lambda *a: checked.append(a[0]) or real(*a))
    with ThreadPoolExecutor(9) as pool:
        list(pool.map(lambda i: sign_in(password=f"wrong {i}"), range(9)))
    assert len([h for h in checked if h != NOBODY]) == 5


def test_a_good_login_clears_earlier_mistakes(sign_in):
    for _ in range(2):
        assert [sign_in(password="wrong").status_code for _ in range(3)] == [401] * 3
        assert sign_in().status_code == 200


def test_too_many_tries_from_one_address(sign_in, database):
    answers = []
    for _ in range(11):
        answers.append(sign_in(email="nobody@example.com").status_code)
    assert answers == [401] * 10 + [429]


def test_login_is_refused_when_tries_cannot_be_counted(owner_account, make_settings):
    with serve(create_app(make_settings(redis_url="redis://127.0.0.1:1"))) as url:
        r = httpx.post(f"{url}/api/login", json={"email": EMAIL, "password": PASSWORD}, timeout=10)
    assert r.status_code == 503


@pytest.mark.parametrize("env,secure", [("test", False), ("production", True)])
def test_cookie_is_locked_down(phone, make_settings, env, secure):
    changes = {"env": env, "groq_api_key": "k", "fake_base_url": ""} if secure else {}
    with serve(create_app(make_settings(**changes))) as url:
        cookie = httpx.post(f"{url}/api/login", json={"email": EMAIL, "password": PASSWORD,
                                                       "code": phone.code(1)}).headers["set-cookie"]
    assert "HttpOnly" in cookie and "SameSite=strict" in cookie and "Path=/" in cookie
    assert ("; Secure" in cookie) is secure and cookie.startswith("__Host-") is secure


def test_logout_ends_the_session_on_the_server(owner, visitor):
    token = owner.cookies["signalbox_session"]
    assert owner.post("/api/logout").status_code == 200
    assert visitor(cookies={"signalbox_session": token}).get("/api/session").status_code == 401


@pytest.mark.parametrize("change", ["expires_at = now() - interval '1 second'",
                                    "last_seen_at = now() - interval '61 minutes'"])
def test_sessions_expire(owner, database, change):
    database.execute(f"UPDATE sessions SET {change}")
    assert owner.get("/api/session").status_code == 401


def test_new_password_ends_every_session(owner, cli, typed, sign_in):
    typed("a different long password")
    cli("set-password")
    assert owner.get("/api/session").status_code == 401
    assert sign_in().status_code == 401 and sign_in(password="a different long password").status_code == 200


def test_changes_need_the_csrf_token(owner, new_app):
    path = f"/api/apps/{new_app().name}/keys"
    for headers in ({"X-CSRF-Token": ""}, {"X-CSRF-Token": "guess"}):
        r = owner.post(path, headers=headers)
        assert r.status_code == 403 and code(r) == "bad_csrf_token"
    assert owner.post("/api/logout", headers={"X-CSRF-Token": ""}).status_code == 403
    assert owner.post(path).status_code == 201


@pytest.mark.parametrize("origin", ["https://evil.example", "null"])
def test_other_sites_cannot_post(sign_in, owner, new_app, origin):
    assert sign_in(headers={"Origin": origin}).status_code == 403
    assert owner.post(f"/api/apps/{new_app().name}/keys", headers={"Origin": origin}).status_code == 403


def test_login_needs_json(owner_account, visitor):
    r = visitor().post("/api/login", content=json.dumps({"email": EMAIL, "password": PASSWORD}),
                       headers={"Content-Type": "text/plain"})
    assert r.status_code == 415


@pytest.mark.skipif(not PAGES.is_dir(), reason="the dashboard isn't built here")
def test_the_page_has_no_code_inside_it(signalbox_url):
    page = httpx.get(signalbox_url)
    assert page.status_code == 200 and "script-src 'self'" in page.headers["content-security-policy"]
    # the page rules block code and styles written inside the page, so there must be none
    assert re.findall(r"<script[^>]*>([^<]*)", page.text) == [""] and "<style" not in page.text
    assert httpx.get(f"{signalbox_url}/..%2fconfig.py").status_code == 404


def test_page_security_headers(signalbox_url):
    headers = httpx.get(f"{signalbox_url}/healthz").headers
    policy = dict(re.findall(r"([\w-]+) ([^;]+)", headers["content-security-policy"]))
    assert policy["default-src"] == "'none'" and policy["script-src"] == policy["style-src"] == "'self'"
    assert policy["frame-ancestors"] == "'none'" and "unsafe" not in headers["content-security-policy"]
    assert headers["x-frame-options"] == "DENY" and headers["referrer-policy"] == "no-referrer"
