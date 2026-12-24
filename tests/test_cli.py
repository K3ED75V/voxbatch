import os
from pathlib import Path
import subprocess
import sys
import tempfile
from types import SimpleNamespace
import unittest
from unittest.mock import Mock, patch

from voxbatch import __version__
from voxbatch.audio import ffmpeg_path
from voxbatch.cli import main


class CLIEntryTests(unittest.TestCase):
    def test_default_opens_gui(self):
        gui = Mock(return_value=0)
        with patch.dict(sys.modules, {"voxbatch.gui": SimpleNamespace(main=gui)}):
            self.assertEqual(main([]), 0)
        gui.assert_called_once_with()

    def test_module_version(self):
        result = subprocess.run(
            [sys.executable, "-m", "voxbatch", "--version"],
            capture_output=True, text=True, check=True)
        self.assertEqual(result.stdout.strip(), f"VoxBatch {__version__}")

    def test_module_dry_run(self):
        root = Path(__file__).resolve().parents[1]
        with tempfile.TemporaryDirectory() as directory:
            output = Path(directory) / "audio"
            result = subprocess.run(
                [sys.executable, "-m", "voxbatch", str(root / "examples/catalogo.csv"),
                 "--output", str(output), "--dry-run"],
                capture_output=True, text=True, check=True,
                env={**os.environ, "OPENAI_API_KEY": ""})
            self.assertIn("5 registros", result.stdout)
            self.assertIn("Sin solicitudes a OpenAI.", result.stdout)
            self.assertFalse(output.exists())


class FFmpegPathTests(unittest.TestCase):
    def test_imageio_ffmpeg(self):
        module = SimpleNamespace(get_ffmpeg_exe=Mock(return_value="ffmpeg-imageio"))
        with patch.dict(sys.modules, {"imageio_ffmpeg": module}):
            self.assertEqual(ffmpeg_path(), "ffmpeg-imageio")

    def test_system_ffmpeg(self):
        module = SimpleNamespace(get_ffmpeg_exe=Mock(side_effect=RuntimeError))
        with patch.dict(sys.modules, {"imageio_ffmpeg": module}), \
                patch("voxbatch.audio.shutil.which", return_value="ffmpeg-system"):
            self.assertEqual(ffmpeg_path(), "ffmpeg-system")

    def test_missing_ffmpeg(self):
        with patch.dict(sys.modules, {"imageio_ffmpeg": None}), \
                patch("voxbatch.audio.shutil.which", return_value=None):
            with self.assertRaisesRegex(RuntimeError, "imageio-ffmpeg"):
                ffmpeg_path()
