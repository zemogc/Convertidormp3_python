"""Un email de mas de 254 caracteres se rechaza con 400 antes de llegar a la base."""

import pytest
from auth_service.app import create_app
from auth_service.config import Config
from auth_service.db import make_engine
from sqlalchemy import event
from sqlalchemy.exc import DataError


@pytest.fixture
def client():
    engine = make_engine("sqlite:///:memory:")

    # SQLite no aplica el largo de VARCHAR(255); PostgreSQL (el de docker-compose y los
    # manifiestos) si, con DataError. Se reproduce aqui para que la prueba vea lo mismo.
    @event.listens_for(engine, "before_cursor_execute")
    def varchar_255(conn, cursor, statement, parameters, context, executemany):
        if statement.lstrip().upper().startswith("INSERT") and any(
            isinstance(p, str) and len(p) > 255 for p in parameters
        ):
            raise DataError(statement, parameters, Exception("value too long (255)"))

    config = Config(database_url="sqlite:///:memory:", jwt_secret="x" * 40, jwt_ttl_seconds=60)
    return create_app(config, engine).test_client()


def _email(length: int) -> str:
    domain = "@example.com"
    return "a" * (length - len(domain)) + domain


@pytest.mark.parametrize("length", [255, 300])
def test_too_long_email_is_a_400_not_a_500(client, length):
    resp = client.post("/register", json={"email": _email(length), "password": "supersecreta"})
    assert resp.status_code == 400, resp.status_code
    assert "email" in resp.json["error"]


def test_email_of_254_characters_is_accepted(client):
    resp = client.post("/register", json={"email": _email(254), "password": "supersecreta"})
    assert resp.status_code == 201
