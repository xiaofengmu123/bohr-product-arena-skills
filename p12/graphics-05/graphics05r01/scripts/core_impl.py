#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""core_impl.py — XRD 图稿自查与修复的核心实现（纯 Python 标准库）。

职责：
  - 发现/解析输入（case.json、task.md、PDF、数据表、图稿）
  - XRD 领域自查（轴/单位、Bragg 一致性、hkl、图例、叠图、导出）
  - 从 figure_spec.json 渲染可编辑 SVG，并降级渲染 PNG/PDF
  - 导出、校验、合并 result.json

外部工具（pdftotext、rsvg-convert、inkscape、magick、cairosvg）经 subprocess/import
可选调用；全部缺省时仍能用标准库完成 SVG 渲染与 PNG/PDF 降级导出。
"""
import json
import math
import os
import re
import shutil
import struct
import subprocess
import zlib
from datetime import datetime, timezone
from xml.etree import ElementTree as ET

MAX_FILE_BYTES = 2 * 1024 * 1024
CU_KA_WAVELENGTH = 1.5406  # angstrom, Cu Kα1/Kα2 常用加权值
MATERIAL_EXTS = {".pdf", ".png", ".jpg", ".jpeg", ".tif", ".tiff", ".csv",
                 ".txt", ".md", ".json", ".svg", ".xlsx", ".xls"}
TICK_CANDIDATES = (2, 5, 10, 20, 50, 1, 2.5)


# --------------------------------------------------------------------------- #
# 基础工具
# --------------------------------------------------------------------------- #
def now_iso():
    return datetime.now(timezone.utc).astimezone().isoformat(timespec="seconds")


def save_json(path, obj):
    os.makedirs(os.path.dirname(os.path.abspath(path)) or ".", exist_ok=True)
    with open(path, "w", encoding="utf-8") as f:
        json.dump(obj, f, ensure_ascii=False, indent=2)
    return path


def load_json(path):
    if not path or not os.path.exists(path):
        return None
    try:
        raw = open(path, "rb").read()
    except OSError:
        return None
    for enc in ("utf-8-sig", "utf-8", "gb18030", "latin-1"):
        try:
            return json.loads(raw.decode(enc))
        except (UnicodeDecodeError, json.JSONDecodeError):
            continue
    return None


def read_text(path, max_bytes=MAX_FILE_BYTES):
    if not os.path.exists(path):
        return "", "missing"
    try:
        size = os.path.getsize(path)
        if size > max_bytes:
            return "", "too_large(%dB)" % size
        raw = open(path, "rb").read()
    except OSError as e:
        return "", "read_error(%s)" % e
    for enc in ("utf-8-sig", "utf-8", "gb18030", "latin-1"):
        try:
            return raw.decode(enc), "ok"
        except UnicodeDecodeError:
            continue
    return raw.decode("latin-1", errors="replace"), "decoded_latin1"


def _num(s):
    """把 '31.7°'、'd=2.87 Å'、'25.3' 之类的字符串解析为浮点数，失败返回 None。"""
    if s is None:
        return None
    if isinstance(s, (int, float)):
        return float(s)
    m = re.search(r"[-+]?\d+(?:\.\d+)?(?:[eE][-+]?\d+)?", str(s))
    return float(m.group(0)) if m else None


# --------------------------------------------------------------------------- #
# 输入发现与骨架
# --------------------------------------------------------------------------- #
def discover_inputs(inp):
    case_path, task_path, materials, warnings = None, None, [], []
    if not os.path.isdir(inp):
        warnings.append("输入目录不存在: %s" % inp)
        return case_path, task_path, materials, warnings
    for root, dirs, files in os.walk(inp):
        dirs[:] = [d for d in dirs if not d.startswith(".")]
        for fn in files:
            full = os.path.join(root, fn)
            low = fn.lower()
            if low == "case.json":
                case_path = full
            elif low == "task.md":
                task_path = full
            elif low.endswith(tuple(sorted(MATERIAL_EXTS))):
                try:
                    if os.path.getsize(full) > MAX_FILE_BYTES:
                        warnings.append("材料超限跳过: %s" % full)
                        continue
                except OSError:
                    continue
                materials.append(full)
    materials.sort()
    return case_path, task_path, materials, warnings


def scan_cases_and_tasks(case_path, task_path):
    case = load_json(case_path) if case_path else None
    case_id = "unknown"
    title = ""
    contract = {}
    if isinstance(case, dict):
        case_id = str(case.get("case_id") or case.get("id") or case.get("challenge_id")
                      or case.get("name") or "unknown")
        # 兼容多种契约字段位置
        for key in ("output_contract", "outputs", "contract", "output_manifest"):
            v = case.get(key)
            if isinstance(v, dict) and v:
                contract = v
                break
        title = str(case.get("title") or case.get("name") or "")
    task = load_json(task_path) if task_path and task_path.lower().endswith(".json") else None
    if isinstance(task, dict) and not title:
        title = str(task.get("title") or task.get("name") or "")
    if not title and task_path:
        text, _ = read_text(task_path, 200_000)
        m = re.search(r"^#\s*(.+)$", text, re.M)
        if m:
            title = m.group(1).strip()
    return {
        "case_id": case_id,
        "title": title,
        "contract": contract,
        "case_keys": sorted(contract.keys()) if isinstance(contract, dict) else [],
        "case_path": case_path,
        "task_path": task_path,
    }


def _echo_contract(contract):
    out = {}
    if isinstance(contract, dict):
        for k in contract:
            out[k] = None
    return out


def make_skeleton(summary, started):
    contract = summary.get("contract") or {}
    return {
        "case_id": summary.get("case_id", "unknown"),
        "status": "partial",
        "task": {"title": summary.get("title", "")},
        "output_contract": _echo_contract(contract),
        "primary_outputs": [],
        "editable_source_files": [],
        "export_files": [],
        "audit": {"checks_run": 0, "issues_found": 0, "issues_fixed": 0,
                  "open_issues": 0, "rules": []},
        "repair_ledger": [],
        "provenance": [],
        "evidence_map": [],
        "sources": [],
        "uncertainty": [],
        "pending_human": [],
        "errors": [],
        "degradations": [],
        "change_log": [{"time": started, "action": "scaffold",
                        "detail": "partial 骨架落盘"}],
        "runtime": {"started_at": started, "case_keys": summary.get("case_keys", [])},
    }


def extract_pdf_text(pdf, work):
    """用 pdftotext 抽取 PDF 文本；失败返回空 dict 与说明。"""
    pages = {}
    note = ""
    for exe in ("pdftotext", "pdftotext.exe"):
        exe_path = shutil.which(exe)
        if not exe_path:
            continue
        try:
            proc = subprocess.run([exe_path, "-layout", pdf, "-"],
                                  capture_output=True, timeout=120)
        except (OSError, subprocess.TimeoutExpired) as e:
            note = "pdftotext 运行失败: %s" % e
            continue
        if proc.returncode == 0 and proc.stdout:
            text = proc.stdout.decode("utf-8", errors="replace")
            pages["1"] = text
            note = "pdftotext -layout 抽取成功（单页合并）"
            return pages, note
        note = "pdftotext 退出码 %s" % proc.returncode
    if not pages:
        note = "无 pdftotext 或未取到文本层；需 OCR（pdftoppm/OCR）并标注"
    return pages, note


# --------------------------------------------------------------------------- #
# XRD 自查
# --------------------------------------------------------------------------- #
def bragg_d(two_theta_deg, wavelength=CU_KA_WAVELENGTH, n=1):
    """nλ=2d sinθ → d(Å)。"""
    t = two_theta_deg / 2.0
    return n * wavelength / (2.0 * math.sin(math.radians(t))) if t > 0 else None


def _find_curve_peak(sample, two_theta, tol=0.5):
    """在样本数据中找 2θ 附近的局部极大值，返回 (2θ, 强度) 或 None。"""
    data = sample.get("data") or []
    if not data:
        return None
    best = None
    for x, y in data:
        try:
            x = float(x)
            y = float(y)
        except (TypeError, ValueError):
            continue
        if abs(x - two_theta) <= tol:
            if best is None or y > best[1]:
                best = (x, y)
    return best


def _evidence(id_prefix, claim_kind, claim, subject, observed_value, basis,
              locator, quote, rule, reference, required_value, verdict,
              action, confidence, maps_to, notes=""):
    return {
        "id": id_prefix,
        "claim_kind": claim_kind,
        "claim": claim,
        "subject": subject,
        "status": verdict,
        "observed": {"value": observed_value, "basis": basis,
                     "locator": locator, "quote": quote},
        "required": {"rule": rule, "reference": reference,
                     "value": required_value, "basis": "standard"},
        "decision": {"verdict": verdict, "action": action,
                     "confidence": confidence, "reason": ""},
        "maps_to": list(maps_to) if maps_to else [],
        "notes": notes,
    }


def audit_spec(spec):
    """按 xrd-check-rules.md 逐条核查，返回 (summary, issues, machine_evidence)。"""
    spec = spec or {}
    meta = spec.get("meta") or {}
    samples = spec.get("samples") or []
    refs = spec.get("reference_cards") or []
    peak_labels = spec.get("peak_labels") or []
    legend = spec.get("legend") or []
    issues = []
    machine_evidence = []
    rules_touched = set()
    n = 0

    def add(rule_id, severity, claim, subject, observed_value, basis, locator,
            quote, required_value, verdict, action, confidence, maps_to,
            notes="", claim_kind="check"):
        nonlocal n
        n += 1
        eid = "ev_aud_%03d" % n
        issues.append({"id": "iss_%03d" % n, "rule_id": rule_id, "severity": severity,
                       "claim": claim, "subject": subject, "evidence_id": eid,
                       "action": action})
        machine_evidence.append(_evidence(
            eid, claim_kind, claim, subject, observed_value, basis, locator, quote,
            rule_id, "xrd-check-rules.md", required_value, verdict, action,
            confidence, maps_to, notes))
        rules_touched.add(rule_id)
        return eid

    loc = {"file": "figure_spec.json", "anchor": "spec"}
    wavelength = float(meta.get("wavelength_angstrom") or CU_KA_WAVELENGTH)

    # A 轴与单位
    xl = meta.get("x_label")
    if not xl or "2" not in str(xl) or "θ" not in str(xl) and "theta" not in str(xl).lower():
        add("A1", "error", "x 轴标题缺失或非衍射角写法", "meta.x_label",
            str(xl), "text", loc, str(xl) or "(缺失)", "2θ (°)",
            "confirmed", "relabel", 1.0, ["axis_x"],
            notes="应为 2θ (°) 或 2 Theta (degree)")
    else:
        rules_touched.add("A1")
    yl = meta.get("y_label")
    if not yl or "intensity" not in str(yl).lower():
        add("A2", "error", "y 轴标题缺失或非强度写法", "meta.y_label",
            str(yl), "text", loc, str(yl) or "(缺失)", "Intensity (a.u.)",
            "confirmed", "relabel", 1.0, ["axis_y"])
    else:
        rules_touched.add("A2")
    xmin, xmax = _num(meta.get("x_min")), _num(meta.get("x_max"))
    if xmin is None or xmax is None or xmax <= xmin:
        add("A3", "error", "2θ 范围缺失或非法", "meta.x_min/x_max",
            "%s/%s" % (meta.get("x_min"), meta.get("x_max")), "measurement", loc,
            "x_min=%s x_max=%s" % (meta.get("x_min"), meta.get("x_max")),
            "5–90°", "confirmed", "redraw", 1.0, ["axis_x"])
    else:
        rules_touched.add("A3")

    # B 峰与标注
    for pk in peak_labels:
        pid = pk.get("id") or "pk"
        tt = _num(pk.get("2theta"))
        d = _num(pk.get("d"))
        if tt is None:
            add("B1", "error", "峰 %s 缺 2θ 位置" % pid, pid, pk.get("2theta"),
                "measurement", loc, str(pk.get("2theta") or ""), "数值",
                "confirmed", "relabel", 1.0, [pid])
            continue
        rules_touched.add("B1")
        curve = next((s for s in samples if s.get("id") == pk.get("curve")), None)
        if curve is not None:
            peak = _find_curve_peak(curve, tt)
            if peak is not None and abs(peak[0] - tt) > 0.05:
                add("B1", "error", "标注峰位与曲线峰位不一致", pid, "%s vs %s" % (tt, peak[0]),
                    "measurement", loc, "label=%.2f curve=%.2f" % (tt, peak[0]),
                    "±0.05°", "confirmed", "relabel", 0.9, [pid])
        if d is not None:
            d_calc = bragg_d(tt, wavelength)
            if d_calc is not None and abs(d - d_calc) / d_calc > 0.01:
                add("B2", "error", "d 值与 2θ 不满足 Bragg 方程", pid,
                    "d=%.4f 计算=%.4f" % (d, d_calc), "measurement", loc,
                    "2θ=%.3f d=%.4f" % (tt, d), "d=%.4f（λ=%.4f Å）" % (d_calc, wavelength),
                    "confirmed", "relabel", 0.95, [pid])
            else:
                rules_touched.add("B2")
        else:
            add("B2", "info", "峰 %s 未标注 d 值" % pid, pid, None, "not_reported",
                loc, "", "d(Å)", "not_reported", "flag", 0.5, [pid])
    if not peak_labels:
        add("B1", "warning", "spec 未提供峰标注清单", "peak_labels", None,
            "not_reported", loc, "", "峰标注列表", "not_reported", "flag", 0.5,
            ["peak_labels"], notes="材料无峰标注则显式写 not_reported")

    # B4 负强度
    neg = []
    for s in samples:
        for x, y in (s.get("data") or []):
            try:
                if float(y) < 0:
                    neg.append((s.get("id"), x, y))
            except (TypeError, ValueError):
                pass
    if neg:
        add("B4", "error", "衍射强度出现负值", "samples", "负值点 %d 个" % len(neg),
            "measurement", loc, json.dumps(neg[:5], ensure_ascii=False),
            "强度≥0", "confirmed", "redraw", 1.0, [s[0] for s in neg])
    else:
        rules_touched.add("B4")

    # C 物相与标准卡
    if refs:
        rules_touched.add("C1")
        sample_colors = {s.get("color") for s in samples if s.get("color")}
        for r in refs:
            if not r.get("pdf_no"):
                add("C1", "warning", "参考卡 %s 缺 PDF/JCPDS 号" % r.get("id"), r.get("id"),
                    r.get("pdf_no"), "not_reported", loc, "", "PDF#xx-xxxx",
                    "not_reported", "flag", 0.7, [r.get("id")])
            if r.get("color") in sample_colors and r.get("color"):
                add("C2", "warning", "卡线颜色与样品曲线混淆", r.get("id"),
                    r.get("color"), "measurement", loc, "color=%s" % r.get("color"),
                    "独立配色", "confirmed", "recolor", 0.8, [r.get("id")])
    elif peak_labels and any(p.get("phase") for p in peak_labels):
        add("C1", "warning", "有物相标注但无参考卡清单", "reference_cards", None,
            "not_reported", loc, "", "PDF 卡线清单", "not_reported", "flag", 0.5,
            ["reference_cards"])

    # D3 图例一致
    if legend:
        for item in legend:
            cid = item.get("curve")
            curve = next((s for s in samples if s.get("id") == cid), None)
            if curve is None:
                add("D3", "error", "图例指向不存在的曲线", cid, cid, "text", loc,
                    str(item), "curve id", "confirmed", "recolor", 1.0, [cid])
            elif curve.get("color") and item.get("color") and curve["color"] != item["color"]:
                add("D3", "error", "图例颜色与曲线颜色不一致", cid,
                    "%s vs %s" % (item.get("color"), curve.get("color")), "measurement",
                    loc, "legend=%s curve=%s" % (item.get("color"), curve.get("color")),
                    curve.get("color"), "confirmed", "recolor", 1.0, [cid])
            else:
                rules_touched.add("D3")
    elif samples:
        add("D3", "warning", "缺图例", "legend", None, "not_reported", loc, "",
            "图例", "not_reported", "flag", 0.5, ["legend"])

    errors = [i for i in issues if i["severity"] == "error"]
    warnings = [i for i in issues if i["severity"] == "warning"]
    infos = [i for i in issues if i["severity"] == "info"]

    summary = {
        "checks_run": len(rules_touched),
        "issues_found": len(errors),
        "issues_fixed": 0,
        "open_issues": len(errors),
        "warnings": len(warnings),
        "infos": len(infos),
        "rules": sorted(rules_touched),
    }
    return summary, issues, machine_evidence


# --------------------------------------------------------------------------- #
# 布局与图元
# --------------------------------------------------------------------------- #
def compute_layout(spec, width, height):
    meta = spec.get("meta") or {}
    ml, mr, mt, mb = 70.0, 30.0, 40.0, 70.0
    plot_w = max(50.0, width - ml - mr)
    plot_h = max(50.0, height - mt - mb)
    x_min = float(_num(meta.get("x_min")) if _num(meta.get("x_min")) is not None else 0.0)
    x_max = float(_num(meta.get("x_max")) if _num(meta.get("x_max")) is not None else 100.0)
    samples = spec.get("samples") or []
    y_max = _num(meta.get("y_max"))
    if y_max is None:
        y_max = max([max([float(p[1]) for p in (s.get("data") or [])], default=1.0)
                     for s in samples], default=1.0)
    y_max = float(y_max) if y_max and y_max > 0 else 1.0
    stack_step = float(_num(meta.get("stack_step")) if _num(meta.get("stack_step")) is not None else 0.0)
    return {"ml": ml, "mr": mr, "mt": mt, "mb": mb, "plot_w": plot_w,
            "plot_h": plot_h, "x_min": x_min, "x_max": x_max, "y_max": y_max,
            "stack_step": stack_step}


def _px_x(layout, x):
    return layout["ml"] + (x - layout["x_min"]) / (layout["x_max"] - layout["x_min"]) * layout["plot_w"]


def _px_y(layout, sample, intensity):
    norm = intensity / layout["y_max"]
    off = (sample.get("offset_y") or 0.0) * layout["stack_step"]
    return layout["mt"] + (1.0 - norm) * layout["plot_h"] - off


def _tick_step(lo, hi, target=6):
    span = hi - lo
    if span <= 0:
        return 10.0
    raw = span / max(1, target)
    for c in TICK_CANDIDATES:
        if raw <= c:
            return float(c)
    return float(round(raw / 10.0) * 10.0)


def build_primitives(spec, width, height):
    L = compute_layout(spec, width, height)
    meta = spec.get("meta") or {}
    samples = spec.get("samples") or []
    refs = spec.get("reference_cards") or []
    peak_labels = spec.get("peak_labels") or []
    legend = spec.get("legend") or []
    annotations = spec.get("annotations") or []
    prims = []

    def ev(evidence_id, source_ref=""):
        d = {}
        if evidence_id:
            d["data-evidence-id"] = evidence_id
        if source_ref:
            d["data-source-ref"] = source_ref
        return d

    prims.append({"kind": "rect", "x": 0, "y": 0, "w": width, "h": height,
                  "fill": "#ffffff", "attrs": {}})
    # 轴与刻度
    axis = {"kind": "line", "stroke": "#222222", "width": 1.4, "attrs": {}}
    prims.append(dict(axis, x1=L["ml"], y1=L["mt"] + L["plot_h"],
                      x2=L["ml"] + L["plot_w"], y2=L["mt"] + L["plot_h"]))
    prims.append(dict(axis, x1=L["ml"], y1=L["mt"], x2=L["ml"], y2=L["mt"] + L["plot_h"]))
    step = _tick_step(L["x_min"], L["x_max"])
    x = math.ceil(L["x_min"] / step) * step
    while x <= L["x_max"] + 1e-9:
        tx = _px_x(L, x)
        prims.append(dict(axis, x1=tx, y1=L["mt"] + L["plot_h"],
                          x2=tx, y2=L["mt"] + L["plot_h"] + 5))
        prims.append({"kind": "text", "x": tx, "y": L["mt"] + L["plot_h"] + 18,
                      "text": _fmt(x), "size": 13,
                      "anchor": "middle", "color": "#111111", "attrs": {}})
        x += step
    ystep = L["y_max"] / 5.0
    for i in range(6):
        yv = ystep * i
        ty = L["mt"] + L["plot_h"] - (yv / L["y_max"]) * L["plot_h"]
        prims.append(dict(axis, x1=L["ml"] - 5, y1=ty, x2=L["ml"], y2=ty))
        prims.append({"kind": "text", "x": L["ml"] - 9, "y": ty + 4,
                      "text": _fmt(yv), "size": 12,
                      "anchor": "end", "color": "#111111", "attrs": {}})
    # 轴标题
    prims.append({"kind": "text", "x": L["ml"] + L["plot_w"] / 2,
                  "y": height - 20, "text": meta.get("x_label") or "2θ (°)",
                  "size": 15, "anchor": "middle", "color": "#000000", "attrs": {},
                  "font": "symbol"})
    prims.append({"kind": "text", "x": 16, "y": L["mt"] + L["plot_h"] / 2,
                  "text": meta.get("y_label") or "Intensity (a.u.)", "size": 15,
                  "anchor": "middle", "color": "#000000", "rotate": -90,
                  "attrs": {}})
    # 曲线
    for s in samples:
        data = [(float(p[0]), float(p[1])) for p in (s.get("data") or [])
                if len(p) >= 2]
        if not data:
            continue
        pts = [(_px_x(L, x), _px_y(L, s, y)) for x, y in data]
        prims.append({"kind": "polyline", "points": pts,
                      "stroke": s.get("color") or "#1f77b4",
                      "width": 1.8, "attrs": ev(s.get("evidence_id"), s.get("source_ref"))})
    # 参考卡线（stick pattern，画在绘图区底部独立条带）
    if refs:
        band = min(0.16 * L["plot_h"], 90.0)
        y_base = L["mt"] + L["plot_h"]
        all_rel = [float(p.get("I_rel") or 1) for r in refs for p in (r.get("peaks") or [])]
        max_rel = max(all_rel) if all_rel else 1.0
        for r in refs:
            for p in (r.get("peaks") or []):
                tt = _num(p.get("2theta"))
                if tt is None:
                    continue
                rel = float(p.get("I_rel") or 1)
                h = band * rel / max_rel
                px = _px_x(L, tt)
                prims.append({"kind": "line", "x1": px, "y1": y_base - h, "x2": px,
                              "y2": y_base, "stroke": r.get("color") or "#7f7f7f",
                              "width": 1.2, "attrs": ev(r.get("evidence_id"), r.get("source_ref"))})
                hkl = p.get("hkl") or ""
                prims.append({"kind": "text", "x": px, "y": y_base - h - 8,
                              "text": "%s %s" % (_fmt(p.get("2theta")), hkl),
                              "size": 9, "anchor": "middle",
                              "color": r.get("color") or "#444444",
                              "attrs": ev(r.get("evidence_id"), r.get("source_ref"))})
    # 峰标注
    for pk in peak_labels:
        tt = _num(pk.get("2theta"))
        if tt is None:
            continue
        curve = next((s for s in samples if s.get("id") == pk.get("curve")), None)
        if curve is not None:
            peak = _find_curve_peak(curve, tt)
            iy = peak[1] if peak else 0.0
            px, py = _px_x(L, tt), _px_y(L, curve, iy)
        else:
            px, py = _px_x(L, tt), L["mt"] + L["plot_h"] * 0.5
        txt = "%.3g°" % tt
        if pk.get("d") is not None:
            txt += " d=%.3g" % _num(pk.get("d"))
        if pk.get("hkl"):
            txt += " %s" % pk.get("hkl")
        prims.append({"kind": "text", "x": px, "y": py - 14, "text": txt,
                      "size": 11, "anchor": "middle", "color": "#000000",
                      "attrs": ev(pk.get("evidence_id"), pk.get("source_ref"))})
    # 图例
    lx, ly = L["ml"] + 12, L["mt"] + 12
    prims.append({"kind": "rect", "x": lx - 6, "y": ly - 8,
                  "w": 200, "h": 22 * (len(legend) + len(refs)) + 10,
                  "fill": "#ffffff", "stroke": "#cccccc", "attrs": {}})
    row = 0
    for item in legend:
        color = item.get("color") or "#1f77b4"
        yy = ly + row * 22
        prims.append({"kind": "line", "x1": lx, "y1": yy + 6, "x2": lx + 24,
                      "y2": yy + 6, "stroke": color, "width": 3, "attrs": {}})
        prims.append({"kind": "text", "x": lx + 30, "y": yy + 10,
                      "text": item.get("label") or item.get("curve") or "",
                      "size": 12, "anchor": "start", "color": "#111111", "attrs": {}})
        row += 1
    for r in refs:
        color = r.get("color") or "#7f7f7f"
        yy = ly + row * 22
        prims.append({"kind": "line", "x1": lx, "y1": yy + 6, "x2": lx + 24,
                      "y2": yy + 6, "stroke": color, "width": 1.2, "attrs": {}})
        label = " ".join(x for x in [r.get("phase"), r.get("pdf_no")] if x)
        prims.append({"kind": "text", "x": lx + 30, "y": yy + 10, "text": label,
                      "size": 11, "anchor": "start", "color": "#111111", "attrs": {}})
        row += 1
    # 注记
    for an in annotations:
        ax = _num(an.get("x"))
        ay = _num(an.get("y"))
        if ax is None:
            continue
        px = _px_x(L, ax)
        py = L["mt"] + (1.0 - (ay / 100.0 if ay is not None else 0.5)) * L["plot_h"]
        prims.append({"kind": "text", "x": px, "y": py, "text": an.get("text") or "",
                      "size": an.get("size") or 11, "anchor": "middle",
                      "color": an.get("color") or "#000000",
                      "attrs": ev(an.get("evidence_id"), an.get("source_ref"))})
    return L, prims


def _fmt(v):
    try:
        f = float(v)
    except (TypeError, ValueError):
        return str(v)
    if f == 0:
        return "0"
    return "%g" % f


def _esc(text):
    return (str(text).replace("&", "&amp;").replace("<", "&lt;").replace(">", "&gt;"))


# --------------------------------------------------------------------------- #
# SVG 渲染
# --------------------------------------------------------------------------- #
def render_svg(spec, out_path):
    width = int(spec.get("layout", {}).get("width_px", 1600))
    height = int(spec.get("layout", {}).get("height_px", 1000))
    _L, prims = build_primitives(spec, width, height)
    parts = ['<?xml version="1.0" encoding="UTF-8"?>',
             '<svg xmlns="http://www.w3.org/2000/svg" width="%d" height="%d" '
             'viewBox="0 0 %d %d" role="img">' % (width, height, width, height),
             '<metadata>generated by xrd-figure-auditor; deterministic layout</metadata>']
    for p in prims:
        attrs = dict(p.get("attrs") or {})
        kind = p["kind"]
        if kind == "rect":
            a = ['x="%s"' % _fmt(p["x"]), 'y="%s"' % _fmt(p["y"]),
                 'width="%s"' % _fmt(p.get("w", 0)), 'height="%s"' % _fmt(p.get("h", 0)),
                 'fill="%s"' % p.get("fill", "#fff")]
            if p.get("stroke"):
                a.append('stroke="%s"' % p["stroke"])
                a.append('stroke-width="%s"' % _fmt(p.get("width", 1)))
            parts.append("<rect %s %s/>" % (" ".join(a), _attrs_svg(attrs)))
        elif kind == "line":
            a = ['x1="%s"' % _fmt(p["x1"]), 'y1="%s"' % _fmt(p["y1"]),
                 'x2="%s"' % _fmt(p["x2"]), 'y2="%s"' % _fmt(p["y2"]),
                 'stroke="%s"' % p.get("stroke", "#000"),
                 'stroke-width="%s"' % _fmt(p.get("width", 1))]
            parts.append("<line %s %s/>" % (" ".join(a), _attrs_svg(attrs)))
        elif kind == "polyline":
            pts = " ".join("%s,%s" % (_fmt(x), _fmt(y)) for x, y in p["points"])
            parts.append('<polyline points="%s" fill="none" stroke="%s" '
                         'stroke-width="%s" %s/>' % (pts, p.get("stroke", "#000"),
                                                     _fmt(p.get("width", 1)),
                                                     _attrs_svg(attrs)))
        elif kind == "text":
            anchor = p.get("anchor") or "start"
            a = ['x="%s"' % _fmt(p["x"]), 'y="%s"' % _fmt(p["y"]),
                 'font-size="%s"' % _fmt(p.get("size", 12)),
                 'fill="%s"' % p.get("color", "#000"),
                 'text-anchor="%s"' % ("middle" if anchor == "middle"
                                       else "end" if anchor == "end" else "start")]
            if p.get("rotate"):
                a.append('transform="rotate(%s %s %s)"' % (p["rotate"], _fmt(p["x"]), _fmt(p["y"])))
            parts.append("<text %s %s>%s</text>" % (" ".join(a), _attrs_svg(attrs),
                                                    _esc(p.get("text", ""))))
    parts.append("</svg>")
    with open(out_path, "w", encoding="utf-8") as f:
        f.write("\n".join(parts))
    return out_path


def _attrs_svg(attrs):
    return " ".join('%s="%s"' % (k, _esc(v)) for k, v in (attrs or {}).items() if v)


def svg_inventory(path):
    """返回 SVG 的元素统计，供结果文件记录。"""
    if not os.path.exists(path):
        return {"exists": False, "elements": 0, "evidence_ids": 0, "layers": 0}
    try:
        tree = ET.parse(path)
    except ET.ParseError:
        return {"exists": True, "elements": 0, "evidence_ids": 0, "layers": 0,
                "parse_error": True}
    root = tree.getroot()
    ns = {"s": "http://www.w3.org/2000/svg"}
    els = root.findall(".//s:*", ns)
    ev = [e for e in els if e.get("data-evidence-id")]
    return {"exists": True, "elements": len(els), "evidence_ids": len(ev),
            "layers": 1, "parse_error": False}


# --------------------------------------------------------------------------- #
# PNG 渲染（纯标准库 3×5 点阵字体降级）
# --------------------------------------------------------------------------- #
FONT3 = {}
# 数字
FONT3.update({
    "0": (7, 5, 5, 5, 7), "1": (2, 6, 2, 2, 7), "2": (7, 1, 7, 4, 7),
    "3": (7, 1, 7, 1, 7), "4": (5, 5, 7, 1, 1), "5": (7, 4, 7, 1, 7),
    "6": (7, 4, 7, 5, 7), "7": (7, 1, 2, 2, 2), "8": (7, 5, 7, 5, 7),
    "9": (7, 5, 7, 1, 7),
})
# 大写字母
FONT3.update({
    "A": (7, 5, 7, 5, 5), "B": (6, 5, 6, 5, 6), "C": (7, 4, 4, 4, 7),
    "D": (6, 5, 5, 5, 6), "E": (7, 4, 7, 4, 7), "F": (7, 4, 7, 4, 4),
    "G": (7, 4, 5, 5, 7), "H": (5, 5, 7, 5, 5), "I": (7, 2, 2, 2, 7),
    "J": (7, 1, 1, 5, 7), "K": (5, 5, 6, 5, 5), "L": (4, 4, 4, 4, 7),
    "M": (5, 7, 7, 5, 5), "N": (5, 7, 7, 5, 5), "O": (7, 5, 5, 5, 7),
    "P": (7, 5, 7, 4, 4), "Q": (7, 5, 5, 7, 1), "R": (7, 5, 6, 5, 5),
    "S": (7, 4, 7, 1, 7), "T": (7, 2, 2, 2, 2), "U": (5, 5, 5, 5, 7),
    "V": (5, 5, 5, 5, 2), "W": (5, 5, 7, 7, 5), "X": (5, 5, 2, 5, 5),
    "Y": (5, 5, 2, 2, 2), "Z": (7, 1, 2, 4, 7),
})
# 小写字母（3×5 近似）
FONT3.update({
    "a": (0, 0, 7, 5, 7), "b": (4, 4, 6, 5, 6), "c": (0, 0, 7, 4, 7),
    "d": (1, 1, 7, 5, 7), "e": (0, 0, 7, 6, 7), "f": (3, 2, 7, 2, 2),
    "g": (0, 0, 7, 5, 7), "h": (4, 4, 6, 5, 5), "i": (2, 0, 6, 2, 7),
    "j": (1, 0, 1, 5, 7), "k": (4, 4, 5, 6, 5), "l": (6, 2, 2, 2, 7),
    "m": (0, 0, 7, 5, 5), "n": (0, 0, 6, 5, 5), "o": (0, 0, 7, 5, 7),
    "p": (0, 0, 6, 5, 6), "q": (0, 0, 7, 5, 1), "r": (0, 0, 6, 4, 4),
    "s": (0, 0, 3, 6, 6), "t": (2, 2, 7, 2, 3), "u": (0, 0, 5, 5, 7),
    "v": (0, 0, 5, 5, 2), "w": (0, 0, 5, 7, 7), "x": (0, 0, 5, 2, 5),
    "y": (0, 0, 5, 7, 1), "z": (0, 0, 7, 2, 7),
})
# 符号
FONT3.update({
    " ": (0, 0, 0, 0, 0), ".": (0, 0, 0, 0, 2), ",": (0, 0, 0, 2, 4),
    "-": (0, 0, 7, 0, 0), "+": (0, 2, 7, 2, 0), "/": (1, 1, 2, 4, 4),
    "(": (1, 2, 2, 2, 1), ")": (4, 2, 2, 2, 4), "=": (0, 7, 0, 7, 0),
    "°": (2, 5, 2, 0, 0), "#": (2, 7, 2, 7, 2), "Å": (7, 5, 7, 5, 5),
    "θ": (7, 5, 7, 5, 7), "λ": (1, 2, 2, 2, 1), "α": (0, 0, 7, 5, 7),
})
_BOX = (7, 5, 5, 5, 7)


def _draw_px(buf, w, h, x, y, color):
    if 0 <= x < w and 0 <= y < h:
        i = (y * w + x) * 3
        buf[i:i + 3] = color


def _draw_line(buf, w, h, x0, y0, x1, y1, color):
    x0, y0, x1, y1 = int(round(x0)), int(round(y0)), int(round(x1)), int(round(y1))
    dx, dy = abs(x1 - x0), abs(y1 - y0)
    sx = 1 if x0 < x1 else -1
    sy = 1 if y0 < y1 else -1
    err = dx - dy
    while True:
        _draw_px(buf, w, h, x0, y0, color)
        if x0 == x1 and y0 == y1:
            break
        e2 = 2 * err
        if e2 > -dy:
            err -= dy
            x0 += sx
        if e2 < dx:
            err += dx
            y0 += sy


def _draw_text3(buf, w, h, x, y, text, color, scale=3):
    cx = int(round(x))
    cy = int(round(y))
    for ch in str(text):
        glyph = FONT3.get(ch, _BOX)
        for r in range(5):
            row = glyph[r]
            for c in range(3):
                if row & (4 >> c):
                    for sy in range(scale):
                        for sx in range(scale):
                            _draw_px(buf, w, h, cx + c * scale + sx,
                                     cy + r * scale + sy, color)
        cx += 4 * scale


def render_png(spec, out_path, width, height):
    w, h = width, height
    _L, prims = build_primitives(spec, width, height)
    buf = bytearray(b"\xff" * (width * height * 3))
    for p in prims:
        kind = p["kind"]
        if kind == "rect":
            fill = p.get("fill", "#ffffff")
            rgb = tuple(int(fill[i:i + 2], 16) for i in (1, 3, 5))
            x0, y0 = int(round(p["x"])), int(round(p["y"]))
            x1 = x0 + int(round(p.get("w", 0)))
            y1 = y0 + int(round(p.get("h", 0)))
            for yy in range(max(0, y0), min(h, y1)):
                for xx in range(max(0, x0), min(w, x1)):
                    _draw_px(buf, w, h, xx, yy, bytes(rgb))
            if p.get("stroke"):
                rgb2 = tuple(int(p["stroke"][i:i + 2], 16) for i in (1, 3, 5))
                _draw_line(buf, w, h, x0, y0, x1 - 1, y0, bytes(rgb2))
                _draw_line(buf, w, h, x0, y1 - 1, x1 - 1, y1 - 1, bytes(rgb2))
                _draw_line(buf, w, h, x0, y0, x0, y1 - 1, bytes(rgb2))
                _draw_line(buf, w, h, x1 - 1, y0, x1 - 1, y1 - 1, bytes(rgb2))
        elif kind == "line":
            rgb = tuple(int(p.get("stroke", "#000000")[i:i + 2], 16) for i in (1, 3, 5))
            _draw_line(buf, w, h, p["x1"], p["y1"], p["x2"], p["y2"], bytes(rgb))
        elif kind == "polyline":
            rgb = tuple(int(p.get("stroke", "#000000")[i:i + 2], 16) for i in (1, 3, 5))
            pts = p["points"]
            for a, b in zip(pts, pts[1:]):
                _draw_line(buf, w, h, a[0], a[1], b[0], b[1], bytes(rgb))
        elif kind == "text":
            rgb = tuple(int(p.get("color", "#000000")[i:i + 2], 16) for i in (1, 3, 5))
            txt = str(p.get("text", ""))
            anchor = p.get("anchor") or "start"
            if p.get("rotate"):
                # 纵向逐字近似绘制，避免降级位图横向溢出
                ty = p["y"]
                for ch in txt:
                    _draw_text3(buf, w, h, p["x"], ty, ch, bytes(rgb), scale=3)
                    ty += 5 * 3
            else:
                tw = len(txt) * 4 * 3
                tx = p["x"] if anchor != "middle" else p["x"] - tw / 2
                if anchor == "end":
                    tx = p["x"] - tw
                _draw_text3(buf, w, h, tx, p["y"], txt, bytes(rgb), scale=3)
    _write_png(out_path, buf, width, height)
    return out_path


def _png_chunk(tag, data):
    out = struct.pack(">I", len(data)) + tag + data
    out += struct.pack(">I", zlib.crc32(tag + data) & 0xffffffff)
    return out


def _write_png(path, rgb_buf, width, height):
    raw = bytearray()
    for y in range(height):
        raw.append(0)  # filter: none
        row = rgb_buf[y * width * 3:(y + 1) * width * 3]
        raw.extend(row)
    ihdr = struct.pack(">IIBBBBB", width, height, 8, 2, 0, 0, 0)
    data = b"\x89PNG\r\n\x1a\n" + _png_chunk(b"IHDR", ihdr) \
        + _png_chunk(b"IDAT", zlib.compress(bytes(raw), 9)) + _png_chunk(b"IEND", b"")
    with open(path, "wb") as f:
        f.write(data)


# --------------------------------------------------------------------------- #
# PDF 渲染（纯标准库，base-14 字体）
# --------------------------------------------------------------------------- #
_GREEK = {"θ": 0x71, "λ": 0x6C, "α": 0x61, "β": 0x62, "γ": 0x67, "δ": 0x64,
          "Δ": 0x44, "μ": 0x6D}
_WINANSI = {"°": 0xB0, "Å": 0xC5, "µ": 0xB5, "·": 0xB7}


def _pdf_char(ch):
    if ch in _GREEK:
        return "F2", _GREEK[ch]
    if ch in _WINANSI:
        return "F1", _WINANSI[ch]
    o = ord(ch)
    if 32 <= o <= 126:
        return "F1", o
    return "F1", ord("?")


def _pdf_escape_bytes(bs):
    out = bytearray()
    for b in bs:
        if b in (0x28, 0x29, 0x5C):
            out += b"\\" + bytes([b])
        elif b < 32 or b > 126:
            out += ("\\%03o" % b).encode("ascii")
        else:
            out.append(b)
    return bytes(out)


def _pdf_text_ops(text, x, y, size, color_rgb):
    """返回 (ops, 总宽估算)。"""
    runs = []
    cur, cur_font, width = [], "F1", 0.0
    for ch in str(text):
        font, code = _pdf_char(ch)
        if font != cur_font:
            if cur:
                runs.append((cur_font, bytes(cur), len(cur)))
            cur, cur_font = [], font
        cur.append(code)
    if cur:
        runs.append((cur_font, bytes(cur), len(cur)))
    ops = []
    cx = x
    for font, bs, n in runs:
        ops.append("BT /%s %s Tf %s %s Td (%s) Tj ET" %
                   (font, _fmt(size), _fmt(cx), _fmt(y), _pdf_escape_bytes(bs).decode("latin-1")))
        cx += n * size * 0.5
    return ops, cx - x


def _pdf_hex(color):
    return " ".join("%.3f" % (int(color[i:i + 2], 16) / 255.0) for i in (1, 3, 5))


def build_pdf(spec, width, height):
    _L, prims = build_primitives(spec, width, height)
    ops = []
    for p in prims:
        kind = p["kind"]
        if kind == "rect":
            fill = p.get("fill")
            if fill and fill.lower() != "none":
                ops.append("%s rg %s %s %s %s re f" %
                           (_pdf_hex(fill), _fmt(p["x"]), _fmt(height - p["y"] - p.get("h", 0)),
                            _fmt(p.get("w", 0)), _fmt(p.get("h", 0))))
            if p.get("stroke"):
                ops.append("%s RG %s %s %s %s re S" %
                           (_pdf_hex(p["stroke"]), _fmt(p["x"]),
                            _fmt(height - p["y"] - p.get("h", 0)),
                            _fmt(p.get("w", 0)), _fmt(p.get("h", 0))))
        elif kind == "line":
            ops.append("%s RG %s w %s %s m %s %s l S" %
                       (_pdf_hex(p.get("stroke", "#000")), _fmt(p.get("width", 1)),
                        _fmt(p["x1"]), _fmt(height - p["y1"]),
                        _fmt(p["x2"]), _fmt(height - p["y2"])))
        elif kind == "polyline":
            pts = p["points"]
            if len(pts) >= 2:
                ops.append("%s RG %s w %s %s m" %
                           (_pdf_hex(p.get("stroke", "#000")), _fmt(p.get("width", 1)),
                            _fmt(pts[0][0]), _fmt(height - pts[0][1])))
                for x, y in pts[1:]:
                    ops.append("%s %s l" % (_fmt(x), _fmt(height - y)))
                ops.append("S")
        elif kind == "text":
            top, _ = _pdf_text_ops(p.get("text", ""), p["x"], height - p["y"],
                                   p.get("size", 12), p.get("color", "#000"))
            ops.extend(top)
    stream = "\n".join(ops).encode("latin-1", errors="replace")
    objs = []
    objs.append(b"<< /Type /Catalog /Pages 2 0 R >>")
    objs.append(b"<< /Type /Pages /Kids [3 0 R] /Count 1 >>")
    objs.append(b"<< /Type /Page /Parent 2 0 R /MediaBox [0 0 %s %s] /Contents 4 0 R "
                b"/Resources << /Font << /F1 5 0 R /F2 6 0 R >> >> >>"
                % (_fmt(width).encode(), _fmt(height).encode()))
    objs.append(b"<< /Length %d >>\nstream\n" % len(stream) + stream + b"\nendstream")
    objs.append(b"<< /Type /Font /Subtype /Type1 /BaseFont /Helvetica /Encoding /WinAnsiEncoding >>")
    objs.append(b"<< /Type /Font /Subtype /Type1 /BaseFont /Symbol >>")
    out = bytearray(b"%PDF-1.4\n")
    offsets = [0]
    for i, body in enumerate(objs, start=1):
        offsets.append(len(out))
        out += ("%d 0 obj\n" % i).encode("latin-1") + body + b"\nendobj\n"
    xref_pos = len(out)
    n = len(objs) + 1
    out += ("xref\n0 %d\n0000000000 65535 f \n" % n).encode("latin-1")
    for off in offsets[1:]:
        out += ("%010d 00000 n \n" % off).encode("latin-1")
    out += ("trailer\n<< /Size %d /Root 1 0 R >>\nstartxref\n%d\n%%%%EOF\n"
            % (n, xref_pos)).encode("latin-1")
    return bytes(out)


def write_pdf(spec, out_path, width, height):
    with open(out_path, "wb") as f:
        f.write(build_pdf(spec, width, height))
    return out_path


# --------------------------------------------------------------------------- #
# 导出
# --------------------------------------------------------------------------- #
def _try_external(svg_path, out_dir):
    exe_map = {"rsvg-convert": (["-f", "png", "-o"], ["-f", "pdf", "-o"]),
               "inkscape": (["--export-type=png"], ["--export-type=pdf"])}
    for exe, (png_args, pdf_args) in exe_map.items():
        exe_path = shutil.which(exe)
        if not exe_path:
            continue
        made = {}
        png_path = os.path.join(out_dir, "figure.png")
        pdf_path = os.path.join(out_dir, "figure.pdf")
        if exe == "rsvg-convert":
            try:
                subprocess.run([exe_path] + png_args + [png_path, svg_path],
                               check=True, timeout=120)
                made["png"] = png_path
            except Exception:
                pass
            try:
                subprocess.run([exe_path] + pdf_args + [pdf_path, svg_path],
                               check=True, timeout=120)
                made["pdf"] = pdf_path
            except Exception:
                pass
        else:  # inkscape
            try:
                subprocess.run([exe_path, svg_path] + png_args,
                               check=True, timeout=120)
                made["png"] = png_path
            except Exception:
                pass
            try:
                subprocess.run([exe_path, svg_path] + pdf_args,
                               check=True, timeout=120)
                made["pdf"] = pdf_path
            except Exception:
                pass
        if made:
            return exe, made
    return None, {}


def export_svg(svg_path, spec_path, out_dir, work):
    os.makedirs(out_dir, exist_ok=True)
    records = []
    png_path = os.path.join(out_dir, "figure.png")
    pdf_path = os.path.join(out_dir, "figure.pdf")
    spec = load_json(spec_path) or {}
    width = int(spec.get("layout", {}).get("width_px", 1600))
    height = int(spec.get("layout", {}).get("height_px", 1000))

    tool, made = _try_external(svg_path, out_dir)
    if tool:
        for path in made.values():
            fmt = "png" if path.endswith(".png") else "pdf"
            records.append(_export_record(path, fmt, tool, width, height))
    # 标准库降级：PNG 与 PDF 都由 spec 重绘，保证无外部渲染器也能出图
    if not any(r["format"] == "png" for r in records):
        try:
            render_png(spec, png_path, width, height)
            records.append(_export_record(png_path, "png", "stdlib-raster",
                                          width, height, "3x5点阵字体降级"))
        except Exception as e:
            records.append(_failed_record("png", str(e)))
    if not any(r["format"] == "pdf" for r in records):
        try:
            write_pdf(spec, pdf_path, width, height)
            records.append(_export_record(pdf_path, "pdf", "stdlib-pdf",
                                          width, height, "base-14字体"))
        except Exception as e:
            records.append(_failed_record("pdf", str(e)))
    save_json(os.path.join(work, "export_records.json"),
              {"svg": svg_path, "records": records, "time": now_iso()})
    return records


def _export_record(path, fmt, tool, width, height, note=""):
    return {"path": os.path.basename(path), "format": fmt, "tool": tool,
            "width_px": width, "height_px": height, "dpi": 300,
            "color_space": "RGB", "font_check": "rasterized" if fmt == "png" else "embedded",
            "note": note or ("经 %s 导出" % tool)}


def _failed_record(fmt, reason):
    return {"path": "", "format": fmt, "status": "failed", "reason": reason,
            "note": "未伪造产物，请以 SVG 为准"}


# --------------------------------------------------------------------------- #
# 校验
# --------------------------------------------------------------------------- #
def _png_ok(path):
    try:
        with open(path, "rb") as f:
            head = f.read(24)
        return head[:8] == b"\x89PNG\r\n\x1a\n" and head[12:16] == b"IHDR"
    except OSError:
        return False


def _pdf_ok(path):
    try:
        with open(path, "rb") as f:
            return f.read(5) == b"%PDF-"
    except OSError:
        return False


def validate_result(result_path, output_dir):
    issues, warnings = [], []
    res = load_json(result_path)
    if res is None:
        return ["result.json 不可解析或缺失"], []
    for key in ("case_id", "status", "output_contract", "sources", "uncertainty",
                "change_log"):
        if key not in res:
            issues.append("result.json 缺字段 %s" % key)
    if not isinstance(res.get("output_contract"), dict):
        issues.append("output_contract 必须为对象（原样回填）")
    for i, ev in enumerate(res.get("evidence_map") or []):
        obs = ev.get("observed") or {}
        if not obs.get("locator"):
            issues.append("evidence_map[%d] 缺 observed.locator" % i)
        if not obs.get("quote"):
            issues.append("evidence_map[%d] 缺 observed.quote" % i)
    prov_ids = {p.get("evidence_id") for p in res.get("provenance") or []}
    ev_ids = {e.get("id") for e in res.get("evidence_map") or []}
    for pid in prov_ids - ev_ids:
        if pid:
            warnings.append("provenance 引用未定义 evidence_id: %s" % pid)
    for item in res.get("export_files") or []:
        if item.get("status") == "failed":
            continue
        p = item.get("path")
        if not p:
            issues.append("export_files 有缺失 path 的项")
            continue
        full = os.path.join(output_dir, os.path.basename(p))
        if not os.path.exists(full):
            issues.append("声明的产物不存在: %s" % p)
            continue
        fmt = item.get("format")
        if fmt == "svg":
            try:
                ET.parse(full)
            except ET.ParseError:
                issues.append("SVG 无法解析: %s" % p)
        elif fmt == "png" and not _png_ok(full):
            issues.append("PNG 签名非法: %s" % p)
        elif fmt == "pdf" and not _pdf_ok(full):
            issues.append("PDF 头非法: %s" % p)
    if res.get("status") == "complete":
        if (res.get("audit") or {}).get("open_issues", 0) > 0:
            issues.append("status=complete 但 open_issues>0")
        if not res.get("primary_outputs"):
            issues.append("status=complete 但 primary_outputs 为空")
    return issues, warnings


# --------------------------------------------------------------------------- #
# 合并
# --------------------------------------------------------------------------- #
def merge_result(result_path, evidence_path, spec_path, work):
    res = load_json(result_path) or make_skeleton(
        {"case_id": "unknown", "title": "", "contract": {}, "case_keys": []}, now_iso())
    evidence = load_json(evidence_path) if evidence_path else []
    if not isinstance(evidence, list):
        evidence = []
    spec = load_json(spec_path) if spec_path else {}
    audit = load_json(os.path.join(work, "audit.json")) or {}

    res["evidence_map"] = evidence
    res["audit"] = audit.get("summary", res.get("audit") or {})
    # 由 spec 生成 provenance
    prov = []
    for s in (spec or {}).get("samples", []) or []:
        if s.get("evidence_id"):
            prov.append({"element": s.get("id"), "kind": "curve",
                         "evidence_id": s.get("evidence_id"),
                         "source_ref": s.get("source_ref", ""),
                         "mapping": "curve label=%s" % s.get("label", ""),
                         "confirmed": True})
    for pk in (spec or {}).get("peak_labels", []) or []:
        if pk.get("evidence_id"):
            prov.append({"element": pk.get("id"), "kind": "peak_label",
                         "evidence_id": pk.get("evidence_id"),
                         "source_ref": pk.get("source_ref", ""),
                         "mapping": "2θ=%s d=%s hkl=%s" % (pk.get("2theta"),
                                                           pk.get("d"), pk.get("hkl")),
                         "confirmed": True})
    for r in (spec or {}).get("reference_cards", []) or []:
        if r.get("evidence_id"):
            prov.append({"element": r.get("id"), "kind": "reference_card",
                         "evidence_id": r.get("evidence_id"),
                         "source_ref": r.get("source_ref", ""),
                         "mapping": "phase=%s pdf=%s" % (r.get("phase"), r.get("pdf_no")),
                         "confirmed": True})
    res["provenance"] = prov
    # sources 由 evidence 去重
    seen, sources = set(), []
    for ev in evidence:
        obs = ev.get("observed") or {}
        loc = obs.get("locator") or {}
        f = loc.get("file")
        if f and f not in seen:
            seen.add(f)
            sources.append({"ref": f, "path": f, "locator": loc.get("page", ""),
                            "used_for": ev.get("claim_kind", "")})
    res["sources"] = sources
    # 由实际产物回填主产物/可编辑源/导出件，避免"声称已产出但文件缺失"
    out_dir = os.path.dirname(os.path.abspath(result_path))
    svg_name = "figure.svg"
    svg_full = os.path.join(out_dir, svg_name)
    editable, primary = [], []
    if os.path.exists(svg_full):
        editable.append({"path": svg_name, "kind": "svg", "layers": True,
                         "editable_text": True, "note": ""})
        primary.append({"path": svg_name, "kind": "svg"})
    res["editable_source_files"] = editable
    recs = load_json(os.path.join(work, "export_records.json")) or {}
    export_files = recs.get("records") or []
    if not export_files:
        for name, fmt in (("figure.png", "png"), ("figure.pdf", "pdf")):
            if os.path.exists(os.path.join(out_dir, name)):
                export_files.append({"path": name, "format": fmt, "tool": "present",
                                     "note": "已存在，未记录导出参数"})
    res["export_files"] = export_files
    for e in export_files:
        if e.get("path") and e.get("status") != "failed":
            primary.append({"path": os.path.basename(e["path"]),
                            "kind": e.get("format")})
    res["primary_outputs"] = primary
    res["change_log"].append({"time": now_iso(), "action": "merge",
                              "detail": "合并 evidence_map/provenance/sources/产物清单"})
    res["runtime"]["case_keys"] = sorted((res.get("output_contract") or {}).keys())
    open_issues = (audit.get("summary") or {}).get("open_issues", 0)
    errors = [i for i in (res.get("errors") or [])]
    if not errors and open_issues == 0 and res.get("primary_outputs"):
        res["status"] = "complete"
    else:
        res["status"] = "partial"
    save_json(result_path, res)
    return res
