import json
import smtplib
import socket
import threading

from notification.config import Config
from notification.consumer import handle
from notification.mailer import build_message

CONFIG = Config(public_url="https://convertidor.example", max_attempts=3)
BODY = json.dumps(
    {"job_id": "abc123", "username": "ana@example.com", "output_name": "<mi> cancion.mp3"}
).encode()


def test_build_message():
    msg = build_message(CONFIG, "ana@example.com", "abc123", "<mi> cancion.mp3")
    assert msg["To"] == "ana@example.com"
    assert msg["Subject"] == "Tu audio esta listo: <mi> cancion.mp3"
    text = msg.get_body(("plain",)).get_content()
    html = msg.get_body(("html",)).get_content()
    assert "https://convertidor.example/#job-abc123" in text
    assert "&lt;mi&gt; cancion.mp3" in html  # el nombre se escapa en HTML
    assert "<mi>" not in html


def test_handle_sends_email():
    sent = []
    assert handle(CONFIG, BODY, None, send=lambda c, m: sent.append(m)) == "ack"
    assert sent[0]["To"] == "ana@example.com"


def failing_send(config, msg):
    raise smtplib.SMTPServerDisconnected("caido")


def test_handle_retries_then_drops():
    assert handle(CONFIG, BODY, {}, send=failing_send) == "retry"
    assert handle(CONFIG, BODY, {"x-attempt": 2}, send=failing_send) == "retry"
    assert handle(CONFIG, BODY, {"x-attempt": 3}, send=failing_send) == "drop"


def test_handle_drops_malformed_messages():
    assert handle(CONFIG, b"basura", None, send=failing_send) == "drop"
    assert handle(CONFIG, b'{"job_id": "x"}', None, send=failing_send) == "drop"


def test_handle_drops_fields_that_are_not_text():
    # Un campo nulo o numerico hacia fallar el escape HTML con AttributeError, que escapaba de
    # handle: el consumidor caia y RabbitMQ reentregaba el mismo mensaje en bucle.
    for campo, valor in [("job_id", None), ("job_id", 42), ("output_name", None), ("username", 7)]:
        mensaje = {**json.loads(BODY), campo: valor}
        assert handle(CONFIG, json.dumps(mensaje).encode(), None, send=failing_send) == "drop"


def smtp_server(quit_reply: bytes):
    """Servidor SMTP minimo en un hilo: acepta un mensaje y responde QUIT con quit_reply."""
    listener = socket.create_server(("127.0.0.1", 0))
    received = []

    def serve():
        with listener:
            conn, _ = listener.accept()
        with conn, conn.makefile("rb") as rfile:
            conn.sendall(b"220 prueba ESMTP\r\n")
            while line := rfile.readline():
                command = line.strip().upper()
                if command.startswith((b"EHLO", b"HELO")):
                    conn.sendall(b"250 prueba\r\n")
                elif command == b"DATA":
                    conn.sendall(b"354 adelante\r\n")
                    while rfile.readline() not in (b".\r\n", b""):
                        pass
                    received.append(True)
                    conn.sendall(b"250 aceptado\r\n")
                elif command == b"QUIT":
                    conn.sendall(quit_reply)
                    return
                else:
                    conn.sendall(b"250 ok\r\n")

    thread = threading.Thread(target=serve, daemon=True)
    thread.start()
    return listener.getsockname()[1], received, thread


def test_quit_error_after_delivery_does_not_resend():
    # El servidor ya acepto el mensaje (250 tras DATA); si QUIT no responde 221,
    # el email ya se entrego y reintentar lo enviaria por duplicado.
    port, received, thread = smtp_server(b"451 cierre con error\r\n")
    config = Config(smtp_host="127.0.0.1", smtp_port=port, max_attempts=3)
    assert handle(config, BODY, None) == "ack"
    thread.join(5)
    assert received == [True]


def test_build_message_lleva_fecha_y_message_id(monkeypatch):
    # Sin cabecera Date (obligatoria en RFC 5322) el cliente de correo ordenaba el aviso por la
    # hora de llegada o lo mostraba sin fecha, y los filtros antispam lo penalizan (MISSING_DATE).
    from datetime import UTC, datetime
    from email.utils import parsedate_to_datetime

    from notification import mailer

    instante = datetime(2027, 1, 1, 2, 30, tzinfo=UTC)
    monkeypatch.setattr(mailer, "utcnow", lambda: instante)
    msg = build_message(CONFIG, "ana@example.com", "abc123", "cancion.mp3")
    assert parsedate_to_datetime(msg["Date"]) == instante
    assert msg["Message-ID"].startswith("<") and msg["Message-ID"].endswith("@convertidor.local>")
