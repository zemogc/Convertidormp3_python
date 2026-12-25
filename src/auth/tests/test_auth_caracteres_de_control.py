"""Un NUL u otro carácter de control en el email daba 500 en PostgreSQL (registro y login).

PostgreSQL rechaza el byte NUL en un campo de texto (``DataError``) antes de buscar o insertar.
SQLite sí lo acepta, así que aquí se simula ese rechazo sobre el motor de pruebas.
"""

import base64

import pytest
from auth_service.app import create_app
from auth_service.config import Config
from auth_service.db import make_engine
from sqlalchemy import event


@pytest.fixture
def client():
    engine = make_engine("sqlite:///:memory:")

    @event.listens_for(engine, "before_cursor_execute")
    def como_postgres(conn, cursor, statement, parameters, context, executemany):
        valores = parameters if isinstance(parameters, (list, tuple)) else [parameters]
        assert not any(isinstance(v, str) and "\x00" in v for v in valores), "NUL en la consulta"

    cfg = Config(database_url="sqlite:///:memory:", jwt_secret="s" * 40)
    return create_app(cfg, engine).test_client()


def _basic(usuario: str, clave: str) -> dict:
    valor = base64.b64encode(f"{usuario}:{clave}".encode()).decode()
    return {"Authorization": f"Basic {valor}"}


@pytest.mark.parametrize(
    "email", ["ana\x00@example.com", "ana@exam\x00ple.com", "ana\x01@example.com", "ana\x7f@ej.co"]
)
def test_registro_rechaza_emails_con_caracteres_de_control(client, email):
    resp = client.post("/register", json={"email": email, "password": "supersecreta"})
    assert resp.status_code == 400, resp.json


def test_login_con_nul_en_el_usuario_responde_401(client):
    resp = client.post("/login", headers=_basic("ana\x00@example.com", "supersecreta"))
    assert resp.status_code == 401
    assert resp.json == {"error": "credenciales invalidas"}


def test_login_normal_sigue_funcionando(client):
    datos = {"email": "ana@example.com", "password": "supersecreta"}
    assert client.post("/register", json=datos).status_code == 201
    resp = client.post("/login", headers=_basic("ana@example.com", "supersecreta"))
    assert resp.status_code == 200 and resp.json["token"]
