import io
import json

ANA = "ana@example.com"


def test_subidas_en_paralelo_no_superan_el_limite_de_activos(client, deps, ana, upload):
    # Limite de 3 (conftest). Con 2 en curso, dos subidas simultaneas (la UI sube de a 2)
    # pasaban el conteo antes de que cualquiera creara su trabajo: quedaban 4 activos.
    for i in range(2):
        assert upload(ana, data=f"previo-{i}".encode()).status_code == 202

    storage = deps["storage"]
    put_video = storage.put_video
    otra = {}

    def put_video_mientras_llega_otra(stream, filename, content_type):
        # Guardar el video en GridFS tarda; en ese hueco termina otra subida del usuario.
        if not otra:
            otra["en_curso"] = True
            otra["resp"] = upload(ana, data=b"video-b", filename="b.mp4")
        return put_video(stream, filename, content_type)

    storage.put_video = put_video_mientras_llega_otra
    primera = upload(ana, data=b"video-a", filename="a.mp4")

    assert sorted([primera.status_code, otra["resp"].status_code]) == [202, 429]
    assert deps["jobs"].count_active(ANA) == 3
    # La rechazada no deja nada: ni trabajo, ni video en GridFS, ni mensaje en la cola.
    assert len(deps["jobs"].docs) == 3
    assert len(storage.videos) == 3
    assert len(deps["publisher"].messages) == 3


def test_subida_sola_hasta_el_limite_sigue_funcionando(client, deps, ana, upload):
    for i in range(3):
        assert upload(ana, data=f"v-{i}".encode()).status_code == 202
    resp = upload(ana, data=b"v-extra")
    assert resp.status_code == 429
    assert resp.headers["Retry-After"] == "10"
    assert len(deps["storage"].videos) == 3


def test_registro_con_cuerpo_enorme_da_413_sin_llamar_a_auth(client, deps):
    # Sin autenticar, /api/register heredaba el limite de las subidas (500 MB en produccion):
    # el gateway (512 Mi) cargaba el JSON entero y lo reenviaba a auth (256 Mi).
    body = json.dumps({"email": "x@example.com", "password": "a" * 200_000})
    resp = client.post("/api/register", data=body, content_type="application/json")
    assert resp.status_code == 413
    assert "registro" in resp.get_json()["error"]
    assert deps["auth"].users == {}


def test_registro_chunked_enorme_da_413(client, deps):
    # Sin Content-Length (Transfer-Encoding: chunked) el limite se aplica al leer.
    body = json.dumps({"email": "x@example.com", "password": "a" * 200_000}).encode()
    resp = client.post(
        "/api/register",
        input_stream=io.BytesIO(body),
        content_type="application/json",
        environ_overrides={"wsgi.input_terminated": True},
    )
    assert resp.status_code == 413
    assert deps["auth"].users == {}


def test_registro_normal_sigue_funcionando(client, deps):
    resp = client.post(
        "/api/register", json={"email": "nueva@example.com", "password": "una-clave-larga"}
    )
    assert resp.status_code == 201
    assert "nueva@example.com" in deps["auth"].users
