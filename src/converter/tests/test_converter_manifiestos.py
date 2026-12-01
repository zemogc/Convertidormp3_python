"""Un archivo subido no puede hacer que ffmpeg abra otras URLs (SSRF desde el converter)."""

import shutil
import threading
from http.server import BaseHTTPRequestHandler, HTTPServer

import pytest

from converter import ffmpeg

needs_ffmpeg = pytest.mark.skipif(shutil.which("ffmpeg") is None, reason="requiere ffmpeg")

OPTS = {"format": "mp3", "bitrate": 128, "start": None, "end": None, "normalize": False}


@pytest.fixture
def internal_service():
    """Un servicio HTTP "interno" que anota cada peticion que recibe."""
    hits = []

    class Handler(BaseHTTPRequestHandler):
        def do_GET(self):
            hits.append(self.path)
            self.send_response(404)
            self.send_header("Content-Length", "0")
            self.end_headers()

        def log_message(self, *args):
            pass

    server = HTTPServer(("127.0.0.1", 0), Handler)
    thread = threading.Thread(target=server.serve_forever, daemon=True)
    thread.start()
    yield f"http://127.0.0.1:{server.server_port}", hits
    server.shutdown()
    server.server_close()


def dash_manifest(base_url: str) -> str:
    # Un manifiesto MPEG-DASH es texto: cualquiera lo sube como "video" desde la UI o con curl.
    return f"""<?xml version="1.0" encoding="UTF-8"?>
<MPD xmlns="urn:mpeg:dash:schema:mpd:2011" type="static"
     profiles="urn:mpeg:dash:profile:isoff-on-demand:2011"
     mediaPresentationDuration="PT10S" minBufferTime="PT1S">
  <Period><AdaptationSet mimeType="audio/mp4">
    <Representation id="a" bandwidth="128000" codecs="mp4a.40.2">
      <BaseURL>{base_url}/admin/secreto.mp4</BaseURL>
    </Representation>
  </AdaptationSet></Period>
</MPD>
"""


@needs_ffmpeg
def test_probe_of_a_dash_manifest_does_not_fetch_its_urls(tmp_path, internal_service):
    url, hits = internal_service
    src = tmp_path / "input"  # el worker siempre guarda la subida con este nombre
    src.write_text(dash_manifest(url))

    with pytest.raises(ffmpeg.PermanentError):
        ffmpeg.probe(str(src))
    # Antes ffprobe pedia la URL del manifiesto desde dentro del cluster (auth, RabbitMQ,
    # metadatos de la nube...) y, si respondia con audio, el converter lo convertia.
    assert hits == []


@needs_ffmpeg
def test_conversion_and_duration_scan_of_a_manifest_do_not_fetch_its_urls(
    tmp_path, internal_service
):
    url, hits = internal_service
    src = tmp_path / "input"
    src.write_text(dash_manifest(url))

    ffmpeg.scan_duration(str(src))
    with pytest.raises(ffmpeg.FfmpegError):
        ffmpeg.convert(str(src), str(tmp_path / "out.mp3"), OPTS, 10.0, lambda _: None)
    assert hits == []


@needs_ffmpeg
def test_manifest_demuxers_are_left_out_but_common_containers_are_kept():
    allowed = ffmpeg.input_formats().split(",")
    for unsafe in ("dash", "hls", "concat", "sdp"):
        assert unsafe not in allowed
    for name in ("mov", "mp4", "matroska", "webm", "avi", "mp3", "wav", "ogg", "flac"):
        assert name in allowed
    cmd = ffmpeg.build_command("input", "out.mp3", OPTS)
    assert cmd.index("-format_whitelist") < cmd.index("-i")
