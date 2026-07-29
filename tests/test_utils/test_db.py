import pytest

from src.utils.db import MissingCredentialsError, connection_params

ENV_KEYS = ("host", "port", "database", "user", "password")


@pytest.fixture
def clean_env(monkeypatch):
    """Remove every credential key so tests don't pick up a developer's real .env."""
    for key in ENV_KEYS:
        monkeypatch.delenv(key, raising=False)
    return monkeypatch


def test_maps_database_to_dbname(clean_env):
    """.env says `database`; psycopg2 wants `dbname`. This mapping was the original bug."""
    for key in ENV_KEYS:
        clean_env.setenv(key, f"value-{key}")

    params = connection_params()

    assert params["dbname"] == "value-database"
    assert "database" not in params
    assert params["host"] == "value-host"


def test_raises_when_credentials_missing(clean_env):
    with pytest.raises(MissingCredentialsError) as exc:
        connection_params()

    # All five should be reported at once, not one at a time.
    for key in ENV_KEYS:
        assert key in str(exc.value)


def test_raises_when_a_single_key_is_empty(clean_env):
    for key in ENV_KEYS:
        clean_env.setenv(key, "x")
    clean_env.setenv("password", "")

    with pytest.raises(MissingCredentialsError, match="password"):
        connection_params()
