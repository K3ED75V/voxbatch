from contextlib import contextmanager
from datetime import datetime, timezone
import csv
import json
import os
from pathlib import Path
import sqlite3
import stat
import unicodedata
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


def name_key(name):
    return unicodedata.normalize("NFC", name).casefold()


class DirectoryIndex:
    def __init__(self, directory):
        self.names = {}
        if directory.is_dir():
            for path in directory.iterdir():
                self.add(path.name)

    def add(self, name):
        self.names.setdefault(name_key(name), set()).add(name)

    def conflict(self, name):
        return bool(self.names.get(name_key(name), set()) - {name})


class DestinationChanged(RuntimeError):
    pass


def snapshot(target):
    """Identidad y contenido del destino antes de solicitar audio."""
    try:
        info = target.lstat()
    except FileNotFoundError:
        return None
    if not stat.S_ISREG(info.st_mode):
        raise DestinationChanged("El destino no es un archivo regular.")
    return (info.st_dev, info.st_ino, info.st_size, info.st_mtime_ns, info.st_ctime_ns, file_hash(target))


def verify_destination(target, expected):
    try:
        actual = snapshot(target)
    except OSError as exc:
        raise DestinationChanged("No se pudo verificar el destino.") from exc
    if expected != actual:
        raise DestinationChanged("El destino cambió durante la generación; no se reemplazó.")


class History:
    def __init__(self, directory, *, readonly=False):
        self.directory = directory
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
                CREATE TABLE IF NOT EXISTS publishing (
                    filename TEXT PRIMARY KEY, fingerprint TEXT NOT NULL,
                    digest TEXT NOT NULL, status TEXT NOT NULL, transcript TEXT NOT NULL
                );
            """)
        self.has_journal = bool(self.db and self.db.execute(
            "SELECT 1 FROM sqlite_master WHERE type='table' AND name='publishing'").fetchone())

    def __enter__(self):
        return self

    def __exit__(self, *args):
        if self.db:
            self.db.close()

    def lookup(self, filename, digest=None):
        if self.db is None:
            return None
        if self.has_journal and digest:
            item = self.db.execute(
                "SELECT fingerprint, digest, status, transcript FROM publishing WHERE filename=? AND digest=?",
                (filename, digest)).fetchone()
            if item:
                return item
        return self.db.execute(
            "SELECT fingerprint, digest, status, transcript FROM audio WHERE filename=?",
            (filename,)).fetchone()

    def stage(self, filename, fingerprint, digest, result):
        with self.db:
            self.db.execute("INSERT OR REPLACE INTO publishing VALUES (?, ?, ?, ?, ?)",
                            (filename, fingerprint, digest, result.status, result.transcript))

    def save_audio(self, filename, fingerprint, digest, result):
        with self.db:
            self.db.execute("INSERT OR REPLACE INTO audio VALUES (?, ?, ?, ?, ?)",
                            (filename, fingerprint, digest, result.status, result.transcript))
            self.db.execute("DELETE FROM publishing WHERE filename=?", (filename,))

    def recover(self):
        entries = list(self.db.execute("SELECT * FROM publishing"))
        for filename, fingerprint, digest, status, transcript in entries:
            if Path(filename).name != filename:
                continue
            target = self.directory / filename
            try:
                current = snapshot(target)
            except (OSError, DestinationChanged):
                current = None
            with self.db:
                if current and current[-1] == digest:
                    self.db.execute("INSERT OR REPLACE INTO audio VALUES (?, ?, ?, ?, ?)",
                                    (filename, fingerprint, digest, status, transcript))
                self.db.execute("DELETE FROM publishing WHERE filename=?", (filename,))

    def log(self, run_id, result, model):
        with self.db:
            self.db.execute("INSERT INTO history VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)",
                            (run_id, datetime.now(timezone.utc).isoformat(), result.audio_id,
                             result.filename, result.status, result.detail, model,
                             result.attempts, result.transcript, json.dumps(vars(result.usage)),
                             result.usage.cost(model)))


def classify(row, settings, history, index=None, *, current=...):
    target = row.target(settings)
    if index is None:
        index = DirectoryIndex(target.parent)
    if index.conflict(target.name):
        return "blocked", "Hay un nombre equivalente en la carpeta.", ""
    if current is ...:
        try:
            current = snapshot(target)
        except DestinationChanged as exc:
            return "blocked", str(exc), ""
    if current is None or settings.overwrite:
        return "pending", "", ""
    info = history.lookup(target.name, current[-1])
    if not info:
        return "blocked", "El archivo existente no pertenece al historial; usa Sobrescribir para reemplazarlo.", ""
    fingerprint, digest, status, transcript = info
    if current[-1] != digest:
        return "blocked", "El archivo se modificó fuera de VoxBatch; activa Sobrescribir para reemplazarlo.", ""
    if fingerprint == row.fingerprint(settings):
        return ("review" if status == "review" else "cached",
                "Audio existente; requiere revisión." if status == "review" else "Sin cambios.", transcript)
    return "pending", "", ""


def plan(rows, settings):
    index = DirectoryIndex(settings.output)
    with History(settings.output, readonly=True) as history:
        return [(row, *classify(row, settings, history, index)) for row in rows]


def review_info(row, settings):
    from dataclasses import replace
    settings = replace(settings, overwrite=False)
    target = row.target(settings)
    current = snapshot(target)
    with History(settings.output, readonly=True) as history:
        state, detail, transcript = classify(row, settings, history, current=current)
    if state != "review" or current is None:
        raise ValueError("El audio ya no está disponible para revisión.")
    return current, detail, transcript


def approve_audio(row, settings, *, expected=...):
    from dataclasses import replace
    settings = replace(settings, overwrite=False)
    with output_lock(settings.output), History(settings.output) as history:
        history.recover()
        state, _, transcript = classify(row, settings, history)
        if state != "review":
            raise ValueError("El audio ya no está disponible para aprobación.")
        target = row.target(settings)
        current = snapshot(target)
        if expected is not ... and current != expected:
            raise DestinationChanged("El audio cambió desde la revisión.")
        info = history.lookup(target.name, current[-1] if current else None)
        if not current or not info or info[:2] != (row.fingerprint(settings), current[-1]):
            raise DestinationChanged("El audio cambió; vuelve a revisarlo.")
        verify_destination(target, current)
        result = Result(row.audio_id, "approved", target.name, "Aprobación manual.", transcript)
        history.save_audio(target.name, row.fingerprint(settings), current[-1], result)
        history.log(new_run_id(), result, settings.model)
        return result


def report(directory, run_id, results, model):
    path = directory / ("voxbatch-" + run_id + ".csv")

    def safe_cell(value):
        if isinstance(value, str) and (value.startswith(("\t", "\r", "\n")) or
                                       value.lstrip().startswith(("=", "+", "-", "@"))):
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
