#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""core_impl.py — XRD 图稿自查与修复的确定性实现层（只用 Python 标准库）。

设计取舍（与"生成类"技能不同，本包聚焦"自查 + 修复"）：
  1. 先落盘合法 partial 结果，之后只做增量合并，任何异常都不留下空产物。
  2. 图稿由本模块直接写分层可编辑 SVG（不依赖 matplotlib），改 spec 即可重绘。
  3. PNG/PDF 导出优先调用外部渲染器；全部缺失时用纯标准库光栅化降级出 PNG，
     并如实标注 font_check=bitmap-minimal。
  4. 每条检查结论都带 locator + 逐字 quote；不确定项写入 uncertainty/pending_human。
"""
import argparse
import csv
import datetime as _dt
import hashlib
import json
import math
import os
import re
import struct
import subprocess
import sys
import zlib
from xml.etree import ElementTree as ET

MAX_FILE_BYTES = 20 * 1024 * 1024
ET.register_namespace("", "http://www.w3.org/2000/svg")
SVG_NS = "http://www.w3.org/2000/svg"

PALETTE = ["#1f77b4", "#ff7f0e", "#2ca02c", "#d62728", "#9467bd",
           "#8c564b", "#e377c2", "#7f7f7f", "#bcbd22", "#17becf"]

# ---------------------------------------------------------------------------
# 时间 / 日志 / 基础 IO
# ---------------------------------------------------------------------------

def now_iso():
    return _dt.datetime.now(_dt.timezone.utc).isoformat(timespec="milliseconds").replace("+00:00", "Z")


def log_change(res, action, detail=""):
    res.setdefault("change_log", [])
    res["change_log"].append({"time": now_iso(), "action": action, "detail": detail})


def load_json(path):
    if not path or not os.path.exists(path):
        return None, ["文件不存在: %s" % (path or "<none>")]
    try:
        raw = open(path, "rb").read()
    except OSError as e:
        return None, ["读取失败: %s: %s" % (path, e)]
    text = _decode(raw, path)
    try:
        return json.loads(text), []
    except json.JSONDecodeError as e:
        try:
            obj, _ = json.JSONDecoder().raw_decode(text.lstrip())
            return obj, ["JSON 仅解析出首个完整对象，其后内容被忽略（%s）" % e]
        except Exception:
            return None, ["JSON 解析失败: %s: %s" % (path, e)]


def _decode(raw, path):
    for enc in ("utf-8-sig", "utf-8", "gb18030", "latin-1"):
        try:
            return raw.decode(enc)
        except UnicodeDecodeError:
            continue
    return raw.decode("utf-8", errors="replace")


def read_text(path):
    if not path or not os.path.exists(path):
        return "", ["文件不存在: %s" % (path or "<none>")]
    try:
        raw = open(path, "rb").read()
    except OSError as e:
        return "", ["读取失败: %s: %s" % (path, e)]
    text = _decode(raw, path)
    errs = []
    if "\ufffd" in text:
        errs.append("编码存在替换字符（原文可能非 UTF-8）: %s" % path)
    return text, errs


def save_json(path, obj):
    os.makedirs(os.path.dirname(os.path.abspath(path)), exist_ok=True)
    tmp = path + ".tmp"
    with open(tmp, "w", encoding="utf-8") as f:
        json.dump(obj, f, ensure_ascii=False, indent=2)
    os.replace(tmp, path)


# ---------------------------------------------------------------------------
# 输入发现 / 契约 / 骨架
# ---------------------------------------------------------------------------

def discover_inputs(input_dir):
    case_path = task_path = None
    materials, warnings = [], []
    if not input_dir or not os.path.isdir(input_dir):
        warnings.append("输入目录不存在或为空: %s" % (input_dir or "<none>"))
        return None, None, [], warnings
    for root, dirs, files in os.walk(input_dir):
        dirs[:] = [d for d in dirs if not d.startswith(".")]
        for fn in sorted(files):
            p = os.path.join(root, fn)
            low = fn.lower()
            if low == "case.json":
                case_path = p
                continue
            if low == "task.md":
                task_path = p
                continue
            if low in ("result.json",) or low.startswith(".") or low.endswith(".tmp"):
                continue
            try:
                size = os.path.getsize(p)
            except OSError:
                continue
            if size > MAX_FILE_BYTES:
                warnings.append("跳过超大文件(>%dMB): %s" % (MAX_FILE_BYTES // 1024 // 1024, p))
                continue
            materials.append(p)
    return case_path, task_path, materials, warnings


def classify(path):
    ext = os.path.splitext(path)[1].lower()
    if ext in (".png", ".jpg", ".jpeg", ".gif", ".webp", ".bmp", ".tif", ".tiff"):
        return "raster"
    if ext == ".svg":
        return "svg"
    if ext == ".pdf":
        return "pdf"
    if ext in (".csv", ".tsv", ".dat", ".xy", ".xye", ".xy4", ".raw", ".txt"):
        return "data"
    if ext in (".py", ".m", ".nb", ".ipynb", ".json", ".xml", ".md"):
        return "text"
    if ext in (".xlsx", ".xls"):
        return "spreadsheet"
    return "other"


def sha256_short(path, n=16):
    h = hashlib.sha256()
    try:
        with open(path, "rb") as f:
            for chunk in iter(lambda: f.read(65536), b""):
                h.update(chunk)
    except OSError:
        return ""
    return h.hexdigest()[:n]


def scan_inputs(case_path, task_path):
    case_obj, case_errs = (None, [])
    if case_path:
        case_obj, case_errs = load_json(case_path)
    task_text, task_errs = (read_text(task_path)[0], read_text(task_path)[1]) if task_path else ("", [])
    case_id = "unknown"
    keys = []
    if isinstance(case_obj, dict):
        case_id = str(case_obj.get("case_id") or case_obj.get("id")
                      or case_obj.get("challenge_id") or case_obj.get("armiId") or "unknown")
        for k in ("case_id", "id", "title", "task", "output_contract", "radiation",
                  "phases", "materials", "files"):
            if k in case_obj:
                keys.append(k)
    return {"case_id": case_id, "case_keys": keys, "task_head": task_text[:300],
            "errors": case_errs + task_errs}


def derive_default(field):
    name = (field or "").lower()
    if name in ("case_id", "caseid", "id", "challenge_id"):
        return "unknown"
    if name == "status":
        return "partial"
    if any(t in name for t in ("files", "outputs", "sources", "evidence", "provenance",
                                "uncertainty", "pending", "errors", "degradations",
                                "change", "history", "log", "items", "list", "checklist",
                                "findings", "peaks", "datasets", "records", "materials")):
        return []
    if any(t in name for t in ("report", "spec", "map", "runtime", "metadata", "info",
                                "config", "figure", "check", "contract")):
        return {}
    return None


def extract_contract(case_obj):
    """把 output_contract（无论 dict/list 形态）的字段原样并入结果，不改名不删键。"""
    fields, notes = {}, []
    if not isinstance(case_obj, dict):
        return fields, notes
    oc = case_obj.get("output_contract")

    def add(name):
        if isinstance(name, str) and name.strip():
            fields.setdefault(name, derive_default(name))

    if isinstance(oc, dict):
        for k, v in oc.items():
            low = k.lower()
            if isinstance(v, (list, tuple)) and low in ("fields", "required_fields", "required", "outputs", "keys"):
                for item in v:
                    if isinstance(item, str):
                        add(item)
                    elif isinstance(item, dict):
                        for kk in item:
                            add(kk)
            elif isinstance(v, dict) and low in ("fields", "required_fields"):
                for kk in v:
                    add(kk)
            else:
                add(k)
    elif isinstance(oc, list):
        for item in oc:
            if isinstance(item, str):
                add(item)
            elif isinstance(item, dict):
                for kk in item:
                    add(kk)
    return fields, notes


def make_skeleton(scan, started=None):
    started = started or now_iso()
    return {
        "case_id": scan.get("case_id", "unknown"),
        "status": "partial",
        "primary_outputs": [],
        "editable_source_files": [],
        "export_files": [],
        "check_report": {},
        "provenance": [],
        "evidence_map": [],
        "sources": [],
        "uncertainty": [],
        "pending_human": [],
        "errors": [],
        "degradations": [],
        "change_log": [{"time": started, "action": "scaffold", "detail": "结果骨架落盘"}],
        "runtime": {"started_at": started, "case_keys": scan.get("case_keys", [])},
    }


def add_evidence(ev_list, claim_kind, claim, source_ref, locator, quote,
                 status="confirmed", basis="text", maps_to=None, notes=""):
    eid = "ev_%03d" % (len(ev_list) + 1)
    ev_list.append({
        "id": eid, "claim_kind": claim_kind, "claim": claim,
        "source_ref": source_ref, "locator": locator, "quote": quote,
        "status": status, "basis": basis, "maps_to": maps_to or [], "notes": notes,
    })
    return eid


# ---------------------------------------------------------------------------
# 材料抽取（SVG / PDF / 脚本 / 数据）
# ---------------------------------------------------------------------------

def extract_svg_info(path):
    info = {"ok": False, "path": path, "texts": [], "colors": [], "labels": {}}
    try:
        tree = ET.parse(path)
        root = tree.getroot()
    except Exception as e:
        info["error"] = "SVG 解析失败: %s" % e
        return info
    entries = []
    colors = set()
    for el in root.iter():
        tag = el.tag.split("}")[-1]
        if tag == "text":
            s = "".join(el.itertext()).strip()
            if not s:
                continue
            try:
                x = float(el.get("x") or 0)
            except (TypeError, ValueError):
                x = 0.0
            try:
                y = float(el.get("y") or 0)
            except (TypeError, ValueError):
                y = 0.0
            entries.append({"text": s, "x": x, "y": y, "rot": el.get("transform") or ""})
        for attr in ("fill", "stroke"):
            v = el.get(attr)
            if v and v.lower() not in ("none", "currentcolor") and re.match(r"^#[0-9a-fA-F]{3,8}$", v):
                colors.add(v.lower())
    info["texts"] = entries
    info["colors"] = sorted(colors)
    info["labels"] = guess_labels(entries)
    info["ok"] = True
    return info


def guess_labels(entries):
    xlabel = ylabel = title = None
    for e in entries:
        t = e["text"].strip()
        tl = t.lower()
        if xlabel is None and re.search(r"2\s*[θθ]|2\s*theta|2theta", tl) and "intensity" not in tl and "count" not in tl:
            xlabel = t
        if ylabel is None and re.search(r"intensity|counts|a\.u\.|arbitrary", tl):
            ylabel = t
    return {"x": xlabel, "y": ylabel, "title": title}


def extract_pdf_text(path):
    index, note = {}, ""
    try:
        r = subprocess.run(["pdftotext", "-layout", path, "-"],
                           capture_output=True, text=True, timeout=90)
        if r.returncode == 0 and r.stdout.strip():
            pages = r.stdout.split("\f")
            for i, pg in enumerate(pages, 1):
                if pg.strip():
                    index[i] = pg[:4000]
            return index, note
        note = "pdftotext 无可用文本(returncode=%s)" % r.returncode
    except FileNotFoundError:
        note = "pdftotext 不可用"
    except Exception as e:
        note = "pdftotext 调用失败: %s" % e
    return index, note


def extract_script_info(path):
    text, _ = read_text(path)
    info = {"path": path, "xlabel": None, "ylabel": None, "title": None,
            "legends": [], "colors": [], "data_refs": []}
    for pat, key in ((r"xlabel\s*\(\s*['\"]([^'\"]+)['\"]", "xlabel"),
                     (r"set_xlabel\s*\(\s*['\"]([^'\"]+)['\"]", "xlabel"),
                     (r"ylabel\s*\(\s*['\"]([^'\"]+)['\"]", "ylabel"),
                     (r"set_ylabel\s*\(\s*['\"]([^'\"]+)['\"]", "ylabel"),
                     (r"title\s*\(\s*['\"]([^'\"]+)['\"]", "title")):
        m = re.search(pat, text)
        if m:
            info[key] = m.group(1)
    info["legends"] = re.findall(r"label\s*=\s*['\"]([^'\"]+)['\"]", text)
    info["colors"] = re.findall(r"color\s*=\s*['\"]([^'\"]+)['\"]", text)
    info["data_refs"] = re.findall(r"['\"]([^'\"]+\.(?:csv|tsv|dat|xy|txt))['\"]", text)
    return info


def parse_xy_data(path):
    text, errs = read_text(path)
    if not text.strip():
        return {"error": "空文件", "header_lines": 0}, errs
    rows, header_lines, sample_lines = [], 0, []
    for ln in text.splitlines():
        s = ln.strip()
        if not s or s[0] in "#!;%":
            header_lines += 1
            continue
        norm = re.sub(r"[,;\t]+", " ", s)
        parts = norm.split()
        nums, ok = [], True
        for p in parts:
            try:
                nums.append(float(p))
            except ValueError:
                ok = False
                break
        if ok and len(nums) >= 2:
            rows.append(nums)
            if len(sample_lines) < 3:
                sample_lines.append(s)
    if len(rows) < 2:
        return {"error": "未解析到两列数值", "header_lines": header_lines}, errs
    xs = [r[0] for r in rows]
    ys = [r[1] for r in rows]
    return {"x": xs, "y": ys, "n": len(rows), "x_min": min(xs), "x_max": max(xs),
            "header_lines": header_lines, "sample_lines": sample_lines}, errs


def find_peaks(xs, ys, min_prominence_frac=0.01, radius=3):
    n = len(ys)
    if n < 2 * radius + 1:
        return []
    ymax = max(ys)
    if ymax <= 0:
        return []
    yn = [y / ymax for y in ys]
    sm = yn[:]
    for i in range(1, n - 1):
        lo = max(0, i - radius)
        hi = min(n, i + radius + 1)
        sm[i] = sum(yn[lo:hi]) / (hi - lo)
    cand = []
    for i in range(radius, n - radius):
        window = sm[i - radius:i + radius + 1]
        if sm[i] == max(window) and sm[i] > 0.001 and window.count(max(window)) == 1:
            cand.append(i)
    out = []
    for i in cand:
        lm, j = sm[i], i - 1
        while j >= 0 and sm[j] <= sm[j + 1]:
            lm = min(lm, sm[j])
            j -= 1
        rm, j = sm[i], i + 1
        while j < n and sm[j] <= sm[j - 1]:
            rm = min(rm, sm[j])
            j += 1
        prom = sm[i] - max(lm, rm)
        if prom >= min_prominence_frac:
            out.append((i, xs[i], ys[i], sm[i], prom))
    out.sort(key=lambda t: -t[3])
    return out


def bragg_2theta(hkl, a_angstrom, wavelength=1.5406):
    try:
        h, k, l = (int(x) for x in hkl)
    except Exception:
        return None
    d = a_angstrom / math.sqrt(h * h + k * k + l * l)
    s = wavelength / (2 * d)
    if s > 1:
        return None
    return 2 * math.degrees(math.asin(s))


def d_from_2theta(two_theta_deg, wavelength=1.5406):
    s = math.sin(math.radians(two_theta_deg / 2.0))
    if s <= 0:
        return None
    return wavelength / (2 * s)


# ---------------------------------------------------------------------------
# XRD 自查（确定性检查；复杂判断由 Agent 依据 references/xrd-checklist.md 补充）
# ---------------------------------------------------------------------------

def run_checks(case_obj, svg_infos, data_parsed, script_infos, evidence_map, input_dir):
    findings = []

    def add(fid, severity, kind, claim, locator, quote, suggestion):
        findings.append({"id": fid, "severity": severity, "kind": kind, "claim": claim,
                         "locator": locator, "quote": quote, "suggestion": suggestion})

    all_texts = []
    for si in svg_infos:
        all_texts += [e["text"] for e in si.get("texts", [])]
    joined = " ".join(all_texts).lower()

    xlabel = None
    ylabel = None
    for si in svg_infos:
        if si.get("labels", {}).get("x"):
            xlabel = si["labels"]["x"]
        if si.get("labels", {}).get("y"):
            ylabel = si["labels"]["y"]
    if xlabel is None:
        for si in script_infos:
            if si.get("xlabel"):
                xlabel = si["xlabel"]
    if ylabel is None:
        for si in script_infos:
            if si.get("ylabel"):
                ylabel = si["ylabel"]

    # 1) X 轴量纲
    has_2theta = bool(re.search(r"2\s*[θθ]|2\s*theta|2theta", joined))
    has_deg = bool(re.search(r"°|degree|deg\b", joined))
    if xlabel and not (has_2theta and has_deg):
        add("chk_x_unit", "warn", "axis", "X 轴应标注衍射角 2θ 与单位 (°)",
            "svg/labels", xlabel, "改为 '2θ (°)' 或 '2θ (degree)'，并确认不是 θ（避免差 2 倍）")
    elif not xlabel and svg_infos:
        add("chk_x_missing", "warn", "axis", "未识别到 X 轴标签",
            "svg/labels", "", "补 '2θ (°)' 标签")

    # 2) Y 轴量纲
    has_intensity = bool(re.search(r"intensity|counts|a\.u\.|arbitrary", joined))
    if ylabel and not has_intensity:
        add("chk_y_unit", "warn", "axis", "Y 轴应为强度并注明 a.u. 或 counts",
            "svg/labels", ylabel, "改为 'Intensity (a.u.)' 或 'Intensity (counts)'")
    elif not ylabel and svg_infos:
        add("chk_y_missing", "warn", "axis", "未识别到 Y 轴强度标签",
            "svg/labels", "", "补 'Intensity (a.u.)' 标签")

    # 3) θ / 2θ 混淆
    if re.search(r"[^2]\s*θ\b|theta", joined) and not has_2theta:
        add("chk_theta_2theta", "error", "axis", "疑似把 2θ 误写为 θ（角度会差 2 倍）",
            "svg/labels", "文本中含 θ/theta 但未见 2θ", "统一改为 2θ")

    # 4) 数据角度范围
    for dp in data_parsed:
        if "x_min" not in dp:
            continue
        xmin, xmax = dp["x_min"], dp["x_max"]
        src = dp.get("source_ref", "")
        if xmax < 15:
            add("chk_x_range", "warn", "data", "数据 x 范围窄（可能是 q/Å⁻¹ 或 θ 而非 2θ）",
                src, "x∈[%.3f, %.3f]" % (xmin, xmax), "确认横轴量纲并校正标签")
        elif xmax > 200:
            add("chk_x_range", "warn", "data", "数据 x 上限 >200°，请确认单位",
                src, "xmax=%.3f" % xmax, "确认是否应为 2θ/° 或其他量纲")

    # 5) 图例与曲线数量一致性（SVG 颜色 vs 数据文件数）
    color_count = sum(len(si.get("colors", [])) for si in svg_infos)
    if color_count and data_parsed and color_count < len(data_parsed):
        add("chk_legend", "warn", "legend",
            "图例颜色数少于数据曲线数，可能出现颜色/图例错配",
            "svg/colors", "colors=%d datasets=%d" % (color_count, len(data_parsed)),
            "核对每条曲线的颜色与图例逐项一致")

    # 数据驱动的图元证据（渲染曲线/峰标记的来源）
    for dp in data_parsed:
        src = dp.get("source_ref", "")
        sample = " ; ".join(dp.get("sample_lines", [])[:2])
        add_evidence(
            evidence_map, "data",
            "数据文件含 %d 个 (x, intensity) 数值点，x∈[%.3f, %.3f]"
            % (dp.get("n", 0), dp.get("x_min", 0), dp.get("x_max", 0)),
            src, {"page": 1, "anchor": "sample rows"}, sample or "（数值采样）",
            status="confirmed" if sample else "inferred", basis="text",
            maps_to=["dataset:%s" % src], notes="")
        for (_i, px, py, _s, _pr) in find_peaks(dp.get("x", []), dp.get("y", []))[:5]:
            add_evidence(
                evidence_map, "peak",
                "在 x≈%.3f 处检出局部峰（用于峰标记）" % px,
                src, {"page": 1, "anchor": "local maximum"},
                "x=%.3f y=%.3f" % (px, py),
                status="confirmed", basis="text", maps_to=["dataset:%s" % src], notes="")

    # 写入 evidence_map
    for f in findings:
        quote = f["quote"] or "（由脚本启发式识别，需人工复核）"
        add_evidence(evidence_map, "check", f["claim"],
                     f["locator"].split("/")[0], f["locator"], quote,
                     status="confirmed" if f["quote"] else "inferred",
                     basis="text", maps_to=[f["id"]], notes=f["suggestion"])

    return {"findings": findings, "count": len(findings),
            "summary": {"xlabel": xlabel, "ylabel": ylabel, "svg_color_count": color_count,
                        "data_files": len(data_parsed)}}


# ---------------------------------------------------------------------------
# 图稿生成（纯标准库 SVG；可编辑、分层、带 data-evidence-id）
# ---------------------------------------------------------------------------

def xml_esc(s):
    return (str(s).replace("&", "&amp;").replace("<", "&lt;").replace(">", "&gt;")
            .replace('"', "&quot;").replace("'", "&apos;"))


def nice_ticks(lo, hi, target=7):
    if hi <= lo:
        hi = lo + 1.0
    span = hi - lo
    step = 10 ** math.floor(math.log10(span / max(1, target)))
    err = span / target / step
    if err >= 7.5:
        step *= 10
    elif err >= 3.5:
        step *= 5
    elif err >= 1.5:
        step *= 2
    start = math.ceil(lo / step) * step
    ticks, v = [], start
    while v <= hi + step * 1e-9:
        ticks.append(v)
        v += step
    return ticks, step


def _fmt(v):
    if abs(v - round(v)) < 1e-9:
        return str(int(round(v)))
    return ("%.3f" % v).rstrip("0").rstrip(".")


def render_svg(spec, out_path):
    w = int(spec.get("width", 1600))
    h = int(spec.get("height", 1000))
    ml, mr, mt, mb = 150, 70, 100, 140
    datasets = spec.get("datasets", [])
    title = spec.get("title", "")
    x_label = spec.get("x_label", "2θ (°)")
    y_label = spec.get("y_label", "Intensity (a.u.)")
    radiation = spec.get("radiation") or {}
    parts = ['<svg xmlns="http://www.w3.org/2000/svg" width="%d" height="%d" '
             'viewBox="0 0 %d %d">' % (w, h, w, h)]
    parts.append('<rect x="0" y="0" width="%d" height="%d" fill="#ffffff"/>' % (w, h))
    parts.append('<g data-layer="background" data-evidence-id="canvas">')
    parts.append('<rect x="%d" y="%d" width="%d" height="%d" fill="#fbfbfd" '
                 'stroke="#333333" stroke-width="2"/>' % (ml, mt, w - ml - mr, h - mt - mb))
    parts.append('</g>')

    if not datasets:
        parts.append('<g data-layer="notice"><text x="%d" y="%d" font-size="28" '
                     'fill="#555555">无可绘制数据：请补齐材料后重跑 repair</text></g>'
                     % (ml, mt + 60))
        parts.append('</svg>')
        _write(parts, out_path)
        return

    xmin = float(spec.get("x_min", 0))
    xmax = float(spec.get("x_max", 90))
    if "x_min" not in spec and datasets:
        xs0 = [p for ds in datasets for p in ds.get("x", [])]
        if xs0:
            xmin, xmax = min(xs0), max(xs0)
    if xmax <= xmin:
        xmax = xmin + 10.0

    norms = []
    for ds in datasets:
        ys = [abs(v) for v in ds.get("y", [])]
        ym = max(ys) if ys else 1.0
        if ym <= 0:
            ym = 1.0
        norms.append(ym)
    offsets = [float(ds.get("offset", i)) for i, ds in enumerate(datasets)]
    total = max(offsets) + 1.0 if offsets else 1.0

    def X(x):
        return ml + (x - xmin) / (xmax - xmin) * (w - ml - mr)

    def Y(v):
        return (h - mb) - (v / total) * (h - mt - mb)

    # 网格与刻度
    ticks, _step = nice_ticks(xmin, xmax)
    parts.append('<g data-layer="grid" stroke="#e0e0e0" stroke-width="1">')
    for t in ticks:
        parts.append('<line x1="%.1f" y1="%d" x2="%.1f" y2="%d"/>' % (X(t), mt, X(t), h - mb))
    for gy in range(0, 6):
        yv = gy / 5.0
        yy = (h - mb) - (yv * (max(offsets) + 1.0) / total) * (h - mt - mb)
        parts.append('<line x1="%d" y1="%.1f" x2="%d" y2="%.1f"/>' % (ml, yy, w - mr, yy))
    parts.append('</g>')

    parts.append('<g data-layer="axes" stroke="#000000" fill="#000000" font-family="DejaVu Sans, Arial, sans-serif">')
    parts.append('<line x1="%d" y1="%d" x2="%d" y2="%d" stroke-width="2"/>' % (ml, h - mb, w - mr, h - mb))
    parts.append('<line x1="%d" y1="%d" x2="%d" y2="%d" stroke-width="2"/>' % (ml, h - mb, ml, mt))
    for t in ticks:
        parts.append('<line x1="%.1f" y1="%d" x2="%.1f" y2="%d" stroke-width="2"/>' % (X(t), h - mb, X(t), h - mb + 8))
        parts.append('<text x="%.1f" y="%d" font-size="20" text-anchor="middle">%s</text>'
                     % (X(t), h - mb + 34, _fmt(t)))
    # x 标签
    parts.append('<text x="%.1f" y="%d" font-size="26" text-anchor="middle" '
                 'data-evidence-id="axis-x">%s</text>' % (ml + (w - ml - mr) / 2, h - 40, xml_esc(x_label)))
    # y 标签（旋转）
    parts.append('<text x="%d" y="%.1f" font-size="26" text-anchor="middle" '
                 'transform="rotate(-90 %d %.1f)" data-evidence-id="axis-y">%s</text>'
                 % (48, mt + (h - mt - mb) / 2, 48, mt + (h - mt - mb) / 2, xml_esc(y_label)))
    # 相对强度刻度
    for gy in range(0, 6):
        yy = (h - mb) - (gy / 5.0) * (h - mt - mb)
        parts.append('<line x1="%d" y1="%.1f" x2="%d" y2="%.1f" stroke-width="2"/>' % (ml - 8, yy, ml, yy))
        parts.append('<text x="%d" y="%.1f" font-size="18" text-anchor="end">%.1f</text>' % (ml - 14, yy + 6, gy / 5.0))
    parts.append('</g>')

    # 曲线
    parts.append('<g data-layer="data">')
    for i, ds in enumerate(datasets):
        color = ds.get("color") or PALETTE[i % len(PALETTE)]
        evid = ds.get("evidence_id") or ("ds_%d" % i)
        src = ds.get("source_ref") or ""
        xs = ds.get("x", [])
        ys = ds.get("y", [])
        off = offsets[i]
        pts = []
        for x, y in zip(xs, ys):
            pts.append("%.2f,%.2f" % (X(x), Y(off + y / norms[i])))
        parts.append('<polyline points="%s" fill="none" stroke="%s" stroke-width="2.5" '
                     'stroke-linejoin="round" data-evidence-id="%s" data-source-ref="%s"/>'
                     % (" ".join(pts), color, xml_esc(evid), xml_esc(src)))
        # 峰值标记
        peaks = ds.get("peaks") or []
        for j, pk in enumerate(peaks[:20]):
            try:
                px = float(pk.get("x"))
            except (TypeError, ValueError):
                continue
            py = Y(off + (pk.get("y", 0.0)) / norms[i]) if pk.get("y") is not None else Y(off + 1.0)
            lab = pk.get("label") or pk.get("hkl") or ("%.1f°" % px)
            parts.append('<circle cx="%.1f" cy="%.1f" r="4.5" fill="%s" stroke="#ffffff" '
                         'stroke-width="1" data-evidence-id="%s"/>' % (X(px), py, color, xml_esc(evid)))
            parts.append('<text x="%.1f" y="%.1f" font-size="17" text-anchor="middle" '
                         'fill="%s">%s</text>' % (X(px), py - 10, color, xml_esc(lab)))
    parts.append('</g>')

    # 图例
    if spec.get("legend", True) and datasets:
        lx, ly = w - mr - 250, mt + 20
        parts.append('<g data-layer="legend" font-size="18" fill="#222222">')
        for i, ds in enumerate(datasets):
            color = ds.get("color") or PALETTE[i % len(PALETTE)]
            label = ds.get("label") or ("curve_%d" % i)
            parts.append('<line x1="%d" y1="%d" x2="%d" y2="%d" stroke="%s" stroke-width="4"/>'
                         % (lx, ly + 10, lx + 36, ly + 10, color))
            parts.append('<text x="%d" y="%d">%s</text>' % (lx + 44, ly + 15, xml_esc(label)))
            ly += 30
        parts.append('</g>')

    # 标题与辐射源说明
    if title:
        parts.append('<text x="%.1f" y="%d" font-size="28" text-anchor="middle" fill="#111111">%s</text>'
                     % (ml + (w - ml - mr) / 2, 46, xml_esc(title)))
    if radiation.get("source") or radiation.get("wavelength"):
        note = "Radiation: %s" % (radiation.get("source") or "")
        if radiation.get("wavelength"):
            note += " λ=%.4f Å" % float(radiation.get("wavelength"))
        parts.append('<text x="%d" y="%d" font-size="17" fill="#555555">%s</text>' % (ml, 46, xml_esc(note)))

    parts.append('</svg>')
    _write(parts, out_path)


def _write(parts, out_path):
    os.makedirs(os.path.dirname(os.path.abspath(out_path)), exist_ok=True)
    with open(out_path, "w", encoding="utf-8") as f:
        f.write("\n".join(parts))
        f.write("\n")


def svg_inventory(path):
    try:
        ET.parse(path)
        size = os.path.getsize(path)
        return {"ok": True, "bytes": size, "valid_xml": True}
    except Exception as e:
        return {"ok": False, "valid_xml": False, "error": str(e)}


# ---------------------------------------------------------------------------
# 修复策略：有数据→重绘；有 SVG→原位编辑；仅栅格→标注覆盖层
# ---------------------------------------------------------------------------

def build_spec_from_data(case_obj, data_paths, input_dir, script_infos=None):
    datasets = []
    rad = {"source": "Cu Kα", "wavelength": 1.5406}
    labels = []
    if isinstance(case_obj, dict):
        r0 = case_obj.get("radiation") or {}
        if isinstance(r0, dict):
            if r0.get("source") or r0.get("name"):
                rad["source"] = r0.get("source") or r0.get("name")
            wl = r0.get("wavelength") or r0.get("lambda") or r0.get("wavelength_angstrom")
            if wl is not None:
                try:
                    rad["wavelength"] = float(wl)
                except (TypeError, ValueError):
                    pass
        for k in ("sample", "samples", "phases", "labels", "materials"):
            v = case_obj.get(k)
            if isinstance(v, list):
                for it in v:
                    if isinstance(it, str):
                        labels.append(it)
                    elif isinstance(it, dict):
                        for lk in ("name", "label", "phase", "formula"):
                            if it.get(lk):
                                labels.append(str(it[lk]))
                                break
    for i, p in enumerate(data_paths):
        parsed, _errs = parse_xy_data(p)
        if "x" not in parsed:
            continue
        label = labels[i] if i < len(labels) else os.path.splitext(os.path.basename(p))[0]
        color = PALETTE[i % len(PALETTE)]
        peaks = find_peaks(parsed["x"], parsed["y"])
        peak_objs = [{"x": round(px, 3), "y": py, "label": "%.1f°" % px}
                     for (_i, px, py, _s, _pr) in peaks[:14]]
        datasets.append({
            "label": label, "color": color, "x": parsed["x"], "y": parsed["y"],
            "offset": i, "peaks": peak_objs,
            "source_ref": os.path.relpath(p, input_dir),
            "evidence_id": "ev_ds_%02d" % (i + 1),
        })
    x_label = "2θ (°)"
    y_label = "Intensity (a.u.)"
    if script_infos:
        for si in script_infos:
            if si.get("xlabel"):
                x_label = si["xlabel"]
            if si.get("ylabel"):
                y_label = si["ylabel"]
    # 不预设 x_min/x_max：让渲染器从数据集本身推导，避免把数据压到画布之外
    return {"figure_type": "xrd_pattern", "width": 1600, "height": 1000,
            "title": (case_obj or {}).get("title", "") if isinstance(case_obj, dict) else "",
            "x_label": x_label, "y_label": y_label,
            "radiation": rad, "datasets": datasets, "legend": True}


def repair_existing_svg(svg_path, out_path, check_report):
    text, _ = read_text(svg_path)
    src = text
    fixes = []
    xlabel = None
    ylabel = None
    for f in check_report.get("findings", []):
        if f["id"] in ("chk_x_missing", "chk_x_unit"):
            xlabel = "2θ (°)"
        if f["id"] in ("chk_y_missing", "chk_y_unit"):
            ylabel = "Intensity (a.u.)"
    if xlabel:
        text = re.sub(r"(?i)2?\s*[θθ]?\s*\(?\s*(?:degree|deg|°)", "2θ (°)", text, count=1)
        if "2θ (°)" not in text and "2θ" not in text and "2theta" not in text.lower():
            text = text.replace("</svg>", _xlabel_snippet(xlabel) + "\n</svg>")
        fixes.append("xlabel -> %s" % xlabel)
    if ylabel:
        if "Intensity" not in text and "intensity" not in text:
            text = text.replace("</svg>", _ylabel_snippet(ylabel) + "\n</svg>")
        fixes.append("ylabel -> %s" % ylabel)
    _write([text], out_path)
    return fixes


def _xlabel_snippet(label):
    return ('<text x="50%" y="95%" font-size="24" text-anchor="middle" fill="#000000" '
            'data-evidence-id="axis-x-fix">%s</text>' % xml_esc(label))


def _ylabel_snippet(label):
    return ('<text x="3%" y="50%" font-size="24" text-anchor="middle" fill="#000000" '
            'transform="rotate(-90 3% 50%)" data-evidence-id="axis-y-fix">%s</text>' % xml_esc(label))


def make_annotation_overlay(raster_path, out_dir, check_report):
    """仅栅格输入时：复制栅格并叠加修正标签层，不伪装成矢量重绘。"""
    base = os.path.basename(raster_path)
    copied = os.path.join(out_dir, "source_" + base)
    try:
        import shutil
        shutil.copyfile(raster_path, copied)
    except Exception:
        copied = raster_path
    svg_path = os.path.join(out_dir, "figure.svg")
    w, h = 1600, 1000
    parts = ['<svg xmlns="http://www.w3.org/2000/svg" width="%d" height="%d" '
             'viewBox="0 0 %d %d">' % (w, h, w, h)]
    parts.append('<rect width="%d" height="%d" fill="#ffffff"/>' % (w, h))
    parts.append('<image href="%s" x="60" y="60" width="%d" height="%d" '
                 'preserveAspectRatio="xMidYMid meet" data-evidence-id="source-raster"/>'
                 % (xml_esc(os.path.basename(copied)), w - 120, h - 240))
    parts.append('<g font-size="20" fill="#000000" data-layer="overlay-labels">')
    parts.append('<text x="%d" y="%d" text-anchor="middle" data-evidence-id="axis-x-fix">2θ (°)</text>'
                 % (w // 2, h - 20))
    parts.append('<text x="%d" y="%d" text-anchor="middle" transform="rotate(-90 %d %d)" '
                 'data-evidence-id="axis-y-fix">Intensity (a.u.)</text>'
                 % (36, h // 2, 36, h // 2))
    n = check_report.get("count", 0)
    parts.append('<text x="%d" y="%d" font-size="16" fill="#b00020">%d 项待人工复核（见 result.json check_report）</text>'
                 % (60, 42, n))
    parts.append('</g></svg>')
    _write(parts, svg_path)
    return svg_path, copied


# ---------------------------------------------------------------------------
# 导出（外部渲染器优先，纯标准库光栅化降级）
# ---------------------------------------------------------------------------

def export_svg(svg_path, out_dir, work):
    records = []
    base = os.path.splitext(os.path.basename(svg_path))[0]
    png_out = os.path.join(out_dir, base + ".png")
    pdf_out = os.path.join(out_dir, base + ".pdf")
    spec = load_json(os.path.join(work, "figure_spec.json"))[0] or {}
    png_ok, png_info = _convert_png(svg_path, png_out)
    if not png_ok:
        raster_ok = rasterize_png(spec, png_out)
        if raster_ok:
            png_ok, png_info = True, {"tool": "pure-python", "width_px": 1200,
                                      "height_px": 750, "dpi": 96, "color_space": "RGB",
                                      "font_check": "bitmap-minimal",
                                      "note": "无外部渲染器，降级为纯标准库光栅化"}
        else:
            png_info["note"] = "PNG 导出失败"
    records.append({"path": base + ".png", "format": "png", "ok": png_ok, **png_info})
    pdf_ok, pdf_info = _convert_pdf(svg_path, pdf_out)
    if not pdf_ok:
        pdf_info["note"] = "PDF 导出失败（无可用渲染器）"
    records.append({"path": base + ".pdf", "format": "pdf", "ok": pdf_ok, **pdf_info})
    save_json(os.path.join(work, "export_records.json"),
              {"svg": svg_path, "records": records, "time": now_iso()})
    return records


def _find_tool(names):
    for n in names:
        try:
            r = subprocess.run([n, "--version"], capture_output=True, text=True, timeout=30)
            if r.returncode == 0 or r.stdout or r.stderr:
                return n
        except FileNotFoundError:
            continue
        except Exception:
            continue
    return None


def _convert_png(svg_path, out):
    for tool in ("rsvg-convert", "inkscape", "magick", "convert"):
        cmd = None
        if tool == "rsvg-convert":
            cmd = [tool, "-w", "1600", "-h", "1000", "-b", "#ffffff", "-o", out, svg_path]
        elif tool == "inkscape":
            cmd = [tool, svg_path, "--export-type=png", "--export-filename", out,
                   "--export-width", "1600", "--export-background", "#ffffff"]
        elif tool in ("magick", "convert"):
            cmd = [tool, "-density", "300", "-background", "white", svg_path, out]
        if not cmd:
            continue
        try:
            r = subprocess.run(cmd, capture_output=True, text=True, timeout=180)
            if r.returncode == 0 and os.path.exists(out):
                return True, {"tool": tool, "width_px": 1600, "height_px": 1000,
                              "dpi": 300, "color_space": "RGB", "font_check": "rasterized"}
        except Exception:
            continue
    try:
        import cairosvg  # noqa
        cairosvg.svg2png(url=svg_path, write_to=out, output_width=1600, output_height=1000,
                         background_color="white")
        if os.path.exists(out):
            return True, {"tool": "cairosvg", "width_px": 1600, "height_px": 1000,
                          "dpi": 300, "color_space": "RGB", "font_check": "rasterized"}
    except Exception:
        pass
    return False, {"tool": None}


def _convert_pdf(svg_path, out):
    for tool in ("rsvg-convert", "inkscape", "magick", "convert"):
        cmd = None
        if tool == "rsvg-convert":
            cmd = [tool, "-f", "pdf", "-o", out, svg_path]
        elif tool == "inkscape":
            cmd = [tool, svg_path, "--export-type=pdf", "--export-filename", out]
        elif tool in ("magick", "convert"):
            cmd = [tool, svg_path, out]
        if not cmd:
            continue
        try:
            r = subprocess.run(cmd, capture_output=True, text=True, timeout=180)
            if r.returncode == 0 and os.path.exists(out):
                return True, {"tool": tool, "font_check": "embedded-or-vector"}
        except Exception:
            continue
    try:
        import cairosvg  # noqa
        cairosvg.svg2pdf(url=svg_path, write_to=out)
        if os.path.exists(out):
            return True, {"tool": "cairosvg", "font_check": "embedded-or-vector"}
    except Exception:
        pass
    return False, {"tool": None}


# ---------------------------------------------------------------------------
# 纯标准库 PNG 光栅化（轴 + 曲线 + 峰值 + 位图字体标签，降级用）
# ---------------------------------------------------------------------------

FONT = {}
_font_raw = {
    "0": [".###.", "#...#", "#..##", "#.#.#", "##..#", "#...#", ".###."],
    "1": ["..#..", ".##..", "..#..", "..#..", "..#..", "..#..", ".###."],
    "2": [".###.", "#...#", "....#", "...#.", "..#..", ".#...", "#####"],
    "3": [".###.", "#...#", "....#", "..##.", "....#", "#...#", ".###."],
    "4": ["...#.", "..##.", ".#.#.", "#..#.", "#####", "...#.", "...#."],
    "5": ["#####", "#....", "####.", "....#", "....#", "#...#", ".###."],
    "6": ["..##.", ".#...", "#....", "####.", "#...#", "#...#", ".###."],
    "7": ["#####", "....#", "...#.", "..#..", ".#...", ".#...", ".#..."],
    "8": [".###.", "#...#", "#...#", ".###.", "#...#", "#...#", ".###."],
    "9": [".###.", "#...#", "#...#", ".####", "....#", "...#.", ".##.."],
    "A": [".###.", "#...#", "#...#", "#####", "#...#", "#...#", "#...#"],
    "B": ["####.", "#...#", "#...#", "####.", "#...#", "#...#", "####."],
    "C": [".###.", "#...#", "#....", "#....", "#....", "#...#", ".###."],
    "D": ["####.", "#...#", "#...#", "#...#", "#...#", "#...#", "####."],
    "E": ["#####", "#....", "#....", "####.", "#....", "#....", "#####"],
    "F": ["#####", "#....", "#....", "####.", "#....", "#....", "#...."],
    "G": [".###.", "#...#", "#....", "#..##", "#...#", "#...#", ".###."],
    "H": ["#...#", "#...#", "#...#", "#####", "#...#", "#...#", "#...#"],
    "I": [".###.", "..#..", "..#..", "..#..", "..#..", "..#..", ".###."],
    "J": ["..###", "...#.", "...#.", "...#.", "...#.", "#..#.", ".##.."],
    "K": ["#...#", "#..#.", "#.#..", "##...", "#.#..", "#..#.", "#...#"],
    "L": ["#....", "#....", "#....", "#....", "#....", "#....", "#####"],
    "M": ["#...#", "##.##", "#.#.#", "#.#.#", "#...#", "#...#", "#...#"],
    "N": ["#...#", "##..#", "#.#.#", "#..##", "#...#", "#...#", "#...#"],
    "O": [".###.", "#...#", "#...#", "#...#", "#...#", "#...#", ".###."],
    "P": ["####.", "#...#", "#...#", "####.", "#....", "#....", "#...."],
    "Q": [".###.", "#...#", "#...#", "#...#", "#.#.#", "#..#.", ".##.#"],
    "R": ["####.", "#...#", "#...#", "####.", "#.#..", "#..#.", "#...#"],
    "S": [".####", "#....", "#....", ".###.", "....#", "....#", "####."],
    "T": ["#####", "..#..", "..#..", "..#..", "..#..", "..#..", "..#.."],
    "U": ["#...#", "#...#", "#...#", "#...#", "#...#", "#...#", ".###."],
    "V": ["#...#", "#...#", "#...#", "#...#", "#...#", ".#.#.", "..#.."],
    "W": ["#...#", "#...#", "#...#", "#.#.#", "#.#.#", "##.##", "#...#"],
    "X": ["#...#", "#...#", ".#.#.", "..#..", ".#.#.", "#...#", "#...#"],
    "Y": ["#...#", "#...#", ".#.#.", "..#..", "..#..", "..#..", "..#.."],
    "Z": ["#####", "....#", "...#.", "..#..", ".#...", "#....", "#####"],
    "a": [".....", ".....", ".###.", "....#", ".####", "#...#", ".####"],
    "b": ["#....", "#....", "####.", "#...#", "#...#", "#...#", "####."],
    "c": [".....", ".....", ".###.", "#....", "#....", "#...#", ".###."],
    "d": ["....#", "....#", ".####", "#...#", "#...#", "#...#", ".####"],
    "e": [".....", ".....", ".###.", "#...#", "#####", "#....", ".###."],
    "f": ["..##.", ".#..#", ".#...", "###..", ".#...", ".#...", ".#..."],
    "g": [".....", ".....", ".####", "#...#", "#...#", ".####", "....#"],
    "h": ["#....", "#....", "####.", "#...#", "#...#", "#...#", "#...#"],
    "i": ["..#..", ".....", ".##..", "..#..", "..#..", "..#..", ".###."],
    "j": ["...#.", ".....", "..##.", "...#.", "...#.", "...#.", "#..#."],
    "k": ["#....", "#....", "#..#.", "#.#..", "##...", "#.#..", "#..#."],
    "l": [".##..", "..#..", "..#..", "..#..", "..#..", "..#..", ".###."],
    "m": [".....", ".....", "##.#.", "#.#.#", "#.#.#", "#.#.#", "#.#.#"],
    "n": [".....", ".....", "####.", "#...#", "#...#", "#...#", "#...#"],
    "o": [".....", ".....", ".###.", "#...#", "#...#", "#...#", ".###."],
    "p": [".....", ".....", "####.", "#...#", "#...#", "####.", "#...."],
    "q": [".....", ".....", ".####", "#...#", "#...#", ".####", "....#"],
    "r": [".....", ".....", "#.##.", "##..#", "#....", "#....", "#...."],
    "s": [".....", ".....", ".####", "#....", ".###.", "....#", "####."],
    "t": [".#...", ".#...", "###..", ".#...", ".#...", ".#..#", "..##."],
    "u": [".....", ".....", "#...#", "#...#", "#...#", "#...#", ".####"],
    "v": [".....", ".....", "#...#", "#...#", "#...#", ".#.#.", "..#.."],
    "w": [".....", ".....", "#...#", "#.#.#", "#.#.#", "#.#.#", ".#.#."],
    "x": [".....", ".....", "#...#", ".#.#.", "..#..", ".#.#.", "#...#"],
    "y": [".....", ".....", "#...#", "#...#", "#...#", ".####", "....#"],
    "z": [".....", ".....", "#####", "...#.", "..#..", ".#...", "#####"],
    " ": [".....", ".....", ".....", ".....", ".....", ".....", "....."],
    ".": [".....", ".....", ".....", ".....", ".....", ".##..", ".##.."],
    ",": [".....", ".....", ".....", ".....", "..##.", "..#..", ".#..."],
    "(": ["...#.", "..#..", ".#...", ".#...", ".#...", "..#..", "...#."],
    ")": [".#...", "..#..", "...#.", "...#.", "...#.", "..#..", ".#..."],
    "-": [".....", ".....", ".....", "#####", ".....", ".....", "....."],
    "/": ["....#", "....#", "...#.", "..#..", ".#...", "#....", "#...."],
    "+": [".....", "..#..", "..#..", "#####", "..#..", "..#..", "....."],
    "=": [".....", ".....", "#####", ".....", "#####", ".....", "....."],
    "%": ["##..#", "##..#", "...#.", "..#..", ".#...", "#..##", "#..##"],
    "°": [".##..", "#..#.", "#..#.", ".##..", ".....", ".....", "....."],
    "θ": [".###.", "#...#", "#...#", "#####", "#...#", "#...#", ".###."],
    "λ": ["....#", "...##", "...#.", "..#..", ".#...", "#...#", "#...#"],
    "Å": [".##..", "#..#.", ".###.", "#...#", "#####", "#...#", "#...#"],
    "µ": ["#...#", "#...#", "#...#", "#...#", "#...#", "##..#", ".#..."],
    "α": [".....", ".....", ".##..", "#..#.", "#..#.", "#..##", ".##.#"],
    "×": [".....", ".....", "#...#", ".#.#.", "..#..", ".#.#.", "#...#"],
}
for _ch, _rows in _font_raw.items():
    FONT[_ch] = tuple(sum((1 << (4 - c)) for c in range(5) if r[c] == "#") for r in _rows)


def rasterize_png(spec, out_path, width=1200, height=750):
    datasets = spec.get("datasets", []) if isinstance(spec, dict) else []
    if not datasets:
        return False
    img = [[(255, 255, 255) for _ in range(width)] for _ in range(height)]

    def setpx(x, y, color):
        if 0 <= x < width and 0 <= y < height:
            img[int(y)][int(x)] = color

    def line(x0, y0, x1, y1, color):
        x0, y0, x1, y1 = int(round(x0)), int(round(y0)), int(round(x1)), int(round(y1))
        dx, dy = abs(x1 - x0), -abs(y1 - y0)
        sx = 1 if x0 < x1 else -1
        sy = 1 if y0 < y1 else -1
        err = dx + dy
        while True:
            setpx(x0, y0, color)
            if x0 == x1 and y0 == y1:
                break
            e2 = 2 * err
            if e2 >= dy:
                err += dy
                x0 += sx
            if e2 <= dx:
                err += dx
                y0 += sy

    def text(s, x, y, color, scale=1, vertical=False):
        cx, cy = x, y
        for ch in s:
            g = FONT.get(ch)
            if g is None:
                if vertical:
                    cy += 7 * scale
                else:
                    cx += 6 * scale
                continue
            for row in range(7):
                bits = g[row]
                for col in range(5):
                    if bits & (1 << (4 - col)):
                        for sx in range(scale):
                            for sy in range(scale):
                                setpx(cx + col * scale + sx, cy + row * scale + sy, color)
            if vertical:
                cy += 7 * scale
            else:
                cx += 6 * scale

    ml, mr, mt, mb = 110, 40, 50, 70
    xmin = float(spec.get("x_min", 0) or 0)
    xmax = float(spec.get("x_max", 90) or 90)
    if "x_min" not in spec:
        xs0 = [p for ds in datasets for p in ds.get("x", [])]
        if xs0:
            xmin, xmax = min(xs0), max(xs0)
    if xmax <= xmin:
        xmax = xmin + 10.0
    norms = []
    for ds in datasets:
        ys = [abs(v) for v in ds.get("y", [])]
        ym = max(ys) if ys else 1.0
        if ym <= 0:
            ym = 1.0
        norms.append(ym)
    offsets = [float(ds.get("offset", i)) for i, ds in enumerate(datasets)]
    total = max(offsets) + 1.0

    def X(x):
        return ml + (x - xmin) / (xmax - xmin) * (width - ml - mr)

    def Y(v):
        return (height - mb) - (v / total) * (height - mt - mb)

    black, gray = (30, 30, 30), (210, 210, 210)
    line(ml, mt, ml, height - mb, black)
    line(ml, height - mb, width - mr, height - mb, black)
    ticks, _ = nice_ticks(xmin, xmax)
    for t in ticks:
        line(X(t), height - mb, X(t), height - mb + 6, black)
        text(_fmt(t), int(X(t)) - 10, height - mb + 10, black)
    for gy in range(0, 6):
        yy = (height - mb) - (gy / 5.0) * (height - mt - mb)
        lab = _fmt(gy / 5.0)
        line(ml - 6, yy, ml, yy, black)
        text(lab, int(ml - 8 - 6 * len(lab)), int(yy) - 3, black)
    text(spec.get("x_label", "2θ (°)"), int(ml + (width - ml - mr) / 2 - 24), height - 22, black)
    text(spec.get("y_label", "Intensity (a.u.)"), 18, int(mt + (height - mt - mb) / 2 + 10), black, vertical=True)

    for i, ds in enumerate(datasets):
        color = _hex_to_rgb(ds.get("color") or PALETTE[i % len(PALETTE)])
        xs = ds.get("x", [])
        ys = ds.get("y", [])
        off = offsets[i]
        prev = None
        for x, y in zip(xs, ys):
            px, py = int(round(X(x))), int(round(Y(off + y / norms[i])))
            if prev is not None:
                line(prev[0], prev[1], px, py, color)
            prev = (px, py)
        for pk in ds.get("peaks", [])[:14]:
            try:
                px = float(pk.get("x"))
            except (TypeError, ValueError):
                continue
            py = int(round(Y(off + 1.0)))
            lab = pk.get("label") or ("%.1f°" % px)
            line(X(px) - 4, py, X(px) + 4, py, color)
            line(X(px), py - 4, X(px), py + 4, color)
            text(lab, int(X(px)) - 14, py - 14, color)

    # 图例
    lx, ly = width - mr - 190, mt + 8
    for i, ds in enumerate(datasets):
        color = _hex_to_rgb(ds.get("color") or PALETTE[i % len(PALETTE)])
        line(lx, ly + 4, lx + 26, ly + 4, color)
        text(ds.get("label") or ("curve_%d" % i), lx + 32, ly, (40, 40, 40))
        ly += 16

    _write_png(img, out_path)
    return True


def _hex_to_rgb(h):
    h = h.lstrip("#")
    if len(h) == 3:
        h = "".join(c * 2 for c in h)
    return tuple(int(h[i:i + 2], 16) for i in (0, 2, 4))


def _write_png(pixels, path):
    hgt = len(pixels)
    wid = len(pixels[0]) if hgt else 0
    raw = bytearray()
    for row in pixels:
        raw.append(0)
        for (r, g, b) in row:
            raw.extend((r & 255, g & 255, b & 255))

    def chunk(tag, data):
        c = struct.pack(">I", len(data)) + tag + data
        c += struct.pack(">I", zlib.crc32(tag + data) & 0xffffffff)
        return c

    ihdr = struct.pack(">IIBBBBB", wid, hgt, 8, 2, 0, 0, 0)
    png = b"\x89PNG\r\n\x1a\n" + chunk(b"IHDR", ihdr)
    png += chunk(b"IDAT", zlib.compress(bytes(raw), 9))
    png += chunk(b"IEND", b"")
    with open(path, "wb") as f:
        f.write(png)


# ---------------------------------------------------------------------------
# 校验 / 合并
# ---------------------------------------------------------------------------

def validate_result(result_path, output_dir):
    errors, warnings = [], []
    if not os.path.exists(result_path):
        return ["result.json 不存在: %s" % result_path], warnings
    res, errs = load_json(result_path)
    if res is None:
        return ["result.json 不可解析"], warnings
    if not isinstance(res, dict):
        return ["result.json 顶层应为对象"], warnings
    if not str(res.get("case_id", "")).strip():
        errors.append("缺少 case_id")
    if res.get("status") not in ("complete", "partial", "failed", "insufficient_evidence", "input_error", "ok"):
        warnings.append("status 值非常规: %r" % res.get("status"))
    if not isinstance(res.get("change_log"), list):
        errors.append("change_log 应为数组")
    for ev in res.get("evidence_map", []):
        if not isinstance(ev, dict):
            errors.append("evidence_map 含非对象项")
            continue
        if "locator" not in ev or not ev.get("locator"):
            errors.append("%s 缺少 locator" % ev.get("id", "?"))
        if "quote" not in ev:
            errors.append("%s 缺少 quote" % ev.get("id", "?"))
    for key in ("primary_outputs", "editable_source_files"):
        for item in res.get(key, []):
            if isinstance(item, dict) and item.get("path"):
                p = os.path.join(output_dir, item["path"])
                if not os.path.exists(p):
                    errors.append("%s 引用的产物缺失: %s" % (key, item["path"]))
    for item in res.get("export_files", []):
        # 仅对声明成功的导出件做存在性校验；失败项须如实记录且不误报
        if isinstance(item, dict) and item.get("ok") is True and item.get("path"):
            p = os.path.join(output_dir, item["path"])
            if not os.path.exists(p):
                errors.append("export_files 声明的产物缺失: %s" % item["path"])
    return errors, warnings


def build_provenance(ev_list, spec):
    prov = []
    for ev in ev_list:
        prov.append({
            "element": ev.get("id"), "kind": "evidence", "evidence_id": ev.get("id"),
            "source_ref": ev.get("source_ref"), "mapping": ev.get("claim"),
            "version": "v1", "confirmed": ev.get("status") == "confirmed",
        })
    for i, ds in enumerate((spec or {}).get("datasets", [])):
        prov.append({
            "element": "curve_%d" % i, "kind": "entity", "evidence_id": ds.get("evidence_id"),
            "source_ref": ds.get("source_ref"), "mapping": "label=%s color=%s" % (ds.get("label"), ds.get("color")),
            "version": "v1", "confirmed": bool(ds.get("source_ref")),
        })
    return prov


def build_sources(materials, input_dir):
    out = []
    for m in materials:
        out.append({
            "ref": os.path.basename(m), "path": m, "locator": "auto",
            "used_for": classify(m), "sha256_short": sha256_short(m),
        })
    return out


def merge_result(result_path, work, input_dir):
    res, _ = load_json(result_path)
    if not isinstance(res, dict):
        res = make_skeleton({"case_id": "unknown", "case_keys": []})
    ev = load_json(os.path.join(work, "evidence_map.json"))[0] or []
    chk = load_json(os.path.join(work, "check_report.json"))[0] or {}
    spec = load_json(os.path.join(work, "figure_spec.json"))[0] or {}
    recs = load_json(os.path.join(work, "export_records.json"))[0] or {}
    case_path, _task, materials, _w = discover_inputs(input_dir)

    res["evidence_map"] = ev
    res["check_report"] = chk
    res["provenance"] = build_provenance(ev, spec)
    res["sources"] = build_sources(materials, input_dir)

    svg_path = os.path.join(os.path.dirname(result_path), "figure.svg")
    if os.path.exists(svg_path):
        res["primary_outputs"] = [{"path": "figure.svg", "kind": "svg"}]
        res["editable_source_files"] = [
            {"path": "figure.svg", "kind": "svg", "layers": True,
             "editable_text": True, "note": "分层 SVG，data-evidence-id 可复核"}
        ]
    exports = []
    for r in (recs.get("records") or []):
        p = r.get("path")
        full = os.path.join(os.path.dirname(result_path), p)
        if p and os.path.exists(full):
            exports.append(r)
        else:
            r2 = dict(r)
            r2["note"] = (r2.get("note", "") + " 文件缺失").strip()
            exports.append(r2)
    res["export_files"] = exports

    for f in chk.get("findings", []):
        if f.get("severity") == "error":
            res.setdefault("uncertainty", []).append({
                "item": f["id"], "reason": f["claim"], "impact": "图面可能错误",
                "mitigation": f.get("suggestion", ""),
            })
    if not materials:
        res.setdefault("uncertainty", []).append({
            "item": "materials", "reason": "未发现材料文件",
            "impact": "无法完成实体抽取与修复", "mitigation": "补齐输入后重跑",
        })

    # 状态判定
    has_figure = os.path.exists(svg_path)
    has_export = any(x.get("ok") for x in (recs.get("records") or []))
    err_sev = any(f.get("severity") == "error" for f in chk.get("findings", []))
    if has_figure and has_export and not err_sev:
        res["status"] = "complete"
    elif has_figure or (materials and ev):
        res["status"] = "partial"
    elif not materials:
        res["status"] = "insufficient_evidence"
    else:
        res["status"] = "failed"
    log_change(res, "merge", "status=%s evidence=%d provenance=%d" %
               (res["status"], len(ev), len(res["provenance"])))
    save_json(result_path, res)
    return res


# ---------------------------------------------------------------------------
# 各子命令实现
# ---------------------------------------------------------------------------

def _ns(**kw):
    return argparse.Namespace(**kw)


def cmd_scaffold(a):
    os.makedirs(a.out, exist_ok=True)
    os.makedirs(a.work, exist_ok=True)
    case_path, task_path, materials, warnings = discover_inputs(a.input)
    scan = scan_inputs(case_path, task_path)
    started = now_iso()
    res = make_skeleton(scan, started)
    case_obj, _ = load_json(case_path) if case_path else (None, [])
    fields, _notes = extract_contract(case_obj)
    for k, v in fields.items():
        res.setdefault(k, v)
    if isinstance(case_obj, dict):
        res["_output_contract"] = case_obj.get("output_contract")
        for k, v in fields.items():
            if v not in (None, [], {}) or k not in res:
                res.setdefault(k, v)
    if warnings:
        res["errors"] = warnings
    if scan["case_id"] == "unknown" and not materials:
        res["status"] = "insufficient_evidence"
        res.setdefault("uncertainty", []).append({
            "item": "case.json", "reason": "未找到 /input/case.json 或为空",
            "impact": "无案例标识，无法继续", "mitigation": "补足输入后重跑 scaffold",
        })
    out_path = os.path.join(a.out, "result.json")
    save_json(out_path, res)
    print(json.dumps({"ok": True, "case_id": res["case_id"], "status": res["status"],
                      "out": out_path}, ensure_ascii=False))
    return 0


def cmd_inspect(a):
    os.makedirs(a.work, exist_ok=True)
    case_path, task_path, materials, warnings = discover_inputs(a.input)
    scan = scan_inputs(case_path, task_path)
    case_obj, _ = load_json(case_path) if case_path else (None, [])
    report = {"case": scan, "materials": [], "warnings": warnings}
    svg_infos, data_parsed, script_infos = [], [], []
    for m in materials:
        kind = classify(m)
        item = {"path": m, "rel": os.path.relpath(m, a.input), "kind": kind,
                "bytes": os.path.getsize(m), "sha256_short": sha256_short(m)}
        if kind == "svg":
            info = extract_svg_info(m)
            item["svg"] = info
            if info.get("ok"):
                svg_infos.append(info)
        elif kind == "pdf":
            index, note = extract_pdf_text(m)
            item["pdf"] = {"pages": list(index.keys()), "note": note}
            if not index:
                item["pdf"]["no_text_layer"] = True
                report.setdefault("ocr_needed", []).append(m)
        elif kind == "data":
            parsed, errs = parse_xy_data(m)
            parsed["source_ref"] = os.path.relpath(m, a.input)
            item["data"] = parsed
            if "x" in parsed:
                data_parsed.append(parsed)
            if errs:
                item["warnings"] = errs
        elif kind == "text":
            info = extract_script_info(m)
            item["script"] = info
            script_infos.append(info)
        report["materials"].append(item)

    evidence_map = []
    check_report = run_checks(case_obj, svg_infos, data_parsed, script_infos,
                              evidence_map, a.input)
    spec = build_spec_from_data(case_obj,
                                [m["path"] for m in report["materials"] if m["kind"] == "data"],
                                a.input, script_infos)
    save_json(os.path.join(a.work, "extraction_report.json"), report)
    save_json(os.path.join(a.work, "evidence_map.json"), evidence_map)
    save_json(os.path.join(a.work, "check_report.json"), check_report)
    save_json(os.path.join(a.work, "figure_spec.json"), spec)

    result_path = os.path.join(a.out, "result.json")
    if not os.path.exists(result_path):
        save_json(result_path, make_skeleton(scan, now_iso()))
    print(json.dumps({"ok": True, "materials": len(materials),
                      "findings": check_report["count"],
                      "evidence": len(evidence_map),
                      "report": os.path.join(a.work, "extraction_report.json")},
                     ensure_ascii=False))
    return 0


def cmd_repair(a):
    os.makedirs(a.out, exist_ok=True)
    os.makedirs(a.work, exist_ok=True)
    spec = load_json(os.path.join(a.work, "figure_spec.json"))[0] or {}
    chk = load_json(os.path.join(a.work, "check_report.json"))[0] or {}
    _case_path, _task, materials, _w = discover_inputs(a.input)
    svg_mats = [m for m in materials if classify(m) == "svg"]
    data_mats = [m for m in materials if classify(m) == "data"]
    raster_mats = [m for m in materials if classify(m) == "raster"]
    out_svg = os.path.join(a.out, "figure.svg")
    fixed = []

    if spec.get("datasets"):
        render_svg(spec, out_svg)
        fixed.append("data-driven redraw")
    elif svg_mats:
        fixed = repair_existing_svg(svg_mats[0], out_svg, chk)
        fixed = ["svg in-place edit: %s" % "; ".join(fixed)] if fixed else ["svg copy (no fix applied)"]
    elif raster_mats:
        make_annotation_overlay(raster_mats[0], a.out, chk)
        fixed.append("raster annotation overlay")
    else:
        render_svg({"datasets": [], "title": "no drawable material"}, out_svg)
        fixed.append("empty figure")

    inv = svg_inventory(out_svg)
    print(json.dumps({"ok": inv.get("ok", False), "out": out_svg, "fixes": fixed,
                      **inv}, ensure_ascii=False))
    return 0


def cmd_export(a):
    os.makedirs(a.out, exist_ok=True)
    if not os.path.exists(a.svg):
        print(json.dumps({"ok": False, "error": "SVG 不存在: %s" % a.svg}, ensure_ascii=False))
        return 2
    records = export_svg(a.svg, a.out, a.work)
    print(json.dumps({"ok": True, "records": records}, ensure_ascii=False))
    return 0


def cmd_validate(a):
    errors, warnings = validate_result(a.result, a.output_dir)
    print(json.dumps({"ok": not errors, "errors": errors, "warnings": warnings},
                     ensure_ascii=False))
    return 0 if not errors else 1


def cmd_merge(a):
    if not os.path.exists(a.result):
        print(json.dumps({"ok": False, "error": "result.json 不存在"}, ensure_ascii=False))
        return 2
    res = merge_result(a.result, a.work, a.input)
    print(json.dumps({"ok": True, "status": res.get("status"),
                      "evidence": len(res.get("evidence_map", [])),
                      "provenance": len(res.get("provenance", []))}, ensure_ascii=False))
    return 0


def cmd_run(a):
    os.makedirs(a.out, exist_ok=True)
    os.makedirs(a.work, exist_ok=True)
    steps = [("scaffold", cmd_scaffold), ("inspect", cmd_inspect), ("repair", cmd_repair)]
    for _name, fn in steps:
        rc = fn(a)
        if rc != 0:
            print(json.dumps({"ok": False, "step": _name, "rc": rc}, ensure_ascii=False))
            return rc
    svg = os.path.join(a.out, "figure.svg")
    export_args = _ns(svg=svg, out=a.out, work=a.work)
    cmd_export(export_args)
    result_path = os.path.join(a.out, "result.json")
    cmd_merge(_ns(result=result_path, work=a.work, input=a.input))
    errors, warnings = validate_result(result_path, a.out)
    print(json.dumps({"ok": not errors, "status": load_json(result_path)[0].get("status"),
                      "errors": errors, "warnings": warnings}, ensure_ascii=False))
    return 0 if not errors else 1
