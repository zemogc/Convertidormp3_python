"""Mensajes duplicados procesados a la vez en dos replicas y job_id que no es texto."""

import json

import pytest
from converter.config import Config
from converter.consumer import process
from converter.stores import MongoJobs
from converter.worker import Worker
from test_converter_worker import CONFIG, Clock, FakeFfmpeg, FakeJobs, FakeStorage


class Storage(FakeStorage):
    """Cada subida tiene su propio id, como en GridFS (FakeStorage siempre devuelve "out1")."""

    def put_output(self, path, filename, metadata):
        fid = f"out{len(self.outputs) + 1}"
        with open(path, "rb") as fh:
            self.outputs[fid] = fh.read()
        return fid


def deliver(jobs, storage, ffmpeg, published, body=None):
    body = body or json.dumps({"job_id": "job1", "video_fid": "vid1"}).encode()
    worker = Worker(storage, jobs, CONFIG, runner=ffmpeg, clock=Clock())
    worker.handle(body, lambda q, m: published.append((q, m)))


def test_a_stale_duplicate_does_not_reopen_a_job_another_replica_finished():
    jobs, published = FakeJobs(), []

    class ReplicaA(Storage):
        fired = False

        def download_video(self, fid, path):
            if not self.fired:
                self.fired = True
                deliver(jobs, self, FakeFfmpeg(), published)  # replica B, de principio a fin
            super().download_video(fid, path)  # KeyError: el video ya no existe

    storage = ReplicaA()
    deliver(jobs, storage, FakeFfmpeg(), published)

    # Antes: A devolvia el trabajo terminado a "queued" y lo publicaba en la cola de reintento;
    # en las entregas siguientes no habia video y acababa "failed" con el audio ya hecho.
    assert jobs.doc["status"] == "done", jobs.doc
    assert jobs.doc["error"] is None
    assert jobs.doc["output_fid"] in storage.outputs
    assert [q for q, _ in published] == [CONFIG.mp3_queue]


def test_a_stale_duplicate_that_finishes_last_does_not_replace_the_result():
    # Las dos replicas convierten el mismo video; B (que lo reclamo despues) termina primero.
    jobs, storage, published = FakeJobs(), Storage(), []

    class SlowFfmpeg(FakeFfmpeg):
        def convert(self, src, dst, options, total, on_progress):
            super().convert(src, dst, options, total, on_progress)
            deliver(jobs, storage, FakeFfmpeg(), published)  # replica B termina mientras tanto

    deliver(jobs, storage, SlowFfmpeg(), published)

    # Antes: A sobrescribia output_fid (el audio de B quedaba huerfano en GridFS para siempre),
    # intentaba borrar otra vez el video y el usuario recibia dos correos.
    assert jobs.doc["status"] == "done"
    assert set(storage.outputs) == {jobs.doc["output_fid"]}
    assert [q for q, _ in published] == [CONFIG.mp3_queue]


class _Col:
    def __init__(self):
        self.filters = []

    def update_one(self, flt, update):
        self.filters.append(flt)
        return type("R", (), {"matched_count": 0})()

    def find_one_and_update(self, flt, update, projection):
        self.filters.append(flt)
        return None


def test_mongo_writes_are_fenced_by_the_attempt():
    jobs = MongoJobs.__new__(MongoJobs)
    jobs.col = _Col()
    assert jobs.transition("job1", 2, status="queued") is False
    assert jobs.finish("job1", attempt=2, status="done") is False
    assert jobs.report_progress("job1", 50.0) is False
    owned = {"_id": "job1", "status": "processing", "attempts": 2}
    assert jobs.col.filters == [
        owned,
        {**owned, "cancel_requested": {"$ne": True}},
        {"_id": "job1", "status": "processing"},  # no pisa el 100 de un trabajo terminado
    ]


class _OperatorError(Exception):
    """Lo que hace pymongo con un operador desconocido: OperationFailure en cada intento."""


class RecordingJobs(FakeJobs):
    def __init__(self):
        super().__init__()
        self.lookups = []

    def get(self, job_id):
        self.lookups.append(job_id)
        if isinstance(job_id, dict):
            if any(k not in ("$ne", "$gt", "$exists") for k in job_id):
                raise _OperatorError(f"unknown operator: {next(iter(job_id))}")
            return dict(self.doc)  # {"$ne": null} coincide con cualquier trabajo
        return super().get(job_id)


@pytest.mark.parametrize(
    "job_id",
    [{"$ne": None}, {"$where": "1"}, 42, None, ""],
    ids=["ne", "where", "int", "null", "vacio"],
)
def test_a_non_string_job_id_goes_to_the_dead_letter_queue(job_id):
    jobs, published = RecordingJobs(), []
    body = json.dumps({"job_id": job_id}).encode()
    process(
        Worker(Storage(), jobs, CONFIG, runner=FakeFfmpeg(), clock=Clock()),
        body,
        lambda q, m: published.append((q, m)),
        Config(max_attempts=3),
    )
    # Antes: {"$ne": null} convertia el trabajo de otro usuario y {"$where": ...} hacia fallar a
    # Mongo, el consumer lo mandaba a la cola de reintento y volvia cada 5 s para siempre.
    assert jobs.lookups == []
    assert jobs.doc["status"] == "queued" and jobs.doc["attempts"] == 0
    assert [q for q, _ in published] == [CONFIG.dead_letter_queue]
