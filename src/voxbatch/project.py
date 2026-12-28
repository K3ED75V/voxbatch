from dataclasses import asdict
import json
from pathlib import Path
import tempfile
import os

from .models import Settings


def _project_path(path, root):
    path = path.resolve()
    try:
        return path.relative_to(root).as_posix()
    except ValueError:
        return str(path)


def save_project(path, catalog, sheet, settings, *, edits=None):
    path = Path(path).resolve()
    values = asdict(settings)
    values["output"] = _project_path(settings.output, path.parent)
    values["overwrite"] = False
    data = {"version": 2, "catalog": _project_path(Path(catalog), path.parent),
            "sheet": sheet or None, "settings": values, "edits": edits or {}}
    fd, temporary = tempfile.mkstemp(prefix=".voxbatch-project-", suffix=".json", dir=path.parent)
    try:
        with os.fdopen(fd, "w", encoding="utf-8") as stream:
            json.dump(data, stream, ensure_ascii=False, indent=2)
        Path(temporary).replace(path)
    finally:
        Path(temporary).unlink(missing_ok=True)


def load_project(path, *, include_edits=False):
    path = Path(path).resolve()
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
        if data["version"] not in (1, 2):
            raise ValueError("Versión de proyecto incompatible.")
        catalog = (path.parent / data["catalog"]).resolve()
        sheet = data.get("sheet")
        values = dict(data["settings"])
        values["output"] = (path.parent / values["output"]).resolve()
        values["overwrite"] = False
        settings = Settings(**values)
        edits = data.get("edits", {})
        if not isinstance(edits, dict) or any(
                not isinstance(key, str) or not isinstance(item, dict) or
                set(item) - {"text", "voice", "instructions"} or
                any(not isinstance(v, str) for v in item.values()) for key, item in edits.items()):
            raise ValueError("Ediciones del proyecto no válidas.")
        return (catalog, sheet, settings, edits) if include_edits else (catalog, sheet, settings)
    except (KeyError, TypeError, AttributeError, json.JSONDecodeError) as exc:
        raise ValueError("El archivo no es un proyecto de VoxBatch válido.") from exc
