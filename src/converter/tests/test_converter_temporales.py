"""Los directorios de trabajo que deja un worker muerto (OOMKill) se borran al arrancar."""

import fcntl
import os
import tempfile

import pytest

from converter import consumer


def stale_dir(root, name="convert-abc123"):
    path = root / name
    path.mkdir()
    (path / "input").write_bytes(b"x" * 1024)  # el video descargado (hasta 500 MB)
    (path / "output.mp3").write_bytes(b"parcial")
    return path


def test_stale_work_dirs_are_removed_and_the_rest_is_kept(tmp_path):
    from converter.worker import remove_stale_tempdirs

    stale = stale_dir(tmp_path)
    other = tmp_path / "otra-cosa"
    other.mkdir()
    loose = tmp_path / "convert-no-es-directorio"
    loose.write_text("x")

    assert remove_stale_tempdirs(str(tmp_path)) == 1
    assert not stale.exists()
    assert other.exists() and loose.exists()


def test_a_work_dir_in_use_by_a_live_worker_is_kept(tmp_path):
    from converter.worker import remove_stale_tempdirs

    busy = stale_dir(tmp_path, "convert-en-uso")
    fd = os.open(busy, os.O_RDONLY | os.O_DIRECTORY)
    try:
        fcntl.flock(fd, fcntl.LOCK_EX)  # otro proceso convirtiendo (mismo /tmp compartido)
        assert remove_stale_tempdirs(str(tmp_path)) == 0
        assert (busy / "input").exists()
    finally:
        os.close(fd)


class _Stop(Exception):
    pass


def test_the_consumer_cleans_up_before_taking_messages(tmp_path, monkeypatch):
    # /tmp es un emptyDir: sobrevive al reinicio del contenedor tras un OOMKill, y la limpieza
    # de TemporaryDirectory no corrio. Antes cada caida dejaba el video y la salida parcial
    # hasta llenar el sizeLimit de 2 GiB y que el kubelet desalojara el pod.
    stale = stale_dir(tmp_path)
    monkeypatch.setattr(tempfile, "tempdir", str(tmp_path))

    def stop(port):
        raise _Stop

    monkeypatch.setattr(consumer, "start_http_server", stop)
    with pytest.raises(_Stop):
        consumer.main()
    assert not stale.exists()
