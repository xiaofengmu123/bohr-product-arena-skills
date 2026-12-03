#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""core_impl.py — 科研绘图·生物实验样本计数与误差线 Skill 的实现层。

设计原则：
  * 只用 Python 标准库；PDF 文本抽取与 PNG/PDF 导出经 subprocess 调用外部工具；
  * 确定性：渲染与 JSON 序列化不含随机性，同输入两次运行得到字节一致的 figure.svg；
  * 证据溯源：evidence_map 每条必须含 locator（page/section/anchor）与逐字 quote；
  * 诚实降级：缺数据/缺渲染器/缺字体时写入 uncertainty 与 degradations，绝不伪造产物。
"""

import csv
import datetime
import json
import math
import os
import re
import subprocess
import sys

try:
    import xml.etree.ElementTree as ET
except Exception:  # pragma: no cover
    ET = None

# ---------------------------------------------------------------------------
# 基础工具
# ---------------------------------------------------------------------------

ALLOWED_STATUS = {"complete", "partial", "failed", "insufficient_evidence"}
PALETTE = [
    "#1f77b4", "#ff7f0e", "#2ca02c", "#d62728",
    "#9467bd", "#8c564b", "#e377c2", "#7f7f7f",
    "#bcbd22", "#17becf",
]
MAX_INPUT_BYTES = 2 * 1024 * 1024  # 单文件 2MB 上限


def now_iso():
    return datetime.datetime.now(datetime.timezone.utc).isoformat().replace("+00:00", "Z")


def read_text(path):
    """按 utf-8-sig → utf-8 → gb18030 顺序容错读取，返回 (text, error)。"""
    try:
        with open(path, "rb") as fh:
            raw = fh.read()
    except OSError as exc:
        return None, "read error: %s" % exc
    for enc in ("utf-8-sig", "utf-8", "gb18030"):
        try:
            return raw.decode(enc), None
        except UnicodeDecodeError:
            continue
    return raw.decode("utf-8", errors="replace"), "fallback decode"


def load_json(path, default=None):
    txt, _err = read_text(path)
    if not txt:
        return default
    try:
        return json.loads(txt)
    except Exception:
        return default


def save_json(path, obj):
    os.makedirs(os.path.dirname(os.path.abspath(path)) or ".", exist_ok=True)
    with open(path, "w", encoding="utf-8") as fh:
        json.dump(obj, fh, ensure_ascii=False, indent=2, sort_keys=True)
        fh.write("\n")


def xml_escape(value):
    return (
        str(value)
        .replace("&", "&amp;")
        .replace("<", "&lt;")
        .replace(">", "&gt;")
        .replace('"', "&quot;")
        .replace("'", "&apos;")
    )


def _f(value, default=0.0):
    try:
        return float(value)
    except (TypeError, ValueError):
        return default


def _i(value, default=0):
    try:
        return int(value)
    except (TypeError, ValueError):
        return default


def fmt_number(value):
    f = _f(value)
    if f == int(f) and abs(f) < 1e15:
        return str(int(f))
    return "%.4g" % f


# ---------------------------------------------------------------------------
# 输入发现与案例扫描
# ---------------------------------------------------------------------------

_MATERIAL_EXTS = (
    ".pdf", ".txt", ".md", ".csv", ".tsv", ".json",
    ".xlsx", ".xls", ".png", ".jpg", ".jpeg", ".tif", ".tiff",
)


def discover_inputs(input_dir):
    """发现 case.json / task.md 与材料文件；不假设固定文件名。"""
    case_path = os.path.join(input_dir, "case.json")
    task_path = os.path.join(input_dir, "task.md")
    materials, warnings = [], []
    if os.path.isdir(input_dir):
        for root, _dirs, files in os.walk(input_dir):
            for fn in sorted(files):
                full = os.path.join(root, fn)
                low = fn.lower()
                if fn in ("case.json", "task.md"):
                    continue
                if not low.endswith(_MATERIAL_EXTS):
                    continue
                size = os.path.getsize(full)
                if size > MAX_INPUT_BYTES:
                    warnings.append({"path": full, "reason": "size > 2MB, skipped"})
                    continue
                materials.append(full)
    return case_path, task_path, materials, warnings


def extract_contract_fields(case):
    """从 case.json 的 output_contract 抽取必需字段名（兼容 list/schema/fields）。"""
    oc = case.get("output_contract") if isinstance(case, dict) else None
    if oc is None:
        return []
    if isinstance(oc, list):
        return [str(f) for f in oc]
    if isinstance(oc, dict):
        if isinstance(oc.get("required"), list):
            return [str(f) for f in oc["required"]]
        if isinstance(oc.get("properties"), dict):
            return list(oc["properties"].keys())
        if isinstance(oc.get("fields"), list):
            return [str(f) for f in oc["fields"]]
        return [str(k) for k in oc.keys()]
    return []


def scan_cases_and_tasks(case_path, task_path):
    case = load_json(case_path, {}) or {}
    if not isinstance(case, dict):
        case = {}
    case_id = (
        case.get("case_id")
        or case.get("id")
        or case.get("challenge_id")
        or case.get("challengeId")
    )
    task_text, _task_err = read_text(task_path) if os.path.exists(task_path) else (None, None)
    return {
        "case_id": case_id,
        "case_path_exists": os.path.exists(case_path),
        "task_path_exists": os.path.exists(task_path),
        "task_headline": (task_text or "").strip().splitlines()[0][:120] if task_text else "",
        "case_keys": sorted(case.keys()),
        "contract_fields": extract_contract_fields(case),
        "has_output_contract": bool(extract_contract_fields(case)),
    }


def make_skeleton(summary, now):
    res = {
        "case_id": summary.get("case_id") or "unknown",
        "status": "partial",
        "primary_outputs": [],
        "figure_files": [],
        "editable_source_files": [],
        "export_files": [],
        "sources": [],
        "uncertainty": [],
        "pending_human": [],
        "errors": [],
        "degradations": [],
        "evidence_map": [],
        "provenance": [],
        "change_log": [
            {"time": now, "action": "scaffold", "detail": "先落盘 partial 骨架，之后只做增量改进"}
        ],
        "runtime": {
            "started_at": now,
            "case_keys": summary.get("case_keys", []),
            "contract_fields": summary.get("contract_fields", []),
        },
    }
    # 回填题目 output_contract 全部字段占位：缺值给 null/[]，不改名、不删除。
    for field in summary.get("contract_fields", []):
        if field not in res:
            res[field] = None
    return res


# ---------------------------------------------------------------------------
# PDF 文本抽取（外部工具 pdftotext）
# ---------------------------------------------------------------------------

def extract_pdf_text(path, work):
    """返回 {page: text}；无文本层/工具缺失时返回空 dict 与说明。"""
    base = "pdftext_" + re.sub(r"[^0-9A-Za-z_.-]", "_", os.path.basename(path))
    out_txt = os.path.join(work, base + ".txt")
    try:
        proc = subprocess.run(
            ["pdftotext", "-layout", path, out_txt],
            capture_output=True, text=True, timeout=90,
        )
    except FileNotFoundError:
        return {}, "pdftotext not available"
    except Exception as exc:
        return {}, "pdftotext error: %s" % exc
    if proc.returncode != 0:
        return {}, "pdftotext failed: %s" % (proc.stderr or "").strip()
    text, _err = read_text(out_txt)
    if not text:
        return {}, "no text layer (empty pdftotext output)"
    pages = re.split(r"\f", text)
    index = {}
    for i, page in enumerate(pages, 1):
        if page.strip():
            index[i] = page.strip()
    return index, None


# ---------------------------------------------------------------------------
# 数据表 → figure_spec 的保守自动抽取（仅在有把握时生成，否则标 needs_review）
# ---------------------------------------------------------------------------

GROUP_KEYS = ("group", "condition", "treatment", "sample", "label", "category", "name",
              "组", "分组", "样本", "处理", "条件", "名称")
VALUE_KEYS = ("count", "value", "mean", "colony", "cfu", "cell", "number", "counts",
              "计数", "均值", "平均", "菌落", "数量")
ERROR_KEYS = ("sd", "sem", "se", "ci", "error", "err", "stdev", "std",
              "标准差", "标准误", "误差", "误差线")
N_KEYS = ("n", "sample_size", "samples", "replicates", "replicate", "样本量", "重复", "例数")


def _norm_col(name):
    return re.sub(r"[^0-9A-Za-z\u4e00-\u9fff]", "", str(name)).lower()


def _best_col(header, candidates):
    for idx, col in enumerate(header):
        key = _norm_col(col)
        if any(c in key for c in candidates):
            return idx
    return -1


def _read_table_rows(path):
    rows = []
    try:
        with open(path, newline="", encoding="utf-8-sig") as fh:
            rows = list(csv.reader(fh))
    except Exception:
        return rows
    return rows


def try_auto_spec_from_tables(materials, work):
    """从 CSV/TSV/JSON 数据表保守生成 figure_spec.json，返回 (spec, note)。"""
    for path in materials:
        low = path.lower()
        if low.endswith((".csv", ".tsv")):
            rows = _read_table_rows(path)
            if not rows:
                continue
            header = [str(c) for c in rows[0]]
            gi, vi, ei, ni = (
                _best_col(header, GROUP_KEYS),
                _best_col(header, VALUE_KEYS),
                _best_col(header, ERROR_KEYS),
                _best_col(header, N_KEYS),
            )
            if gi < 0 or vi < 0:
                continue
            series = []
            for row in rows[1:]:
                if not row or all(not c.strip() for c in row):
                    continue
                def cell(idx):
                    return row[idx].strip() if 0 <= idx < len(row) else ""
                label = cell(gi) or "group%d" % (len(series) + 1)
                try:
                    value = float(cell(vi))
                except ValueError:
                    continue
                item = {"id": "s%d" % (len(series) + 1), "label": label, "value": value}
                if ei >= 0:
                    try:
                        item["error"] = float(cell(ei))
                    except ValueError:
                        pass
                if ni >= 0:
                    try:
                        item["n"] = int(float(cell(ni)))
                    except ValueError:
                        pass
                series.append(item)
            if not series:
                continue
            spec = {
                "version": "1",
                "figure": {
                    "type": "bar_with_errorbar",
                    "width": 900,
                    "height": 560,
                    "title": "",
                    "x_label": "",
                    "y_label": "Count",
                    "error_bar_type": "",
                    "error_bar_caption": "",
                    "show_points": True,
                    "baseline_zero": True,
                    "series": series,
                },
            }
            save_json(os.path.join(work, "figure_spec_auto.json"), spec)
            return spec, "auto_spec from %s (%d series); hint at figure_spec_auto.json" % (os.path.basename(path), len(series))
        if low.endswith(".json"):
            data = load_json(path)
            if not isinstance(data, list) or not data:
                continue
            first = data[0]
            if not isinstance(first, dict):
                continue
            keys = list(first.keys())
            gi, vi, ei, ni = (
                _best_col(keys, GROUP_KEYS),
                _best_col(keys, VALUE_KEYS),
                _best_col(keys, ERROR_KEYS),
                _best_col(keys, N_KEYS),
            )
            if gi < 0 or vi < 0:
                continue
            series = []
            for j, row in enumerate(data):
                if not isinstance(row, dict):
                    continue
                try:
                    value = float(row[keys[vi]])
                except (KeyError, TypeError, ValueError):
                    continue
                item = {"id": "s%d" % (len(series) + 1),
                        "label": str(row.get(keys[gi], "group%d" % (j + 1))),
                        "value": value}
                if ei >= 0:
                    try:
                        item["error"] = float(row[keys[ei]])
                    except (KeyError, TypeError, ValueError):
                        pass
                if ni >= 0:
                    try:
                        item["n"] = int(float(row[keys[ni]]))
                    except (KeyError, TypeError, ValueError):
                        pass
                series.append(item)
            if not series:
                continue
            spec = {
                "version": "1",
                "figure": {
                    "type": "bar_with_errorbar",
                    "width": 900,
                    "height": 560,
                    "title": "",
                    "x_label": "",
                    "y_label": "Count",
                    "error_bar_type": "",
                    "error_bar_caption": "",
                    "show_points": True,
                    "baseline_zero": True,
                    "series": series,
                },
            }
            save_json(os.path.join(work, "figure_spec_auto.json"), spec)
            return spec, "auto_spec from %s (%d series); hint at figure_spec_auto.json" % (os.path.basename(path), len(series))
    return None, "no confident table found; needs semantic extraction by agent"


# ---------------------------------------------------------------------------
# SVG 渲染（确定性，无随机数）
# ---------------------------------------------------------------------------

def _nice_step(vmax, n=5):
    if vmax <= 0:
        return 1.0
    raw = vmax / n
    mag = 10 ** math.floor(math.log10(raw))
    for m in (1.0, 2.0, 2.5, 5.0, 10.0):
        if m * mag * n >= vmax:
            return m * mag
    return 10.0 * mag


def _wrap_text(text, width):
    if not text:
        return []
    words = text.split()
    lines, cur = [], ""
    for w in words:
        cand = (cur + " " + w).strip()
        if len(cand) <= width:
            cur = cand
        else:
            if cur:
                lines.append(cur)
            cur = w
    if cur:
        lines.append(cur)
    return lines


def _svg_header(W, H, title):
    head = [
        '<?xml version="1.0" encoding="UTF-8"?>',
        '<svg xmlns="http://www.w3.org/2000/svg" width="%d" height="%d" '
        'viewBox="0 0 %d %d" role="img">' % (W, H, W, H),
        "  <title>%s</title>" % xml_escape(title or "scientific figure"),
        "  <desc>Deterministic editable SVG: biological sample counts with error bars.</desc>",
    ]
    return head


def render_svg(spec, out_path):
    fig = spec.get("figure") if isinstance(spec, dict) else None
    if fig is None:
        fig = spec if isinstance(spec, dict) else {}
    W = _i(fig.get("width"), 900)
    H = _i(fig.get("height"), 560)
    ML, MR, MT, MB = 76.0, 24.0, 84.0, 104.0
    pw = W - ML - MR
    ph = H - MT - MB
    title = str(fig.get("title", ""))
    xlab = str(fig.get("x_label", ""))
    ylab = str(fig.get("y_label", "Count"))
    unit = str(fig.get("unit", ""))
    etype = str(fig.get("error_bar_type", ""))
    caption = str(fig.get("error_bar_caption", ""))
    show_points = bool(fig.get("show_points", True))
    stype = str(fig.get("type", "bar_with_errorbar"))
    series = [s for s in fig.get("series", []) if isinstance(s, dict)]

    ymax = 1.0
    for s in series:
        v = _f(s.get("value"), 0.0)
        e = _f(s.get("error"), 0.0)
        ymax = max(ymax, v + e)
        for p in (s.get("points") or []):
            ymax = max(ymax, _f(p, 0.0))
    ymax *= 1.14
    step = _nice_step(ymax)
    ytop = math.ceil(ymax / step - 1e-9) * step

    def y_of(value):
        return (MB + ph) - (_f(value) / ytop) * ph

    ybase = MB + ph
    ns = len(series)
    xpos = [ML + pw * (i + 0.5) / ns for i in range(ns)]
    barw = min(64.0, (pw / max(ns, 1)) * 0.55)

    out = []
    out.extend(_svg_header(W, H, title))
    out.append('  <g id="axes" font-family="Arial, Helvetica, sans-serif">')

    # 标题
    if title:
        out.append('    <text x="%.1f" y="%.1f" text-anchor="middle" font-size="16" '
                   'font-weight="bold">%s</text>'
                   % ((W / 2.0), (MT - 44), xml_escape(title)))

    # Y 轴刻度与网格
    ticks = []
    t = 0.0
    while t <= ytop + step * 1e-9:
        ticks.append(t)
        t += step
    for t in ticks:
        yy = y_of(t)
        out.append('    <line x1="%.1f" y1="%.1f" x2="%.1f" y2="%.1f" '
                   'stroke="#cccccc" stroke-width="0.7"/>' % (ML, yy, W - MR, yy))
        out.append('    <text x="%.1f" y="%.1f" text-anchor="end" font-size="11" '
                   'fill="#333333">%s</text>' % (ML - 8, yy + 4, fmt_number(t)))

    # 坐标轴
    out.append('    <line x1="%.1f" y1="%.1f" x2="%.1f" y2="%.1f" '
               'stroke="#000000" stroke-width="1.2"/>' % (ML, ybase, W - MR, ybase))
    out.append('    <line x1="%.1f" y1="%.1f" x2="%.1f" y2="%.1f" '
               'stroke="#000000" stroke-width="1.2"/>' % (ML, MT, ML, ybase))

    # 轴标签
    if xlab:
        out.append('    <text x="%.1f" y="%.1f" text-anchor="middle" font-size="13" '
                   'fill="#111111">%s</text>'
                   % ((ML + pw / 2.0), (ybase + 52), xml_escape(xlab)))
    if ylab:
        yy_center = MT + ph / 2.0
        out.append('    <text x="%.1f" y="%.1f" text-anchor="middle" font-size="13" '
                   'fill="#111111" transform="rotate(-90 %.1f %.1f)">%s</text>'
                   % (18.0, yy_center, 18.0, yy_center, xml_escape(ylab)))
    out.append("  </g>")

    # 图例（说明误差线类型与数据点含义）
    legend_lines = []
    if etype:
        legend_lines.append("Error bar: %s" % etype)
    elif any(_f(s.get("error"), 0.0) > 0 for s in series):
        legend_lines.append("Error bar: unspecified")
    if show_points:
        legend_lines.append("Dot: individual sample")
    if unit:
        legend_lines.append("Unit: %s" % unit)
    if legend_lines:
        out.append('  <g id="legend" font-family="Arial, Helvetica, sans-serif">')
        ly = MT - 20
        for line in legend_lines:
            out.append('    <text x="%.1f" y="%.1f" text-anchor="end" font-size="11" '
                       'fill="#333333">%s</text>' % (W - MR - 8, ly, xml_escape(line)))
            ly += 15
        out.append("  </g>")

    # 数据系列
    out.append('  <g id="series">')
    for i, s in enumerate(series):
        color = PALETTE[i % len(PALETTE)]
        v = _f(s.get("value"), 0.0)
        e = _f(s.get("error"), 0.0)
        label = str(s.get("label", "group%d" % (i + 1)))
        ev = str(s.get("evidence_id", ""))
        ev_attr = (' data-evidence-id="%s"' % xml_escape(ev)) if ev else ""
        xc = xpos[i]

        if stype in ("bar", "bar_with_errorbar"):
            yv = y_of(v)
            rect_h = ybase - yv
            out.append('    <rect x="%.2f" y="%.2f" width="%.2f" height="%.2f" '
                       'fill="%s" fill-opacity="0.85" stroke="#000000" '
                       'stroke-width="0.6"%s/>'
                       % (xc - barw / 2.0, yv, barw, max(rect_h, 0.0), color, ev_attr))

        if e > 0 and stype in ("bar_with_errorbar", "dot_with_errorbar"):
            yhi = y_of(v + e)
            ylo = y_of(max(v - e, 0.0))
            cap = min(8.0, barw / 3.0)
            out.append('    <line x1="%.2f" y1="%.2f" x2="%.2f" y2="%.2f" '
                       'stroke="#111111" stroke-width="1.4"%s/>'
                       % (xc, yhi, xc, ylo, ev_attr))
            out.append('    <line x1="%.2f" y1="%.2f" x2="%.2f" y2="%.2f" '
                       'stroke="#111111" stroke-width="1.4"/>'
                       % (xc - cap, yhi, xc + cap, yhi))
            out.append('    <line x1="%.2f" y1="%.2f" x2="%.2f" y2="%.2f" '
                       'stroke="#111111" stroke-width="1.4"/>'
                       % (xc - cap, ylo, xc + cap, ylo))

        # 个体数据点（小 n 时建议显示）
        if show_points:
            pts = s.get("points")
            if not isinstance(pts, list) or not pts:
                pts = [v]
            npts = len(pts)
            if npts > 1:
                spread = barw * 0.7
                offsets = [(j - (npts - 1) / 2.0) * (spread / max(npts - 1, 1)) for j in range(npts)]
            else:
                offsets = [0.0]
            for j, p in enumerate(pts):
                yp = y_of(_f(p, 0.0))
                out.append('    <circle cx="%.2f" cy="%.2f" r="3.4" fill="%s" '
                           'stroke="#ffffff" stroke-width="0.9"%s/>'
                           % (xc + offsets[j], yp, color, ev_attr))

        # n 标注
        n = s.get("n")
        if n is not None:
            ny = y_of(max(v + e, 0.0)) - 10
            out.append('    <text x="%.2f" y="%.2f" text-anchor="middle" font-size="11" '
                       'fill="#111111" font-style="italic">n=%s</text>'
                       % (xc, ny, fmt_number(n)))

        # 分组标签
        ty = ybase + 20
        if len(label) > 14:
            out.append('    <text x="%.2f" y="%.2f" text-anchor="end" font-size="12" '
                       'fill="#111111" transform="rotate(-30 %.2f %.2f)">%s</text>'
                       % (xc, ty, xc, ty, xml_escape(label)))
        else:
            out.append('    <text x="%.2f" y="%.2f" text-anchor="middle" font-size="12" '
                       'fill="#111111">%s</text>' % (xc, ty, xml_escape(label)))
    out.append("  </g>")

    # 图注（底部，最多两行）
    if caption:
        cap_lines = _wrap_text(caption, 110)[:2]
        cy = ybase + 44
        out.append('  <g id="caption" font-family="Arial, Helvetica, sans-serif">')
        for idx, line in enumerate(cap_lines):
            out.append('    <text x="%.1f" y="%.1f" text-anchor="middle" font-size="10.5" '
                       'fill="#444444">%s</text>'
                       % ((ML + pw / 2.0), cy + idx * 15, xml_escape(line)))
        out.append("  </g>")

    out.append("</svg>")
    os.makedirs(os.path.dirname(os.path.abspath(out_path)) or ".", exist_ok=True)
    with open(out_path, "w", encoding="utf-8") as fh:
        fh.write("\n".join(out) + "\n")


def svg_inventory(path):
    """统计 SVG 图元数量，供 validate 与 provenance 复核。"""
    txt, _err = read_text(path)
    if not txt:
        return {"exists": False, "bytes": 0}
    return {
        "exists": True,
        "bytes": len(txt.encode("utf-8")),
        "text_elements": txt.count("<text"),
        "rect_elements": txt.count("<rect"),
        "line_elements": txt.count("<line"),
        "circle_elements": txt.count("<circle"),
    }


# ---------------------------------------------------------------------------
# 导出（外部渲染器，缺工具时诚实降级）
# ---------------------------------------------------------------------------

def _png_size(path):
    try:
        with open(path, "rb") as fh:
            head = fh.read(24)
    except OSError:
        return None
    if head[:8] != b"\x89PNG\r\n\x1a\n":
        return None
    return int.from_bytes(head[16:20], "big"), int.from_bytes(head[20:24], "big")


def _is_pdf(path):
    try:
        with open(path, "rb") as fh:
            return fh.read(5) == b"%PDF-"
    except OSError:
        return False


def export_svg(svg, out_dir, work):
    records = []
    base = os.path.splitext(os.path.basename(svg))[0] or "figure"
    svg_w = svg_h = 0
    if ET is not None:
        try:
            root = ET.parse(svg).getroot()
            svg_w = _i(root.attrib.get("width", "900"))
            svg_h = _i(root.attrib.get("height", "560"))
        except Exception:
            pass

    # PNG
    png = os.path.join(out_dir, base + ".png")
    png_candidates = [
        ["rsvg-convert", "-w", "1600", "-h", "1000", "-f", "png", "-o", png, svg],
        ["inkscape", svg, "--export-type=png", "--export-filename", png, "--export-width=1600"],
        ["convert", svg, "-resize", "1600x1000", png],
        ["magick", svg, "-resize", "1600x1000", png],
        ["resvg", "--width", "1600", "--height", "1000", svg, png],
    ]
    png_rec = None
    for cand in png_candidates:
        try:
            proc = subprocess.run(cand, capture_output=True, text=True, timeout=120)
        except (FileNotFoundError, Exception):
            continue
        if proc.returncode == 0 and os.path.exists(png) and _png_size(png):
            wpx, hpx = _png_size(png)
            dpi = int(round(wpx / (svg_w / 96.0))) if svg_w else None
            png_rec = {
                "path": os.path.basename(png), "format": "png",
                "width_px": wpx, "height_px": hpx, "dpi": dpi,
                "color_space": "RGB", "font_check": "rasterized",
                "tool": cand[0], "note": "text rasterized into pixels",
            }
            break
    if png_rec:
        records.append(png_rec)
    else:
        records.append({
            "path": os.path.basename(png), "format": "png", "status": "failed",
            "reason": "no rasterizer available (rsvg-convert/inkscape/convert/magick/resvg)",
            "note": "SVG 源文件保留，PNG 未伪造",
        })

    # PDF
    pdf = os.path.join(out_dir, base + ".pdf")
    pdf_candidates = [
        ["rsvg-convert", "-f", "pdf", "-o", pdf, svg],
        ["inkscape", svg, "--export-type=pdf", "--export-filename", pdf],
    ]
    pdf_rec = None
    for cand in pdf_candidates:
        try:
            proc = subprocess.run(cand, capture_output=True, text=True, timeout=120)
        except (FileNotFoundError, Exception):
            continue
        if proc.returncode == 0 and os.path.exists(pdf) and _is_pdf(pdf):
            pdf_rec = {
                "path": os.path.basename(pdf), "format": "pdf", "status": "ok",
                "font_check": "embedded", "tool": cand[0], "note": "",
            }
            break
    if pdf_rec:
        records.append(pdf_rec)
    else:
        records.append({
            "path": os.path.basename(pdf), "format": "pdf", "status": "failed",
            "reason": "no PDF converter available", "note": "SVG 源文件保留，PDF 未伪造",
        })
    return records


# ---------------------------------------------------------------------------
# 校验
# ---------------------------------------------------------------------------

def validate_result(result_path, output_dir):
    issues, warnings = [], []
    res = load_json(result_path)
    if not isinstance(res, dict):
        issues.append("result.json 不存在或不可解析")
        return issues, warnings

    if not res.get("case_id"):
        issues.append("case_id 缺失")
    if res.get("status") not in ALLOWED_STATUS:
        issues.append("status 非 %s" % sorted(ALLOWED_STATUS))

    contract_fields = (res.get("runtime") or {}).get("contract_fields") or []
    for field in contract_fields:
        if field not in res:
            issues.append("output_contract 字段缺失: %s" % field)

    produced = []
    for key in ("primary_outputs", "figure_files"):
        for item in res.get(key) or []:
            if isinstance(item, dict) and item.get("path"):
                produced.append(os.path.join(output_dir, item["path"]))
    if not produced:
        issues.append("未声明任何主产物")
    for p in produced:
        if not os.path.exists(p):
            issues.append("主产物不存在: %s" % p)

    for ev in res.get("evidence_map") or []:
        if not isinstance(ev, dict):
            continue
        if not ev.get("locator"):
            issues.append("evidence_map 缺 locator: %s" % ev.get("id", "?"))
        if not ev.get("quote"):
            issues.append("evidence_map 缺 quote: %s" % ev.get("id", "?"))

    svg_path = os.path.join(output_dir, "figure.svg")
    if os.path.exists(svg_path):
        if ET is None:
            warnings.append("xml.etree 不可用，跳过 SVG 解析")
        else:
            try:
                ET.parse(svg_path)
            except Exception as exc:
                issues.append("figure.svg 无法解析: %s" % exc)

    if not res.get("sources"):
        warnings.append("sources 为空；需在 uncertainty 说明原因")
    if not res.get("uncertainty"):
        warnings.append("uncertainty 为空")
    if res.get("status") == "complete" and res.get("errors"):
        warnings.append("status=complete 但 errors 非空")
    return issues, warnings


# ---------------------------------------------------------------------------
# 合并收尾
# ---------------------------------------------------------------------------

def merge_result(result_path, evidence_path, spec_path, work):
    res = load_json(result_path) or {}
    evidence = load_json(evidence_path) or []
    spec = load_json(spec_path) or {}
    report = load_json(os.path.join(work, "extraction_report.json")) or {}

    if isinstance(evidence, dict):
        evidence = evidence.get("evidence_map", evidence.get("items", []))
    if not isinstance(evidence, list):
        evidence = []

    res["evidence_map"] = evidence
    res["provenance"] = build_provenance(spec, evidence)
    res["sources"] = merge_sources(report, evidence)

    fig = spec.get("figure", spec) if isinstance(spec, dict) else {}
    series = [s for s in fig.get("series", []) if isinstance(s, dict)]
    fig_files = []
    for item in (res.get("editable_source_files") or []):
        fig_files.append(item.get("path") if isinstance(item, dict) else item)
    if not fig_files:
        fig_files.append("figure.svg")
    res["figure_files"] = fig_files
    res["editable_source_files"] = [
        {"path": "figure.svg", "kind": "svg", "layers": True,
         "editable_text": True, "deterministic": True, "note": ""}
    ]
    res["primary_outputs"] = [
        {"path": "figure.svg", "kind": "svg"}
    ]
    # 合并导出记录
    export_records = load_json(os.path.join(work, "export_records.json"))
    if export_records and isinstance(export_records.get("records"), list):
        res["export_files"] = export_records["records"]

    # 状态判定
    svg_exists = os.path.exists(os.path.join(os.path.dirname(result_path), "figure.svg"))
    if res.get("errors"):
        res["status"] = "failed" if not svg_exists else "partial"
    elif svg_exists and series:
        res["status"] = "complete"
    else:
        res["status"] = "partial"

    res.setdefault("uncertainty", [])
    res.setdefault("pending_human", [])
    res.setdefault("degradations", [])
    res.setdefault("errors", [])
    res["change_log"] = list(res.get("change_log") or [])
    res["change_log"].append({
        "time": now_iso(), "action": "merge",
        "detail": "evidence=%d, provenance=%d, series=%d"
        % (len(evidence), len(res.get("provenance", [])), len(series)),
    })
    res["runtime"] = dict(res.get("runtime") or {})
    res["runtime"]["finished_at"] = now_iso()
    save_json(result_path, res)
    return res


def build_provenance(spec, evidence):
    prov = []
    fig = spec.get("figure", spec) if isinstance(spec, dict) else {}
    for s in fig.get("series", []) if isinstance(fig, dict) else []:
        if not isinstance(s, dict):
            continue
        ev = s.get("evidence_id", "")
        prov.append({
            "element": s.get("id", "?"),
            "kind": "series",
            "evidence_id": ev,
            "source_ref": s.get("source_ref", ""),
            "mapping": "label=%s value=%s error=%s n=%s"
                       % (s.get("label", ""), s.get("value", ""), s.get("error", ""), s.get("n", "")),
            "version": "v1",
            "confirmed": bool(ev),
        })
    return prov


def merge_sources(report, evidence):
    seen = {}
    for item in report.get("materials") or []:
        ref = item.get("rel") or os.path.basename(item.get("path", ""))
        seen[ref] = {"ref": ref, "path": item.get("path", ""), "used_for": "材料"}
    for ev in evidence:
        ref = ev.get("source_ref", "")
        if ref and ref not in seen:
            seen[ref] = {"ref": ref, "path": "", "used_for": ev.get("claim_kind", "证据")}
    return list(seen.values())
