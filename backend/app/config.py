"""Settings, read from environment variables only (CLAUDE.md: no secrets in the repository)."""

from pathlib import Path
from typing import Self
from urllib.parse import urlsplit

from pydantic import Field, SecretStr, model_validator
from pydantic_settings import BaseSettings, SettingsConfigDict
from sqlalchemy import URL, make_url

_LOCAL_HOSTS = {"localhost", "127.0.0.1", "::1"}
_DEFAULT_PORTS = {"http": 80, "https": 443}


def origin_of(url: str) -> str:
    """The origin of a URL, spelled the way browsers send it in the `Origin` header."""
    parts = urlsplit(url.strip())
    if parts.scheme not in _DEFAULT_PORTS or not parts.hostname:
        raise ValueError(f"not an http(s) address: {url!r}")
    host = f"[{parts.hostname}]" if ":" in parts.hostname else parts.hostname
    if parts.port is None or parts.port == _DEFAULT_PORTS[parts.scheme]:
        return f"{parts.scheme}://{host}"
    return f"{parts.scheme}://{host}:{parts.port}"


def login_origin(url: str) -> str:
    """The origin of an address where people can log in. Browsers drop the login cookie (Secure)
    on plain http, except on localhost."""
    origin = origin_of(url)
    parts = urlsplit(origin)
    if parts.scheme == "http" and parts.hostname not in _LOCAL_HOSTS:
        raise ValueError(f"{origin} must use https; http is only for localhost")
    return origin


class DatabaseSettings(BaseSettings):
    """What the migrations need. The password may come from PGPASSWORD instead of the URL."""

    model_config = SettingsConfigDict(hide_input_in_errors=True)

    database_url: SecretStr

    @property
    def sqlalchemy_url(self) -> URL:
        return make_url(self.database_url.get_secret_value()).set(drivername="postgresql+asyncpg")


class Settings(DatabaseSettings):
    """What the API and the command line need."""

    # Signs the one-time password reset links.
    auth_secret: SecretStr = Field(min_length=32)
    # The address users open in their browser.
    public_url: str = "http://localhost:3000"
    # More addresses the API may be used from, separated by commas, e.g. http://127.0.0.1:8000
    # to try requests on the /docs page.
    extra_origins: str = ""
    # Where uploaded files are kept (app/storage.py).
    uploads_dir: Path = Path("../data/uploads")
    max_upload_mb: int = Field(default=100, ge=1)
    # Where the vectors of a question come from: retrieval/service.py.
    models_url: str = "http://models:8100"
    # One account, all spaces together, from midnight to midnight in Beijing (app/allowance.py).
    questions_per_day: int = Field(default=100, ge=1)
    # The large model that writes the answers. Without its key questions are refused.
    docmind_deepseek_api_key: SecretStr = SecretStr("")
    # /docs and /openapi.json. The page loads scripts from a CDN, so it stays off on the server.
    api_docs: bool = False

    @property
    def allowed_origins(self) -> frozenset[str]:
        extra = [url for url in self.extra_origins.split(",") if url.strip()]
        return frozenset(login_origin(url) for url in [self.public_url, *extra])

    @model_validator(mode="after")
    def _check_addresses(self) -> Self:
        _ = self.allowed_origins
        return self
