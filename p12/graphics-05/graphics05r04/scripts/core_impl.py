# -*- coding: utf-8 -*-
"""core_impl.py — XRD 图稿自查与修复 Skill 的实现层。

只依赖 Python 标准库；PDF 文本抽取与 SVG->PNG/PDF 导出经 subprocess 调用外部工具，
缺工具时如实降级，不伪造产物。所有文件读写容错，坏 JSON/坏编码/空输入不崩溃。
"""

import csv
import io
import json
import math
import os
import re
import subprocess
import sys
from datetime import datetime, timezone

# ---------------------------------------------------------------------------
# 基础工具
# ---------------------------------------------------------------------------

IMAGE_EXTS = {".png", ".jpg", ".jpeg", ".tif", ".tiff", ".bmp", ".gif", ".webp"}
PDF_EXTS = {".pdf"}
DATA_EXTS = {".xy", ".txt", ".csv", ".dat", ".asc", ".raw", ".ras", ".udf",
             ".xrdml", ".prn", ".tab", ".x_y", ".qda", ".uxd"}
DOC_EXTS = {".md", ".json", ".yaml", ".yml", ".xml", ".html", ".rtf", ".tex"}
MAX_TEXT_BYTES = 2 * 1024 * 1024       # 文本文件单文件上限
MAX_IMAGE_BYTES = 50 * 1024 * 1024     # 图像文件单文件上限
MAX_PDF_BYTES = 80 * 1024 * 1024


def now_iso():
    return datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")


def load_json(path):
    """读取 JSON，优先 utf-8-sig；失败返回 (None, 错误说明)。"""
    try:
        with open(path, "r", encoding="utf-8-sig") as f:
            return json.load(f), None
    except FileNotFoundError as e:
        return None, "文件不存在: %s" % e
    except UnicodeDecodeError:
        try:
            with open(path, "r", encoding="gb18030") as f:
                return json.load(f), None
        except Exception as e:
            return None, "编码失败: %s" % e
    except Exception as e:
        return None, "JSON 解析失败: %s" % e


def save_json(path, obj):
    d = os.path.dirname(os.path.abspath(path))
    os.makedirs(d, exist_ok=True)
    with open(path, "w", encoding="utf-8", newline="\n") as f:
        json.dump(obj, f, ensure_ascii=False, indent=2)
        f.write("\n")


def read_text_robust(path, max_bytes=MAX_TEXT_BYTES):
    """按 utf-8-sig/utf-8/gb18030/latin-1 顺序容错读取文本。"""
    try:
        size = os.path.getsize(path)
    except OSError as e:
        return None, "unknown", "读取失败: %s" % e
    if size > max_bytes:
        return None, "unknown", "文件超限(%d B)，跳过" % size
    raw = None
    err = None
    try:
        with open(path, "rb") as f:
            raw = f.read()
    except OSError as e:
        return None, "unknown", "读取失败: %s" % e
    for enc in ("utf-8-sig", "utf-8", "gb18030", "latin-1"):
        try:
            return raw.decode(enc), enc, None
        except (UnicodeDecodeError, LookupError) as e:
            err = "%s: %s" % (enc, e)
    return None, "unknown", err


def xml_escape(s):
    return (str(s).replace("&", "&amp;").replace("<", "&lt;")
            .replace(">", "&gt;").replace('"', "&quot;"))


def fmt_num(x, nd=4):
    if x is None:
        return "0"
    try:
        x = float(x)
    except (TypeError, ValueError):
        return str(x)
    if abs(x) < 1e-14:
        x = 0.0
    if abs(x) >= 1e6 or (abs(x) < 1e-4 and x != 0):
        return ("%.4e" % x)
    s = ("%%.%df" % nd) % x
    s = s.rstrip("0").rstrip(".")
    return s or "0"


def find_key_recursive(obj, key, out=None):
    """递归查找 key（大小写不敏感），返回 [(路径, 值)]。"""
    if out is None:
        out = []
    if isinstance(obj, dict):
        for k, v in obj.items():
            if str(k).lower() == key.lower():
                out.append((k, v))
            find_key_recursive(v, key, out)
    elif isinstance(obj, list):
        for v in obj:
            find_key_recursive(v, key, out)
    return out


# ---------------------------------------------------------------------------
# 输入发现与解析
# ---------------------------------------------------------------------------

def discover_inputs(input_dir):
    """扫描输入目录，返回 (case_path, task_path, materials, warnings)。"""
    case_path = None
    task_path = None
    materials = []
    warnings = []
    if not os.path.isdir(input_dir):
        return None, None, [], ["输入目录不存在: %s" % input_dir]
    for root, dirs, files in os.walk(input_dir):
        dirs[:] = [d for d in dirs if not d.startswith(".")]
        for name in sorted(files):
            if name.startswith("."):
                continue
            full = os.path.join(root, name)
            base = name.lower()
            if base == "case.json":
                case_path = full
                continue
            if base == "task.md":
                task_path = full
                continue
            ext = os.path.splitext(base)[1]
            try:
                size = os.path.getsize(full)
            except OSError as e:
                warnings.append({"path": full, "detail": str(e)})
                continue
            if ext in IMAGE_EXTS and size <= MAX_IMAGE_BYTES:
                materials.append(full)
            elif ext in PDF_EXTS and size <= MAX_PDF_BYTES:
                materials.append(full)
            elif ext in DATA_EXTS and size <= MAX_TEXT_BYTES:
                materials.append(full)
            elif ext in DOC_EXTS and size <= MAX_TEXT_BYTES:
                materials.append(full)
            else:
                warnings.append({"path": full, "detail": "未识别类型或超限，跳过"})
    if case_path is None:
        warnings.append("未找到 /input/case.json")
    if task_path is None:
        warnings.append("未找到 /input/task.md")
    return case_path, task_path, materials, warnings


def extract_case_id(data):
    for k in ("case_id", "caseId", "id", "challenge_id", "armiId", "taskId"):
        v = data.get(k)
        if isinstance(v, str) and v.strip():
            return v.strip()
        if isinstance(v, (int, float)):
            return str(v)
    return "unknown"


def find_output_contract(data):
    """查找 output_contract（优先精确名，再兜底 contract/outputs）。"""
    for key in ("output_contract", "output_contracts", "contract"):
        hits = find_key_recursive(data, key)
        if hits:
            return hits[0][1]
    return None


def scan_case(case_path, task_path):
    summary = {
        "case_id": "unknown",
        "has_case": False,
        "has_task": False,
        "output_contract": None,
        "case_keys": [],
        "task_title": "",
        "errors": [],
        "degradations": [],
    }
    if case_path and os.path.exists(case_path):
        data, err = load_json(case_path)
        if data is None:
            summary["errors"].append({"item": "case.json", "detail": err})
        else:
            summary["has_case"] = True
            if isinstance(data, dict):
                summary["case_keys"] = list(data.keys())
                summary["case_id"] = extract_case_id(data)
                summary["output_contract"] = find_output_contract(data)
            if summary["output_contract"] is None:
                summary["degradations"].append({
                    "item": "output_contract",
                    "detail": "case.json 未声明 output_contract；按内置最小契约输出并显式标注",
                })
    else:
        summary["errors"].append({"item": "case.json", "detail": "不存在"})
    if task_path and os.path.exists(task_path):
        text, _enc, err = read_text_robust(task_path)
        if text is None:
            summary["errors"].append({"item": "task.md", "detail": err})
        else:
            summary["has_task"] = True
            first = text.strip().splitlines()[0] if text.strip() else ""
            summary["task_title"] = first.lstrip("#").strip()[:80]
    else:
        summary["errors"].append({"item": "task.md", "detail": "不存在"})
    return summary


# ---------------------------------------------------------------------------
# 结果骨架
# ---------------------------------------------------------------------------

BASE_STATUSES = {"complete", "partial", "failed", "insufficient_evidence",
                 "input_error", "ok"}

BASE_KEYS = [
    "case_id", "status", "primary_outputs", "editable_source_files",
    "export_files", "provenance", "evidence_map", "sources", "uncertainty",
    "limitations", "pending_human", "errors", "degradations", "change_log",
    "runtime",
]


def make_skeleton(summary, started_at):
    case_id = (summary.get("case_id") or "unknown")
    contract = summary.get("output_contract")
    status = "input_error" if summary.get("errors") else "partial"
    res = {
        "case_id": case_id,
        "status": status,
        "primary_outputs": [],
        "editable_source_files": [],
        "export_files": [],
        "provenance": [],
        "evidence_map": [],
        "sources": [],
        "uncertainty": [],
        "limitations": [],
        "pending_human": [],
        "errors": list(summary.get("errors", [])),
        "degradations": list(summary.get("degradations", [])),
        "change_log": [{
            "time": started_at,
            "action": "scaffold",
            "detail": "落盘部分结果骨架；后续阶段仅做增量改进",
        }],
        "runtime": {
            "started_at": started_at,
            "case_keys": list(summary.get("case_keys", [])),
            "input_dir": "/input",
            "output_dir": "/app/output",
        },
    }
    # output_contract 的键原样回填到顶层（缺值置 null/[]，不改名、不删键）
    if isinstance(contract, dict):
        for k, v in contract.items():
            if k not in res:
                res[k] = v
        res["contract"] = contract
    elif contract is not None:
        res["contract"] = contract
    return res


# ---------------------------------------------------------------------------
# 材料检查
# ---------------------------------------------------------------------------

def _jpeg_dims(path):
    try:
        with open(path, "rb") as f:
            data = f.read(1 << 19)
    except OSError:
        return None, None
    i, n = 2, len(data)
    while i + 9 < n:
        if data[i] != 0xFF:
            i += 1
            continue
        marker = data[i + 1]
        if marker in (0xC0, 0xC1, 0xC2, 0xC3, 0xC5, 0xC6, 0xC7,
                      0xC9, 0xCA, 0xCB, 0xCD, 0xCE, 0xCF):
            h = int.from_bytes(data[i + 5:i + 7], "big")
            w = int.from_bytes(data[i + 7:i + 9], "big")
            return w, h
        if marker in (0xD8, 0xD9) or 0xD0 <= marker <= 0xD7:
            i += 2
            continue
        if i + 4 >= n:
            break
        seglen = int.from_bytes(data[i + 2:i + 4], "big")
        i += 2 + max(seglen, 2)
    return None, None


def image_info(path):
    try:
        with open(path, "rb") as f:
            head = f.read(24)
    except OSError as e:
        return {"format": "unknown", "error": str(e)}
    if head[:8] == b"\x89PNG\r\n\x1a\n":
        w = int.from_bytes(head[16:20], "big")
        h = int.from_bytes(head[20:24], "big")
        return {"format": "png", "width": w, "height": h}
    if head[:6] in (b"GIF87a", b"GIF89a"):
        return {"format": "gif",
                "width": int.from_bytes(head[6:8], "little"),
                "height": int.from_bytes(head[8:10], "little")}
    if head[:2] == b"BM":
        return {"format": "bmp",
                "width": int.from_bytes(head[18:22], "little"),
                "height": int.from_bytes(head[22:26], "little")}
    if head[:2] == b"\xff\xd8":
        w, h = _jpeg_dims(path)
        return {"format": "jpeg", "width": w, "height": h}
    if head[:4] in (b"II*\x00", b"MM\x00*"):
        return {"format": "tiff", "width": None, "height": None,
                "note": "TIFF 尺寸未解析（可编辑文本层面不依赖）"}
    if head[:4] == b"RIFF" and head[8:12] == b"WEBP":
        return {"format": "webp", "width": None, "height": None}
    return {"format": "unknown"}


def extract_pdf_text(path, work_dir):
    """用 pdftotext 抽取 PDF 文本；不可用则返回空与原因。"""
    pages = {}
    note = ""
    for candidate in ("pdftotext",):
        exe = None
        for base in os.environ.get("PATH", "").split(os.pathsep) + ["/usr/bin", "/usr/local/bin"]:
            p = os.path.join(base, candidate) if base else candidate
            if os.path.isfile(p) and os.access(p, os.X_OK):
                exe = p
                break
        if exe is None and candidate in ("pdftotext",):
            try:
                subprocess.run(["pdftotext", "-v"], stdout=subprocess.DEVNULL,
                               stderr=subprocess.DEVNULL, timeout=10)
                exe = "pdftotext"
            except Exception:
                exe = None
        if exe is None:
            note = "pdftotext 不可用，无法抽取 PDF 文本层（如为扫描件需 OCR）"
            return pages, note
        out_prefix = os.path.join(work_dir, "pdf_text")
        os.makedirs(work_dir, exist_ok=True)
        try:
            subprocess.run([exe, "-layout", path, out_prefix],
                           stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL,
                           timeout=120)
            base = out_prefix + "-"
            for n in range(1, 500):
                p = "%s%d.txt" % (base, n)
                if os.path.exists(p):
                    text, _e, _err = read_text_robust(p)
                    pages[n] = text or ""
                else:
                    break
            if pages:
                note = "pdftotext 抽取 %d 页文本" % len(pages)
            else:
                note = "pdftotext 未产出文本层（可能为扫描件）"
        except Exception as e:
            note = "pdftotext 执行失败: %s" % e
        break
    return pages, note


def split_tokens(line):
    return re.split(r"[,\t;，；\s]+", line.strip())


def parse_numeric_columns(path, max_lines=20000):
    text, _enc, err = read_text_robust(path)
    if text is None:
        return {"n_points": 0, "error": err}
    rows = []
    header_lines = 0
    for line in text.splitlines()[:max_lines]:
        s = line.strip()
        if not s:
            continue
        toks = split_tokens(s)
        if not toks:
            continue
        try:
            vals = [float(t) for t in toks]
        except ValueError:
            header_lines += 1
            continue
        rows.append(vals)
    if not rows:
        return {"n_points": 0, "header_lines": header_lines,
                "error": "未解析到数值数据行"}
    ncols = max(len(r) for r in rows)
    if ncols < 2:
        return {"n_points": len(rows), "n_columns": ncols,
                "header_lines": header_lines,
                "error": "列数不足 2，无法形成 2θ–强度曲线"}
    cols = list(zip(*[r for r in rows if len(r) == ncols]))
    x = cols[0]
    y_ranges = {}
    for j in range(1, ncols):
        lo, hi = min(cols[j]), max(cols[j])
        if hi - lo > 0:
            y_ranges[j] = [lo, hi]
    primary = (min(y_ranges) if y_ranges else None)
    # 默认主强度列为第二列；若首列更像角度则保持第二列
    x_is_angle_like = (min(x) >= -1 and max(x) <= 180 and
                       (len(x) < 2 or x[0] <= x[-1]))
    if not x_is_angle_like:
        primary = None
        x = cols[1]
        if len(cols) > 2:
            y_ranges = {j: [min(cols[j]), max(cols[j])] for j in range(2, ncols)}
            primary = min(y_ranges)
    preview = rows[:3] + rows[-2:] if len(rows) > 5 else rows
    return {
        "n_points": len(rows),
        "n_columns": ncols,
        "x_column": 0,
        "y_columns": sorted(y_ranges.keys()),
        "primary_y": primary,
        "x_range": [min(x), max(x)],
        "y_ranges": y_ranges,
        "header_lines": header_lines,
        "preview": preview,
        "delimiter": "auto",
    }


def inspect_materials(input_dir, materials, work_dir):
    report = {"materials": [], "warnings": [], "ocr_needed": []}
    for m in materials:
        try:
            size = os.path.getsize(m)
        except OSError as e:
            report["warnings"].append({"path": m, "detail": str(e)})
            continue
        rel = os.path.relpath(m, input_dir) if input_dir else m
        low = m.lower()
        ext = os.path.splitext(low)[1]
        item = {"path": m, "rel": rel, "bytes": size, "type": ext.lstrip(".")}
        if ext in IMAGE_EXTS:
            item["image"] = image_info(m)
        elif ext in PDF_EXTS:
            pages, note = extract_pdf_text(m, work_dir)
            item["pdf"] = {"pages": sorted(pages.keys()), "note": note}
            if not pages:
                item["pdf"]["no_text_layer"] = True
                report["ocr_needed"].append(m)
        elif ext in DATA_EXTS:
            item["data"] = parse_numeric_columns(m)
        elif ext in DOC_EXTS:
            text, enc, err = read_text_robust(m)
            item["doc"] = {"encoding": enc, "chars": len(text or ""), "error": err}
            if text:
                item["doc"]["preview"] = text[:400]
        report["materials"].append(item)
    return report


# ---------------------------------------------------------------------------
# 确定性 SVG 渲染（纯标准库）
# ---------------------------------------------------------------------------

def nice_ticks(lo, hi, n=6):
    if lo is None or hi is None:
        return []
    lo, hi = float(lo), float(hi)
    if hi < lo:
        lo, hi = hi, lo
    if hi - lo < 1e-12:
        return [lo]
    step = (hi - lo) / max(float(n), 1.0)
    mag = 10 ** math.floor(math.log10(step))
    for m in (1.0, 2.0, 5.0, 10.0):
        if m * mag >= step:
            step = m * mag
            break
    start = math.ceil(lo / step - 1e-9) * step
    ticks = []
    v = start
    while v <= hi + step * 1e-6:
        if v >= lo - step * 1e-6:
            ticks.append(round(v, 10))
        v += step
    return ticks


def _curve_range(spec):
    xs, ys = [], []
    for c in spec.get("curves", []):
        pts = c.get("points") or []
        for p in pts:
            if isinstance(p, (list, tuple)) and len(p) >= 2:
                try:
                    xs.append(float(p[0]))
                    ys.append(float(p[1]))
                except (TypeError, ValueError):
                    pass
    for p in spec.get("peaks", []):
        if p.get("x") is not None:
            try:
                xs.append(float(p["x"]))
            except (TypeError, ValueError):
                pass
    for s in spec.get("sticks", []):
        for v in s.get("positions", []) or []:
            try:
                xs.append(float(v))
            except (TypeError, ValueError):
                pass
    return xs, ys


def render_svg(spec, out_path):
    fig = spec.get("figure") or {}
    W = float(fig.get("width", 1000))
    H = float(fig.get("height", 640))
    title = fig.get("title", "")
    xlabel = fig.get("xlabel", "2\u03b8 (\u00b0)")
    ylabel = fig.get("ylabel", "Intensity (a.u.)")
    left, right, top, bottom = 92, 42, 58, 82
    plot_w = W - left - right
    plot_h = H - top - bottom

    xs, ys = _curve_range(spec)
    xmin = fig.get("xmin")
    xmax = fig.get("xmax")
    ymin = fig.get("ymin")
    ymax = fig.get("ymax")
    if xmin is None and xs:
        xmin = min(xs)
    if xmax is None and xs:
        xmax = max(xs)
    if ymin is None and ys:
        ymin = min(ys)
    if ymax is None and ys:
        ymax = max(ys)
    if xmin is None:
        xmin, xmax = 0.0, 100.0
    if ymin is None:
        ymin, ymax = 0.0, 100.0
    if xmax == xmin:
        xmax = xmin + 1.0
    if ymax == ymin:
        ymax = ymin + 1.0

    def px(x):
        return left + (float(x) - xmin) / (xmax - xmin) * plot_w

    def py(y):
        return top + (1.0 - (float(y) - ymin) / (ymax - ymin)) * plot_h

    parts = []
    parts.append('<?xml version="1.0" encoding="UTF-8"?>')
    parts.append('<svg xmlns="http://www.w3.org/2000/svg" width="%d" height="%d" '
                 'viewBox="0 0 %d %d" data-skill="xrd-figure-checker" '
                 'data-render="deterministic">' % (W, H, W, H))
    parts.append('  <rect x="0" y="0" width="%d" height="%d" fill="#ffffff"/>' % (W, H))

    if title:
        parts.append('  <text x="%d" y="26" text-anchor="middle" '
                     'font-family="DejaVu Sans, sans-serif" font-size="18" '
                     'font-weight="bold">%s</text>'
                     % (W / 2, xml_escape(title)))

    # 坐标轴与网格
    parts.append('  <g data-role="axes">')
    parts.append('    <line x1="%g" y1="%g" x2="%g" y2="%g" stroke="#000000" '
                 'stroke-width="1.4"/>' % (left, top + plot_h, left, top))
    parts.append('    <line x1="%g" y1="%g" x2="%g" y2="%g" stroke="#000000" '
                 'stroke-width="1.4"/>' % (left, top + plot_h, left + plot_w, top + plot_h))
    for t in nice_ticks(xmin, xmax, 6):
        x = px(t)
        parts.append('    <line x1="%g" y1="%g" x2="%g" y2="%g" stroke="#cccccc" '
                     'stroke-width="0.6"/>' % (x, top, x, top + plot_h))
        parts.append('    <text x="%g" y="%g" text-anchor="middle" '
                     'font-family="DejaVu Sans, sans-serif" font-size="12">%s</text>'
                     % (x, top + plot_h + 18, fmt_num(t)))
    for t in nice_ticks(ymin, ymax, 5):
        y = py(t)
        parts.append('    <line x1="%g" y1="%g" x2="%g" y2="%g" stroke="#cccccc" '
                     'stroke-width="0.6"/>' % (left, y, left + plot_w, y))
        parts.append('    <text x="%g" y="%g" text-anchor="end" '
                     'font-family="DejaVu Sans, sans-serif" font-size="12">%s</text>'
                     % (left - 8, y + 4, fmt_num(t)))
    parts.append('    <text x="%g" y="%g" text-anchor="middle" '
                 'font-family="DejaVu Sans, sans-serif" font-size="15">%s</text>'
                 % (left + plot_w / 2, H - 22, xml_escape(xlabel)))
    parts.append('    <text x="%g" y="%g" text-anchor="middle" '
                 'font-family="DejaVu Sans, sans-serif" font-size="15" '
                 'transform="rotate(-90 %d %d)">%s</text>'
                 % (left - 52, top + plot_h / 2, left - 52, top + plot_h / 2,
                    xml_escape(ylabel)))
    parts.append('  </g>')

    # 曲线
    parts.append('  <g data-role="curves">')
    for c in spec.get("curves", []):
        pts = c.get("points") or []
        pts_s = []
        for p in pts:
            if isinstance(p, (list, tuple)) and len(p) >= 2:
                try:
                    pts_s.append("%.3f,%.3f" % (px(float(p[0])), py(float(p[1]))))
                except (TypeError, ValueError):
                    continue
        if not pts_s:
            continue
        color = c.get("color", "#1f77b4")
        width = c.get("width", 1.6)
        attrs = []
        if c.get("evidence_id"):
            attrs.append('data-evidence-id="%s"' % xml_escape(c["evidence_id"]))
        if c.get("source_ref"):
            attrs.append('data-source-ref="%s"' % xml_escape(c["source_ref"]))
        parts.append('    <polyline points="%s" fill="none" stroke="%s" '
                     'stroke-width="%g" stroke-linejoin="round" %s/>'
                     % (" ".join(pts_s), color, width, " ".join(attrs)))
    parts.append('  </g>')

    # PDF 卡线（stick patterns）
    parts.append('  <g data-role="sticks">')
    for s in spec.get("sticks", []):
        positions = s.get("positions", []) or []
        color = s.get("color", "#333333")
        heights = s.get("heights") or []
        for i, v in enumerate(positions):
            try:
                x = px(float(v))
            except (TypeError, ValueError):
                continue
            if i < len(heights):
                try:
                    top_y = py(float(heights[i]))
                except (TypeError, ValueError):
                    top_y = top
            else:
                top_y = top + plot_h * 0.12
            attrs = []
            if s.get("evidence_id"):
                attrs.append('data-evidence-id="%s"' % xml_escape(s["evidence_id"]))
            parts.append('    <line x1="%g" y1="%g" x2="%g" y2="%g" stroke="%s" '
                         'stroke-width="1.2" %s/>'
                         % (x, top + plot_h, x, top_y, color, " ".join(attrs)))
    parts.append('  </g>')

    # 峰位标注
    parts.append('  <g data-role="peaks">')
    for p in spec.get("peaks", []):
        try:
            x = px(float(p.get("x", 0)))
            yv = float(p.get("y"))
            y = py(yv)
        except (TypeError, ValueError):
            continue
        attrs = []
        if p.get("evidence_id"):
            attrs.append('data-evidence-id="%s"' % xml_escape(p["evidence_id"]))
        parts.append('    <line x1="%g" y1="%g" x2="%g" y2="%g" stroke="#999999" '
                     'stroke-width="0.8" stroke-dasharray="3,3" %s/>'
                     % (x, y, x, top, " ".join(attrs)))
        label_bits = []
        if p.get("hkl"):
            label_bits.append(str(p["hkl"]))
        if p.get("phase"):
            label_bits.append(str(p["phase"]))
        label = " ".join(label_bits)
        y_label = y - 6
        if y_label < top + 10:
            y_label = top + 14
        parts.append('    <text x="%g" y="%g" text-anchor="middle" '
                     'font-family="DejaVu Sans, sans-serif" font-size="11" '
                     'fill="#333333" %s>%s</text>'
                     % (x, y_label, " ".join(attrs), xml_escape(label)))
    parts.append('  </g>')

    # 图例
    legend = spec.get("legend") or {}
    items = legend.get("items") or [c.get("label") for c in spec.get("curves", [])]
    items = [i for i in items if i]
    if items and legend.get("show", True) is not False:
        lx = float(legend.get("x", left + plot_w - 150))
        ly = float(legend.get("y", top + 18))
        parts.append('  <g data-role="legend">')
        parts.append('    <rect x="%g" y="%g" width="140" height="%g" fill="#ffffff" '
                     'fill-opacity="0.92" stroke="#dddddd"/>'
                     % (lx - 8, ly - 14, 22 + 16 * len(items)))
        for i, it in enumerate(items):
            color = "#1f77b4"
            if i < len(spec.get("curves", [])):
                color = spec["curves"][i].get("color", color)
            parts.append('    <line x1="%g" y1="%g" x2="%g" y2="%g" stroke="%s" '
                         'stroke-width="2"/>' % (lx, ly + 16 * i, lx + 18, ly + 16 * i, color))
            parts.append('    <text x="%g" y="%g" font-family="DejaVu Sans, sans-serif" '
                         'font-size="12">%s</text>' % (lx + 24, ly + 16 * i + 4, xml_escape(it)))
        parts.append('  </g>')

    for pl in spec.get("panel_labels", []) or []:
        parts.append('  <text x="%g" y="%g" font-family="DejaVu Sans, sans-serif" '
                     'font-size="16" font-weight="bold">%s</text>'
                     % (float(pl.get("x", left + 6)), float(pl.get("y", top + 20)),
                        xml_escape(pl.get("text", ""))))

    parts.append('</svg>')
    d = os.path.dirname(os.path.abspath(out_path))
    os.makedirs(d, exist_ok=True)
    with open(out_path, "w", encoding="utf-8", newline="\n") as f:
        f.write("\n".join(parts))
        f.write("\n")
    return out_path


def svg_inventory(path):
    try:
        with open(path, "r", encoding="utf-8") as f:
            text = f.read()
    except OSError as e:
        return {"error": str(e)}
    counts = {}
    for tag in ("polyline", "line", "rect", "text", "path", "circle", "g"):
        counts[tag] = text.count("<%s" % tag)
    return {
        "bytes": os.path.getsize(path),
        "elements": counts,
        "editable_text": "<text" in text,
        "has_evidence_ids": "data-evidence-id" in text,
    }


# ---------------------------------------------------------------------------
# 导出（SVG -> PNG/PDF，经 subprocess）
# ---------------------------------------------------------------------------

def export_svg(svg_path, out_dir, work_dir):
    os.makedirs(out_dir, exist_ok=True)
    os.makedirs(work_dir, exist_ok=True)
    records = []
    base = os.path.splitext(os.path.basename(svg_path))[0]
    png_path = os.path.join(out_dir, base + ".png")
    pdf_path = os.path.join(out_dir, base + ".pdf")

    # PNG
    png_tool = None
    for tool, args in (
        ("rsvg-convert", ["rsvg-convert", "-w", "1600", "-h", "1000", svg_path, "-o", png_path]),
        ("inkscape", ["inkscape", svg_path, "--export-filename", png_path,
                      "--export-width", "1600", "--export-height", "1000"]),
        ("magick", ["magick", "-density", "192", svg_path, "-resize", "1600x1000", png_path]),
        ("convert", ["convert", "-density", "192", svg_path, "-resize", "1600x1000", png_path]),
        ("chromium", ["chromium", "--headless", "--disable-gpu", "--screenshot=" + png_path,
                      "--window-size=1600,1000", svg_path]),
    ):
        try:
            r = subprocess.run(args, stdout=subprocess.DEVNULL,
                               stderr=subprocess.DEVNULL, timeout=120)
            if r.returncode == 0 and os.path.exists(png_path) and os.path.getsize(png_path) > 0:
                png_tool = tool
                break
        except Exception:
            continue
    if png_tool:
        records.append({
            "path": os.path.basename(png_path), "format": "png",
            "width_px": 1600, "height_px": 1000, "dpi": 192,
            "color_space": "RGB", "font_check": "rasterized",
            "tool": png_tool, "note": "",
        })
    else:
        records.append({
            "path": os.path.basename(png_path), "format": "png",
            "status": "failed", "tool": None,
            "reason": "无可用 SVG 光栅化器（rsvg-convert/inkscape/magick/chromium）",
        })

    # PDF
    pdf_tool = None
    for tool, args in (
        ("rsvg-convert", ["rsvg-convert", "-f", "pdf", svg_path, "-o", pdf_path]),
        ("inkscape", ["inkscape", svg_path, "--export-filename", pdf_path,
                      "--export-type", "pdf"]),
        ("chromium", ["chromium", "--headless", "--disable-gpu",
                      "--print-to-pdf=" + pdf_path, svg_path]),
    ):
        try:
            r = subprocess.run(args, stdout=subprocess.DEVNULL,
                               stderr=subprocess.DEVNULL, timeout=120)
            if r.returncode == 0 and os.path.exists(pdf_path) and os.path.getsize(pdf_path) > 0:
                pdf_tool = tool
                break
        except Exception:
            continue
    if pdf_tool:
        records.append({
            "path": os.path.basename(pdf_path), "format": "pdf", "tool": pdf_tool, "note": "",
        })
    else:
        records.append({
            "path": os.path.basename(pdf_path), "format": "pdf", "status": "failed",
            "reason": "无可用 SVG->PDF 转换器",
        })
    return records


# ---------------------------------------------------------------------------
# 校验与合并
# ---------------------------------------------------------------------------

def _exists_or_note(output_dir, rel):
    if not rel:
        return False, "缺少 path"
    full = os.path.join(output_dir, rel) if not os.path.isabs(rel) else rel
    if os.path.exists(full):
        return True, ""
    return False, "产物文件不存在: %s" % full


def validate_result(result_path, output_dir):
    issues, warnings = [], []
    if not os.path.exists(result_path):
        return [{"item": "result.json", "detail": "不存在"}], warnings
    res, err = load_json(result_path)
    if res is None:
        return [{"item": "result.json", "detail": err}], warnings
    if not isinstance(res, dict):
        return [{"item": "result.json", "detail": "顶层应为对象"}], warnings
    for k in BASE_KEYS:
        if k not in res:
            issues.append({"item": "result.json", "detail": "缺少字段 %s" % k})
    if not res.get("case_id"):
        issues.append({"item": "result.json", "detail": "case_id 为空"})
    if res.get("status") not in BASE_STATUSES:
        issues.append({"item": "result.json", "detail": "status 非法: %s" % res.get("status")})
    contract = res.get("contract") or {}
    if isinstance(contract, dict):
        for k in contract:
            if k not in res:
                issues.append({"item": "result.json",
                               "detail": "output_contract 字段 %s 未回填" % k})
    for i, ev in enumerate(res.get("evidence_map", []) or []):
        if not isinstance(ev, dict):
            issues.append({"item": "evidence_map[%d]" % i, "detail": "非对象"})
            continue
        if not ev.get("locator"):
            issues.append({"item": "evidence_map[%d]" % i, "detail": "缺少 locator"})
        if not ev.get("quote"):
            issues.append({"item": "evidence_map[%d]" % i, "detail": "缺少 quote"})
    for i, pv in enumerate(res.get("provenance", []) or []):
        if not isinstance(pv, dict):
            issues.append({"item": "provenance[%d]" % i, "detail": "非对象"})
            continue
        if not pv.get("element"):
            issues.append({"item": "provenance[%d]" % i, "detail": "缺少 element"})
        if not (pv.get("evidence_id") or pv.get("source_ref")):
            issues.append({"item": "provenance[%d]" % i, "detail": "缺少证据指回"})
    for grp in ("primary_outputs", "editable_source_files", "export_files"):
        for i, item in enumerate(res.get(grp, []) or []):
            if not isinstance(item, dict):
                issues.append({"item": "%s[%d]" % (grp, i), "detail": "非对象"})
                continue
            if item.get("status") == "failed":
                continue
            ok, msg = _exists_or_note(output_dir, item.get("path"))
            if not ok:
                issues.append({"item": item.get("path") or "%s[%d]" % (grp, i),
                               "detail": msg})
    return issues, warnings


def merge_result(result_path, evidence_path, spec_path, work_dir,
                 inspection_path=None):
    res, err = load_json(result_path)
    if res is None:
        res = make_skeleton({"case_id": "unknown", "errors": [{"item": "result.json", "detail": err}]},
                            now_iso())
    evidence = {}
    if evidence_path and os.path.exists(evidence_path):
        evidence, _ = load_json(evidence_path)
        if evidence is None:
            evidence = {}
    spec = {}
    if spec_path and os.path.exists(spec_path):
        spec, _ = load_json(spec_path)
        if spec is None:
            spec = {}

    ev_list = evidence.get("evidence_map", []) if isinstance(evidence, dict) else []
    res["evidence_map"] = ev_list if isinstance(ev_list, list) else []

    provenance = []
    if isinstance(spec, dict):
        provenance = spec.get("provenance", []) or []
    for ev in res["evidence_map"]:
        for target in (ev.get("maps_to") or []):
            if not any(p.get("element") == target for p in provenance):
                provenance.append({
                    "element": target,
                    "evidence_id": ev.get("id"),
                    "source_ref": ev.get("source_ref"),
                    "mapping": ev.get("claim", ""),
                    "version": "v1",
                    "confirmed": ev.get("status") == "confirmed",
                })
    res["provenance"] = provenance

    src_merge = {}
    for s in res.get("sources", []) or []:
        if isinstance(s, dict) and s.get("ref"):
            src_merge[s["ref"]] = s
    for s in evidence.get("sources", []) if isinstance(evidence, dict) else []:
        if isinstance(s, dict) and s.get("ref"):
            src_merge.setdefault(s["ref"], s)
    res["sources"] = list(src_merge.values())

    for key in ("uncertainty", "limitations", "pending_human"):
        extra = evidence.get(key, []) if isinstance(evidence, dict) else []
        cur = res.get(key) or []
        if isinstance(extra, list):
            for item in extra:
                if item not in cur:
                    cur.append(item)
        res[key] = cur

    res["runtime"] = res.get("runtime") or {}
    res["runtime"]["merged_at"] = now_iso()
    res["change_log"] = res.get("change_log") or []
    res["change_log"].append({
        "time": now_iso(),
        "action": "merge",
        "detail": "合并 evidence_map/provenance/sources/limitations，进入复核收尾",
    })

    # 产物登记：editable_source_files 指向 SVG；export_files 指向成功导出的文件
    if spec_path and os.path.exists(spec_path):
        svg = (spec.get("figure") or {}).get("svg_output") or \
              os.path.join("/app/output", (spec.get("figure") or {}).get("stem", "figure") + ".svg")
        if not any(e.get("path") == os.path.basename(svg) for e in res.get("editable_source_files", [])):
            res["editable_source_files"].append({
                "path": os.path.basename(svg), "kind": "svg",
                "layers": True, "editable_text": True, "note": "确定性重绘源文件",
            })
    if not res.get("primary_outputs") and res.get("editable_source_files"):
        res["primary_outputs"] = [{
            "path": res["editable_source_files"][0].get("path"),
            "kind": "svg",
        }]

    has_main = bool(res.get("primary_outputs") or res.get("editable_source_files"))
    if res.get("errors"):
        res["status"] = "input_error"
    elif has_main and not any(e.get("status") == "failed" for e in res.get("export_files", [])):
        res["status"] = "complete"
    else:
        res["status"] = "partial"
    save_json(result_path, res)
    return res
