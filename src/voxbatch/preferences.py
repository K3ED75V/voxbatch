import os
from pathlib import Path


def application_preferences():
    from PySide6.QtCore import QSettings
    directory = os.getenv("VOXBATCH_HOME", "").strip()
    if directory:
        location = Path(directory).expanduser().resolve()
        location.mkdir(parents=True, exist_ok=True)
        return QSettings(str(location / "settings.ini"), QSettings.Format.IniFormat)
    return QSettings("VoxBatch", "VoxBatch")
