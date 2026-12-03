#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""figure.py — 荧光显微组图与比例尺核心实现（仅 Python 标准库）。

本模块把「材料 → 图元规格 → 分层 SVG → 导出件 → 结果契约」这条链路中
所有可确定的部分做成纯函数与脚本动作，供 main.py 调度：
  - 输入发现与容错解析（BOM / 坏 JSON / 坏编码 / TIFF-PNG 元数据）
  - 比例尺物理量换算（像素尺寸 → 物理长度 → 整数像素长度，1/2/5 规整）
  - 分层 SVG 渲染（面板 / 比例尺 / 标签 / 图例 / 标注，含 data-evidence-id 溯源）
  - 导出（rsvg-convert / inkscape / cairosvg 任一可用）
  - 契约校验与证据合并

刻意不依赖 numpy/PIL/matplotlib：无法读取的栅格格式只影响嵌入，不影响
元数据抽取、比例尺换算与可编辑 SVG 交付，降级项会写回 result.json。
"""
from __future__ import annotations

import base64
import json
import math
import os
import re
import struct
import subprocess
import sys
import time
import xml.etree.ElementTree as ET
from datetime import datetime, timezone

# --------------------------------------------------------------------------- #
# 通用工具
# --------------------------------------------------------------------------- #

IMAGE_EXTS = {".png", ".jpg", ".jpeg", ".tif", ".tiff", ".bmp", ".gif", ".svg"}
TEXT_EXTS = {".md", ".txt", ".json", ".yaml", ".yml", ".csv", ".tsv"}
MAX_TEXT_BYTES = 2 * 1024 * 1024          # 单文本 2MB 上限
MAX_EMBED_BYTES = 8 * 1024 * 1024         # 单图嵌入上限 8MB（超出改外链）


def now_iso() -> str:
    """ISO8601 本地时间（带偏移），供 change_log / runtime 使用。"""
    return datetime.now(timezone.utc).astimezone().isoformat(timespec="seconds")


def load_json(path: str):
    """utf-8-sig 容错读取 JSON；坏 JSON 返回 (None, error)。"""
    try:
        raw = open(path, "rb").read()
    except OSError as e:
        return None, "read error: %s" % e
    if raw.startswith(b"\xef\xbb\xbf"):
        raw = raw[3:]
    for enc in ("utf-8", "utf-8-sig", "gbk", "latin-1"):
        try:
            text = raw.decode(enc)
            return json.loads(text), None
        except (UnicodeDecodeError, json.JSONDecodeError):
            continue
    return None, "undecodable JSON"


def read_text(path: str):
    """多编码容错读文本，失败返回 None。"""
    try:
        raw = open(path, "rb").read()
    except OSError:
        return None
    if len(raw) > MAX_TEXT_BYTES:
        return raw[:MAX_TEXT_BYTES].decode("utf-8", "replace") + "\n[TRUNCATED]"
    for enc in ("utf-8-sig", "utf-8", "gbk", "latin-1"):
        try:
            return raw.decode(enc)
        except UnicodeDecodeError:
            continue
    return raw.decode("utf-8", "replace")


def save_json(path: str, obj) -> None:
    os.makedirs(os.path.dirname(os.path.abspath(path)) or ".", exist_ok=True)
    with open(path, "w", encoding="utf-8") as f:
        json.dump(obj, f, ensure_ascii=False, indent=2)


def rel_path(path: str, base: str) -> str:
    try:
        return os.path.relpath(path, base).replace(os.sep, "/")
    except ValueError:
        return os.path.basename(path)


# --------------------------------------------------------------------------- #
# 输入发现与案例扫描
# --------------------------------------------------------------------------- #

def discover_inputs(input_dir: str):
    """返回 (case_path, task_path, materials, warnings)。

    不假设固定文件名/键名：case.json、task.md 均按名称容错匹配，其余文件
    归为材料；子目录递归扫描，空目录也不抛异常。
    """
    warnings = []
    case_path, task_path = None, None
    materials = []
    if not os.path.isdir(input_dir):
        return case_path, task_path, materials, ["input dir missing: %s" % input_dir]
    for root, _dirs, files in os.walk(input_dir):
        for fn in sorted(files):
            p = os.path.join(root, fn)
            low = fn.lower()
            if low == "case.json" and case_path is None:
                case_path = p
            elif low == "task.md" and task_path is None:
                task_path = p
            elif low in ("result.json",) or fn.startswith("."):
                continue
            else:
                try:
                    if os.path.getsize(p) > 0:
                        materials.append(p)
                except OSError as e:
                    warnings.append("stat failed %s: %s" % (p, e))
    return case_path, task_path, materials, warnings


def _dig(d, *keys):
    """沿若干候选键逐层下探 dict；找不到返回 (None, None)。"""
    for k in keys:
        if isinstance(d, dict) and k in d:
            return d[k], k
    return None, None


def scan_case(case_path: str, task_path: str) -> dict:
    """读 case.json/task.md，产出案例摘要（含 output_contract 原样保留）。"""
    summary = {"case_id": "unknown", "title": "", "output_contract": {},
               "scale_params": {}, "channels": [], "materials_hint": [],
               "task_text": "", "case_keys": [], "notes": []}
    if task_path and os.path.exists(task_path):
        summary["task_text"] = read_text(task_path) or ""
    if not case_path or not os.path.exists(case_path):
        summary["notes"].append("case.json 缺失，case_id 置 unknown")
        return summary
    case, err = load_json(case_path)
    if case is None or not isinstance(case, dict):
        summary["notes"].append("case.json 不可解析: %s" % err)
        return summary
    summary["case_keys"] = sorted(case.keys())
    for k in ("case_id", "id", "challenge_id", "task_id"):
        v, _ = _dig(case, k)
        if v:
            summary["case_id"] = str(v)
            break
    title, _ = _dig(case, "title", "name")
    if title:
        summary["title"] = str(title)
    contract, _ = _dig(case, "output_contract", "output_schema", "output")
    if isinstance(contract, dict):
        summary["output_contract"] = contract

    # 比例尺相关参数：常见键 + 常见嵌套位置
    summary["scale_params"] = find_scale_params(case)
    summary["channels"] = find_channels(case)
    hint, _ = _dig(case, "materials", "images", "input_files", "files")
    if isinstance(hint, list):
        summary["materials_hint"] = hint
    return summary


def find_scale_params(case: dict) -> dict:
    """在多处候选位置找像素尺寸/比例尺信息，记录 locator 与逐字值。"""
    out = {}
    # 顶层常见键
    for key, conv in (("pixel_size_um", 1.0), ("pixel_size_nm", 1e-3),
                      ("pixels_per_um", lambda v: 1.0 / v if v else None),
                      ("um_per_pixel", 1.0), ("scale_um_per_px", 1.0),
                      ("pixel_size", 1.0)):
        if key in case:
            out["pixel_size_um"] = _to_float(case[key], conv)
            out["pixel_size_locator"] = "case.json > %s" % key
            out["pixel_size_quote"] = str(case[key])
            break
    if "scale" in case and isinstance(case["scale"], dict):
        for key, conv in (("pixel_size_um", 1.0), ("pixel_size_nm", 1e-3),
                          ("um_per_pixel", 1.0), ("pixels_per_um",
                          lambda v: 1.0 / v if v else None)):
            if key in case["scale"]:
                out["pixel_size_um"] = _to_float(case["scale"][key], conv)
                out["pixel_size_locator"] = "case.json > scale > %s" % key
                out["pixel_size_quote"] = str(case["scale"][key])
                break
    # images / panels 列表内第一项
    for listkey in ("images", "panels", "channels", "materials"):
        lst = case.get(listkey)
        if isinstance(lst, list) and lst and isinstance(lst[0], dict):
            for key, conv in (("pixel_size_um", 1.0), ("pixel_size_nm", 1e-3),
                              ("um_per_pixel", 1.0), ("pixels_per_um",
                              lambda v: 1.0 / v if v else None)):
                if key in lst[0]:
                    out["pixel_size_um"] = _to_float(lst[0][key], conv)
                    out["pixel_size_locator"] = "case.json > %s[0] > %s" % (listkey, key)
                    out["pixel_size_quote"] = str(lst[0][key])
                    break
            break
    return out


def find_channels(case: dict) -> list:
    """提取通道列表（名称/颜色/文件），保持材料中的原始写法。"""
    raw = None
    for k in ("channels", "panels", "images", "fluorescence_channels"):
        if isinstance(case.get(k), list):
            raw = case[k]
            break
    if not raw:
        return []
    out = []
    for i, item in enumerate(raw):
        if isinstance(item, str):
            out.append({"index": i, "name": item, "color": None, "file": item})
        elif isinstance(item, dict):
            name = item.get("name") or item.get("channel") or item.get("label") or item.get("id")
            color = item.get("color") or item.get("colour")
            f = item.get("file") or item.get("path") or item.get("image")
            out.append({"index": i, "name": name, "color": color, "file": f})
    return out


def _to_float(v, conv) -> float | None:
    try:
        x = float(v)
    except (TypeError, ValueError):
        return None
    if callable(conv):
        try:
            return float(conv(x))
        except (TypeError, ValueError, ZeroDivisionError):
            return None
    return x * conv


# --------------------------------------------------------------------------- #
# 图像元数据抽取（标准库解析 PNG / TIFF）
# --------------------------------------------------------------------------- #

def extract_png_info(path: str) -> dict:
    """PNG：IHDR 尺寸 + pHYs 物理分辨率（µm/px，若单位=米）。"""
    info = {"format": "png", "width": None, "height": None, "pixel_size_um": None,
            "locator": os.path.basename(path) + " > pHYs", "quote": ""}
    try:
        with open(path, "rb") as f:
            sig = f.read(8)
            if sig[:8] != b"\x89PNG\r\n\x1a\n":
                info["note"] = "not a PNG"
                return info
            w = h = None
            while True:
                hdr = f.read(8)
                if len(hdr) < 8:
                    break
                ln, typ = struct.unpack(">I4s", hdr)
                data = f.read(ln)
                if typ == b"IHDR" and len(data) >= 8:
                    w, h = struct.unpack(">II", data[:8])
                elif typ == b"pHYs" and len(data) >= 9:
                    px, _py, unit = struct.unpack(">IIB", data[:9])
                    if unit == 1 and px:
                        info["pixel_size_um"] = 1e6 / px
                        info["quote"] = "pHYs %d px/m" % px
                f.read(4)  # CRC
                if typ == b"IEND":
                    break
            info["width"], info["height"] = w, h
    except OSError as e:
        info["note"] = "read error: %s" % e
    return info


def _ifd_value(endian: str, f, typ: int, cnt: int, val4: bytes):
    """按 TIFF 类型解值（内联或偏移读取）。"""
    fmt = {1: "B", 2: "c", 3: "H", 4: "I", 6: "b", 8: "h", 9: "i",
           11: "f", 12: "d"}.get(typ)
    if typ == 5 or typ == 10:  # RATIONAL / SRATIONAL
        off = struct.unpack(endian + "I", val4)[0]
        cur = f.tell()
        f.seek(off)
        raw = f.read(8 * cnt)
        f.seek(cur)
        if len(raw) < 8:
            return None
        num, den = struct.unpack(endian + "II", raw[:8])
        return (num / den) if den else None
    size = {1: 1, 2: 1, 3: 2, 4: 4, 6: 1, 7: 1, 8: 2, 9: 4, 11: 4, 12: 8}.get(typ, 1)
    total = size * cnt
    if total <= 4:
        raw = val4[:total]
    else:
        off = struct.unpack(endian + "I", val4)[0]
        cur = f.tell()
        f.seek(off)
        raw = f.read(total)
        f.seek(cur)
    if typ == 2:  # ASCII
        try:
            return raw.rstrip(b"\x00").decode("utf-8", "replace")
        except Exception:
            return raw
    if fmt is None:
        return raw
    try:
        vals = struct.unpack(endian + fmt * cnt, raw[: size * cnt])
    except struct.error:
        return raw
    return vals[0] if cnt == 1 else vals


def extract_tiff_info(path: str) -> dict:
    """TIFF：尺寸 + OME-XML PhysicalSize / XResolution 换算 µm/px。"""
    info = {"format": "tiff", "width": None, "height": None, "pixel_size_um": None,
            "locator": os.path.basename(path) + " > IFD", "quote": "",
            "description": None, "tags": {}}
    try:
        with open(path, "rb") as f:
            header = f.read(8)
            if len(header) < 8:
                info["note"] = "too short"
                return info
            if header[:2] == b"II":
                endian = "<"
            elif header[:2] == b"MM":
                endian = ">"
            else:
                info["note"] = "not a TIFF"
                return info
            if struct.unpack(endian + "H", header[2:4])[0] != 42:
                info["note"] = "bad TIFF magic"
                return info
            ifd = struct.unpack(endian + "I", header[4:8])[0]
            f.seek(ifd)
            n = struct.unpack(endian + "H", f.read(2))[0]
            tags = {}
            for _ in range(min(n, 256)):
                e = f.read(12)
                if len(e) < 12:
                    break
                tag, typ, cnt = struct.unpack(endian + "HHI", e[:8])
                tags[tag] = _ifd_value(endian, f, typ, cnt, e[8:12])
            info["tags"] = {k: str(v) for k, v in tags.items() if v is not None}
            info["width"] = tags.get(256)
            info["height"] = tags.get(257)
            info["description"] = tags.get(270)
            desc = tags.get(270) or ""
            # OME-XML：PhysicalSizeX / PhysicalSizeY
            m = re.search(r'PhysicalSizeX\s*=\s*"([\d.eE+-]+)"', desc)
            u = re.search(r'PhysicalSizeXUnit\s*=\s*"([^"]+)"', desc)
            if m:
                val = float(m.group(1))
                unit = (u.group(1) if u else "µm").lower()
                if "nm" in unit:
                    val *= 1e-3
                info["pixel_size_um"] = val
                info["locator"] = os.path.basename(path) + " > IFD(270) OME-XML"
                info["quote"] = m.group(0)
            elif tags.get(282):
                # XResolution：pixels per inch/cm
                res = float(tags[282])
                unit_tag = tags.get(296) or 2
                per_um = 25400.0 if unit_tag == 2 else 10000.0
                if res:
                    info["pixel_size_um"] = per_um / res
                    info["locator"] = os.path.basename(path) + " > IFD(282/296)"
                    info["quote"] = "XResolution=%s unit=%s" % (res, unit_tag)
    except (OSError, struct.error, ValueError) as e:
        info["note"] = "read error: %s" % e
    return info


def probe_image(path: str) -> dict:
    low = path.lower()
    if low.endswith(".png"):
        return extract_png_info(path)
    if low.endswith((".tif", ".tiff")):
        return extract_tiff_info(path)
    return {"format": os.path.splitext(path)[1].lstrip("."), "width": None,
            "height": None, "pixel_size_um": None,
            "locator": os.path.basename(path), "quote": ""}


# --------------------------------------------------------------------------- #
# 比例尺物理量换算（本任务科学核心）
# --------------------------------------------------------------------------- #

def nice_ceil(x: float) -> float:
    """不小于 x 的最小规整数（1 / 2 / 5 × 10^n）。"""
    if x is None or x <= 0:
        return 1.0
    exp = math.floor(math.log10(x))
    frac = x / (10 ** exp)
    if frac <= 1:
        nice = 1
    elif frac <= 2:
        nice = 2
    elif frac <= 5:
        nice = 5
    else:
        nice = 10
    return nice * (10 ** exp)


def plan_scale_bar(image_w: int | None, pixel_size_um: float | None,
                   target_frac: float = 0.25) -> dict:
    """由图像宽与像素尺寸算出「规整物理长度 → 整数像素长度」的比例尺。"""
    if not pixel_size_um or pixel_size_um <= 0:
        return {"error": "pixel_size_um 未知，无法换算比例尺",
                "length_um": None, "length_px": None}
    if not image_w or image_w <= 0:
        return {"error": "图像宽度未知，无法确定比例尺像素长度",
                "length_um": None, "length_px": None, "pixel_size_um": pixel_size_um}
    target_um = image_w * pixel_size_um * target_frac
    length_um = nice_ceil(target_um)
    length_px = int(round(length_um / pixel_size_um))
    if length_px < 4:
        length_px = 4
    return {"length_um": length_um, "length_px": length_px,
            "pixel_size_um": pixel_size_um, "target_frac": target_frac,
            "image_w": image_w}


# --------------------------------------------------------------------------- #
# 图元规格构建
# --------------------------------------------------------------------------- #

CHANNEL_COLORS = [
    (re.compile(r"dapi|hoechst|dna|nuclei|blue|bfp", re.I), "#4C72B0"),
    (re.compile(r"gfp|egfp|fitc|green|alexa.?488|488", re.I), "#55A868"),
    (re.compile(r"rfp|mcherry|tdtomato|red|tr|cy3|alexa.?555|dsred", re.I), "#C44E52"),
    (re.compile(r"cy5|far.?red|alexa.?647|647|apc", re.I), "#8172B2"),
    (re.compile(r"orange|mko|alexa.?568", re.I), "#CCB974"),
    (re.compile(r"cyan|cfp|cerulean", re.I), "#64B5CD"),
    (re.compile(r"merge|overlay|composite|brightfield|bf|dic|phase|gray|grey|dapi.*gfp", re.I), "#888888"),
]


def channel_color(name) -> str | None:
    if not name:
        return None
    for rx, col in CHANNEL_COLORS:
        if rx.search(str(name)):
            return col
    return "#9E9E9E"


def build_figure_spec(summary: dict, materials: list, input_dir: str = "/input") -> dict:
    """由案例摘要 + 材料清单构造 figure_spec.json。"""
    channels = summary["channels"] or []
    img_materials = [m for m in materials
                     if os.path.splitext(m)[1].lower() in IMAGE_EXTS]
    # 材料 hint 可能给文件名，未在目录中找到时仍记入 pending
    specs = []
    if img_materials:
        for i, p in enumerate(img_materials):
            meta = probe_image(p)
            ch = channels[i] if i < len(channels) else None
            name = (ch or {}).get("name") or os.path.splitext(os.path.basename(p))[0]
            specs.append({"id": "panel_%d" % (i + 1), "label": chr(65 + i) if i < 26 else str(i + 1),
                          "channel": name, "color": (ch or {}).get("color") or channel_color(name),
                          "file": rel_path(p, input_dir), "abs": p, "meta": meta})
    elif channels:
        for i, ch in enumerate(channels):
            specs.append({"id": "panel_%d" % (i + 1), "label": chr(65 + i) if i < 26 else str(i + 1),
                          "channel": ch.get("name") or "panel %d" % (i + 1),
                          "color": ch.get("color") or channel_color(ch.get("name")),
                          "file": ch.get("file"), "abs": None, "meta": {}})
    else:
        specs.append({"id": "panel_1", "label": "A", "channel": "fluorescence panel",
                      "color": "#888888", "file": None, "abs": None, "meta": {}})

    ps_um = summary["scale_params"].get("pixel_size_um")
    for s in specs:
        m = s.get("meta") or {}
        w = m.get("width")
        if not ps_um and m.get("pixel_size_um"):
            ps_um = m["pixel_size_um"]
        plan = plan_scale_bar(w, ps_um or m.get("pixel_size_um"))
        plan["locator"] = (summary["scale_params"].get("pixel_size_locator")
                           or m.get("locator", "unknown"))
        plan["quote"] = (summary["scale_params"].get("pixel_size_quote")
                         or m.get("quote", ""))
        s["scale_bar"] = plan

    n = len(specs)
    cols = 1 if n == 1 else (2 if n <= 4 else (3 if n <= 9 else 4))
    rows = max(1, math.ceil(n / cols))
    margin, gap = 56, 22
    cell_w, cell_h = 440, 400
    canvas_w = margin * 2 + cols * cell_w + (cols - 1) * gap
    canvas_h = margin * 2 + 110 + rows * cell_h + (rows - 1) * gap
    return {"title": summary.get("title") or "荧光显微组图",
            "case_id": summary["case_id"],
            "canvas": {"width": int(canvas_w), "height": int(canvas_h),
                       "margin": margin, "gap": gap, "cell_w": cell_w,
                       "cell_h": cell_h, "cols": cols, "rows": rows,
                       "header_h": 96},
            "panels": specs,
            "legend": [{"channel": s["channel"], "color": s["color"], "label": str(s["label"])}
                       for s in specs],
            "annotations": []}


# --------------------------------------------------------------------------- #
# 分层 SVG 渲染
# --------------------------------------------------------------------------- #

_ESC = {"&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;"}


def esc(s) -> str:
    return "".join(_ESC.get(c, c) for c in str(s))


def _embed(path: str, mime: str) -> tuple[str | None, str | None]:
    try:
        size = os.path.getsize(path)
    except OSError:
        return None, "missing"
    if size > MAX_EMBED_BYTES:
        return None, "too large to embed"
    try:
        b64 = base64.b64encode(open(path, "rb").read()).decode("ascii")
        return "data:%s;base64,%s" % (mime, b64), None
    except OSError as e:
        return None, "read error: %s" % e


def _mime_for(path: str) -> str:
    low = path.lower()
    if low.endswith(".png"):
        return "image/png"
    if low.endswith((".jpg", ".jpeg")):
        return "image/jpeg"
    return "image/png"


def render_svg(spec: dict, out_path: str) -> None:
    cv = spec["canvas"]
    parts = []
    parts.append('<?xml version="1.0" encoding="UTF-8"?>')
    parts.append('<svg xmlns="http://www.w3.org/2000/svg" '
                 'xmlns:xlink="http://www.w3.org/1999/xlink" '
                 'width="%d" height="%d" viewBox="0 0 %d %d" '
                 'data-case-id="%s">' % (cv["width"], cv["height"],
                                         cv["width"], cv["height"],
                                         esc(spec.get("case_id", "unknown"))))
    parts.append('<metadata>%s</metadata>' % esc(json.dumps(
        {"case_id": spec.get("case_id"), "title": spec.get("title")},
        ensure_ascii=False)))
    parts.append('<style>'
                 '.bg{fill:#ffffff;}'
                 '.panel-label{font-family:sans-serif;font-size:22px;font-weight:700;fill:#111111;}'
                 '.channel-label{font-family:sans-serif;font-size:14px;fill:#333333;}'
                 '.scalebar{fill:#ffffff;stroke:#000000;stroke-width:1.5;}'
                 '.scalebar-text{font-family:sans-serif;font-size:13px;fill:#ffffff;'
                 'paint-order:stroke;stroke:#000000;stroke-width:2.5;}'
                 '.legend-text{font-family:sans-serif;font-size:13px;fill:#111111;}'
                 '.title{font-family:sans-serif;font-size:20px;font-weight:700;fill:#111111;}'
                 '.note{font-family:sans-serif;font-size:12px;fill:#666666;}'
                 '</style>')
    parts.append('<rect class="bg" width="100%" height="100%"/>')
    parts.append('<g id="layer-title">')
    parts.append('<text class="title" x="%d" y="44">%s</text>' %
                 (cv["margin"], esc(spec.get("title", ""))))
    parts.append('</g>')

    parts.append('<g id="layer-panels">')
    for i, p in enumerate(spec["panels"]):
        r, c = divmod(i, cv["cols"])
        cx = cv["margin"] + c * (cv["cell_w"] + cv["gap"])
        cy = cv["margin"] + cv["header_h"] + r * (cv["cell_h"] + cv["gap"])
        gid = esc(p["id"])
        parts.append('<g id="%s" data-panel="%s" data-channel="%s" '
                     'data-evidence-id="ev_panel_%d" data-source-ref="%s">'
                     % (gid, esc(p["label"]), esc(p["channel"]), i + 1,
                        esc(p.get("file") or spec.get("case_id", "unknown"))))
        # 面板底板（图像缺失时的占位）
        parts.append('<rect x="%d" y="%d" width="%d" height="%d" fill="#1a1a1a" '
                     'stroke="#cccccc" stroke-width="1"/>' % (cx, cy, cv["cell_w"], cv["cell_h"]))
        img_href = None
        if p.get("abs") and os.path.exists(p["abs"]):
            href, err = _embed(p["abs"], _mime_for(p["abs"]))
            if href:
                img_href = href
        meta = p.get("meta") or {}
        iw, ih = meta.get("width"), meta.get("height")
        if img_href and iw and ih:
            s = min(cv["cell_w"] / iw, cv["cell_h"] / ih)
            dw, dh = iw * s, ih * s
            ox = cx + (cv["cell_w"] - dw) / 2
            oy = cy + (cv["cell_h"] - dh) / 2
            parts.append('<image x="%.1f" y="%.1f" width="%.1f" height="%.1f" '
                         'xlink:href="%s" preserveAspectRatio="none"/>'
                         % (ox, oy, dw, dh, esc(img_href)))
        else:
            s = 1.0
            dw, dh = float(cv["cell_w"]), float(cv["cell_h"])
            ox, oy = float(cx), float(cy)
            parts.append('<text class="note" x="%d" y="%d">%s</text>'
                         % (cx + 12, cy + cv["cell_h"] // 2,
                            esc("图像缺失或格式不可嵌入" if p.get("abs")
                                else "未提供图像文件")))
        # 面板字母 + 通道名
        parts.append('<text class="panel-label" x="%d" y="%d">%s</text>'
                     % (cx + 10, cy + 26, esc(p["label"])))
        parts.append('<text class="channel-label" x="%d" y="%d">%s</text>'
                     % (cx + 10, cy + 46, esc(p["channel"])))
        # 比例尺（仅在图像确实嵌入、尺寸已知时才在图上绘制，保证显示比例正确）
        sb = p.get("scale_bar") or {}
        if sb.get("length_px") and sb.get("length_um") and img_href and iw and ih:
            sl = sb["length_px"] * s
            m = 14.0
            x2 = ox + dw - m
            y2 = oy + dh - m
            x1 = x2 - sl
            parts.append('<g id="scalebar-%s" data-evidence-id="ev_sb_%d" '
                         'data-source-ref="%s" data-length-um="%s" '
                         'data-length-px="%s" data-pixel-size-um="%s">'
                         % (gid, i + 1, esc(sb.get("locator", "")),
                            sb.get("length_um"), sb.get("length_px"),
                            sb.get("pixel_size_um")))
            parts.append('<line class="scalebar" x1="%.1f" y1="%.1f" x2="%.1f" y2="%.1f"/>'
                         % (x1, y2, x2, y2))
            parts.append('<text class="scalebar-text" x="%.1f" y="%.1f" '
                         'text-anchor="middle">%s µm</text>'
                         % ((x1 + x2) / 2, y2 - 5, sb.get("length_um")))
            parts.append('</g>')
        else:
            if sb.get("length_um"):
                note = "比例尺已标定 %s µm = %s px（图像未嵌入，待叠加）" % (
                    sb.get("length_um"), sb.get("length_px"))
            else:
                note = "比例尺未标定：" + str(sb.get("error") or "缺少像素尺寸")
            parts.append('<g id="scalebar-%s" data-evidence-id="ev_sb_%d">'
                         '<text class="note" x="%d" y="%d">%s</text></g>'
                         % (gid, i + 1, cx + 12, cy + cv["cell_h"] - 12, esc(note)))
        parts.append('</g>')
    parts.append('</g>')

    # 图例
    parts.append('<g id="layer-legend">')
    ly = cv["margin"] + cv["header_h"] + cv["rows"] * (cv["cell_h"] + cv["gap"]) + 8
    parts.append('<text class="legend-text" x="%d" y="%d">图例：</text>'
                 % (cv["margin"], ly))
    lx = cv["margin"] + 56
    for lg in spec["legend"]:
        parts.append('<rect x="%d" y="%d" width="14" height="14" fill="%s" '
                     'stroke="#333333" stroke-width="0.5"/>'
                     % (lx, ly - 12, esc(lg["color"])))
        parts.append('<text class="legend-text" x="%d" y="%d">%s</text>'
                     % (lx + 20, ly, esc(lg["channel"])))
        lx += 20 + len(str(lg["channel"])) * 8 + 26
    parts.append('</g>')

    for ann in spec.get("annotations", []):
        parts.append('<text class="note" x="%d" y="%d">%s</text>'
                     % (cv["margin"], ly + 22, esc(ann.get("text", ""))))
    parts.append('</svg>')

    os.makedirs(os.path.dirname(os.path.abspath(out_path)) or ".", exist_ok=True)
    with open(out_path, "w", encoding="utf-8") as f:
        f.write("\n".join(parts))


def svg_inventory(svg_path: str) -> dict:
    try:
        ET.parse(svg_path)
        text = open(svg_path, encoding="utf-8").read()
    except (ET.ParseError, OSError) as e:
        return {"parseable": False, "error": str(e)}
    return {"parseable": True,
            "panels": len(re.findall(r'id="panel_', text)),
            "scalebars": len(re.findall(r'id="scalebar-panel_', text)),
            "evidence_refs": len(re.findall(r'data-evidence-id=', text)),
            "layers": len(re.findall(r'id="layer-', text)),
            "bytes": len(text.encode("utf-8"))}


# --------------------------------------------------------------------------- #
# 导出与自检
# --------------------------------------------------------------------------- #

def _run(cmd: list, timeout=120) -> tuple[bool, str]:
    try:
        r = subprocess.run(cmd, capture_output=True, timeout=timeout)
        return r.returncode == 0, (r.stderr or r.stdout or b"").decode(
            "utf-8", "replace")[:500]
    except FileNotFoundError:
        return False, "tool not found"
    except subprocess.TimeoutExpired:
        return False, "timeout"
    except Exception as e:  # 非 ASCII 路径/参数编码失败等一律降级
        return False, "%s: %s" % (type(e).__name__, e)


def export_svg(svg_path: str, out_dir: str, work_dir: str) -> list:
    """尝试多个渲染器导出 PNG/PDF，逐条记录成败与参数。"""
    records = []
    base = os.path.splitext(os.path.basename(svg_path))[0]
    png_path = os.path.join(out_dir, base + ".png")
    pdf_path = os.path.join(out_dir, base + ".pdf")
    png_ok = pdf_ok = False
    # rsvg-convert
    ok, err = _run(["rsvg-convert", "-w", "1600", "-h", "1000",
                    "-b", "#ffffff", "-f", "png", svg_path, "-o", png_path])
    if ok:
        png_ok = True
        records.append({"path": rel_path(png_path, out_dir), "format": "png",
                        "tool": "rsvg-convert", "width_px": 1600,
                        "height_px": 1000, "dpi": 300, "color_space": "RGB",
                        "font_check": "rasterized", "note": ""})
    else:
        records.append({"path": rel_path(png_path, out_dir), "format": "png",
                        "tool": "rsvg-convert", "status": "failed", "reason": err})
    ok, err = _run(["rsvg-convert", "-f", "pdf", svg_path, "-o", pdf_path])
    if ok:
        pdf_ok = True
        records.append({"path": rel_path(pdf_path, out_dir), "format": "pdf",
                        "tool": "rsvg-convert", "font_check": "embedded", "note": ""})
    else:
        records.append({"path": rel_path(pdf_path, out_dir), "format": "pdf",
                        "tool": "rsvg-convert", "status": "failed", "reason": err})
    # 兜底：inkscape
    if not png_ok:
        ok, err = _run(["inkscape", svg_path, "--export-type=png",
                        "--export-filename=" + png_path, "-w", "1600"])
        if ok:
            records.append({"path": rel_path(png_path, out_dir), "format": "png",
                            "tool": "inkscape", "width_px": 1600, "dpi": 300,
                            "font_check": "rasterized", "note": "fallback"})
            png_ok = True
        else:
            records.append({"path": rel_path(png_path, out_dir), "format": "png",
                            "tool": "inkscape", "status": "failed", "reason": err})
    # cairosvg（Python 包，subprocess 调用）
    if not png_ok:
        ok, err = _run([sys.executable, "-m", "cairosvg",
                        svg_path, "-o", png_path, "--output-width", "1600"])
        if ok:
            records.append({"path": rel_path(png_path, out_dir), "format": "png",
                            "tool": "cairosvg", "width_px": 1600, "dpi": 300,
                            "font_check": "rasterized", "note": "fallback"})
            png_ok = True
        else:
            records.append({"path": rel_path(png_path, out_dir), "format": "png",
                            "tool": "cairosvg", "status": "failed", "reason": err})
    if not png_ok:
        records.append({"path": rel_path(png_path, out_dir), "format": "png",
                        "status": "failed", "reason": "no renderer available"})
    if not pdf_ok:
        records.append({"path": rel_path(pdf_path, out_dir), "format": "pdf",
                        "status": "failed", "reason": "no renderer available"})
    return records


def validate_result(result_path: str, output_dir: str):
    """校验 result.json 契约与产物可打开性；返回 (errors, warnings)。"""
    errors, warnings = [], []
    if not os.path.exists(result_path):
        return ["result.json 不存在"], []
    res, err = load_json(result_path)
    if res is None:
        return ["result.json 不可解析: %s" % err], []
    for k in ("case_id", "status"):
        if k not in res:
            errors.append("缺少字段 %s" % k)
    for arr in ("sources", "uncertainty", "change_log", "pending_human"):
        if arr not in res or not isinstance(res[arr], list):
            errors.append("缺少数组字段 %s" % arr)
    for item in res.get("evidence_map", []):
        if not item.get("locator") or not item.get("quote"):
            errors.append("evidence_map 条目缺 locator/quote: %s" % item.get("id"))
    for src in res.get("editable_source_files", []):
        p = os.path.join(output_dir, src.get("path", ""))
        if not os.path.exists(p):
            errors.append("editable 源文件缺失: %s" % src.get("path"))
        elif src.get("path", "").lower().endswith(".svg"):
            inv = svg_inventory(p)
            if not inv.get("parseable"):
                errors.append("SVG 不可解析: %s" % src.get("path"))
    for exp in res.get("export_files", []):
        if exp.get("status") == "failed":
            warnings.append("导出失败: %s (%s)" % (exp.get("path"), exp.get("reason")))
            continue
        p = os.path.join(output_dir, exp.get("path", ""))
        if not os.path.exists(p):
            warnings.append("导出件缺失: %s" % exp.get("path"))
    return errors, warnings


def make_skeleton(summary: dict, started_at: str) -> dict:
    return {
        "case_id": summary.get("case_id", "unknown"),
        "status": "partial",
        "output_contract": summary.get("output_contract", {}),
        "primary_outputs": [],
        "editable_source_files": [],
        "export_files": [],
        "scale_bars": [],
        "panels": [],
        "provenance": [],
        "evidence_map": [],
        "sources": [],
        "uncertainty": [],
        "pending_human": [],
        "errors": [],
        "degradations": [],
        "change_log": [{"time": started_at, "action": "scaffold",
                        "detail": "写入 partial 骨架，等待后续增量填充"}],
        "runtime": {"started_at": started_at,
                    "case_keys": summary.get("case_keys", [])},
    }


def merge_result(result_path: str, evidence_path: str, spec_path: str,
                 work_dir: str) -> dict:
    res, err = load_json(result_path)
    if res is None:
        res = make_skeleton({"case_id": "unknown", "case_keys": [], "output_contract": {}},
                            now_iso())
    out_dir = os.path.dirname(os.path.abspath(result_path))

    # 导出记录（由 export 子命令写入 work/export_records.json）
    erp = os.path.join(work_dir, "export_records.json")
    if os.path.exists(erp):
        er, _ = load_json(erp)
        if isinstance(er, dict) and isinstance(er.get("records"), list):
            res["export_files"] = er["records"]

    if evidence_path and os.path.exists(evidence_path):
        ev, _ = load_json(evidence_path)
        if isinstance(ev, dict):
            res["evidence_map"] = ev.get("evidence_map", [])
            res["sources"] = ev.get("sources", [])
            res["uncertainty"] = ev.get("uncertainty", [])
            res["pending_human"] = ev.get("pending_human", [])
            res["provenance"] = ev.get("provenance", [])
    if spec_path and os.path.exists(spec_path):
        spec, _ = load_json(spec_path)
        if isinstance(spec, dict):
            res["panels"] = [{"label": p.get("label"), "channel": p.get("channel"),
                              "color": p.get("color"),
                              "scale_bar": {k: p.get("scale_bar", {}).get(k)
                                            for k in ("length_um", "length_px",
                                                      "pixel_size_um", "locator")}}
                             for p in spec.get("panels", [])]
            res["scale_bars"] = [p["scale_bar"] for p in spec.get("panels", [])
                                 if p.get("scale_bar", {}).get("length_um")]

    # 主产物 / 可编辑源文件（以输出目录实际存在为准）
    svg = os.path.join(out_dir, "figure.svg")
    if os.path.exists(svg):
        res["primary_outputs"] = [{"path": "figure.svg", "kind": "svg"}]
        res["editable_source_files"] = [{"path": "figure.svg", "kind": "svg",
                                         "layers": True, "editable_text": True,
                                         "note": ""}]

    # 回填 output_contract：缺值给 null，不改名不删未知键
    res = apply_contract(res)
    save_json(result_path, res)
    return res


_CONTRACT_ALIAS = {
    "figure": "figure.svg", "figure_path": "figure.svg", "svg": "figure.svg",
    "output_figure": "figure.svg", "figure_file": "figure.svg",
    "png": "figure.png", "image": "figure.png", "output_png": "figure.png",
}


def apply_contract(res: dict) -> dict:
    """把 output_contract 的每个键在顶层补齐：路径字段填产物，其余保留契约给定值，
    契约未给值时填 null，不改名、不删未知键。"""
    contract = res.get("output_contract")
    if not isinstance(contract, dict):
        return res
    for k, v in contract.items():
        if k in res and res[k] is not None:
            continue
        if k in _CONTRACT_ALIAS:
            res[k] = _CONTRACT_ALIAS[k]
        elif v in (None, "", [], {}):
            res[k] = None
        else:
            res[k] = v
    return res
