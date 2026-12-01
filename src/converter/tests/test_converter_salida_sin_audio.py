"""Un recorte posterior al final de la pista de audio no termina "done" con un archivo vacio."""

import json
import shutil
import subprocess

import pytest
from converter.config import Config
from converter.worker import Worker

needs_ffmpeg = pytest.mark.skipif(shutil.which("ffmpeg") is None, reason="requiere ffmpeg")
CONFIG = Config()


def opts(**kw):
    base = {"format": "mp3", "bitrate": 128, "start": None, "end": None, "normalize": False}
    return {**base, "title": None, "artist": None, **kw}


class Storage:
    def __init__(self, video):
        self.video = video
        self.outputs = {}

    def download_video(self, fid, path):
        shutil.copyfile(self.video, path)

    def put_output(self, path, filename, metadata):
        with open(path, "rb") as fh:
            self.outputs["out1"] = fh.read()
        return "out1"

    def delete_output(self, fid):
        self.outputs.pop(fid, None)

    def delete_video(self, fid):
        pass


class Jobs:
    def __init__(self, options):
        self.doc = {
            "_id": "job1",
            "owner": "ana@example.com",
            "output_name": f"clip.{options['format']}",
            "options": options,
            "status": "queued",
            "attempts": 0,
            "video_fid": "vid1",
        }

    def get(self, job_id):
        return dict(self.doc)

    def start(self, job_id):
        self.doc.update(status="processing", attempts=self.doc["attempts"] + 1)
        return dict(self.doc)

    def update(self, job_id, **fields):
        self.doc.update(fields)

    def finish(self, job_id, **fields):
        self.doc.update(fields)
        return True

    def report_progress(self, job_id, progress):
        return False

    def cancel_requested(self, job_id):
        return False


@pytest.fixture(scope="module")
def video_with_short_audio(tmp_path_factory):
    # Video de 6 s cuyo audio dura 2 s (habitual en grabaciones de pantalla): la duracion del
    # contenedor es 6 s, asi que un inicio en 0:04 pasa la validacion de clip_duration.
    path = tmp_path_factory.mktemp("media") / "video.mp4"
    subprocess.run(
        [
            "ffmpeg", "-v", "error", "-y",
            "-f", "lavfi", "-i", "color=c=black:s=64x64:d=6",
            "-f", "lavfi", "-i", "sine=d=2",
            "-c:v", "mpeg4", "-c:a", "aac", str(path),
        ],
        check=True,
    )  # fmt: skip
    return path


def convert(video, options):
    jobs, storage, published = Jobs(options), Storage(video), []
    Worker(storage, jobs, CONFIG).handle(
        json.dumps({"job_id": "job1"}).encode(), lambda queue, _: published.append(queue)
    )
    return jobs.doc, storage, published


FORMATS = [("mp3", 128), ("m4a", 128), ("ogg", 128), ("opus", 64), ("flac", None), ("wav", None)]


@needs_ffmpeg
@pytest.mark.parametrize("fmt,bitrate", FORMATS)
def test_trim_after_the_audio_ends_fails_instead_of_an_empty_done(
    video_with_short_audio, fmt, bitrate
):
    # Antes: ffmpeg salia con 0, el trabajo quedaba "done" con un archivo de solo cabeceras,
    # duracion 2 s (la estimada del recorte) y se enviaba el email de "tu audio esta listo".
    doc, storage, published = convert(
        video_with_short_audio, opts(format=fmt, bitrate=bitrate, start=4.0)
    )
    assert doc["status"] == "failed", doc
    assert "no tiene audio" in doc["error"]
    assert storage.outputs == {}
    assert published == [CONFIG.dead_letter_queue]  # sin reintentos ni notificacion


@needs_ffmpeg
@pytest.mark.parametrize("fmt,bitrate", FORMATS)
def test_very_short_trims_still_finish(video_with_short_audio, fmt, bitrate):
    doc, storage, published = convert(
        video_with_short_audio, opts(format=fmt, bitrate=bitrate, start=1.0, end=1.02)
    )
    assert doc["status"] == "done", doc
    assert doc["duration"] > 0
    assert storage.outputs["out1"]
    assert published == [CONFIG.mp3_queue]
