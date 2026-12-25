"""Construccion y ejecucion de comandos ffmpeg/ffprobe con reporte de progreso."""

import json
import math
import re
import subprocess
import tempfile
from array import array
from collections.abc import Callable, Iterable

# formato -> argumentos del codec (sin bitrate)
CODECS = {
    "mp3": ["-c:a", "libmp3lame", "-id3v2_version", "3"],
    "m4a": ["-c:a", "aac", "-movflags", "+faststart"],
    # libvorbis solo acepta un rango de bitrate que depende de canales y frecuencia: sin
    # fijarlos, una fuente mono o 5.1 fallaba con bitrates validos del gateway (64-320k).
    # En estereo a 44,1 kHz se acepta todo ese rango.
    "ogg": ["-c:a", "libvorbis", "-ac", "2", "-ar", "44100"],
    "opus": ["-c:a", "libopus"],
    "flac": ["-c:a", "flac"],
    "wav": ["-c:a", "pcm_s16le"],
}
# Normalizacion de sonoridad EBU R128 (el estandar de streaming: -16 LUFS)
LOUDNORM = "loudnorm=I=-16:TP=-1.5:LRA=11"
# Forma de onda: cantidad de barras y frecuencia de muestreo usada para calcularla.
WAVEFORM_POINTS = 160
WAVEFORM_RATE = 8000
# Prefijo de contexto de los mensajes de ffmpeg: "[aist#0:0/none @ 0x55d0c3a4b7c0] ".
_LOG_PREFIX = re.compile(r"^\[[^\]]* @ 0x[0-9a-fA-F]+\]\s*")


class PermanentError(Exception):
    """El archivo no se puede convertir; reintentar no sirve de nada."""


class FfmpegError(Exception):
    pass


class Canceled(Exception):
    """El usuario cancelo el trabajo mientras se convertia."""


def probe(path: str) -> float:
    """Devuelve la duracion en segundos. Falla si el archivo no tiene audio."""
    result = subprocess.run(
        [
            "ffprobe",
            "-v",
            "error",
            "-print_format",
            "json",
            "-show_entries",
            "format=duration:stream=codec_type",
            path,
        ],
        capture_output=True,
        text=True,
    )
    if result.returncode != 0:
        raise PermanentError("el archivo no es un video o audio valido")
    info = json.loads(result.stdout or "{}")
    if not any(s.get("codec_type") == "audio" for s in info.get("streams", [])):
        raise PermanentError("el archivo no tiene pista de audio")
    try:
        duration = float(info["format"]["duration"])
    except (KeyError, TypeError, ValueError):
        duration = math.nan
    # Grabaciones en streaming (.webm del navegador, .mkv por pipe) no traen la duracion
    # en la cabecera, y archivos danados la traen como nan, inf o negativa (llegaba asi al
    # JSON de la API y al contador de segundos): en esos casos se mide recorriendo el audio.
    if math.isfinite(duration) and duration > 0:
        return duration
    return scan_duration(path)


def scan_duration(path: str) -> float:
    """Mide la duracion copiando el audio a /dev/null, sin decodificarlo.

    Solo lee paquetes, asi que tarda una fraccion de segundo incluso en
    archivos largos; con eso la conversion puede mostrar un porcentaje real.
    """
    result = subprocess.run(
        [
            "ffmpeg", "-v", "error", "-nostdin", "-i", path, "-map", "0:a:0",
            "-c", "copy", "-f", "null", "-progress", "pipe:1", "-",
        ],
        capture_output=True,
        text=True,
    )  # fmt: skip
    seconds = 0.0
    for line in result.stdout.splitlines():
        key, _, value = line.partition("=")
        if key == "out_time_us" and value.isdigit():
            seconds = int(value) / 1_000_000
    return seconds


def clip_duration(total: float, options: dict) -> float:
    start = options.get("start") or 0.0
    end = options.get("end")
    stop = min(end, total) if end and total else (end or total)
    if total and start >= total:
        raise PermanentError("el inicio del recorte es posterior al final del video")
    return max(stop - start, 0.0)


def build_command(src: str, dst: str, options: dict) -> list[str]:
    fmt = options["format"]
    start, end = options.get("start"), options.get("end")
    cmd = ["ffmpeg", "-hide_banner", "-nostdin", "-y", "-loglevel", "error"]
    # -ss/-t antes de -i: busqueda rapida, ffmpeg no decodifica lo que se descarta.
    # Decimal fijo: ":g" pasa a notacion exponencial desde 1e6 s (ffmpeg la rechaza)
    # y recorta a 6 cifras (3:00:00.25 salia como 10800.2).
    if start:
        cmd += ["-ss", f"{start:.3f}"]
    if end:
        cmd += ["-t", f"{end - (start or 0):.3f}"]
    cmd += ["-i", src, "-vn", "-map", "0:a:0", "-map_metadata", "-1"]
    if options.get("normalize"):
        # loudnorm trabaja a 192 kHz; se vuelve a una frecuencia normal a la salida.
        cmd += ["-af", LOUDNORM, "-ar", "48000" if fmt == "opus" else "44100"]
    cmd += CODECS[fmt]
    if options.get("bitrate"):
        cmd += ["-b:a", f"{options['bitrate']}k"]
    for key in ("title", "artist"):
        if options.get(key):
            cmd += ["-metadata", f"{key}={options[key]}"]
    cmd += ["-progress", "pipe:1", "-nostats", dst]
    return cmd


def parse_progress(lines: Iterable[str], total: float, on_progress: Callable[[float | None], None]):
    """Lee la salida de `-progress` y reporta un porcentaje 0-100.

    Si no se conoce la duracion reporta None: no hay porcentaje, pero el
    callback igual se ejecuta (lo usa el worker para detectar cancelaciones).
    """
    for line in lines:
        key, _, value = line.strip().partition("=")
        # out_time_ms tambien viene en microsegundos (bug historico de ffmpeg).
        if key in ("out_time_us", "out_time_ms"):
            try:
                seconds = int(value) / 1_000_000
            except ValueError:
                continue
            on_progress(min(max(seconds / total * 100, 0.0), 99.9) if total > 0 else None)
        elif key == "progress" and value == "end":
            on_progress(100.0)


def convert(
    src: str, dst: str, options: dict, total: float, on_progress: Callable[[float | None], None]
) -> None:
    cmd = build_command(src, dst, options)
    # stderr a un archivo: si fuera un pipe sin leer podria llenarse y bloquear ffmpeg.
    # El "with" de Popen cierra el pipe de -progress al salir; antes quedaba abierto hasta
    # que lo recogia el recolector (ResourceWarning: unclosed file) en cada conversion.
    with (
        tempfile.TemporaryFile(mode="w+") as err,
        subprocess.Popen(cmd, stdout=subprocess.PIPE, stderr=err, text=True) as proc,
    ):
        assert proc.stdout is not None
        try:
            parse_progress(proc.stdout, total, on_progress)
        except BaseException:
            # Cancelacion (o cualquier error en el callback): no dejar ffmpeg huerfano.
            proc.kill()
            proc.wait()
            raise
        code = proc.wait()
        if code != 0:
            err.seek(0)
            raise FfmpegError(error_message(err.read(), code))


def error_message(stderr: str, code: int) -> str:
    """Resume el stderr de ffmpeg conservando la causa.

    ffmpeg termina con un resumen generico ("Error opening output files: Invalid argument",
    "Conversion failed!"); la causa ("no decoder found...") viene en la primera linea.
    """
    lines = [_LOG_PREFIX.sub("", line).strip() for line in stderr.splitlines()]
    lines = [line for line in lines if line]
    if not lines:
        return f"ffmpeg salio con codigo {code}"
    cause, summary = lines[0], lines[-1]
    return cause if cause == summary else f"{cause} ({summary})"


def waveform(path: str, duration: float, points: int = WAVEFORM_POINTS) -> list[float]:
    """Envolvente de picos normalizada (0-1) para dibujar la forma de onda.

    Decodifica a PCM mono de 16 bits en streaming y toma el pico de cada tramo,
    asi la memoria usada no depende de la duracion del audio.
    """
    bucket = max(int(duration * WAVEFORM_RATE) // points, 1)
    cmd = [
        "ffmpeg", "-v", "error", "-nostdin", "-i", path,
        "-ac", "1", "-ar", str(WAVEFORM_RATE), "-f", "s16le", "-",
    ]  # fmt: skip
    proc = subprocess.Popen(cmd, stdout=subprocess.PIPE, stderr=subprocess.DEVNULL)
    assert proc.stdout is not None
    peaks: list[int] = []
    try:
        while data := proc.stdout.read(bucket * 2):
            samples = array("h")
            samples.frombytes(data[: len(data) // 2 * 2])
            if samples:
                peaks.append(max(max(samples), -min(samples)))
    finally:
        proc.stdout.close()
        proc.wait()
    return normalize_peaks(peaks, points)


def normalize_peaks(peaks: list[int], points: int) -> list[float]:
    """Reduce a `points` barras (maximo por grupo) y escala a 0-1."""
    if len(peaks) > points:
        size = len(peaks) / points
        peaks = [
            max(peaks[int(i * size) : max(int((i + 1) * size), int(i * size) + 1)])
            for i in range(points)
        ]
    top = max(peaks, default=0) or 1
    return [round(p / top, 3) for p in peaks]
