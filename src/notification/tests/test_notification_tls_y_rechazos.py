"""STARTTLS con certificado verificado y rechazos SMTP permanentes (5xx) sin reintentos."""

import json
import smtplib
import ssl

import pytest
from notification.config import Config
from notification.consumer import handle
from notification.mailer import build_message, send

from notification import mailer

BODY = json.dumps(
    {"job_id": "abc123", "username": "ana@example.com", "output_name": "cancion.mp3"}
).encode()
CONFIG = Config(max_attempts=5)


class FakeSMTP:
    """smtplib.SMTP de mentira: registra el contexto TLS que recibe starttls."""

    instances: list["FakeSMTP"] = []

    def __init__(self, host, port, timeout=None):
        self.tls_context = "sin starttls"
        FakeSMTP.instances.append(self)

    def starttls(self, context=None):
        self.tls_context = context

    def login(self, user, password):
        pass

    def send_message(self, msg):
        pass

    def quit(self):
        pass

    def close(self):
        pass


def test_starttls_verifica_el_certificado_del_servidor(monkeypatch):
    # Sin contexto, smtplib usa uno que no valida el certificado (CERT_NONE, sin hostname):
    # cualquiera en la red podia hacerse pasar por smtp.gmail.com y llevarse SMTP_PASSWORD.
    FakeSMTP.instances.clear()
    monkeypatch.setattr(mailer.smtplib, "SMTP", FakeSMTP)
    config = Config(
        smtp_host="smtp.example.com",
        smtp_port=587,
        smtp_starttls=True,
        smtp_user="no-reply@example.com",
        smtp_password="clave-de-prueba",
    )
    send(config, build_message(config, "ana@example.com", "abc123", "cancion.mp3"))
    context = FakeSMTP.instances[0].tls_context
    assert isinstance(context, ssl.SSLContext)
    assert context.verify_mode == ssl.CERT_REQUIRED
    assert context.check_hostname


@pytest.mark.parametrize(
    "error",
    [
        smtplib.SMTPRecipientsRefused({"ana@example.com": (550, b"5.1.1 no existe")}),
        smtplib.SMTPDataError(554, b"5.7.1 mensaje rechazado"),
        smtplib.SMTPSenderRefused(553, b"5.7.1 remitente no permitido", "no-reply@x"),
        smtplib.SMTPAuthenticationError(535, b"5.7.8 credenciales invalidas"),
    ],
)
def test_rechazo_permanente_no_se_reintenta(error):
    # Un 5xx es definitivo: reintentar repetia el envio fallido 5 veces, cada una con una
    # espera de 2 s que bloquea al consumidor y retrasa los demas emails.
    def send_rechazado(config, msg):
        raise error

    assert handle(CONFIG, BODY, None, send=send_rechazado) == "drop"


@pytest.mark.parametrize(
    "error",
    [
        smtplib.SMTPRecipientsRefused({"ana@example.com": (450, b"4.2.1 buzon ocupado")}),
        smtplib.SMTPDataError(451, b"4.3.0 intenta luego"),
        smtplib.SMTPServerDisconnected("conexion cerrada"),
        ConnectionRefusedError(111, "Connection refused"),
    ],
)
def test_error_transitorio_se_reintenta(error):
    def send_fallido(config, msg):
        raise error

    assert handle(CONFIG, BODY, None, send=send_fallido) == "retry"
