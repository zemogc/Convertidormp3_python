import json
import logging
import threading

import pika
from pika.exceptions import AMQPError

log = logging.getLogger(__name__)


# Con el broker en alarma de memoria o disco, RabbitMQ deja de leer a quien publica y el
# publish espera el confirm sin fin: sin estos topes el hilo de la subida no volvia nunca y
# los demas se apilaban en el lock hasta colgar el gateway entero (gthread no los mata).
BLOCKED_TIMEOUT_S = 15
LOCK_TIMEOUT_S = 30


class QueueUnavailable(Exception):
    pass


class Publisher:
    """Publica mensajes persistentes en RabbitMQ.

    La conexion se abre bajo demanda y se recrea si el broker la cerro
    (por ejemplo por heartbeat en un worker inactivo). pika no es thread-safe,
    asi que las publicaciones se serializan con un lock.
    """

    def __init__(self, host: str):
        self.params = pika.ConnectionParameters(
            host=host,
            connection_attempts=3,
            retry_delay=1,
            blocked_connection_timeout=BLOCKED_TIMEOUT_S,
        )
        self.lock_timeout = LOCK_TIMEOUT_S
        self._conn = None
        self._channel = None
        self._declared: set[str] = set()
        self._lock = threading.Lock()

    def _channel_for(self, queue: str):
        if self._conn is None or self._conn.is_closed:
            self._conn = pika.BlockingConnection(self.params)
            self._channel = self._conn.channel()
            self._channel.confirm_delivery()
            self._declared.clear()
        if queue not in self._declared:
            self._channel.queue_declare(queue=queue, durable=True)
            self._declared.add(queue)
        return self._channel

    def publish(self, queue: str, message: dict) -> None:
        body = json.dumps(message)
        props = pika.BasicProperties(
            delivery_mode=pika.DeliveryMode.Persistent, content_type="application/json"
        )
        if not self._lock.acquire(timeout=self.lock_timeout):
            log.warning("Otra publicacion en %s sigue atascada; se responde 503", queue)
            raise QueueUnavailable(queue)
        try:
            for attempt in (1, 2):
                try:
                    self._channel_for(queue).basic_publish("", queue, body, props)
                    return
                except AMQPError as err:
                    log.warning("Fallo publicando en %s (intento %d): %r", queue, attempt, err)
                    self._conn = None
            raise QueueUnavailable(queue)
        finally:
            self._lock.release()
