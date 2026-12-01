"""Un 5xx del servicio auth al validar el token es 503, no 401 (que cierra la sesion)."""

import pytest
import requests
from gateway.app import create_app
from gateway.auth_client import AuthClient, AuthUnavailable
from gateway.config import Config

from gateway import auth_client


def respuesta(status, body=b'{"error": "x"}'):
    resp = requests.Response()
    resp.status_code = status
    resp._content = body
    return resp


@pytest.fixture
def auth_responde(monkeypatch):
    def _set(status, body=b'{"error": "x"}'):
        monkeypatch.setattr(auth_client.requests, "post", lambda *a, **k: respuesta(status, body))
        return AuthClient("auth")

    return _set


@pytest.mark.parametrize("status", [500, 502, 503, 504])
def test_validate_con_5xx_es_auth_no_disponible(auth_responde, status):
    # P. ej. el sidecar o proxy delante de auth responde 503 "no healthy upstream" mientras
    # el servicio reinicia: antes se trataba como token invalido.
    with pytest.raises(AuthUnavailable):
        auth_responde(status, b"no healthy upstream").validate("token-valido")


def test_validate_con_401_sigue_siendo_token_invalido(auth_responde):
    assert auth_responde(401).validate("token-vencido") is None


def test_gateway_responde_503_y_no_401_si_auth_falla(auth_responde, deps):
    # La UI cierra la sesion ante cualquier 401: una caida de auth echaba a todos los usuarios.
    deps["auth"] = auth_responde(502, b"<html>Bad Gateway</html>")
    client = create_app(Config(), **deps).test_client()
    resp = client.get("/api/me", headers={"Authorization": "Bearer token-ana"})
    assert resp.status_code == 503
