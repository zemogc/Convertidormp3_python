"""La UI sigue el progreso por SSE aunque una reconexion reciba un 5xx transitorio.

Se ejecuta la funcion watch() real de static/app.js en Node, con fetch y setTimeout
simulados. Sin Node (no es dependencia del proyecto) la prueba se omite; los runners
ubuntu de GitHub Actions lo traen instalado.
"""

import json
import re
import shutil
import subprocess
from pathlib import Path

import pytest

APP_JS = Path(__file__).resolve().parents[1] / "gateway" / "static" / "app.js"
NODE = shutil.which("node")

HARNESS = r"""
const vm = require("vm");
const [source, scenario] = [process.argv[1], JSON.parse(process.argv[2])];
const responses = scenario.responses.slice();
const timers = [];
const seen = [];
const ctx = {
  state: { token: "t", watching: new Set() },
  FINAL: new Set(["done", "failed", "canceled"]),
  document: { getElementById: () => ({}) },
  updateJob: (_el, job) => seen.push(job.status),
  setTimeout: (fn, ms) => timers.push({ fn, ms }),
  api: async () => {
    const next = responses.shift();
    if (next === undefined) throw new Error("sin mas respuestas");
    if (next.network_error) throw new TypeError("Failed to fetch");
    const body = next.events.map((s) => `event: job\ndata: ${JSON.stringify({ status: s })}\n\n`);
    return new Response(body.join(""), { status: next.status });
  },
  Response, TextDecoderStream, JSON, Math,
};
vm.createContext(ctx);
vm.runInContext(source + "\nthis.watch = watch;", ctx);
(async () => {
  const delays = [];
  await ctx.watch("job1", scenario.retries || 0);
  for (let i = 0; i < 50 && timers.length; i++) {
    const { fn, ms } = timers.shift();
    delays.push(ms);
    fn();
    await new Promise((r) => setImmediate(r));
    await new Promise((r) => setTimeout(r, 5));
  }
  console.log(JSON.stringify({ seen, delays, pending: responses.length }));
})();
"""


def _watch_source() -> str:
    text = APP_JS.read_text(encoding="utf-8")
    match = re.search(r"^async function watch\(.*?^}\n", text, re.S | re.M)
    assert match, "no se encontro watch() en app.js"
    return match.group(0)


def _run(responses, retries=0) -> dict:
    scenario = json.dumps({"responses": responses, "retries": retries})
    out = subprocess.run(
        [NODE, "-e", HARNESS, _watch_source(), scenario],
        capture_output=True,
        text=True,
        timeout=30,
    )
    assert out.returncode == 0, out.stderr
    return json.loads(out.stdout.strip().splitlines()[-1])


def ok(*events):
    return {"status": 200, "events": list(events)}


pytestmark = pytest.mark.skipif(NODE is None, reason="node no esta instalado")


@pytest.mark.parametrize("status", [502, 503, 504])
def test_un_5xx_al_reconectar_no_corta_el_seguimiento(status):
    # El stream se corta (reinicio del gateway), la reconexion recibe un 5xx y la siguiente
    # ya funciona: el trabajo tiene que llegar a "done" en la UI.
    result = _run([ok("processing"), {"status": status, "events": []}, ok("processing", "done")])
    assert result["seen"] == ["processing", "processing", "done"], result
    assert result["pending"] == 0


@pytest.mark.parametrize("status", [401, 403, 404])
def test_un_4xx_detiene_el_seguimiento(status):
    result = _run([{"status": status, "events": []}, ok("done")])
    assert result["delays"] == [], result
    assert result["pending"] == 1


def test_el_cupo_de_reintentos_se_renueva_tras_recibir_datos():
    # Cada corte despues de recibir eventos empieza el backoff de cero: antes el contador
    # nunca volvia a 0 y tras 20 cortes en total (aunque cada conexion hubiera ido bien)
    # la UI dejaba de seguir el trabajo.
    result = _run([ok("processing"), ok("processing"), ok("processing", "done")], retries=19)
    assert result["seen"] == ["processing", "processing", "processing", "done"], result
    assert result["delays"] == [1000, 1000], result


def test_un_corte_de_red_se_reintenta_con_backoff():
    result = _run([{"network_error": True}, {"network_error": True}, ok("done")])
    assert result["seen"] == ["done"], result
    assert result["delays"] == [1000, 2000], result
