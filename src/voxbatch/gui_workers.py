import asyncio
import threading

from PySide6.QtCore import QThread, Signal

from .engine import run_batch


class TaskWorker(QThread):
    done = Signal(object)
    failed = Signal(str)

    def __init__(self, task, parent=None):
        super().__init__(parent)
        self.task = task

    def run(self):
        try:
            self.done.emit(self.task())
        except Exception as exc:
            self.failed.emit(str(exc))


class BatchWorker(QThread):
    updated = Signal(int, object)
    completed = Signal(object, object)
    failed = Signal(str)

    def __init__(self, rows, settings, key, provider_factory, parent=None, *, authorized=None, regenerate=None):
        super().__init__(parent)
        self.rows, self.settings, self.key = rows, settings, key
        self.provider_factory = provider_factory
        self.authorized, self.regenerate = authorized, regenerate
        self.cancel = threading.Event()

    def run(self):
        try:
            results, report = asyncio.run(run_batch(
                self.rows, self.settings, self.provider_factory(self.key),
                progress=self.updated.emit, cancel=self.cancel, authorized=self.authorized,
                regenerate=self.regenerate))
            self.completed.emit(results, report)
        except Exception as exc:
            self.failed.emit(str(exc))
        finally:
            self.key = ""
