import argparse
import asyncio
from collections import Counter
import os
from pathlib import Path
import sys
import sqlite3

from . import __version__
from .catalog import read_catalog
from .engine import run_batch
from .models import DEFAULT_STYLE, MODEL, VOICES, SAMPLE_RATES, BITRATES, Settings, estimate
from .provider import OpenAIRealtime
from .storage import plan
from .text import parse_pronunciations


def build_parser():
    p = argparse.ArgumentParser(prog="voxbatch", description="Generación de voz por lotes con OpenAI.")
    p.add_argument("catalog", type=Path, nargs="?", help="Catálogo XLSX o CSV")
    p.add_argument("--version", action="version", version=f"VoxBatch {__version__}")
    p.add_argument("--gui", action="store_true", help="Abrir la interfaz gráfica")
    p.add_argument("--sheet", help="Hoja de Excel; por defecto, la primera")
    p.add_argument("--output", type=Path, default=Path("audio"), help="Carpeta de salida")
    p.add_argument("--model", default=MODEL, help="Modelo OpenAI Realtime")
    p.add_argument("--voice", choices=VOICES, default="marin")
    p.add_argument("--instructions", default=DEFAULT_STYLE, help="Estilo, idioma y ritmo")
    p.add_argument("--format", choices=("mp3", "wav"), default="mp3")
    p.add_argument("--concurrency", type=int, default=3)
    p.add_argument("--retries", type=int, default=3, help="Intentos máximos por audio")
    p.add_argument("--timeout", type=float, default=180, help="Tiempo máximo por solicitud, en segundos")
    p.add_argument("--overwrite", action="store_true", help="Permitir reemplazar audios existentes")
    p.add_argument("--sample-rate", type=int, choices=SAMPLE_RATES, default=24000)
    p.add_argument("--channels", type=int, choices=(1, 2), default=1)
    p.add_argument("--bitrate", type=int, choices=BITRATES, default=96, help="Bitrate MP3 en kb/s")
    p.add_argument("--normalize", type=float, metavar="DBFS", help="Nivel RMS objetivo (-40 a -6 dBFS)")
    p.add_argument("--trim-silence", action="store_true", help="Recortar silencios en los extremos")
    p.add_argument("--segment-chars", type=int, default=4000)
    p.add_argument("--pronunciations", type=Path, help="Archivo UTF-8 con término=pronunciación por línea")
    p.add_argument("--fixed-concurrency", action="store_true", help="Desactivar ajuste adaptativo")
    p.add_argument("--dry-run", action="store_true", help="Validar y estimar sin consultar OpenAI")
    p.add_argument("--yes", action="store_true", help="Confirmar automáticamente el consumo")
    return p


def main(argv=None):
    parser = build_parser()
    args = parser.parse_args(argv)
    if args.gui or not args.catalog:
        try:
            from .gui import main as gui_main
        except ImportError:
            print('Instala la interfaz de escritorio: python -m pip install -e ".[desktop]"', file=sys.stderr)
            return 1
        return gui_main()
    try:
        settings = Settings(args.output.expanduser().resolve(), args.model, args.voice,
                            args.instructions, args.format, args.concurrency, args.retries,
                            args.timeout, args.overwrite, adaptive=not args.fixed_concurrency,
                            segment_chars=args.segment_chars, sample_rate=args.sample_rate,
                            channels=args.channels, bitrate=args.bitrate, normalize_dbfs=args.normalize,
                            trim_silence=args.trim_silence,
                            pronunciations=parse_pronunciations(args.pronunciations.read_text(encoding="utf-8-sig"))
                            if args.pronunciations else ())
        rows = read_catalog(args.catalog, args.sheet)
        preparation = plan(rows, settings)
        pending = [row for row, state, _, _ in preparation if state == "pending"]
        seconds, cost = estimate(pending, settings)
        counts = Counter(state for _, state, _, _ in preparation)
        print(f"VoxBatch · {len(rows)} registros · {len(pending)} por generar")
        print(f"Duración estimada: {seconds / 60:.1f} min" +
              (f" · Costo orientativo: USD {cost:.4f}" if cost is not None else " · Costo no disponible"))
        for row, state, detail, _ in preparation:
            if state in ("blocked", "review"):
                print(f"{row.audio_id}: {detail}")
        if args.dry_run:
            print("Sin solicitudes a OpenAI.")
            return 1 if counts["blocked"] else 0
        key = os.getenv("OPENAI_API_KEY", "").strip()
        if pending and not key:
            raise ValueError("Configura OPENAI_API_KEY antes de generar audio.")
        if pending and not args.yes:
            if not sys.stdin.isatty():
                raise ValueError("Usa --yes para autorizar la generación en modo no interactivo.")
            if input("¿Generar audios con OpenAI? [s/N] ").strip().lower() not in ("s", "si", "sí", "y"):
                return 0
        def progress(_, result):
            print(f"[{result.status.upper()}] {result.filename}" + (f" — {result.detail}" if result.detail else ""))
        results, path = asyncio.run(run_batch(rows, settings, OpenAIRealtime(key), progress=progress,
                                             authorized={r.target(settings).name for r in pending}))
        counts = Counter(r.status for r in results)
        print("Resumen: " + ", ".join(f"{key}: {value}" for key, value in counts.items()))
        print("Reporte:", path)
        return 1 if any(counts[s] for s in ("error", "blocked", "cancelled")) else 2 if counts["review"] else 0
    except KeyboardInterrupt:
        print("\nGeneración interrumpida.", file=sys.stderr)
        return 130
    except (ValueError, OSError, RuntimeError, sqlite3.Error) as exc:
        print(f"Error: {exc}", file=sys.stderr)
        return 1
