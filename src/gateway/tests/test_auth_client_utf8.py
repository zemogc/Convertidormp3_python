"""El login reenvía al servicio auth credenciales con caracteres no ASCII sin dañarlas."""

import pytest
import requests
from auth_service.app import create_app
from auth_service.config import Config
from auth_service.db import make_engine
from gateway.auth_client import AuthClient

from gateway import auth_client


@pytest.fixture
def auth_app():
    config = Config(
        database_url="sqlite:///:memory:",
        jwt_secret="x" * 40,  # clave de pruebas, sin valor real
        jwt_ttl_seconds=60,
        admin_email="admin@example.com",
        admin_password="admin-password",
    )
    return create_app(config, make_engine("sqlite:///:memory:")).test_client()


@pytest.fixture
def client_contra_auth(auth_app, monkeypatch):
    """AuthClient real cuyo requests.post se entrega al servicio auth en memoria."""

    def post(url, timeout=None, auth=None, json=None, headers=None):
        prepared = requests.Request("POST", url, auth=auth, json=json, headers=headers).prepare()
        path = url.split("http://auth", 1)[1]
        resp = auth_app.post(path, data=prepared.body, headers=dict(prepared.headers))
        fake = requests.Response()
        fake.status_code = resp.status_code
        fake._content = resp.data
        return fake

    monkeypatch.setattr(auth_client.requests, "post", post)
    return AuthClient("auth")


@pytest.mark.parametrize(
    "password", ["contrasena1", "contraseña1", "contrasena€1", "пароль-надежный"]
)
def test_login_con_contrasenas_no_ascii(client_contra_auth, password):
    status, _ = client_contra_auth.register("ana@example.com", password)
    assert status == 201
    status, body = client_contra_auth.login("ana@example.com", password)
    assert status == 200, body
    assert "token" in body
