"""Scenario B: figure-panel to source-image linkage verification.

Standard library only. Parse records that associate manuscript figure
panels with a source image (and optionally a crop region), then produce
a per-panel verification table for the collaborator.

Public API:
    detect(records) -> bool
    parse_records_file(path) -> (records, meta)
    verify(records, metas, input_dir) -> dict
"""

import csv
import io
import json
import os
import re

_PANEL_KEYS = ("panel", "figure", "fig", "panel_id", "figure_id", "图", "配图", "小图")
_SOURCE_KEYS = ("source", "source_image", "original", "image", "source_path", "原图", "原始图像")
_CROP_KEYS = ("crop", "crop_region", "region", "bbox", "roi", "裁剪", "裁剪区域", "区域")
_NOTE_KEYS = ("note", "notes", "comment", "comments", "说明", "备注", "批注")


def _as_text(value):
    if value is None:
        return ""
    if isinstance(value, (dict, list)):
        return json.dumps(value, ensure_ascii=False)
    return str(value).strip()


def _pick(row, keys, default=""):
    lowered = {str(k).strip().lower(): k for k in row.keys()}
    for key in keys:
        if key in lowered and _as_text(row.get(lowered[key])):
            return _as_text(row.get(lowered[key]))
    return default


def _rows_from_json(data):
    if isinstance(data, list):
        return [r for r in data if isinstance(r, dict)]
    if isinstance(data, dict):
        for key in ("records", "items", "entries", "figures", "panels", "links", "rows", "data"):
            if key in data and isinstance(data[key], list):
                return [r for r in data[key] if isinstance(r, dict)]
    return []


def _rows_from_csv(text):
    sample = text[:4096]
    try:
        dialect = csv.Sniffer().sniff(sample, delimiters=",;\t")
    except csv.Error:
        dialect = csv.excel
    return [r for r in csv.DictReader(io.StringIO(text), dialect=dialect)
            if any(_as_text(v) for v in r.values())]


def _rows_from_markdown(text):
    lines = [ln.strip() for ln in text.splitlines() if ln.strip().startswith("|")]
    if not lines:
        return []
    header = [c.strip() for c in lines[0].strip("|").split("|")]
    rows = []
    for ln in lines[1:]:
        if re.fullmatch(r"[\s|:\-]+", ln):
            continue
        cells = [c.strip() for c in ln.strip("|").split("|")]
        cells = (cells + [""] * len(header))[: len(header)]
        rows.append(dict(zip(header, cells)))
    return rows


def parse_records_file(path):
    meta = {"path": path, "role": "figure_link", "records": 0, "error": None}
    try:
        if os.path.getsize(path) > 2 * 1024 * 1024:
            meta["error"] = "oversize (skipped)"
            return [], meta
        with open(path, "r", encoding="utf-8-sig") as fh:
            text = fh.read()
    except UnicodeDecodeError:
        try:
            with open(path, "r", encoding="utf-8", errors="replace") as fh:
                text = fh.read()
            meta["error"] = "bad encoding, read with replacement"
        except OSError as exc:
            meta["error"] = "unreadable: %s" % exc
            return [], meta
    except OSError as exc:
        meta["error"] = "unreadable: %s" % exc
        return [], meta

    ext = os.path.splitext(path)[1].lower()
    try:
        if ext == ".json":
            rows = _rows_from_json(json.loads(text))
        elif ext in (".csv", ".tsv", ".txt"):
            rows = _rows_from_csv(text)
        elif ext == ".md":
            rows = _rows_from_markdown(text) or _rows_from_csv(text)
        else:
            rows = _rows_from_csv(text) or _rows_from_markdown(text)
    except (json.JSONDecodeError, csv.Error) as exc:
        meta["error"] = "parse error: %s" % exc
        return [], meta

    records = []
    for idx, row in enumerate(rows, start=1):
        panel = _pick(row, _PANEL_KEYS, "")
        source = _pick(row, _SOURCE_KEYS, "")
        if not panel and not source:
            continue
        records.append({
            "panel": panel or "panel-%d" % idx,
            "source": source,
            "crop": _pick(row, _CROP_KEYS, ""),
            "note": _pick(row, _NOTE_KEYS, ""),
            "source_file": os.path.basename(path),
            "locator": "%s#row-%d" % (os.path.basename(path), idx),
        })
    meta["records"] = len(records)
    return records, meta


def detect(records):
    return bool(records)


def verify(records, metas, input_dir):
    """Check each panel link: source present, crop present, source file exists."""
    checked = []
    missing_source = 0
    missing_crop = 0
    missing_file = 0
    for rec in records:
        status = "verified"
        problems = []
        if not rec["source"]:
            status = "missing_source"
            missing_source += 1
            problems.append("未标注原图")
        if not rec["crop"]:
            problems.append("未标注裁剪区域")
            if status == "verified":
                status = "missing_crop"
            missing_crop += 1
        if rec["source"] and input_dir:
            candidate = os.path.join(input_dir, rec["source"])
            candidate2 = os.path.join(input_dir, "materials", rec["source"])
            if not (os.path.isfile(candidate) or os.path.isfile(candidate2)):
                if status == "verified":
                    status = "missing_file"
                missing_file += 1
                problems.append("原图文件未在输入目录找到")
        checked.append({
            "panel": rec["panel"],
            "source": rec["source"] or None,
            "crop": rec["crop"] or None,
            "note": rec["note"] or None,
            "status": status,
            "problems": problems,
            "locator": rec["locator"],
        })
    counts = {
        "total_panels": len(records),
        "verified": sum(1 for c in checked if c["status"] == "verified"),
        "missing_source": missing_source,
        "missing_crop": missing_crop,
        "missing_file": missing_file,
    }
    return {"checked": checked, "counts": counts, "metas": metas}
