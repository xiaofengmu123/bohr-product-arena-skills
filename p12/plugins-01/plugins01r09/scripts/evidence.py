#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""Shared helpers for research-evidence-workspace.

Pure Python standard library only. All extraction is deterministic:
no randomness, fixed iteration order, no network access.
"""
import hashlib
import json
import os
import re
import sys
import unicodedata

DEFAULT_MAX_FILE_BYTES = 2 * 1024 * 1024

# Text-like extensions scanned under the input directory.
TEXT_EXTS = {
    ".md", ".txt", ".json", ".csv", ".tsv", ".xml", ".html", ".htm",
    ".tex", ".bib", ".yaml", ".yml", ".log",
}

# Numeric / unit / metric-hint patterns used only to surface "evidence
# candidates" for the model to confirm; they never produce a conclusion.
_NUM = r"[-+]?\d[\d,]*(?:[.][\d]+)?(?:[eE][-+]?\d+)?"
NUMBER_RE = re.compile(_NUM)

UNIT_RE = re.compile(
    r"\b(?:%|‰|percent|ppm|ppb|mg|µg|μg|ug|ng|pg|g|kg|mL|ml|uL|µL|μL|L|M|mM"
    r"|μM|uM|nM|pM|μmol|umol|mmol|mol|°C|℃|K|s|sec|min|h|hr|Hz|kHz|MHz|GHz"
    r"|nm|μm|um|mm|cm|m|Pa|kPa|MPa|GPa|J|kJ|eV|keV|MeV|V|mV|A|mA|W|dB|cfu"
    r"|rpm|×g|AU|OD|IU/mL|U/mL|Da|kDa|bp|kb|Mb)\b"
    r"|(?:毫克|微克|纳克|克|千克|毫升|微升|升|摩尔|毫摩尔|微摩尔|摄氏度|摄氏度"
    r"|小时|分钟|秒|毫米|厘米|纳米|微米)",
    re.IGNORECASE,
)

METRIC_HINT_RE = re.compile(
    r"(值|数值|浓度|含量|表达|活性|率|精度|准确率|召回率|精确率|F1|AUC|accuracy"
    r"|precision|recall|sensitivity|specificity|mean|median|std|±|p[\s_-]?value"
    r"|显著性|误差|偏差|对照|温度|时间|质量|体积|抑制|促进|上调|下调|倍数|fold)",
    re.IGNORECASE,
)

# "metric : value" style pairs; right side must contain a number to qualify.
KV_RE = re.compile(r"([^:：=\n]{1,60}?)\s*[:：=]\s*([^\n,，;；]{1,160})")


def utcnow():
    import datetime
    return datetime.datetime.now(datetime.timezone.utc).isoformat(timespec="seconds")


def read_text(path, max_bytes=DEFAULT_MAX_FILE_BYTES):
    """Tolerant text read.

    Returns dict: {path, text, encoding, issue}. ``text`` is None when the
    file was skipped (too large / unreadable); ``issue`` records why.
    """
    res = {"path": path, "text": None, "encoding": None, "issue": None}
    try:
        size = os.path.getsize(path)
    except OSError as exc:
        res["issue"] = "stat_failed: %s" % exc
        return res
    if size > max_bytes:
        res["issue"] = "file_too_large(%d bytes > %d)" % (size, max_bytes)
        return res
    try:
        raw = open(path, "rb").read()
    except OSError as exc:
        res["issue"] = "read_failed: %s" % exc
        return res
    for enc in ("utf-8-sig", "utf-8", "gb18030"):
        try:
            res["text"] = raw.decode(enc)
            res["encoding"] = enc
            return res
        except (UnicodeDecodeError, LookupError):
            continue
    res["text"] = raw.decode("utf-8", errors="replace")
    res["encoding"] = "utf-8"
    res["issue"] = "decoding_fallback(utf-8 replace)"
    return res


def load_json(path, max_bytes=DEFAULT_MAX_FILE_BYTES):
    """Tolerant JSON load. Returns (data_or_None, issue_or_None)."""
    res = read_text(path, max_bytes)
    if res["text"] is None:
        return None, res["issue"]
    try:
        data = json.loads(res["text"])
        return data, res["issue"]
    except (json.JSONDecodeError, ValueError, TypeError) as exc:
        return None, "json_error: %s" % exc


def norm_text(s):
    return unicodedata.normalize("NFKC", s or "")


def split_sentences(text):
    parts = re.split(r"(?<=[。；;!?！？])\s*|\n+", text or "")
    out = []
    for part in parts:
        part = part.strip()
        if part:
            out.append(part)
    return out


def iter_text_files(root):
    """Deterministically list text files under ``root`` (any depth)."""
    found = []
    if not os.path.isdir(root):
        return found
    for dirpath, dirnames, filenames in os.walk(root):
        dirnames[:] = sorted(dirnames)
        for fn in sorted(filenames):
            if os.path.splitext(fn)[1].lower() in TEXT_EXTS:
                found.append(os.path.join(dirpath, fn))
    return found


def rel_to(base, path):
    try:
        return os.path.relpath(path, base).replace(os.sep, "/")
    except ValueError:
        return path.replace(os.sep, "/")


def stable_id(text, n=12):
    return hashlib.sha1(text.encode("utf-8", "replace")).hexdigest()[:n]


def truncate(text, limit):
    text = text or ""
    if len(text) <= limit:
        return text
    return text[: max(0, limit - 3)] + "..."


def extract_candidates(text, locator, source_id):
    """Deterministic sentence-level evidence candidates.

    A candidate is emitted only when a sentence contains a number and at
    least one of: a recognised unit, a metric hint, or a "metric: value"
    pair. The sentence itself is quoted verbatim (truncated to 400 chars).
    """
    candidates = []
    seen = set()
    for si, sent in enumerate(split_sentences(text)):
        s = norm_text(sent)
        if not s or len(s) > 400:
            s = truncate(s, 400)
        nums = NUMBER_RE.findall(s)
        if not nums:
            continue
        has_unit = bool(UNIT_RE.search(s))
        has_hint = bool(METRIC_HINT_RE.search(s)) or bool(KV_RE.search(s))
        if not (has_unit or has_hint):
            continue
        key = (locator, si)
        if key in seen:
            continue
        seen.add(key)
        candidates.append({
            "id": "E%s_%s" % (source_id, stable_id("%s:%d" % (locator, si), 10)),
            "locator": locator,
            "sentence_index": si,
            "quote": s,
            "numbers": nums[:8],
            "units": UNIT_RE.findall(s)[:8],
        })
    return candidates


def extract_kv(text, locator, source_id):
    """Deterministic "metric: value" pairs whose value contains a number."""
    out = []
    for m in KV_RE.finditer(text or ""):
        left = norm_text(m.group(1)).strip()
        right = norm_text(m.group(2)).strip()
        left = re.sub(r"^[，。；;、,：:=\s]+|[，。；;、,：:=\s]+$", "", left)
        if not left or not right:
            continue
        if not NUMBER_RE.search(right):
            continue
        out.append({
            "id": "K%s_%s" % (source_id, stable_id("%s|%s|%d" % (locator, left, m.start()), 10)),
            "locator": locator,
            "metric": truncate(left, 120),
            "value": truncate(right, 200),
            "quote": truncate("%s: %s" % (left, right), 400),
            "numbers": NUMBER_RE.findall(right)[:8],
        })
    return out


def norm_metric(s):
    s = unicodedata.normalize("NFKC", s or "").lower()
    s = re.sub(r"[^0-9a-z\u4e00-\u9fff]+", "", s)
    return s


def norm_number_token(s):
    """Normalise a numeric token so '1,000' and '1000' compare equal."""
    s = (s or "").replace(",", "").lower()
    if not re.fullmatch(r"[-+]?\d+(?:[.]\d+)?(?:e[-+]?\d+)?", s):
        return s
    try:
        return "%.12g" % float(s)
    except ValueError:
        return s


def detect_conflicts(kv_items):
    """Group KV items by normalised metric name and flag value disagreement.

    This is a crude heuristic: the model must review every flagged group and
    confirm or dismiss the conflict; never trust the flag alone.
    """
    groups = {}
    for item in kv_items:
        key = norm_metric(item.get("metric"))
        groups.setdefault(key, []).append(item)

    conflicts = []
    for key, items in sorted(groups.items()):
        if len(items) < 2:
            continue
        value_sets = {}
        for it in items:
            toks = tuple(norm_number_token(n) for n in it.get("numbers", []))
            value_sets.setdefault(toks, []).append(it)
        if len(value_sets) > 1:
            conflicts.append({
                "metric": key,
                "metric_label": items[0].get("metric"),
                "variants": [
                    {"numbers": list(toks), "items": [i["id"] for i in its]}
                    for toks, its in sorted(
                        value_sets.items(), key=lambda kv: (kv[0], kv[1][0]["id"])
                    )
                ],
            })
    return conflicts
