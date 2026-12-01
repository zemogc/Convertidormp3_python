"""Nombres de archivo muy largos: el audio se tiene que poder guardar en disco."""

import re
from urllib.parse import unquote

import pytest

# ext4 y APFS: 255 bytes por nombre de archivo. Con mas, "curl -OJ" (el ejemplo del README)
# falla con "Failed writing header" y el sistema responde "File name too long".
FS_NAME_LIMIT = 255


def _download_names(resp) -> tuple[str, str]:
    header = resp.headers["Content-Disposition"]
    ascii_name = re.search(r'filename="([^"]*)"', header).group(1)
    utf8_name = unquote(re.search(r"filename\*=UTF-8''(\S+)", header).group(1))
    return ascii_name, utf8_name


@pytest.mark.parametrize(
    "stem",
    [
        "a" * 300,  # ASCII
        "गीत" * 100,  # devanagari: 3 bytes por caracter, con marcas combinantes
        "canción " * 40,  # mezcla con espacios: no termina en espacio tras el recorte
    ],
    ids=["ascii", "devanagari", "mixto"],
)
def test_long_upload_name_fits_in_a_filename(client, ana, upload, deps, stem):
    resp = upload(ana, filename=f"{stem}.mp4", format="m4a")
    assert resp.status_code == 202
    name = resp.json["output_name"]
    assert name.endswith(".m4a")
    assert len(name.encode()) <= FS_NAME_LIMIT, len(name.encode())
    assert stem.startswith(name.removesuffix(".m4a"))  # prefijo del original, sin cortar letras
    assert not name.removesuffix(".m4a").endswith((" ", ".", "_"))

    job = deps["jobs"].docs[resp.json["id"]]
    job.update(status="done", output_fid="o1")
    deps["storage"].outputs["o1"] = b"audio"
    download = client.get(f"/api/jobs/{job['_id']}/download", headers=ana)
    assert download.status_code == 200
    for saved_as in _download_names(download):
        assert len(saved_as.encode()) <= FS_NAME_LIMIT


def test_short_names_are_unchanged(ana, upload):
    assert upload(ana, filename="Mi canción.mp4").json["output_name"] == "Mi canción.mp3"
