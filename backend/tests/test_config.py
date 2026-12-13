import pytest
from pydantic import SecretStr, ValidationError

from app.config import Settings, origin_of


def make(**values: object) -> Settings:
    required: dict[str, object] = {
        "database_url": SecretStr("postgresql://u@db/docmind"),
        "auth_secret": SecretStr("s" * 32),
    }
    return Settings.model_validate(required | values)


@pytest.mark.parametrize(
    ("url", "origin"),
    [
        ("https://Docs.Example.com/", "https://docs.example.com"),
        ("https://example.com:443/path?x=1", "https://example.com"),
        ("http://localhost:3000", "http://localhost:3000"),
        ("http://localhost:80", "http://localhost"),
        ("http://[::1]:8000", "http://[::1]:8000"),
    ],
)
def test_origins_are_spelled_like_browsers_do(url: str, origin: str) -> None:
    assert origin_of(url) == origin


@pytest.mark.parametrize("url", ["", "example.com", "ftp://example.com", "https://"])
def test_addresses_that_are_not_http(url: str) -> None:
    with pytest.raises(ValueError, match="not an http"):
        origin_of(url)


def test_extra_origins() -> None:
    settings = make(
        public_url="https://example.com",
        extra_origins="http://localhost:8000, http://127.0.0.1:8000,",
    )
    assert settings.allowed_origins == {
        "https://example.com",
        "http://localhost:8000",
        "http://127.0.0.1:8000",
    }


def test_plain_http_is_only_for_localhost() -> None:
    for values in ({"public_url": "http://example.com"}, {"extra_origins": "http://192.0.2.1"}):
        with pytest.raises(ValidationError, match="must use https"):
            make(**values)


def test_a_short_secret_is_refused_without_printing_it() -> None:
    with pytest.raises(ValidationError) as error:
        make(auth_secret=SecretStr("short-secret"))
    assert "short-secret" not in str(error.value)


def test_database_url_gets_the_async_driver() -> None:
    assert make().sqlalchemy_url.drivername == "postgresql+asyncpg"
