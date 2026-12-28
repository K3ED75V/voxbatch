import json
import os
from collections import Counter
from dataclasses import replace
from pathlib import Path
import sys
import tempfile
import time

from PySide6.QtCore import QTimer, QUrl
from PySide6.QtGui import QDesktopServices, QIcon
from PySide6.QtWidgets import QApplication, QFileDialog, QMainWindow, QMessageBox

from . import __version__
from .catalog import read_catalog
from .credentials import CredentialError, forget_key, load_key, save_key
from .gui_models import STATUS
from .gui_layout import apply_style, build_ui
from .gui_widgets import AudioOptions, EditRowDialog, ReviewDialog, duration_text
from .gui_workers import BatchWorker, TaskWorker
from .models import Settings, estimate
from .preferences import application_preferences
from .project import load_project, save_project
from .provider import OpenAIRealtime
from .storage import approve_audio, plan, review_info
from .text import split_text

ADVANCED = ("adaptive", "segment_chars", "sample_rate", "channels", "bitrate",
            "normalize_dbfs", "trim_silence", "pronunciations", "timeout")


def read_source(path, sheet, edits, *, strict=False):
    sheets = []
    if path.suffix.lower() == ".xlsx":
        from openpyxl import load_workbook
        try:
            wb = load_workbook(path, read_only=True)
            try:
                sheets = wb.sheetnames
            finally:
                wb.close()
        except Exception as exc:
            raise ValueError(f"No se pudo abrir el Excel: {path.name}") from exc
        if strict and sheet and sheet not in sheets:
            raise ValueError("La hoja guardada ya no existe.")
        sheet = sheet if sheet in sheets else sheets[0]
    else:
        sheet = None
    original = read_catalog(path, sheet)
    if edits and set(edits) - {row.audio_id for row in original}:
        raise ValueError("El catálogo cambió y faltan registros editados del proyecto.")
    rows = [replace(row, **edits.get(row.audio_id, {})) for row in original]
    return path, sheet, sheets, original, rows


class MainWindow(QMainWindow):
    def __init__(self):
        super().__init__()
        self.setWindowTitle(f"VoxBatch {__version__}")
        self.resize(1250, 790)
        self.setMinimumSize(900, 620)
        self.preferences = application_preferences()
        self.rows = []
        self.original = {}
        self.worker = self.task_worker = None
        self.task_kind = ""
        self.task_value = None
        self.task_error = None
        self.task_callback = None
        self.pending_plan = False
        self.plan_revision = 0
        self.plan_valid = False
        self.preview_dir = None
        self.previewing = False
        self.report_path = None
        self.close_after_run = False
        self.completed_count = 0
        self.batch_indices = []
        self.loaded_source = None
        self.dirty = False
        self.advanced = {}
        try:
            saved = json.loads(self.preferences.value("advanced", "{}", str))
            defaults = Settings(Path("."), **{k: saved[k] for k in ADVANCED if k in saved})
            self.advanced = {k: getattr(defaults, k) for k in ADVANCED}
        except (TypeError, ValueError, AttributeError):
            pass

        self.build_ui()
        self.connect_ui()
        self.plan_timer = QTimer(self)
        self.plan_timer.setSingleShot(True)
        self.plan_timer.setInterval(220)
        self.plan_timer.timeout.connect(self.launch_plan)
        self.summary_timer = QTimer(self)
        self.summary_timer.setSingleShot(True)
        self.summary_timer.setInterval(100)
        self.summary_timer.timeout.connect(self.update_summary)
        self.update_controls()
        if self.preferences.value("remember_key", False, bool):
            try:
                self.key.setText(load_key())
            except CredentialError:
                self.status.setText("Desbloquea el llavero o introduce tu clave de API.")
        if self.catalog.text() and Path(self.catalog.text()).is_file():
            self.load_catalog(preferred=self.preferences.value("sheet", "", str))

    build_ui = build_ui

    def connect_ui(self):
        self.remember_key.clicked.connect(self.store_api_key)
        self.remove_key.clicked.connect(self.remove_api_key)
        self.open_project.clicked.connect(self.choose_project)
        self.save_project_button.clicked.connect(self.write_project)
        self.browse.clicked.connect(self.choose_catalog)
        self.reload.clicked.connect(lambda: self.reload_catalog())
        self.sheet.currentIndexChanged.connect(lambda: self.reload_catalog())
        self.pick_output.clicked.connect(self.choose_output)
        self.audio_options.clicked.connect(self.configure_audio)
        self.generate.clicked.connect(lambda: self.start_batch())
        self.selected_generate.clicked.connect(lambda: self.start_batch(selected=True))
        self.regenerate.clicked.connect(lambda: self.start_batch(selected=True, force=True))
        self.preview.clicked.connect(self.start_preview)
        self.edit.clicked.connect(self.edit_selected)
        self.table.doubleClicked.connect(lambda: self.edit_selected())
        self.play.clicked.connect(self.play_selected)
        self.review.clicked.connect(self.review_selected)
        self.cancel.clicked.connect(self.cancel_batch)
        self.open_output.clicked.connect(self.show_output)
        self.open_report.clicked.connect(lambda: self.open_path(self.report_path))
        self.table.selectionModel().selectionChanged.connect(self.update_controls)
        self.search.textChanged.connect(self.apply_filter)
        self.filter.currentIndexChanged.connect(self.apply_filter)
        self.player.errorOccurred.connect(lambda _, text: self.status.setText("Reproducción: " + text))
        for signal in (self.voice.currentTextChanged, self.model.currentTextChanged, self.instructions.textChanged,
                       self.fmt.currentTextChanged, self.output.textChanged, self.overwrite.toggled):
            signal.connect(self.refresh_plan)

    def settings(self):
        if not self.output.text().strip():
            raise ValueError("Selecciona una carpeta de salida.")
        return Settings(output=Path(self.output.text()).expanduser().resolve(),
                        model=self.model.currentText().strip(), voice=self.voice.currentText(),
                        instructions=self.instructions.toPlainText().strip(), format=self.fmt.currentText().lower(),
                        concurrency=self.concurrency.value(), retries=self.retries.value(),
                        overwrite=self.overwrite.isChecked(), **self.advanced)

    def api_key(self):
        return self.key.text().strip() or os.getenv("OPENAI_API_KEY", "").strip()

    def store_api_key(self):
        try:
            save_key(self.api_key())
            self.preferences.setValue("remember_key", True)
            self.preferences.sync()
            self.status.setText("Clave guardada en el llavero del sistema.")
        except CredentialError as exc:
            QMessageBox.warning(self, "OpenAI", str(exc))

    def remove_api_key(self):
        try:
            forget_key()
            self.key.clear()
            self.preferences.setValue("remember_key", False)
            self.preferences.sync()
            self.status.setText("Clave eliminada del llavero.")
        except CredentialError as exc:
            QMessageBox.warning(self, "OpenAI", str(exc))

    def launch_task(self, kind, task, callback):
        if self.task_worker is not None or self.worker is not None:
            return False
        self.task_kind, self.task_callback = kind, callback
        self.task_value = self.task_error = None
        self.task_worker = TaskWorker(task, self)
        self.task_worker.done.connect(self.task_done)
        self.task_worker.failed.connect(self.task_failed)
        self.task_worker.finished.connect(self.task_finished)
        self.update_controls()
        self.task_worker.start()
        return True

    def task_done(self, value):
        self.task_value = value

    def task_failed(self, error):
        self.task_error = error

    def task_finished(self):
        worker, self.task_worker = self.task_worker, None
        worker.deleteLater()
        kind, callback, self.task_kind = self.task_kind, self.task_callback, ""
        if self.close_after_run:
            self.close()
            return
        if self.task_error:
            if kind == "plan":
                self.estimate_label.setText(self.task_error)
                self.plan_valid = False
            else:
                self.status.setText("No se completó la operación.")
                QMessageBox.warning(self, "VoxBatch", self.task_error)
        else:
            callback(self.task_value)
        self.update_controls()
        if self.pending_plan and self.worker is None:
            self.plan_timer.start()

    def edits(self):
        return {row.audio_id: {key: getattr(row, key) for key in ("text", "voice", "instructions")}
                for row in self.rows if row.audio_id in self.original and row != self.original[row.audio_id]}

    def discard_ok(self):
        if not self.dirty:
            return True
        return QMessageBox.question(self, "Ediciones sin guardar",
            "Hay ediciones sin guardar en el proyecto. ¿Deseas descartarlas?",
            QMessageBox.StandardButton.Yes | QMessageBox.StandardButton.No,
            QMessageBox.StandardButton.No) == QMessageBox.StandardButton.Yes

    def choose_project(self):
        if not self.discard_ok():
            return
        path, _ = QFileDialog.getOpenFileName(self, "Abrir proyecto", "", "Proyecto VoxBatch (*.json)")
        if not path:
            return
        def task():
            catalog, sheet, settings, edits = load_project(path, include_edits=True)
            return settings, read_source(catalog, sheet, edits, strict=True)
        def loaded(value):
            settings, source = value
            self.apply_settings(settings)
            self.source_loaded(source)
        self.status.setText("Abriendo proyecto…")
        self.launch_task("load", task, loaded)

    def apply_settings(self, settings):
        self.model.setCurrentText(settings.model)
        self.voice.setCurrentText(settings.voice)
        self.instructions.setPlainText(settings.instructions)
        self.fmt.setCurrentText(settings.format.upper())
        self.concurrency.setValue(settings.concurrency)
        self.retries.setValue(settings.retries)
        self.output.setText(str(settings.output))
        self.overwrite.setChecked(False)
        self.advanced = {k: getattr(settings, k) for k in ADVANCED}

    def write_project(self):
        if not self.loaded_source:
            return
        path, _ = QFileDialog.getSaveFileName(self, "Guardar proyecto", "proyecto.json", "Proyecto VoxBatch (*.json)")
        if not path:
            return
        try:
            if not path.lower().endswith(".json"):
                path += ".json"
            catalog, sheet = self.loaded_source
            save_project(path, catalog, sheet, self.settings(), edits=self.edits())
            self.dirty = False
            self.status.setText("Proyecto guardado.")
        except Exception as exc:
            QMessageBox.warning(self, "Proyecto", str(exc))

    def choose_catalog(self):
        if not self.discard_ok():
            return
        path, _ = QFileDialog.getOpenFileName(self, "Abrir catálogo", self.catalog.text(), "Catálogos (*.xlsx *.csv)")
        if path:
            self.load_catalog(path=Path(path))

    def reload_catalog(self):
        if not self.discard_ok():
            if self.loaded_source:
                self.sheet.blockSignals(True)
                self.sheet.setCurrentText(self.loaded_source[1] or "—")
                self.sheet.blockSignals(False)
            return
        self.load_catalog(preferred=self.sheet.currentText())

    def set_sheets(self):
        # La selección de hojas se realiza en el mismo trabajador que la importación.
        self.sheet.blockSignals(True)
        self.sheet.clear()
        self.sheet.addItem("—")
        self.sheet.blockSignals(False)

    def load_catalog(self, *, path=None, preferred=None):
        if path is None:
            if not self.catalog.text():
                return
            path = Path(self.catalog.text())
        self.status.setText("Cargando catálogo…")
        self.launch_task("load", lambda: read_source(path, preferred, {}), self.source_loaded)

    def source_loaded(self, value):
        path, sheet, sheets, original, rows = value
        self.catalog.setText(str(path))
        self.sheet.blockSignals(True)
        self.sheet.clear()
        self.sheet.addItems(sheets or ["—"])
        self.sheet.setCurrentText(sheet or "—")
        self.sheet.blockSignals(False)
        self.rows = rows
        self.original = {row.audio_id: row for row in original}
        self.loaded_source = (path, sheet)
        self.report_path = None
        self.dirty = False
        self.player_widget.clear()
        self.catalog_model.reset_rows(rows, self.voice.currentText())
        self.search.clear()
        self.filter.setCurrentIndex(0)
        if rows:
            self.table.selectRow(0)
        self.progress.setRange(0, len(rows))
        self.progress.setValue(0)
        self.status.setText(f"{len(rows)} registros cargados.")
        self.update_summary()
        self.refresh_plan()

    def refresh_plan(self, *_):
        self.plan_revision += 1
        self.plan_valid = False
        self.pending_plan = bool(self.rows)
        self.update_controls()
        if self.pending_plan and self.worker is None and self.task_worker is None:
            self.plan_timer.start()

    def launch_plan(self):
        if self.task_worker or self.worker or not self.pending_plan:
            return
        self.pending_plan = False
        try:
            settings = self.settings()
        except (ValueError, TypeError) as exc:
            self.estimate_label.setText(str(exc))
            self.update_controls()
            return
        revision = self.plan_revision
        rows = list(self.rows)
        self.estimate_label.setText("Calculando consumo…")
        def loaded(value):
            if revision != self.plan_revision:
                return
            items, seconds, usd = value
            self.catalog_model.set_plan(items, settings.voice)
            pending = sum(state == "pending" for _, state, _, _ in items)
            self.show_estimate(pending, seconds, usd)
            self.plan_valid = True
            self.update_summary()
        def task():
            items = plan(rows, settings)
            seconds, usd = estimate([row for row, state, _, _ in items if state == "pending"], settings)
            return items, seconds, usd
        self.launch_task("plan", task, loaded)

    def show_estimate(self, pending, seconds, usd):
        self.estimate_label.setText(f"{pending} por generar · {seconds / 60:.1f} min\n" +
                                    (f"Costo orientativo: USD {usd:.4f}" if usd is not None else "Costo no disponible"))

    def update_summary(self):
        counts = Counter(state for state, _, _ in self.catalog_model.states)
        for key, value in {"total": len(self.rows), "done": counts["cached"] + counts["generated"] + counts["approved"],
                           "review": counts["review"], "pending": counts["pending"] + counts["cancelled"] +
                           counts["error"] + counts["blocked"]}.items():
            self.metrics[key].setText(str(value))

    def apply_filter(self, *_):
        self.proxy.set_query(self.search.text(), self.filter.currentData())
        self.update_controls()

    def selected_indices(self):
        return sorted(self.proxy.mapToSource(index).row() for index in self.table.selectionModel().selectedRows())

    def update_controls(self, *_):
        indices = self.selected_indices()
        idle = self.worker is None and self.task_worker is None
        editable = self.worker is None and (self.task_worker is None or self.task_kind == "plan")
        for widget in (self.key, self.model, self.voice, self.instructions, self.fmt, self.concurrency,
                       self.retries, self.output, self.pick_output, self.overwrite, self.audio_options,
                       self.remember_key, self.remove_key):
            widget.setEnabled(editable)
        for widget in (self.browse, self.reload, self.sheet, self.open_project):
            widget.setEnabled(idle)
        self.save_project_button.setEnabled(idle and bool(self.rows))
        self.generate.setEnabled(idle and self.plan_valid and bool(self.rows))
        self.selected_generate.setEnabled(idle and self.plan_valid and bool(indices))
        self.regenerate.setEnabled(idle and self.plan_valid and bool(indices))
        for button in (self.edit, self.preview, self.play):
            button.setEnabled(idle and len(indices) == 1)
        self.review.setEnabled(idle and self.plan_valid and len(indices) == 1 and
                               self.catalog_model.states[indices[0]][0] == "review")
        self.cancel.setEnabled(self.worker is not None and not self.worker.cancel.is_set())
        self.open_report.setEnabled(self.report_path is not None)
        self.open_output.setEnabled(self.worker is None)

    def choose_output(self):
        directory = QFileDialog.getExistingDirectory(self, "Carpeta de salida", self.output.text())
        if directory:
            self.output.setText(directory)

    def configure_audio(self):
        try:
            dialog = AudioOptions(self.settings(), self)
            if dialog.exec():
                self.advanced = {k: getattr(dialog.settings, k) for k in ADVANCED}
                self.refresh_plan()
        except ValueError as exc:
            QMessageBox.warning(self, "Configuración", str(exc))

    def edit_selected(self):
        indices = self.selected_indices()
        if len(indices) != 1 or self.worker or self.task_worker:
            return
        index = indices[0]
        dialog = EditRowDialog(self.rows[index], self)
        if dialog.exec():
            self.rows[index] = dialog.row
            self.catalog_model.update_row(index, dialog.row)
            self.dirty = True
            self.refresh_plan()

    def save_preferences(self):
        for key, value in {
            "catalog": self.catalog.text(), "sheet": self.sheet.currentText(),
            "model": self.model.currentText(), "voice": self.voice.currentText(),
            "instructions": self.instructions.toPlainText(), "format": self.fmt.currentText(),
            "concurrency": self.concurrency.value(), "retries": self.retries.value(),
            "output": self.output.text(), "advanced": json.dumps(self.advanced, ensure_ascii=False),
        }.items():
            self.preferences.setValue(key, value)

    def confirm(self, pending, settings):
        if not pending:
            return True
        if not self.api_key():
            QMessageBox.warning(self, "OpenAI", "Introduce tu API key o configura OPENAI_API_KEY.")
            return False
        seconds, usd = estimate(pending, settings)
        cost = f"\nCosto orientativo: USD {usd:.4f}" if usd is not None else ""
        overwrite = "\nSe permite sobrescribir archivos externos." if settings.overwrite else ""
        return QMessageBox.question(self, "Confirmar generación",
            f"Se enviarán {len(pending)} registros a OpenAI ({seconds / 60:.1f} min estimados).{cost}{overwrite}\n"
            "El consumo final puede variar.", QMessageBox.StandardButton.Yes | QMessageBox.StandardButton.No,
            QMessageBox.StandardButton.No) == QMessageBox.StandardButton.Yes

    def start_batch(self, *, selected=False, force=False):
        try:
            settings = self.settings()
            indices = self.selected_indices() if selected else list(range(len(self.rows)))
            rows = [self.rows[i] for i in indices]
            if not rows:
                return
            self.status.setText("Verificando destinos…")
            def checked(items):
                regenerate = {r.target(settings).name for r, state, _, _ in items
                              if force and state in ("cached", "review")}
                pending = [r for r, state, _, _ in items if state == "pending" or
                           r.target(settings).name in regenerate]
                if not self.confirm(pending, settings):
                    self.status.setText("Generación cancelada.")
                    return
                self.save_preferences()
                self.start_worker(rows, settings, preview=False, indices=indices,
                                  authorized={r.target(settings).name for r in pending}, regenerate=regenerate)
            self.launch_task("preflight", lambda: plan(rows, settings), checked)
        except Exception as exc:
            QMessageBox.warning(self, "Configuración", str(exc))

    def start_preview(self):
        indices = self.selected_indices()
        if len(indices) != 1:
            return
        try:
            settings = replace(self.settings(), format="wav", concurrency=1, overwrite=False)
            row = self.rows[indices[0]]
            preview = replace(row, text=split_text(" ".join(row.text.split()[:45]), settings.segment_chars)[0])
            if not self.confirm([preview], settings):
                return
            self.player_widget.clear()
            if self.preview_dir:
                self.preview_dir.cleanup()
            self.preview_dir = tempfile.TemporaryDirectory(prefix="voxbatch-preview-")
            settings = replace(settings, output=Path(self.preview_dir.name))
            self.start_worker([preview], settings, preview=True, authorized={preview.target(settings).name})
        except Exception as exc:
            QMessageBox.warning(self, "Previsualización", str(exc))

    def start_worker(self, rows, settings, *, preview, indices=None, authorized=None, regenerate=None):
        self.player_widget.clear()
        self.previewing = preview
        self.batch_indices = list(indices) if indices is not None else list(range(len(rows)))
        self.completed_count = 0
        self.started_at = time.monotonic()
        self.progress.setRange(0, len(rows))
        self.progress.setValue(0)
        self.worker = BatchWorker(rows, settings, self.api_key(), OpenAIRealtime, self,
                                  authorized=authorized, regenerate=regenerate)
        self.worker.updated.connect(self.on_progress)
        self.worker.completed.connect(self.on_completed)
        self.worker.failed.connect(self.on_failed)
        self.worker.finished.connect(self.on_finished)
        self.update_controls()
        self.status.setText("Generando muestra…" if preview else "Generando audios…")
        self.worker.start()

    def on_progress(self, index, result):
        self.completed_count += 1
        self.progress.setValue(self.completed_count)
        remaining = self.progress.maximum() - self.completed_count
        eta = (time.monotonic() - self.started_at) / self.completed_count * remaining
        self.status.setText(f"{result.audio_id}: {STATUS[result.status]} · {duration_text(int(eta * 1000))} restantes aprox.")
        if not self.previewing:
            self.catalog_model.update_state(self.batch_indices[index], result.status, result.detail, result.transcript)
            if not self.summary_timer.isActive():
                self.summary_timer.start()

    def on_completed(self, results, report):
        if self.previewing:
            result = results[0]
            if result.status in ("generated", "review"):
                self.player_widget.play_path(Path(self.preview_dir.name) / result.filename)
            self.status.setText(result.detail or STATUS[result.status])
            return
        self.report_path = Path(report)
        self.update_summary()
        counts = Counter(r.status for r in results)
        self.status.setText(f"{counts['generated']} generados · {counts['cached']} sin cambios · "
                            f"{counts['review']} por revisar · {counts['error'] + counts['blocked'] + counts['cancelled']} pendientes o errores")

    def on_failed(self, error):
        self.status.setText("No se completó el proceso.")
        QMessageBox.warning(self, "VoxBatch", error)

    def on_finished(self):
        worker, self.worker = self.worker, None
        worker.deleteLater()
        # Conserva los estados de la ejecución hasta un cambio de configuración.
        if not self.previewing:
            pending = [row for row, (state, _, _) in zip(self.rows, self.catalog_model.states)
                       if state in ("pending", "error", "cancelled")]
            seconds, usd = estimate(pending, self.settings())
            self.show_estimate(len(pending), seconds, usd)
        self.update_controls()
        if self.close_after_run:
            self.close()
        elif self.pending_plan:
            self.plan_timer.start()

    def cancel_batch(self):
        if self.worker:
            self.worker.cancel.set()
            self.cancel.setEnabled(False)
            self.status.setText("Cancelando…")

    def play_selected(self):
        indices = self.selected_indices()
        if len(indices) != 1:
            return
        try:
            path = self.rows[indices[0]].target(self.settings())
            if not path.is_file() or path.is_symlink():
                raise ValueError("Este audio aún no está disponible.")
            self.player_widget.play_path(path)
        except Exception as exc:
            QMessageBox.information(self, "Reproducción", str(exc))

    def review_selected(self):
        indices = self.selected_indices()
        if len(indices) != 1:
            return
        index = indices[0]
        row = self.rows[index]
        state, detail, transcript = self.catalog_model.states[index]
        if state != "review":
            return
        try:
            settings = self.settings()
            target = row.target(settings)
            def checked(info):
                current, fresh_detail, fresh_transcript = info
                self.player_widget.clear()
                dialog = ReviewDialog(row, fresh_transcript, fresh_detail, target, self)
                if dialog.exec():
                    def done(result):
                        self.catalog_model.update_state(index, result.status, result.detail, result.transcript)
                        self.update_summary()
                        self.status.setText("Audio aprobado.")
                    self.launch_task("approve", lambda: approve_audio(row, settings, expected=current), done)
            self.launch_task("review", lambda: review_info(row, settings), checked)
        except Exception as exc:
            QMessageBox.warning(self, "Revisión", str(exc))

    def open_path(self, path):
        if not path or not Path(path).exists():
            QMessageBox.information(self, "VoxBatch", "La ubicación aún no existe.")
            return
        QDesktopServices.openUrl(QUrl.fromLocalFile(str(Path(path).resolve())))

    def show_output(self):
        try:
            self.open_path(self.settings().output)
        except ValueError as exc:
            QMessageBox.warning(self, "Destino", str(exc))

    def closeEvent(self, event):
        if self.worker or self.task_worker:
            if self.worker and not self.close_after_run:
                if QMessageBox.question(self, "Cerrar VoxBatch", "¿Cancelar la generación y cerrar la aplicación?") != QMessageBox.StandardButton.Yes:
                    event.ignore()
                    return
                self.cancel_batch()
            self.close_after_run = True
            event.ignore()
            return
        if not self.discard_ok():
            self.close_after_run = False
            event.ignore()
            return
        self.plan_timer.stop()
        self.save_preferences()
        self.player_widget.clear()
        if self.preview_dir:
            self.preview_dir.cleanup()
        event.accept()


def main():
    app = QApplication.instance() or QApplication(sys.argv[:1])
    apply_style(app)
    app.setApplicationName("VoxBatch")
    app.setApplicationVersion(__version__)
    icon_path = Path(__file__).with_name("resources") / "voxbatch.png"
    if icon_path.is_file():
        app.setWindowIcon(QIcon(str(icon_path)))
    app.setOrganizationName("VoxBatch")
    window = MainWindow()
    window.show()
    return app.exec()
