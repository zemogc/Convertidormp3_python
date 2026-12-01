import threading
import time

import pytest
from gateway.publisher import Publisher, QueueUnavailable


class ConexionBloqueada:
    """Imita a RabbitMQ con una alarma de disco o memoria: el publish espera el confirm."""

    ultima = None

    def __init__(self, params):
        self.is_closed = False
        self.entered = threading.Event()
        self.release = threading.Event()
        ConexionBloqueada.ultima = self

    def channel(self):
        return self

    def confirm_delivery(self):
        pass

    def queue_declare(self, queue, durable):
        pass

    def basic_publish(self, exchange, routing_key, body, properties):
        self.entered.set()
        self.release.wait(5)


@pytest.fixture
def conexion_bloqueada(monkeypatch):
    monkeypatch.setattr(ConexionBloqueada, "ultima", None)
    monkeypatch.setattr("gateway.publisher.pika.BlockingConnection", ConexionBloqueada)


def test_la_conexion_bloqueada_por_el_broker_tiene_tope():
    # Sin blocked_connection_timeout, un publish con el broker en alarma espera el confirm
    # para siempre: el hilo de gunicorn no vuelve y la subida no responde nunca.
    params = Publisher("rabbitmq").params
    assert params.blocked_connection_timeout is not None
    assert 0 < params.blocked_connection_timeout <= 60


def test_un_publish_atascado_no_encola_a_los_demas_sin_limite(conexion_bloqueada):
    publisher = Publisher("rabbitmq")
    publisher.lock_timeout = 0.2
    primero = threading.Thread(target=publisher.publish, args=("video", {"job_id": "a"}))
    primero.start()
    try:
        assert _esperar_conexion().entered.wait(2)
        started = time.monotonic()
        # Antes esperaba el lock sin limite (los 16 hilos del worker acababan colgados);
        # ahora responde "cola no disponible" (503) y el gateway sigue atendiendo.
        with pytest.raises(QueueUnavailable):
            publisher.publish("video", {"job_id": "b"})
        assert time.monotonic() - started < 2
    finally:
        ConexionBloqueada.ultima.release.set()
        primero.join(5)


def _esperar_conexion():
    deadline = time.monotonic() + 2
    while ConexionBloqueada.ultima is None and time.monotonic() < deadline:
        time.sleep(0.01)
    return ConexionBloqueada.ultima
