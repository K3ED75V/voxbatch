import os
from pathlib import Path
from PySide6.QtCore import Qt
from PySide6.QtGui import QColor, QPalette
from PySide6.QtWidgets import (
    QCheckBox, QComboBox, QFormLayout, QFrame, QHBoxLayout, QHeaderView,
    QLabel, QLineEdit, QPlainTextEdit, QProgressBar, QPushButton, QScrollArea,
    QSpinBox, QSplitter, QTableView, QVBoxLayout, QWidget,
)
from .gui_models import CatalogFilter, CatalogModel, STATUS
from .gui_widgets import Player
from .models import DEFAULT_STYLE, MODEL, VOICES


def build_ui(self):
    root = QWidget()
    self.setCentralWidget(root)
    layout = QVBoxLayout(root)
    layout.setContentsMargins(20, 18, 20, 14)
    layout.setSpacing(12)
    header = QHBoxLayout()
    brand = QLabel("VoxBatch")
    brand.setObjectName("brand")
    header.addWidget(brand)
    disclosure = QLabel("Voces generadas por IA")
    disclosure.setObjectName("muted")
    header.addWidget(disclosure)
    header.addStretch()
    self.open_project = QPushButton("Abrir proyecto")
    self.save_project_button = QPushButton("Guardar proyecto")
    self.open_output = QPushButton("Abrir carpeta")
    self.open_report = QPushButton("Abrir reporte")
    for button in (self.open_project, self.save_project_button, self.open_output, self.open_report):
        header.addWidget(button)
    layout.addLayout(header)

    splitter = QSplitter(Qt.Orientation.Horizontal)
    splitter.setChildrenCollapsible(False)
    workspace = QWidget()
    left = QVBoxLayout(workspace)
    left.setContentsMargins(0, 0, 8, 0)
    left.setSpacing(10)
    source = QHBoxLayout()
    self.catalog = QLineEdit(self.preferences.value("catalog", "", str))
    self.catalog.setReadOnly(True)
    self.catalog.setPlaceholderText("Selecciona un catálogo CSV o Excel")
    self.browse = QPushButton("Abrir catálogo…")
    self.reload = QPushButton("Recargar")
    source.addWidget(self.catalog, 1)
    source.addWidget(self.browse)
    source.addWidget(self.reload)
    left.addLayout(source)
    summary = QHBoxLayout()
    self.metrics = {}
    for key, label in (("total", "Registros"), ("done", "Completados"),
                       ("review", "Por revisar"), ("pending", "Pendientes")):
        card = QFrame()
        card.setObjectName("metric")
        card_layout = QVBoxLayout(card)
        card_layout.setContentsMargins(12, 8, 12, 8)
        name = QLabel(label)
        name.setObjectName("muted")
        value = QLabel("0")
        value.setObjectName("metricValue")
        card_layout.addWidget(name)
        card_layout.addWidget(value)
        self.metrics[key] = value
        summary.addWidget(card, 1)
    left.addLayout(summary)

    filters = QHBoxLayout()
    self.sheet = QComboBox()
    self.sheet.setMinimumWidth(100)
    self.sheet.addItem("—")
    filters.addWidget(QLabel("Hoja"))
    filters.addWidget(self.sheet)
    self.search = QLineEdit()
    self.search.setClearButtonEnabled(True)
    self.search.setPlaceholderText("Buscar registros…")
    filters.addWidget(self.search, 1)
    self.filter = QComboBox()
    self.filter.addItem("Todos los estados", "")
    for state, label in STATUS.items():
        self.filter.addItem(label, state)
    filters.addWidget(self.filter)
    left.addLayout(filters)

    self.catalog_model = CatalogModel(self)
    self.proxy = CatalogFilter(self)
    self.proxy.setSourceModel(self.catalog_model)
    self.table = QTableView()
    self.table.setModel(self.proxy)
    self.table.setSelectionBehavior(QTableView.SelectionBehavior.SelectRows)
    self.table.setSelectionMode(QTableView.SelectionMode.ExtendedSelection)
    self.table.setSortingEnabled(True)
    self.table.sortByColumn(0, Qt.SortOrder.AscendingOrder)
    self.table.setAlternatingRowColors(True)
    self.table.setWordWrap(False)
    self.table.verticalHeader().hide()
    self.table.verticalHeader().setDefaultSectionSize(35)
    header_view = self.table.horizontalHeader()
    header_view.setSectionResizeMode(QHeaderView.ResizeMode.Interactive)
    header_view.setSectionResizeMode(1, QHeaderView.ResizeMode.Stretch)
    self.table.setColumnWidth(0, 145)
    self.table.setColumnWidth(2, 85)
    self.table.setColumnWidth(3, 108)
    left.addWidget(self.table, 1)
    actions = QHBoxLayout()
    self.edit = QPushButton("Editar")
    self.preview = QPushButton("Previsualizar")
    self.play = QPushButton("Escuchar")
    self.review = QPushButton("Revisar audio")
    self.selected_generate = QPushButton("Generar selección")
    self.regenerate = QPushButton("Regenerar")
    for button in (self.edit, self.preview, self.play, self.review, self.selected_generate, self.regenerate):
        actions.addWidget(button)
    actions.addStretch()
    left.addLayout(actions)
    self.player_widget = Player(self)
    self.player = self.player_widget.media
    left.addWidget(self.player_widget)
    splitter.addWidget(workspace)

    scroll = QScrollArea()
    scroll.setWidgetResizable(True)
    scroll.setMinimumWidth(320)
    scroll.setMaximumWidth(440)
    scroll.setFrameShape(QFrame.Shape.NoFrame)
    panel = QWidget()
    panel.setObjectName("settingsPanel")
    form = QFormLayout(panel)
    form.setContentsMargins(14, 12, 14, 14)
    form.setVerticalSpacing(11)
    form.setRowWrapPolicy(QFormLayout.RowWrapPolicy.WrapLongRows)
    title = QLabel("Configuración")
    title.setObjectName("sectionTitle")
    form.addRow(title)
    self.key = QLineEdit()
    self.key.setEchoMode(QLineEdit.EchoMode.Password)
    self.key.setPlaceholderText("Clave disponible en el entorno" if os.getenv("OPENAI_API_KEY") else "Clave de API de OpenAI")
    form.addRow("API key", self.key)
    credential_buttons = QHBoxLayout()
    self.remember_key = QPushButton("Guardar clave")
    self.remove_key = QPushButton("Olvidar clave")
    credential_buttons.addWidget(self.remember_key)
    credential_buttons.addWidget(self.remove_key)
    form.addRow(credential_buttons)
    self.model = QComboBox()
    self.model.setEditable(True)
    self.model.addItems([MODEL, "gpt-realtime-2.1"])
    self.model.setCurrentText(self.preferences.value("model", MODEL, str))
    form.addRow("Modelo", self.model)
    self.voice = QComboBox()
    self.voice.addItems(VOICES)
    self.voice.setCurrentText(self.preferences.value("voice", "marin", str))
    form.addRow("Voz", self.voice)
    self.instructions = QPlainTextEdit(self.preferences.value("instructions", DEFAULT_STYLE, str))
    self.instructions.setMaximumHeight(100)
    form.addRow("Instrucciones", self.instructions)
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
    self.audio_options = QPushButton("Procesamiento de audio…")
    form.addRow(self.audio_options)
    output_line = QHBoxLayout()
    self.output = QLineEdit(self.preferences.value("output", str(Path.home() / "VoxBatch" / "audio"), str))
    self.pick_output = QPushButton("…")
    output_line.addWidget(self.output)
    output_line.addWidget(self.pick_output)
    form.addRow("Destino", output_line)
    self.overwrite = QCheckBox("Permitir sobrescribir archivos externos")
    form.addRow(self.overwrite)
    self.estimate_label = QLabel("Carga un catálogo para calcular el consumo.")
    self.estimate_label.setWordWrap(True)
    self.estimate_label.setObjectName("estimate")
    form.addRow(self.estimate_label)
    scroll.setWidget(panel)
    splitter.addWidget(scroll)
    splitter.setStretchFactor(0, 1)
    splitter.setStretchFactor(1, 0)
    splitter.setSizes([870, 350])
    layout.addWidget(splitter, 1)

    footer = QHBoxLayout()
    self.status = QLabel("Selecciona un catálogo.")
    self.status.setWordWrap(True)
    self.progress = QProgressBar()
    self.progress.setRange(0, 1)
    self.progress.setValue(0)
    self.progress.setMinimumWidth(150)
    self.cancel = QPushButton("Cancelar")
    self.generate = QPushButton("Generar audios")
    self.generate.setObjectName("primary")
    footer.addWidget(self.status, 1)
    footer.addWidget(self.progress)
    footer.addWidget(self.cancel)
    footer.addWidget(self.generate)
    layout.addLayout(footer)


def apply_style(app):
    dark = app.palette().color(QPalette.ColorRole.Window).lightness() < 100
    app.setStyle("Fusion")
    palette = app.palette()
    if not dark:
        for role, color in {
            QPalette.ColorRole.Window: "#f3f5f5",
            QPalette.ColorRole.Base: "#ffffff",
            QPalette.ColorRole.AlternateBase: "#f6f8f8",
            QPalette.ColorRole.WindowText: "#172725",
            QPalette.ColorRole.Text: "#172725",
            QPalette.ColorRole.Button: "#ffffff",
            QPalette.ColorRole.ButtonText: "#172725",
            QPalette.ColorRole.Mid: "#cfd9d7",
            QPalette.ColorRole.PlaceholderText: "#647472",
        }.items():
            palette.setColor(role, QColor(color))
    palette.setColor(QPalette.ColorRole.Highlight, QColor("#087F72"))
    palette.setColor(QPalette.ColorRole.HighlightedText, QColor("#ffffff"))
    palette.setColor(QPalette.ColorGroup.Disabled, QPalette.ColorRole.Text, QColor("#929e9b"))
    palette.setColor(QPalette.ColorGroup.Disabled, QPalette.ColorRole.ButtonText, QColor("#929e9b"))
    app.setPalette(palette)
    app.setStyleSheet("""
        QWidget { font-size: 13px; }
        QLabel#brand { font-size: 25px; font-weight: 700; }
        QLabel#sectionTitle { font-size: 17px; font-weight: 600; }
        QLabel#metricValue { font-size: 24px; font-weight: 650; }
        QLabel#muted { color: palette(placeholder-text); font-size: 12px; }
        QFrame#metric, QWidget#settingsPanel { border: 1px solid palette(mid); border-radius: 8px; background: palette(base); }
        QLabel#estimate { padding: 12px; background: palette(alternate-base); border-radius: 6px; }
        QLineEdit, QComboBox, QSpinBox, QDoubleSpinBox {
            min-height: 25px; padding: 3px 6px; border: 1px solid palette(mid);
            border-radius: 5px; background: palette(base);
        }
        QPlainTextEdit, QTableView { border: 1px solid palette(mid); border-radius: 6px; }
        QPushButton { padding: 7px 10px; border: 1px solid palette(mid); border-radius: 5px; }
        QPushButton:hover { background: palette(alternate-base); }
        QPushButton#primary { background: #087F72; color: white; padding: 10px 22px; font-weight: 600; border: none; }
        QPushButton#primary:disabled { background: palette(mid); color: palette(text); }
        QHeaderView::section { padding: 9px 6px; background: palette(alternate-base);
            border: 0; border-bottom: 1px solid palette(mid); font-weight: 600; }
        QTableView { gridline-color: palette(alternate-base); }
        QPushButton:disabled { color: palette(placeholder-text); }
        QSplitter::handle { background: transparent; }
        QProgressBar { min-height: 20px; text-align: center; }
        QProgressBar::chunk { background: #087F72; }
    """)
