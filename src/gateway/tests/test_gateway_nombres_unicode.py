"""Contraseñas y nombres de archivo fuera de ASCII."""

import base64
import threading
import unicodedata

import pytest
from auth_service.app import create_app as create_auth
from auth_service.config import Config as AuthConfig
from auth_service.db import make_engine
from conftest import FakeJobs, FakePublisher, FakeStorage
from gateway.app import create_app as create_gateway
from gateway.auth_client import AuthClient
from gateway.config import Config as GwConfig
from werkzeug.serving import make_server


@pytest.fixture
def gw_con_auth_real():
    """Gateway con el AuthClient HTTP real contra el servicio de auth en un hilo."""
    auth_app = create_auth(
        AuthConfig(database_url="sqlite:///:memory:", jwt_secret="s" * 40),
        make_engine("sqlite:///:memory:"),
    )
    server = make_server("127.0.0.1", 0, auth_app, threaded=True)
    threading.Thread(target=server.serve_forever, daemon=True).start()
    app = create_gateway(
        GwConfig(),
        auth=AuthClient(f"127.0.0.1:{server.server_port}"),
        storage=FakeStorage(),
        jobs=FakeJobs(),
        publisher=FakePublisher(),
    )
    yield app.test_client()
    server.shutdown()


def _basic(email, password):
    # Igual que la UI: btoa(unescape(encodeURIComponent(...))), es decir UTF-8
    return {"Authorization": "Basic " + base64.b64encode(f"{email}:{password}".encode()).decode()}


@pytest.mark.parametrize("password", ["contraseña123", "señal€2024", "пароль-секрет"])
def test_login_con_contrasena_no_ascii(gw_con_auth_real, password):
    gw = gw_con_auth_real
    email = "ana@example.com"
    assert gw.post("/api/register", json={"email": email, "password": password}).status_code == 201
    resp = gw.post("/api/login", headers=_basic(email, password))
    assert resp.status_code == 200, resp.get_data(as_text=True)[:120]
    token = resp.get_json()["token"]
    me = gw.get("/api/me", headers={"Authorization": f"Bearer {token}"})
    assert me.get_json() == {"email": email}


@pytest.mark.parametrize(
    "filename,expected",
    [
        ("नमस्ते दुनिया.mp4", "नमस्ते दुनिया.mp3"),
        ("สวัสดี.mp4", "สวัสดี.mp3"),
        (unicodedata.normalize("NFD", "Canción de cumpleaños.mp4"), "Canción de cumpleaños.mp3"),
    ],
)
def test_nombre_de_salida_conserva_las_marcas_combinantes(ana, upload, filename, expected):
    resp = upload(ana, filename=filename)
    assert resp.status_code == 202
    assert resp.get_json()["output_name"] == expected
