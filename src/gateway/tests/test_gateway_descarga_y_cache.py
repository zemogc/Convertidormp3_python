"""Descarga con nombre sin letras ASCII y acierto de cache mientras se borra el original."""

from test_gateway_api import finish


def test_ascii_fallback_is_not_a_dotfile(client, deps, ana, upload):
    job = upload(ana, filename="日本語.mp4").json
    assert job["output_name"] == "日本語.mp3"
    finish(deps, job["id"], b"audio")
    resp = client.get(f"/api/jobs/{job['id']}/download", headers=ana)
    assert resp.status_code == 200
    disp = resp.headers["Content-Disposition"]
    assert 'filename=".mp3"' not in disp, disp
    assert 'filename="audio.mp3"' in disp, disp


def test_concurrent_delete_does_not_break_cache_hit(client, deps, ana, beto, upload):
    original = upload(ana, data=b"same").json
    finish(deps, original["id"])

    storage = deps["storage"]
    real_open = storage.open_output
    fired = []

    def open_output(fid):
        out = real_open(fid)
        if not fired:
            fired.append(1)
            # Otra peticion (otro hilo de gunicorn) borra el original justo ahora.
            assert client.delete(f"/api/jobs/{original['id']}", headers=ana).status_code == 204
        return out

    storage.open_output = open_output
    copy = upload(beto, data=b"same").json
    storage.open_output = real_open

    if copy["status"] == "done":
        # Si se sirvio desde cache, el audio tiene que poder descargarse.
        resp = client.get(f"/api/jobs/{copy['id']}/download", headers=beto)
        assert resp.status_code == 200, resp.json
    else:
        assert copy["status"] == "queued"  # alternativa valida: conversion real
