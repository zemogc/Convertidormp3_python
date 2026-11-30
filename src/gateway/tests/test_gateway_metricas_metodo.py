"""El metodo HTTP de la peticion no puede crear series de metricas sin limite."""

import uuid

from gateway import metrics


def _methods_in_metrics() -> set[str]:
    return {
        sample.labels["method"]
        for family in metrics.REQUESTS.collect()
        for sample in family.samples
        if "method" in sample.labels
    }


def test_unknown_http_methods_share_one_label(client):
    # Cualquier token es un metodo valido para gunicorn y Flask (responde 405): un cliente
    # podia generar millones de series distintas con "AAAA", "AAAB"...
    invented = [f"X{uuid.uuid4().hex[:8].upper()}" for _ in range(3)]
    for method in invented:
        assert client.open("/", method=method).status_code == 405
        assert client.open("/api/jobs", method=method).status_code == 405

    labels = _methods_in_metrics()
    assert not labels & set(invented), labels
    assert "OTHER" in labels
    assert labels <= metrics.HTTP_METHODS | {"OTHER"}, labels


def test_standard_methods_keep_their_label(client):
    client.get("/healthz")
    client.open("/healthz", method="DELETE")  # 405, pero es un metodo estandar
    labels = _methods_in_metrics()
    assert {"GET", "DELETE"} <= labels
