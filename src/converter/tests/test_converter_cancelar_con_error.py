"""Una cancelacion pedida durante la conversion termina en 'canceled' aunque ffmpeg falle."""

import json

import pytest
from converter.config import Config
from converter.worker import Worker
from test_converter_worker import FakeFfmpeg, FakeJobs, FakeStorage

CONFIG = Config(max_attempts=3)


class CanceledThenCrashes(FakeFfmpeg):
    """El usuario cancela y, antes del siguiente reporte de progreso, ffmpeg cae (SIGPIPE,
    disco lleno, el kubelet lo mata...): llega un error transitorio en vez de Canceled."""

    def __init__(self, jobs):
        super().__init__()
        self.jobs = jobs

    def convert(self, src, dst, options, total, on_progress):
        on_progress(10.0)
        self.jobs.doc["cancel_requested"] = True  # POST /api/jobs/<id>/cancel
        raise RuntimeError("ffmpeg salio con codigo 137")


def run(jobs, ff):
    storage, published = FakeStorage(), []
    worker = Worker(storage, jobs, CONFIG, runner=ff, clock=iter(range(1, 100)).__next__)
    body = json.dumps({"job_id": "job1", "video_fid": "vid1"}).encode()
    worker.handle(body, lambda q, m: published.append((q, m)))
    return storage, published


@pytest.mark.parametrize("attempts", [0, 2], ids=["primer-intento", "ultimo-intento"])
def test_cancel_followed_by_a_transient_error_ends_canceled(attempts):
    jobs = FakeJobs(attempts=attempts)
    storage, published = run(jobs, CanceledThenCrashes(jobs))

    # Antes: en el ultimo intento quedaba "failed" (y el mensaje en la DLQ); en los demas
    # volvia a "queued" como "Reintentando" y otro worker bajaba el video de nuevo.
    assert jobs.doc["status"] == "canceled"
    assert jobs.doc["error"] is None
    assert published == []  # ni reintento, ni DLQ, ni email
    assert storage.videos == {}  # el video se libera como en cualquier cancelacion


def test_redelivery_of_a_canceled_job_after_the_worker_died_ends_canceled():
    # El usuario cancelo y el worker murio (OOMKill) antes de verlo; en la re-entrega que ya
    # supera max_attempts el trabajo se daba por "failed" en vez de "canceled".
    jobs = FakeJobs(status="processing", attempts=CONFIG.max_attempts, cancel_requested=True)
    storage, published = run(jobs, FakeFfmpeg(fail=AssertionError("no deberia convertir")))

    assert jobs.doc["status"] == "canceled"
    assert published == []
    assert storage.videos == {}
