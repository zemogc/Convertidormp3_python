"""Lo que pasa despues de convertir: los fallos secundarios no deben rehacer el trabajo."""

import json

from converter.worker import Worker
from test_converter_worker import CONFIG, Clock, FakeFfmpeg, FakeJobs, FakeStorage, run


def test_a_failed_notification_does_not_retry_a_finished_job():
    # El audio ya esta en GridFS: si RabbitMQ rechaza el aviso por email, reconvertir
    # gastaria CPU y duplicaria la salida. El trabajo debe quedar "done" sin reintentos.
    jobs = FakeJobs()
    calls = []

    def publish(queue, message):
        calls.append(queue)
        raise ConnectionError("broker caido")

    worker = Worker(FakeStorage(), jobs, CONFIG, runner=FakeFfmpeg(), clock=Clock())
    worker.handle(json.dumps({"job_id": "job1", "video_fid": "vid1"}).encode(), publish)

    assert jobs.doc["status"] == "done"
    assert jobs.doc["output_fid"] == "out1"
    assert jobs.doc["attempts"] == 1
    assert calls == [CONFIG.mp3_queue]  # ni cola de reintentos ni de muertos


def test_job_stays_done_when_the_original_video_cannot_be_deleted():
    class StickyStorage(FakeStorage):
        def delete_video(self, fid):
            raise ConnectionError("GridFS no responde")

    jobs = FakeJobs()
    storage, published = run(jobs, FakeFfmpeg(), storage=StickyStorage())

    assert jobs.doc["status"] == "done"
    assert storage.outputs["out1"][0] == b"mp3-data"
    # No se borro: la referencia se conserva para poder limpiarlo despues.
    assert jobs.doc["video_fid"] == "vid1"
    assert [q for q, _ in published] == [CONFIG.mp3_queue]


def test_duration_falls_back_to_the_clip_estimate_when_probing_the_output_breaks():
    class FlakyProbe(FakeFfmpeg):
        def probe(self, path):
            if path.endswith("input"):
                return 30.0
            raise OSError("ffprobe no arranco")

    jobs = FakeJobs(options={"format": "mp3", "bitrate": 192, "start": 5, "end": 20})
    run(jobs, FlakyProbe())

    assert jobs.doc["status"] == "done"
    assert jobs.doc["duration"] == 15.0  # recorte de 0:05 a 0:20
