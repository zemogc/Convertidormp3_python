"""ffprobe puede informar una duracion que no es un numero util (N/A, nan, inf o negativa)."""

import json
import subprocess

import pytest

from converter import ffmpeg


@pytest.fixture
def ffprobe_dice(monkeypatch):
    medidas = []

    def preparar(duracion):
        salida = json.dumps(
            {"streams": [{"codec_type": "audio"}], "format": {"duration": duracion}}
        )
        monkeypatch.setattr(
            ffmpeg.subprocess,
            "run",
            lambda *a, **k: subprocess.CompletedProcess(a, 0, stdout=salida, stderr=""),
        )
        monkeypatch.setattr(ffmpeg, "scan_duration", lambda path: medidas.append(path) or 12.5)
        return medidas

    return preparar


@pytest.mark.parametrize("duracion", ["nan", "inf", "-inf", "-3.2", "0", "N/A"])
def test_una_duracion_que_no_sirve_se_mide_recorriendo_el_audio(ffprobe_dice, duracion):
    # Antes nan o inf llegaban al JSON de la API (NaN/Infinity, que el navegador no lee),
    # una negativa rompia el contador de segundos de audio y 0 dejaba la barra sin porcentaje.
    medidas = ffprobe_dice(duracion)
    assert ffmpeg.probe("entrada") == 12.5
    assert medidas == ["entrada"]


def test_una_duracion_valida_no_recorre_el_audio(ffprobe_dice):
    medidas = ffprobe_dice("7.040000")
    assert ffmpeg.probe("entrada") == pytest.approx(7.04)
    assert medidas == []
