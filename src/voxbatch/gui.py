import asyncio
import os
from dataclasses import replace
from pathlib import Path
import sys
import tempfile
import threading

from PySide6.QtCore import QThread, QUrl, Signal, Qt
from PySide6.QtGui import QDesktopServices, QIcon
from PySide6.QtMultimedia import QAudioOutput, QMediaPlayer
from PySide6.QtWidgets import (
    QApplication, QCheckBox, QComboBox, QFileDialog, QFormLayout, QFrame, QHBoxLayout,
    QHeaderView, QLabel, QLineEdit, QMainWindow, QMessageBox, QPlainTextEdit, QProgressBar,
    QPushButton, QSpinBox, QTableWidget, QTableWidgetItem, QVBoxLayout, QWidget,
)

from . import __version__
from .catalog import read_catalog
from .credentials import load_key, save_key, forget_key, CredentialError
from .preferences import application_preferences
from .engine import run_batch
from .models import MODEL, VOICES, DEFAULT_STYLE, Settings, estimate
from .provider import OpenAIRealtime
from .project import load_project, save_project
from .storage import plan

STATUS = {
    "pending": "Pendiente", "cached": "Sin cambios", "generated": "Generado",
    "review": "Revisar", "blocked": "Protegido", "error": "Error", "cancelled": "Pendiente",
}


class BatchWorker(QThread):
    updated = Signal(int, object)
    completed = Signal(object, object)
    failed = Signal(str)

    def __init__(self, rows, settings, key, parent=None):
        super().__init__(parent)
        self.rows, self.settings, self.key = rows, settings, key
        self.cancel = threading.Event()

    def run(self):
        try:
            results, report = asyncio.run(run_batch(
                self.rows, self.settings, OpenAIRealtime(self.key),
                progress=self.updated.emit, cancel=self.cancel))
            self.completed.emit(results, report)
        except Exception as exc:
            self.failed.emit(str(exc))


class MainWindow(QMainWindow):
    def __init__(self):
        super().__init__()
        self.setWindowTitle(f"VoxBatch {__version__}")
        self.resize(1180, 760)
        self.setMinimumSize(970, 670)
        self.preferences = application_preferences()
        self.rows = []
        self.worker = None
        self.preview_dir = None
        self.previewing = False
        self.report_path = None
        self.close_after_run = False
        self.completed_count = 0
        self.loaded_source = None

        root = QWidget()
        self.setCentralWidget(root)
        layout = QVBoxLayout(root)
        layout.setContentsMargins(24, 20, 24, 20)
        layout.setSpacing(15)
        header = QHBoxLayout()
        title = QLabel("VoxBatch")
        title.setStyleSheet("font-size: 26px; font-weight: 700;")
        header.addWidget(title)
        header.addStretch()
        self.open_project = QPushButton("Abrir proyecto")
        self.save_project_button = QPushButton("Guardar proyecto")
        header.addWidget(self.open_project)
        header.addWidget(self.save_project_button)
        self.open_output = QPushButton("Abrir carpeta")
        self.open_report = QPushButton("Abrir reporte")
        header.addWidget(self.open_output)
        header.addWidget(self.open_report)
        layout.addLayout(header)

        body = QHBoxLayout()
        body.setSpacing(18)
        left = QVBoxLayout()
        source = QHBoxLayout()
        self.catalog = QLineEdit(self.preferences.value("catalog", "", str))
        self.catalog.setPlaceholderText("Archivo Excel o CSV")
        self.catalog.setReadOnly(True)
        self.browse = QPushButton("Seleccionar catálogo…")
        source.addWidget(self.catalog, 1)
        source.addWidget(self.browse)
        left.addLayout(source)
        sheet = QHBoxLayout()
        sheet.addWidget(QLabel("Hoja"))
        self.sheet = QComboBox()
        self.sheet.setMinimumWidth(160)
        self.reload = QPushButton("Cargar")
        sheet.addWidget(self.sheet)
        sheet.addWidget(self.reload)
        sheet.addStretch()
        left.addLayout(sheet)
        self.table = QTableWidget(0, 4)
        self.table.setHorizontalHeaderLabels(["Audio", "Texto", "Voz", "Estado"])
        self.table.setSelectionBehavior(QTableWidget.SelectionBehavior.SelectRows)
        self.table.setSelectionMode(QTableWidget.SelectionMode.SingleSelection)
        self.table.setEditTriggers(QTableWidget.EditTrigger.NoEditTriggers)
        self.table.verticalHeader().hide()
        self.table.verticalHeader().setDefaultSectionSize(34)
        self.table.horizontalHeader().setSectionResizeMode(QHeaderView.ResizeMode.ResizeToContents)
        self.table.horizontalHeader().setSectionResizeMode(1, QHeaderView.ResizeMode.Stretch)
        self.table.setAlternatingRowColors(True)
        left.addWidget(self.table, 1)
        controls = QHBoxLayout()
        self.preview = QPushButton("Previsualizar voz")
        self.play = QPushButton("Reproducir archivo")
        self.stop_play = QPushButton("Detener audio")
        controls.addWidget(self.preview)
        controls.addWidget(self.play)
        controls.addWidget(self.stop_play)
        controls.addStretch()
        left.addLayout(controls)
        body.addLayout(left, 1)

        panel = QFrame()
        panel.setFrameShape(QFrame.Shape.StyledPanel)
        panel.setMinimumWidth(310)
        panel.setMaximumWidth(370)
        form = QFormLayout(panel)
        form.setContentsMargins(16, 16, 16, 16)
        form.setRowWrapPolicy(QFormLayout.RowWrapPolicy.WrapLongRows)
        form.setFormAlignment(Qt.AlignmentFlag.AlignTop)
        form.setVerticalSpacing(9)
        panel_title = QLabel("Configuración")
        panel_title.setStyleSheet("font-size: 17px; font-weight: 600;")
        form.addRow(panel_title)
        self.key = QLineEdit()
        self.key.setEchoMode(QLineEdit.EchoMode.Password)
        self.key.setPlaceholderText("Disponible en el entorno" if os.getenv("OPENAI_API_KEY") else "Clave de API de OpenAI")
        form.addRow("API key", self.key)
        credential_buttons = QHBoxLayout()
        self.remember_key = QPushButton("Guardar clave")
        self.remove_key = QPushButton("Olvidar clave")
        self.remember_key.setToolTip("Guardar en el llavero del sistema")
        self.remove_key.setToolTip("Eliminar la clave almacenada")
        credential_buttons.addWidget(self.remember_key)
        credential_buttons.addWidget(self.remove_key)
        form.addRow(credential_buttons)
        self.model = QLineEdit(self.preferences.value("model", MODEL, str))
        form.addRow("Modelo", self.model)
        self.voice = QComboBox()
        self.voice.addItems(VOICES)
        self.voice.setCurrentText(self.preferences.value("voice", "marin", str))
        form.addRow("Voz", self.voice)
        self.instructions = QPlainTextEdit(self.preferences.value("instructions", DEFAULT_STYLE, str))
        self.instructions.setMaximumHeight(100)
        form.addRow("Instrucciones de voz", self.instructions)
        self.fmt = QComboBox()
        self.fmt.addItems(["MP3", "WAV"])
        self.fmt.setCurrentText(self.preferences.value("format", "MP3", str))
        form.addRow("Formato", self.fmt)
        self.concurrency = QSpinBox()
        self.concurrency.setRange(1, 20)
        self.concurrency.setValue(self.preferences.value("concurrency", 3, int))
        form.addRow("Simultáneos", self.concurrency)
        self.retries = QSpinBox()
        self.retries.setRange(1, 10)
        self.retries.setValue(self.preferences.value("retries", 3, int))
        form.addRow("Intentos", self.retries)
        self.output = QLineEdit(self.preferences.value("output", str(Path.home() / "VoxBatch" / "audio"), str))
        output_line = QHBoxLayout()
        output_line.addWidget(self.output)
        self.pick_output = QPushButton("…")
        output_line.addWidget(self.pick_output)
        form.addRow("Destino", output_line)
        self.overwrite = QCheckBox("Permitir sobrescribir archivos")
        form.addRow(self.overwrite)
        self.estimate_label = QLabel("Carga un catálogo para calcular el consumo.")
        self.estimate_label.setWordWrap(True)
        form.addRow(self.estimate_label)
        disclosure = QLabel("Las voces se generan mediante inteligencia artificial.")
        disclosure.setWordWrap(True)
        disclosure.setStyleSheet("font-size: 11px;")
        form.addRow(disclosure)
        body.addWidget(panel)
        layout.addLayout(body, 1)
        footer = QHBoxLayout()
        self.status = QLabel("Selecciona un catálogo.")
        self.status.setWordWrap(True)
        self.progress = QProgressBar()
        self.progress.setMinimumWidth(140)
        self.progress.setRange(0, 1)
        self.progress.setValue(0)
        self.generate = QPushButton("Generar audios")
        self.generate.setStyleSheet("QPushButton {background: #087F72; color: white; padding: 9px 20px; font-weight: 600; border-radius: 6px;} QPushButton:disabled {background: #808080; color: #ededed;}")
        self.cancel = QPushButton("Cancelar")
        footer.addWidget(self.status, 1)
        footer.addWidget(self.progress)
        footer.addWidget(self.cancel)
        footer.addWidget(self.generate)
        layout.addLayout(footer)

        self.player = QMediaPlayer(self)
        self.audio_output = QAudioOutput(self)
        self.player.setAudioOutput(self.audio_output)
        self.player.errorOccurred.connect(lambda _, text: self.status.setText("Reproducción: " + text))
        self.remember_key.clicked.connect(self.store_api_key)
        self.remove_key.clicked.connect(self.remove_api_key)
        self.open_project.clicked.connect(self.choose_project)
        self.save_project_button.clicked.connect(self.write_project)
        self.browse.clicked.connect(self.choose_catalog)
        self.reload.clicked.connect(self.load_catalog)
        self.sheet.currentIndexChanged.connect(lambda _: self.load_catalog())
        self.pick_output.clicked.connect(self.choose_output)
        self.generate.clicked.connect(self.start_batch)
        self.preview.clicked.connect(self.start_preview)
        self.play.clicked.connect(self.play_selected)
        self.stop_play.clicked.connect(self.player.stop)
        self.cancel.clicked.connect(self.cancel_batch)
        self.open_output.clicked.connect(self.show_output)
        self.open_report.clicked.connect(lambda: self.open_path(self.report_path))
        self.table.itemSelectionChanged.connect(self.update_controls)
        for signal in (self.voice.currentTextChanged, self.model.textChanged,
                       self.instructions.textChanged, self.fmt.currentTextChanged,
                       self.output.editingFinished, self.overwrite.toggled):
            signal.connect(self.refresh_plan)
        self.set_busy(False)
        if self.preferences.value("remember_key", False, bool):
            try:
                self.key.setText(load_key())
            except CredentialError:
                self.status.setText("Desbloquea el llavero o introduce tu clave de API.")
        if self.catalog.text() and Path(self.catalog.text()).is_file():
            self.set_sheets()
            self.load_catalog()

    def settings(self):
        if not self.output.text().strip():
            raise ValueError("Selecciona una carpeta de salida.")
        return Settings(output=Path(self.output.text()).expanduser().resolve(),
                        model=self.model.text().strip(), voice=self.voice.currentText(),
                        instructions=self.instructions.toPlainText().strip(),
                        format=self.fmt.currentText().lower(), concurrency=self.concurrency.value(),
                        retries=self.retries.value(), overwrite=self.overwrite.isChecked())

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

    def choose_project(self):
        path, _ = QFileDialog.getOpenFileName(self, "Abrir proyecto", "", "Proyecto VoxBatch (*.json)")
        if not path:
            return
        try:
            catalog, sheet, settings = load_project(path)
            if not catalog.is_file():
                raise ValueError(f"No se encontró el catálogo: {catalog}")
            self.catalog.setText(str(catalog))
            self.set_sheets()
            self.sheet.blockSignals(True)
            self.sheet.setCurrentText(sheet or "—")
            self.sheet.blockSignals(False)
            self.model.setText(settings.model)
            self.voice.setCurrentText(settings.voice)
            self.instructions.setPlainText(settings.instructions)
            self.fmt.setCurrentText(settings.format.upper())
            self.concurrency.setValue(settings.concurrency)
            self.retries.setValue(settings.retries)
            self.output.setText(str(settings.output))
            self.overwrite.setChecked(False)
            self.load_catalog()
        except Exception as exc:
            QMessageBox.warning(self, "Proyecto", str(exc))

    def write_project(self):
        if not self.rows:
            return
        path, _ = QFileDialog.getSaveFileName(self, "Guardar proyecto", "proyecto.json", "Proyecto VoxBatch (*.json)")
        if not path:
            return
        try:
            if not path.lower().endswith(".json"):
                path += ".json"
            catalog, sheet = self.loaded_source
            save_project(path, catalog, sheet, self.settings())
            self.status.setText("Proyecto guardado.")
        except Exception as exc:
            QMessageBox.warning(self, "Proyecto", str(exc))

    def choose_catalog(self):
        path, _ = QFileDialog.getOpenFileName(self, "Seleccionar catálogo", self.catalog.text(), "Catálogos (*.xlsx *.csv)")
        if path:
            self.catalog.setText(path)
            self.set_sheets()
            self.load_catalog()

    def set_sheets(self):
        self.sheet.blockSignals(True)
        self.sheet.clear()
        try:
            if Path(self.catalog.text()).suffix.lower() == ".xlsx":
                from openpyxl import load_workbook
                wb = load_workbook(self.catalog.text(), read_only=True)
                try:
                    self.sheet.addItems(wb.sheetnames)
                    preferred = self.preferences.value("sheet", "", str)
                    if preferred in wb.sheetnames:
                        self.sheet.setCurrentText(preferred)
                finally:
                    wb.close()
            else:
                self.sheet.addItem("—")
        except Exception as exc:
            self.status.setText(str(exc))
        finally:
            self.sheet.blockSignals(False)

    def load_catalog(self):
        if self.worker is not None or not self.catalog.text():
            return
        try:
            path = Path(self.catalog.text())
            sheet = self.sheet.currentText() if path.suffix.lower() == ".xlsx" else None
            self.rows = read_catalog(path, sheet or None)
            self.loaded_source = (path, sheet)
        except Exception as exc:
            self.rows = []
            self.loaded_source = None
            self.table.setRowCount(0)
            self.status.setText("No se pudo cargar el catálogo.")
            QMessageBox.warning(self, "Catálogo", str(exc))
            self.update_controls()
            return
        self.table.setRowCount(len(self.rows))
        self.status.setText(f"{len(self.rows)} registros cargados.")
        self.progress.setRange(0, len(self.rows))
        self.progress.setValue(0)
        self.refresh_plan()
        if self.rows:
            self.table.selectRow(0)

    def refresh_plan(self, *_):
        if self.worker is not None:
            return
        try:
            settings = self.settings()
            items = plan(self.rows, settings)
            pending = [row for row, state, _, _ in items if state == "pending"]
            seconds, usd = estimate(pending, settings)
            self.estimate_label.setText(
                f"{len(pending)} por generar · {seconds / 60:.1f} min\n"
                + (f"Costo orientativo: USD {usd:.4f}" if usd is not None else "Costo no disponible"))
            for i, (row, state, detail, _) in enumerate(items):
                for j, value in enumerate((row.audio_id, row.text, row.voice_for(settings), STATUS[state])):
                    cell = QTableWidgetItem(value)
                    cell.setToolTip(detail if j == 3 else value)
                    self.table.setItem(i, j, cell)
        except Exception as exc:
            self.estimate_label.setText(str(exc))
        self.update_controls()

    def choose_output(self):
        directory = QFileDialog.getExistingDirectory(self, "Carpeta de salida", self.output.text())
        if directory:
            self.output.setText(directory)
            self.refresh_plan()

    def update_controls(self):
        idle = self.worker is None
        selected = self.table.currentRow() >= 0 and bool(self.rows)
        self.generate.setEnabled(idle and bool(self.rows))
        self.open_project.setEnabled(idle)
        self.save_project_button.setEnabled(idle and bool(self.rows))
        self.preview.setEnabled(idle and selected)
        self.play.setEnabled(idle and selected)
        self.cancel.setEnabled(not idle)
        self.open_report.setEnabled(self.report_path is not None)

    def set_busy(self, busy):
        for widget in (self.browse, self.reload, self.sheet, self.key, self.model, self.voice,
                       self.instructions, self.fmt, self.concurrency, self.retries, self.output,
                       self.pick_output, self.overwrite, self.open_output, self.remember_key, self.remove_key):
            widget.setEnabled(not busy)
        self.update_controls()

    def save_preferences(self):
        for key, value in {
            "catalog": self.catalog.text(), "sheet": self.sheet.currentText(),
            "model": self.model.text(), "voice": self.voice.currentText(),
            "instructions": self.instructions.toPlainText(), "format": self.fmt.currentText(),
            "concurrency": self.concurrency.value(), "retries": self.retries.value(),
            "output": self.output.text(),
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
        return QMessageBox.question(
            self, "Confirmar generación",
            f"Se enviarán {len(pending)} textos a OpenAI ({seconds / 60:.1f} min estimados).{cost}\n"
            "El consumo final puede variar.") == QMessageBox.StandardButton.Yes

    def start_batch(self):
        try:
            settings = self.settings()
            pending = [r for r, state, _, _ in plan(self.rows, settings) if state == "pending"]
            if not self.confirm(pending, settings):
                return
            self.save_preferences()
            self.start_worker(self.rows, settings, preview=False)
        except Exception as exc:
            QMessageBox.warning(self, "Configuración", str(exc))

    def start_preview(self):
        index = self.table.currentRow()
        if index < 0:
            return
        try:
            self.player.stop()
            self.player.setSource(QUrl())
            if self.preview_dir:
                self.preview_dir.cleanup()
                self.preview_dir = None
            settings = replace(self.settings(), format="wav", concurrency=1, overwrite=False)
            row = self.rows[index]
            # Limita el costo de una previsualización sin truncar el texto real del catálogo.
            words = row.text.split()
            preview = replace(row, text=" ".join(words[:45]))
            if not self.confirm([preview], settings):
                return
            self.preview_dir = tempfile.TemporaryDirectory(prefix="voxbatch-preview-")
            settings = replace(settings, output=Path(self.preview_dir.name))
            self.start_worker([preview], settings, preview=True)
        except Exception as exc:
            QMessageBox.warning(self, "Previsualización", str(exc))

    def start_worker(self, rows, settings, *, preview):
        self.player.stop()
        self.player.setSource(QUrl())
        self.previewing = preview
        self.completed_count = 0
        self.progress.setRange(0, len(rows))
        self.progress.setValue(0)
        self.worker = BatchWorker(rows, settings, self.api_key(), self)
        self.worker.updated.connect(self.on_progress)
        self.worker.completed.connect(self.on_completed)
        self.worker.failed.connect(self.on_failed)
        self.worker.finished.connect(self.on_finished)
        self.set_busy(True)
        self.status.setText("Generando muestra…" if preview else "Generando audios…")
        self.worker.start()

    def on_progress(self, index, result):
        self.completed_count += 1
        self.progress.setValue(self.completed_count)
        self.status.setText(f"{result.audio_id}: {STATUS[result.status]}")
        if not self.previewing:
            cell = QTableWidgetItem(STATUS[result.status])
            cell.setToolTip(result.detail)
            self.table.setItem(index, 3, cell)

    def on_completed(self, results, report):
        if self.previewing:
            result = results[0]
            if result.status in ("generated", "review"):
                self.play_path(Path(self.preview_dir.name) / result.filename)
                self.status.setText("Revisar muestra." if result.status == "review" else "Muestra generada.")
            else:
                self.status.setText(result.detail or STATUS[result.status])
            return
        self.report_path = Path(report)
        generated = sum(r.status == "generated" for r in results)
        cached = sum(r.status == "cached" for r in results)
        review = sum(r.status == "review" for r in results)
        errors = len(results) - generated - cached - review
        self.status.setText(f"{generated} generados · {cached} sin cambios · {review} por revisar · {errors} pendientes o errores")

    def on_failed(self, error):
        self.status.setText("No se completó el proceso.")
        QMessageBox.warning(self, "VoxBatch", error)

    def on_finished(self):
        worker, self.worker = self.worker, None
        if worker:
            worker.deleteLater()
        self.set_busy(False)
        if not self.previewing:
            try:
                settings = self.settings()
                pending = [r for r, state, _, _ in plan(self.rows, settings) if state == "pending"]
                seconds, usd = estimate(pending, settings)
                self.estimate_label.setText(
                    f"{len(pending)} por generar · {seconds / 60:.1f} min\n"
                    + (f"Costo orientativo: USD {usd:.4f}" if usd is not None else "Costo no disponible"))
            except Exception:
                pass
        if self.close_after_run:
            self.close()

    def cancel_batch(self):
        if self.worker:
            self.worker.cancel.set()
            self.cancel.setEnabled(False)
            self.status.setText("Cancelando…")

    def play_path(self, path):
        self.player.setSource(QUrl.fromLocalFile(str(path.resolve())))
        self.player.play()

    def play_selected(self):
        try:
            row = self.rows[self.table.currentRow()]
            path = row.target(self.settings())
            if not path.is_file():
                raise ValueError("Este audio aún no se ha generado.")
            self.play_path(path)
        except Exception as exc:
            QMessageBox.information(self, "Reproducción", str(exc))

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
        if self.worker:
            if QMessageBox.question(self, "Cerrar VoxBatch", "¿Cancelar la generación y cerrar la aplicación?") == QMessageBox.StandardButton.Yes:
                self.close_after_run = True
                self.cancel_batch()
            event.ignore()
            return
        self.save_preferences()
        self.player.stop()
        self.player.setSource(QUrl())
        if self.preview_dir:
            self.preview_dir.cleanup()
        event.accept()


def main():
    app = QApplication.instance() or QApplication(sys.argv[:1])
    app.setStyle("Fusion")
    app.setStyleSheet("""
        QLineEdit, QComboBox, QSpinBox {
            min-height: 23px; padding: 3px 6px; border: 1px solid palette(mid);
            border-radius: 4px; background: palette(base);
        }
        QPlainTextEdit, QTableWidget {
            border: 1px solid palette(mid); border-radius: 4px;
        }
        QPushButton { padding: 6px 10px; border-radius: 4px; }
        QHeaderView::section { padding: 7px 5px; }
        QProgressBar { min-height: 20px; text-align: center; }
    """)
    app.setApplicationName("VoxBatch")
    app.setApplicationVersion(__version__)
    icon_path = Path(__file__).with_name("resources") / "voxbatch.png"
    if icon_path.is_file():
        app.setWindowIcon(QIcon(str(icon_path)))
    app.setOrganizationName("VoxBatch")
    window = MainWindow()
    window.show()
    return app.exec()
