"""Un token recien emitido por otra replica de auth (con el reloj un poco adelantado) es valido."""

from datetime import UTC, datetime, timedelta

import jwt
import pytest
from auth_service import tokens
from auth_service.app import create_app
from auth_service.config import Config
from auth_service.db import make_engine

SECRET = "test-secret-with-enough-length-for-hs256"


@pytest.fixture
def client():
    config = Config(database_url="sqlite:///:memory:", jwt_secret=SECRET, jwt_ttl_seconds=60)
    return create_app(config, make_engine("sqlite:///:memory:")).test_client()


def issued_by_replica_ahead(seconds: float, ttl: int = 60) -> str:
    # Lo que emite tokens.issue en una replica cuyo reloj va `seconds` por delante.
    now = datetime.now(UTC) + timedelta(seconds=seconds)
    claims = {
        "sub": "ana@example.com",
        "admin": False,
        "iat": now,
        "exp": now + timedelta(seconds=ttl),
    }
    return jwt.encode(claims, SECRET, algorithm=tokens.ALGORITHM)


def validate(client, token):
    return client.post("/validate", headers={"Authorization": f"Bearer {token}"})


@pytest.mark.parametrize("skew", [1.5, 5])
def test_token_from_a_replica_with_its_clock_ahead_is_accepted(client, skew):
    # auth corre con 2 replicas: el login lo atiende una y el /api/me inmediato, la otra. Con
    # el reloj de la que emite apenas adelantado, PyJWT rechazaba el "iat" futuro con 401 y la
    # UI cerraba la sesion recien abierta sin decir nada.
    resp = validate(client, issued_by_replica_ahead(skew))
    assert resp.status_code == 200
    assert resp.json == {"email": "ana@example.com", "admin": False}


def test_expiration_is_still_enforced(client):
    expired = tokens.issue("ana@example.com", False, SECRET, -1)
    assert validate(client, expired).status_code == 401
