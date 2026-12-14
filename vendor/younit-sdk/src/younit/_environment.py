"""Internal: the set of URLs the SDK talks to. Production is the default."""

from __future__ import annotations

from dataclasses import dataclass
from urllib.parse import urlsplit

from younit.config import _BASE_URL, _STREAMING_URL, _TOKEN_URL
from younit.exceptions import ConfigError

_LOOPBACK_HOSTS = frozenset({"localhost", "127.0.0.1"})


def _check_url(env_name: str, field: str, url: str) -> None:
    parts = urlsplit(url)
    host = parts.hostname
    if not host:
        raise ConfigError(f"Environment {env_name!r}: {field} has no host: {url!r}.")
    if parts.scheme == "https" or (parts.scheme == "http" and host in _LOOPBACK_HOSTS):
        return
    raise ConfigError(
        f"Environment {env_name!r}: {field} must use https "
        f"(http is only allowed for localhost and 127.0.0.1), got {url!r}."
    )


@dataclass(frozen=True)
class Environment:
    """API, token and streaming URLs for one deployment."""

    name: str
    api_base_url: str
    token_url: str
    streaming_url: str

    def __post_init__(self) -> None:
        for field in ("api_base_url", "token_url", "streaming_url"):
            _check_url(self.name, field, getattr(self, field))
        object.__setattr__(self, "api_base_url", self.api_base_url.rstrip("/"))


PRODUCTION = Environment("production", _BASE_URL, _TOKEN_URL, _STREAMING_URL)
