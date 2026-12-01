"""Cancelar mientras otra peticion borra, acierto de cache frente a un borrado a medias
y el 413 de un campo de texto demasiado grande."""

import io

from test_gateway_api import finish


def test_cancel_while_another_request_deletes_is_404_not_500(client, deps, ana, upload):
    job = upload(ana).json
    jobs = deps["jobs"]
    real_cancel = jobs.cancel

    def cancel(job_id):
        result = real_cancel(job_id)
        # Otra pestaña ve «Cancelado» y borra el trabajo antes de que esta respuesta salga.
        assert client.delete(f"/api/jobs/{job_id}", headers=ana).status_code == 204
        return result

    jobs.cancel = cancel
    resp = client.post(f"/api/jobs/{job['id']}/cancel", headers=ana)
    jobs.cancel = real_cancel

    assert resp.status_code == 404, resp.data
    assert resp.json == {"error": "trabajo no encontrado"}
    assert deps["storage"].videos == {}


def test_cache_hit_during_half_done_delete_does_not_point_to_deleted_audio(
    client, deps, ana, beto, upload
):
    original = upload(ana, data=b"same").json
    finish(deps, original["id"])

    storage, jobs = deps["storage"], deps["jobs"]
    real_delete_output, real_find_cached = storage.delete_output, jobs.find_cached
    pending = []

    def slow_delete_output(fid):
        # El hilo del borrado ya comprobo output_in_use y se queda sin CPU justo antes
        # de borrar el audio de GridFS.
        pending.append(fid)

    def find_cached(key):
        hit = real_find_cached(key)
        if hit and not pending:
            assert client.delete(f"/api/jobs/{original['id']}", headers=ana).status_code == 204
        return hit

    storage.delete_output, jobs.find_cached = slow_delete_output, find_cached
    copy = upload(beto, data=b"same").json
    storage.delete_output, jobs.find_cached = real_delete_output, real_find_cached
    for fid in pending:  # el borrado termina
        real_delete_output(fid)

    assert pending, "el borrado del original debia llegar a delete_output"
    if copy["status"] == "done":
        resp = client.get(f"/api/jobs/{copy['id']}/download", headers=beto)
        assert resp.status_code == 200, resp.json
    else:
        assert copy["status"] == "queued"  # alternativa valida: conversion real
        assert copy["cached"] is False


def test_cache_hit_still_served_when_source_is_alive(client, deps, ana, beto, upload):
    original = upload(ana, data=b"same").json
    finish(deps, original["id"])
    copy = upload(beto, data=b"same")
    assert copy.status_code == 200
    assert copy.json["cached"] is True


def test_oversized_text_field_is_not_reported_as_oversized_file(client, ana):
    # `curl -F "file=<video.mp4"` manda el video como campo de texto: 600 KB caben de sobra
    # en el limite de subida (1 MB en los tests), pero superan MAX_FORM_MEMORY_SIZE (500 KB).
    resp = client.post(
        "/api/jobs",
        headers=ana,
        data={"file": "x" * 600_000},
        content_type="multipart/form-data",
    )
    assert resp.status_code == 413
    assert "supera 1 MB" not in resp.json["error"], resp.json
    assert "campo 'file'" in resp.json["error"]


def test_oversized_file_keeps_its_message(client, ana):
    resp = client.post(
        "/api/jobs",
        headers=ana,
        data={"file": (io.BytesIO(b"x" * (1024 * 1024 + 1)), "big.mp4")},
        content_type="multipart/form-data",
    )
    assert resp.status_code == 413
    assert resp.json == {"error": "el archivo supera 1 MB"}
