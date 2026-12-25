"""AuthClient real frente a un servicio auth caido o que responde algo que no es JSON."""

import pytest
import requests
from gateway.app import create_app
from gateway.auth_client import AuthClient, AuthUnavailable
from gateway.config import Config

from gateway import auth_client


class FakeResponse:
    def __init__(self, status_code, text, json_body=None):
        self.status_code = status_code
        self.text = text
        self._json = json_body

    def json(self):
        if self._json is None:
            raise ValueError("no es JSON")
        return self._json


@pytest.fixture
def auth_down(monkeypatch):
    def post(url, **kwargs):
        raise requests.ConnectionError("connection refused")

    monkeypatch.setattr(auth_client.requests, "post", post)


@pytest.fixture
def gateway(deps):
    deps = {**deps, "auth": AuthClient("auth:5000")}
    return create_app(Config(), **deps).test_client()


def test_network_error_becomes_auth_unavailable(auth_down):
    with pytest.raises(AuthUnavailable, match="connection refused"):
        AuthClient("auth:5000").register("ana@example.com", "secreta1")


def test_routes_answer_503_when_auth_is_down(auth_down, gateway):
    # Un auth caido no es un token invalido: el cliente debe reintentar, no volver al login.
    register = gateway.post("/api/register", json={"email": "a@b.co", "password": "secreta1"})
    login = gateway.post("/api/login", auth=("a@b.co", "secreta1"))
    me = gateway.get("/api/me", headers={"Authorization": "Bearer token-ana"})
    for resp in (register, login, me):
        assert resp.status_code == 503
        assert resp.get_json() == {"error": "servicio de autenticacion no disponible"}


def test_non_json_reply_is_forwarded_as_an_error_message(monkeypatch):
    # Un proxy delante de auth puede contestar HTML; no debe convertirse en un 500 del gateway.
    reply = FakeResponse(502, "<html>Bad Gateway</html>")
    monkeypatch.setattr(auth_client.requests, "post", lambda url, **kw: reply)
    assert AuthClient("auth:5000").register("a@b.co", "x") == (
        502,
        {"error": "<html>Bad Gateway</html>"},
    )


@pytest.mark.parametrize("status", [401, 403, 500])
def test_validate_only_accepts_200(monkeypatch, status):
    reply = FakeResponse(status, "", {"email": "ana@example.com"})
    seen = {}

    def post(url, **kwargs):
        seen.update(url=url, headers=kwargs["headers"])
        return reply

    monkeypatch.setattr(auth_client.requests, "post", post)
    assert AuthClient("auth:5000").validate("tok") is None
    assert seen == {"url": "http://auth:5000/validate", "headers": {"Authorization": "Bearer tok"}}

    reply.status_code = 200
    assert AuthClient("auth:5000").validate("tok") == {"email": "ana@example.com"}
