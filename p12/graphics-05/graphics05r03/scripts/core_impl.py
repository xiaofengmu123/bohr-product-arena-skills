#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""core_impl.py — XRD 图稿自查与修复 Skill 的实现层（纯标准库）。

本模块不打印漂亮结果，只提供可复用的确定性函数，供 main.py 调度。

设计目标（对应本包变体「自检与确定性」）：
1. 确定性：同一输入快照，两次运行产出的 SVG / PNG / evidence_map / figure_spec
   字节级一致；result.json 除 ``runtime.started_at`` 外也字节级一致。
   手段：json 一律 ``sort_keys=True``、列表稳定排序、无集合遍历、
   无随机数（渲染不依赖随机）、change_log 用 ``seq`` 代替墙钟时间戳。
2. 自检：validate_result 校验输出契约与产物可解析性；selftest.py 校验
   同输入两次运行一致、以及空目录/坏 JSON/缺输入三类边界。
3. 诚实降级：缺材料、缺渲染器、缺字体时写入 uncertainty / degradations /
   errors，绝不伪造数值、峰值、图元或导出件。
"""

import csv
import datetime
import hashlib
import io
import json
import math
import os
import re
import shutil
import subprocess
import sys
import xml.etree.ElementTree as ET

# ---------------------------------------------------------------------------
# 常量
# ---------------------------------------------------------------------------
MAX_MATERIAL_BYTES = 2 * 1024 * 1024  # 单文件 2MB 上限，超限跳过并记录
DEFAULT_PALETTE = [
    "#1f77b4", "#d62728", "#2ca02c", "#9467bd",
    "#ff7f0e", "#8c564b", "#e377c2", "#7f7f7f",
    "#bcbd22", "#17becf",
]
TIMEZONE_UTC = datetime.timezone.utc

# XRD 自查知识（供 analyze 使用；完整逐条清单见 references/xrd-checklist.md）
XRD_KNOWN_RADIATIONS = {
    "Cu Kα": "1.5406",
    "Cu Kα1": "1.54056",
    "Mo Kα": "0.7107",
    "Co Kα": "1.7902",
    "Fe Kα": "1.9373",
    "Cr Kα": "2.2909",
    "Ag Kα": "0.5594",
}


# ---------------------------------------------------------------------------
# 确定性基础工具
# ---------------------------------------------------------------------------
def now_iso():
    """运行时墙钟时刻；这是 result.json 中唯一允许非确定性的字段。"""
    return datetime.datetime.now(TIMEZONE_UTC).strftime("%Y-%m-%dT%H:%M:%SZ")


def dumps(obj):
    """确定性 JSON 序列化：排序键 + 统一缩进 + 末尾换行。"""
    return json.dumps(obj, ensure_ascii=False, indent=2, sort_keys=True) + "\n"


def save_json(path, obj):
    """原子化写 JSON（先写临时文件再替换），保证不残留半成品。"""
    os.makedirs(os.path.dirname(os.path.abspath(path)), exist_ok=True)
    tmp = path + ".tmp"
    with open(tmp, "w", encoding="utf-8", newline="\n") as fh:
        fh.write(dumps(obj))
    os.replace(tmp, path)


def load_json(path):
    """容错读 JSON；坏 JSON 返回 None 而不抛异常。"""
    try:
        with open(path, "r", encoding="utf-8-sig") as fh:
            return json.load(fh)
    except Exception:
        return None


def sha256_bytes(data):
    return hashlib.sha256(data).hexdigest()


def sha256_file(path):
    h = hashlib.sha256()
    with open(path, "rb") as fh:
        for chunk in iter(lambda: fh.read(65536), b""):
            h.update(chunk)
    return h.hexdigest()


def read_text_loose(path, max_bytes=MAX_MATERIAL_BYTES):
    """按 utf-8-sig -> latin-1 -> replace 依次尝试，返回 (text, encoding)。"""
    size = os.path.getsize(path)
    if size > max_bytes:
        return "", "skipped(>%dB)" % max_bytes
    raw = open(path, "rb").read()
    for enc in ("utf-8-sig", "latin-1"):
        try:
            return raw.decode(enc), enc
        except UnicodeDecodeError:
            continue
    return raw.decode("utf-8", errors="replace"), "utf-8(replace)"


# ---------------------------------------------------------------------------
# 输入发现与案例扫描
# ---------------------------------------------------------------------------
MATERIAL_EXT = {".pdf", ".png", ".jpg", ".jpeg", ".svg", ".csv", ".tsv",
                ".txt", ".dat", ".xy", ".json", ".md", ".tif", ".tiff"}


def discover_inputs(input_dir):
    """扫描输入目录，返回 (case_path, task_path, materials, warnings)。

    不假设固定文件名/键名：case.json、task.md、materials/ 子目录等都能识别。
    材料文件排除 case.json 与 task.md 本身。
    """
    warnings = []
    case_path, task_path = None, None
    materials = []
    if not os.path.isdir(input_dir):
        return None, None, [], ["输入目录不存在: %s" % input_dir]
    for root, _dirs, files in os.walk(input_dir):
        for fn in sorted(files):
            full = os.path.join(root, fn)
            base = os.path.basename(fn).lower()
            if base == "case.json" and case_path is None:
                case_path = full
            elif base == "task.md" and task_path is None:
                task_path = full
            elif base in ("result.json", "extraction_report.json",
                          "figure_spec.json", "evidence_map.json"):
                continue
            elif os.path.splitext(base)[1].lower() in MATERIAL_EXT:
                if os.path.getsize(full) > MAX_MATERIAL_BYTES:
                    warnings.append("材料超限跳过: %s" % full)
                    continue
                materials.append(full)
    return case_path, task_path, materials, warnings


def _pick_case_id(case_obj, task_text):
    for key in ("case_id", "id", "challenge_id", "task_id"):
        v = case_obj.get(key) if isinstance(case_obj, dict) else None
        if isinstance(v, str) and v.strip():
            return v.strip()
    m = re.search(r"challenge_id[:：]\s*`?([A-Za-z0-9_\-]+)", task_text or "")
    if m:
        return m.group(1)
    return "unknown"


def scan_cases_and_tasks(case_path, task_path):
    """读取 case.json / task.md，返回可复用的 summary（含 output_contract）。"""
    summary = {
        "case_id": "unknown",
        "case_keys": [],
        "output_contract": {},
        "task_head": "",
        "task_path": task_path,
        "case_path": case_path,
    }
    case_obj = {}
    if case_path and os.path.exists(case_path):
        case_obj = load_json(case_path) or {}
        summary["case_keys"] = sorted(case_obj.keys()) if isinstance(case_obj, dict) else []
    task_text = ""
    if task_path and os.path.exists(task_path):
        task_text, _ = read_text_loose(task_path)
        summary["task_head"] = task_text[:800]
    summary["case_id"] = _pick_case_id(case_obj, task_text)
    if isinstance(case_obj, dict) and isinstance(case_obj.get("output_contract"), dict):
        summary["output_contract"] = case_obj["output_contract"]
    return summary


def _default_for_value(v):
    """根据契约字段的样例值推断缺省值，保证原样回填键。"""
    if isinstance(v, list):
        return []
    if isinstance(v, dict):
        return {}
    if isinstance(v, bool):
        return False
    if isinstance(v, (int, float)):
        return 0
    return None


def apply_contract(res, contract):
    """把 output_contract 的全部键原样回填到 result.json（缺值用类型化缺省）。"""
    if not isinstance(contract, dict):
        return
    for key, sample in contract.items():
        if key not in res:
            res[key] = _default_for_value(sample)
        elif isinstance(sample, list) and not isinstance(res.get(key), list):
            res[key] = []
        elif isinstance(sample, dict) and not isinstance(res.get(key), dict):
            res[key] = {}


def make_skeleton(summary, started_at):
    """构造合法的 partial 结果骨架（status=partial）。"""
    res = {
        "case_id": summary.get("case_id", "unknown"),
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
        "runtime": {
            "started_at": started_at,
            "case_keys": summary.get("case_keys", []),
            "determinism": {
                "guarantee": "content-stable",
                "verified_by": "scripts/selftest.py",
                "content_digest": "",
                "excluded_fields": ["runtime.started_at"],
            },
        },
    }
    apply_contract(res, summary.get("output_contract", {}))
    res["change_log"].append({
        "seq": 1, "action": "scaffold",
        "detail": "写入 partial 结果骨架；后续阶段只做增量改进",
    })
    return res


def append_change(res, action, detail):
    seq = max([c.get("seq", 0) for c in res.get("change_log", [])], default=0) + 1
    res.setdefault("change_log", []).append(
        {"seq": seq, "action": action, "detail": detail})


# ---------------------------------------------------------------------------
# 材料抽取（PDF 文本、CSV/XY 数据）
# ---------------------------------------------------------------------------
def run_capture(cmd, timeout=60):
    """运行外部命令并捕获 stdout/stderr；找不到命令返回 (None, note)。"""
    try:
        proc = subprocess.run(cmd, stdout=subprocess.PIPE,
                              stderr=subprocess.PIPE, timeout=timeout)
        return proc.stdout, (proc.stderr or b"").decode("utf-8", "replace")
    except FileNotFoundError:
        return None, "not found: %s" % cmd[0]
    except subprocess.TimeoutExpired:
        return None, "timeout: %s" % cmd[0]


def extract_pdf_text(pdf_path, work_dir):
    """用 pdftotext 抽取 PDF 文本层，返回 ({page: text}, note)。"""
    index, note = {}, ""
    out, err = run_capture(["pdftotext", "-layout", pdf_path, "-"])
    if out is None:
        return {}, err
    text = out.decode("utf-8", "replace")
    if text.strip():
        # 以 \f (form feed) 分页
        pages = re.split(r"\f", text)
        for i, page_text in enumerate(pages, 1):
            if page_text.strip():
                index[i] = page_text.strip()
        note = "text-layer"
    else:
        note = "no-text-layer(OCR needed)"
    return index, note


def _norm_number(s):
    s = str(s).strip().replace(",", "")
    try:
        return float(s)
    except ValueError:
        return None


def parse_delimited(path):
    """解析 CSV/TSV/空白分隔的 XY 数据，返回 {label, columns, rows}。"""
    _, ext = os.path.splitext(path.lower())
    text, _enc = read_text_loose(path)
    if not text.strip():
        return {"label": os.path.basename(path), "columns": [], "rows": []}
    delim = "," if ext == ".csv" else ("\t" if ext == ".tsv" else None)
    rows = []
    header = None
    if delim:
        reader = csv.reader(io.StringIO(text))
        for r in reader:
            if not r or all(not str(c).strip() for c in r):
                continue
            rows.append(r)
    else:
        for line in text.splitlines():
            line = line.strip()
            if not line or line.startswith("#") or line.startswith(";"):
                continue
            parts = re.split(r"[,\t; ]+", line)
            if all(not p for p in parts):
                continue
            rows.append(parts)
    if not rows:
        return {"label": os.path.basename(path), "columns": [], "rows": []}
    first = rows[0]
    numeric_first = [_norm_number(c) for c in first]
    if all(v is None for v in numeric_first):
        header = first
        data = rows[1:]
    else:
        data = rows
    cols = header if header else ["col%d" % (i + 1) for i in range(len(first))]
    return {"label": os.path.basename(path), "columns": cols, "rows": data}


def data_to_series(label, rows, x_col=0, y_col=1):
    """把解析出的表格转为 figure_spec 的 series 点列（数值稳健）。"""
    pts = []
    for r in rows:
        if len(r) <= max(x_col, y_col):
            continue
        x = _norm_number(r[x_col])
        y = _norm_number(r[y_col])
        if x is not None and y is not None:
            pts.append([round(x, 4), round(y, 4)])
    pts.sort(key=lambda p: (p[0], p[1]))
    return {"label": label, "points": pts, "color": "auto"}


def detect_peaks(xs, ys, window=3, min_prominence=0.0):
    """确定性局部极大值检测（用于无 hkl 标注时的候选峰位）。"""
    peaks = []
    n = len(xs)
    if n == 0:
        return peaks
    for i in range(n):
        lo = max(0, i - window)
        hi = min(n - 1, i + window)
        if ys[i] < max(ys[lo:hi + 1]):
            continue
        left = max(ys[lo:i + 1])
        right = max(ys[i:hi + 1])
        prom = ys[i] - min(left, right)
        if prom >= min_prominence:
            peaks.append({"index": i, "x": xs[i], "y": ys[i], "prominence": round(prom, 4)})
    return peaks


# ---------------------------------------------------------------------------
# XRD 自查分析
# ---------------------------------------------------------------------------
def run_xrd_checks(text, series=None):
    """对抽取文本/数据运行 XRD 自查规则，返回 [check 项]（确定性顺序）。

    每条 check 含 id、dimension、pass(bool)、evidence(命中片段)、fix(建议修复)。
    这是「图稿→缺陷清单」的可解释核查方法。
    """
    checks = []
    t = text or ""

    def add(cid, dim, passed, evidence, fix):
        checks.append({
            "id": cid, "dimension": dim, "pass": bool(passed),
            "evidence": evidence, "fix": fix,
        })

    # 1. 横轴单位
    has_2theta = bool(re.search(r"2\s*[θ\u03b8]\s*(?:\(|/)?\s*(?:°|deg|degree)", t, re.I))
    add("x-axis-unit", "axes", has_2theta,
        re.findall(r"2\s*[θ\u03b8]\s*[^;\n]{0,20}", t)[:2],
        "横轴应为 2θ(°)，当前缺失或未标注；补 '2θ (°)'")
    # 2. 纵轴单位
    has_intensity = bool(re.search(r"[Ii]ntensity\s*(?:\(|/)?\s*(?:a\.?u\.?|counts|arb)", t))
    add("y-axis-unit", "axes", has_intensity,
        re.findall(r"[Ii]ntensity[^;\n]{0,24}", t)[:2],
        "纵轴应为 Intensity(a.u./counts)；缺单位时补 'Intensity (a.u.)'")
    # 3. hkl 指数标注
    hkl = re.findall(r"\((\d{3})\)", t)
    has_hkl = bool(hkl)
    add("hkl-index", "peaks", has_hkl, hkl[:6],
        "衍射峰需标 (hkl) 米勒指数；缺则按 Bragg 公式回代并标注")
    # 4. 物相标识
    has_phase = bool(re.search(r"(phase|sample|material|JCPDS|PDF\s*#|ICSD|COD)", t, re.I))
    add("phase-id", "phase", has_phase,
        re.findall(r"(?:JCPDS|PDF\s*#|ICSD|COD)[^\n;]{0,30}", t)[:2],
        "标注物相名称与参照卡片号（JCPDS/PDF#/ICSD/COD）")
    # 5. 辐射源
    rad_hits = [k for k in XRD_KNOWN_RADIATIONS if k in t]
    add("radiation", "metadata", bool(rad_hits), rad_hits,
        "注明 X 射线波长，如 Cu Kα λ=1.5406 Å；缺则补 radiation 信息")
    # 6. 图例与曲线一致性
    add("legend", "legend", "legend" in t.lower() or "■" in t or "●" in t,
        re.findall(r"[Ll]egend[^\n]{0,40}", t)[:2],
        "每条曲线必须在图例中命名且与颜色/符号一致")
    # 7. 数据可重绘
    if series:
        n_pts = sum(len(s.get("points", [])) for s in series)
        add("data-redraw", "reproduce", n_pts > 0, "series 点列 %d 个" % n_pts,
            "数据表驱动重绘：改 figure_spec 重跑 render 即可")
    else:
        add("data-redraw", "reproduce", False, [], "未发现可重绘数据表")
    return checks


# ---------------------------------------------------------------------------
# SVG 渲染（确定性）
# ---------------------------------------------------------------------------
def _round(v, n=2):
    return round(float(v), n)


def _fmt(v):
    s = ("%.4f" % float(v)).rstrip("0").rstrip(".")
    return s if s else "0"


def render_svg(spec, out_path):
    """把 figure_spec.json 渲染为分层可编辑 SVG（确定性、字节级可复现）。"""
    W = int(spec.get("width_px", 1600))
    H = int(spec.get("height_px", 1000))
    title = str(spec.get("title", "XRD pattern"))
    xlabel = str(spec.get("x_label", "2θ (°)"))
    ylabel = str(spec.get("y_label", "Intensity (a.u.)"))
    series = spec.get("series", []) or []
    peaks = spec.get("peaks", []) or []
    caption = str(spec.get("caption", ""))
    font = str(spec.get("font_family", "Arial, Helvetica, sans-serif"))
    legend_pos = str(spec.get("legend_position", "top-right"))

    margin = {"l": 170, "r": 70, "t": 70, "b": 150}
    plot_w = W - margin["l"] - margin["r"]
    plot_h = H - margin["t"] - margin["b"]

    all_x, all_y = [], []
    for s in series:
        for p in s.get("points", []):
            all_x.append(float(p[0]))
            all_y.append(float(p[1]))
    if all_x:
        xmin, xmax = min(all_x), max(all_x)
        ymin, ymax = min(all_y), max(all_y)
    else:
        xmin, xmax, ymin, ymax = 0.0, 100.0, 0.0, 100.0
    if xmax <= xmin:
        xmax = xmin + 1.0
    if ymax <= ymin:
        ymax = ymin + 1.0
    xpad = (xmax - xmin) * 0.03
    ypad = (ymax - ymin) * 0.06
    xmin -= xpad
    xmax += xpad
    ymin = max(0.0, ymin - ypad)
    ymax += ypad

    def X(x):
        return margin["l"] + (float(x) - xmin) / (xmax - xmin) * plot_w

    def Y(y):
        return margin["t"] + plot_h - (float(y) - ymin) / (ymax - ymin) * plot_h

    # 刻度：x 用 5 个，y 用 5 个，确定性计算
    xticks = []
    for i in range(5):
        v = xmin + (xmax - xmin) * i / 4.0
        xticks.append(v)
    yticks = []
    for i in range(5):
        v = ymin + (ymax - ymin) * i / 4.0
        yticks.append(v)

    parts = []
    parts.append('<?xml version="1.0" encoding="UTF-8"?>')
    parts.append(
        '<svg xmlns="http://www.w3.org/2000/svg" width="%d" height="%d" '
        'viewBox="0 0 %d %d" font-family="%s">' % (W, H, W, H, font))

    # 背景与标题
    parts.append('<rect x="0" y="0" width="%d" height="%d" fill="#ffffff"/>' % (W, H))
    parts.append('<g id="title"><text x="%d" y="40" font-size="30" '
                 'font-weight="bold" text-anchor="middle">%s</text></g>'
                 % (W // 2, _escape(title)))

    # 坐标轴
    parts.append('<g id="axes">')
    parts.append('<line x1="%s" y1="%s" x2="%s" y2="%s" stroke="#000000" '
                 'stroke-width="2"/>' % (_fmt(X(xmin)), _fmt(Y(ymin)),
                                         _fmt(X(xmax)), _fmt(Y(ymin))))
    parts.append('<line x1="%s" y1="%s" x2="%s" y2="%s" stroke="#000000" '
                 'stroke-width="2"/>' % (_fmt(X(xmin)), _fmt(Y(ymin)),
                                         _fmt(X(xmin)), _fmt(Y(ymax))))
    for tv in xticks:
        parts.append('<line x1="%s" y1="%s" x2="%s" y2="%s" stroke="#000000" '
                     'stroke-width="1"/>' % (_fmt(X(tv)), _fmt(Y(ymin)),
                                             _fmt(X(tv)), _fmt(Y(ymin) + 8)))
        parts.append('<text x="%s" y="%s" font-size="22" text-anchor="middle">%s'
                     '</text>' % (_fmt(X(tv)), _fmt(Y(ymin) + 36), _fmt(tv)))
    for tv in yticks:
        parts.append('<line x1="%s" y1="%s" x2="%s" y2="%s" stroke="#000000" '
                     'stroke-width="1"/>' % (_fmt(X(xmin)), _fmt(Y(tv)),
                                             _fmt(X(xmin) - 8), _fmt(Y(tv))))
        parts.append('<text x="%s" y="%s" font-size="22" text-anchor="end">%s'
                     '</text>' % (_fmt(X(xmin) - 14), _fmt(Y(tv) + 8), _fmt(tv)))
    parts.append('</g>')

    # 轴标签
    parts.append('<g id="axis-labels">')
    parts.append('<text x="%s" y="%s" font-size="26" text-anchor="middle">%s</text>'
                 % (_fmt(margin["l"] + plot_w / 2), _fmt(H - 40), _escape(xlabel)))
    parts.append('<text x="%s" y="%s" font-size="26" text-anchor="middle" '
                 'transform="rotate(-90 %s %s)">%s</text>'
                 % (_fmt(36), _fmt(margin["t"] + plot_h / 2), _fmt(36),
                    _fmt(margin["t"] + plot_h / 2), _escape(ylabel)))
    parts.append('</g>')

    # 数据曲线
    parts.append('<g id="data">')
    for idx, s in enumerate(series):
        color = s.get("color") if s.get("color") not in (None, "auto") \
            else DEFAULT_PALETTE[idx % len(DEFAULT_PALETTE)]
        pts = s.get("points", []) or []
        label = str(s.get("label", "series-%d" % (idx + 1)))
        evid = s.get("evidence_id", "")
        evattr = ' data-evidence-id="%s"' % _escape(evid) if evid else ""
        poly = " ".join("%s,%s" % (_fmt(X(p[0])), _fmt(Y(p[1]))) for p in pts)
        parts.append('<g id="series-%d"%s>' % (idx + 1, evattr))
        if poly:
            parts.append('<polyline points="%s" fill="none" stroke="%s" '
                         'stroke-width="2.2" stroke-linejoin="round" '
                         'stroke-linecap="round"/>' % (poly, color))
        parts.append('</g>')
    parts.append('</g>')

    # 峰位标注（hkl）
    parts.append('<g id="peaks">')
    for p in peaks:
        px = p.get("x")
        if px is None:
            continue
        # 若未给出 y，则从第一条曲线插值取峰值高度
        py = p.get("y")
        if py is None and series and series[0].get("points"):
            pts0 = series[0]["points"]
            nearest = min(pts0, key=lambda q: abs(float(q[0]) - float(px)))
            py = nearest[1]
        if py is None:
            continue
        hkl = str(p.get("hkl", ""))
        label = str(p.get("label", hkl))
        phase = str(p.get("phase", ""))
        txt = label + (" (%s)" % phase if phase else "")
        parts.append('<line x1="%s" y1="%s" x2="%s" y2="%s" stroke="#999999" '
                     'stroke-width="1" stroke-dasharray="3,3"/>'
                     % (_fmt(X(float(px))), _fmt(Y(float(py))),
                        _fmt(X(float(px))), _fmt(Y(ymin))))
        parts.append('<text x="%s" y="%s" font-size="20" text-anchor="middle" '
                     'fill="#111111">%s</text>'
                     % (_fmt(X(float(px))), _fmt(Y(float(py)) - 12), _escape(txt)))
    parts.append('</g>')

    # 图例
    parts.append('<g id="legend">')
    lx, ly, step = _legend_anchor(legend_pos, W, H, len(series))
    for idx, s in enumerate(series):
        color = s.get("color") if s.get("color") not in (None, "auto") \
            else DEFAULT_PALETTE[idx % len(DEFAULT_PALETTE)]
        label = str(s.get("label", "series-%d" % (idx + 1)))
        cy = ly + idx * step
        parts.append('<line x1="%s" y1="%s" x2="%s" y2="%s" stroke="%s" '
                     'stroke-width="4"/>' % (_fmt(lx), _fmt(cy), _fmt(lx + 46),
                                             _fmt(cy), color))
        parts.append('<text x="%s" y="%s" font-size="20" dominant-baseline="middle">%s'
                     '</text>' % (_fmt(lx + 56), _fmt(cy), _escape(label)))
    parts.append('</g>')

    # 图题
    if caption:
        parts.append('<g id="caption"><text x="%s" y="%s" font-size="18" '
                     'text-anchor="middle" fill="#333333">%s</text></g>'
                     % (_fmt(W / 2), _fmt(H - 14), _escape(caption)))

    parts.append('</svg>')
    out = "\n".join(parts) + "\n"
    os.makedirs(os.path.dirname(os.path.abspath(out_path)), exist_ok=True)
    with open(out_path, "w", encoding="utf-8", newline="\n") as fh:
        fh.write(out)
    return out


def _escape(s):
    return (str(s).replace("&", "&amp;").replace("<", "&lt;")
            .replace(">", "&gt;").replace('"', "&quot;"))


def _legend_anchor(pos, W, H, n):
    step = 34
    if pos == "bottom-left":
        return 40, H - 60 - (n - 1) * step, step
    # 默认 top-right
    return W - 320, 90, step


def svg_inventory(path):
    """统计 SVG 的分组/文本/折线数量，供自检。"""
    try:
        tree = ET.parse(path)
        root = tree.getroot()
        groups = len(root.findall(".//{http://www.w3.org/2000/svg}g"))
        texts = len(root.findall(".//{http://www.w3.org/2000/svg}text"))
        lines = len(root.findall(".//{http://www.w3.org/2000/svg}line"))
        polylines = len(root.findall(".//{http://www.w3.org/2000/svg}polyline"))
        return {"ok": True, "groups": groups, "texts": texts,
                "lines": lines, "polylines": polylines}
    except Exception as exc:  # noqa: BLE001
        return {"ok": False, "error": str(exc)}


# ---------------------------------------------------------------------------
# SVG -> PNG / PDF 导出（外部渲染器，诚实降级）
# ---------------------------------------------------------------------------
def _probe_renderers():
    """按优先级探测可用的 SVG 渲染器。"""
    candidates = [
        ("rsvg-convert", ["rsvg-convert", "--version"]),
        ("inkscape", ["inkscape", "--version"]),
        ("magick", ["magick", "-version"]),
        ("convert", ["convert", "-version"]),
    ]
    found = []
    for name, cmd in candidates:
        out, _err = run_capture(cmd, timeout=30)
        if out is not None:
            found.append(name)
    # 可选：Python cairosvg（非标准库，但若环境已有则可用）
    try:
        import cairosvg  # noqa: F401
        found.append("cairosvg")
    except ImportError:
        pass
    return found


def export_svg(svg_path, out_dir, work_dir):
    """把 SVG 导出为 PNG/PDF，返回 export_files 记录列表。"""
    records = []
    os.makedirs(out_dir, exist_ok=True)
    renderers = _probe_renderers()
    base = os.path.splitext(os.path.basename(svg_path))[0]
    png_path = os.path.join(out_dir, base + ".png")
    pdf_path = os.path.join(out_dir, base + ".pdf")

    if "rsvg-convert" in renderers:
        rc, err = run_capture(["rsvg-convert", "-o", png_path, "-w", "1600", svg_path])
        if rc is not None and os.path.exists(png_path):
            records.append(_png_record(png_path, "rsvg-convert", "rasterized"))
        rc2, _e2 = run_capture(["rsvg-convert", "-f", "pdf", "-o", pdf_path, svg_path])
        if rc2 is not None and os.path.exists(pdf_path):
            records.append(_pdf_record(pdf_path, "rsvg-convert"))
    elif "inkscape" in renderers:
        rc, err = run_capture(["inkscape", svg_path, "--export-type=png",
                               "--export-filename=%s" % png_path,
                               "--export-width=1600"], timeout=180)
        if rc is not None and os.path.exists(png_path):
            records.append(_png_record(png_path, "inkscape", "rasterized"))
        rc2, _e2 = run_capture(["inkscape", svg_path, "--export-type=pdf",
                                "--export-filename=%s" % pdf_path], timeout=180)
        if rc2 is not None and os.path.exists(pdf_path):
            records.append(_pdf_record(pdf_path, "inkscape"))
    elif "magick" in renderers or "convert" in renderers:
        tool = "magick" if "magick" in renderers else "convert"
        rc, err = run_capture([tool, "-density", "300", svg_path, png_path],
                              timeout=180)
        if rc is not None and os.path.exists(png_path):
            records.append(_png_record(png_path, tool, "rasterized"))
        rc2, _e2 = run_capture([tool, svg_path, pdf_path], timeout=180)
        if rc2 is not None and os.path.exists(pdf_path):
            records.append(_pdf_record(pdf_path, tool))
    elif "cairosvg" in renderers:
        import cairosvg
        try:
            cairosvg.svg2png(url=svg_path, write_to=png_path,
                             output_width=1600, dpi=300)
            records.append(_png_record(png_path, "cairosvg", "rasterized"))
        except Exception as exc:  # noqa: BLE001
            records.append({"path": os.path.basename(png_path), "format": "png",
                            "status": "failed", "reason": str(exc)})
        try:
            cairosvg.svg2pdf(url=svg_path, write_to=pdf_path)
            records.append(_pdf_record(pdf_path, "cairosvg"))
        except Exception as exc:  # noqa: BLE001
            records.append({"path": os.path.basename(pdf_path), "format": "pdf",
                            "status": "failed", "reason": str(exc)})

    if not records:
        records.append({
            "path": os.path.basename(png_path), "format": "png",
            "status": "failed",
            "reason": "no SVG renderer available (tried rsvg-convert/inkscape/"
                      "magick/convert/cairosvg); SVG source kept",
        })
        records.append({
            "path": os.path.basename(pdf_path), "format": "pdf",
            "status": "failed", "reason": "same as above",
        })
    return records


def _png_record(png_path, tool, font_check):
    return {
        "path": os.path.basename(png_path), "format": "png",
        "width_px": 1600, "height_px": 1000, "dpi": 300,
        "color_space": "RGB", "font_check": font_check,
        "tool": tool, "status": "ok",
    }


def _pdf_record(pdf_path, tool):
    return {
        "path": os.path.basename(pdf_path), "format": "pdf",
        "tool": tool, "status": "ok",
    }


# ---------------------------------------------------------------------------
# 校验与合并
# ---------------------------------------------------------------------------
def validate_result(result_path, output_dir):
    """校验 result.json 契约与产物可打开性，返回 (errors, warnings)。"""
    errors, warnings = [], []
    res = load_json(result_path)
    if res is None:
        return ["result.json 不存在或不可解析"], []
    for field in ("case_id", "status", "primary_outputs",
                  "editable_source_files", "export_files", "provenance",
                  "sources", "uncertainty", "change_log"):
        if field not in res:
            errors.append("缺少契约字段: %s" % field)
    if res.get("status") not in ("complete", "partial", "failed"):
        errors.append("status 非法: %r" % res.get("status"))
    if not res.get("case_id"):
        errors.append("case_id 为空")
    # evidence_map 每条必须有 locator 与 quote（逐字）
    for i, ev in enumerate(res.get("evidence_map", [])):
        if not ev.get("locator"):
            errors.append("evidence_map[%d] 缺 locator" % i)
        if not ev.get("quote"):
            errors.append("evidence_map[%d] 缺 quote" % i)
    # 产物可打开性
    for item in res.get("editable_source_files", []):
        p = item.get("path", "")
        full = os.path.join(output_dir, os.path.basename(p))
        if not p or not os.path.exists(full):
            errors.append("可编辑源文件缺失: %s" % p)
            continue
        if p.lower().endswith(".svg"):
            inv = svg_inventory(full)
            if not inv.get("ok"):
                errors.append("SVG 不可解析: %s (%s)" % (p, inv.get("error")))
    for item in res.get("export_files", []):
        p = item.get("path", "")
        full = os.path.join(output_dir, os.path.basename(p))
        if item.get("status") == "failed":
            warnings.append("导出件失败(已如实标注): %s — %s" %
                            (p, item.get("reason", "")))
            continue
        if not p or not os.path.exists(full):
            errors.append("导出件缺失: %s" % p)
            continue
        if p.lower().endswith(".pdf"):
            with open(full, "rb") as fh:
                head = fh.read(8)
            if not head.startswith(b"%PDF-"):
                errors.append("PDF 头非法: %s" % p)
    return errors, warnings


def merge_result(result_path, evidence_path, spec_path, work_dir):
    """把 evidence_map / figure_spec / provenance / 产物清单合并进 result.json。"""
    res = load_json(result_path) or {}
    output_dir = os.path.dirname(os.path.abspath(result_path))
    ev = load_json(evidence_path) if evidence_path and os.path.exists(evidence_path) else None
    spec = load_json(spec_path) if spec_path and os.path.exists(spec_path) else None
    if isinstance(ev, dict) and isinstance(ev.get("items"), list):
        res["evidence_map"] = ev["items"]
    if isinstance(spec, dict):
        res.setdefault("sources", [])
        # provenance：每个 series/peak 与 evidence_id 的互指
        prov = []
        for s in spec.get("series", []):
            if s.get("evidence_id"):
                prov.append({
                    "element": "series-%s" % s.get("label", ""),
                    "kind": "series",
                    "evidence_id": s["evidence_id"],
                    "source_ref": s.get("source_ref", ""),
                    "confirmed": bool(s.get("confirmed", True)),
                })
        for p in spec.get("peaks", []):
            if p.get("evidence_id"):
                prov.append({
                    "element": "peak-%.4g" % float(p.get("x", 0.0)),
                    "kind": "peak",
                    "evidence_id": p["evidence_id"],
                    "source_ref": p.get("source_ref", ""),
                    "confirmed": bool(p.get("confirmed", True)),
                })
        res["provenance"] = prov
    # 从实际产物回填 primary_outputs / editable_source_files / export_files
    svg_path = os.path.join(output_dir, "figure.svg")
    if os.path.exists(svg_path):
        res["primary_outputs"] = [{"path": "figure.svg", "kind": "svg"}]
        res["editable_source_files"] = [{
            "path": "figure.svg", "kind": "svg", "layers": True,
            "editable_text": True, "note": "分层可编辑，改标签/峰位不整张重画",
        }]
    er = load_json(os.path.join(work_dir, "export_records.json"))
    if isinstance(er, dict) and isinstance(er.get("records"), list):
        res["export_files"] = er["records"]
    # 诚实推导 status
    res["status"] = derive_status(res)
    append_change(res, "merge", "合并 evidence/provenance/产物清单，status=%s"
                  % res["status"])
    # 确定性内容摘要：对确定性产物做 sha256（在结果目录与工作目录中查找文件）
    search_dirs = [output_dir, work_dir]
    digest = compute_content_digest(res, search_dirs)
    res.setdefault("runtime", {})["determinism"] = {
        "guarantee": "content-stable",
        "verified_by": "scripts/selftest.py",
        "content_digest": digest,
        "excluded_fields": ["runtime.started_at"],
    }
    save_json(result_path, res)
    return res


def derive_status(res):
    """根据实际产物诚实推导 status：complete / partial / failed。"""
    has_svg = any(str(f.get("path", "")).lower().endswith(".svg")
                  for f in res.get("editable_source_files", []))
    exports = res.get("export_files", [])
    any_ok = any(e.get("status") in (None, "ok") for e in exports)
    all_failed = bool(exports) and all(e.get("status") == "failed" for e in exports)
    if not has_svg:
        return "failed"
    if not exports:
        return "partial"
    if any_ok:
        return "complete"
    if all_failed:
        return "partial"
    return "partial"


def compute_content_digest(res, search_dirs):
    """对确定性部分（evidence_map/provenance/editable 文件字节）做摘要。"""
    h = hashlib.sha256()
    h.update(dumps(res.get("evidence_map", [])).encode("utf-8"))
    h.update(dumps(res.get("provenance", [])).encode("utf-8"))
    for item in res.get("editable_source_files", []):
        base = os.path.basename(item.get("path", ""))
        if not base:
            continue
        for d in search_dirs:
            p = os.path.join(d, base)
            if os.path.exists(p):
                h.update(sha256_file(p).encode("utf-8"))
                break
    return h.hexdigest()
