"""Tiempos de recorte absurdamente grandes: 400, no Infinity en el JSON ni un 500."""

import json

import pytest
from gateway.options import OptionsError, parse_time


def _strict_json(data: bytes):
    # JSON.parse del navegador rechaza Infinity/NaN; json.loads de Python los acepta.
    def reject(constant):
        raise ValueError(f"constante no valida en JSON: {constant}")

    return json.loads(data, parse_constant=reject)


@pytest.mark.parametrize(
    "raw",
    [
        "9" * 400,  # float() da inf
        "1" * 5000 + ":00",  # int() se niega a convertir mas de 4300 cifras (ValueError)
        "10000000000000",  # finito, pero ffmpeg no lo representa (-t/-ss fuera de rango)
        "1000:00:00",
    ],
)
def test_parse_time_rejects_out_of_range(raw):
    with pytest.raises(OptionsError):
        parse_time(raw)


def test_parse_time_still_accepts_long_trims():
    assert parse_time("999:59:59") == 999 * 3600 + 59 * 60 + 59


@pytest.mark.parametrize("field,value", [("end", "9" * 400), ("start", "1" * 5000 + ":00")])
def test_upload_with_out_of_range_time_is_rejected_and_list_stays_valid_json(
    client, ana, upload, field, value
):
    resp = upload(ana, **{field: value})
    assert resp.status_code == 400, resp.data[:200]
    # Antes: 202 con "end": Infinity y GET /api/jobs dejaba de ser JSON valido para siempre.
    _strict_json(client.get("/api/jobs", headers=ana).data)
