# -*- coding: utf-8 -*-
"""evidence extractor: deterministic, standard-library-only.

This module turns research material text into verifiable facts. Every fact keeps
a verbatim quote and a locator so a reviewer can go back to the original source.
It never invents values, DOIs or URLs: it only extracts what literally appears.
"""
import json
import re
from pathlib import Path

MAX_FILE_BYTES = 2 * 1024 * 1024
MAX_FACTS_PER_FILE = 400
MAX_FACTS_TOTAL = 2000
MAX_QUOTE_LEN = 320

ENCODINGS = ("utf-8-sig", "utf-8", "gb18030", "latin-1")

MATERIAL_EXTS = {
    ".md", ".markdown", ".txt", ".csv", ".tsv", ".json", ".html", ".htm",
    ".tex", ".bib", ".rst", ".xml",
}
SKIP_NAMES = {"case.json", "task.md"}

# value + unit, ordered longest unit first so "mmol" wins over "m".
UNIT_PATTERN = re.compile(
    r"(?P<value>-?(?:\d{1,3}(?:,\d{3})+|\d+)(?:\.\d+)?(?:[eE][+-]?\d+)?)"
    r"\s*(?P<unit>"
    # compound / derived units first so "mg/L" wins over "mg"
    r"mAh/g|Wh/kg|kWh/kg|mg/L|μg/L|µg/L|ng/L|g/L|mg/mL|μg/mL|µg/mL|ng/mL|mg/g|μg/g|µg/g|"
    r"mmol/L|μmol/L|µmol/L|nmol/L|mol/L|μmol/g|µmol/g|mmol/g|"
    r"J/mol|kJ/mol|kcal/mol|eV/atom|"
    r"m/min|m/s|cm/s|km/h|m/h|°C/min|℃/min|K/min|L/min|mL/min|"
    r"W/m²|W·m⁻²|W/m2|"
    r"wt%|vol%|at%|mol%|ppm|ppb|ppt|%|‰|mAh|kWh|Wh|Ah|μg|µg|ng|mg|kg|g|"
    r"μL|µL|uL|mL|L|"
    r"μmol|nmol|mmol|mol|"
    r"μM|nM|pM|mM|M|"
    r"MPa|GPa|kPa|Pa|"
    r"keV|MeV|eV|kJ|J|"
    r"kHz|MHz|GHz|Hz|"
    r"kW|MW|W|kN|N|"
    r"kDa|Da|kb|Mb|bp|"
    r"r·min|rpm|rad|deg|"
    r"cm|mm|μm|µm|nm|m|"
    r"℃|°C|K|"
    r"ms|min|h|hr|d|s|"
    r"×|x"
    r")(?![A-Za-z0-9])"
)
PERCENT_PATTERN = re.compile(
    r"(?P<value>-?(?:\d{1,3}(?:,\d{3})+|\d+)(?:\.\d+)?(?:[eE][+-]?\d+)?)\s*%"
)
YEAR_PATTERN = re.compile(r"(?<=[\s(（,，])(?:19|20)\d{2}(?=[\s)）,，.;;。]|$)")
DOI_PATTERN = re.compile(r"\b10\.\d{4,9}/[-._;()/:A-Za-z0-9]+")
URL_PATTERN = re.compile(r"https?://[^\s<>\"')\]]+")
CITE_PATTERN = re.compile(r"\[(?:\d{1,3}(?:\s*[,，-]\s*\d{1,3})*)\]")

HEADING_PATTERN = re.compile(r"^(#{1,6})\s+(.+)$", re.MULTILINE)


def safe_read_text(path):
    """Return (text, error) for a text file; tolerate BOM / bad encoding."""
    p = Path(path)
    try:
        data = p.read_bytes()
    except OSError as exc:
        return None, "unreadable: %s" % exc
    if len(data) > MAX_FILE_BYTES:
        return None, "size_exceeded(%dB)" % len(data)
    last = None
    for enc in ENCODINGS:
        try:
            return data.decode(enc), None
        except (UnicodeDecodeError, LookupError) as exc:  # noqa: PERF203
            last = exc
    try:
        return data.decode("utf-8", errors="replace"), "decode_fallback"
    except Exception as exc:  # pragma: no cover - defensive
        return None, "unreadable: %s (%s)" % (last, exc)


def load_json(path):
    """Return (obj, error) for a JSON file."""
    text, err = safe_read_text(path)
    if text is None:
        return None, err
    try:
        return json.loads(text), None
    except json.JSONDecodeError as exc:
        return None, "bad_json: %s" % exc


def split_paragraphs(text):
    parts = re.split(r"\r?\n\s*\r?\n", text)
    return [seg.strip() for seg in parts if seg.strip()]


_SENT_SPLIT = re.compile(r"(?<=[。！？；!?;])\s*|(?<=\.)(?=\s+)|(?<=\n)")


def _sentences(paragraph):
    return [s.strip() for s in _SENT_SPLIT.split(paragraph) if s.strip()]


def _sentence_at(paragraph, start):
    """Return the sentence in paragraph that covers byte offset start.

    The decimal point (87.5) must not be treated as a sentence boundary, so a
    bare "." only splits when followed by whitespace.
    """
    pos = 0
    for s in _sentences(paragraph):
        idx = paragraph.find(s, pos)
        if idx == -1:
            continue
        pos = idx + len(s)
        if idx <= start < pos:
            return s
    lo = max(0, start - 60)
    hi = min(len(paragraph), start + MAX_QUOTE_LEN)
    return paragraph[lo:hi]


def _clean_quote(text):
    text = re.sub(r"\s+", " ", text).strip()
    return text[:MAX_QUOTE_LEN]


def extract_facts(text, source, limit=MAX_FACTS_PER_FILE):
    """Extract verifiable facts (value/unit, DOI, URL, citation, year)."""
    facts = []
    seen = set()
    paragraphs = split_paragraphs(text)

    def add(kind, value, unit, quote, locator):
        key = (kind, value, unit, quote)
        if key in seen:
            return
        seen.add(key)
        facts.append({
            "kind": kind,
            "value": value,
            "unit": unit,
            "quote": _clean_quote(quote),
            "locator": locator,
        })

    for pi, para in enumerate(paragraphs, 1):
        loc = "%s#p%d" % (source, pi)
        if len(facts) >= limit:
            break
        # value + unit
        for m in UNIT_PATTERN.finditer(para):
            value = m.group("value").replace(",", "")
            unit = m.group("unit")
            quote = _sentence_at(para, m.start())
            add("numeric", value, unit, quote, loc)
        # percent (already covered by UNIT_PATTERN '%', keep for robustness)
        for m in PERCENT_PATTERN.finditer(para):
            value = m.group("value").replace(",", "")
            quote = _sentence_at(para, m.start())
            add("percent", value, "%", quote, loc)
        # DOI
        for m in DOI_PATTERN.finditer(para):
            quote = _sentence_at(para, m.start())
            add("doi", None, None, quote, loc)
        # URL
        for m in URL_PATTERN.finditer(para):
            quote = _sentence_at(para, m.start())
            add("url", None, None, quote, loc)
        # citation bracket
        for m in CITE_PATTERN.finditer(para):
            quote = _sentence_at(para, m.start())
            add("citation", None, None, quote, loc)
        # year
        for m in YEAR_PATTERN.finditer(para):
            quote = _sentence_at(para, m.start())
            add("year", m.group(0), None, quote, loc)

    facts.sort(key=lambda f: (
        0 if f["kind"] in ("numeric", "percent") else 1,
        0 if f["unit"] else 1,
        f["quote"],
    ))
    return facts


def iter_text_fields(case_data):
    """Yield (label, text) strings from a parsed case JSON, best-effort."""
    if not isinstance(case_data, dict):
        return
    text_keys = ("content", "text", "abstract", "description", "materials",
                 "notes", "data", "transcript")
    for key in text_keys:
        val = case_data.get(key)
        if isinstance(val, str) and val.strip():
            yield "case.json[%s]" % key, val
        elif isinstance(val, list):
            for i, item in enumerate(val):
                if isinstance(item, str) and item.strip():
                    yield "case.json[%s][%d]" % (key, i), item
                elif isinstance(item, dict):
                    yield from _dict_strings(item, "case.json[%s][%d]" % (key, i))
    if "output_contract" not in case_data:
        return


def _dict_strings(obj, prefix):
    for k, v in obj.items():
        if isinstance(v, str) and v.strip():
            yield "%s.%s" % (prefix, k), v
        elif isinstance(v, dict):
            yield from _dict_strings(v, "%s.%s" % (prefix, k))
        elif isinstance(v, list):
            for i, item in enumerate(v):
                if isinstance(item, str) and item.strip():
                    yield "%s.%s[%d]" % (prefix, k, i), item


def discover_materials(input_dir):
    """Return (paths, warnings). Ignores case.json/task.md at the root."""
    root = Path(input_dir)
    if not root.is_dir():
        return [], ["input_dir_missing: %s" % input_dir]
    found = []
    warnings = []
    for p in sorted(root.rglob("*")):
        if not p.is_file():
            continue
        if p.name.lower() in SKIP_NAMES and p.parent == root:
            continue
        if p.name.startswith(".") or p.name.startswith("~"):
            continue
        if p.suffix.lower() in MATERIAL_EXTS or p.name.lower() in (
            "readme", "readme.md", "notes", "notes.md", "materials",
        ):
            found.append(p)
    if not found:
        warnings.append("no_material_files_found")
    return found, warnings


def relative_posix(path, base):
    """Return path relative to base using forward slashes."""
    try:
        rel = Path(path).resolve().relative_to(Path(base).resolve())
    except (ValueError, OSError):
        rel = Path(path).name
    return rel.as_posix()
