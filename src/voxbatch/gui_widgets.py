from dataclasses import replace

from PySide6.QtCore import Qt, QUrl
from PySide6.QtMultimedia import QAudioOutput, QMediaPlayer
from PySide6.QtWidgets import (QCheckBox, QComboBox, QDialog, QDialogButtonBox, QDoubleSpinBox,
                              QFormLayout, QHBoxLayout, QLabel, QMessageBox, QPlainTextEdit,
                              QPushButton, QSlider, QSpinBox, QVBoxLayout, QWidget)

from .models import BITRATES, SAMPLE_RATES, VOICES
from .text import parse_pronunciations


class AudioOptions(QDialog):
    def __init__(self, settings, parent=None):
        super().__init__(parent)
        self.setWindowTitle("Procesamiento de audio")
        self.resize(520, 480)
        self.settings = settings
        layout = QVBoxLayout(self)
        form = QFormLayout()
        layout.addLayout(form)
        self.rate = QComboBox()
        self.rate.addItems([str(v) for v in SAMPLE_RATES])
        self.rate.setCurrentText(str(settings.sample_rate))
        form.addRow("Frecuencia (Hz)", self.rate)
        self.channels = QComboBox()
        self.channels.addItems(["Mono", "Estéreo"])
        self.channels.setCurrentIndex(settings.channels - 1)
        form.addRow("Canales", self.channels)
        self.bitrate = QComboBox()
        self.bitrate.addItems([str(v) for v in BITRATES])
        self.bitrate.setCurrentText(str(settings.bitrate))
        form.addRow("Bitrate MP3 (kb/s)", self.bitrate)
        self.trim = QCheckBox("Recortar silencios iniciales y finales")
        self.trim.setChecked(settings.trim_silence)
        form.addRow(self.trim)
        self.normalize = QCheckBox("Normalizar nivel RMS")
        self.normalize.setChecked(settings.normalize_dbfs is not None)
        self.level = QDoubleSpinBox()
        self.level.setRange(-40, -6)
        self.level.setValue(settings.normalize_dbfs if settings.normalize_dbfs is not None else -18)
        self.level.setSuffix(" dBFS")
        self.level.setEnabled(self.normalize.isChecked())
        self.normalize.toggled.connect(self.level.setEnabled)
        form.addRow(self.normalize, self.level)
        self.segment = QSpinBox()
        self.segment.setRange(100, 4000)
        self.segment.setValue(settings.segment_chars)
        form.addRow("Caracteres por segmento", self.segment)
        self.adaptive = QCheckBox("Ajustar concurrencia ante límites de API")
        self.adaptive.setChecked(settings.adaptive)
        form.addRow(self.adaptive)
        self.timeout = QSpinBox()
        self.timeout.setRange(1, 86400)
        self.timeout.setValue(min(86400, int(settings.timeout)))
        form.addRow("Tiempo de espera (s)", self.timeout)
        label = QLabel("Diccionario de pronunciación · término=pronunciación")
        label.setWordWrap(True)
        layout.addWidget(label)
        self.dictionary = QPlainTextEdit("\n".join(f"{a}={b}" for a, b in settings.pronunciations))
        self.dictionary.setPlaceholderText("VoxBatch=Vox batch")
        layout.addWidget(self.dictionary)
        buttons = QDialogButtonBox(QDialogButtonBox.StandardButton.Ok | QDialogButtonBox.StandardButton.Cancel)
        for standard, label in ((QDialogButtonBox.StandardButton.Ok, "Aceptar"),
                                (QDialogButtonBox.StandardButton.Save, "Guardar"),
                                (QDialogButtonBox.StandardButton.Cancel, "Cancelar")):
            button = buttons.button(standard)
            if button:
                button.setText(label)
        buttons.accepted.connect(self.validate)
        buttons.rejected.connect(self.reject)
        layout.addWidget(buttons)

    def validate(self):
        try:
            self.settings = replace(self.settings, sample_rate=int(self.rate.currentText()),
                channels=self.channels.currentIndex() + 1, bitrate=int(self.bitrate.currentText()),
                trim_silence=self.trim.isChecked(), normalize_dbfs=self.level.value() if self.normalize.isChecked() else None,
                segment_chars=self.segment.value(), adaptive=self.adaptive.isChecked(),
                timeout=self.timeout.value(), pronunciations=parse_pronunciations(self.dictionary.toPlainText()))
        except ValueError as exc:
            QMessageBox.warning(self, "Configuración", str(exc))
            return
        self.accept()


class EditRowDialog(QDialog):
    def __init__(self, row, parent=None):
        super().__init__(parent)
        self.row = row
        self.setWindowTitle("Editar " + row.audio_id)
        self.resize(560, 440)
        layout = QVBoxLayout(self)
        layout.addWidget(QLabel("Texto"))
        self.text = QPlainTextEdit(row.text)
        layout.addWidget(self.text, 1)
        form = QFormLayout()
        self.voice = QComboBox()
        self.voice.addItem("Voz global", "")
        for voice in VOICES:
            self.voice.addItem(voice, voice)
        self.voice.setCurrentIndex(self.voice.findData(row.voice))
        form.addRow("Voz", self.voice)
        self.instructions = QPlainTextEdit(row.instructions)
        self.instructions.setPlaceholderText("Usar instrucciones globales")
        self.instructions.setMaximumHeight(95)
        form.addRow("Instrucciones", self.instructions)
        layout.addLayout(form)
        buttons = QDialogButtonBox(QDialogButtonBox.StandardButton.Save | QDialogButtonBox.StandardButton.Cancel)
        for standard, label in ((QDialogButtonBox.StandardButton.Ok, "Aceptar"),
                                (QDialogButtonBox.StandardButton.Save, "Guardar"),
                                (QDialogButtonBox.StandardButton.Cancel, "Cancelar")):
            button = buttons.button(standard)
            if button:
                button.setText(label)
        buttons.accepted.connect(self.validate)
        buttons.rejected.connect(self.reject)
        layout.addWidget(buttons)

    def validate(self):
        try:
            self.row = replace(self.row, text=self.text.toPlainText().strip(),
                               voice=self.voice.currentData(), instructions=self.instructions.toPlainText().strip())
        except ValueError as exc:
            QMessageBox.warning(self, "Registro", str(exc))
            return
        self.accept()


class ReviewDialog(QDialog):
    def __init__(self, row, transcript, detail, path, parent=None):
        super().__init__(parent)
        self.setWindowTitle("Revisar " + row.audio_id)
        self.resize(700, 430)
        layout = QVBoxLayout(self)
        explanation = QLabel(detail or "Compara el audio con el texto original.")
        explanation.setWordWrap(True)
        layout.addWidget(explanation)
        panes = QHBoxLayout()
        for label, value in (("Texto original", row.text), ("Transcripción", transcript or "Sin transcripción")):
            column = QVBoxLayout()
            column.addWidget(QLabel(label))
            edit = QPlainTextEdit(value)
            edit.setReadOnly(True)
            column.addWidget(edit)
            panes.addLayout(column)
        layout.addLayout(panes)
        self.player = Player(self)
        self.player.media.setSource(QUrl.fromLocalFile(str(path.resolve())))
        layout.addWidget(self.player)
        self.finished.connect(lambda: self.player.clear())
        buttons = QDialogButtonBox()
        approve = buttons.addButton("Aprobar audio", QDialogButtonBox.ButtonRole.AcceptRole)
        approve.clicked.connect(self.accept)
        cancel = buttons.addButton(QDialogButtonBox.StandardButton.Cancel)
        cancel.setText("Cancelar")
        cancel.clicked.connect(self.reject)
        layout.addWidget(buttons)


def duration_text(ms):
    seconds = max(0, ms // 1000)
    return f"{seconds // 60}:{seconds % 60:02d}"


class Player(QWidget):
    def __init__(self, parent=None):
        super().__init__(parent)
        self.media = QMediaPlayer(self)
        self.output = QAudioOutput(self)
        self.media.setAudioOutput(self.output)
        layout = QHBoxLayout(self)
        layout.setContentsMargins(0, 0, 0, 0)
        self.toggle = QPushButton("Reproducir")
        self.toggle.clicked.connect(self.toggle_play)
        layout.addWidget(self.toggle)
        self.stop = QPushButton("Detener")
        self.stop.clicked.connect(self.media.stop)
        layout.addWidget(self.stop)
        self.position = QSlider(Qt.Orientation.Horizontal)
        self.position.setRange(0, 0)
        self.position.sliderMoved.connect(self.media.setPosition)
        layout.addWidget(self.position, 1)
        self.time = QLabel("0:00 / 0:00")
        layout.addWidget(self.time)
        layout.addWidget(QLabel("Vol."))
        self.volume = QSlider(Qt.Orientation.Horizontal)
        self.volume.setMaximumWidth(90)
        self.volume.setRange(0, 100)
        self.volume.setValue(75)
        self.output.setVolume(.75)
        self.volume.valueChanged.connect(lambda value: self.output.setVolume(value / 100))
        layout.addWidget(self.volume)
        self.media.positionChanged.connect(self.update_position)
        self.media.durationChanged.connect(self.update_duration)
        self.media.playbackStateChanged.connect(
            lambda state: self.toggle.setText("Pausar" if state == QMediaPlayer.PlaybackState.PlayingState else "Reproducir"))

    def update_duration(self, value):
        self.position.setRange(0, value)
        self.update_position(self.media.position())

    def update_position(self, value):
        if not self.position.isSliderDown():
            self.position.setValue(value)
        self.time.setText(f"{duration_text(value)} / {duration_text(self.media.duration())}")

    def toggle_play(self):
        if self.media.playbackState() == QMediaPlayer.PlaybackState.PlayingState:
            self.media.pause()
        else:
            self.media.play()

    def play_path(self, path):
        self.media.setSource(QUrl.fromLocalFile(str(path.resolve())))
        self.media.play()

    def clear(self):
        self.media.stop()
        self.media.setSource(QUrl())
