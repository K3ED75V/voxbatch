from PySide6.QtCore import QAbstractTableModel, QModelIndex, QSortFilterProxyModel, Qt
from PySide6.QtGui import QColor

STATUS = {
    "pending": "Pendiente", "cached": "Sin cambios", "generated": "Generado",
    "review": "Revisar", "blocked": "Protegido", "error": "Error",
    "cancelled": "Cancelado", "approved": "Aprobado",
}


class CatalogModel(QAbstractTableModel):
    def __init__(self, parent=None):
        super().__init__(parent)
        self.rows = []
        self.states = []
        self.voice = "marin"

    def rowCount(self, parent=QModelIndex()):
        return 0 if parent.isValid() else len(self.rows)

    def columnCount(self, parent=QModelIndex()):
        return 0 if parent.isValid() else 4

    def headerData(self, section, orientation, role=Qt.ItemDataRole.DisplayRole):
        if role == Qt.ItemDataRole.DisplayRole and orientation == Qt.Orientation.Horizontal:
            return ("Audio", "Texto", "Voz", "Estado")[section]
        return None

    def data(self, index, role=Qt.ItemDataRole.DisplayRole):
        if not index.isValid():
            return None
        row = self.rows[index.row()]
        state, detail, transcript = self.states[index.row()]
        values = (row.audio_id, row.text, row.voice or self.voice, STATUS.get(state, state))
        if role == Qt.ItemDataRole.DisplayRole:
            return values[index.column()]
        if role == Qt.ItemDataRole.ToolTipRole:
            return detail or values[3] if index.column() == 3 else values[index.column()]
        if role == Qt.ItemDataRole.ForegroundRole and index.column() == 3:
            colors = {"cached": "#0b8064", "approved": "#0b8064", "generated": "#0b8064",
                      "review": "#a66906", "blocked": "#a66906", "error": "#b32945"}
            return QColor(colors[state]) if state in colors else None
        return None

    def reset_rows(self, rows, voice):
        self.beginResetModel()
        self.rows = list(rows)
        self.states = [("pending", "", "") for _ in self.rows]
        self.voice = voice
        self.endResetModel()

    def update_row(self, index, row):
        self.rows[index] = row
        self.update_state(index, "pending", "", "")

    def set_plan(self, items, voice):
        self.voice = voice
        self.states = [(state, detail, transcript) for _, state, detail, transcript in items]
        if self.rows:
            self.dataChanged.emit(self.index(0, 0), self.index(len(self.rows) - 1, 3))

    def update_state(self, index, state, detail="", transcript=""):
        self.states[index] = (state, detail, transcript)
        self.dataChanged.emit(self.index(index, 0), self.index(index, 3))


class CatalogFilter(QSortFilterProxyModel):
    def __init__(self, parent=None):
        super().__init__(parent)
        self.search = ""
        self.state = ""
        self.setDynamicSortFilter(True)
        self.setSortCaseSensitivity(Qt.CaseSensitivity.CaseInsensitive)

    def set_query(self, search, state):
        if hasattr(self, "beginFilterChange") and hasattr(self, "endFilterChange"):
            self.beginFilterChange()
            self.search, self.state = search.strip().casefold(), state
            self.endFilterChange(QSortFilterProxyModel.Direction.Rows)
        else:
            self.search, self.state = search.strip().casefold(), state
            self.invalidateFilter()

    def filterAcceptsRow(self, source_row, source_parent):
        model = self.sourceModel()
        row = model.rows[source_row]
        state = model.states[source_row][0]
        return (not self.state or state == self.state) and (
            not self.search or self.search in " ".join(
                (row.audio_id, row.text, row.voice or model.voice, row.instructions)).casefold())
