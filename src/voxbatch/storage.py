from contextlib import contextmanager
from datetime import datetime, timezone
import csv
import json
import os
from pathlib import Path
import sqlite3
import uuid

from .audio import file_hash
from .models import Result

DB_NAME = ".voxbatch.sqlite3"


@contextmanager
def output_lock(directory):
    directory.mkdir(parents=True, exist_ok=True)
    with (directory / ".voxbatch.lock").open("a+b") as lock:
        if lock.tell() == 0:
            lock.write(b"0")
            lock.flush()
        lock.seek(0)
        try:
            if os.name == "nt":
                import msvcrt
                msvcrt.locking(lock.fileno(), msvcrt.LK_NBLCK, 1)
            else:
                import fcntl
                fcntl.flock(lock.fileno(), fcntl.LOCK_EX | fcntl.LOCK_NB)
        except OSError:
            raise RuntimeError("Ya hay un proceso de VoxBatch usando esta carpeta.") from None
        try:
            yield
        finally:
            lock.seek(0)
            if os.name == "nt":
                msvcrt.locking(lock.fileno(), msvcrt.LK_UNLCK, 1)
            else:
                fcntl.flock(lock.fileno(), fcntl.LOCK_UN)


class History:
    def __init__(self, directory, *, readonly=False):
        path = directory / DB_NAME
        self.db = None
        if readonly:
            if path.is_file():
                self.db = sqlite3.connect(path.resolve().as_uri() + "?mode=ro", uri=True)
        else:
            self.db = sqlite3.connect(path)
            self.db.executescript("""
                CREATE TABLE IF NOT EXISTS audio (
                    filename TEXT PRIMARY KEY, fingerprint TEXT NOT NULL,
                    digest TEXT NOT NULL, status TEXT NOT NULL, transcript TEXT NOT NULL
                );
                CREATE TABLE IF NOT EXISTS history (
                    run_id TEXT NOT NULL, created TEXT NOT NULL, audio_id TEXT NOT NULL,
                    filename TEXT NOT NULL, status TEXT NOT NULL, detail TEXT NOT NULL,
                    model TEXT NOT NULL, attempts INTEGER NOT NULL,
                    transcript TEXT NOT NULL, usage TEXT NOT NULL, estimated_usd REAL
                );
            """)

    def __enter__(self):
        return self

    def __exit__(self, *args):
        if self.db:
            self.db.close()

    def lookup(self, filename):
        if self.db is None:
            return None
        return self.db.execute(
            "SELECT fingerprint, digest, status, transcript FROM audio WHERE filename=?",
            (filename,)).fetchone()

    def save_audio(self, filename, fingerprint, digest, result):
        with self.db:
            self.db.execute("INSERT OR REPLACE INTO audio VALUES (?, ?, ?, ?, ?)",
                            (filename, fingerprint, digest, result.status, result.transcript))

    def log(self, run_id, result, model):
        with self.db:
            self.db.execute("INSERT INTO history VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)",
                            (run_id, datetime.now(timezone.utc).isoformat(), result.audio_id,
                             result.filename, result.status, result.detail, model,
                             result.attempts, result.transcript, json.dumps(vars(result.usage)),
                             result.usage.cost(model)))


def classify(row, settings, history):
    target = row.target(settings)
    if target.is_symlink() or (target.exists() and not target.is_file()):
        return "blocked", "El destino no es un archivo regular.", ""
    if not target.exists():
        # Evita colisiones de mayúsculas y Unicode aun en un sistema sensible al caso.
        if target.parent.is_dir():
            import unicodedata
            key = unicodedata.normalize("NFC", target.name).casefold()
            if any(unicodedata.normalize("NFC", p.name).casefold() == key
                   for p in target.parent.iterdir()):
                return "blocked", "Hay un nombre equivalente en la carpeta.", ""
        return "pending", "", ""
    if settings.overwrite:
        return "pending", "", ""
    info = history.lookup(target.name)
    if not info:
        return "blocked", "El archivo existente no pertenece al historial; usa Sobrescribir si deseas reemplazarlo.", ""
    fingerprint, digest, status, transcript = info
    if file_hash(target) != digest:
        return "blocked", "El archivo se modificó fuera de VoxBatch; activa Sobrescribir para reemplazarlo.", ""
    if fingerprint == row.fingerprint(settings):
        return ("review" if status == "review" else "cached",
                "Audio existente; requiere revisión." if status == "review" else "Sin cambios.", transcript)
    return "pending", "", ""


def plan(rows, settings):
    with History(settings.output, readonly=True) as history:
        return [(row, *classify(row, settings, history)) for row in rows]


def report(directory, run_id, results, model):
    path = directory / ("voxbatch-" + run_id + ".csv")

    def safe_cell(value):
        if isinstance(value, str) and value.lstrip().startswith(("=", "+", "-", "@", "\t", "\r")):
            return "'" + value
        return value

    with path.open("x", encoding="utf-8-sig", newline="") as stream:
        writer = csv.writer(stream)
        writer.writerow(["Audio_ID", "Estado", "Archivo", "Detalle", "Transcripcion", "Intentos",
                         "Modelo", "Tokens texto entrada", "Tokens audio entrada",
                         "Tokens texto salida", "Tokens audio salida", "Costo_estimado_USD",
                         "Consumo_incompleto"])
        for r in results:
            usage = r.usage
            usd = usage.cost(model)
            writer.writerow([safe_cell(v) for v in (
                r.audio_id, r.status, r.filename, r.detail, r.transcript, r.attempts, model,
                usage.input_text if usage.known else "", usage.input_audio if usage.known else "",
                usage.output_text if usage.known else "", usage.output_audio if usage.known else "",
                f"{usd:.6f}" if usd is not None else "", "Sí" if usage.uncertain else "No")])
    return path


def new_run_id():
    return datetime.now().strftime("%Y%m%d-%H%M%S") + "-" + uuid.uuid4().hex[:8]
