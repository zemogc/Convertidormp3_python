"""Publisher: reconexion tras un corte del broker y declaracion de colas una sola vez."""

import pytest
from gateway.publisher import Publisher, QueueUnavailable
from pika.exceptions import AMQPConnectionError, StreamLostError

from gateway import publisher as publisher_mod


class FakeChannel:
    def __init__(self, broker):
        self.broker = broker
        self.declared = []

    def confirm_delivery(self):
        pass

    def queue_declare(self, queue, durable):
        assert durable
        self.declared.append(queue)

    def basic_publish(self, exchange, queue, body, props):
        if self.broker.failures:
            raise self.broker.failures.pop(0)
        assert props.delivery_mode == 2  # persistente: sobrevive a un reinicio del broker
        self.broker.published.append((queue, body))


class FakeBroker:
    def __init__(self, failures=()):
        self.failures = list(failures)
        self.published = []
        self.connections = []

    def connect(self, params):
        broker = self

        class Conn:
            is_closed = False

            def channel(self):
                self.ch = FakeChannel(broker)
                return self.ch

        conn = Conn()
        self.connections.append(conn)
        return conn


@pytest.fixture
def broker(monkeypatch):
    def make(failures=()):
        fake = FakeBroker(failures)
        monkeypatch.setattr(publisher_mod.pika, "BlockingConnection", fake.connect)
        return fake

    return make


def test_reuses_the_connection_and_declares_each_queue_once(broker):
    fake = broker()
    pub = Publisher("rabbit")
    pub.publish("video", {"job_id": "1"})
    pub.publish("video", {"job_id": "2"})
    pub.publish("mp3", {"job_id": "3"})
    assert len(fake.connections) == 1
    assert fake.connections[0].ch.declared == ["video", "mp3"]
    assert [q for q, _ in fake.published] == ["video", "video", "mp3"]


def test_a_lost_connection_is_reopened_and_the_queue_redeclared(broker):
    # Tras un corte por heartbeat la conexion nueva no conoce las colas: hay que redeclararlas.
    fake = broker(failures=[StreamLostError("heartbeat")])
    pub = Publisher("rabbit")
    pub.publish("video", {"job_id": "1"})
    assert len(fake.connections) == 2
    assert fake.connections[1].ch.declared == ["video"]
    assert fake.published == [("video", '{"job_id": "1"}')]


def test_gives_up_with_queue_unavailable_after_two_attempts(broker):
    fake = broker(failures=[AMQPConnectionError("down"), AMQPConnectionError("down")])
    with pytest.raises(QueueUnavailable, match="video"):
        Publisher("rabbit").publish("video", {"job_id": "1"})
    assert len(fake.connections) == 2
    assert fake.published == []
