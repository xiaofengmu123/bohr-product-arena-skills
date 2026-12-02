#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""Deterministic helpers for scientific tabular-data cleaning.

Standard library only. Pure functions of their inputs: no randomness, no
network, no pandas/numpy, no filesystem side effects. Designed for the
scenario: published aggregate table transcriptions carrying encoding/storage
faults, plus a data dictionary, per-metric unit/QC rules and an explicit
cleaning workorder. Conservative defaults: never impute, never drop rows
silently, never silently change units, never infer population statistics.
"""
import csv
import io
import json
import math
import re
from collections import OrderedDict

# --------------------------------------------------------------------------
# Encoding / text
# --------------------------------------------------------------------------
MOJIBAKE_HINTS = re.compile(
    r"[鏉鐢涓閫氳鍒颁负棰樺簲褰撳姞灞曠ず棰忛鏂囦欢鍙戣琛屽紡鐨勬暟鎹噣鍖栧鐞嗗墠鐨勪細]"
)
ENCODING_ORDER = ("utf-8-sig", "utf-8", "gb18030", "gbk", "big5", "latin-1")


def decode_bytes(data):
    """Return (text, encoding, degraded)."""
    if data.startswith(b"\xef\xbb\xbf"):
        return data.decode("utf-8-sig"), "utf-8-sig", False
    for enc in ("utf-8",):
        try:
            return data.decode(enc), enc, False
        except UnicodeDecodeError:
            pass
    for enc in ("gb18030", "gbk", "big5"):
        try:
            return data.decode(enc), enc, True
        except UnicodeDecodeError:
            pass
    return data.decode("latin-1", errors="replace"), "latin-1", True


def looks_like_mojibake(text):
    return bool(MOJIBAKE_HINTS.search(text))


def read_text_robust(path, max_bytes=2 * 1024 * 1024):
    """Read a text file tolerating BOM/bad encoding. Returns dict."""
    with open(path, "rb") as fh:
        data = fh.read(max_bytes + 1)
    truncated = len(data) > max_bytes
    data = data[:max_bytes]
    text, enc, degraded = decode_bytes(data)
    result = {
        "path": path,
        "encoding": enc,
        "degraded": degraded or truncated,
        "lossy": enc == "latin-1",
        "truncated": truncated,
        "size_bytes": len(data),
    }
    if looks_like_mojibake(text):
        # Attempt recovery: if text was read as latin-1/utf-8 but shows
        # GBK-style mojibake, try re-decoding through the byte layer.
        recovered = _try_recover_mojibake(text)
        if recovered is not None:
            text, enc = recovered, "recovered-gb18030"
            result["degraded"] = True
            result["lossy"] = False
            result["encoding"] = enc
    result["text"] = text
    return result


def _try_recover_mojibake(text):
    try:
        raw = text.encode("latin-1", errors="strict")
    except UnicodeEncodeError:
        raw = text.encode("utf-8", errors="ignore")
    for enc in ("gb18030", "utf-8"):
        try:
            candidate = raw.decode(enc)
            if candidate != text and not looks_like_mojibake(candidate):
                return candidate
        except (UnicodeDecodeError, UnicodeEncodeError):
            continue
    return None


def parse_json_robust(text, default=None):
    """JSON load that tolerates BOM/trailing garbage; never raises."""
    if default is None:
        default = {}
    if text is None:
        return default, "no text"
    t = text.lstrip("\ufeff \t\r\n")
    try:
        return json.loads(t), "ok"
    except json.JSONDecodeError:
        # Retry after truncating at first unmatched brace/trailing content.
        for cut in _json_cut_points(t):
            try:
                return json.loads(cut), "ok(trimmed)"
            except json.JSONDecodeError:
                continue
        return default, "invalid-json"


def _json_cut_points(t):
    points = []
    for opener, closer in (("{", "}"), ("[", "]")):
        depth = 0
        for i, ch in enumerate(t):
            if ch == opener:
                depth += 1
            elif ch == closer:
                depth -= 1
                if depth == 0:
                    points.append(i + 1)
                    break
    # Longest viable prefix candidates.
    return sorted(set(points), reverse=True)


# --------------------------------------------------------------------------
# Tabular parsing
# --------------------------------------------------------------------------
def sniff_delimiter(text):
    sample = text[:4096]
    try:
        dialect = csv.Sniffer().sniff(sample, delimiters=",\t;|")
        return dialect.delimiter
    except csv.Error:
        counts = {d: sample.count(d) for d in (",", "\t", ";", "|")}
        return max(counts, key=counts.get) if any(counts.values()) else ","


def parse_tabular(text, delimiter=None):
    """Parse CSV-like text. Returns (header, rows, delimiter)."""
    if not text or not text.strip():
        return None, [], None
    if delimiter is None:
        delimiter = sniff_delimiter(text)
    reader = csv.reader(io.StringIO(text), delimiter=delimiter)
    all_rows = [row for row in reader]
    all_rows = [row for row in all_rows if any((c or "").strip() for c in row)]
    if not all_rows:
        return None, [], delimiter
    header = all_rows[0]
    body = all_rows[1:]
    # Pad short rows to header length (ragged CSV).
    width = len(header)
    body = [row + [""] * (width - len(row)) if len(row) < width else row for row in body]
    return header, body, delimiter


# --------------------------------------------------------------------------
# Missing-value classification
# --------------------------------------------------------------------------
MISSING_SENTINELS = {
    "", "na", "n/a", "n.a.", "null", "none", "nan", "-", "--", "—", ".", "..",
    "-999", "-9999", "999", "9999", "99999", "-999.0", "-9999.0",
    "missing", "blank", "void", "缺失", "缺", "无", "未填", "未填写", "录入缺失",
    "数据缺失", "空", "n.d.", "nd", "#n/a", "#ref!", "#value!", "#null!",
}
NOT_DETECTED_TOKENS = {
    "未检出", "未检测", "未检", "not detected", "nd (not detected)", "<lod",
    "低于检出限(未检出)", "n.d.(未检出)", "bdl", "below detection",
}
BELOW_LOD_TOKENS = {
    "低于检出限", "小于检出限", "低于检测限", "低于定量限", "<loq", "<lod",
    "below loq", "below lod", "below limit", "trace", "痕量",
}
ZERO_TOKENS = {"0", "0.0", "0.00", "0.000", "0e0", "0.0e0", "0.0e+0", "-0", "-0.0"}

# Explicit `<`-prefixed censored values are left-censored, not missing and not zero.
_CENSOR_PREFIX = re.compile(r"^\s*([<>≤≥~])\s*(\d[\d.,eE+\-]*)\s*$")


def classify_cell(raw):
    """Classify a raw cell value without changing it.

    Returns dict: kind in {missing, not_detected, below_lod, zero, value,
    text, censored}, value (numeric or None), note.
    """
    if raw is None:
        return {"kind": "missing", "value": None, "note": "empty"}
    s = str(raw).strip()
    low = s.lower()
    if low in MISSING_SENTINELS or s == "":
        return {"kind": "missing", "value": None, "note": "empty" if s == "" else "sentinel:" + low}
    if low in NOT_DETECTED_TOKENS:
        return {"kind": "not_detected", "value": None, "note": "not_detected"}
    if low in BELOW_LOD_TOKENS:
        return {"kind": "below_lod", "value": None, "note": "below_lod"}
    if low in ZERO_TOKENS:
        return {"kind": "zero", "value": 0.0, "note": "true_zero"}
    m = _CENSOR_PREFIX.match(s)
    if m:
        return {"kind": "censored", "value": parse_float(m.group(2)), "note": "censored:" + m.group(1)}
    num = parse_float(s)
    if num is not None:
        return {"kind": "value", "value": num, "note": "numeric"}
    return {"kind": "text", "value": None, "note": "non_numeric"}


def parse_float(s):
    """Parse a number tolerating thousand separators, spaces, units-prefix signs."""
    if s is None:
        return None
    t = str(s).strip()
    t = t.replace(",", "").replace("，", "").replace(" ", "").replace("\u00a0", "")
    # strip a trailing unit token like mg/L only when it directly follows digits.
    t = re.sub(r"(?i)(?<=[0-9])(mg/l|ug/ml|μg/ml|µg/ml|ng/ml|g/l|mg/dl|ppm|ppb|mmol/l|mol/l|%|％)$", "", t)
    t = re.sub(r"^[<>≤≥~≈]", "", t)
    t = re.sub(r"±.*$", "", t)
    if t == "":
        return None
    try:
        return float(t)
    except (ValueError, TypeError):
        return None


# --------------------------------------------------------------------------
# Duplicate detection
# --------------------------------------------------------------------------
def normalize_key(value):
    return re.sub(r"\s+", "", str(value)).lower()


def row_key(row, indices=None):
    if indices is None:
        cells = row
    else:
        cells = [row[i] if 0 <= i < len(row) else "" for i in indices]
    return tuple(normalize_key(c) for c in cells)


def find_duplicates(rows, key_indices=None):
    """Group rows by normalized key; report duplicate groups (size>=2)."""
    groups = OrderedDict()
    for idx, row in enumerate(rows):
        key = row_key(row, key_indices)
        groups.setdefault(key, []).append(idx)
    duplicates = []
    for key, idxs in groups.items():
        if len(idxs) >= 2:
            duplicates.append({"key": list(key), "row_indices": idxs, "count": len(idxs)})
    return duplicates


def find_near_duplicates(rows, key_indices=None):
    """Near-duplicates: keys equal after case/space/dash/unit normalization."""
    normalized = {}
    for idx, row in enumerate(rows):
        base = row_key(row, key_indices)
        soft = tuple(
            k.replace("-", "").replace("_", "").replace("/", "")
            .replace("mg/l", "").replace("ug/ml", "").replace("μg/ml", "")
            for k in base
        )
        normalized.setdefault(soft, []).append((idx, base))
    groups = []
    for soft, members in normalized.items():
        if len(members) >= 2 and len(set(m for _, m in members)) >= 2:
            groups.append({"soft_key": list(soft), "members": members})
    return groups


# --------------------------------------------------------------------------
# Unit conversion
# --------------------------------------------------------------------------
# factor to base g/L for common aqueous concentration units.
_FACTOR_TO_G_PER_L = {
    "g/l": 1.0, "g/l ": 1.0, "gl": 1.0,
    "mg/l": 1e-3, "mg/l ": 1e-3, "mgl": 1e-3,
    "ug/ml": 1e-3, "μg/ml": 1e-3, "µg/ml": 1e-3, "mcg/ml": 1e-3,
    "ug/l": 1e-6, "μg/l": 1e-6, "µg/l": 1e-6,
    "ng/ml": 1e-6, "ng/l": 1e-9,
    "mg/dl": 1e-2, "mg/100ml": 1e-2, "mg/100 ml": 1e-2,
    "ppm": 1e-3, "ppb": 1e-6,
    "mol/l": None, "mmol/l": None,  # molar units need molar mass; flagged, not auto-converted
}


def canonical_unit(unit):
    if unit is None:
        return None
    return str(unit).strip().lower().replace(" ", "").replace("μ", "µ")


def convert_value(value, from_unit, to_unit):
    """Convert a concentration value. Returns dict {value, factor, ok, note}.

    Molar units are intentionally not auto-converted (need molar mass);
    unknown units return ok=False so callers flag, never guess.
    """
    fu, tu = canonical_unit(from_unit), canonical_unit(to_unit)
    if fu is None or tu is None:
        return {"value": value, "factor": None, "ok": False, "note": "missing unit"}
    if fu == tu:
        return {"value": value, "factor": 1.0, "ok": True, "note": "same unit"}
    fb = _FACTOR_TO_G_PER_L.get(fu)
    tb = _FACTOR_TO_G_PER_L.get(tu)
    if fb is None or tb is None or fb == 0:
        return {"value": value, "factor": None, "ok": False, "note": "unit not in factor table (molar?)"}
    factor = fb / tb
    return {"value": value * factor, "factor": factor, "ok": True, "note": f"{fu}->{tu}"}


# --------------------------------------------------------------------------
# Per-field profile (evidence for the quality report)
# --------------------------------------------------------------------------
def profile_field(header, values):
    classes = OrderedDict()
    numeric_values = []
    text_values = []
    for v in values:
        c = classify_cell(v)
        classes[c["kind"]] = classes.get(c["kind"], 0) + 1
        # value and true measured zero are exact numbers; censored
        # (below_lod, not_detected, censored) values are not exact.
        if c["kind"] in ("value", "zero") and c["value"] is not None:
            numeric_values.append(c["value"])
        elif c["kind"] == "text":
            text_values.append(v)
    profile = {
        "column": header,
        "n": len(values),
        "class_counts": classes,
        "n_numeric": len(numeric_values),
        "min": min(numeric_values) if numeric_values else None,
        "max": max(numeric_values) if numeric_values else None,
        "mean": (sum(numeric_values) / len(numeric_values)) if numeric_values else None,
        "n_distinct_text": len(set(text_values)),
        "note": "min/max/mean are descriptive stats of exact observed values only; "
                "never imputed and not population inference",
    }
    return profile, numeric_values


def build_profiles(header, rows):
    columns = [list(col) for col in zip(*rows)] if rows else [[] for _ in header]
    if len(columns) < len(header):
        columns.extend([[] for _ in range(len(header) - len(columns))])
    profiles = []
    for i, name in enumerate(header):
        values = columns[i] if i < len(columns) else []
        profile, _ = profile_field(name, values)
        profiles.append(profile)
    return profiles


def stable_json(obj):
    return json.dumps(obj, ensure_ascii=False, sort_keys=True, indent=2, default=str)
