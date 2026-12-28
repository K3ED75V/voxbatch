from dataclasses import dataclass, field
from pathlib import Path
import hashlib
import json
import math

MODEL = "gpt-realtime-2.1-mini"
VOICES = ("marin", "cedar", "alloy", "ash", "ballad", "coral", "echo", "sage", "shimmer", "verse")
DEFAULT_STYLE = "Habla en español de México, con dicción clara, ritmo natural y tono profesional."
MAX_TEXT = 100_000
SEGMENT_LIMIT = 4000
SAMPLE_RATES = (16000, 22050, 24000, 32000, 44100, 48000)
BITRATES = (64, 96, 128, 160, 192, 256, 320)
PROMPT_VERSION = 1
RATE = 24000


@dataclass(frozen=True)
class Settings:
    output: Path
    model: str = MODEL
    voice: str = "marin"
    instructions: str = DEFAULT_STYLE
    format: str = "mp3"
    concurrency: int = 3
    retries: int = 3
    timeout: float = 180
    overwrite: bool = False
    adaptive: bool = True
    segment_chars: int = SEGMENT_LIMIT
    sample_rate: int = RATE
    channels: int = 1
    bitrate: int = 96
    normalize_dbfs: float | None = None
    trim_silence: bool = False
    pronunciations: tuple[tuple[str, str], ...] = ()

    def __post_init__(self):
        if self.voice not in VOICES:
            raise ValueError("Voz no disponible: " + self.voice)
        if not self.model.startswith("gpt-realtime-"):
            raise ValueError("Selecciona un modelo compatible con OpenAI Realtime.")
        if self.format not in ("mp3", "wav"):
            raise ValueError("Formato de audio no válido.")
        if not 1 <= self.concurrency <= 20 or not 1 <= self.retries <= 10:
            raise ValueError("Procesos simultáneos: 1–20. Intentos: 1–10.")
        if not math.isfinite(self.timeout) or self.timeout <= 0:
            raise ValueError("El tiempo de espera debe ser positivo.")
        if not 100 <= self.segment_chars <= SEGMENT_LIMIT:
            raise ValueError("Segmentos: entre 100 y 4000 caracteres.")
        if self.sample_rate not in SAMPLE_RATES or self.channels not in (1, 2):
            raise ValueError("Frecuencia o canales de audio no válidos.")
        if self.bitrate not in BITRATES:
            raise ValueError("Bitrate no válido.")
        if self.normalize_dbfs is not None and (
                not math.isfinite(self.normalize_dbfs) or not -40 <= self.normalize_dbfs <= -6):
            raise ValueError("Normalización: entre -40 y -6 dBFS.")
        try:
            if not isinstance(self.pronunciations, (tuple, list)) or any(
                    not isinstance(pair, (tuple, list)) for pair in self.pronunciations):
                raise ValueError
            pairs = tuple(tuple(pair) for pair in self.pronunciations)
            if len(pairs) > 200 or any(len(pair) != 2 or any(
                    not isinstance(v, str) or not v.strip() or len(v) > 200 for v in pair
            ) for pair in pairs):
                raise ValueError
            if len({pair[0].strip().casefold() for pair in pairs}) != len(pairs):
                raise ValueError
            object.__setattr__(self, "pronunciations", tuple((a.strip(), b.strip()) for a, b in pairs))
        except (TypeError, ValueError):
            raise ValueError("Diccionario de pronunciación no válido o con términos duplicados.") from None
        if len(self.instructions) > 2000:
            raise ValueError("Las instrucciones admiten hasta 2000 caracteres.")


@dataclass(frozen=True)
class AudioRow:
    audio_id: str
    text: str
    filename: str
    voice: str = ""
    instructions: str = ""

    def __post_init__(self):
        if not self.audio_id.strip() or not self.text.strip() or len(self.text) > MAX_TEXT:
            raise ValueError("Audio_ID o Texto no válido.")
        if self.voice and self.voice not in VOICES:
            raise ValueError("Voz no disponible: " + self.voice)
        if len(self.instructions) > 2000:
            raise ValueError("Las instrucciones admiten hasta 2000 caracteres.")

    def voice_for(self, settings: Settings):
        return self.voice or settings.voice

    def style_for(self, settings: Settings):
        return self.instructions or settings.instructions

    def target(self, settings: Settings):
        return settings.output / (self.filename + "." + settings.format)

    def fingerprint(self, settings: Settings):
        values = (PROMPT_VERSION, self.text, settings.model, self.voice_for(settings),
                  self.style_for(settings), settings.format)
        # Mantiene la huella de proyectos anteriores si el audio no cambia.
        from .text import pronounce
        spoken = pronounce(self.text, settings.pronunciations)
        segmentation = settings.segment_chars if len(spoken) > settings.segment_chars else None
        if (segmentation or spoken != self.text or settings.sample_rate != RATE or settings.channels != 1 or
                (settings.format == "mp3" and settings.bitrate != 96) or
                settings.normalize_dbfs is not None or settings.trim_silence):
            values += ("audio-v2", segmentation, settings.sample_rate, settings.channels,
                       settings.bitrate if settings.format == "mp3" else None,
                       settings.normalize_dbfs, settings.trim_silence, spoken if spoken != self.text else None)
        return hashlib.sha256(json.dumps(values, ensure_ascii=False).encode()).hexdigest()


@dataclass
class Usage:
    input_text: int = 0
    input_audio: int = 0
    output_text: int = 0
    output_audio: int = 0
    known: bool = False
    uncertain: bool = False

    @classmethod
    def from_response(cls, raw):
        if not raw:
            return cls()
        i = raw.get("input_token_details") or {}
        o = raw.get("output_token_details") or {}
        ia, oa = i.get("audio_tokens", 0), o.get("audio_tokens", 0)
        return cls(i.get("text_tokens", max(0, raw.get("input_tokens", 0) - ia)),
                   ia, o.get("text_tokens", max(0, raw.get("output_tokens", 0) - oa)),
                   oa, bool(i and o))

    def add(self, other):
        self.input_text += other.input_text
        self.input_audio += other.input_audio
        self.output_text += other.output_text
        self.output_audio += other.output_audio
        self.known = self.known or other.known
        self.uncertain = self.uncertain or other.uncertain

    def cost(self, model):
        if model != MODEL or not self.known:
            return None
        return (self.input_text * .60 + self.input_audio * 10
                + self.output_text * 2.40 + self.output_audio * 20) / 1_000_000


@dataclass
class Result:
    audio_id: str
    status: str
    filename: str
    detail: str = ""
    transcript: str = ""
    attempts: int = 0
    usage: Usage = field(default_factory=Usage)


def estimate(rows, settings):
    """Estimación orientativa a 150 palabras por minuto."""
    from .text import pronounce, split_text
    rows = [(row, split_text(pronounce(row.text, settings.pronunciations), settings.segment_chars)) for row in rows]
    seconds = sum(max(1, len(part.split())) / 2.5 for _, parts in rows for part in parts)
    if settings.model != MODEL:
        return seconds, None
    input_tokens = sum((len(part) + len(row.style_for(settings))) / 3 + 150 for row, parts in rows for part in parts)
    dollars = (input_tokens * .60 + seconds * 20 * 20) / 1_000_000
    return seconds, dollars
