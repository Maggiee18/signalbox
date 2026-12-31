"""Settings, read once from the server environment. Nothing here can be set by a request."""

import ipaddress
import os
from dataclasses import dataclass, field

from signalbox.authenticator import SHORTEST_SECRET

GROQ_BASE_URL = "https://api.groq.com/openai/v1"


class ConfigError(Exception):
    """A setting is missing or unsafe, so Signalbox must not start."""


@dataclass(frozen=True)
class Settings:
    database_url: str = field(repr=False)  # holds a password
    redis_url: str = field(repr=False)
    env: str = "production"
    groq_api_key: str = field(default="", repr=False)
    login_secret: str = field(default="", repr=False)  # needed to check authenticator codes
    fake_base_url: str = ""            # the pretend provider, for tests and local trials only
    trusted_proxy: str = ""            # the HTTPS server's exact address; only it may say who a visitor is
    provider_timeout: float = 18.0     # seconds; LeadScout gives up at 20
    main_timeout: float = 10.0         # when a backup is waiting, the main model gets less time
    backup_timeout: float = 7.0        # plus whatever the main model didn't use
    max_body_bytes: int = 262_144
    max_output_tokens: int = 4096
    default_output_tokens: int = 1024  # used when the app doesn't send max_tokens

    @classmethod
    def from_env(cls, env=os.environ):
        def need(name):
            value = env.get(name, "")
            if not value:
                raise ConfigError(f"{name} is not set")
            return value

        settings = cls(
            database_url=need("DATABASE_URL"),
            redis_url=need("REDIS_URL"),
            env=env.get("SIGNALBOX_ENV") or "production",
            groq_api_key=env.get("GROQ_API_KEY", ""),
            login_secret=env.get("LOGIN_SECRET", ""),
            fake_base_url=env.get("FAKE_BASE_URL", ""),
            trusted_proxy=env.get("TRUSTED_PROXY", ""),
            provider_timeout=float(env.get("PROVIDER_TIMEOUT") or 18),
        )
        settings.check()
        return settings

    def check(self):
        if self.env not in ("production", "development", "test"):
            raise ConfigError("SIGNALBOX_ENV must be production, development or test")
        if self.trusted_proxy:
            try:
                ipaddress.ip_address(self.trusted_proxy)
            except ValueError:
                raise ConfigError("TRUSTED_PROXY must be one exact address") from None
        if self.login_secret and len(self.login_secret) < SHORTEST_SECRET:
            raise ConfigError(f"LOGIN_SECRET must have at least {SHORTEST_SECRET} characters")
        if self.env == "production":
            if not self.login_secret:
                raise ConfigError("LOGIN_SECRET is not set")
            if self.fake_base_url:
                raise ConfigError("FAKE_BASE_URL can't be used in production")
            if not self.groq_api_key:
                raise ConfigError("GROQ_API_KEY is not set")


def proxy_options(settings):
    """Whose word to take about a visitor's address. Without this uvicorn would believe any program on this
    computer, and a visitor could dodge the sign in limit by making up a new address for each try."""
    return {"proxy_headers": bool(settings.trusted_proxy), "forwarded_allow_ips": settings.trusted_proxy or None}
