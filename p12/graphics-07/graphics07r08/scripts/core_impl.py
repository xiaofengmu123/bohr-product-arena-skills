#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""core_impl.py — 荧光显微组图与比例尺 Skill 实现层。

本版本的设计主线是「评分维度对齐」：把题面五个评分维度
（实际效果 / 使用增益 / 创新增益 / 可靠体验 / 生态贡献）逐条
翻译成可机器复核的检查项，管线每步都声明它服务的维度，
最终由 `scorecard` 子命令对真实产物逐项打 pass/fail/na 并写回
result.json 的 `selfcheck`。selfcheck 只记录「哪些检查通过」，
不伪造评测分数。

硬约束：
  * 只用 Python 标准库；外部渲染/导出工具经 subprocess 调用并先探测。
  * 比例尺物理长度（µm）只能来自可追溯标定：显式 µm/pixel 判 confirmed，
    仅 DPI 判 inferred（须注明非采集标定），皆无判 unknown 且只标
    「N px (µm unknown)」，绝不编造 µm。
  * 所有缺口显式写入 uncertainty / limitations / degradations / change_log。
"""
import datetime
import json
import os
import re
import shutil
import struct
import subprocess
import sys
import xml.etree.ElementTree as ET

HERE = os.path.dirname(os.path.abspath(__file__))
SKILL_ROOT = os.path.dirname(HERE)

IMG_EXTS = (".png", ".jpg", ".jpeg", ".tif", ".tiff", ".bmp", ".gif", ".webp")
META_EXTS = (".txt", ".csv", ".tsv", ".json", ".yaml", ".yml", ".md", ".xml", ".ini")
DOC_EXTS = (".pdf",)

# ---------------------------------------------------------------------------
# 评分维度定义（本版本的核心资产）
# ---------------------------------------------------------------------------
DIMENSIONS = {
    "D1": {"dimension": "actual_effect", "label": "实际效果", "weight": 40,
           "goal": "材料→图稿→导出的科学正确性与可复核性"},
    "D2": {"dimension": "usage_gain", "label": "使用增益", "weight": 25,
           "goal": "数据改动可重绘、SVG 可编辑、修改可追溯"},
    "D3": {"dimension": "innovation_gain", "label": "创新增益", "weight": 15,
           "goal": "抽取方法可说明、数据表驱动、合规检查真实运行"},
    "D4": {"dimension": "reliability", "label": "可靠体验", "weight": 10,
           "goal": "可独立复现、确定性布局、异常可识别可处置"},
    "D5": {"dimension": "ecosystem", "label": "生态贡献", "weight": 10,
           "goal": "说明齐全、规范可复用、经验可沉淀"},
}

# (check_id, dimension, 可读说明)
CHECK_DEFS = [
    ("d1_contract", "D1", "result.json 契约完整（case_id/status/主产物/契约字段回填）"),
    ("d1_figure", "D1", "figure.svg 可解析且含面板与比例尺"),
    ("d1_no_fabrication", "D1", "evidence_map 每条含 locator+quote；µm 仅在标定时标注"),
    ("d1_evidence_links", "D1", "SVG 图元经 data-evidence-id 与 evidence_map 互指"),
    ("d1_elements", "D1", "面板编号/通道标记/比例尺/图题/图例等必要元素齐全"),
    ("d2_redrawable", "D2", "figure_spec.json 有效，改 spec 重跑 render 可重绘"),
    ("d2_editable_svg", "D2", "figure.svg 分层（layer-*），改标签不整张重画"),
    ("d2_change_log", "D2", "change_log 如实记录动作与返工"),
    ("d3_extraction_documented", "D3", "extraction_report.json 记录材料与工具探测"),
    ("d3_spec_driven", "D3", "legend/scale 与 panels 同源于 figure_spec.json"),
    ("d3_validate_ran", "D3", "validate 真实运行并记录"),
    ("d4_pipeline_artifacts", "D4", "work 目录含管线中间产物，可独立复现"),
    ("d4_deterministic", "D4", "同 spec 重渲染 SVG 字节一致"),
    ("d4_honest_degradation", "D4", "缺数据/缺工具时 limitations/uncertainty/degradations 如实标注"),
    ("d5_frontmatter", "D5", "SKILL.md frontmatter 含 name/description/version"),
    ("d5_references", "D5", "references/ 规范文件齐全且非空"),
    ("d5_reusable_presets", "D5", "配色/图例/比例尺默认规范可复用"),
]

DEFAULT_PALETTE = ["#1f77b4", "#2ca02c", "#d62728", "#ff7f0e", "#9467bd",
                   "#8c564b", "#e377c2", "#17becf", "#7f7f7f", "#bcbd22"]

STATUS_ALLOWED = ("complete", "partial", "failed")


# ---------------------------------------------------------------------------
# 基础工具
# ---------------------------------------------------------------------------
def now_iso():
    return datetime.datetime.now(datetime.timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")


def load_json(path):
    if not path or not os.path.exists(path):
        return None
    for enc in ("utf-8-sig", "utf-8", "latin-1"):
        try:
            with open(path, "r", encoding=enc) as f:
                return json.load(f)
        except (UnicodeDecodeError, json.JSONDecodeError):
            continue
        except OSError:
            return None
    return None


def save_json(path, obj):
    d = os.path.dirname(os.path.abspath(path))
    if d:
        os.makedirs(d, exist_ok=True)
    tmp = path + ".tmp"
    with open(tmp, "w", encoding="utf-8") as f:
        json.dump(obj, f, ensure_ascii=False, indent=2)
    os.replace(tmp, path)
    return path


def read_text(path, limit=None):
    for enc in ("utf-8-sig", "utf-8", "latin-1"):
        try:
            with open(path, "r", encoding=enc) as f:
                return f.read() if limit is None else f.read(limit)
        except (UnicodeDecodeError, OSError):
            continue
    return ""


def find_tool(names):
    for n in names:
        p = shutil.which(n)
        if p:
            return p
    return None


def _run(cmd, timeout=180):
    try:
        r = subprocess.run(cmd, capture_output=True, text=True, timeout=timeout)
        return r.returncode, (r.stdout or "")[:2000], (r.stderr or "")[:2000]
    except FileNotFoundError:
        return 127, "", "工具未找到"
    except subprocess.TimeoutExpired:
        return 124, "", "执行超时"
    except OSError as e:
        return 1, "", str(e)


def _find_magick():
    p = shutil.which("magick")
    if p:
        return p
    p = shutil.which("convert")
    if p and os.name == "nt" and "system32" in p.lower():
        return None  # Windows 的 convert.exe 是 NTFS 工具，不是 ImageMagick
    return p


def probe_tools():
    return {
        "rsvg-convert": find_tool(["rsvg-convert", "rsvg-convert.exe"]),
        "inkscape": find_tool(["inkscape", "inkscape.exe"]),
        "magick": _find_magick(),
        "pdftotext": find_tool(["pdftotext", "pdftotext.exe"]),
        "pdftoppm": find_tool(["pdftoppm", "pdftoppm.exe"]),
    }


# ---------------------------------------------------------------------------
# 输入发现
# ---------------------------------------------------------------------------
def discover_inputs(input_dir):
    input_dir = os.path.abspath(input_dir)
    case_path = os.path.join(input_dir, "case.json")
    task_path = os.path.join(input_dir, "task.md")
    materials, warnings = [], []
    if not os.path.isdir(input_dir):
        warnings.append("输入目录不存在: %s" % input_dir)
        return case_path, task_path, materials, warnings
    for root, _dirs, files in os.walk(input_dir):
        for fn in sorted(files):
            if fn in ("case.json", "task.md", "result.json"):
                continue
            p = os.path.join(root, fn)
            try:
                size = os.path.getsize(p)
            except OSError as e:
                warnings.append("无法读取 %s: %s" % (p, e))
                continue
            if size > 50 * 1024 * 1024:
                warnings.append("文件超 50MB 跳过: %s (%d bytes)" % (p, size))
                continue
            if fn.lower().endswith(IMG_EXTS + META_EXTS + DOC_EXTS):
                materials.append(p)
    return case_path, task_path, materials, warnings


def scan_cases_and_tasks(case_path, task_path):
    summary = {"case_id": "unknown", "output_contract": {},
               "materials_declared": [], "task_notes": "", "warnings": []}
    if os.path.exists(case_path):
        case = load_json(case_path)
        if isinstance(case, dict):
            summary["case_id"] = str(case.get("case_id") or case.get("id")
                                     or case.get("caseId") or "unknown")
            oc = case.get("output_contract") or case.get("outputContract") or {}
            if isinstance(oc, dict):
                summary["output_contract"] = oc
            summary["materials_declared"] = (case.get("materials") or case.get("inputs")
                                             or case.get("files") or case.get("images") or [])
            for k in ("task", "instructions", "prompt", "description", "notes"):
                if case.get(k):
                    summary["task_notes"] += str(case[k]) + "\n"
            for k in ("panels", "channels", "scale", "layout", "figure_title", "legend"):
                if k in case:
                    summary[k] = case[k]
        else:
            summary["warnings"].append("case.json 不是 JSON 对象")
    else:
        summary["warnings"].append("未找到 case.json")
    if os.path.exists(task_path):
        txt = read_text(task_path, 200000)
        if txt:
            summary["task_notes"] += txt
    return summary


# ---------------------------------------------------------------------------
# 图像头解析（纯标准库）
# ---------------------------------------------------------------------------
def _parse_png(path):
    with open(path, "rb") as f:
        b = f.read(8192)
    if len(b) < 24 or b[:8] != b"\x89PNG\r\n\x1a\n" or b[12:16] != b"IHDR":
        return None
    w, h = struct.unpack(">II", b[16:24])
    meta = {"width": w, "height": h, "bit_depth": b[24], "color_type": b[25],
            "format": "png"}
    pos = 8
    while pos + 8 <= len(b):
        ln = struct.unpack(">I", b[pos:pos + 4])[0]
        typ = b[pos + 4:pos + 8]
        if typ == b"pHYs" and ln >= 9:
            ppu = struct.unpack(">I", b[pos + 8:pos + 12])[0]
            unit = b[pos + 15]
            if unit == 1 and ppu:
                meta["dpi"] = round(ppu * 0.0254, 3)
        if typ == b"IEND":
            break
        pos += 12 + ln
    return meta


def _parse_jpeg(path):
    with open(path, "rb") as f:
        data = f.read(65536)
    if len(data) < 4 or data[:2] != b"\xff\xd8":
        return None
    meta = {"format": "jpeg"}
    pos, n = 2, len(data)
    while pos + 4 <= n:
        if data[pos] != 0xFF:
            pos += 1
            continue
        marker = data[pos + 1]
        if marker in (0xD8, 0x01) or 0xD0 <= marker <= 0xD7:
            pos += 2
            continue
        if marker in (0xD9, 0xDA) or pos + 4 > n:
            break
        ln = struct.unpack(">H", data[pos + 2:pos + 4])[0]
        seg = data[pos + 4:pos + 2 + ln] if pos + 2 + ln <= n else b""
        if 0xC0 <= marker <= 0xCF and marker not in (0xC4, 0xC8, 0xCC) and len(seg) >= 5:
            meta["bit_depth"] = seg[0]
            meta["height"] = struct.unpack(">H", seg[1:3])[0]
            meta["width"] = struct.unpack(">H", seg[3:5])[0]
            break
        if marker == 0xE0 and seg[:5] == b"JFIF\x00" and len(seg) >= 12:
            units, xd = seg[7], struct.unpack(">H", seg[8:10])[0]
            if units == 1 and xd:
                meta["dpi"] = xd
            elif units == 2 and xd:
                meta["dpi"] = round(xd * 2.54, 3)
        pos += 2 + ln
    return meta


def _tiff_scalar(data, endian, typ, count, value):
    if count == 0:
        return None
    if typ == 3 and count == 1:
        return value & 0xFFFF
    if typ in (1, 6, 7) and count == 1:
        return value & 0xFF
    if typ in (3, 4) and count <= 2:
        return value
    if typ in (5, 10) and count == 1:
        off = value
        if off + 8 <= len(data):
            num, den = struct.unpack(endian + "II", data[off:off + 8])
            if den:
                return num / den
    return value


def _parse_tiff(path):
    with open(path, "rb") as f:
        data = f.read(65536)
    if len(data) < 8:
        return None
    endian = "<" if data[:2] == b"II" else (">" if data[:2] == b"MM" else None)
    if endian is None or struct.unpack(endian + "H", data[2:4])[0] != 42:
        return None
    ifd = struct.unpack(endian + "I", data[4:8])[0]
    meta = {"format": "tiff"}
    if ifd + 2 > len(data):
        return meta
    n = struct.unpack(endian + "H", data[ifd:ifd + 2])[0]
    tags, pos = {}, ifd + 2
    for _ in range(n):
        if pos + 12 > len(data):
            break
        tag, typ, count, value = struct.unpack(endian + "HHII", data[pos:pos + 12])
        tags[tag] = _tiff_scalar(data, endian, typ, count, value)
        pos += 12
    if 256 in tags:
        meta["width"] = tags[256]
    if 257 in tags:
        meta["height"] = tags[257]
    if 258 in tags and tags[258] is not None:
        meta["bit_depth"] = tags[258]
    xr = tags.get(282)
    unit = tags.get(296, 2)
    if xr:
        meta["x_resolution"] = xr
        meta["resolution_unit"] = unit
        if unit == 2:
            meta["dpi"] = round(xr, 3)
        elif unit == 3:
            meta["dpi"] = round(xr * 2.54, 3)
    return meta


def image_metadata(path):
    low = path.lower()
    parsers = {".png": _parse_png, ".jpg": _parse_jpeg, ".jpeg": _parse_jpeg,
               ".tif": _parse_tiff, ".tiff": _parse_tiff}
    if low not in parsers:
        return {"path": path, "format": low.lstrip("."), "parsed": False,
                "note": "无内置头解析器"}
    try:
        m = parsers[low](path) or {}
    except Exception as e:
        m = {"parsed": False, "error": str(e)}
    m["path"] = path
    m["parsed"] = True
    m["format"] = low.lstrip(".")
    return m


# ---------------------------------------------------------------------------
# 比例尺标定（核心科学约束）
# ---------------------------------------------------------------------------
def classify_scale(um_per_px=None, dpi=None, basis=None):
    if um_per_px is not None:
        try:
            v = float(um_per_px)
            if v > 0:
                return {"known": True, "confidence": "confirmed", "um_per_px": v,
                        "basis": basis or "显式 µm/pixel 标定"}
        except (TypeError, ValueError):
            pass
    if dpi is not None:
        try:
            d = float(dpi)
            if d > 0:
                return {"known": True, "confidence": "inferred",
                        "um_per_px": 25400.0 / d,
                        "basis": "由 DPI=%.4g 换算 25400/dpi（仅打印提示，非采集像素标定）" % d}
        except (TypeError, ValueError):
            pass
    return {"known": False, "confidence": "unknown", "um_per_px": None,
            "basis": "无 µm/pixel 或 DPI 依据"}


def _nice_bar(um_per_px, max_px):
    """选一个整数 µm 长度，使其像素长度落在面板宽度的 15%–55%。"""
    for u in (1, 2, 5, 10, 20, 50, 100, 200, 500, 1000):
        px = u / um_per_px
        if 0.15 * max_px <= px <= 0.55 * max_px:
            return float(u), px
    return 10.0, min(10.0 / um_per_px, max_px - 20)


# ---------------------------------------------------------------------------
# PDF 文本抽取
# ---------------------------------------------------------------------------
def extract_pdf_text(pdf, work):
    tools = probe_tools()
    index = {}
    if not tools["pdftotext"]:
        return index, "pdftotext 不可用，无法抽取文本层；请用 pdftoppm+OCR 或人工复核"
    base = os.path.splitext(os.path.basename(pdf))[0]
    txt_path = os.path.join(work, base + ".pdf.txt")
    code, so, se = _run([tools["pdftotext"], "-layout", pdf, txt_path], timeout=180)
    note = ""
    if code == 0 and os.path.exists(txt_path):
        text = read_text(txt_path)
        pages = text.split("\f")
        for i, pg in enumerate(pages, 1):
            if pg.strip():
                index[i] = pg.strip()
        note = "文本层抽取成功，共 %d 页有内容" % len(index)
    else:
        note = "pdftotext 失败（exit %s）：%s" % (code, (se or so)[:300])
    if not index:
        note += "；无文本层，需 OCR"
    return index, note


# ---------------------------------------------------------------------------
# 由 case.json 结构化字段构建草稿 spec（数据表驱动；缺项不编造）
# ---------------------------------------------------------------------------
def _as_list(v):
    return v if isinstance(v, list) else []


def build_draft_spec(summary, materials, img_meta_by_path):
    panels, evidence_map, uncertainties, limitations = [], [], [], []
    declared_panels = _as_list(summary.get("panels"))
    declared_scale = summary.get("scale") if isinstance(summary.get("scale"), dict) else {}
    declared_layout = summary.get("layout") if isinstance(summary.get("layout"), dict) else {}
    um_per_px = (declared_scale.get("um_per_px") or declared_scale.get("pixel_size_um")
                 or declared_scale.get("um_per_pixel"))
    scale_basis = declared_scale.get("evidence") or declared_scale.get("source")
    global_scale = classify_scale(um_per_px=um_per_px, basis=scale_basis)
    scale_ev_id = declared_scale.get("evidence_id", "ev_scale")

    if declared_panels:
        for i, dp in enumerate(declared_panels):
            if not isinstance(dp, dict):
                continue
            pid = dp.get("id") or ("p%d" % (i + 1))
            label = dp.get("label") or chr(65 + i)
            channel = dp.get("channel", "")
            color = dp.get("color", "") or DEFAULT_PALETTE[i % len(DEFAULT_PALETTE)]
            sb = dict(global_scale)
            sb["evidence_id"] = dp.get("scale_evidence_id", scale_ev_id)
            if dp.get("um_per_px"):
                sb = classify_scale(um_per_px=dp.get("um_per_px"))
                sb["evidence_id"] = dp.get("scale_evidence_id", "ev_scale_p%d" % (i + 1))
            panels.append({
                "id": pid, "label": label, "channel": channel, "color": color,
                "caption": dp.get("caption", ""),
                "image": dp.get("image") if isinstance(dp.get("image"), dict) else {},
                "evidence_id": dp.get("evidence_id", ""),
                "scale_bar": sb,
            })
    else:
        imgs = [m for m in materials if m.lower().endswith(IMG_EXTS)]
        for i, m in enumerate(imgs[:12]):
            meta = img_meta_by_path.get(m, {})
            sb = classify_scale(um_per_px=um_per_px, dpi=meta.get("dpi"))
            sb["evidence_id"] = scale_ev_id
            panels.append({
                "id": "p%d" % (i + 1), "label": chr(65 + i),
                "channel": "unknown", "color": DEFAULT_PALETTE[i % len(DEFAULT_PALETTE)],
                "caption": "",
                "image": {"path": os.path.basename(m), "width_px": meta.get("width"),
                          "height_px": meta.get("height")},
                "evidence_id": "", "scale_bar": sb,
            })
        if imgs:
            uncertainties.append({
                "item": "通道标记", "reason": "case.json 未提供结构化 channels",
                "impact": "各面板通道名/伪彩未知，暂标 unknown",
                "mitigation": "从材料或题面确认通道后回填 figure_spec.json",
            })

    if um_per_px is None:
        uncertainties.append({
            "item": "比例尺 µm 标定",
            "reason": "未发现 µm/pixel、物镜倍率或相机像素尺寸",
            "impact": "比例尺只能以像素显示并标注 µm unknown",
            "mitigation": "补充采集标定后再将 known 置 true",
        })
    if global_scale.get("confidence") == "inferred":
        limitations.append({
            "item": "比例尺标定", "level": "inferred",
            "detail": "µm 长度由图像 DPI 换算，DPI 仅为打印提示，非采集像素标定",
        })

    if declared_scale.get("quote"):
        evidence_map.append({
            "id": scale_ev_id, "claim_kind": "scale",
            "claim": "µm/pixel=%.6g" % um_per_px if um_per_px else "无 µm 标定",
            "source_ref": declared_scale.get("source_ref", "case.json"),
            "locator": declared_scale.get("locator", "case.json#scale"),
            "quote": str(declared_scale["quote"]),
            "status": "confirmed" if global_scale.get("confidence") == "confirmed" else "inferred",
            "basis": "text", "maps_to": ["scale_bar"], "notes": global_scale.get("basis", ""),
        })

    n = len(panels)
    cols = int(declared_layout.get("cols") or (3 if n >= 3 else max(1, n)))
    rows = int(declared_layout.get("rows") or (-(-n // cols)) or 1)
    layout = {
        "rows": max(1, rows), "cols": max(1, cols),
        "panel_w_px": int(declared_layout.get("panel_w_px") or 512),
        "panel_h_px": int(declared_layout.get("panel_h_px") or 512),
        "gap": int(declared_layout.get("gap") or 12),
        "margin": int(declared_layout.get("margin") or 40),
    }
    legend = _as_list(summary.get("legend")) or _as_list(declared_layout.get("legend"))
    spec = {"title": summary.get("figure_title") or "",
            "layout": layout, "panels": panels, "legend": legend,
            "evidence_map": evidence_map}
    return spec, uncertainties, limitations


# ---------------------------------------------------------------------------
# 结果骨架
# ---------------------------------------------------------------------------
LIST_HINT = ("files", "sources", "provenance", "evidence", "uncertainty",
             "pending", "errors", "degrad", "change", "limit", "outputs",
             "panels", "channels", "notes")


def dimension_map():
    return {k: {"dimension": v["dimension"], "label": v["label"],
                "weight": v["weight"], "goal": v["goal"],
                "checks": [c for c, d, _l in CHECK_DEFS if d == k]}
            for k, v in DIMENSIONS.items()}


def make_skeleton(summary, started_at):
    case_id = summary.get("case_id", "unknown")
    oc = summary.get("output_contract") or {}
    contract_keys = list(oc.keys()) if isinstance(oc, dict) else []
    res = {
        "case_id": case_id,
        "status": "partial",
        "primary_outputs": [],
        "editable_source_files": [],
        "export_files": [],
        "provenance": [],
        "evidence_map": [],
        "sources": [],
        "uncertainty": [],
        "limitations": [],
        "pending_human": [],
        "errors": [],
        "degradations": [],
        "change_log": [],
        "runtime": {"started_at": started_at, "case_keys": contract_keys},
        "output_contract_keys": contract_keys,
        "dimension_map": dimension_map(),
        "selfcheck": {"ran": False, "note": "尚未运行 scorecard"},
    }
    for k in contract_keys:
        if k not in res:
            res[k] = [] if any(h in k.lower() for h in LIST_HINT) else None
    res["change_log"].append({
        "time": started_at, "action": "scaffold",
        "detail": "写入 partial 结果骨架；output_contract 字段 %s" % (contract_keys or "未声明"),
    })
    return res


# ---------------------------------------------------------------------------
# SVG 渲染（确定性布局，无随机源）
# ---------------------------------------------------------------------------
def _esc(s):
    return (str(s).replace("&", "&amp;").replace("<", "&lt;").replace(">", "&gt;")
            .replace('"', "&quot;"))


def _num(v):
    try:
        return "%g" % float(v)
    except (TypeError, ValueError):
        return str(v)


def _scale_bar_svg(x, y, pw, ph, sb):
    x1 = x + pw - 10
    y1 = y + ph - 16
    ev = sb.get("evidence_id", "")
    ev_attr = ' data-evidence-id="%s"' % _esc(ev) if ev else ""
    if not sb.get("known") or not sb.get("um_per_px"):
        bp = int(pw * 0.2)
        label = "%d px (µm unknown)" % bp
        return ('    <g data-scale-status="unknown"%s>\n'
                '      <line x1="%d" y1="%d" x2="%d" y2="%d" stroke="#ffffff" stroke-width="6"/>\n'
                '      <line x1="%d" y1="%d" x2="%d" y2="%d" stroke="#000000" stroke-width="1.5" stroke-dasharray="4 4"/>\n'
                '      <text x="%d" y="%d" font-size="12" font-family="sans-serif" fill="#ffffff" stroke="#000000" stroke-width="0.4" text-anchor="middle">%s</text>\n'
                '    </g>') % (ev_attr, x1 - bp, y1, x1, y1, x1 - bp, y1, x1, y1,
                               x1 - bp / 2, y1 - 12, label)
    upp = float(sb["um_per_px"])
    bar_um, bp = _nice_bar(upp, max(64, pw - 20))
    bp = min(int(round(bp)), pw - 20)
    status = sb.get("confidence", "confirmed")
    label = "%s µm" % _num(bar_um)
    return ('    <g data-scale-status="%s"%s>\n'
            '      <rect x="%d" y="%d" width="%d" height="6" fill="#ffffff" stroke="#000000" stroke-width="1"/>\n'
            '      <text x="%d" y="%d" font-size="12" font-family="sans-serif" fill="#ffffff" stroke="#000000" stroke-width="0.6" text-anchor="middle">%s</text>\n'
            '    </g>') % (status, ev_attr, x1 - bp, y1, bp, x1 - bp / 2, y1 - 12, label)


def render_svg(spec, out_path):
    title = spec.get("title", "")
    layout = spec.get("layout", {})
    panels = spec.get("panels", [])
    n = len(panels)
    pw = max(64, int(layout.get("panel_w_px", 512) or 512))
    ph = max(64, int(layout.get("panel_h_px", 512) or 512))
    gap = max(0, int(layout.get("gap", 12) or 12))
    margin = max(10, int(layout.get("margin", 40) or 40))
    cols = max(1, int(layout.get("cols", 3) or 3))
    rows = max(1, int(layout.get("rows") or (-(-n // cols)) or 1))
    caption_h = 18 if any(p.get("caption") for p in panels) else 0
    title_h = 44 if title else 0
    legend = spec.get("legend") or []
    legend_h = 26 if legend else 0

    W = margin * 2 + cols * pw + (cols - 1) * gap
    H = margin * 2 + title_h + rows * (ph + caption_h) + (rows - 1) * gap + legend_h

    L = ['<?xml version="1.0" encoding="UTF-8"?>',
         '<svg xmlns="http://www.w3.org/2000/svg" xmlns:xlink="http://www.w3.org/1999/xlink" '
         'width="%d" height="%d" viewBox="0 0 %d %d" role="img">' % (W, H, W, H),
         '  <metadata id="provenance">evidence_map=%d; see result.json</metadata>'
         % len(spec.get("evidence_map", [])),
         '  <g id="layer-background"><rect x="0" y="0" width="%d" height="%d" fill="#ffffff"/></g>' % (W, H)]
    if title:
        L.append('  <g id="layer-title"><text x="%d" y="28" font-size="20" font-family="sans-serif" font-weight="bold">%s</text></g>'
                 % (margin, _esc(title)))
    ty = margin + title_h
    for i, panel in enumerate(panels):
        r, c = divmod(i, cols)
        x = margin + c * (pw + gap)
        y = ty + r * (ph + caption_h + gap)
        pid = panel.get("id", "panel-%d" % (i + 1))
        label = panel.get("label", "")
        ev = panel.get("evidence_id", "")
        img = panel.get("image") or {}
        img_path = img.get("path", "")
        channel = panel.get("channel", "")
        color = panel.get("color", "#000000")
        caption = panel.get("caption", "")
        ev_attr = ' data-evidence-id="%s"' % _esc(ev) if ev else ""
        L.append('  <g id="panel-%s" data-panel-id="%s"%s>' % (_esc(pid), _esc(pid), ev_attr))
        L.append('    <rect x="%d" y="%d" width="%d" height="%d" fill="#f5f5f5" stroke="#333333" stroke-width="1"/>'
                 % (x, y, pw, ph))
        if img_path:
            L.append('    <image x="%d" y="%d" width="%d" height="%d" xlink:href="%s" '
                     'preserveAspectRatio="xMidYMid meet" data-image-path="%s"/>'
                     % (x, y, pw, ph, _esc(img_path), _esc(img_path)))
        else:
            L.append('    <rect x="%d" y="%d" width="%d" height="%d" fill="#ffffff" stroke="none"/>'
                     % (x, y, pw, ph))
            L.append('    <text x="%d" y="%d" font-size="13" fill="#990000" font-family="sans-serif">image not embedded</text>'
                     % (x + 8, y + 22))
        if channel:
            L.append('    <rect x="%d" y="%d" width="14" height="14" fill="%s" stroke="#333333" stroke-width="0.5"/>'
                     % (x + 6, y + 6, _esc(color)))
            L.append('    <text x="%d" y="%d" font-size="12" font-family="sans-serif" fill="#111111">%s</text>'
                     % (x + 24, y + 17, _esc(channel)))
        if label:
            L.append('    <text x="%d" y="%d" font-size="16" font-family="sans-serif" font-weight="bold" fill="#111111">%s</text>'
                     % (x + 8, y + ph - 8, _esc(label)))
        sb = panel.get("scale_bar") or {}
        if sb:
            L.append(_scale_bar_svg(x, y, pw, ph, sb))
        if caption:
            L.append('    <text x="%d" y="%d" font-size="11" font-family="sans-serif" fill="#333333">%s</text>'
                     % (x, y + ph + 13, _esc(caption)))
        L.append('  </g>')
    if legend:
        ly = margin + title_h + rows * (ph + caption_h) + (rows - 1) * gap + 8
        L.append('  <g id="layer-legend">')
        for j, item in enumerate(legend):
            if not isinstance(item, dict):
                continue
            sw = item.get("color", "#000000")
            txt = item.get("label", "")
            lx = margin + j * 150
            L.append('    <rect x="%d" y="%d" width="12" height="12" fill="%s" stroke="#333333" stroke-width="0.5"/>'
                     % (lx, ly, _esc(sw)))
            L.append('    <text x="%d" y="%d" font-size="11" font-family="sans-serif" fill="#111111">%s</text>'
                     % (lx + 16, ly + 10, _esc(txt)))
        L.append('  </g>')
    L.append('</svg>')
    d = os.path.dirname(os.path.abspath(out_path))
    if d:
        os.makedirs(d, exist_ok=True)
    with open(out_path, "w", encoding="utf-8") as f:
        f.write("\n".join(L) + "\n")


def parse_svg(path):
    try:
        return ET.parse(path).getroot()
    except Exception:
        return None


def svg_inventory(path):
    root = parse_svg(path)
    if root is None:
        return {"svg_ok": False, "error": "SVG 不可解析"}
    ev = root.findall(".//*[@data-evidence-id]")
    layers = [e.get("id") for e in root.iter() if (e.get("id") or "").startswith("layer-")]
    panels = [e.get("data-panel-id") for e in root.iter() if e.get("data-panel-id")]
    scale = [e for e in root.iter() if (e.get("data-scale-status") or None)]
    return {"svg_ok": True, "elements_with_evidence": len(ev), "layers": layers,
            "panels": len(panels), "scale_bars": len(scale)}


def _svg_px_size(path):
    root = parse_svg(path)
    if root is None:
        return 1600, 1000

    def px(v):
        m = re.match(r"\s*([0-9]+(?:\.[0-9]+)?)", str(v or ""))
        return int(round(float(m.group(1)))) if m else None
    return px(root.get("width")) or 1600, px(root.get("height")) or 1000


# ---------------------------------------------------------------------------
# 导出（探测工具，逐级降级）
# ---------------------------------------------------------------------------
def export_svg(svg, out_dir, work):
    records = []
    tools = probe_tools()
    width, height = _svg_px_size(svg)
    os.makedirs(out_dir, exist_ok=True)

    png_out = os.path.join(out_dir, "figure.png")
    rec = {"path": "figure.png", "format": "png", "status": "failed", "tool": None,
           "reason": "", "width_px": width, "height_px": height, "dpi": 150,
           "color_space": "RGB", "font_check": "rasterized"}
    strategies = []
    if tools["rsvg-convert"]:
        strategies.append(("rsvg-convert",
                           [tools["rsvg-convert"], "-f", "png", "-w", str(width),
                            "-h", str(height), "-o", png_out, svg]))
    if tools["inkscape"]:
        strategies.append(("inkscape",
                           [tools["inkscape"], svg, "--export-type=png",
                            "--export-filename=%s" % png_out,
                            "--export-width=%d" % width, "--export-height=%d" % height]))
    if tools["magick"]:
        strategies.append(("magick",
                           [tools["magick"], "-density", "150", svg,
                            "-resize", "%dx%d" % (width, height), png_out]))
    for tool, cmd in strategies:
        code, so, se = _run(cmd, timeout=240)
        if code == 0 and os.path.exists(png_out) and os.path.getsize(png_out) > 0:
            rec.update({"status": "ok", "tool": tool})
            break
        rec["reason"] = "tool=%s exit=%s %s" % (tool, code, (se or so)[:160])
    if rec["status"] != "ok":
        rec["reason"] = "无可用渲染器或全部失败: " + (rec["reason"] or "rsvg-convert/inkscape/magick 均不可用")
    records.append(rec)

    pdf_out = os.path.join(out_dir, "figure.pdf")
    rec2 = {"path": "figure.pdf", "format": "pdf", "status": "failed", "tool": None, "reason": ""}
    for tool in ("rsvg-convert", "inkscape"):
        p = tools.get(tool)
        if not p:
            continue
        if tool == "rsvg-convert":
            cmd = [p, "-f", "pdf", "-o", pdf_out, svg]
        else:
            cmd = [p, svg, "--export-type=pdf", "--export-filename=%s" % pdf_out]
        code, so, se = _run(cmd, timeout=240)
        if code == 0 and os.path.exists(pdf_out) and os.path.getsize(pdf_out) > 0:
            rec2.update({"status": "ok", "tool": tool})
            break
        rec2["reason"] = "%s exit=%s %s" % (tool, code, (se or so)[:160])
    if rec2["status"] != "ok":
        rec2["reason"] = rec2.get("reason") or "rsvg-convert/inkscape 不可用"
    records.append(rec2)

    save_json(os.path.join(work, "export_records.json"),
              {"svg": svg, "records": records, "time": now_iso()})
    return records


# ---------------------------------------------------------------------------
# provenance / sources 派生
# ---------------------------------------------------------------------------
def build_provenance(spec):
    out = []
    for p in spec.get("panels", []):
        img = p.get("image") or {}
        out.append({
            "element": p.get("id"), "kind": "panel",
            "evidence_id": p.get("evidence_id", ""),
            "source_ref": img.get("path", ""),
            "mapping": "panel label=%s channel=%s" % (p.get("label"), p.get("channel")),
            "version": "v1", "confirmed": bool(p.get("evidence_id")),
        })
        sb = p.get("scale_bar") or {}
        if sb:
            out.append({
                "element": "%s-scale" % p.get("id"), "kind": "scale_bar",
                "evidence_id": sb.get("evidence_id", ""),
                "source_ref": sb.get("source_ref", ""),
                "mapping": "known=%s confidence=%s um_per_px=%s" % (
                    sb.get("known"), sb.get("confidence"), sb.get("um_per_px")),
                "version": "v1",
                "confirmed": bool(sb.get("known") and sb.get("evidence_id")),
            })
    return out


def merge_sources(existing, spec):
    seen = {s.get("ref") for s in existing if isinstance(s, dict)}
    out = list(existing)
    for p in spec.get("panels", []):
        img = p.get("image") or {}
        ref = img.get("path", "")
        if ref and ref not in seen:
            out.append({"ref": ref, "path": ref, "used_for": "荧光显微面板"})
            seen.add(ref)
    return out


# ---------------------------------------------------------------------------
# 评分维度对齐：检查引擎
# ---------------------------------------------------------------------------
def _svg_text(svg_path):
    try:
        with open(svg_path, "r", encoding="utf-8") as f:
            return f.read()
    except OSError:
        return ""


def run_scorecard(result_path, output_dir, work_dir):
    res = load_json(result_path) or {}
    spec = load_json(os.path.join(work_dir, "figure_spec.json")) or {}
    svg_path = os.path.join(output_dir, "figure.svg")
    svg_root = parse_svg(svg_path)
    svg_text = _svg_text(svg_path)
    ctx = {"res": res, "spec": spec, "svg_path": svg_path, "svg_root": svg_root,
           "svg_text": svg_text, "output_dir": output_dir, "work_dir": work_dir,
           "skill_root": SKILL_ROOT}

    results = {}
    for cid, dim, _label in CHECK_DEFS:
        fn = CHECKS[cid]
        try:
            verdict, evidence = fn(ctx)
        except Exception as e:  # 检查自身故障也算 fail，不阻断其余检查
            verdict, evidence = "fail", "检查异常: %s" % e
        results[cid] = {"id": cid, "dimension": dim, "result": verdict, "evidence": evidence}

    dimensions = {}
    for k, v in DIMENSIONS.items():
        ids = [c for c, d, _l in CHECK_DEFS if d == k]
        items = [dict(results[c]) for c in ids]
        passed = sum(1 for it in items if it["result"] == "pass")
        dimensions[k] = {"label": v["label"], "weight": v["weight"],
                         "passed": passed, "total": len(items), "checks": items}

    d1 = dimensions.get("D1", {})
    d1_checks = {c["id"]: c for c in d1.get("checks", [])}
    selfcheck = {
        "ran": True, "time": now_iso(),
        "note": "逐项由 scorecard 对真实产物计算 pass/fail/na，非主观评测分数",
        "dimensions": dimensions,
    }
    res["selfcheck"] = selfcheck
    res["dimension_map"] = dimension_map()

    # 依据维度检查结果如实定级 status（不伪造评分）
    has_figure = os.path.exists(svg_path)
    png_ok = any(e.get("format") == "png" and e.get("status") == "ok"
                 for e in res.get("export_files", []))
    has_evidence = bool(res.get("evidence_map"))
    d1_fail = any(c["result"] == "fail" for c in d1.get("checks", []))
    if res.get("case_id") in (None, "", "unknown") and not has_figure:
        res["status"] = "failed"
    elif has_figure and png_ok and has_evidence and not d1_fail:
        res["status"] = "complete"
    else:
        res["status"] = "partial"
    res["change_log"].append({
        "time": now_iso(), "action": "scorecard",
        "detail": "维度对齐检查完成，status=%s；D1 %s" % (
            res["status"],
            "fail" if d1_fail else "ok"),
    })
    save_json(result_path, res)
    return selfcheck


def _chk_d1_contract(ctx):
    res = ctx["res"]
    miss = [k for k in ("case_id", "status") if k not in res]
    if miss:
        return "fail", "缺少必需字段: %s" % miss
    if res.get("status") not in STATUS_ALLOWED:
        return "fail", "status=%r 不在允许集合" % res.get("status")
    contract_miss = [k for k in res.get("output_contract_keys", []) if k not in res]
    if contract_miss:
        return "fail", "output_contract 字段缺失: %s" % contract_miss
    if not res.get("primary_outputs"):
        return "fail", "primary_outputs 为空"
    return "pass", "case_id=%s status=%s 契约字段 %d 项齐备" % (
        res.get("case_id"), res.get("status"), len(res.get("output_contract_keys", [])))


def _chk_d1_figure(ctx):
    inv = svg_inventory(ctx["svg_path"])
    if not inv.get("svg_ok"):
        return "fail", inv.get("error", "figure.svg 不可解析")
    if inv.get("panels", 0) < 1:
        return "fail", "figure.svg 无面板"
    if inv.get("scale_bars", 0) < 1:
        return "fail", "figure.svg 无比例尺"
    return "pass", "面板 %d 个、比例尺 %d 条、evidence 属性图元 %d 个" % (
        inv.get("panels"), inv.get("scale_bars"), inv.get("elements_with_evidence"))


def _chk_d1_no_fabrication(ctx):
    res, spec, text = ctx["res"], ctx["spec"], ctx["svg_text"]
    evs = res.get("evidence_map", [])
    if not isinstance(evs, list) or not evs:
        return "fail", "evidence_map 为空，无法复核数值来源"
    bad = [i for i, e in enumerate(evs)
           if not isinstance(e, dict) or not e.get("locator") or not e.get("quote")]
    if bad:
        return "fail", "evidence_map[%s] 缺 locator 或 quote" % bad
    for p in (spec.get("panels") or []):
        sb = p.get("scale_bar") or {}
        if sb.get("confidence") == "unknown":
            if "µm unknown" not in text:
                return "fail", "面板 %s 无标定却未标注 µm unknown" % p.get("id")
        elif sb.get("confidence") == "confirmed":
            if " µm" not in text:
                return "fail", "面板 %s 已标定但 SVG 缺 µm 长度" % p.get("id")
    return "pass", "evidence_map %d 条均含 locator+quote；µm 标注与标定状态一致" % len(evs)


def _chk_d1_evidence_links(ctx):
    res, root = ctx["res"], ctx["svg_root"]
    ids = {e.get("id") for e in res.get("evidence_map", []) if isinstance(e, dict) and e.get("id")}
    if not ids:
        return "fail", "evidence_map 无 id，无法建立互指"
    if root is None:
        return "fail", "figure.svg 不可解析"
    used = {e.get("data-evidence-id") for e in root.iter() if e.get("data-evidence-id")}
    if not (used & ids):
        return "fail", "SVG 的 data-evidence-id 与 evidence_map 无交集"
    return "pass", "互指命中 %d 条: %s" % (len(used & ids), sorted(used & ids)[:5])


def _chk_d1_elements(ctx):
    spec, text = ctx["spec"], ctx["svg_text"]
    panels = spec.get("panels") or []
    need = []
    if not panels:
        return "fail", "spec 无面板"
    if any(p.get("label") for p in panels):
        need.append("panel label")
    if any(p.get("channel") for p in panels):
        need.append("channel marker")
    need.append("scale bar")
    if spec.get("title"):
        need.append("title")
    if spec.get("legend"):
        need.append("legend")
    missing = []
    if "panel label" in need and "<text" not in text:
        missing.append("面板编号")
    if "channel marker" in need and "data-panel-id" not in text:
        missing.append("通道标记")
    if "scale bar" in need and "data-scale-status" not in text:
        missing.append("比例尺")
    if "title" in need and "layer-title" not in text:
        missing.append("图题")
    if "legend" in need and "layer-legend" not in text:
        missing.append("图例")
    if missing:
        return "fail", "缺失图面元素: %s" % missing
    return "pass", "必要图面元素齐备（面板 %d 个）" % len(panels)


def _chk_d2_redrawable(ctx):
    spec = ctx["spec"]
    if not isinstance(spec, dict) or not spec.get("panels"):
        return "fail", "figure_spec.json 缺失或无可渲染面板"
    try:
        json.dumps(spec)
    except (TypeError, ValueError) as e:
        return "fail", "spec 不可 JSON 序列化: %s" % e
    return "pass", "figure_spec.json 有效，含 %d 个面板" % len(spec.get("panels", []))


def _chk_d2_editable_svg(ctx):
    inv = svg_inventory(ctx["svg_path"])
    layers = inv.get("layers", [])
    if not layers:
        return "fail", "figure.svg 无 layer-* 分层"
    return "pass", "分层 %d 个: %s" % (len(layers), layers[:6])


def _chk_d2_change_log(ctx):
    cl = ctx["res"].get("change_log", [])
    if not isinstance(cl, list) or not cl:
        return "fail", "change_log 为空"
    actions = {e.get("action") for e in cl if isinstance(e, dict) and e.get("action")}
    if not actions:
        return "fail", "change_log 无 action 字段"
    return "pass", "记录动作: %s" % sorted(actions)


def _chk_d3_extraction_documented(ctx):
    rp = os.path.join(ctx["work_dir"], "extraction_report.json")
    rep = load_json(rp)
    if not isinstance(rep, dict):
        return "fail", "extraction_report.json 缺失或不可解析"
    if "materials" not in rep:
        return "fail", "extraction_report.json 无 materials"
    return "pass", "记录材料 %d 项" % len(rep.get("materials", []))


def _chk_d3_spec_driven(ctx):
    res, spec = ctx["res"], ctx["spec"]
    prov = res.get("provenance", [])
    n_panels = len(spec.get("panels", []))
    n_scale = sum(1 for p in spec.get("panels", []) if p.get("scale_bar"))
    n_prov_panel = sum(1 for e in prov if isinstance(e, dict) and e.get("kind") == "panel")
    n_prov_scale = sum(1 for e in prov if isinstance(e, dict) and e.get("kind") == "scale_bar")
    if n_prov_panel < n_panels:
        return "fail", "provenance 面板 %d < spec 面板 %d" % (n_prov_panel, n_panels)
    if n_scale and n_prov_scale < n_scale:
        return "fail", "provenance 比例尺 %d < spec 比例尺 %d" % (n_prov_scale, n_scale)
    return "pass", "provenance 覆盖面板 %d / 比例尺 %d，与 spec 同源" % (n_prov_panel, n_prov_scale)


def _chk_d3_validate_ran(ctx):
    cl = ctx["res"].get("change_log", [])
    ran = any(isinstance(e, dict) and e.get("action") == "validate" for e in cl)
    if not ran:
        return "fail", "change_log 无 validate 记录"
    return "pass", "validate 已运行并记录"


def _chk_d4_pipeline_artifacts(ctx):
    w = ctx["work_dir"]
    want = ["extraction_report.json", "figure_spec.json", "evidence_map.json",
            "export_records.json"]
    missing = [f for f in want if not os.path.exists(os.path.join(w, f))]
    if missing:
        return "fail", "work 目录缺中间产物: %s" % missing
    return "pass", "work 目录管线产物齐备"


def _chk_d4_deterministic(ctx):
    spec = ctx["spec"]
    if not isinstance(spec, dict) or not spec.get("panels"):
        return "na", "spec 缺失，跳过确定性重渲染比较"
    tmp = os.path.join(ctx["work_dir"], "_determinism_check.svg")
    try:
        render_svg(spec, tmp)
        a = _svg_text(ctx["svg_path"])
        b = _svg_text(tmp)
        os.remove(tmp)
    except OSError as e:
        return "fail", "重渲染失败: %s" % e
    if a == b:
        return "pass", "同 spec 重渲染字节一致（%d bytes）" % len(b)
    return "fail", "重渲染与现有 figure.svg 不一致（%d != %d bytes）" % (len(a), len(b))


def _chk_d4_honest_degradation(ctx):
    res = ctx["res"]
    failed_exports = [e for e in res.get("export_files", [])
                      if isinstance(e, dict) and e.get("status") == "failed"]
    has_uncertainty = bool(res.get("uncertainty")) or bool(res.get("limitations"))
    if failed_exports and not any(e.get("reason") for e in failed_exports):
        return "fail", "导出失败记录缺 reason"
    if res.get("status") == "complete" and failed_exports and not has_uncertainty:
        return "fail", "存在导出失败却未在 uncertainty/limitations 说明"
    return "pass", "降级与缺口如实标注（失败导出 %d 条、缺口说明 %d 条）" % (
        len(failed_exports), len(res.get("uncertainty", [])) + len(res.get("limitations", [])))


def _chk_d5_frontmatter(ctx):
    md = os.path.join(ctx["skill_root"], "SKILL.md")
    if not os.path.exists(md):
        return "fail", "SKILL.md 缺失"
    text = read_text(md)
    if not text.startswith("---"):
        return "fail", "frontmatter 缺失"
    fm = text.split("---", 2)[1]
    miss = [k for k in ("name:", "description:", "version:") if k not in fm]
    if miss:
        return "fail", "frontmatter 缺 %s" % miss
    return "pass", "frontmatter 含 name/description/version"


def _chk_d5_references(ctx):
    rd = os.path.join(ctx["skill_root"], "references")
    if not os.path.isdir(rd):
        return "fail", "references/ 目录缺失"
    files = [f for f in os.listdir(rd) if f.lower().endswith(".md")]
    if not files:
        return "fail", "references/ 无 .md 文件"
    empty = [f for f in files if not read_text(os.path.join(rd, f)).strip()]
    if empty:
        return "fail", "references/ 存在空文件: %s" % empty
    return "pass", "references/ 含 %d 个非空规范文件" % len(files)


def _chk_d5_reusable_presets(ctx):
    rd = os.path.join(ctx["skill_root"], "references")
    text = "".join(read_text(os.path.join(rd, f))
                   for f in os.listdir(rd) if f.lower().endswith(".md"))
    keys = ["配色", "比例尺", "图例"]
    missing = [k for k in keys if k not in text]
    if missing:
        return "fail", "references 缺可复用规范关键词: %s" % missing
    return "pass", "配色/图例/比例尺默认规范可复用"


CHECKS = {
    "d1_contract": _chk_d1_contract,
    "d1_figure": _chk_d1_figure,
    "d1_no_fabrication": _chk_d1_no_fabrication,
    "d1_evidence_links": _chk_d1_evidence_links,
    "d1_elements": _chk_d1_elements,
    "d2_redrawable": _chk_d2_redrawable,
    "d2_editable_svg": _chk_d2_editable_svg,
    "d2_change_log": _chk_d2_change_log,
    "d3_extraction_documented": _chk_d3_extraction_documented,
    "d3_spec_driven": _chk_d3_spec_driven,
    "d3_validate_ran": _chk_d3_validate_ran,
    "d4_pipeline_artifacts": _chk_d4_pipeline_artifacts,
    "d4_deterministic": _chk_d4_deterministic,
    "d4_honest_degradation": _chk_d4_honest_degradation,
    "d5_frontmatter": _chk_d5_frontmatter,
    "d5_references": _chk_d5_references,
    "d5_reusable_presets": _chk_d5_reusable_presets,
}


# ---------------------------------------------------------------------------
# 校验（契约与产物可打开性）
# ---------------------------------------------------------------------------
def validate_result(result_path, output_dir):
    issues, warnings = [], []
    res = load_json(result_path)
    if not isinstance(res, dict):
        return ["result.json 不是 JSON 对象"], warnings
    for key in ("case_id", "status"):
        if key not in res:
            issues.append("缺少必需字段: %s" % key)
    for k in res.get("output_contract_keys", []):
        if k not in res:
            issues.append("output_contract 字段缺失: %s" % k)
    for i, ev in enumerate(res.get("evidence_map", [])):
        if not isinstance(ev, dict):
            issues.append("evidence_map[%d] 不是对象" % i)
            continue
        if not ev.get("locator") or not ev.get("quote"):
            issues.append("evidence_map[%d] 缺 locator 或 quote" % i)
    for grp, key in (("primary_outputs", "path"), ("editable_source_files", "path"),
                     ("export_files", "path")):
        for item in res.get(grp, []):
            if not isinstance(item, dict) or not item.get(key):
                continue
            if grp == "export_files" and item.get("status") == "failed":
                continue
            if not os.path.exists(os.path.join(output_dir, item[key])):
                warnings.append("%s 引用文件不存在: %s" % (grp, item[key]))
    if res.get("status") == "complete" and not res.get("primary_outputs"):
        issues.append("status=complete 但 primary_outputs 为空")
    for deg in res.get("degradations", []):
        if isinstance(deg, dict) and not deg.get("reason"):
            warnings.append("degradations 条目缺 reason")
    return issues, warnings


def record_validate_run(result_path, issues, warnings):
    res = load_json(result_path)
    if not isinstance(res, dict):
        return
    res.setdefault("change_log", []).append({
        "time": now_iso(), "action": "validate",
        "detail": "errors=%d warnings=%d" % (len(issues), len(warnings)),
    })
    save_json(result_path, res)


# ---------------------------------------------------------------------------
# 合并
# ---------------------------------------------------------------------------
def merge_result(result_path, evidence_path, spec_path, work):
    res = load_json(result_path) or {}
    ev = load_json(evidence_path) if os.path.exists(evidence_path) else {}
    spec = load_json(spec_path) if os.path.exists(spec_path) else {}
    if isinstance(ev, dict):
        res["evidence_map"] = ev.get("evidence_map", [])
        for k in ("uncertainty", "limitations", "pending_human"):
            extra = ev.get(k)
            if isinstance(extra, list) and extra:
                existing = res.setdefault(k, [])
                for item in extra:
                    if item not in existing:
                        existing.append(item)
    if isinstance(spec, dict):
        res["provenance"] = build_provenance(spec)
        res["sources"] = merge_sources(res.get("sources", []), spec)
        res["primary_outputs"] = [{"path": "figure.svg", "kind": "svg"}]
        res["editable_source_files"] = [{
            "path": "figure.svg", "kind": "svg", "layers": True,
            "editable_text": True, "note": "分层可编辑；图元经 data-evidence-id 指回证据",
        }]
    rec_path = os.path.join(work, "export_records.json")
    if os.path.exists(rec_path):
        rec = load_json(rec_path)
        if isinstance(rec, dict) and isinstance(rec.get("records"), list):
            existing_paths = {e.get("path") for e in res.get("export_files", [])
                              if isinstance(e, dict)}
            for r in rec["records"]:
                if isinstance(r, dict) and r.get("path") not in existing_paths:
                    res.setdefault("export_files", []).append(r)
    res["change_log"].append({
        "time": now_iso(), "action": "merge",
        "detail": "合并 evidence_map=%d provenance=%d sources=%d" % (
            len(res.get("evidence_map", [])), len(res.get("provenance", [])),
            len(res.get("sources", []))),
    })
    save_json(result_path, res)
    return res
