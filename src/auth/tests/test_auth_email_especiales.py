"""El registro rechaza emails con ':' o ',', que rompían el login (Basic) o el To del correo."""

from email.utils import getaddresses

import pytest
from auth_service.app import create_app
from auth_service.config import Config
from auth_service.db import make_engine
from notification.config import Config as NotifConfig
from notification.mailer import build_message


@pytest.fixture
def client():
    cfg = Config(database_url="sqlite:///:memory:", jwt_secret="s" * 40)
    return create_app(cfg, make_engine("sqlite:///:memory:")).test_client()



@pytest.mark.parametrize(
    "email", ["ana:musica@example.com", "ana,victima@example.com", "ana;b@example.com"]
)
def test_registro_rechaza_emails_con_caracteres_especiales(client, email):
    # ':' rompe el login (Basic separa en el primer ':'); ',' o ';' reparten el To del correo
    resp = client.post("/register", json={"email": email, "password": "supersecreta"})
    assert resp.status_code == 400, resp.json


def test_un_email_normal_se_registra_y_entra(client):
    email = "josé@ñandú.co"
    assert (
        client.post("/register", json={"email": email, "password": "supersecreta"}).status_code
        == 201
    )
    msg = build_message(NotifConfig(), email, "abc", "a.mp3")
    assert [addr for _, addr in getaddresses(msg.get_all("To"))] == [email]
