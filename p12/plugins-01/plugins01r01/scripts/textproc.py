#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""健壮 IO 与确定性事实/证据抽取（仅标准库）。"""
from __future__ import annotations

import json
import os
import re
import shutil
import subprocess

MAX_FILE_BYTES = 2 * 1024 * 1024  # 单文件 2MB 上限

TEXT_EXTS = {".md", ".txt", ".csv", ".tsv", ".json", ".jsonl", ".rst", ".log"}
PDF_EXTS = {".pdf"}

_NUM = r"-?\d[\d,]*(?:\.\d+)?"
_UNITS = (
    r"%|‰|kg|mg|µg|μg|ng|pg|g|mol|mmol|µmol|μmol|nmol|pmol|L|mL|µL|μL|uL|"
    r"m|cm|mm|µm|μm|nm|pm|km|s|ms|min|h|hr|d|Hz|kHz|MHz|GHz|W|kW|mW|J|kJ|"
    r"eV|keV|MeV|GeV|K|℃|°C|°F|Pa|kPa|MPa|GPa|bar|atm|Torr|M|mM|µM|μM|nM|pM|"
    r"g/L|mg/mL|mol/L|rpm|×g|AU|IU|U/mL|CFU|OD|pH|bp|kb|Mb|aa|nt|Da|kDa|MDa|"
    r"Gy|Sv|Bq|Ci|V|A|Ω|F|T|°|times|fold"
)
# 尾部用负向前瞻而非 \b：% / ° 等非词符单位后紧跟标点时也能命中，
# 同时避免把 "12 m" 误配到 "12 meters"。
FACT_RE = re.compile(rf"({_NUM}\s*(?:{_UNITS}))(?![A-Za-z0-9])", re.IGNORECASE)


def read_text(path: str) -> tuple[str | None, str | None]:
    """返回 (文本, 错误)；超限跳过、坏编码降级，不抛异常。"""
    try:
        size = os.path.getsize(path)
    except OSError as e:
        return None, f"stat 失败: {e}"
    if size == 0:
        return "", None
    if size > MAX_FILE_BYTES:
        return None, f"超过 {MAX_FILE_BYTES} 字节上限，跳过"
    try:
        with open(path, "rb") as f:
            raw = f.read()
    except OSError as e:
        return None, f"读取失败: {e}"
    for enc in ("utf-8-sig", "utf-8", "gb18030", "big5", "latin-1"):
        try:
            return raw.decode(enc), None
        except (UnicodeDecodeError, LookupError):
            continue
    return raw.decode("utf-8", errors="replace"), "编码无法识别，坏字符已替换"


def read_json_tolerant(path: str) -> tuple[object | None, list[str]]:
    """容忍 BOM；坏 JSON 返回 None 与错误列表，不抛异常。"""
    text, err = read_text(path)
    errors: list[str] = []
    if err is not None and text is None:
        return None, [err]
    if text is None:
        text = ""
    text = text.lstrip("\ufeff").strip()
    if not text:
        return None, ["空文件"]
    try:
        return json.loads(text), errors
    except json.JSONDecodeError as e:
        return None, [f"{path}: JSON 解析失败: {e}"]


def pdf_to_text(path: str) -> tuple[str | None, str | None]:
    """优先用系统 pdftotext 转文本；不可用则降级，绝不假装已解析。"""
    if shutil.which("pdftotext") is None:
        return None, "pdftotext 不可用，PDF 未解析"
    try:
        out = subprocess.run(
            ["pdftotext", "-layout", path, "-"],
            capture_output=True,
            timeout=60,
        )
    except (OSError, subprocess.TimeoutExpired) as e:
        return None, f"pdftotext 执行失败: {e}"
    if out.returncode != 0:
        detail = out.stderr.decode("utf-8", errors="replace")[:200]
        return None, f"pdftotext 退出码 {out.returncode}: {detail}"
    return out.stdout.decode("utf-8", errors="replace"), None


def discover_inputs(input_dir: str) -> dict:
    """扫描输入目录，不假设固定文件名/键名。"""
    case_path = None
    task_path = None
    materials: list[str] = []
    other: list[str] = []
    if not os.path.isdir(input_dir):
        return {"case": None, "task": None, "materials": [], "other": [], "missing_dir": True}
    for root, _dirs, files in os.walk(input_dir):
        for fn in sorted(files):
            full = os.path.join(root, fn)
            base = fn.lower()
            ext = os.path.splitext(fn)[1].lower()
            if base == "case.json":
                case_path = full
            elif base == "task.md":
                task_path = full
            elif ext in PDF_EXTS:
                materials.append(full)
            elif ext in TEXT_EXTS:
                materials.append(full)
            else:
                other.append(full)
    return {
        "case": case_path,
        "task": task_path,
        "materials": materials,
        "other": other,
        "missing_dir": False,
    }


def relpath_to(reference: str, target: str) -> str:
    try:
        return os.path.relpath(target, reference).replace(os.sep, "/")
    except ValueError:
        return target.replace(os.sep, "/")


def extract_facts(text: str, source: str, relpath: str, max_facts: int = 500) -> list[dict]:
    """从文本中确定性抽取含数值+单位的行，生成证据条目（可回原文定位）。"""
    facts: list[dict] = []
    for i, line in enumerate(text.splitlines(), 1):
        line_s = line.strip()
        if not line_s:
            continue
        matches = FACT_RE.findall(line_s)
        if not matches:
            continue
        facts.append(
            {
                "source": source,
                "locator": f"{relpath}#L{i}",
                "quote": line_s[:500],
                "matched_values": [m.strip() for m in matches[:20]],
                "kind": "numeric_claim",
            }
        )
        if len(facts) >= max_facts:
            break
    return facts
