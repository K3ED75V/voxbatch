from array import array
import math
import sys

from .models import RATE


def samples_from_pcm(pcm):
    samples = array("h")
    samples.frombytes(pcm)
    if sys.byteorder != "little":
        samples.byteswap()
    return samples


def process_pcm(pcm, settings):
    """Ajusta el PCM antes de codificar, conservando el margen de pico."""
    if not settings.trim_silence and settings.normalize_dbfs is None:
        return pcm
    samples = samples_from_pcm(pcm)
    if not samples:
        raise ValueError("Audio PCM vacío.")
    if settings.trim_silence:
        threshold = 32768 * 10 ** (-45 / 20)
        audible = (i for i, value in enumerate(samples) if abs(value) >= threshold)
        first = next(audible, None)
        if first is not None:
            last = first
            for last in audible:
                pass
            margin = int(.08 * RATE)
            samples = samples[max(0, first - margin): min(len(samples), last + margin + 1)]
    if settings.normalize_dbfs is not None:
        peak = max(abs(v) for v in samples)
        rms = math.sqrt(sum(v * v for v in samples) / len(samples))
        if rms:
            gain = min(32768 * 10 ** (settings.normalize_dbfs / 20) / rms, 32700 / peak)
            samples = array("h", (max(-32768, min(32767, round(v * gain))) for v in samples))
    if sys.byteorder != "little":
        samples.byteswap()
    return samples.tobytes()


def audio_warning(pcm, text):
    duration = len(pcm) / (2 * RATE)
    words = len(text.split())
    if words >= 5 and duration < words / 8:
        return "Duración inusualmente corta para el texto."
    if not any(pcm) or max((abs(v) for v in samples_from_pcm(pcm)), default=0) < 50:
        return "El audio recibido es silencioso o tiene un nivel muy bajo."
    return ""
