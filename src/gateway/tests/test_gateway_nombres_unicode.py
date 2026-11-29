"""Nombres de archivo fuera de ASCII: el nombre de salida conserva las marcas combinantes."""

import unicodedata

import pytest


@pytest.mark.parametrize(
    "filename,expected",
    [
        ("नमस्ते दुनिया.mp4", "नमस्ते दुनिया.mp3"),
        ("สวัสดี.mp4", "สวัสดี.mp3"),
        (unicodedata.normalize("NFD", "Canción de cumpleaños.mp4"), "Canción de cumpleaños.mp3"),
    ],
)
def test_nombre_de_salida_conserva_las_marcas_combinantes(ana, upload, filename, expected):
    resp = upload(ana, filename=filename)
    assert resp.status_code == 202
    assert resp.get_json()["output_name"] == expected
