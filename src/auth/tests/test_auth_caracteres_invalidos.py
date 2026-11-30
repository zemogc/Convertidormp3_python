"""Un NUL o un sustituto suelto en el registro o el login es un 4xx, no un 500."""

import base64

import pytest
from auth_service.app import create_app
from auth_service.config import Config
from auth_service.db import make_engine
from sqlalchemy import event


@pytest.fixture
def client():
    engine = make_engine("sqlite:///:memory:")

    # SQLite guarda el NUL sin quejarse; PostgreSQL (el de docker-compose y k8s) no: psycopg
    # lanza DataError("PostgreSQL text fields cannot contain NUL (0x00) bytes") al enviar el
    # parametro. Se reproduce aqui para que la prueba vea lo mismo que produccion.
    @event.listens_for(engine, "before_cursor_execute")
    def _como_postgres(conn, cursor, statement, parameters, context, executemany):
        rows = parameters if executemany else [parameters]
        for row in rows:
            values = row.values() if isinstance(row, dict) else row
            if any(isinstance(v, str) and "\x00" in v for v in values):
                raise ValueError("PostgreSQL text fields cannot contain NUL (0x00) bytes")

    cfg = Config(database_url="sqlite:///:memory:", jwt_secret="s" * 40)
    return create_app(cfg, engine).test_client()


def _raw_register(client, email_json: str, password_json: str = '"supersecreta"'):
    # JSON escrito a mano: "\ud800" es un escape valido que json.loads acepta como sustituto.
    body = f'{{"email": "{email_json}", "password": {password_json}}}'
    return client.post("/register", data=body, content_type="application/json")


@pytest.mark.parametrize(
    "email_json",
    ["ana\\u0000@example.com", "\\ud800ana@example.com", "ana@example.com\\udfff", "a\\u0001@b.co"],
)
def test_registro_con_email_de_caracteres_invalidos_es_400(client, email_json):
    resp = _raw_register(client, email_json)
    assert resp.status_code == 400, resp.get_data(as_text=True)[:200]


def test_registro_con_contrasena_con_sustituto_suelto_es_400(client):
    resp = _raw_register(client, "ana@example.com", '"supersecreta\\ud800"')
    assert resp.status_code == 400, resp.get_data(as_text=True)[:200]
    # y la cuenta no quedo a medias: se puede registrar con una contrasena valida
    resp = _raw_register(client, "ana@example.com")
    assert resp.status_code == 201


def test_login_con_nul_en_el_usuario_es_401(client):
    raw = base64.b64encode(b"ana\x00@example.com:supersecreta").decode()
    resp = client.post("/login", headers={"Authorization": f"Basic {raw}"})
    assert resp.status_code == 401, resp.get_data(as_text=True)[:200]


def test_un_email_y_contrasena_normales_siguen_funcionando(client):
    assert _raw_register(client, "jos\\u00e9@example.com").status_code == 201
    raw = base64.b64encode("josé@example.com:supersecreta".encode()).decode()
    assert client.post("/login", headers={"Authorization": f"Basic {raw}"}).status_code == 200
