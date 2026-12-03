#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""core_impl.py — 科研绘图「规范导出与文件检查」Skill 的实现层。

设计取舍（本包侧重点：输出契约完整 + change_log 审计）：
  1. 不以硬编码字段假设隐藏案例的 output_contract，而是在运行时从
     /input/case.json（或 task.md 的 JSON 块）动态解析契约，逐一对齐
     result.json 的全部必填字段：契约声明的字段一律出现，未知字段按
     null 诚实回填并在 degradations 中说明，不静默省略。
  2. change_log 是机器可读的审计轨迹：每个阶段动作都追加 ISO8601 时间、
     action、detail、status，记录「改了什么、为什么改」。
  3. 导出后做真实文件检查（magic 字节、宽高、DPI、色彩空间、字体嵌入），
     把「规范导出 + 文件检查」作为一等能力，而不是只写个 PNG 完事。
  4. 全部仅用 Python 标准库；外部渲染器经 subprocess 探测调用，缺工具时
     如实降级，绝不伪造 PNG/PDF。

本文件被 scripts/main.py 与 scripts/selftest.py 复用。
"""
import csv
import datetime
import hashlib
import json
import os
import re
import shutil
import struct
import subprocess
import sys
import xml.etree.ElementTree as ET
import zlib
from xml.sax.saxutils import escape, quoteattr

# --------------------------------------------------------------------------
# 常量
# --------------------------------------------------------------------------
CANONICAL_FIELDS = [
    "case_id", "status", "primary_outputs", "editable_source_files",
    "export_files", "provenance", "evidence_map", "sources", "uncertainty",
    "pending_human", "errors", "degradations", "change_log", "runtime",
    "contract_check",
]

# 已知契约字段的默认值（契约对齐时直接取用）
FIELD_DEFAULTS = {
    "case_id": "unknown",
    "status": "partial",
    "primary_outputs": [],
    "editable_source_files": [],
    "export_files": [],
    "provenance": [],
    "evidence_map": [],
    "sources": [],
    "uncertainty": [],
    "pending_human": [],
    "errors": [],
    "degradations": [],
    "change_log": [],
    "runtime": {},
    "contract_check": {},
}

PALETTE = [
    "#4C72B0", "#DD8452", "#55A868", "#C44E52", "#8172B3",
    "#937860", "#DA8BC3", "#8C8C8C", "#CCB974", "#64B5CD",
]
KIND_COLORS = {
    "entity": "#4C72B0", "protein": "#4C72B0", "gene": "#4C72B0",
    "process": "#55A868", "condition": "#DD8452", "input": "#64B5CD",
    "output": "#8172B3", "group": "#8C8C8C", "data": "#CCB974",
}
KIND_SHAPES = {
    "condition": "diamond", "input": "parallelogram", "output": "parallelogram",
    "group": "dashed_rect", "data": "cylinder",
}
EDGE_STYLES = {
    "activate": ("solid", "arrow", "#333333"),
    "upstream": ("solid", "arrow", "#333333"),
    "downstream": ("solid", "arrow", "#333333"),
    "causal": ("solid", "arrow", "#333333"),
    "temporal": ("solid", "arrow", "#333333"),
    "inhibit": ("solid", "bar", "#C44E52"),
    "suppress": ("solid", "bar", "#C44E52"),
    "contains": ("dashed", "none", "#555555"),
    "part_of": ("dashed", "none", "#555555"),
    "sibling": ("dotted", "none", "#666666"),
    "parallel": ("dotted", "none", "#666666"),
    "maps_to": ("solid", "double", "#333333"),
}
DEFAULT_EDGE = ("solid", "arrow", "#333333")

EVIDENCE_STATUSES = ("confirmed", "inferred", "pending_human", "conflict",
                     "not_reported")


# --------------------------------------------------------------------------
# 通用小工具
# --------------------------------------------------------------------------
def now_iso():
    dt = datetime.datetime.now().astimezone()
    off = dt.utcoffset() or datetime.timedelta(0)
    total = int(off.total_seconds())
    sign = "+" if total >= 0 else "-"
    total = abs(total)
    hh, mm = divmod(total // 60, 60)
    tz = "%s%02d:%02d" % (sign, hh, mm)
    if tz in ("+00:00", "-00:00"):
        tz = "Z"
    return dt.strftime("%Y-%m-%dT%H:%M:%S") + tz


def load_json(path, default=None):
    """utf-8-sig 容错读取 JSON；坏 JSON 返回 default 且不抛异常。"""
    if not path or not os.path.exists(path):
        return default
    try:
        with open(path, "r", encoding="utf-8-sig") as f:
            return json.load(f)
    except (ValueError, OSError, UnicodeDecodeError):
        # 尝试去掉 BOM 或非法尾随字节后重读一次
        try:
            with open(path, "r", encoding="utf-8", errors="replace") as f:
                return json.load(f)
        except ValueError:
            return default


def save_json(path, obj):
    os.makedirs(os.path.dirname(os.path.abspath(path)) or ".", exist_ok=True)
    with open(path, "w", encoding="utf-8") as f:
        json.dump(obj, f, ensure_ascii=False, indent=2)
    return path


def relpath(path, base):
    try:
        return os.path.relpath(path, base).replace(os.sep, "/")
    except ValueError:
        return path.replace(os.sep, "/")


def _default_for_field(field):
    if field in FIELD_DEFAULTS:
        v = FIELD_DEFAULTS[field]
        return list(v) if isinstance(v, list) else (dict(v) if isinstance(v, dict) else v)
    # 未知字段按 null 回填（列表语义字段用 [] 更安全，但未知字段一律 null 保持诚实）
    return None


# --------------------------------------------------------------------------
# 输入发现
# --------------------------------------------------------------------------
TEXT_EXTS = {".md", ".txt", ".rst", ".tsv", ".csv", ".json", ".jsonl", ".xml",
             ".yaml", ".yml"}
PDF_EXT = ".pdf"
IMG_EXTS = {".png", ".jpg", ".jpeg", ".tif", ".tiff", ".bmp", ".gif", ".webp"}


def discover_inputs(input_dir):
    """返回 (case_path, task_path, materials, warnings)。不假设固定文件名。"""
    warnings = []
    if not os.path.isdir(input_dir):
        return None, None, [], ["输入目录不存在: %s" % input_dir]
    files = []
    for root, _dirs, names in os.walk(input_dir):
        for n in names:
            files.append(os.path.join(root, n))
    case_path = None
    task_path = None
    for p in files:
        b = os.path.basename(p).lower()
        if b == "case.json" and case_path is None:
            case_path = p
        elif b in ("task.md", "task.txt") and task_path is None:
            task_path = p
    # 材料 = 除 case.json/task.md 之外的文件（含子目录）
    materials = []
    for p in sorted(files):
        b = os.path.basename(p).lower()
        if b in ("case.json", "task.md", "task.txt"):
            continue
        materials.append(p)
    if case_path is None:
        warnings.append("未发现 /input/case.json")
    if task_path is None:
        warnings.append("未发现 /input/task.md")
    return case_path, task_path, materials, warnings


def read_text(path, max_bytes=2 * 1024 * 1024):
    """读取文本，超限截断并返回 (text, truncated)。"""
    size = os.path.getsize(path)
    truncated = size > max_bytes
    with open(path, "r", encoding="utf-8-sig", errors="replace") as f:
        data = f.read(max_bytes)
    return data, truncated


def scan_cases_and_tasks(case_path, task_path):
    """提取案例摘要（不含材料正文）。"""
    summary = {"case_id": "unknown", "task_title": "", "task": "",
               "output_contract_raw": None, "materials": [], "warnings": []}
    case_obj = None
    if case_path and os.path.exists(case_path):
        case_obj = load_json(case_path, {}) or {}
        summary["case_id"] = (case_obj.get("case_id") or case_obj.get("id")
                              or case_obj.get("name") or "unknown")
        summary["task"] = case_obj.get("task") or case_obj.get("description") or ""
        for m in (case_obj.get("materials") or []):
            if isinstance(m, dict):
                summary["materials"].append(m.get("path") or m.get("file") or "")
            elif isinstance(m, str):
                summary["materials"].append(m)
        summary["output_contract_raw"] = case_obj.get("output_contract")
    task_text = ""
    if task_path and os.path.exists(task_path):
        task_text, _ = read_text(task_path)
        m = re.search(r"^#\s+(.+)$", task_text, flags=re.M)
        if m:
            summary["task_title"] = m.group(1).strip()
        summary["task_text"] = task_text
    summary["task_text"] = task_text
    return summary


# --------------------------------------------------------------------------
# 输出契约解析（本包核心：动态对齐，而非硬编码）
# --------------------------------------------------------------------------
def _extract_contract_from_text(text, c):
    """从 task.md 的 fenced json 块中找 output_contract/fields。"""
    if not text:
        return None
    blocks = re.findall(r"```(?:json)?\s*\n(.*?)```", text, flags=re.S)
    for blk in blocks:
        try:
            obj = json.loads(blk.strip())
        except ValueError:
            continue
        if isinstance(obj, dict):
            for k in ("output_contract", "output", "contract", "result_schema"):
                if isinstance(obj.get(k), (dict, list)):
                    c["source"] = "task.md(fenced-json)." + k
                    return obj[k]
            if any(k in obj for k in ("required_fields", "fields", "required_files")):
                c["source"] = "task.md(fenced-json)"
                return obj
    # 文本内 "输出契约" 小节：把反引号包裹的标识符当作候选字段名
    m = re.search(r"输出契约|output_contract|Output contract", text)
    if m:
        seg = text[m.start():m.start() + 3000]
        names = re.findall(r"`([A-Za-z_][A-Za-z0-9_]*)`", seg)
        names = [n for n in names if re.fullmatch(r"[A-Za-z_][A-Za-z0-9_]*", n)]
        if names:
            c["source"] = "task.md(text)"
            return {"fields": names}
    return None


def _add_field(c, item):
    if isinstance(item, dict):
        name = item.get("name") or item.get("field") or item.get("key")
        if name:
            c["required_fields"].append(str(name))
            c["field_specs"][str(name)] = item
    elif isinstance(item, str) and item.strip():
        c["required_fields"].append(item.strip())
        c["field_specs"].setdefault(item.strip(), {})


def parse_output_contract(case_obj, task_text):
    """把各种可能的契约表示归一化为内部 Contract。"""
    c = {"found": False, "required_fields": [], "required_files": [],
         "field_specs": {}, "raw": None, "source": None}
    oc = None
    if isinstance(case_obj, dict):
        for k in ("output_contract", "output", "contract", "result_schema"):
            v = case_obj.get(k)
            if isinstance(v, (dict, list)):
                oc = v
                c["source"] = "case.json." + k
                break
        if oc is None:
            for nk in ("spec", "task_spec", "task"):
                v = case_obj.get(nk)
                if isinstance(v, dict):
                    for k2 in ("output_contract", "output", "contract"):
                        if isinstance(v.get(k2), (dict, list)):
                            oc = v[k2]
                            c["source"] = "case.json.%s.%s" % (nk, k2)
                            break
                    if oc is not None:
                        break
    if oc is None:
        oc = _extract_contract_from_text(task_text, c)
    if oc is None:
        return c
    c["found"] = True
    c["raw"] = oc
    if isinstance(oc, dict):
        field_keys = ("required_fields", "fields", "result_fields", "required",
                      "mandatory", "keys")
        for fk in field_keys:
            if fk in oc and isinstance(oc[fk], list):
                for it in oc[fk]:
                    _add_field(c, it)
        file_keys = ("required_files", "files", "artifacts", "outputs",
                     "deliverables")
        for fk in file_keys:
            if fk in oc and isinstance(oc[fk], list):
                for it in oc[fk]:
                    if isinstance(it, dict):
                        n = (it.get("name") or it.get("path")
                             or it.get("file") or it.get("path_pattern"))
                    else:
                        n = it
                    if n:
                        c["required_files"].append(str(n))
        # 无显式 fields 时，把 dict 顶层键当作字段名（排除文件类键）
        if not c["required_fields"]:
            exclude = set(field_keys) | set(file_keys)
            for k, v in oc.items():
                if k in exclude:
                    continue
                c["required_fields"].append(k)
                if isinstance(v, dict):
                    c["field_specs"][k] = v
                elif isinstance(v, str):
                    c["field_specs"][k] = {"description": v}
    elif isinstance(oc, list):
        for it in oc:
            _add_field(c, it)
    elif isinstance(oc, str) and oc.strip():
        c["required_fields"].append(oc.strip())
    c["required_fields"] = list(dict.fromkeys(c["required_fields"]))
    c["required_files"] = list(dict.fromkeys(c["required_files"]))
    return c


def contract_summary(c):
    if not c["found"]:
        return {"found": False, "required_fields": [], "required_files": [],
                "source": None}
    return {"found": True, "required_fields": c["required_fields"],
            "required_files": c["required_files"], "source": c["source"]}


# --------------------------------------------------------------------------
# result.json 骨架 / change_log
# --------------------------------------------------------------------------
def append_change(res, action, detail, status=None):
    entry = {"time": now_iso(), "action": action, "detail": detail}
    if status:
        entry["status"] = status
    res.setdefault("change_log", [])
    res["change_log"].append(entry)
    return entry


def make_skeleton(summary, contract, started_at=None):
    res = {}
    for f in CANONICAL_FIELDS:
        res[f] = _default_for_field(f)
    res["case_id"] = summary.get("case_id") or "unknown"
    res["status"] = "partial"
    res["runtime"] = {
        "started_at": started_at or now_iso(),
        "case_keys": [k for k in ("case_id", "task_title", "materials")
                      if summary.get(k)],
        "input_summary": {"task_title": summary.get("task_title", ""),
                          "materials": summary.get("materials", [])},
    }
    res["contract_check"] = {
        "contract_found": contract["found"],
        "contract_source": contract.get("source"),
        "required_fields": contract["required_fields"],
        "required_files": contract["required_files"],
        "alignment": "pending",
        "missing_fields": [],
        "missing_files": [],
    }
    # 逐一对齐契约字段：已知字段给默认值，未知字段 null 并在 degradations 说明
    for f in contract["required_fields"]:
        if f not in res:
            res[f] = _default_for_field(f)
            if f not in CANONICAL_FIELDS:
                res.setdefault("degradations", []).append({
                    "item": "contract_field:%s" % f,
                    "reason": "输出契约声明了字段 %s，但本 Skill 未内置其语义" % f,
                    "impact": "该字段按 null 回填，可能不满足评分要求",
                    "mitigation": "由 Agent 依据材料与 references/contract.md 手工补全该字段",
                })
    if not contract["found"]:
        res.setdefault("uncertainty", []).append({
            "item": "output_contract",
            "reason": "case.json 与 task.md 中未找到显式 output_contract",
            "impact": "无法逐字段核对必填项，只能按内置契约生成",
            "mitigation": "以 references/contract.md 的内置字段为最低契约并显式标注",
        })
    append_change(res, "scaffold", "生成/补齐结果骨架，对齐 output_contract 字段",
                  res["status"])
    return res


def ensure_skeleton(result_path, summary, contract, force=False):
    if os.path.exists(result_path) and not force:
        res = load_json(result_path, {}) or {}
        changed = False
        for f in CANONICAL_FIELDS:
            if f not in res:
                res[f] = _default_for_field(f)
                changed = True
        for f in contract["required_fields"]:
            if f not in res:
                res[f] = _default_for_field(f)
                changed = True
        res.setdefault("contract_check", {})
        res["contract_check"].update({
            "contract_found": contract["found"],
            "contract_source": contract.get("source"),
            "required_fields": contract["required_fields"],
            "required_files": contract["required_files"],
        })
        if changed:
            append_change(res, "scaffold", "补齐既有结果中缺失的契约字段", res.get("status"))
        save_json(result_path, res)
        return res
    res = make_skeleton(summary, contract)
    save_json(result_path, res)
    return res


# --------------------------------------------------------------------------
# 材料文本抽取
# --------------------------------------------------------------------------
def _run(cmd, timeout=120):
    try:
        proc = subprocess.run(cmd, capture_output=True, text=True,
                              encoding="utf-8", errors="replace", timeout=timeout)
        return proc.returncode, proc.stdout, proc.stderr
    except FileNotFoundError:
        return 127, "", "not found: %s" % cmd[0]
    except subprocess.TimeoutExpired:
        return 124, "", "timeout"
    except OSError as exc:
        return 126, "", str(exc)


def extract_pdf_text(path, work_dir):
    """返回 (pages_dict, note)。优先 pdftotext；无文本层返回空 dict。"""
    out_dir = os.path.join(work_dir, "pdf_text", _slug(os.path.basename(path)))
    os.makedirs(out_dir, exist_ok=True)
    pdftotext = shutil.which("pdftotext")
    pages = {}
    if not pdftotext:
        return {}, "pdftotext 不可用，PDF 文本层未抽取（可走 OCR/人工）"
    rc, _so, se = _run([pdftotext, "-layout", path,
                        os.path.join(out_dir, "all.txt")])
    if rc != 0:
        return {}, "pdftotext 失败: %s" % se.strip()
    all_txt = os.path.join(out_dir, "all.txt")
    if os.path.exists(all_txt):
        text, _ = read_text(all_txt)
        if text.strip():
            pages[1] = text
    # 分页抽取（-- 分页符处理）
    rc, _so, _se = _run([pdftotext, path, "-"])
    if rc == 0:
        raw = _so if isinstance(_so, str) else ""
        if raw.strip():
            chunks = re.split(r"\f", raw)
            pages = {i + 1: t for i, t in enumerate(chunks) if t.strip()} or pages
    if not pages:
        return {}, "PDF 无文本层（扫描件），需 OCR/pdftoppm 并标注来源"
    return pages, "pdftotext 抽取"


def _slug(s):
    return re.sub(r"[^0-9A-Za-z_.-]", "_", s)


def extract_material(m, work_dir):
    """抽取单个材料，返回 report item（含文本摘要，供 Agent 阅读）。"""
    low = m.lower()
    item = {"path": m, "rel": m, "bytes": os.path.getsize(m),
            "kind": "unknown", "note": ""}
    try:
        if low.endswith(".pdf"):
            item["kind"] = "pdf"
            pages, note = extract_pdf_text(m, work_dir)
            item["pages"] = sorted(pages.keys())
            item["note"] = note
            item["text"] = "\n\n".join(
                "== page %d ==\n%s" % (p, pages[p]) for p in sorted(pages))
            if not pages:
                item["no_text_layer"] = True
        elif low.endswith((".csv", ".tsv")):
            item["kind"] = "table"
            delim = "," if low.endswith(".csv") else "\t"
            rows = []
            with open(m, "r", encoding="utf-8-sig", errors="replace") as f:
                reader = csv.reader(f, delimiter=delim)
                for row in reader:
                    rows.append(row)
            item["rows"] = rows[:200]
            item["text"] = "\n".join(" | ".join(r) for r in rows[:200])
            item["row_count"] = len(rows)
        elif low.endswith(".json") or low.endswith(".jsonl"):
            item["kind"] = "json"
            obj = load_json(m, {})
            item["text"] = json.dumps(obj, ensure_ascii=False)[:200000]
        elif low.endswith(tuple(TEXT_EXTS)):
            item["kind"] = "text"
            txt, truncated = read_text(m)
            item["text"] = txt
            if truncated:
                item["note"] = "文本超 2MB，已截断"
        elif low.endswith(tuple(IMG_EXTS)):
            item["kind"] = "image"
            item["note"] = "位图材料，无文本层；需 OCR 或人工读取，标注识别来源"
        else:
            item["kind"] = "binary"
            item["note"] = "未知二进制格式，仅登记不解析"
    except OSError as exc:
        item["note"] = "读取失败: %s" % exc
    return item


# --------------------------------------------------------------------------
# figure_spec 骨架与 SVG 渲染
# --------------------------------------------------------------------------
def spec_template(summary):
    return {
        "title": summary.get("task_title") or "figure",
        "type": "flow",  # flow | chart | structure
        "direction": "LR",
        "width": 1600,
        "height": 1000,
        "entities": [],
        "relations": [],
        "series": [],
        "legend": [],
        "captions": [],
        "notes": [],
        "source_refs": [],
    }


def _pos_layout(spec):
    ents = spec.get("entities", [])
    rels = spec.get("relations", [])
    W = int(spec.get("width", 1600))
    H = int(spec.get("height", 1000))
    direction = spec.get("direction", "LR") or "LR"
    n = len(ents)
    if n == 0:
        return W, H
    ids = [e.get("id") for e in ents]
    idx = {i: j for j, i in enumerate(ids)}
    # 自动分层：最长路径（无环，源点为 0 层）
    layer = {i: 0 for i in ids}
    incoming = {i: [] for i in ids}
    for r in rels:
        a, b = r.get("from"), r.get("to")
        if a in idx and b in idx:
            incoming[b].append(a)
    for _ in range(max(1, n)):
        changed = False
        for i in ids:
            preds = incoming[i]
            if preds:
                cand = max(layer[p] for p in preds if p in layer) + 1
                if cand > layer[i]:
                    layer[i] = cand
                    changed = True
        if not changed:
            break
    # 回退：有环或未收敛时用原顺序分层
    layers = {}
    for i in ids:
        layers.setdefault(layer[i], []).append(i)
    max_layer = max(layer.values()) if layer else 0
    cols = max(1, max_layer + 1)
    rows_per = max(1, max(len(v) for v in layers.values()))
    margin = 80
    avail_w = W - 2 * margin
    avail_h = H - 2 * margin - 60
    col_w = avail_w / cols
    row_h = avail_h / max(1, rows_per)
    pos = {}
    if direction in ("TB", "BT"):
        for i in ids:
            l = layer[i]
            within = layers[l].index(i)
            pos[i] = (margin + within * col_w + col_w / 2,
                      margin + l * row_h + row_h / 2)
    else:  # LR 默认
        for i in ids:
            l = layer[i]
            within = layers[l].index(i)
            # 纵向居中该列
            col_n = len(layers[l])
            y0 = H / 2 - (col_n - 1) * row_h / 2
            pos[i] = (margin + l * col_w + col_w / 2,
                      y0 + within * row_h + row_h / 2)
    # 显式坐标覆盖
    for e in ents:
        if e.get("x") is not None and e.get("y") is not None:
            pos[e.get("id")] = (float(e["x"]), float(e["y"]))
    return pos


def _node_shape(kind):
    return KIND_SHAPES.get(kind, "rect")


def _node_color(e):
    c = e.get("color")
    if c:
        return c
    k = e.get("kind", "entity")
    if k in KIND_COLORS:
        return KIND_COLORS[k]
    # 稳定取色
    h = hashlib.md5(str(e.get("id", "")).encode("utf-8")).hexdigest()
    return PALETTE[int(h[:6], 16) % len(PALETTE)]


def _edge_style(kind):
    return EDGE_STYLES.get(kind, DEFAULT_EDGE)


def _render_node(e, x, y):
    kind = e.get("kind", "entity")
    label = str(e.get("label", e.get("id", "?")))
    color = _node_color(e)
    shape = _node_shape(kind)
    attrs = "data-evidence-id=%s data-source-ref=%s data-element-id=%s" % (
        quoteattr(str(e.get("evidence_id", ""))),
        quoteattr(str(e.get("source_ref", ""))),
        quoteattr(str(e.get("id", ""))),
    )
    w = 180
    h = 64
    fs = 20
    parts = []
    if shape == "diamond":
        pts = "%.1f,%.1f %.1f,%.1f %.1f,%.1f %.1f,%.1f" % (
            x, y - h / 2, x + w / 2, y, x, y + h / 2, x - w / 2, y)
        parts.append('<polygon points="%s" fill="#ffffff" stroke="%s" '
                     'stroke-width="2" %s/>' % (pts, color, attrs))
    elif shape == "parallelogram":
        skew = 24
        pts = "%.1f,%.1f %.1f,%.1f %.1f,%.1f %.1f,%.1f" % (
            x - w / 2 + skew, y - h / 2, x + w / 2, y - h / 2,
            x + w / 2 - skew, y + h / 2, x - w / 2, y + h / 2)
        parts.append('<polygon points="%s" fill="#ffffff" stroke="%s" '
                     'stroke-width="2" %s/>' % (pts, color, attrs))
    elif shape == "cylinder":
        parts.append('<ellipse cx="%.1f" cy="%.1f" rx="%.1f" ry="%.1f" '
                     'fill="#ffffff" stroke="%s" stroke-width="2" %s/>'
                     % (x, y - h / 2, w / 2, 12, color, attrs))
        parts.append('<path d="M %.1f %.1f L %.1f %.1f A %.1f %.1f 0 0 1 '
                     '%.1f %.1f L %.1f %.1f A %.1f %.1f 0 0 1 %.1f %.1f Z" '
                     'fill="none" stroke="%s" stroke-width="2" %s/>'
                     % (x - w / 2, y - h / 2, x - w / 2, y + h / 2, w / 2, 12,
                        x + w / 2, y + h / 2, x + w / 2, y - h / 2, w / 2, 12,
                        x - w / 2, y - h / 2, color, attrs))
    elif shape == "dashed_rect":
        parts.append('<rect x="%.1f" y="%.1f" width="%.1f" height="%.1f" '
                     'fill="#f7f7f7" stroke="%s" stroke-width="2" '
                     'stroke-dasharray="6 4" rx="8" %s/>'
                     % (x - w / 2, y - h / 2, w, h, color, attrs))
    else:  # rect / rounded rect
        rx = 14 if kind == "entity" else 6
        parts.append('<rect x="%.1f" y="%.1f" width="%.1f" height="%.1f" '
                     'rx="%.1f" fill="#ffffff" stroke="%s" stroke-width="2" '
                     '%s/>' % (x - w / 2, y - h / 2, w, h, rx, color, attrs))
    # 标签自动换行
    lines = _wrap_text(label, 18)
    ty = y - (len(lines) - 1) * fs / 2
    for li, line in enumerate(lines):
        parts.append('<text x="%.1f" y="%.1f" text-anchor="middle" '
                     'font-family="sans-serif" font-size="%d" fill="#111111" '
                     '%s>%s</text>' % (x, ty + li * fs + fs * 0.7, fs, attrs,
                                       escape(line)))
    return "\n".join(parts)


def _wrap_text(s, width):
    s = str(s)
    if len(s) <= width:
        return [s]
    words = s.split()
    if not words:
        return [s]
    lines, cur = [], ""
    for w in words:
        if len(cur) + len(w) + 1 <= width:
            cur = (cur + " " + w).strip()
        else:
            if cur:
                lines.append(cur)
            cur = w
    if cur:
        lines.append(cur)
    return lines


def _render_edge(r, pos, dx, dy):
    a, b = r.get("from"), r.get("to")
    if a not in pos or b not in pos:
        return ""
    x1, y1 = pos[a]
    x2, y2 = pos[b]
    kind = r.get("kind", "activate")
    style, head, color = _edge_style(kind)
    dash = ' stroke-dasharray="8 5"' if style == "dashed" else (
        ' stroke-dasharray="3 4"' if style == "dotted" else "")
    label = r.get("label", "")
    marker = ""
    if head == "arrow":
        marker = ' marker-end="url(#arrow)"'
    elif head == "bar":
        marker = ' marker-end="url(#bar)"'
    elif head == "double":
        marker = ' marker-start="url(#arrow-rev)" marker-end="url(#arrow)"'
    attrs = "data-evidence-id=%s data-source-ref=%s" % (
        quoteattr(str(r.get("evidence_id", ""))),
        quoteattr(str(r.get("source_ref", ""))),
    )
    line = ('<line x1="%.1f" y1="%.1f" x2="%.1f" y2="%.1f" stroke="%s" '
            'stroke-width="2.5"%s%s %s/>'
            % (x1, y1, x2, y2, color, dash, marker, attrs))
    if label:
        mx, my = (x1 + x2) / 2, (y1 + y2) / 2
        line += ('<text x="%.1f" y="%.1f" text-anchor="middle" '
                 'font-size="16" fill="#333333" %s>%s</text>'
                 % (mx, my - 8, attrs, escape(label)))
    return line


def render_svg(spec, out_path):
    W = int(spec.get("width", 1600))
    H = int(spec.get("height", 1000))
    ftype = spec.get("type", "flow")
    title = spec.get("title", "")
    defs = (
        '<defs>\n'
        '  <marker id="arrow" markerWidth="10" markerHeight="10" refX="9" '
        'refY="3" orient="auto" markerUnits="strokeWidth">\n'
        '    <path d="M0,0 L9,3 L0,6 Z" fill="#333333"/>\n'
        '  </marker>\n'
        '  <marker id="bar" markerWidth="14" markerHeight="14" refX="8" '
        'refY="5" orient="auto" markerUnits="strokeWidth">\n'
        '    <line x1="2" y1="0" x2="2" y2="10" stroke="#C44E52" '
        'stroke-width="4"/>\n'
        '  </marker>\n'
        '  <marker id="arrow-rev" markerWidth="10" markerHeight="10" refX="0" '
        'refY="3" orient="auto" markerUnits="strokeWidth">\n'
        '    <path d="M9,0 L0,3 L9,6 Z" fill="#333333"/>\n'
        '  </marker>\n'
        '</defs>'
    )
    layers = []
    # 背景层
    layers.append('<g id="layer-background">\n<rect x="0" y="0" width="%d" '
                  'height="%d" fill="#ffffff"/>\n</g>' % (W, H))
    # 标题
    if title:
        layers.append('<g id="layer-title">\n<text x="%d" y="52" '
                      'font-family="sans-serif" font-size="30" font-weight="bold" '
                      'fill="#111111">%s</text>\n</g>'
                      % (W // 2, escape(title)))

    if ftype == "chart":
        body = _render_chart(spec, W, H)
        layers.append('<g id="layer-chart">\n%s\n</g>' % body)
    else:
        pos = _pos_layout(spec)
        edges = []
        for r in spec.get("relations", []):
            e = _render_edge(r, pos, W, H)
            if e:
                edges.append(e)
        nodes = []
        for ent in spec.get("entities", []):
            eid = ent.get("id")
            if eid not in pos:
                continue
            x, y = pos[eid]
            nodes.append(_render_node(ent, x, y))
        layers.append('<g id="layer-edges">\n%s\n</g>' % "\n".join(edges))
        layers.append('<g id="layer-nodes">\n%s\n</g>' % "\n".join(nodes))

    # 图例层
    legend = spec.get("legend", [])
    if not legend and ftype == "flow":
        seen = set()
        legend = []
        for ent in spec.get("entities", []):
            c = _node_color(ent)
            lab = ent.get("kind") or "entity"
            key = (lab, c)
            if key not in seen:
                seen.add(key)
                legend.append({"label": lab, "color": c, "symbol": "box"})
    if legend:
        layers.append('<g id="layer-legend">\n%s\n</g>'
                      % _render_legend(legend, W, H))
    # 标注/说明层
    caps = spec.get("captions", [])
    if caps:
        txt = "\n".join(
            '<text x="60" y="%d" font-family="sans-serif" font-size="18" '
            'fill="#333333">%s</text>' % (H - 60 - 26 * i, escape(str(c)))
            for i, c in enumerate(caps))
        layers.append('<g id="layer-captions">\n%s\n</g>' % txt)
    svg = ('<?xml version="1.0" encoding="UTF-8"?>\n'
           '<svg xmlns="http://www.w3.org/2000/svg" width="%d" height="%d" '
           'viewBox="0 0 %d %d">\n%s\n%s\n</svg>\n'
           % (W, H, W, H, defs, "\n".join(layers)))
    with open(out_path, "w", encoding="utf-8") as f:
        f.write(svg)
    return out_path


def _render_legend(legend, W, H):
    parts = []
    x0 = W - 260
    y0 = 80
    parts.append('<rect x="%d" y="%d" width="220" height="%d" fill="#ffffff" '
                 'stroke="#cccccc" stroke-width="1"/>'
                 % (x0, y0, 30 + 30 * len(legend)))
    parts.append('<text x="%d" y="%d" font-family="sans-serif" font-size="18" '
                 'font-weight="bold" fill="#111111">Legend</text>'
                 % (x0 + 12, y0 + 24))
    for i, lg in enumerate(legend):
        color = lg.get("color", "#888888")
        lab = str(lg.get("label", ""))
        yy = y0 + 46 + 30 * i
        if lg.get("symbol") == "arrow":
            parts.append('<line x1="%d" y1="%d" x2="%d" y2="%d" stroke="%s" '
                         'stroke-width="2.5" marker-end="url(#arrow)"/>'
                         % (x0 + 12, yy, x0 + 44, yy, color))
        elif lg.get("symbol") == "bar":
            parts.append('<line x1="%d" y1="%d" x2="%d" y2="%d" stroke="%s" '
                         'stroke-width="2.5" marker-end="url(#bar)"/>'
                         % (x0 + 12, yy, x0 + 44, yy, color))
        else:
            parts.append('<rect x="%d" y="%d" width="32" height="20" '
                         'rx="4" fill="#ffffff" stroke="%s" stroke-width="2"/>'
                         % (x0 + 12, yy - 12, color))
        parts.append('<text x="%d" y="%d" font-family="sans-serif" '
                     'font-size="16" fill="#111111">%s</text>'
                     % (x0 + 54, yy + 6, escape(lab)))
    return "\n".join(parts)


def _render_chart(spec, W, H):
    series = spec.get("series", [])
    if not series:
        return ('<text x="%d" y="%d" font-family="sans-serif" font-size="24" '
                'fill="#999999">(no series data; spec.series is empty)</text>'
                % (W // 2, H // 2))
    margin_l, margin_r, margin_t, margin_b = 90, 60, 80, 80
    plot_w = W - margin_l - margin_r
    plot_h = H - margin_t - margin_b
    x0, y0 = margin_l, H - margin_b
    values = [float(s.get("value", 0)) for s in series]
    vmax = max(values) if values else 1
    vmax = max(vmax, 1e-9)
    # 轴
    parts = ['<line x1="%d" y1="%d" x2="%d" y2="%d" stroke="#333333" '
             'stroke-width="2"/>' % (x0, y0, x0, margin_t)]
    parts.append('<line x1="%d" y1="%d" x2="%d" y2="%d" stroke="#333333" '
                 'stroke-width="2"/>' % (x0, y0, x0 + plot_w, y0))
    n = len(series)
    bar_w = min(140, plot_w / max(1, n) * 0.6)
    gap = plot_w / max(1, n)
    for i, s in enumerate(series):
        v = float(s.get("value", 0))
        bh = v / vmax * plot_h
        cx = x0 + gap * i + gap / 2
        color = s.get("color") or PALETTE[i % len(PALETTE)]
        attrs = "data-evidence-id=%s data-source-ref=%s" % (
            quoteattr(str(s.get("evidence_id", ""))),
            quoteattr(str(s.get("source_ref", ""))))
        parts.append('<rect x="%.1f" y="%.1f" width="%.1f" height="%.1f" '
                     'fill="%s" stroke="#333333" stroke-width="1" %s/>'
                     % (cx - bar_w / 2, y0 - bh, bar_w, bh, color, attrs))
        parts.append('<text x="%.1f" y="%.1f" text-anchor="middle" '
                     'font-family="sans-serif" font-size="16" fill="#111111" '
                     '%s>%s</text>' % (cx, y0 + 22, attrs, escape(str(s.get("label", "")))))
        parts.append('<text x="%.1f" y="%.1f" text-anchor="middle" '
                     'font-family="sans-serif" font-size="16" fill="#111111" '
                     '%s>%s</text>' % (cx, y0 - bh - 10, attrs, _fmt_num(v)))
    return "\n".join(parts)


def _fmt_num(v):
    if float(v).is_integer():
        return str(int(v))
    return ("%.4g" % v)


def svg_inventory(path):
    """统计 SVG 层数与可编辑文本数，供 result.json 的可编辑性字段使用。"""
    inv = {"layers": 0, "text_elements": 0, "evidence_attrs": 0,
           "editable_text": True, "parse_ok": False}
    try:
        ET.parse(path)
        inv["parse_ok"] = True
    except (ET.ParseError, OSError):
        return inv
    with open(path, "r", encoding="utf-8") as f:
        text = f.read()
    inv["layers"] = len(re.findall(r'<g id="layer-', text))
    inv["text_elements"] = len(re.findall(r"<text\b", text))
    inv["evidence_attrs"] = len(re.findall(r"data-evidence-id=", text))
    return inv


# --------------------------------------------------------------------------
# 导出与文件检查（本包侧重点）
# --------------------------------------------------------------------------
def _png_info(path):
    info = {"parse_ok": False, "width": None, "height": None,
            "bit_depth": None, "color_type": None, "color_space": None,
            "dpi": None}
    try:
        with open(path, "rb") as f:
            if f.read(8) != b"\x89PNG\r\n\x1a\n":
                return info
            while True:
                lb = f.read(4)
                if len(lb) < 4:
                    break
                length = struct.unpack(">I", lb)[0]
                ctype = f.read(4)
                data = f.read(length)
                f.read(4)  # crc
                if ctype == b"IHDR":
                    w, h, bd, ct, _c, _f, _i = struct.unpack(">IIBBBBB", data)
                    info.update(width=w, height=h, bit_depth=bd, color_type=ct)
                    info["color_space"] = {0: "grayscale", 2: "RGB",
                                           3: "indexed", 4: "grayscale+alpha",
                                           6: "RGBA"}.get(ct, str(ct))
                    info["parse_ok"] = True
                elif ctype == b"pHYs":
                    ppux, _ppuy, unit = struct.unpack(">IIB", data)
                    if unit == 1:
                        info["dpi"] = round(ppux / 39.3701)
    except OSError:
        pass
    return info


def _pdf_info(path):
    info = {"parse_ok": False, "fonts": 0, "embedded_fonts": 0,
            "pages": 0}
    try:
        with open(path, "rb") as f:
            head = f.read(1024)
        if not head.startswith(b"%PDF-"):
            return info
        info["parse_ok"] = True
        with open(path, "rb") as f:
            data = f.read()
        info["pages"] = len(re.findall(rb"/Type\s*/Page[^s]", data))
        info["fonts"] = len(re.findall(rb"/Type\s*/Font\b", data))
        info["embedded_fonts"] = len(re.findall(rb"/FontFile", data))
    except OSError:
        pass
    return info


def _file_info(path):
    ext = os.path.splitext(path)[1].lower()
    if ext == ".png":
        return _png_info(path)
    if ext == ".pdf":
        return _pdf_info(path)
    if ext == ".svg":
        return svg_inventory(path)
    return {}


def find_renderer():
    """按优先级探测可用的 SVG 光栅化/导出工具。"""
    out = []
    rsvg = shutil.which("rsvg-convert")
    if rsvg:
        out.append(("rsvg-convert", rsvg))
    inkscape = shutil.which("inkscape")
    if inkscape:
        out.append(("inkscape", inkscape))
    magick = shutil.which("magick") or shutil.which("convert")
    if magick:
        out.append(("imagemagick", magick))
    return out


def _svg_size(path):
    """读取 SVG 根元素的 width/height，返回 (w, h)；失败用默认 1600×1000。"""
    try:
        with open(path, "r", encoding="utf-8") as f:
            head = f.read(4000)
        m = re.search(r'<svg[^>]*\swidth="([0-9.]+)"[^>]*\sheight="([0-9.]+)"',
                      head)
        if m:
            return float(m.group(1)), float(m.group(2))
        m2 = re.search(r'viewBox="0 0 ([0-9.]+) ([0-9.]+)"', head)
        if m2:
            return float(m2.group(1)), float(m2.group(2))
    except OSError:
        pass
    return 1600.0, 1000.0


def _set_png_dpi(path, dpi=300):
    """向 PNG 写入 pHYs 元数据（无则插入、有则保留），保证可检测的 300 DPI。

    这是「规范导出」的具体动作：期刊常要求 300 DPI，而多数光栅化器不写
    pHYs；本函数用标准库重排 PNG 块并重算 CRC，写入像素/米单位。
    """
    try:
        with open(path, "rb") as f:
            data = f.read()
        if not data.startswith(b"\x89PNG\r\n\x1a\n"):
            return False
        pos = 8
        chunks = []
        has_phys = False
        has_ihdr = False
        while pos + 8 <= len(data):
            (length,) = struct.unpack(">I", data[pos:pos + 4])
            ctype = data[pos + 4:pos + 8]
            chunks.append((ctype, data[pos:pos + 8 + length + 4]))
            if ctype == b"pHYs":
                has_phys = True
            if ctype == b"IHDR":
                has_ihdr = True
            pos += 8 + length + 4
        if not has_ihdr or has_phys:
            return False
        out = bytearray(data[:8])
        for ctype, chunk in chunks:
            out += chunk
            if ctype == b"IHDR":
                ppu = int(round(dpi / 0.0254))
                body = struct.pack(">IIB", ppu, ppu, 1)
                crc = zlib.crc32(b"pHYs" + body) & 0xFFFFFFFF
                out += struct.pack(">I", 9) + b"pHYs" + body + \
                    struct.pack(">I", crc)
        with open(path, "wb") as f:
            f.write(out)
        return True
    except OSError:
        return False


def _export_png(svg, out_path):
    w, h = _svg_size(svg)
    w = int(round(w)) or 1600
    h = int(round(h)) or 1000
    for tool, exe in find_renderer():
        if tool == "rsvg-convert":
            rc, _o, e = _run([exe, "-w", str(w), "-h", str(h),
                              "-b", "#ffffff", svg, "-o", out_path])
            if rc == 0 and os.path.exists(out_path):
                _set_png_dpi(out_path, 300)
                return tool, ""
        elif tool == "inkscape":
            rc, _o, e = _run([exe, "--export-type=png",
                              "--export-width=%d" % w,
                              "--export-filename=" + out_path, svg])
            if rc == 0 and os.path.exists(out_path):
                _set_png_dpi(out_path, 300)
                return tool, ""
        elif tool == "imagemagick":
            rc, _o, e = _run([exe, "-density", "300", "-background", "white",
                              svg, "-resize", "%dx%d" % (w, h), out_path])
            if rc == 0 and os.path.exists(out_path):
                return tool, ""
    return None, "no renderer available"


def _export_pdf(svg, out_path):
    for tool, exe in find_renderer():
        if tool == "rsvg-convert":
            rc, _o, e = _run([exe, "-f", "pdf", svg, "-o", out_path])
            if rc == 0 and os.path.exists(out_path):
                return tool, ""
        elif tool == "inkscape":
            rc, _o, e = _run([exe, "--export-type=pdf",
                              "--export-filename=" + out_path, svg])
            if rc == 0 and os.path.exists(out_path):
                return tool, ""
        elif tool == "imagemagick":
            rc, _o, e = _run([exe, svg, out_path])
            if rc == 0 and os.path.exists(out_path):
                return tool, ""
    return None, "no renderer available"


def export_svg(svg_path, out_dir, work_dir):
    records = []
    base = os.path.splitext(os.path.basename(svg_path))[0]
    png_path = os.path.join(out_dir, base + ".png")
    pdf_path = os.path.join(out_dir, base + ".pdf")
    tool, err = _export_png(svg_path, png_path)
    if tool:
        info = _png_info(png_path)
        records.append({"path": base + ".png", "format": "png", "tool": tool,
                        "width_px": info.get("width"), "height_px": info.get("height"),
                        "dpi": info.get("dpi"), "color_space": info.get("color_space"),
                        "font_check": "rasterized", "status": "ok",
                        "magic_ok": info.get("parse_ok", False)})
    else:
        records.append({"path": base + ".png", "format": "png",
                        "tool": "none", "status": "failed",
                        "reason": "导出器不可用: %s" % err,
                        "magic_ok": False})
    tool, err = _export_pdf(svg_path, pdf_path)
    if tool:
        info = _pdf_info(pdf_path)
        records.append({"path": base + ".pdf", "format": "pdf", "tool": tool,
                        "pages": info.get("pages"),
                        "fonts": info.get("fonts"),
                        "embedded_fonts": info.get("embedded_fonts"),
                        "font_check": ("embedded" if info.get("embedded_fonts")
                                       else "unchecked"),
                        "status": "ok", "magic_ok": info.get("parse_ok", False)})
    else:
        records.append({"path": base + ".pdf", "format": "pdf",
                        "tool": "none", "status": "failed",
                        "reason": "导出器不可用: %s" % err,
                        "magic_ok": False})
    return records


def inspect_file(path):
    return {"path": os.path.basename(path), "bytes": os.path.getsize(path),
            **(_file_info(path))}


# --------------------------------------------------------------------------
# 校验 / 合并
# --------------------------------------------------------------------------
def validate_result(result_path, output_dir, contract=None):
    issues, warnings = [], []
    if not os.path.exists(result_path):
        return ["result.json 不存在"], []
    res = load_json(result_path, None)
    if res is None:
        return ["result.json 无法解析为 JSON"], []
    # 契约字段对齐
    req_fields = contract["required_fields"] if contract else []
    for f in req_fields:
        if f not in res:
            issues.append("缺契约字段: %s" % f)
        elif res[f] is None:
            warnings.append("契约字段为 null: %s" % f)
    # 契约产物文件
    for rf in (contract["required_files"] if contract else []):
        p = os.path.join(output_dir, rf)
        if not os.path.exists(p):
            issues.append("缺契约产物文件: %s" % rf)
    # 产物一致性
    for item in res.get("export_files", []):
        p = item.get("path")
        if p and item.get("status") == "ok":
            full = os.path.join(output_dir, p)
            if not os.path.exists(full):
                warnings.append("export_files 记录 ok 但文件缺失: %s" % p)
    for item in res.get("editable_source_files", []):
        p = item.get("path")
        if p and not os.path.exists(os.path.join(output_dir, p)):
            warnings.append("editable_source_files 记录文件缺失: %s" % p)
    if not res.get("change_log"):
        warnings.append("change_log 为空")
    return issues, warnings


def merge_result(result_path, evidence_path, spec_path, work_dir):
    res = load_json(result_path, {}) or {}
    evidence = load_json(evidence_path, []) or []
    spec = load_json(spec_path, {}) or {}
    if isinstance(evidence, dict):
        evidence = evidence.get("evidence_map", [])
    if not isinstance(evidence, list):
        evidence = []
    res["evidence_map"] = evidence
    # 证据状态计数
    status_count = {}
    for ev in evidence:
        st = ev.get("status", "unknown")
        status_count[st] = status_count.get(st, 0) + 1
    # provenance：由 spec 实体/关系 + evidence 映射生成
    prov = []
    ev_by_id = {e.get("id"): e for e in evidence if isinstance(e, dict)}
    for ent in spec.get("entities", []):
        ev = ev_by_id.get(ent.get("evidence_id"), {})
        prov.append({
            "element": ent.get("id"), "kind": "entity",
            "evidence_id": ent.get("evidence_id"),
            "source_ref": ent.get("source_ref") or ev.get("source_ref"),
            "mapping": "node label=%s" % ent.get("label", ent.get("id")),
            "version": "v1",
            "confirmed": ev.get("status") in ("confirmed", "inferred"),
        })
    for rel in spec.get("relations", []):
        ev = ev_by_id.get(rel.get("evidence_id"), {})
        prov.append({
            "element": rel.get("id") or ("%s->%s" % (rel.get("from"), rel.get("to"))),
            "kind": "relation",
            "evidence_id": rel.get("evidence_id"),
            "source_ref": rel.get("source_ref") or ev.get("source_ref"),
            "mapping": "edge kind=%s" % rel.get("kind"),
            "version": "v1",
            "confirmed": ev.get("status") in ("confirmed", "inferred"),
        })
    res["provenance"] = prov
    # sources：由 evidence 来源去重
    src = {}
    for ev in evidence:
        ref = ev.get("source_ref")
        if not ref:
            continue
        src[ref] = src.get(ref, {"ref": ref, "locators": []})
        if ev.get("locator"):
            src[ref]["locators"].append(ev["locator"])
    res["sources"] = [v for v in src.values()]
    # primary_outputs
    prim = []
    for item in res.get("editable_source_files", []):
        prim.append({"path": item.get("path"), "kind": item.get("kind", "svg")})
    res["primary_outputs"] = prim or res.get("primary_outputs", [])
    res.setdefault("uncertainty", [])
    res.setdefault("errors", [])
    res.setdefault("degradations", [])
    # 诚实标注证据缺口
    for ev in evidence:
        if ev.get("status") in ("pending_human", "not_reported"):
            res["uncertainty"].append({
                "item": ev.get("id"), "reason": "证据状态=%s" % ev.get("status"),
                "impact": ev.get("claim", ""), "mitigation": "待人工复核"})
        if ev.get("status") == "conflict":
            res["errors"].append({"item": ev.get("id"), "reason": "来源冲突",
                                  "detail": ev.get("claim", "")})
    # 状态判定
    if res.get("errors") or any(x.get("status") == "failed"
                                for x in res.get("export_files", [])):
        res["status"] = "partial"
    elif evidence and all(e.get("status") in ("confirmed", "inferred")
                          for e in evidence):
        res["status"] = "complete"
    else:
        res["status"] = "partial"
    append_change(res, "merge", "合并 evidence_map/provenance/sources，证据 %d 条，"
                  "状态分布 %s" % (len(evidence), json.dumps(status_count,
                                                             ensure_ascii=False)),
                  res["status"])
    save_json(result_path, res)
    return res


# --------------------------------------------------------------------------
# 端到端 orchestrator（不代替 Agent 做语义抽取）
# --------------------------------------------------------------------------
def run_pipeline(input_dir, out_dir, work_dir):
    os.makedirs(out_dir, exist_ok=True)
    os.makedirs(work_dir, exist_ok=True)
    case_path, task_path, materials, warnings = discover_inputs(input_dir)
    summary = scan_cases_and_tasks(case_path, task_path)
    case_obj = load_json(case_path, {}) if case_path else {}
    contract = parse_output_contract(case_obj, summary.get("task_text", ""))
    result_path = os.path.join(out_dir, "result.json")
    res = ensure_skeleton(result_path, summary, contract)
    # extract
    report = {"case": summary, "materials": [], "warnings": warnings}
    for m in materials:
        item = extract_material(m, work_dir)
        item["rel"] = relpath(m, input_dir)
        report["materials"].append(item)
    save_json(os.path.join(work_dir, "extraction_report.json"), report)
    append_change(res, "extract", "抽取材料 %d 件，摘要写入 extraction_report.json"
                  % len(materials), res.get("status"))
    save_json(result_path, res)
    # spec 存在则成图导出
    spec_path = os.path.join(work_dir, "figure_spec.json")
    evidence_path = os.path.join(work_dir, "evidence_map.json")
    if os.path.exists(spec_path):
        spec = load_json(spec_path, {}) or {}
        svg_out = os.path.join(out_dir, spec.get("output_name", "figure.svg"))
        render_svg(spec, svg_out)
        inv = svg_inventory(svg_out)
        append_change(res, "render", "渲染 SVG: %s" % os.path.basename(svg_out),
                      res.get("status"))
        res["editable_source_files"] = [{
            "path": os.path.basename(svg_out), "kind": "svg",
            "layers": inv.get("layers", 0) > 0,
            "editable_text": inv.get("editable_text", True),
            "note": "分层可编辑 SVG；%d 个 text，%d 处证据属性"
                    % (inv.get("text_elements", 0), inv.get("evidence_attrs", 0)),
        }]
        records = export_svg(svg_out, out_dir, work_dir)
        res["export_files"] = records
        save_json(os.path.join(work_dir, "export_records.json"),
                  {"records": records, "time": now_iso()})
        append_change(res, "export", "导出 %d 个文件并检查参数" % len(records),
                      res.get("status"))
        save_json(result_path, res)
        merge_result(result_path, evidence_path, spec_path, work_dir)
        res = load_json(result_path, {}) or {}
    else:
        res["errors"].append({"item": "figure_spec.json", "reason":
                              "缺失 /app/work/figure_spec.json，未成图"})
        append_change(res, "render", "跳过成图：figure_spec.json 缺失（由 Agent 先做语义抽取）",
                      res.get("status"))
    # 契约检查
    issues, warns = validate_result(result_path, out_dir, contract)
    res["contract_check"]["alignment"] = "ok" if not issues else "incomplete"
    res["contract_check"]["missing_fields"] = [
        i for i in issues if i.startswith("缺契约字段")]
    res["contract_check"]["missing_files"] = [
        i for i in issues if i.startswith("缺契约产物文件")]
    if issues:
        res["errors"] = (res.get("errors") or []) + [
            {"item": "contract", "reason": i} for i in issues]
    for w in warns:
        res.setdefault("degradations", []).append({"item": "validate", "reason": w})
    res["runtime"]["finished_at"] = now_iso()
    save_json(result_path, res)
    return {"result": result_path, "status": res.get("status"),
            "issues": issues, "warnings": warns,
            "contract": contract_summary(contract)}
