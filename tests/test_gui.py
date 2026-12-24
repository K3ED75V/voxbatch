import os
from pathlib import Path
import tempfile
import time
import unittest
from unittest.mock import patch

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
try:
    from PySide6.QtCore import QSettings
    from PySide6.QtWidgets import QApplication
    from voxbatch.gui import MainWindow
except ImportError:
    QApplication = None

from voxbatch import __version__
from voxbatch.models import Usage
from voxbatch.provider import Speech


@unittest.skipIf(QApplication is None, "PySide6 no instalado")
class DesktopTests(unittest.TestCase):
    def test_import_and_batch(self):
        class MockProvider:
            def __init__(self, key):
                pass

            async def synthesize(self, row, settings):
                return Speech(bytes(4800), row.text, Usage(input_text=2, output_audio=2, known=True))

        app = QApplication.instance() or QApplication([])
        with tempfile.TemporaryDirectory() as directory:
            QSettings.setDefaultFormat(QSettings.Format.IniFormat)
            QSettings.setPath(QSettings.Format.IniFormat, QSettings.Scope.UserScope, directory)
            window = MainWindow()
            try:
                root = Path(__file__).resolve().parents[1]
                window.catalog.setText(str(root / "examples" / "catalogo.csv"))
                window.set_sheets()
                window.output.setText(str(Path(directory) / "audio"))
                window.fmt.setCurrentText("WAV")
                window.load_catalog()
                window.show()
                app.processEvents()
                self.assertIn(__version__, window.windowTitle())
                self.assertEqual(window.table.rowCount(), 5)
                self.assertTrue(window.generate.isEnabled())
                with patch("voxbatch.gui.OpenAIRealtime", MockProvider):
                    window.start_worker(window.rows, window.settings(), preview=False)
                    deadline = time.monotonic() + 10
                    while window.worker is not None and time.monotonic() < deadline:
                        app.processEvents()
                        time.sleep(.01)
                    self.assertIsNone(window.worker)
                    self.assertEqual(window.progress.value(), 5)
                    self.assertEqual(len(list((Path(directory) / "audio").glob("*.wav"))), 5)
                    self.assertTrue(window.report_path.is_file())
                    self.assertEqual(window.table.item(0, 3).text(), "Generado")
            finally:
                if window.worker:
                    window.worker.cancel.set()
                    window.worker.wait(5000)
                    app.processEvents()
                window.close()
                app.processEvents()
