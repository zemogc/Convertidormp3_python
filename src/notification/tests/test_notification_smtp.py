"""Sesion SMTP de mailer.send: STARTTLS, login y cierre de la conexion en cada salida."""

import smtplib

import pytest
from notification.config import Config
from notification.mailer import build_message

from notification import mailer


class FakeSMTP:
    instances: list["FakeSMTP"] = []
    fail_on: str | None = None

    def __init__(self, host, port, timeout):
        self.address = (host, port, timeout)
        self.calls: list[tuple] = []
        FakeSMTP.instances.append(self)

    def _call(self, name, *args):
        self.calls.append((name, *args))
        if FakeSMTP.fail_on == name:
            raise smtplib.SMTPAuthenticationError(535, b"credenciales invalidas")

    def starttls(self):
        self._call("starttls")

    def login(self, user, password):
        self._call("login", user, password)

    def send_message(self, msg):
        self._call("send_message", msg["To"])

    def quit(self):
        self._call("quit")

    def close(self):
        self.calls.append(("close",))


@pytest.fixture
def smtp(monkeypatch):
    FakeSMTP.instances = []
    FakeSMTP.fail_on = None
    monkeypatch.setattr(mailer.smtplib, "SMTP", FakeSMTP)
    return FakeSMTP


def _send(config):
    mailer.send(config, build_message(config, "ana@example.com", "job1", "clip.mp3"))
    return FakeSMTP.instances[-1]


def test_plain_session_without_credentials_skips_tls_and_login(smtp):
    session = _send(Config(smtp_host="mail", smtp_port=25))
    assert session.address == ("mail", 25, 15)
    assert session.calls == [("send_message", "ana@example.com"), ("quit",)]


def test_starttls_happens_before_login(smtp):
    # Las credenciales no deben viajar en claro: primero STARTTLS, luego AUTH.
    config = Config(smtp_starttls=True, smtp_user="bot", smtp_password="clave")
    session = _send(config)
    assert [c[0] for c in session.calls] == ["starttls", "login", "send_message", "quit"]
    assert session.calls[1] == ("login", "bot", "clave")


def test_user_without_password_logs_in_with_empty_password(smtp):
    session = _send(Config(smtp_user="bot"))
    assert ("login", "bot", "") in session.calls


def test_login_failure_closes_the_connection_and_propagates(smtp):
    # El consumidor decide si reintenta; aqui solo no debe quedar el socket abierto.
    smtp.fail_on = "login"
    with pytest.raises(smtplib.SMTPAuthenticationError):
        _send(Config(smtp_user="bot", smtp_password="mala"))
    session = smtp.instances[-1]
    assert session.calls[-1] == ("close",)
    assert not any(c[0] in ("send_message", "quit") for c in session.calls)
