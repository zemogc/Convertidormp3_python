"""Un error inesperado del worker (p. ej. Mongo caído) no debe perder el trabajo."""

import json

from converter.config import Config
from converter.consumer import process

CONFIG = Config(max_attempts=3)


class WorkerQueFalla:
    def handle(self, body, publish):
        raise ConnectionError("Mongo no responde")


class WorkerQueFunciona:
    def __init__(self):
        self.mensajes = []

    def handle(self, body, publish):
        self.mensajes.append(body)


def test_error_inesperado_reprograma_el_mensaje_en_la_cola_de_reintento():
    publicados = []
    body = json.dumps({"job_id": "job1"}).encode()
    process(WorkerQueFalla(), body, lambda q, m: publicados.append((q, m)), CONFIG)
    assert publicados == [(CONFIG.retry_queue, {"job_id": "job1"})]


def test_cuerpo_ilegible_va_a_la_cola_de_descartes():
    publicados = []
    process(WorkerQueFalla(), b"\xff no es json", lambda q, m: publicados.append((q, m)), CONFIG)
    assert publicados[0][0] == CONFIG.dead_letter_queue


def test_sin_errores_no_publica_nada_extra():
    publicados = []
    worker = WorkerQueFunciona()
    process(worker, b'{"job_id": "job1"}', lambda q, m: publicados.append((q, m)), CONFIG)
    assert worker.mensajes == [b'{"job_id": "job1"}']
    assert publicados == []
