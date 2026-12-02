#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""Deterministic helpers for the literature-data-cleaning Skill.

Standard library only. Every helper is conservative: when a value, unit or
identity cannot be resolved safely it is reported as ``unknown`` /
``pending_human`` rather than guessed. Importing this module has no side
effects.

The data tables in this module (field aliases, unit table, synonym tables) are
defaults. They can be extended per case by supplying a ``cleaning_config.json``
in the input directory (see references/field-and-unit-tables.md).
"""

from __future__ import annotations

import csv
import hashlib
import io
import json
import os
import re
import unicodedata

VERSION = "1.0.0"
MAX_FILE_BYTES = 2 * 1024 * 1024  # per-text-file cap; larger files are skipped

# ---------------------------------------------------------------------------
# Text / JSON / table IO (all tolerant, never raise into the caller)
# ---------------------------------------------------------------------------

ENCODINGS = ("utf-8-sig", "utf-8", "gb18030", "latin-1")

MISSING_TOKENS = {
    "", "-", "--", "—", "–", "n/a", "na", "n.d.", "nd.", "n/r", "nr",
    "not reported", "not given", "not provided", "null", "none", "...",
    "nan", "missing", "无", "未报告", "缺失", "not available",
}
BELOW_LIMIT_TOKENS = {
    "nd", "not detected", "lod", "loq", "<lod", "<loq", "below lod",
    "below loq", "below detection", "below limit", "l.d.", "低于检出限",
}


def normalize_text(s):
    """NFKC + micro-sign folding; never fails."""
    if s is None:
        return ""
    s = str(s)
    try:
        s = unicodedata.normalize("NFKC", s)
    except Exception:
        pass
    s = s.replace("\u00b5", "u").replace("\u03bc", "u")  # µ / μ -> u
    return s


def canonical_key(s):
    """Lowercase, strip, collapse whitespace: a stable comparison key."""
    s = normalize_text(s)
    s = s.lower()
    s = re.sub(r"\s+", " ", s).strip()
    return s


def short_hash(*parts):
    """Deterministic 16-hex digest over canonical parts."""
    h = hashlib.sha256()
    for p in parts:
        h.update(canonical_key(str(p)).encode("utf-8"))
        h.update(b"\x00")
    return h.hexdigest()[:16]


def read_text(path, max_bytes=MAX_FILE_BYTES):
    """Return dict(text, encoding, error, skipped). Never raises."""
    try:
        size = os.path.getsize(path)
    except OSError as e:
        return {"text": None, "encoding": None, "error": str(e), "skipped": True}
    if size > max_bytes:
        return {"text": None, "encoding": None,
                "error": "file larger than %d bytes" % max_bytes, "skipped": True}
    try:
        with open(path, "rb") as f:
            raw = f.read()
    except OSError as e:
        return {"text": None, "encoding": None, "error": str(e), "skipped": True}
    last = ""
    for enc in ENCODINGS:
        try:
            text = raw.decode(enc)
            return {"text": text, "encoding": enc, "error": None, "skipped": False}
        except (UnicodeDecodeError, LookupError) as e:
            last = "%s: %s" % (enc, e)
    try:
        text = raw.decode("latin-1")
        return {"text": text, "encoding": "latin-1",
                "error": "fallback after %s" % last, "skipped": False}
    except Exception as e:  # pragma: no cover - defensive
        return {"text": None, "encoding": None, "error": str(e), "skipped": True}


def read_json(path, max_bytes=MAX_FILE_BYTES):
    res = read_text(path, max_bytes)
    if res["text"] is None:
        return None, res["error"]
    try:
        return json.loads(res["text"]), None
    except ValueError as e:
        return None, "invalid JSON: %s" % e


def write_json(obj, path):
    """Write JSON atomically (temp + replace). Return error string or None."""
    tmp = path + ".tmp"
    try:
        parent = os.path.dirname(os.path.abspath(path))
        os.makedirs(parent, exist_ok=True)
        with open(tmp, "w", encoding="utf-8") as f:
            json.dump(obj, f, ensure_ascii=False, indent=2)
        os.replace(tmp, path)
        return None
    except OSError as e:
        try:
            if os.path.exists(tmp):
                os.remove(tmp)
        except OSError:
            pass
        return str(e)


def write_text(text, path):
    tmp = path + ".tmp"
    try:
        parent = os.path.dirname(os.path.abspath(path))
        os.makedirs(parent, exist_ok=True)
        with open(tmp, "w", encoding="utf-8") as f:
            f.write(text)
        os.replace(tmp, path)
        return None
    except OSError as e:
        try:
            if os.path.exists(tmp):
                os.remove(tmp)
        except OSError:
            pass
        return str(e)


def _guess_delimiter(sample):
    first = None
    for ln in sample.splitlines():
        if ln.strip():
            first = ln
            break
    if not first:
        return None
    counts = {d: first.count(d) for d in (",", "\t", ";", "|")}
    best = max(counts, key=counts.get)
    return best if counts[best] > 0 else None


def read_table(path, max_bytes=MAX_FILE_BYTES):
    """Read a CSV/TSV into (headers, rows, meta). Conservative, returns errors."""
    meta = {"path": path, "delimiter": None, "encoding": None,
            "n_rows": 0, "error": None}
    res = read_text(path, max_bytes)
    if res["text"] is None:
        meta["error"] = res["error"]
        return None, None, meta
    meta["encoding"] = res["encoding"]
    text = res["text"]
    sample = text[:8192]
    delim = None
    try:
        dialect = csv.Sniffer().sniff(sample, delimiters=",\t;|")
        delim = dialect.delimiter
    except csv.Error:
        delim = _guess_delimiter(sample)
    if delim is None:
        meta["error"] = "could not detect delimiter"
        return None, None, meta
    meta["delimiter"] = delim
    try:
        reader = csv.reader(io.StringIO(text), delimiter=delim)
        rows = [r for r in reader if any(c.strip() for c in r)]
    except csv.Error as e:
        meta["error"] = "csv parse error: %s" % e
        return None, None, meta
    if not rows:
        meta["error"] = "empty table (no non-empty rows)"
        return None, None, meta
    raw_headers = [normalize_text(h).strip() or ("col_%d" % i)
                   for i, h in enumerate(rows[0])]
    headers = []
    seen = {}
    for h in raw_headers:
        if h in seen:
            seen[h] += 1
            headers.append("%s_%d" % (h, seen[h]))
        else:
            seen[h] = 0
            headers.append(h)
    data = []
    for i, row in enumerate(rows[1:], start=1):
        rec = {}
        for j, h in enumerate(headers):
            rec[h] = row[j] if j < len(row) else ""
        data.append(rec)
    meta["n_rows"] = len(data)
    return headers, data, meta


def read_json_records(path, max_bytes=MAX_FILE_BYTES):
    obj, err = read_json(path, max_bytes)
    if err or obj is None:
        return None, err
    if isinstance(obj, list):
        return obj, None
    if isinstance(obj, dict):
        for k in ("data", "records", "rows", "entries", "items"):
            if isinstance(obj.get(k), list):
                return obj[k], None
        return [obj], None
    return None, "JSON is not a list or dict of records"


# ---------------------------------------------------------------------------
# Output contract discovery
# ---------------------------------------------------------------------------

CONTRACT_KEYS = {
    "output_contract", "outputcontract", "output_contracts",
    "output_schema", "outputschema", "expected_output", "expectedoutput",
    "result_schema", "resultschema", "result_fields",
}

# Fallback contract used when case.json / task.md provide no explicit
# output_contract. It mirrors the six aspects the task requires to be reported
# (field mapping, unit conversion, synonym normalization, duplicates,
# anomalies, change log) plus the always-required sources / uncertainty.
DEFAULT_CONTRACT_FIELDS = [
    "cleaned_table",
    "field_mapping",
    "unit_conversions",
    "synonym_normalization",
    "duplicates",
    "anomalies",
    "change_log",
    "sources",
    "uncertainty",
]


def extract_output_contract(case_obj, task_text=None):
    """Find an output_contract in case.json / task.md. Returns dict or None."""
    found = None

    def walk(node):
        nonlocal found
        if found is not None or not isinstance(node, (dict, list)):
            return
        if isinstance(node, dict):
            for k, v in node.items():
                if canonical_key(str(k)) in CONTRACT_KEYS and isinstance(v, (dict, list)):
                    found = v
                    return
            for v in node.values():
                walk(v)
        else:
            for v in node:
                walk(v)

    if isinstance(case_obj, (dict, list)):
        walk(case_obj)

    if found is None and task_text:
        m = re.search(
            r"output[_-]?contract\s*[:=]\s*(\{.*?\})\s*\n(?:\n|\Z)",
            task_text, flags=re.I | re.S)
        if m:
            try:
                found = json.loads(m.group(1))
            except ValueError:
                found = None
    return found


# ---------------------------------------------------------------------------
# Field mapping (canonical schema + aliases)
# ---------------------------------------------------------------------------

CANONICAL_FIELDS = [
    "row_id", "source", "locator", "entity", "metric",
    "value", "unit", "context", "method", "tool", "notes",
]

FIELD_ALIASES = {
    "row_id": ["row_id", "rowid", "id", "row", "line", "line_no", "lineno",
               "record_id", "recordid", "uid", "行号", "编号", "序号", "记录号"],
    "source": ["source", "paper", "ref", "reference", "doc", "source_doc",
               "source_id", "citation", "literature", "pmid", "doi",
               "文献", "来源", "出处", "文章"],
    "locator": ["locator", "location", "page", "pages", "para", "paragraph",
                "table", "figure", "fig", "field", "position", "section",
                "页码", "段落", "位置", "定位", "图表", "字段"],
    "entity": ["entity", "substance", "material", "compound", "drug",
               "analyte", "analyte_name", "gene", "protein", "species",
               "cell_line", "cellline", "organism", "物质", "材料", "化合物",
               "对象", "样本", "物种"],
    "metric": ["metric", "variable", "parameter", "measure", "indicator",
               "property", "attribute", "field_name", "quantity", "指标",
               "变量", "参数", "测量", "属性"],
    "value": ["value", "val", "result", "number", "numeric", "reading",
              "measurement", "数值", "值", "结果", "测量值"],
    "unit": ["unit", "units", "单位"],
    "context": ["context", "condition", "conditions", "group", "treatment",
                "dose", "setting", "arm", "experiment", "group_id",
                "条件", "组别", "处理", "剂量", "实验", "语境"],
    "method": ["method", "technique", "assay", "instrument", "protocol",
               "方法", "技术", "检测", "仪器"],
    "tool": ["tool", "extractor", "extraction_tool", "tool_version",
             "version", "extractor_version", "工具", "版本", "抽取工具"],
    "notes": ["notes", "note", "comment", "remark", "备注", "说明", "注释"],
}


def _norm_header(h):
    return re.sub(r"[^a-z0-9\u4e00-\u9fff]", "", canonical_key(h))


def map_headers(headers):
    """Map table headers to canonical fields. Returns (mapping, unmapped)."""
    normalized = {_norm_header(h): h for h in headers}
    mapping = {}
    used = set()
    for field, aliases in FIELD_ALIASES.items():
        for alias in aliases:
            key = _norm_header(alias)
            if key in normalized and key not in used:
                mapping[field] = normalized[key]
                used.add(key)
                break
    unmapped = [h for h in headers if _norm_header(h) not in used]
    return mapping, unmapped


# ---------------------------------------------------------------------------
# Synonym tables (conservative defaults; extend via config)
# ---------------------------------------------------------------------------

METRIC_SYNONYMS = {
    "half-life": ["half life", "half-life", "half_life", "t1/2", "t 1/2", "t1_2"],
    "molecular weight": ["molecular weight", "molecular mass", "molecular_weight", "molar mass"],
    "ic50": ["ic50", "ic_50", "ic 50", "half maximal inhibitory concentration"],
    "ec50": ["ec50", "ec_50", "ec 50"],
    "cell viability": ["cell viability", "cell_viability", "viability"],
    "absorbance": ["absorbance", "optical density", "od"],
    "temperature": ["temperature", "temp"],
    "time": ["time", "duration", "incubation time"],
    "concentration": ["concentration", "conc", "concentration level"],
    "clearance": ["clearance"],
    "solubility": ["solubility"],
    "purity": ["purity"],
    "yield": ["yield"],
    "recovery": ["recovery"],
    "melting point": ["melting point", "melting_point"],
    "retention time": ["retention time", "retention_time", "rt"],
}

ENTITY_SYNONYMS = {}


def _invert_synonyms(table):
    out = {}
    for canon, aliases in table.items():
        for a in aliases:
            out[canonical_key(a)] = canon
        out[canonical_key(canon)] = canon
    return out


def apply_synonym(raw, table):
    """Normalize a name using a synonym table. Returns (canonical, changed)."""
    if not raw:
        return "", False
    key = canonical_key(raw)
    inv = _invert_synonyms(table)
    if key in inv:
        return inv[key], inv[key] != canonical_key(raw)
    return canonical_key(raw), canonical_key(raw) != raw


# ---------------------------------------------------------------------------
# Unit system (case-sensitive; SI factor + symbol)
# ---------------------------------------------------------------------------

UNIT_TABLE = {
    # length -> m
    "m": ("length", 1.0, "m", ""),
    "cm": ("length", 1e-2, "m", ""),
    "mm": ("length", 1e-3, "m", ""),
    "um": ("length", 1e-6, "m", ""),
    "nm": ("length", 1e-9, "m", ""),
    "pm": ("length", 1e-12, "m", ""),
    "km": ("length", 1e3, "m", ""),
    "angstrom": ("length", 1e-10, "m", ""),
    "in": ("length", 0.0254, "m", ""),
    "inch": ("length", 0.0254, "m", ""),
    "ft": ("length", 0.3048, "m", ""),
    # mass -> kg
    "kg": ("mass", 1.0, "kg", ""),
    "g": ("mass", 1e-3, "kg", ""),
    "mg": ("mass", 1e-6, "kg", ""),
    "ug": ("mass", 1e-9, "kg", ""),
    "ng": ("mass", 1e-12, "kg", ""),
    "pg": ("mass", 1e-15, "kg", ""),
    "da": ("mass", 1.66053906892e-27, "kg", "dalton"),
    "kda": ("mass", 1.66053906892e-24, "kg", "kilodalton"),
    # volume -> m^3
    "l": ("volume", 1e-3, "m^3", ""),
    "ml": ("volume", 1e-6, "m^3", ""),
    "ul": ("volume", 1e-9, "m^3", ""),
    "nl": ("volume", 1e-12, "m^3", ""),
    "dl": ("volume", 1e-4, "m^3", ""),
    "cm3": ("volume", 1e-6, "m^3", ""),
    "mm3": ("volume", 1e-9, "m^3", ""),
    # time -> s
    "s": ("time", 1.0, "s", ""),
    "sec": ("time", 1.0, "s", ""),
    "min": ("time", 60.0, "s", ""),
    "h": ("time", 3600.0, "s", ""),
    "hr": ("time", 3600.0, "s", ""),
    "hour": ("time", 3600.0, "s", ""),
    "day": ("time", 86400.0, "s", ""),
    "d": ("time", 86400.0, "s", ""),
    "ms": ("time", 1e-3, "s", ""),
    "us": ("time", 1e-6, "s", ""),
    "ns": ("time", 1e-9, "s", ""),
    "wk": ("time", 604800.0, "s", ""),
    "week": ("time", 604800.0, "s", ""),
    "yr": ("time", 31557600.0, "s", "Julian year"),
    "year": ("time", 31557600.0, "s", "Julian year"),
    # amount -> mol
    "mol": ("amount", 1.0, "mol", ""),
    "mmol": ("amount", 1e-3, "mol", ""),
    "umol": ("amount", 1e-6, "mol", ""),
    "nmol": ("amount", 1e-9, "mol", ""),
    "pmol": ("amount", 1e-12, "mol", ""),
    # concentration -> mol/m^3 (or kg/m^3 for mass-based)
    "M": ("concentration", 1000.0, "mol/m^3", "molar"),
    "mM": ("concentration", 1.0, "mol/m^3", "millimolar"),
    "uM": ("concentration", 1e-3, "mol/m^3", "micromolar"),
    "nM": ("concentration", 1e-6, "mol/m^3", "nanomolar"),
    "pM": ("concentration", 1e-9, "mol/m^3", "picomolar"),
    "mol/l": ("concentration", 1000.0, "mol/m^3", ""),
    "mmol/l": ("concentration", 1.0, "mol/m^3", ""),
    "g/l": ("concentration", 1.0, "kg/m^3", ""),
    "mg/ml": ("concentration", 1.0, "kg/m^3", ""),
    "mg/l": ("concentration", 1e-3, "kg/m^3", ""),
    "mg/dl": ("concentration", 1e-2, "kg/m^3", ""),
    "ug/ml": ("concentration", 1e-3, "kg/m^3", ""),
    "ng/ml": ("concentration", 1e-6, "kg/m^3", ""),
    "ug/l": ("concentration", 1e-6, "kg/m^3", ""),
    "ng/l": ("concentration", 1e-9, "kg/m^3", ""),
    "mg/kg": ("mass_ratio", 1e-6, "kg/kg", ""),
    "ug/kg": ("mass_ratio", 1e-9, "kg/kg", ""),
    "%": ("ratio", 0.01, "1", "percent; needs_context"),
    "percent": ("ratio", 0.01, "1", "percent; needs_context"),
    "ppm": ("ratio", 1e-6, "1", "parts per million; needs_context"),
    "ppb": ("ratio", 1e-9, "1", "parts per billion; needs_context"),
    # pressure -> Pa
    "Pa": ("pressure", 1.0, "Pa", ""),
    "kPa": ("pressure", 1e3, "Pa", ""),
    "MPa": ("pressure", 1e6, "Pa", ""),
    "hPa": ("pressure", 1e2, "Pa", ""),
    "mmHg": ("pressure", 133.322387415, "Pa", ""),
    "Torr": ("pressure", 133.322387415, "Pa", ""),
    "atm": ("pressure", 101325.0, "Pa", ""),
    "bar": ("pressure", 1e5, "Pa", ""),
    "mbar": ("pressure", 1e2, "Pa", ""),
    "psi": ("pressure", 6894.757293168, "Pa", ""),
    # energy -> J
    "J": ("energy", 1.0, "J", ""),
    "kJ": ("energy", 1e3, "J", ""),
    "MJ": ("energy", 1e6, "J", ""),
    "cal": ("energy", 4.184, "J", ""),
    "kcal": ("energy", 4184.0, "J", ""),
    "eV": ("energy", 1.602176634e-19, "J", ""),
    "keV": ("energy", 1.602176634e-16, "J", ""),
    "MeV": ("energy", 1.602176634e-13, "J", ""),
    # power -> W
    "W": ("power", 1.0, "W", ""),
    "mW": ("power", 1e-3, "W", ""),
    "kW": ("power", 1e3, "W", ""),
    "uW": ("power", 1e-6, "W", ""),
    # frequency -> Hz
    "Hz": ("frequency", 1.0, "Hz", ""),
    "kHz": ("frequency", 1e3, "Hz", ""),
    "MHz": ("frequency", 1e6, "Hz", ""),
    "GHz": ("frequency", 1e9, "Hz", ""),
    # temperature -> K
    "K": ("temperature", 1.0, "K", ""),
    "degC": ("temperature", None, "K", "Celsius; offset"),
    "degF": ("temperature", None, "K", "Fahrenheit; offset"),
    # electric
    "V": ("potential", 1.0, "V", ""),
    "mV": ("potential", 1e-3, "V", ""),
    "uV": ("potential", 1e-6, "V", ""),
    "kV": ("potential", 1e3, "V", ""),
    "A": ("current", 1.0, "A", ""),
    "mA": ("current", 1e-3, "A", ""),
    "uA": ("current", 1e-6, "A", ""),
    "nA": ("current", 1e-9, "A", ""),
    "pA": ("current", 1e-12, "A", ""),
    # activity (biological; not an SI base unit, keep as-is)
    "U": ("activity", 1.0, "U", "enzyme/biological unit; needs_context"),
    "mU": ("activity", 1e-3, "U", ""),
    "kU": ("activity", 1e3, "U", ""),
    "IU": ("activity", 1.0, "IU", "international unit; needs_context"),
    "mIU": ("activity", 1e-3, "IU", ""),
}


# Lowercase unit tokens whose case genuinely changes meaning and therefore must
# NOT be resolved case-insensitively: m (metre) vs M (molar), mm vs mM, um vs
# uM, nm vs nM, pm vs pM, and pa (pascal) vs pA (picoampere).
CASE_INSENSITIVE_EXCLUDE = {"m", "mm", "um", "nm", "pm", "pa"}


def _token_lookup(tok, table):
    """Exact, then conservative case-insensitive lookup of a unit token."""
    if tok in table:
        return tok, table[tok]
    low = tok.lower()
    if low in CASE_INSENSITIVE_EXCLUDE:
        return None, None
    for k, v in table.items():
        if k.lower() == low:
            return k, v
    return None, None


def _split_coeff(tok):
    """Split a leading numeric coefficient from a unit token, e.g. '100ml'."""
    m = re.match(r"^(\d+(?:\.\d+)?)(.*)$", tok)
    if m:
        try:
            return float(m.group(1)), m.group(2)
        except ValueError:
            pass
    return 1.0, tok


def _fnum(x):
    """Render a float compactly for a formula string (no float noise)."""
    if x is None:
        return "?"
    if x == int(x) and abs(x) < 1e15:
        return str(int(x))
    return "%.12g" % x


def _unit_formula(u, factor, sym):
    if factor is None:
        if u == "degC":
            return "x + 273.15"
        if u == "degF":
            return "(x - 32) * 5/9 + 273.15"
        return None
    return "* %s" % _fnum(factor)


def _needs_context(note):
    return bool(note) and ("context" in note.lower() or "ambiguous" in note.lower())


def resolve_unit_with_table(unit_str, table):
    """Resolve a (possibly compound) unit using a given table.

    Result keys: unit, factor, si_unit, category, formula, note,
    needs_context, error. Returns None for empty input; never raises.
    """
    if not unit_str:
        return None
    u = normalize_text(unit_str)
    u = re.sub(r"°\s*c", "degC", u, flags=re.I)
    u = re.sub(r"°\s*f", "degF", u, flags=re.I)
    u = u.replace(" per ", "/").replace(" ", "")
    if not u:
        return None
    tok, entry = _token_lookup(u, table)
    if entry:
        cat, factor, sym, note = entry
        return {"unit": tok, "factor": factor, "si_unit": sym, "category": cat,
                "formula": _unit_formula(tok, factor, sym),
                "note": note, "needs_context": _needs_context(note), "error": None}
    parts = u.split("/")
    if len(parts) == 2 and all(parts):
        num, den = parts
        if "*" in num or "*" in den or "." in num or "." in den:
            return {"unit": u, "factor": None, "si_unit": None, "category": None,
                    "formula": None, "note": "product unit not auto-converted",
                    "needs_context": True,
                    "error": "product units are not auto-converted"}
        cnum, num_unit = _split_coeff(num)
        cden, den_unit = _split_coeff(den)
        nk, rn = _token_lookup(num_unit, table)
        dk, rd = _token_lookup(den_unit, table)
        if rn and rd and rn[1] is not None and rd[1] is not None:
            cat = "%s_per_%s" % (rn[0], rd[0])
            factor = (cnum * rn[1]) / (cden * rd[1])
            sym = "%s/%s" % (rn[2], rd[2])
            note = "; ".join(x for x in (rn[3], rd[3]) if x)
            return {"unit": "%s/%s" % (nk, dk), "factor": factor, "si_unit": sym,
                    "category": cat,
                    "formula": "* (%s / %s)" % (_fnum(cnum * rn[1]), _fnum(cden * rd[1])),
                    "note": note, "needs_context": _needs_context(note),
                    "error": None}
        return {"unit": u, "factor": None, "si_unit": None, "category": None,
                "formula": None, "note": "unresolved compound unit",
                "needs_context": True, "error": "unresolved compound unit '%s'" % u}
    return {"unit": u, "factor": None, "si_unit": None, "category": None,
            "formula": None, "note": "unknown unit",
            "needs_context": True, "error": "unknown unit '%s'" % u}


def resolve_unit(unit_str):
    """Resolve a unit using the built-in UNIT_TABLE."""
    return resolve_unit_with_table(unit_str, UNIT_TABLE)


# ---------------------------------------------------------------------------
# Value / quantity parsing
# ---------------------------------------------------------------------------

NUM_PAT = r"[+-]?(?:\d+(?:\.\d*)?|\.\d+)(?:[eE][+-]?\d+)?"
NUMBER_RE = re.compile(NUM_PAT)


def _to_float(s):
    try:
        return float(s)
    except (TypeError, ValueError):
        return None


def _count_decimals(numstr):
    m = numstr.lower().split("e")[0]
    if "." in m:
        return len(m.split(".")[1])
    return 0


def parse_value_cell(raw):
    """Classify a raw value cell. Returns a dict; never raises."""
    if raw is None:
        return {"kind": "missing"}
    s = normalize_text(str(raw)).strip()
    low = canonical_key(s)
    if low in MISSING_TOKENS:
        return {"kind": "missing"}
    if low in BELOW_LIMIT_TOKENS:
        return {"kind": "below_limit", "tail": s}
    m = re.match(r"^([<>≤≥≈~])\s*(.+)$", s)
    if m:
        op, rest = m.group(1), m.group(2)
        nums = NUMBER_RE.findall(rest)
        if nums and _to_float(nums[0]) is not None:
            tail = rest.replace(nums[-1], "", 1).strip()
            return {"kind": "inequality", "operator": op, "numbers": nums,
                    "tail": tail}
    if "±" in s:
        left, _, right = s.partition("±")
        lnums = NUMBER_RE.findall(left)
        rnums = NUMBER_RE.findall(right)
        if lnums and rnums:
            return {"kind": "uncertainty", "numbers": lnums,
                    "uncertainty": rnums[0],
                    "tail": right.replace(rnums[0], "", 1).strip()}
    m = re.match(
        r"^\s*(" + NUM_PAT + r")\s*(?:-|\u2013|\u2014|~|to|\.\.)\s*(" + NUM_PAT + r")\s*(.*)$",
        s, re.I)
    if m and _to_float(m.group(1)) is not None and _to_float(m.group(2)) is not None:
        return {"kind": "range", "numbers": [m.group(1), m.group(2)],
                "tail": m.group(3).strip()}
    m = re.match(r"^\s*(" + NUM_PAT + r")\s*(.*)$", s)
    if m and _to_float(m.group(1)) is not None:
        return {"kind": "single", "number": m.group(1),
                "tail": m.group(2).strip()}
    return {"kind": "text", "tail": s}


def convert_numbers(numbers, resolution):
    """Apply a resolved unit to float numbers. Returns (si_values, formula)."""
    if not numbers or resolution is None or resolution.get("error"):
        return None, None
    if resolution.get("factor") is None:
        u = resolution.get("unit")
        if u == "degC":
            return [x + 273.15 for x in numbers], "x + 273.15"
        if u == "degF":
            return [(x - 32.0) * 5.0 / 9.0 + 273.15 for x in numbers], \
                "(x - 32) * 5/9 + 273.15"
        return None, None
    f = resolution["factor"]
    return [x * f for x in numbers], resolution.get("formula")


def clean_quantity(value_cell, unit_cell):
    """Full quantity parse + SI conversion. Deterministic, never raises.

    Returns a dict with: kind, raw_value, raw_unit, numbers, unit_resolution,
    si_values, si_unit, formula, decimals, confidence, needs_human, error.
    """
    parsed = parse_value_cell(value_cell)
    unit_hint = unit_cell or ""
    if not str(unit_hint).strip() and parsed.get("tail"):
        unit_hint = parsed["tail"]

    resolution = resolve_unit(unit_hint) if str(unit_hint).strip() else None
    error = None
    if resolution is not None and resolution.get("error"):
        error = resolution["error"]

    numbers = None
    if parsed["kind"] in ("single", "inequality", "uncertainty", "range"):
        raw_nums = parsed.get("numbers") or [parsed.get("number")]
        floats = []
        for n in raw_nums:
            f = _to_float(n)
            if f is None:
                floats = None
                break
            floats.append(f)
        numbers = floats

    si_values, formula = None, None
    if numbers and resolution is not None:
        si_values, formula = convert_numbers(numbers, resolution)

    decimals = None
    if parsed["kind"] == "single":
        decimals = _count_decimals(parsed.get("number", ""))
    elif parsed["kind"] in ("range", "uncertainty", "inequality") and parsed.get("numbers"):
        decimals = max(_count_decimals(n) for n in parsed["numbers"])

    needs_human = bool(error) or (resolution is not None and resolution.get("needs_context")) \
        or parsed["kind"] in ("text", "below_limit") \
        or (resolution is None and str(unit_hint).strip())

    confidence = "exact"
    if error:
        confidence = "unknown"
    elif needs_human:
        confidence = "ambiguous"
    elif resolution is None:
        confidence = "unitless"

    return {
        "kind": parsed["kind"],
        "operator": parsed.get("operator"),
        "raw_value": normalize_text(str(value_cell)) if value_cell is not None else "",
        "raw_unit": normalize_text(str(unit_cell)) if unit_cell is not None else "",
        "numbers": numbers,
        "unit_resolution": resolution,
        "si_values": si_values,
        "si_unit": resolution.get("si_unit") if resolution else None,
        "formula": formula,
        "decimals": decimals,
        "confidence": confidence,
        "needs_human": needs_human,
        "error": error,
    }


def format_si(values, decimals=None):
    """Render SI values as strings without losing significant digits.

    Original precision is preserved in the unchanged ``raw_value`` field, so the
    converted value uses a significant-digit (``%.12g``) representation that
    keeps information but avoids float noise.
    """
    if not values:
        return None
    out = []
    for v in values:
        out.append("%.12g" % v)
    return out


# ---------------------------------------------------------------------------
# Deterministic signatures for duplicate / conflict detection
# ---------------------------------------------------------------------------

def value_sig(q):
    """Stable signature of a parsed quantity's numeric value."""
    vals = q.get("si_values") if q.get("si_values") is not None else q.get("numbers")
    if vals is not None:
        joined = ";".join("%.12g" % x for x in vals)
        return "num:%s:%s:%s" % (joined, q.get("kind"), q.get("si_unit") or "")
    if q.get("kind") == "below_limit":
        return "below_limit"
    if q.get("kind") == "missing":
        return "missing"
    return "text:%s" % canonical_key(str(q.get("raw_value")))


def unit_sig(q):
    """Stable signature of a parsed quantity's resolved unit dimension.

    The conversion factor is intentionally excluded: after value_sig() has
    converted the number, two quantities are equivalent when their SI value,
    SI unit and kind match, regardless of the original unit spelling
    (e.g. 5 mM and 0.005 M are the same measurement).
    """
    res = q.get("unit_resolution")
    if res and res.get("si_unit"):
        if res.get("unit") in ("degC", "degF"):
            return res["unit"]
        return res["si_unit"]
    return "raw:%s" % canonical_key(str(q.get("raw_unit"))).replace(" ", "")


def quantity_sig(q):
    return "%s|%s" % (value_sig(q), unit_sig(q))


def build_merge_key(source, locator, entity, metric, quantity_signature, context, method):
    """Key for exact-duplicate detection (identical normalized entry)."""
    return short_hash(source, locator, entity, metric, quantity_signature,
                      context, method)


def build_conflict_key(source, entity, metric, context, method):
    """Key for same-context detection (shared substance/metric/condition)."""
    return short_hash(source, entity, metric, context, method)
