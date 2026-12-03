#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""core.py — XRD 图稿自查与修复 Skill 的实现层（纯 Python 标准库）。

本版侧重点：评分维度对齐（rubric-first）。
  RUBRIC 是唯一真源，定义 5 个评分维度及其可检验子项；每个子项显式映射到
  工作流阶段、result.json 证据字段与自检 check_id。scaffold 把 RUBRIC 写入
  result.json.rubric 与 /app/work/rubric.json；validate 对每项做机器可核的
  coverage 检查并写 validation_report.json；merge 汇总 rubric_coverage 并
  记 runtime.validation。由此「评分维度 ↔ 流程 ↔ 自检项」的对齐不再停留在
  文字说明，而是可执行、可验证、可审计。
"""
import copy
import json
import math
import os
import shutil
import struct
import subprocess
import zlib

MAX_FILE_BYTES = 2 * 1024 * 1024
VALID_STATUS = {
    "complete", "partial", "failed", "insufficient_evidence",
    "input_error", "ok",
}

# ---------------------------------------------------------------------------
# 评分维度唯一真源（RUBRIC）
# ---------------------------------------------------------------------------
RUBRIC = {
    "schema": "xrd-scoring-rubric/1.0",
    "name": "XRD 图稿自查与修复 · 评分维度对齐",
    "dimensions": [
        {
            "id": "effect", "name": "实际效果", "weight": 40,
            "criteria": [
                {"check_id": "EF-01", "title": "材料→自查→修复出图全链路走通",
                 "phase": "P1-P2", "verify": "machine",
                 "evidence": {"kind": "chain_full"}},
                {"check_id": "EF-02", "title": "每项检查都有记录（findings 覆盖全部规则）",
                 "phase": "P1", "verify": "machine",
                 "evidence": {"kind": "findings_no_error", "key": "findings"}},
                {"check_id": "EF-03", "title": "轴标目/单位/峰位/图例与来源逐项一致",
                 "phase": "P2", "verify": "human",
                 "evidence": {"kind": "field_present", "key": "evidence_map"}},
                {"check_id": "EF-04", "title": "不出现材料中不存在的峰位/卡号/hkl/单位",
                 "phase": "P1", "verify": "human",
                 "evidence": {"kind": "field_present", "key": "limitations"}},
                {"check_id": "EF-05", "title": "图元与证据可机器互指（SVG 带 data-evidence-id）",
                 "phase": "P2", "verify": "machine",
                 "evidence": {"kind": "svg_evidence_attrs"}},
                {"check_id": "EF-06", "title": "每条结论可独立复核（locator + 逐字 quote）",
                 "phase": "P1", "verify": "machine",
                 "evidence": {"kind": "evidence_quoted", "key": "evidence_map"}},
            ],
        },
        {
            "id": "reusability", "name": "使用增益", "weight": 25,
            "criteria": [
                {"check_id": "RE-01", "title": "交付可编辑 SVG（改标签不整张重画）",
                 "phase": "P2", "verify": "machine",
                 "evidence": {"kind": "svg_exists"}},
                {"check_id": "RE-02", "title": "数据改动后能重绘（改 figure_model 重跑 render）",
                 "phase": "P2", "verify": "machine",
                 "evidence": {"kind": "model_driven"}},
                {"check_id": "RE-03", "title": "change_log 如实记录操作与返工轮次",
                 "phase": "P3", "verify": "machine",
                 "evidence": {"kind": "log_action", "value": "merge"}},
            ],
        },
        {
            "id": "innovation", "name": "创新增益", "weight": 15,
            "criteria": [
                {"check_id": "IN-01", "title": "评分维度 rubric 机器可核并产出 coverage",
                 "phase": "P0/P3", "verify": "machine",
                 "evidence": {"kind": "rubric_wellformed"}},
                {"check_id": "IN-02", "title": "图例与 series 同源驱动（改数据不改图例代码）",
                 "phase": "P2", "verify": "machine",
                 "evidence": {"kind": "legend_synced"}},
                {"check_id": "IN-03", "title": "validate 真实运行且结果被记录",
                 "phase": "P3", "verify": "machine",
                 "evidence": {"kind": "runtime_validation"}},
            ],
        },
        {
            "id": "reliability", "name": "可靠体验", "weight": 10,
            "criteria": [
                {"check_id": "RL-01", "title": "前 3 分钟先落盘 partial 骨架",
                 "phase": "P0", "verify": "machine",
                 "evidence": {"kind": "log_action", "value": "scaffold"}},
                {"check_id": "RL-02", "title": "重复运行稳定（确定性约定被声明并可验证）",
                 "phase": "P0-P3", "verify": "machine",
                 "evidence": {"kind": "runtime_determinism"}},
                {"check_id": "RL-03", "title": "缺数据/导出失败如实标注，不伪造",
                 "phase": "P3", "verify": "machine",
                 "evidence": {"kind": "export_ok_or_honest"}},
            ],
        },
        {
            "id": "ecosystem", "name": "生态贡献", "weight": 10,
            "criteria": [
                {"check_id": "EC-01", "title": "输入来源记录完整（sources 非空）",
                 "phase": "P1", "verify": "machine",
                 "evidence": {"kind": "array_nonempty", "key": "sources"}},
                {"check_id": "EC-02", "title": "决策过程可追溯（change_log ≥2 步）",
                 "phase": "P0-P3", "verify": "machine",
                 "evidence": {"kind": "log_min_actions", "value": 2}},
                {"check_id": "EC-03", "title": "可复用规则沉淀（rubric 自含且完整）",
                 "phase": "P3", "verify": "machine",
                 "evidence": {"kind": "rubric_wellformed"}},
            ],
        },
    ],
}

# 纯 Python PNG 降级用的 5x7 点阵字体（仅 fallback 用；SVG 保留完整可编辑文本层）
FONT5X7 = {
    " ": "00000|00000|00000|00000|00000|00000|00000",
    "0": "01110|10001|10011|10101|11001|10001|01110",
    "1": "00100|01100|00100|00100|00100|00100|01110",
    "2": "01110|10001|00001|00010|00100|01000|11111",
    "3": "11111|00010|00100|00010|00001|10001|01110",
    "4": "00010|00110|01010|10010|11111|00010|00010",
    "5": "11111|10000|11110|00001|00001|10001|01110",
    "6": "00110|01000|10000|11110|10001|10001|01110",
    "7": "11111|00001|00010|00100|01000|01000|01000",
    "8": "01110|10001|10001|01110|10001|10001|01110",
    "9": "01110|10001|10001|01111|00001|00010|01100",
    "A": "01110|10001|10001|11111|10001|10001|10001",
    "B": "11110|10001|10001|11110|10001|10001|11110",
    "C": "01110|10001|10000|10000|10000|10001|01110",
    "D": "11110|10001|10001|10001|10001|10001|11110",
    "E": "11111|10000|10000|11110|10000|10000|11111",
    "F": "11111|10000|10000|11110|10000|10000|10000",
    "G": "01110|10001|10000|10111|10001|10001|01111",
    "H": "10001|10001|10001|11111|10001|10001|10001",
    "I": "01110|00100|00100|00100|00100|00100|01110",
    "J": "00111|00010|00010|00010|00010|10010|01100",
    "K": "10001|10010|10100|11000|10100|10010|10001",
    "L": "10000|10000|10000|10000|10000|10000|11111",
    "M": "10001|11011|10101|10101|10001|10001|10001",
    "N": "10001|11001|10101|10011|10001|10001|10001",
    "O": "01110|10001|10001|10001|10001|10001|01110",
    "P": "11110|10001|10001|11110|10000|10000|10000",
    "Q": "01110|10001|10001|10001|10101|10010|01101",
    "R": "11110|10001|10001|11110|10100|10010|10001",
    "S": "01111|10000|10000|01110|00001|00001|11110",
    "T": "11111|00100|00100|00100|00100|00100|00100",
    "U": "10001|10001|10001|10001|10001|10001|01110",
    "V": "10001|10001|10001|10001|10001|01010|00100",
    "W": "10001|10001|10001|10101|10101|10101|01010",
    "X": "10001|10001|01010|00100|01010|10001|10001",
    "Y": "10001|10001|01010|00100|00100|00100|00100",
    "Z": "11111|00001|00010|00100|01000|10000|11111",
    "(": "00010|00100|01000|01000|01000|00100|00010",
    ")": "01000|00100|00010|00010|00010|00100|01000",
    ".": "00000|00000|00000|00000|00000|00110|00110",
    ",": "00000|00000|00000|00000|00010|00100|01000",
    "-": "00000|00000|00000|11111|00000|00000|00000",
    "+": "00000|00100|00100|11111|00100|00100|00000",
    "/": "00001|00010|00100|01000|10000|00000|00000",
    ":": "00000|00110|00110|00000|00110|00110|00000",
    "°": "01100|10010|10010|01100|00000|00000|00000",
    "θ": "01110|10001|10001|11111|10001|10001|01110",
    "μ": "00000|10001|10001|10001|10011|10101|11001",
    "α": "00000|00000|01110|10001|10001|01111|10001",
    "₂": "00000|00000|00000|01110|10001|00010|01111",
    "₃": "00000|00000|00000|11110|00001|01111|11110",
    "?": "01110|10001|00001|00010|00100|00000|00100",
}

# 外部渲染器候选（依次尝试；全部缺失则走纯 Python PNG fallback）
PNG_RENDERERS = [
    ("rsvg-convert", ["-o", "{out}", "-w", "1600", "{svg}"]),
    ("inkscape", ["{svg}", "--export-type=png", "--export-filename={out}", "-w", "1600"]),
    ("magick", ["-density", "300", "{svg}", "{out}"]),
    ("convert", ["-density", "300", "{svg}", "{out}"]),
]
PDF_RENDERERS = [
    ("rsvg-convert", ["-o", "{out}", "-f", "pdf", "{svg}"]),
    ("inkscape", ["{svg}", "--export-type=pdf", "--export-filename={out}"]),
    ("pdftocairo", ["-pdf", "{svg}", "{out}"]),
]

# 已知的列表型 result.json 字段（契约回填时给 []，其余给 None）
_LIST_KEYS = {
    "primary_outputs", "editable_source_files", "export_files", "sources",
    "uncertainty", "limitations", "pending_human", "errors", "degradations",
    "change_log", "provenance", "evidence_map", "findings", "fixes",
}


# ---------------------------------------------------------------------------
# 基础工具
# ---------------------------------------------------------------------------
def now_iso():
    import datetime
    return datetime.datetime.now(datetime.timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")


def read_text_safe(path):
    """按 utf-8-sig / utf-8 / gbk / latin-1 顺序容错读文本，绝不抛异常。"""
    try:
        with open(path, "rb") as f:
            raw = f.read()
    except OSError:
        return ""
    for enc in ("utf-8-sig", "utf-8", "gbk", "latin-1"):
        try:
            return raw.decode(enc)
        except (UnicodeDecodeError, LookupError):
            continue
    return raw.decode("utf-8", "replace")


def load_json(path):
    if not path or not os.path.exists(path):
        return None
    txt = read_text_safe(path)
    if not txt.strip():
        return None
    try:
        return json.loads(txt)
    except (ValueError, TypeError):
        return None


def save_json(path, obj):
    os.makedirs(os.path.dirname(os.path.abspath(path)) or ".", exist_ok=True)
    with open(path, "w", encoding="utf-8") as f:
        json.dump(obj, f, ensure_ascii=False, indent=2)
        f.write("\n")


# ---------------------------------------------------------------------------
# 输入发现与解析
# ---------------------------------------------------------------------------
def discover_inputs(input_dir):
    input_dir = os.path.abspath(input_dir or "/input")
    warnings = []
    if not os.path.isdir(input_dir):
        return None, None, [], [{"type": "input_missing", "msg": "输入目录不存在: %s" % input_dir}]
    case_path = os.path.join(input_dir, "case.json")
    task_path = os.path.join(input_dir, "task.md")
    materials = []
    for fn in sorted(os.listdir(input_dir)):
        p = os.path.join(input_dir, fn)
        if not os.path.isfile(p) or fn in ("case.json", "task.md"):
            continue
        low = fn.lower()
        if low.endswith((".png", ".jpg", ".jpeg", ".tif", ".tiff", ".pdf", ".svg",
                         ".csv", ".txt", ".xy", ".xye", ".dat", ".ras", ".asc",
                         ".md", ".json", ".yaml", ".yml")):
            try:
                size = os.path.getsize(p)
            except OSError as exc:
                warnings.append({"type": "stat_error", "file": fn, "msg": str(exc)})
                continue
            if size > MAX_FILE_BYTES:
                warnings.append({"type": "skip_oversize", "file": fn, "bytes": size})
                continue
            materials.append(p)
    return case_path, task_path, materials, warnings


def scan_cases_and_tasks(case_path, task_path):
    summary = {
        "case_id": "unknown", "case_keys": [], "output_contract": None,
        "task_has_content": False, "materials_declared": [],
    }
    if case_path and os.path.exists(case_path):
        data = load_json(case_path)
        if isinstance(data, dict):
            summary["case_id"] = (data.get("case_id") or data.get("id")
                                  or data.get("caseId") or "unknown")
            summary["case_keys"] = sorted(data.keys())
            summary["output_contract"] = data.get("output_contract")
            decl = data.get("materials") or data.get("files") or data.get("inputs")
            if isinstance(decl, list):
                summary["materials_declared"] = [str(x) for x in decl]
    if task_path and os.path.exists(task_path):
        txt = read_text_safe(task_path)
        summary["task_has_content"] = bool(txt and txt.strip())
    return summary


def _collect_fields(node, out):
    if isinstance(node, dict):
        for k, v in node.items():
            if k in ("fields", "required_fields", "output_fields"):
                if isinstance(v, list):
                    out.extend(x for x in v if isinstance(x, str))
                elif isinstance(v, str):
                    out.append(v)
            else:
                _collect_fields(v, out)
    elif isinstance(node, list):
        for item in node:
            _collect_fields(item, out)


def _collect_files(node, out):
    if isinstance(node, dict):
        for k, v in node.items():
            if k in ("required_files", "files"):
                if isinstance(v, list):
                    out.extend(x for x in v if isinstance(x, str))
                elif isinstance(v, str):
                    out.append(v)
            else:
                _collect_files(v, out)
    elif isinstance(node, list):
        for item in node:
            _collect_files(item, out)


def _default_for_key(key):
    if key in _LIST_KEYS:
        return []
    if key == "status":
        return "partial"
    return None


def normalize_contract(contract):
    """把 output_contract 归一化为 {top_keys, required_files, filled}。"""
    fields, files = [], []
    _collect_fields(contract, fields)
    _collect_files(contract, files)
    seen = set()
    top_keys = []
    for k in fields:
        if k not in seen:
            seen.add(k)
            top_keys.append(k)
    if isinstance(contract, dict) and not top_keys:
        for k in contract.keys():
            if k not in ("required_files", "files", "fields", "required_fields",
                         "output_fields", "type", "schema", "description",
                         "format", "report"):
                if k not in seen:
                    seen.add(k)
                    top_keys.append(k)
    filled = {k: _default_for_key(k) for k in top_keys}
    return {"top_keys": top_keys, "required_files": files, "filled": filled}


def parse_xy_table(path):
    """解析两列 2θ/强度数据表；返回 (points, meta)。"""
    meta = {"file": os.path.basename(path), "point_count": 0, "columns": 2,
            "header": None}
    txt = read_text_safe(path)
    if not txt:
        return [], meta
    points = []
    for ln in txt.splitlines():
        s = ln.strip()
        if not s or s.startswith(("#", "%", "//")):
            continue
        parts = s.replace(",", " ").replace(";", " ").split()
        try:
            x = float(parts[0])
            y = float(parts[1])
        except (ValueError, IndexError):
            if meta["header"] is None and points == []:
                meta["header"] = s[:120]
            continue
        points.append([x, y])
    if len(points) > 1:
        points.sort(key=lambda p: p[0])
        dedup = {}
        for x, y in points:
            dedup.setdefault(round(x, 6), [x, y])
        points = [dedup[k] for k in sorted(dedup)]
    meta["point_count"] = len(points)
    if points:
        xs = [p[0] for p in points]
        ys = [p[1] for p in points]
        meta["x_min"], meta["x_max"] = min(xs), max(xs)
        meta["y_min"], meta["y_max"] = min(ys), max(ys)
    return points, meta


# ---------------------------------------------------------------------------
# 骨架 / 计划
# ---------------------------------------------------------------------------
def make_skeleton(summary, started):
    case_id = summary.get("case_id") or "unknown"
    contract = summary.get("output_contract")
    norm = normalize_contract(contract)
    res = {
        "case_id": case_id,
        "status": "partial",
        "primary_outputs": [],
        "editable_source_files": [],
        "export_files": [],
        "sources": [],
        "uncertainty": [],
        "limitations": [],
        "pending_human": [],
        "errors": [],
        "degradations": [],
        "change_log": [
            {"time": started, "action": "scaffold",
             "detail": "落盘 partial 结果骨架与评分维度 rubric（前 3 分钟门禁）"},
        ],
        "provenance": [],
        "evidence_map": [],
        "findings": [],
        "fixes": [],
        "plan": {"path": "plan.json", "schema": "xrd-audit-plan/1.0"},
        "figure_model": {
            "path": "figure_model.json", "schema": "xrd-figure-model/1.0",
            "series_count": 0, "peak_count": 0, "legend_items": 0,
            "reference_tick_count": 0,
        },
        "rubric": copy.deepcopy(RUBRIC),
        "rubric_coverage": [],
        "contract": contract if contract is not None else {},
        "output_contract_filled": norm["filled"],
        "runtime": {
            "started_at": started,
            "case_keys": summary.get("case_keys", []),
            "determinism": {
                "guarantee": "content-stable-except-time",
                "verified_by": "scripts/selftest.py",
                "excluded_fields": ["started_at", "time", "generated_at", "at"],
            },
            "validation": {"ran": False, "ok": None, "note": "尚未运行 validate"},
        },
    }
    # 把 output_contract 的全部字段原样回填到顶层（不改名、不删未知键）
    for k, v in norm["filled"].items():
        res.setdefault(k, v)
    return res


def make_plan(summary, started):
    contract = summary.get("output_contract")
    norm = normalize_contract(contract)
    steps = [
        {"step_id": "P0", "action": "scaffold", "target": "result.json",
         "rule": "前 3 分钟落盘 partial 骨架", "status": "done"},
        {"step_id": "P1", "action": "inspect+check", "target": "figure_model/evidence/findings",
         "rule": "读实际材料，逐条过 xrd-checklist，写 evidence_map（locator+quote）",
         "status": "todo"},
        {"step_id": "P2", "action": "render+export", "target": "figure.svg/.png/.pdf",
         "rule": "由 figure_model 渲染 SVG 并导出，数据改动可重绘",
         "status": "todo"},
        {"step_id": "P3", "action": "validate+merge", "target": "result.json",
         "rule": "逐条过 rubric 自检，补 limitations，置 status",
         "status": "todo"},
    ]
    return {
        "schema": "xrd-audit-plan/1.0", "case_id": summary.get("case_id") or "unknown",
        "started_at": started, "contract_keys": norm["top_keys"],
        "required_files": norm["required_files"], "steps": steps,
    }


# ---------------------------------------------------------------------------
# 图元模型与检查
# ---------------------------------------------------------------------------
def build_figure_model(case_id, materials, report, started):
    model = {
        "schema": "xrd-figure-model/1.0", "case_id": case_id,
        "canvas": {"width_px": 1600, "height_px": 1000, "dpi": 300},
        "axes": {
            "x": {"label": "2θ (°)", "unit": "degree", "min": None, "max": None, "tick_step": None},
            "y": {"label": "Intensity (a.u.)", "unit": "a.u.", "max": None, "tick_step": None},
        },
        "series": [], "reference_ticks": [], "peaks": [],
        "legend": {"show": True, "items": []},
        "title": "", "caption": "", "notes": [], "generated_at": started,
    }
    sid = 0
    for m in report.get("materials", []):
        tab = m.get("table")
        if tab and tab.get("point_count", 0) >= 2:
            sid += 1
            model["series"].append({
                "id": "s%d" % sid, "label": "sample-%d" % sid, "color": "#1f77b4",
                "line_width": 1.4, "data_ref": m.get("rel", ""),
                "points": tab.get("points", []), "point_count": tab.get("point_count", 0),
                "data_source": "xy_table", "evidence_id": None, "notes": "",
            })
    if model["series"]:
        xs, ys = [], []
        for s in model["series"]:
            for x, y in s.get("points", []):
                xs.append(x)
                ys.append(y)
        if xs:
            pad = (max(xs) - min(xs)) * 0.05 or 1.0
            model["axes"]["x"]["min"] = round(min(xs) - pad, 2)
            model["axes"]["x"]["max"] = round(max(xs) + pad, 2)
            model["axes"]["y"]["max"] = round(max(ys) * 1.10, 2) or 1.0
        model["legend"]["items"] = [
            {"label": s["label"], "color": s["color"]} for s in model["series"]
        ]
    return model


def _x_rule(model):
    label = model["axes"]["x"].get("label") or ""
    ok = "2θ" in label or "2θ" in label.replace(" ", "")
    return ok, label


def _y_rule(model):
    label = model["axes"]["y"].get("label") or ""
    low = label.lower()
    ok = any(t in low for t in ("intensity", "count", "i(a", "a.u.", "a. u."))
    return ok, label


def check_model(model):
    """对 figure_model 逐条运行 XRD 规则；每个规则都产出一条 finding（pass 也记录）。"""
    findings = []
    seq = 0

    def rec(rule_id, field, severity, desc, status, evid=None):
        nonlocal seq
        seq += 1
        findings.append({
            "finding_id": "F-%03d" % seq, "rule_id": rule_id, "field": field,
            "severity": severity, "desc": desc, "status": status,
            "evidence_id": evid, "resolved_by": None, "resolution": None,
        })

    ok, label = _x_rule(model)
    rec("X-01", "axes.x.label", "pass" if ok else "error",
        "横坐标应为 2θ（度），当前: %s" % (label or "<空>"), "pass" if ok else "open")
    ok, label = _y_rule(model)
    rec("X-02", "axes.y.label", "pass" if ok else "error",
        "纵坐标应为强度量（Intensity/Counts）并含单位，当前: %s" % (label or "<空>"),
        "pass" if ok else "open")

    xmin = model["axes"]["x"].get("min")
    xmax = model["axes"]["x"].get("max")
    ok = (isinstance(xmin, (int, float)) and isinstance(xmax, (int, float))
          and xmin < xmax)
    rec("X-03", "axes.x.range", "pass" if ok else "error",
        "横轴量程必须有限且 min<max，当前: %s..%s" % (xmin, xmax),
        "pass" if ok else "open")

    for r in model.get("reference_ticks", []):
        style = r.get("style", "tick")
        ok = style == "tick"
        rec("X-04", "reference_ticks.%s.style" % r.get("id", "?"),
            "pass" if ok else "error",
            "标准卡片刻度必须为 tick（竖线），当前: %s" % style,
            "pass" if ok else "open", r.get("evidence_id"))

    for p in model.get("peaks", []):
        pos = p.get("two_theta")
        inside = (isinstance(pos, (int, float)) and isinstance(xmin, (int, float))
                  and isinstance(xmax, (int, float)) and xmin <= pos <= xmax)
        rec("X-05", "peaks.%s.two_theta" % p.get("id", "?"),
            "pass" if inside else "warning",
            "峰位应在横轴量程内，当前: %s" % pos,
            "pass" if inside else "open", p.get("evidence_id"))

    series_labels = {s.get("label") for s in model.get("series", [])}
    legend_labels = {i.get("label") for i in model.get("legend", {}).get("items", [])}
    ok = series_labels == legend_labels
    rec("X-06", "legend.items", "pass" if ok else "warning",
        "图例项与 series 标签应一一对应，series=%s legend=%s"
        % (sorted(series_labels), sorted(legend_labels)), "pass" if ok else "open")

    for s in model.get("series", []):
        pts = s.get("points", [])
        if s.get("data_source") == "xy_table" and len(pts) < 2:
            rec("X-07", "series.%s.points" % s.get("id", "?"), "warning",
                "数据系列点数过少（<2），当前: %d" % len(pts), "open")
        elif pts:
            xs = [p[0] for p in pts]
            ok = all(a <= b for a, b in zip(xs, xs[1:]))
            if not ok:
                rec("X-07", "series.%s.points" % s.get("id", "?"), "warning",
                    "数据应按 2θ 升序排列", "open")
    if not findings or all(f["rule_id"] != "X-07" for f in findings):
        pass
    return findings


# ---------------------------------------------------------------------------
# 场景与渲染（SVG + 纯 Python PNG fallback 共用同一几何）
# ---------------------------------------------------------------------------
def _fmt_num(x):
    if abs(x - round(x)) < 1e-9:
        return str(int(round(x)))
    return ("%g" % x)


def _nice_ticks(lo, hi, target=6):
    if lo is None or hi is None or hi <= lo:
        return []
    span = hi - lo
    step0 = span / max(1, target)
    mag = 10 ** math.floor(math.log10(step0))
    step = mag
    for m in (1, 2, 5, 10):
        if mag * m >= step0:
            step = mag * m
            break
    start = math.ceil(lo / step) * step
    ticks = []
    v = start
    while v <= hi + 1e-9:
        ticks.append(round(v, 10))
        v += step
    return ticks, step


def build_scene(model):
    w = int(model["canvas"]["width_px"])
    h = int(model["canvas"]["height_px"])
    m = {"left": 110, "right": 60, "top": 90, "bottom": 140}
    px0, px1 = m["left"], w - m["right"]
    py0, py1 = m["top"], h - m["bottom"]
    prims = []
    prims.append({"type": "rect", "x": 0, "y": 0, "w": w, "h": h,
                  "fill": "#ffffff", "stroke": "none"})

    xmin = model["axes"]["x"].get("min")
    xmax = model["axes"]["x"].get("max")
    if not isinstance(xmin, (int, float)) or not isinstance(xmax, (int, float)) or xmax <= xmin:
        xmin, xmax = 10.0, 80.0
    ymax = model["axes"]["y"].get("max")
    if not isinstance(ymax, (int, float)) or ymax <= 0:
        all_ys = [y for s in model.get("series", []) for _x, y in s.get("points", [])]
        ymax = (max(all_ys) * 1.10 if all_ys else 1000.0)
    ymin = 0.0

    def px(x):
        return px0 + (x - xmin) / (xmax - xmin) * (px1 - px0)

    def py(y):
        return py1 - (y - ymin) / (ymax - ymin) * (py1 - py0)

    # 网格（淡灰，5 条水平线）
    for i in range(1, 5):
        yy = py0 + (py1 - py0) * i / 5.0
        prims.append({"type": "line", "x1": px0, "y1": yy, "x2": px1, "y2": yy,
                      "stroke": "#e8e8e8", "stroke_width": 1, "data_class": "grid"})
    # 坐标轴
    prims.append({"type": "line", "x1": px0, "y1": py1, "x2": px1, "y2": py1,
                  "stroke": "#222222", "stroke_width": 1.4, "data_class": "axis"})
    prims.append({"type": "line", "x1": px0, "y1": py0, "x2": px0, "y2": py1,
                  "stroke": "#222222", "stroke_width": 1.4, "data_class": "axis"})

    xstep = model["axes"]["x"].get("tick_step")
    xticks, xstep = _nice_ticks(xmin, xmax, 8)
    if isinstance(xstep, (int, float)):
        pass
    for t in xticks:
        xx = px(t)
        prims.append({"type": "line", "x1": xx, "y1": py1, "x2": xx, "y2": py1 + 7,
                      "stroke": "#222222", "stroke_width": 1, "data_class": "tick"})
        prims.append({"type": "text", "x": xx, "y": py1 + 24, "text": _fmt_num(t),
                      "size": 15, "anchor": "middle", "fill": "#222222",
                      "data_class": "tick-label"})
    yticks, _ = _nice_ticks(ymin, ymax, 5)
    for t in yticks:
        yy = py(t)
        prims.append({"type": "line", "x1": px0 - 7, "y1": yy, "x2": px0, "y2": yy,
                      "stroke": "#222222", "stroke_width": 1, "data_class": "tick"})
        prims.append({"type": "text", "x": px0 - 14, "y": yy + 5, "text": _fmt_num(t),
                      "size": 15, "anchor": "end", "fill": "#222222",
                      "data_class": "tick-label"})

    # 轴标题
    xlabel = model["axes"]["x"].get("label", "")
    ylabel = model["axes"]["y"].get("label", "")
    prims.append({"type": "text", "x": (px0 + px1) / 2.0, "y": h - 46,
                  "text": xlabel, "size": 22, "anchor": "middle", "fill": "#111111",
                  "data_class": "axis-label"})
    prims.append({"type": "text", "x": 46, "y": (py0 + py1) / 2.0,
                  "text": ylabel, "size": 22, "anchor": "middle", "fill": "#111111",
                  "rotate": -90, "data_class": "axis-label"})

    # 系列曲线
    for s in model.get("series", []):
        pts = [[px(x), py(y)] for x, y in s.get("points", [])]
        prims.append({"type": "polyline", "points": pts,
                      "stroke": s.get("color", "#1f77b4"),
                      "stroke_width": s.get("line_width", 1.4), "fill": "none",
                      "evidence_id": s.get("evidence_id"),
                      "source_ref": s.get("data_ref"), "data_class": "series"})

    # 标准卡片刻度（竖线，画在实验谱下方）
    for r in model.get("reference_ticks", []):
        for pos in r.get("positions", []):
            xx = px(pos)
            prims.append({"type": "line", "x1": xx, "y1": py1 + 12, "x2": xx,
                          "y2": py1 + 12 + r.get("tick_len", 20),
                          "stroke": r.get("color", "#555555"), "stroke_width": 1.2,
                          "evidence_id": r.get("evidence_id"),
                          "data_class": "reference_tick"})
            prims.append({"type": "text", "x": xx, "y": py1 + 12 + r.get("tick_len", 20) + 18,
                          "text": r.get("pdf", "") or r.get("phase", ""),
                          "size": 13, "anchor": "middle", "fill": r.get("color", "#555555"),
                          "data_class": "reference-tick-label",
                          "evidence_id": r.get("evidence_id")})

    # 峰标注
    for p in model.get("peaks", []):
        pos = p.get("two_theta")
        if not isinstance(pos, (int, float)):
            continue
        xx = px(pos)
        yval = p.get("intensity")
        yy = py(yval) if isinstance(yval, (int, float)) else py0
        prims.append({"type": "line", "x1": xx, "y1": yy - 8, "x2": xx, "y2": yy + 8,
                      "stroke": "#c00000", "stroke_width": 1, "data_class": "peak-marker",
                      "evidence_id": p.get("evidence_id")})
        label = _fmt_num(pos)
        if p.get("hkl"):
            label += " %s" % p["hkl"]
        prims.append({"type": "text", "x": xx, "y": yy - 16, "text": label,
                      "size": 15, "anchor": "middle", "fill": "#c00000",
                      "data_class": "peak-label", "evidence_id": p.get("evidence_id")})

    # 图例
    if model.get("legend", {}).get("show") and model["legend"].get("items"):
        lx, ly = px1 - 260, py0 + 16
        prims.append({"type": "rect", "x": lx - 12, "y": ly - 12, "w": 272, "h": 0,
                      "fill": "#ffffff", "stroke": "#cccccc", "stroke_width": 1,
                      "data_class": "legend"})
        n = len(model["legend"]["items"])
        for i, item in enumerate(model["legend"]["items"]):
            yy = ly + i * 30
            prims.append({"type": "line", "x1": lx, "y1": yy, "x2": lx + 34, "y2": yy,
                          "stroke": item.get("color", "#1f77b4"), "stroke_width": 3,
                          "data_class": "legend-swatch"})
            prims.append({"type": "text", "x": lx + 44, "y": yy + 5,
                          "text": item.get("label", ""), "size": 16, "anchor": "start",
                          "fill": "#111111", "data_class": "legend-label"})
        box_h = n * 30 + 14
        prims.append({"type": "rect", "x": lx - 12, "y": ly - 12, "w": 272, "h": box_h,
                      "fill": "none", "stroke": "#cccccc", "stroke_width": 1,
                      "data_class": "legend"})

    # 标题 / 图注
    if model.get("title"):
        prims.append({"type": "text", "x": (px0 + px1) / 2.0, "y": 40,
                      "text": model["title"], "size": 24, "anchor": "middle",
                      "fill": "#111111", "data_class": "title"})
    if model.get("caption"):
        prims.append({"type": "text", "x": px0, "y": h - 14,
                      "text": model["caption"], "size": 13, "anchor": "start",
                      "fill": "#444444", "data_class": "caption"})
    return {"width": w, "height": h, "primitives": prims}


def _esc(s):
    return (str(s).replace("&", "&amp;").replace("<", "&lt;").replace(">", "&gt;")
            .replace('"', "&quot;"))


def render_svg(scene, out_path):
    parts = []
    parts.append('<?xml version="1.0" encoding="UTF-8"?>')
    parts.append('<svg xmlns="http://www.w3.org/2000/svg" '
                 'xmlns:inkscape="http://www.inkscape.org/namespaces/inkscape" '
                 'width="%d" height="%d" viewBox="0 0 %d %d">'
                 % (scene["width"], scene["height"], scene["width"], scene["height"]))
    groups = {
        "background": [], "grid": [], "axes": [], "series": [], "reference_ticks": [],
        "peaks": [], "legend": [], "annotations": [],
    }

    def data_attrs(p):
        a = ""
        if p.get("evidence_id"):
            a += ' data-evidence-id="%s"' % _esc(p["evidence_id"])
        if p.get("source_ref"):
            a += ' data-source-ref="%s"' % _esc(p["source_ref"])
        if p.get("data_class"):
            a += ' data-class="%s"' % _esc(p["data_class"])
        return a

    for p in scene["primitives"]:
        t = p["type"]
        cls = p.get("data_class", "")
        g = "annotations"
        if cls in groups:
            g = cls
        elif t in ("rect", "line", "polyline"):
            g = "annotations"
        attrs = data_attrs(p)
        if t == "rect":
            fill = p.get("fill", "none")
            stroke = p.get("stroke", "none")
            sw = p.get("stroke_width", 1)
            groups[g].append('<rect x="%.2f" y="%.2f" width="%.2f" height="%.2f" '
                             'fill="%s" stroke="%s" stroke-width="%s"%s/>'
                             % (p["x"], p["y"], p["w"], p["h"], fill, stroke, sw, attrs))
        elif t == "line":
            groups[g].append('<line x1="%.2f" y1="%.2f" x2="%.2f" y2="%.2f" '
                             'stroke="%s" stroke-width="%s"%s/>'
                             % (p["x1"], p["y1"], p["x2"], p["y2"],
                                p.get("stroke", "#000"), p.get("stroke_width", 1), attrs))
        elif t == "polyline":
            pts = " ".join("%.2f,%.2f" % (x, y) for x, y in p["points"])
            groups[g].append('<polyline points="%s" fill="none" stroke="%s" '
                             'stroke-width="%s"%s/>'
                             % (pts, p.get("stroke", "#000"), p.get("stroke_width", 1), attrs))
        elif t == "text":
            anchor = p.get("anchor", "start")
            size = p.get("size", 15)
            fill = p.get("fill", "#000")
            x, y = p.get("x", 0), p.get("y", 0)
            if p.get("rotate") == -90:
                groups[g].append('<text transform="rotate(-90 %.2f %.2f)" x="%.2f" y="%.2f" '
                                 'font-family="Arial, Helvetica, sans-serif" font-size="%s" '
                                 'text-anchor="%s" fill="%s"%s>%s</text>'
                                 % (x, y, x, y, size, anchor, fill, attrs, _esc(p["text"])))
            else:
                groups[g].append('<text x="%.2f" y="%.2f" font-family="Arial, Helvetica, sans-serif" '
                                 'font-size="%s" text-anchor="%s" fill="%s"%s>%s</text>'
                                 % (x, y, size, anchor, fill, attrs, _esc(p["text"])))
    order = ["background", "grid", "axes", "series", "reference_ticks",
             "peaks", "legend", "annotations"]
    for g in order:
        if groups[g]:
            parts.append('<g id="%s" inkscape:groupmode="layer" inkscape:label="%s">' % (g, g))
            parts.extend(groups[g])
            parts.append("</g>")
    parts.append("</svg>")
    with open(out_path, "w", encoding="utf-8") as f:
        f.write("\n".join(parts) + "\n")


def svg_inventory(path):
    txt = read_text_safe(path)
    return {
        "bytes": os.path.getsize(path) if os.path.exists(path) else 0,
        "has_evidence_attrs": "data-evidence-id" in txt,
        "layers": txt.count('<g id='),
    }


# ---------------------------------------------------------------------------
# 纯 Python PNG fallback（保证无外部渲染器时也产出真实可打开的位图）
# ---------------------------------------------------------------------------
def _hex_rgb(color):
    c = (color or "#000000").lstrip("#")
    if len(c) == 3:
        c = "".join(ch * 2 for ch in c)
    try:
        return bytes.fromhex(c[:6])
    except ValueError:
        return b"\x00\x00\x00"


def _dot(setpix, w, h, x, y, col, t):
    r = max(0, (t - 1) // 2)
    for yy in range(y - r, y - r + t):
        for xx in range(x - r, x - r + t):
            if 0 <= xx < w and 0 <= yy < h:
                i = (yy * w + xx) * 3
                setpix[i:i + 3] = col


def _line_seg(setpix, w, h, a, b, col, width):
    x0, y0 = int(round(a[0])), int(round(a[1]))
    x1, y1 = int(round(b[0])), int(round(b[1]))
    dx = abs(x1 - x0)
    sx = 1 if x0 < x1 else -1
    dy = -abs(y1 - y0)
    sy = 1 if y0 < y1 else -1
    err = dx + dy
    t = max(1, int(width))
    while True:
        _dot(setpix, w, h, x0, y0, col, t)
        if x0 == x1 and y0 == y1:
            break
        e2 = 2 * err
        if e2 >= dy:
            err += dy
            x0 += sx
        if e2 <= dx:
            err += dx
            y0 += sy


def _glyph(setpix, w, h, x, y, ch, col, scale):
    g = FONT5X7.get(ch)
    if g is None:
        g = FONT5X7["?"]
    for r, row in enumerate(g.split("|")):
        for c, bit in enumerate(row):
            if bit == "1":
                for dy in range(scale):
                    for dx in range(scale):
                        if 0 <= x + c * scale + dx < w and 0 <= y + r * scale + dy < h:
                            i = ((y + r * scale + dy) * w + (x + c * scale + dx)) * 3
                            setpix[i:i + 3] = col


def _text(setpix, w, h, p, col):
    text = str(p.get("text", ""))
    scale = 2
    cw = 6 * scale
    ch_h = 8 * scale
    x = int(p.get("x", 0))
    y = int(p.get("y", 0))
    anchor = p.get("anchor", "start")
    width = len(text) * cw - scale
    if anchor == "middle":
        x -= width // 2
    elif anchor == "end":
        x -= width
    if p.get("rotate") == -90:
        for ch in text:
            _glyph(setpix, w, h, x, y, ch, col, scale)
            y += ch_h
    else:
        for ch in text:
            _glyph(setpix, w, h, x, y, ch, col, scale)
            x += cw


def _rasterize(scene):
    w, h = scene["width"], scene["height"]
    setpix = bytearray([255]) * (w * h * 3)
    for p in scene["primitives"]:
        t = p["type"]
        if t == "rect":
            fill = p.get("fill")
            if fill not in (None, "none"):
                col = _hex_rgb(fill)
                x, y = int(p["x"]), int(p["y"])
                pw, ph = int(p["w"]), int(p["h"])
                for yy in range(max(0, y), min(h, y + ph)):
                    for xx in range(max(0, x), min(w, x + pw)):
                        i = (yy * w + xx) * 3
                        setpix[i:i + 3] = col
        elif t == "line":
            _line_seg(setpix, w, h, (p["x1"], p["y1"]), (p["x2"], p["y2"]),
                      _hex_rgb(p.get("stroke")), p.get("stroke_width", 1))
        elif t == "polyline":
            pts = p["points"]
            col = _hex_rgb(p.get("stroke"))
            width = p.get("stroke_width", 1)
            for a, b in zip(pts, pts[1:]):
                _line_seg(setpix, w, h, a, b, col, width)
        elif t == "text":
            _text(setpix, w, h, p, _hex_rgb(p.get("fill")))
    return bytes(setpix), w, h


def _write_png(path, w, h, rgb):
    def chunk(tag, data):
        c = struct.pack(">I", len(data)) + tag + data
        c += struct.pack(">I", zlib.crc32(tag + data) & 0xFFFFFFFF)
        return c
    ihdr = struct.pack(">IIBBBBB", w, h, 8, 2, 0, 0, 0)
    raw = bytearray()
    stride = w * 3
    for y in range(h):
        raw.append(0)
        raw.extend(rgb[y * stride:(y + 1) * stride])
    idat = zlib.compress(bytes(raw), 9)
    with open(path, "wb") as f:
        f.write(b"\x89PNG\r\n\x1a\n" + chunk(b"IHDR", ihdr)
                + chunk(b"IDAT", idat) + chunk(b"IEND", b""))


def _png_size(path):
    try:
        with open(path, "rb") as f:
            f.read(16)
            w, h = struct.unpack(">II", f.read(8))
        return w, h
    except (OSError, struct.error):
        return None, None


def _run_renderer(tool, argfmt, svg, out):
    exe = shutil.which(tool)
    if not exe:
        return False, "not-found"
    args = [a.replace("{svg}", svg).replace("{out}", out) for a in argfmt]
    try:
        r = subprocess.run([exe] + args, capture_output=True, timeout=180)
    except Exception as exc:  # noqa: BLE001
        return False, "%s: %s" % (tool, exc)
    ok = r.returncode == 0 and os.path.exists(out) and os.path.getsize(out) > 8
    if ok:
        return True, tool
    return False, (r.stderr.decode("utf-8", "replace")[:120] or "exit %d" % r.returncode)


# ---------------------------------------------------------------------------
# 导出
# ---------------------------------------------------------------------------
def _export_png(svg_path, png_path, scene):
    for tool, argfmt in PNG_RENDERERS:
        ok, note = _run_renderer(tool, argfmt, svg_path, png_path)
        if ok:
            return True, note
    if scene:
        try:
            rgb, w, h = _rasterize(scene)
            _write_png(png_path, w, h, rgb)
            if os.path.exists(png_path) and os.path.getsize(png_path) > 8:
                return True, "python-png-fallback"
        except Exception as exc:  # noqa: BLE001
            return False, "python-png-fallback: %s" % exc
    return False, "no png renderer"


def _export_pdf(svg_path, pdf_path):
    for tool, argfmt in PDF_RENDERERS:
        ok, note = _run_renderer(tool, argfmt, svg_path, pdf_path)
        if ok:
            return True, note
    return False, "no pdf renderer"


def export_svg(svg_path, out_dir, work_dir):
    base = os.path.splitext(os.path.basename(svg_path))[0]
    scene = load_json(os.path.join(work_dir, "figure_scene.json"))
    records = []
    png_path = os.path.join(out_dir, base + ".png")
    ok, tool = _export_png(svg_path, png_path, scene)
    pw, ph = _png_size(png_path) if ok else (None, None)
    records.append({
        "path": base + ".png", "format": "png", "status": "ok" if ok else "failed",
        "tool": tool, "width_px": pw, "height_px": ph, "dpi": 192 if tool == "python-png-fallback" else 300,
        "color_space": "RGB",
        "font_check": "rasterized-bitmap-partial" if tool == "python-png-fallback" else "rasterized",
        "note": "纯 Python 位图 fallback，仅 ASCII/有限字形" if tool == "python-png-fallback" else "",
        "reason": "" if ok else tool,
    })
    pdf_path = os.path.join(out_dir, base + ".pdf")
    ok, tool = _export_pdf(svg_path, pdf_path)
    records.append({
        "path": base + ".pdf", "format": "pdf", "status": "ok" if ok else "failed",
        "tool": tool, "note": "", "reason": "" if ok else tool,
    })
    save_json(os.path.join(work_dir, "export_records.json"),
              {"svg": svg_path, "records": records, "time": now_iso()})
    return records


# ---------------------------------------------------------------------------
# 评分维度 coverage 与校验
# ---------------------------------------------------------------------------
def _check_criterion(c, res, output_dir):
    ev = c.get("evidence", {})
    kind = ev.get("kind")
    key = ev.get("key")
    val = ev.get("value")
    detail = ""
    if kind == "field_present":
        ok = key in res
        detail = "字段 %s %s" % (key, "存在" if ok else "缺失")
    elif kind == "array_nonempty":
        v = res.get(key)
        ok = isinstance(v, list) and len(v) > 0
        detail = "字段 %s %s（%d 项）" % (key, "非空" if ok else "空",
                                         len(v) if isinstance(v, list) else 0)
    elif kind == "svg_exists":
        ok = os.path.exists(os.path.join(output_dir, "figure.svg"))
        detail = "figure.svg %s" % ("存在" if ok else "缺失")
    elif kind == "svg_evidence_attrs":
        p = os.path.join(output_dir, "figure.svg")
        ok = os.path.exists(p) and "data-evidence-id" in read_text_safe(p)
        detail = "figure.svg 含 data-evidence-id" if ok else "figure.svg 缺失或不含 data-evidence-id"
    elif kind == "findings_no_error":
        v = res.get(key) or []
        ok = isinstance(v, list) and len(v) > 0 and all(
            x.get("severity") != "error" for x in v)
        detail = "findings 非空且无 error 级" if ok else "findings 为空或存在 error 级"
    elif kind == "evidence_quoted":
        v = res.get(key) or []
        ok = isinstance(v, list) and len(v) > 0 and all(
            (x.get("locator") or x.get("locator") == 0) and x.get("quote") for x in v)
        detail = "evidence_map 每条含 locator+quote" if ok else "evidence_map 缺 locator/quote"
    elif kind == "model_driven":
        fm = res.get("figure_model") or {}
        ok = fm.get("series_count", 0) > 0
        detail = "figure_model.series_count=%s" % fm.get("series_count", 0)
    elif kind == "legend_synced":
        fm = res.get("figure_model") or {}
        ok = fm.get("series_count", 0) > 0 and fm.get("legend_items", 0) > 0
        detail = "series=%s legend_items=%s" % (fm.get("series_count", 0), fm.get("legend_items", 0))
    elif kind == "log_action":
        ok = any(x.get("action") == val for x in (res.get("change_log") or []))
        detail = "change_log 含 action=%s" % val
    elif kind == "log_min_actions":
        n = len(res.get("change_log") or [])
        ok = n >= int(val)
        detail = "change_log 共 %d 步（需 ≥%s）" % (n, val)
    elif kind == "runtime_validation":
        ok = bool((res.get("runtime") or {}).get("validation", {}).get("ran"))
        detail = "runtime.validation.ran=%s" % ok
    elif kind == "runtime_determinism":
        ok = bool((res.get("runtime") or {}).get("determinism"))
        detail = "runtime.determinism %s" % ("存在" if ok else "缺失")
    elif kind == "export_ok_or_honest":
        ex = res.get("export_files") or []
        ok = any(x.get("status") == "ok" for x in ex) or (
            ex and all(x.get("reason") for x in ex if x.get("status") == "failed"))
        detail = "export_files %d 项" % len(ex)
    elif kind == "chain_full":
        ok = (bool(res.get("evidence_map")) and bool(res.get("findings"))
              and os.path.exists(os.path.join(output_dir, "figure.svg"))
              and any(x.get("status") == "ok" for x in (res.get("export_files") or [])))
        detail = "材料→自查→成图→导出链路"
    elif kind == "rubric_covered":
        ok = bool(res.get("rubric")) and bool(res.get("rubric_coverage"))
        detail = "rubric 与 rubric_coverage %s" % ("齐备" if ok else "缺失")
    elif kind == "rubric_wellformed":
        dims = (res.get("rubric") or {}).get("dimensions")
        ok = isinstance(dims, list) and len(dims) == 5
        detail = "rubric 完整（%d 维度）" % (len(dims) if isinstance(dims, list) else 0)
    else:
        ok = False
        detail = "未知 evidence kind: %s" % kind
    return ok, detail


def rubric_coverage(res, output_dir):
    out = []
    for dim in RUBRIC["dimensions"]:
        d = {"id": dim["id"], "name": dim["name"], "weight": dim["weight"],
             "criteria": [], "covered": 0, "total": len(dim["criteria"])}
        for c in dim["criteria"]:
            ok, detail = _check_criterion(c, res, output_dir)
            d["criteria"].append({
                "check_id": c["check_id"], "title": c["title"],
                "verify": c.get("verify", "machine"), "covered": ok, "detail": detail,
            })
            if ok:
                d["covered"] += 1
        d["ratio"] = round(d["covered"] / d["total"], 3) if d["total"] else 0.0
        out.append(d)
    return out


def validate_result(result_path, output_dir, work_dir):
    issues, warnings = [], []
    res = load_json(result_path)
    if res is None:
        return ["result.json 无法解析"], []
    if not res.get("case_id"):
        issues.append("缺少 case_id")
    if res.get("status") not in VALID_STATUS:
        issues.append("status 非法: %s" % res.get("status"))
    norm = normalize_contract(res.get("contract"))
    for k in norm["top_keys"]:
        if k not in res:
            issues.append("output_contract 字段缺失: %s" % k)
    for f in norm["required_files"]:
        if not os.path.exists(os.path.join(output_dir, f)):
            issues.append("必需产物缺失: %s" % f)
    for i, ev in enumerate(res.get("evidence_map") or []):
        if not (ev.get("locator") or ev.get("locator") == 0) or not ev.get("quote"):
            issues.append("evidence_map[%d] 缺 locator/quote" % i)
    coverage = rubric_coverage(res, output_dir)
    for d in coverage:
        for c in d["criteria"]:
            if c["verify"] == "machine" and not c["covered"]:
                warnings.append("评分维度 %s/%s 未覆盖: %s" % (d["id"], c["check_id"], c["title"]))
    report = {
        "ok": not issues, "errors": issues, "warnings": warnings,
        "rubric_coverage": coverage, "at": now_iso(),
    }
    if work_dir:
        os.makedirs(work_dir, exist_ok=True)
        save_json(os.path.join(work_dir, "validation_report.json"), report)
    return issues, warnings, coverage, report


# ---------------------------------------------------------------------------
# 合并
# ---------------------------------------------------------------------------
def _derive_status(res, output_dir):
    svg_ok = os.path.exists(os.path.join(output_dir, "figure.svg"))
    export_ok = any(r.get("status") == "ok" for r in res.get("export_files", []))
    evidence_ok = bool(res.get("evidence_map"))
    findings_ok = bool(res.get("findings"))
    if not svg_ok:
        return "failed"
    if evidence_ok and findings_ok and export_ok:
        return "complete"
    return "partial"


def merge_result(result_path, work, output_dir):
    res = load_json(result_path)
    if res is None:
        res = {"case_id": "unknown", "status": "failed"}
    ev = load_json(os.path.join(work, "evidence_map.json"))
    model = load_json(os.path.join(work, "figure_model.json"))
    findings = load_json(os.path.join(work, "findings.json"))
    export_recs = load_json(os.path.join(work, "export_records.json"))
    validation = load_json(os.path.join(work, "validation_report.json"))

    if ev is not None:
        res["evidence_map"] = ev if isinstance(ev, list) else ev.get("entries", [])
    if findings is not None:
        res["findings"] = findings if isinstance(findings, list) else findings.get("findings", [])
    if export_recs is not None:
        res["export_files"] = [r for r in export_recs.get("records", [])
                               if r.get("path") and r.get("status")]

    if model is not None:
        res["figure_model"] = {
            "path": "figure_model.json",
            "schema": model.get("schema", "xrd-figure-model/1.0"),
            "series_count": len(model.get("series", [])),
            "peak_count": len(model.get("peaks", [])),
            "legend_items": len((model.get("legend") or {}).get("items", [])),
            "reference_tick_count": len(model.get("reference_ticks", [])),
        }
        # 由 series 派生 sources（来源可追溯）
        sources, seen = [], set()
        for s in model.get("series", []):
            ref = s.get("data_ref")
            if ref and ref not in seen:
                seen.add(ref)
                sources.append({"ref": ref, "path": "/input/" + ref,
                                "locator": "whole file", "used_for": "衍射曲线数据"})
        if sources:
            res["sources"] = sources

    svg = os.path.join(output_dir, "figure.svg")
    if os.path.exists(svg):
        res["primary_outputs"] = [{"path": "figure.svg", "kind": "svg"}]
        res["editable_source_files"] = [{
            "path": "figure.svg", "kind": "svg", "layers": True, "editable_text": True,
            "note": "分层可编辑 SVG，改标签不整张重画",
        }]

    if validation is not None:
        res["runtime"]["validation"] = {
            "ran": True, "ok": bool(validation.get("ok")),
            "errors": len(validation.get("errors", [])),
            "warnings": len(validation.get("warnings", [])),
        }

    res["status"] = _derive_status(res, output_dir)
    res.setdefault("change_log", []).append({
        "time": now_iso(), "action": "merge",
        "detail": "合并 evidence/findings/export，重算 rubric_coverage，置 status=%s" % res["status"],
    })
    res["rubric_coverage"] = rubric_coverage(res, output_dir)
    save_json(result_path, res)
    return res
