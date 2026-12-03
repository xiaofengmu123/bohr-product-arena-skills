#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""core_impl.py — 荧光显微组图与比例尺 Skill 的实现层。

设计原则：
  * 只用 Python 标准库；外部渲染/导出工具经 subprocess 调用，调用前先探测可用性。
  * 比例尺的物理长度（µm）只能来自可追溯的标定证据；证据缺失时退化为像素标尺，
    并在图中与 result.json 中如实标注「µm unknown」，绝不编造 µm。
  * 所有降级与不确定性显式写入 limitations / uncertainty / degradations / change_log。
"""
import base64
import datetime
import json
import os
import re
import shutil
import struct
import subprocess
import sys
import xml.etree.ElementTree as ET
import zlib

HERE = os.path.dirname(os.path.abspath(__file__))

IMG_EXTS = (".png", ".jpg", ".jpeg", ".tif", ".tiff", ".bmp", ".gif", ".webp")
META_EXTS = (".txt", ".csv", ".tsv", ".json", ".yaml", ".yml", ".md", ".xml", ".ini")
DOC_EXTS = (".pdf",)

DEGRADE_LADDER = {
    0: "full：标定与材料齐全，可出完整组图",
    1: "partial：可成图，但存在未知/推断项（如 µm 标定仅由 DPI 推断或缺失）",
    2: "degraded：图像或关键元数据缺失，用显式占位并保留可编辑结构",
    3: "minimal：仅有版式模板，无可用科学内容",
    4: "blocked：输入不可解析，无法继续",
}


# ---------------------------------------------------------------------------
# 基础工具
# ---------------------------------------------------------------------------
def now_iso():
    return datetime.datetime.now(datetime.timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")


def load_json(path):
    """容错读取 JSON：兼容 BOM / utf-8 / latin-1；失败返回 None。"""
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


def _run(cmd, timeout=120):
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
    # 避免 Windows 上把 NTFS 磁盘转换工具 convert.exe 误判为 ImageMagick
    p = shutil.which("convert")
    if p and os.name == "nt" and "system32" in p.lower():
        return None
    return p


def probe_tools():
    tools = {}
    tools["rsvg-convert"] = find_tool(["rsvg-convert", "rsvg-convert.exe"])
    tools["inkscape"] = find_tool(["inkscape", "inkscape.exe"])
    tools["magick"] = _find_magick()
    tools["pdftotext"] = find_tool(["pdftotext", "pdftotext.exe"])
    tools["pdftoppm"] = find_tool(["pdftoppm", "pdftoppm.exe"])
    return tools


# ---------------------------------------------------------------------------
# 输入发现
# ---------------------------------------------------------------------------
def discover_inputs(input_dir):
    input_dir = os.path.abspath(input_dir)
    case_path = os.path.join(input_dir, "case.json")
    task_path = os.path.join(input_dir, "task.md")
    materials = []
    warnings = []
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
            low = fn.lower()
            if low.endswith(IMG_EXTS + META_EXTS + DOC_EXTS):
                materials.append(p)
    return case_path, task_path, materials, warnings


def scan_cases_and_tasks(case_path, task_path):
    summary = {
        "case_id": "unknown",
        "output_contract": {},
        "materials_declared": [],
        "task_notes": "",
        "warnings": [],
    }
    if os.path.exists(case_path):
        case = load_json(case_path)
        if isinstance(case, dict):
            summary["case_id"] = str(case.get("case_id") or case.get("id")
                                     or case.get("caseId") or "unknown")
            oc = case.get("output_contract") or case.get("outputContract") or {}
            if isinstance(oc, dict):
                summary["output_contract"] = oc
            declared = (case.get("materials") or case.get("inputs")
                        or case.get("files") or case.get("images") or [])
            summary["materials_declared"] = declared
            for k in ("task", "instructions", "prompt", "description", "notes"):
                if case.get(k):
                    summary["task_notes"] += str(case[k]) + "\n"
            # 结构化字段（若存在）：panels / channels / scale / layout
            for k in ("panels", "channels", "scale", "layout", "figure_title"):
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
# 图像头解析（纯标准库：不依赖 Pillow / ImageMagick）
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
            ppu_x = struct.unpack(">I", b[pos + 8:pos + 12])[0]
            unit = b[pos + 15]
            if unit == 1 and ppu_x:
                meta["dpi"] = round(ppu_x * 0.0254, 3)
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
        if marker == 0xD8 or marker == 0x01 or 0xD0 <= marker <= 0xD7:
            pos += 2
            continue
        if marker in (0xD9, 0xDA):
            break
        if pos + 4 > n:
            break
        ln = struct.unpack(">H", data[pos + 2:pos + 4])[0]
        seg = data[pos + 4:pos + 2 + ln] if pos + 2 + ln <= n else b""
        if marker in range(0xC0, 0xD0) and marker not in (0xC4, 0xC8, 0xCC) \
                and len(seg) >= 5:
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


def _tiff_val(data, endian, typ, count, value):
    if count == 0:
        return None
    if typ == 3 and count == 1:  # SHORT
        return value & 0xFFFF
    if typ in (1, 6, 7) and count == 1:  # BYTE / SBYTE / UNDEFINED
        return value & 0xFF
    if typ in (3, 4) and count <= 2:  # SHORT / LONG inline
        return value
    if typ in (5, 10) and count == 1:  # RATIONAL / SRATIONAL at offset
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
    if data[:2] == b"II":
        endian = "<"
    elif data[:2] == b"MM":
        endian = ">"
    else:
        return None
    if struct.unpack(endian + "H", data[2:4])[0] != 42:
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
        tags[tag] = _tiff_val(data, endian, typ, count, value)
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
        if unit == 2:  # dots per inch
            meta["dpi"] = round(xr, 3)
        elif unit == 3:  # dots per cm
            meta["dpi"] = round(xr * 2.54, 3)
    return meta


def image_metadata(path):
    low = path.lower()
    parsers = {".png": _parse_png, ".jpg": _parse_jpeg, ".jpeg": _parse_jpeg,
               ".tif": _parse_tiff, ".tiff": _parse_tiff}
    if low not in parsers:
        return {"path": path, "format": low.lstrip("."), "parsed": False,
                "note": "无内置头解析器（可用 ImageMagick 复核）"}
    try:
        m = parsers[low](path) or {}
    except Exception as e:
        m = {"parsed": False, "error": str(e)}
    m["path"] = path
    m["parsed"] = True
    m["format"] = low.lstrip(".")
    return m


# ---------------------------------------------------------------------------
# 比例尺标定（本 Skill 的核心科学规则）
# ---------------------------------------------------------------------------
def classify_scale(um_per_px=None, dpi=None, evidence=None):
    """返回 {known, confidence, um_per_px, bar_px(10µm), basis}。

    标定置信度排序（高→低）：
      confirmed  — 显式 µm/pixel 或「物镜倍率 + 相机像素尺寸」；
      inferred   — 由图像 DPI 换算 25400/dpi（DPI 仅是打印提示，非采集标定）；
      unknown    — 无任何依据。
    """
    if um_per_px is not None:
        try:
            v = float(um_per_px)
            if v > 0:
                return {"known": True, "confidence": "confirmed",
                        "um_per_px": v, "bar_px": 10.0 / v,
                        "basis": evidence or "显式 µm/pixel 标定"}
        except (TypeError, ValueError):
            pass
    if dpi is not None:
        try:
            d = float(dpi)
            if d > 0:
                upp = 25400.0 / d
                return {"known": True, "confidence": "inferred",
                        "um_per_px": upp, "bar_px": 10.0 / upp,
                        "basis": "由图像 DPI=%.2f 换算 25400/dpi（仅打印提示，需物镜/相机像素标定复核）" % d}
        except (TypeError, ValueError):
            pass
    return {"known": False, "confidence": "unknown", "um_per_px": None,
            "bar_px": None, "basis": "无 µm/pixel 或 DPI 依据"}


# ---------------------------------------------------------------------------
# PDF 文本抽取
# ---------------------------------------------------------------------------
def extract_pdf_text(pdf, work):
    tools = probe_tools()
    index = {}
    note = ""
    if not tools["pdftotext"]:
        return index, "pdftotext 不可用，无法抽取文本层；请用 pdftoppm+OCR 或人工复核"
    base = os.path.splitext(os.path.basename(pdf))[0]
    txt_path = os.path.join(work, base + ".pdf.txt")
    code, so, se = _run([tools["pdftotext"], "-layout", pdf, txt_path], timeout=180)
    if code == 0 and os.path.exists(txt_path):
        text = read_text(txt_path)
        # 按换页符分页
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
def build_draft_spec(summary, materials, img_meta_by_path):
    panels = []
    evidence_map = []
    uncertainties = []
    limitations = []
    # 优先使用 case.json 提供的结构化 panels/channels
    declared_panels = summary.get("panels") if isinstance(summary.get("panels"), list) else []
    declared_scale = summary.get("scale") if isinstance(summary.get("scale"), dict) else {}
    declared_layout = summary.get("layout") if isinstance(summary.get("layout"), dict) else {}
    um_per_px = declared_scale.get("um_per_px") or declared_scale.get("pixel_size_um") \
        or declared_scale.get("um_per_pixel")
    scale_evidence = declared_scale.get("evidence") or declared_scale.get("source")
    scale = classify_scale(um_per_px=um_per_px, evidence=scale_evidence)

    if declared_panels:
        for i, dp in enumerate(declared_panels):
            if not isinstance(dp, dict):
                continue
            pid = dp.get("id") or ("p%d" % (i + 1))
            label = dp.get("label") or chr(65 + i)
            panel = {
                "id": pid, "label": label,
                "channel": dp.get("channel", ""),
                "color": dp.get("color", "#000000"),
                "caption": dp.get("caption", ""),
                "image": dp.get("image") or {},
                "evidence_id": dp.get("evidence_id", "ev_panel_%d" % (i + 1)),
                "scale_bar": dict(scale),
            }
            # 若面板自带 µm/pixel，覆盖全局
            if dp.get("um_per_px"):
                panel["scale_bar"] = classify_scale(um_per_px=dp.get("um_per_px"))
            panels.append(panel)
    else:
        # 无结构化面板：由图像文件推导，通道一律未知
        imgs = [m for m in materials if m.lower().endswith(IMG_EXTS)]
        for i, m in enumerate(imgs[:12]):
            meta = img_meta_by_path.get(m, {})
            dpi = meta.get("dpi")
            panel_scale = classify_scale(um_per_px=um_per_px, dpi=dpi)
            panels.append({
                "id": "p%d" % (i + 1), "label": chr(65 + i),
                "channel": "unknown", "color": "#999999",
                "caption": "", "image": {"path": os.path.basename(m),
                                          "width_px": meta.get("width"),
                                          "height_px": meta.get("height")},
                "evidence_id": "", "scale_bar": panel_scale,
            })
        if imgs:
            uncertainties.append({
                "item": "通道标记", "reason": "case.json 未提供结构化 channels",
                "impact": "各面板通道名/伪彩未知，暂标 unknown",
                "mitigation": "从材料或题面确认通道后回填 figure_spec.json",
            })

    if not um_per_px:
        uncertainties.append({
            "item": "比例尺 µm 标定", "reason": "未发现 µm/pixel、物镜倍率或相机像素尺寸",
            "impact": "比例尺只能以像素显示并标注 µm unknown",
            "mitigation": "补充采集标定后再将 known 置 true",
        })
    if scale.get("confidence") == "inferred":
        limitations.append({
            "item": "比例尺标定", "level": "inferred",
            "detail": "µm 长度由图像 DPI 换算，DPI 仅为打印提示，非采集像素标定",
        })

    # 证据条目：仅当材料中有逐字来源时才写 quote，否则写 not_reported
    src = declared_scale.get("source_ref") or "case.json"
    if declared_scale.get("quote"):
        evidence_map.append({
            "id": "ev_scale", "claim_kind": "scale",
            "claim": "µm/pixel=%.6g" % um_per_px if um_per_px else "无 µm 标定",
            "source_ref": src, "locator": declared_scale.get("locator", "case.json"),
            "quote": str(declared_scale["quote"]),
            "status": "confirmed" if scale.get("confidence") == "confirmed" else "inferred",
            "basis": "text", "maps_to": ["scale_bar"], "notes": scale.get("basis", ""),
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
    spec = {
        "title": summary.get("figure_title") or "",
        "layout": layout,
        "panels": panels,
        "legend": declared_layout.get("legend") or summary.get("legend") or [],
        "evidence_map": evidence_map,
    }
    return spec, uncertainties, limitations


# ---------------------------------------------------------------------------
# 结果骨架
# ---------------------------------------------------------------------------
LIST_HINT = ("files", "sources", "provenance", "evidence", "uncertainty",
             "pending", "errors", "degrad", "change", "limit", "outputs",
             "panels", "channels", "notes")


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
        "degradation_level": 0,
        "degradation_note": DEGRADE_LADDER[0],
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
# SVG 渲染
# ---------------------------------------------------------------------------
def _esc(s):
    return (str(s).replace("&", "&amp;").replace("<", "&lt;").replace(">", "&gt;")
            .replace('"', "&quot;"))


def _fmt_num(v):
    try:
        return "%g" % float(v)
    except (TypeError, ValueError):
        return str(v)


def _scale_bar_svg(x, y, pw, ph, sb):
    x0 = x + pw - 10
    if not sb.get("known"):
        bp = sb.get("bar_px")
        if bp:
            try:
                bp = min(int(round(float(bp))), pw - 20)
            except (TypeError, ValueError):
                bp = None
        if not bp or bp <= 0:
            bp = int(pw * 0.2)
        label = "%.0f px (µm unknown)" % float(bp)
        return ('    <g data-scale-status="unknown">\n'
                '      <line x1="%d" y1="%d" x2="%d" y2="%d" stroke="#ffffff" stroke-width="6"/>\n'
                '      <line x1="%d" y1="%d" x2="%d" y2="%d" stroke="#000000" stroke-width="1.5" stroke-dasharray="4 4"/>\n'
                '      <text x="%d" y="%d" font-size="12" font-family="sans-serif" fill="#ffffff" stroke="#000000" stroke-width="0.4" text-anchor="middle">%s</text>\n'
                '    </g>') % (x0 - bp, y + ph - 16, x0, y + ph - 16,
                               x0 - bp, y + ph - 16, x0, y + ph - 16,
                               x0 - bp / 2, y + ph - 28, label)
    try:
        bp = min(int(round(float(sb.get("bar_px", 0)))), pw - 20)
    except (TypeError, ValueError):
        bp = 0
    if bp <= 0:
        return '    <!-- scale bar omitted: non-positive pixel length -->'
    um = sb.get("bar_um") or sb.get("um")
    if um is None and sb.get("um_per_px"):
        um = 10.0
    label = ("%s µm" % _fmt_num(um)) if um is not None else ("%.0f px" % float(bp))
    ev = sb.get("evidence_id", "")
    attrs = ' data-evidence-id="%s"' % _esc(ev) if ev else ""
    return ('    <g data-scale-status="calibrated"%s>\n'
            '      <rect x="%d" y="%d" width="%d" height="6" fill="#ffffff" stroke="#000000" stroke-width="1"/>\n'
            '      <text x="%d" y="%d" font-size="12" font-family="sans-serif" fill="#ffffff" stroke="#000000" stroke-width="0.6" text-anchor="middle">%s</text>\n'
            '    </g>') % (attrs, x0 - bp, y + ph - 18, bp,
                           x0 - bp / 2, y + ph - 30, label)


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
    title_h = 40 if title else 0
    W = margin * 2 + cols * pw + (cols - 1) * gap
    H = margin * 2 + title_h + rows * ph + (rows - 1) * gap + 28

    L = []
    L.append('<?xml version="1.0" encoding="UTF-8"?>')
    L.append('<svg xmlns="http://www.w3.org/2000/svg" xmlns:xlink="http://www.w3.org/1999/xlink" '
             'width="%d" height="%d" viewBox="0 0 %d %d" role="img">' % (W, H, W, H))
    L.append('  <metadata id="provenance">evidence_map=%d; see result.json</metadata>'
             % len(spec.get("evidence_map", [])))
    L.append('  <g id="layer-background"><rect x="0" y="0" width="%d" height="%d" fill="#ffffff"/></g>' % (W, H))
    if title:
        L.append('  <g id="layer-title"><text x="%d" y="26" font-size="20" font-family="sans-serif" font-weight="bold">%s</text></g>'
                 % (margin, _esc(title)))
    ty = margin + title_h
    for i, panel in enumerate(panels):
        r, c = divmod(i, cols)
        x = margin + c * (pw + gap)
        y = ty + r * (ph + gap)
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
                     % (x, y + ph + 14, _esc(caption)))
        L.append('  </g>')
    legend = spec.get("legend") or []
    if legend:
        ly = H - margin - 12
        L.append('  <g id="layer-legend">')
        for j, item in enumerate(legend):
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


def svg_inventory(path):
    try:
        tree = ET.parse(path)
        root = tree.getroot()
        ev = root.findall(".//*[@data-evidence-id]")
        layers = [e.get("id") for e in root.iter()
                  if (e.get("id") or "").startswith("layer-")]
        panels = [e.get("data-panel-id") for e in root.iter() if e.get("data-panel-id")]
        return {"svg_ok": True, "elements_with_evidence": len(ev),
                "layers": layers, "panels": len(panels)}
    except Exception as e:
        return {"svg_ok": False, "error": str(e)}


def _svg_px_size(path):
    try:
        root = ET.parse(path).getroot()
        w = root.get("width")
        h = root.get("height")

        def px(v):
            m = re.match(r"\s*([0-9]+(?:\.[0-9]+)?)", str(v or ""))
            return int(round(float(m.group(1)))) if m else None
        return px(w) or 1600, px(h) or 1000
    except Exception:
        return 1600, 1000


# ---------------------------------------------------------------------------
# 导出（探测工具，逐级降级）
# ---------------------------------------------------------------------------
def export_svg(svg, out_dir, work):
    records = []
    tools = probe_tools()
    width, height = _svg_px_size(svg)
    os.makedirs(out_dir, exist_ok=True)

    # --- PNG ---
    png_out = os.path.join(out_dir, "figure.png")
    rec = {"path": "figure.png", "format": "png", "status": "failed",
           "tool": None, "reason": "", "width_px": width, "height_px": height,
           "dpi": 150, "color_space": "RGB", "font_check": "rasterized"}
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

    # --- PDF ---
    pdf_out = os.path.join(out_dir, "figure.pdf")
    rec2 = {"path": "figure.pdf", "format": "pdf", "status": "failed",
            "tool": None, "reason": ""}
    if tools["rsvg-convert"]:
        code, so, se = _run([tools["rsvg-convert"], "-f", "pdf", "-o", pdf_out, svg], timeout=240)
        if code == 0 and os.path.exists(pdf_out) and os.path.getsize(pdf_out) > 0:
            rec2.update({"status": "ok", "tool": "rsvg-convert"})
        else:
            rec2["reason"] = "rsvg-convert exit=%s %s" % (code, (se or so)[:160])
    if rec2["status"] != "ok" and tools["inkscape"]:
        code, so, se = _run([tools["inkscape"], svg, "--export-type=pdf",
                             "--export-filename=%s" % pdf_out], timeout=240)
        if code == 0 and os.path.exists(pdf_out) and os.path.getsize(pdf_out) > 0:
            rec2.update({"status": "ok", "tool": "inkscape"})
        else:
            rec2["reason"] = "inkscape exit=%s %s" % (code, (se or so)[:160])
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
                "version": "v1", "confirmed": bool(sb.get("known") and sb.get("evidence_id")),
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
# 校验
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
            # 已显式标记 failed 的导出记录：文件不存在是预期降级，不算 warning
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
    # 回填导出记录（含失败记录与 reason，降级如实标注）
    export_records_path = os.path.join(work, "export_records.json")
    if os.path.exists(export_records_path):
        rec = load_json(export_records_path)
        if isinstance(rec, dict) and isinstance(rec.get("records"), list):
            existing_paths = {e.get("path") for e in res.get("export_files", [])
                              if isinstance(e, dict)}
            for r in rec["records"]:
                if isinstance(r, dict) and r.get("path") not in existing_paths:
                    res.setdefault("export_files", []).append(r)
    # 状态与降级等级
    exports = res.get("export_files", [])
    ok_png = any(e.get("format") == "png" and e.get("status") == "ok" for e in exports)
    ev_items = res.get("evidence_map", [])
    has_unknown_scale = any(
        isinstance(p.get("scale_bar"), dict) and not p.get("scale_bar", {}).get("known")
        for p in (spec or {}).get("panels", []))
    if ok_png and ev_items and not has_unknown_scale:
        res["status"] = "complete"
        res["degradation_level"] = 0
    elif ok_png:
        res["status"] = "partial"
        res["degradation_level"] = 1 if has_unknown_scale else 2
    else:
        res["status"] = "partial"
        res["degradation_level"] = 2
    res["degradation_note"] = DEGRADE_LADDER.get(res["degradation_level"], "")
    res["change_log"].append({
        "time": now_iso(), "action": "merge",
        "detail": "合并 evidence_map=%d provenance=%d，status=%s"
                  % (len(ev_items), len(res.get("provenance", [])), res["status"]),
    })
    save_json(result_path, res)
    return res
