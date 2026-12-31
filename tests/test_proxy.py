"""Behind the HTTPS server, sign in tries must be counted for the real visitor, who may lie about their address."""

import httpx
import pytest
from conftest import serve

from signalbox.app import create_app
from signalbox.config import ConfigError, Settings


def tries(url, addresses):
    return [httpx.post(f"{url}/api/login", json={"email": "nobody@example.com", "password": "wrong"},
                       headers={"X-Forwarded-For": a}).status_code for a in addresses]


def test_a_visitor_cannot_choose_their_address(owner_account, make_settings):
    with serve(create_app(make_settings())) as url:
        assert tries(url, [f"203.0.113.{i}" for i in range(11)]) == [401] * 10 + [429]


def test_each_visitor_behind_the_proxy_is_counted_alone(owner_account, make_settings):
    with serve(create_app(make_settings(trusted_proxy="127.0.0.1"))) as url:
        assert tries(url, ["203.0.113.1"] * 11) == [401] * 10 + [429]
        assert tries(url, ["203.0.113.2"]) == [401]


def test_an_address_made_up_in_front_of_the_real_one_is_ignored(owner_account, make_settings):
    with serve(create_app(make_settings(trusted_proxy="127.0.0.1"))) as url:
        assert tries(url, [f"198.51.100.{i}, 203.0.113.9" for i in range(11)]) == [401] * 10 + [429]


@pytest.mark.parametrize("anyone", ["*", "0.0.0.0/0", "172.29.77.0/24", "caddy"])
def test_only_one_exact_address_can_be_trusted(anyone):
    with pytest.raises(ConfigError):
        Settings.from_env({"DATABASE_URL": "postgresql://x", "REDIS_URL": "redis://x", "SIGNALBOX_ENV": "test",
                           "TRUSTED_PROXY": anyone})
