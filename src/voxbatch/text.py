"""Segmentación y comparación conservadora de locuciones."""
import re
import unicodedata

from num2words import num2words

TOKEN_PATTERN = re.compile(r"\d+(?:[.,]\d+)*|[^\W\d_]+|[$€£%+−-]", re.UNICODE)
NUMBER_TERMS = set("cero uno un una dos tres cuatro cinco seis siete ocho nueve diez once doce trece catorce quince dieciséis diecisiete dieciocho diecinueve veinte treinta cuarenta cincuenta sesenta setenta ochenta noventa cien ciento cientos mil millón millones".split())
NUMBER_TERMS.update(num2words(n, lang="es") for n in range(21, 30))


def parse_pronunciations(lines):
    pairs = []
    for line in lines.splitlines():
        if not line.strip():
            continue
        term, sep, replacement = line.partition("=")
        if not sep or not term.strip() or not replacement.strip():
            raise ValueError("Usa una pronunciación por línea: término=pronunciación.")
        pairs.append((term.strip(), replacement.strip()))
    return tuple(pairs)


def pronounce(text, pronunciations):
    if not pronunciations:
        return text
    lookup = {key.casefold(): value for key, value in pronunciations}
    pattern = "|".join(re.escape(k) for k in sorted(lookup, key=len, reverse=True))
    return re.sub(r"(?<!\w)(?:" + pattern + r")(?!\w)",
                  lambda match: lookup.get(match.group().casefold(), match.group()), text, flags=re.IGNORECASE)


def split_text(text, limit):
    """Prefiere oraciones completas; corta por palabras si es necesario."""
    rest = text.strip()
    parts = []
    while len(rest) > limit:
        head = rest[:limit + 1]
        sentences = list(re.finditer(r"[.!?…;]\s+|\n+", head))
        spaces = list(re.finditer(r"\s+", head))
        breaks = sentences or spaces
        end = breaks[-1].start() + (1 if sentences and head[breaks[-1].start()] in ".!?…;" else 0) if breaks else limit
        if end <= 0:
            end = limit
        parts.append(rest[:end].strip())
        rest = rest[end:].strip()
    if rest:
        parts.append(rest)
    return parts


def _number_words(token):
    # Conserva decimales, agrupaciones ambiguas y ceros iniciales sin adivinar.
    if token.isdecimal() and len(token) <= 12 and (token == "0" or not token.startswith("0")):
        return num2words(int(token), lang="es").replace("-", " ").split()
    if re.fullmatch(r"\d+[.,]\d{1,2}", token):
        whole, fraction = re.split(r"[.,]", token)
        if len(whole) <= 12 and (whole == "0" or not whole.startswith("0")):
            return num2words(int(whole), lang="es").split() + ["decimal"] + [
                word for digit in fraction for word in num2words(int(digit), lang="es").split()
            ]
    return [token]


def normalize_transcript(text):
    text = unicodedata.normalize("NFKC", text).casefold()
    words = []
    for token in TOKEN_PATTERN.findall(text):
        if token[0].isdecimal():
            words.extend(_number_words(token))
        elif token in ("$", "€", "£"):
            words.append(token)
        elif token == "%":
            words.extend(("por", "ciento"))
        elif token in ("+", "−", "-"):
            words.append({"−": "menos", "-": "menos", "+": "más"}[token])
        else:
            words.append(token)
    # Solo se equiparan marcadores decimales explícitos entre números.
    for i, token in enumerate(words):
        if (token in ("punto", "coma") and 0 < i < len(words) - 1
                and words[i - 1] in NUMBER_TERMS and words[i + 1] in NUMBER_TERMS):
            words[i] = "decimal"
    return words


def transcript_matches(source, transcript):
    return bool(transcript and transcript.strip()) and normalize_transcript(source) == normalize_transcript(transcript)
