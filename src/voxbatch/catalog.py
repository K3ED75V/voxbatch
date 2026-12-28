import csv
import re
import unicodedata
from zipfile import BadZipFile
from xml.etree.ElementTree import ParseError
from pathlib import Path

from .models import AudioRow, MAX_TEXT, VOICES

_RESERVED = {"CON", "PRN", "AUX", "NUL", "CONIN$", "CONOUT$",
             *(f"{p}{n}" for p in ("COM", "LPT") for n in "123456789¹²³")}


def sanitize_filename(value):
    filename = unicodedata.normalize("NFC", value.strip())
    filename = re.sub(r'[<>:"/\\|?*\x00-\x1f\x7f]', "_", filename).rstrip(". ")
    if (not filename or filename in (".", "..") or
            filename.split(".")[0].rstrip(" ").upper() in _RESERVED):
        raise ValueError(f"Identificador de audio no válido: {value!r}")
    if len(filename.encode("utf-8")) > 180:
        raise ValueError(f"Identificador demasiado largo: {value!r}")
    return filename


def _columns(headers):
    names = [str(v).strip().casefold() if v is not None else "" for v in headers]
    populated = [n for n in names if n]
    if len(set(populated)) != len(populated):
        raise ValueError("Hay columnas duplicadas en el catálogo.")
    if not {"audio_id", "texto"}.issubset(names):
        raise ValueError("El catálogo requiere las columnas Audio_ID y Texto.")
    return {name: i for i, name in enumerate(names) if name}


def _read_records(records):
    try:
        columns = _columns(next(records))
    except StopIteration:
        raise ValueError("El catálogo está vacío.") from None
    rows, seen, errors = [], {}, []

    for number, record in enumerate(records, 2):
        def get(name):
            i = columns.get(name, len(record))
            return str(record[i]).strip() if i < len(record) and record[i] is not None else ""

        audio_id, text = get("audio_id"), get("texto")
        voice, instructions = get("voz").lower(), get("instrucciones")
        if not any((audio_id, text, voice, instructions)):
            continue
        try:
            if not audio_id or not text:
                raise ValueError("Falta Audio_ID o Texto.")
            filename = sanitize_filename(audio_id)
            key = filename.casefold()
            if key in seen:
                raise ValueError(f"Nombre en conflicto con la fila {seen[key]}: {audio_id}")
            if voice and voice not in VOICES:
                raise ValueError(f"Voz no disponible: {voice}")
            if len(text) > MAX_TEXT:
                raise ValueError(f"Texto superior a {MAX_TEXT} caracteres; divídelo en registros.")
            if len(instructions) > 2000:
                raise ValueError("Las instrucciones superan 2000 caracteres.")
            seen[key] = number
            rows.append(AudioRow(audio_id, text, filename, voice, instructions))
        except ValueError as exc:
            errors.append(f"Fila {number}: {exc}")
    if errors:
        raise ValueError("\n".join(errors))
    if not rows:
        raise ValueError("No hay registros de audio.")
    return rows


def read_catalog(path: Path, sheet=None):
    path = Path(path).expanduser()
    if not path.is_file():
        raise ValueError(f"No existe el catálogo: {path}")
    if path.suffix.lower() == ".csv":
        if sheet:
            raise ValueError("La hoja solo se aplica a Excel.")
        with path.open(encoding="utf-8-sig", newline="") as stream:
            sample = stream.read(8192)
            stream.seek(0)
            try:
                dialect = csv.Sniffer().sniff(sample, delimiters=",;\t")
            except csv.Error:
                dialect = csv.excel
            return _read_records(iter(csv.reader(stream, dialect)))
    if path.suffix.lower() == ".xlsx":
        from openpyxl import load_workbook
        try:
            workbook = load_workbook(path, read_only=True, data_only=True)
        except (BadZipFile, KeyError, ParseError, OSError, ValueError) as exc:
            raise ValueError(f"No se pudo abrir el Excel: {path.name}. Comprueba que sea un XLSX válido.") from exc
        try:
            if sheet and sheet not in workbook.sheetnames:
                raise ValueError("Hoja no encontrada. Disponibles: " + ", ".join(workbook.sheetnames))
            worksheet = workbook[sheet] if sheet else workbook.worksheets[0]
            try:
                return _read_records(iter(worksheet.iter_rows(values_only=True)))
            except (BadZipFile, ParseError, KeyError) as exc:
                raise ValueError("El contenido del Excel está dañado.") from exc
        finally:
            workbook.close()
    raise ValueError("Selecciona un archivo XLSX o CSV.")
