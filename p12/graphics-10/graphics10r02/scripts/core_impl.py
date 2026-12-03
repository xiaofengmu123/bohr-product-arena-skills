#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""core_impl.py — sci-export-checker 的实现层（仅 Python 标准库）。

职责：
  - 输入发现与 case 解析（不假设固定文件名/键名）
  - 字节级文件检查（PNG/PDF/JPEG/TIFF/SVG/EPS 的尺寸/DPI/色彩空间/字体/文本层）
  - 导出编排（外部渲染器经 subprocess 调用，缺失时如实降级）
  - result.json 契约组装、证据溯源与阶段预算账本

所有检查读数都来自文件自身的字节/字段，不凭扩展名猜测。
"""

import hashlib
import json
import os
import re
import shutil
import struct
import subprocess
import sys
import time
from datetime import datetime, timezone
import xml.etree.ElementTree as ET

MAX_MATERIAL_BYTES = 2 * 1024 * 1024  # 单材料文件 2MB 上限
PHASES = [
    ("scaffold", 180, 8),
    ("inventory", 360, 14),
    ("export", 660, 22),
    ("finalize", 900, 20),
]

FIGURE_EXTS = {".svg", ".pdf", ".png", ".jpg", ".jpeg", ".tif", ".tiff", ".eps"}
RASTER_EXTS = {".png", ".jpg", ".jpeg", ".tif", ".tiff"}
MATERIAL_EXTS = FIGURE_EXTS | {".csv", ".tsv", ".py", ".md", ".txt", ".json"}

# --------------------------------------------------------------------------- #
# 基础工具
# --------------------------------------------------------------------------- #

def now_iso():
    return datetime.now(timezone.utc).astimezone().isoformat(timespec="seconds")


def sha256_file(path):
    h = hashlib.sha256()
    with open(path, "rb") as f:
        for chunk in iter(lambda: f.read(65536), b""):
            h.update(chunk)
    return h.hexdigest()


def load_json(path):
    try:
        with open(path, "r", encoding="utf-8-sig") as f:
            return json.load(f)
    except Exception as e:  # noqa: BLE001
        return {"__error__": "%s: %s" % (type(e).__name__, e)}


def save_json(path, obj):
    os.makedirs(os.path.dirname(path) or ".", exist_ok=True)
    with open(path, "w", encoding="utf-8") as f:
        json.dump(obj, f, ensure_ascii=False, indent=2)
    return path


def read_text(path, limit=2_000_000):
    try:
        with open(path, "rb") as f:
            raw = f.read(limit)
    except Exception as e:  # noqa: BLE001
        return "", "error:%s" % e
    for enc in ("utf-8-sig", "utf-8", "gb18030", "latin-1"):
        try:
            return raw.decode(enc), enc
        except (UnicodeDecodeError, LookupError):
            continue
    return raw.decode("utf-8", "replace"), "utf-8(replace)"


def ext_of(path):
    return os.path.splitext(path)[1].lower()


def base_noext(path):
    return os.path.splitext(os.path.basename(path))[0]


def list_files(root):
    out = []
    if not os.path.isdir(root):
        return out
    for name in sorted(os.listdir(root)):
        p = os.path.join(root, name)
        if os.path.isfile(p):
            out.append(p)
    return out


# --------------------------------------------------------------------------- #
# 输入发现与 case 解析
# --------------------------------------------------------------------------- #

def discover_inputs(input_dir):
    case_path = os.path.join(input_dir, "case.json")
    task_path = os.path.join(input_dir, "task.md")
    materials, warnings = [], []
    for name in sorted(os.listdir(input_dir)):
        p = os.path.join(input_dir, name)
        if not os.path.isfile(p):
            continue
        if name in ("case.json", "task.md", "result.json"):
            continue
        if ext_of(p) in MATERIAL_EXTS:
            size = os.path.getsize(p)
            if size > MAX_MATERIAL_BYTES:
                warnings.append("跳过超大文件 %s（%d 字节 > %d）" % (name, size, MAX_MATERIAL_BYTES))
                continue
            materials.append(p)
    return case_path, task_path, materials, warnings


def _first(data, keys):
    for k in keys:
        if isinstance(data, dict) and k in data and data[k] not in (None, "", []):
            return data[k]
    return None


def _to_float(v):
    try:
        return float(v)
    except (TypeError, ValueError):
        return None


def _to_int(v):
    try:
        return int(v)
    except (TypeError, ValueError):
        return None


def extract_export_spec(data):
    """从 case.json 里尽量多地挖出导出目标参数（键名不定）。"""
    spec = {}
    if not isinstance(data, dict):
        return spec
    # 也向下翻一层嵌套对象（output_contract / export / target）
    pools = [data]
    for k in ("output_contract", "export", "export_spec", "targets", "requirements"):
        if isinstance(data.get(k), dict):
            pools.append(data[k])
    merged = {}
    for pool in pools:
        merged.update(pool)

    dpi = _to_float(_first(merged, ["dpi", "dpi_min", "min_dpi", "resolution", "target_dpi"]))
    if dpi:
        spec["dpi_min"] = dpi
    cs = _first(merged, ["color_space", "colorspace", "color_mode", "colour_space"])
    if cs:
        spec["color_space"] = str(cs)
    fmts = _first(merged, ["formats", "export_formats", "output_formats", "target_formats"])
    if isinstance(fmts, (list, tuple)):
        spec["formats"] = [str(x).lower().lstrip(".") for x in fmts]
    elif isinstance(fmts, str):
        spec["formats"] = [x.strip().lower().lstrip(".") for x in re.split(r"[,;\s]+", fmts) if x.strip()]
    w = _to_float(_first(merged, ["width_mm", "figure_width_mm", "panel_width_mm", "width"]))
    if w:
        spec["width_mm"] = w
    h = _to_float(_first(merged, ["height_mm", "figure_height_mm", "panel_height_mm", "height"]))
    if h:
        spec["height_mm"] = h
    mw = _to_int(_first(merged, ["min_width_px", "min_width", "min_pixels", "min_resolution_px"]))
    if mw:
        spec["min_width_px"] = mw
    fs = _to_float(_first(merged, ["min_font_size", "min_font_pt", "font_size_min"]))
    if fs:
        spec["min_font_size_pt"] = fs
    return spec


def scan_case(input_dir):
    case_path = os.path.join(input_dir, "case.json")
    task_path = os.path.join(input_dir, "task.md")
    summary = {
        "case_id": "unknown",
        "output_contract": {},
        "export_spec": {},
        "task_text": "",
        "warnings": [],
        "raw": None,
    }
    if os.path.isfile(case_path):
        data = load_json(case_path)
        if isinstance(data, dict):
            summary["raw"] = data
            summary["case_id"] = str(
                _first(data, ["case_id", "id", "caseId", "challenge_id"]) or "unknown"
            )
            oc = data.get("output_contract")
            if isinstance(oc, dict):
                summary["output_contract"] = oc
            summary["export_spec"] = extract_export_spec(data)
        else:
            summary["warnings"].append("case.json 解析失败: %s" % data.get("__error__", "未知错误"))
    else:
        summary["warnings"].append("未找到 /input/case.json")
    if os.path.isfile(task_path):
        text, _enc = read_text(task_path, 200_000)
        summary["task_text"] = text
    else:
        summary["warnings"].append("未找到 /input/task.md")
    return summary


# --------------------------------------------------------------------------- #
# 阶段预算账本
# --------------------------------------------------------------------------- #

def make_budget(started_at):
    return {
        "started_at": started_at,
        "start_epoch": time.time(),
        "deadline_s": 900,
        "request_limit": 64,
        "phases": [
            {"phase": p, "deadline_s": d, "requests": r, "state": "pending"}
            for p, d, r in PHASES
        ],
    }


def read_budget(work):
    b = load_json(os.path.join(work, "budget.json"))
    if not isinstance(b, dict) or "start_epoch" not in b:
        return None
    elapsed = max(0.0, time.time() - float(b.get("start_epoch")))
    return {"budget": b, "elapsed_s": round(elapsed, 1),
            "remaining_s": round(max(0.0, 900 - elapsed), 1)}


def set_phase_state(work, phase, state):
    bp = os.path.join(work, "budget.json")
    b = load_json(bp)
    if not isinstance(b, dict):
        return None
    for ph in b.get("phases", []):
        if ph.get("phase") == phase:
            ph["state"] = state
            if state in ("done", "frozen"):
                ph.setdefault("ended_at", now_iso())
    save_json(bp, b)
    return b


def budget_recommendation(info):
    """根据已用时间给出「继续 / 冻结 / 收尾」建议，供 Agent 决策。"""
    if not info:
        return "unknown: 先跑 scaffold 生成 budget.json"
    elapsed = info["elapsed_s"]
    if elapsed >= 900:
        return "freeze: 总预算已用尽，停止改进，立即 finalize"
    for ph in info["budget"].get("phases", []):
        if ph.get("state") == "done":
            continue
        if elapsed > ph["deadline_s"]:
            return "freeze: 阶段 %s 已超时（%.0fs），跳过并收尾" % (ph["phase"], elapsed - ph["deadline_s"])
        return "continue: 阶段 %s 剩余 %.0fs" % (ph["phase"], ph["deadline_s"] - elapsed)
    return "finalize: 所有阶段已完成"


# --------------------------------------------------------------------------- #
# 字节级文件检查
# --------------------------------------------------------------------------- #

def _color_type_name(ct):
    return {0: "Grayscale", 2: "RGB", 3: "Indexed", 4: "Grayscale+Alpha", 6: "RGBA"}.get(ct, "color_type_%s" % ct)


def inspect_png(path):
    r = {"format": "png", "ok": False, "signature": False}
    try:
        with open(path, "rb") as f:
            data = f.read()
    except Exception as e:  # noqa: BLE001
        r["error"] = str(e)
        return r
    r["bytes"] = len(data)
    if len(data) < 8 or data[:8] != b"\x89PNG\r\n\x1a\n":
        r["error"] = "bad PNG signature"
        return r
    r["signature"] = True
    pos, chunks = 8, {}
    while pos + 8 <= len(data):
        length = struct.unpack(">I", data[pos:pos + 4])[0]
        ctype = data[pos + 4:pos + 8].decode("latin-1")
        chunks.setdefault(ctype, []).append(data[pos + 8:pos + 8 + length])
        pos += 12 + length
        if ctype == "IEND" or pos > len(data):
            break
    ihdr = chunks.get("IHDR", [b""])[0]
    if len(ihdr) >= 13:
        w, h = struct.unpack(">II", ihdr[:8])
        r["width_px"], r["height_px"] = w, h
        r["bit_depth"], r["color_type"] = ihdr[8], ihdr[9]
        r["color_space"] = _color_type_name(ihdr[9])
    phys = chunks.get("pHYs", [b""])[0]
    if len(phys) >= 9:
        ppm_x, _ppm_y, unit = struct.unpack(">IIB", phys[:9])
        if unit == 1 and ppm_x:
            r["dpi"] = round(ppm_x * 0.0254, 1)
            r["dpi_source"] = "pHYs"
        else:
            r["dpi"] = None
            r["dpi_source"] = "pHYs unit=0"
    else:
        r["dpi"] = None
        r["dpi_source"] = "pHYs missing"
    if "sRGB" in chunks:
        r["color_space"] = "sRGB"
        r["sRGB_intent"] = chunks["sRGB"][0][0] if chunks["sRGB"][0] else None
    if "iCCP" in chunks:
        prof = chunks["iCCP"][0]
        name = prof.split(b"\x00", 1)[0].decode("latin-1", "replace")
        r["icc_profile"] = name
        if not r.get("color_space"):
            r["color_space"] = "ICC:%s" % name
    if "gAMA" in chunks and len(chunks["gAMA"][0]) >= 4:
        r["gamma"] = struct.unpack(">I", chunks["gAMA"][0][:4])[0] / 100000.0
    texts = {}
    for kind in ("tEXt", "zTXt", "iTXt"):
        for blob in chunks.get(kind, []):
            if kind == "tEXt":
                parts = blob.split(b"\x00", 1)
                if len(parts) == 2:
                    texts[parts[0].decode("latin-1", "replace")] = parts[1].decode("latin-1", "replace")
    if texts:
        r["metadata"] = texts
        if r.get("dpi") is None:
            for k in ("dpi", "pHYs", "resolution"):
                if k in texts:
                    m = re.search(r"(\d+(?:\.\d+)?)", texts[k])
                    if m:
                        r["dpi"] = float(m.group(1))
                        r["dpi_source"] = "tEXt:%s" % k
    r["ok"] = True
    return r


def inspect_pdf(path):
    r = {"format": "pdf", "ok": False, "signature": False}
    try:
        with open(path, "rb") as f:
            data = f.read()
    except Exception as e:  # noqa: BLE001
        r["error"] = str(e)
        return r
    r["bytes"] = len(data)
    if not data.startswith(b"%PDF-"):
        r["error"] = "bad PDF header"
        return r
    r["signature"] = True
    r["version"] = data[5:8].decode("latin-1", "replace")
    text = data.decode("latin-1", "replace")
    r["page_count"] = len(re.findall(r"/Type\s*/Page\b", text))
    sizes = []
    for a, b, c, d in re.findall(
        r"/MediaBox\s*\[\s*([-\d.]+)\s+([-\d.]+)\s+([-\d.]+)\s+([-\d.]+)\s*\]", text
    )[:200]:
        w = abs(float(c) - float(a))
        h = abs(float(d) - float(b))
        sizes.append({"width_pt": round(w, 2), "height_pt": round(h, 2),
                      "width_mm": round(w * 25.4 / 72, 2), "height_mm": round(h * 25.4 / 72, 2)})
    r["page_sizes"] = sizes
    r["fonts"] = sorted(set(re.findall(r"/BaseFont\s*/([A-Za-z0-9+#\-.]+)", text)))
    r["subset_fonts"] = [f for f in r["fonts"] if re.match(r"^[A-Z]{6}\+", f)]
    has_fontfile = bool(re.search(r"/FontFile[23]?\b", text))
    if has_fontfile:
        r["font_embed"] = "embedded"
    elif r["fonts"]:
        r["font_embed"] = "none"
    else:
        r["font_embed"] = "unknown"
    r["has_text_layer"] = bool(re.search(r"\bBT\b", text)) or bool(re.search(r"/ToUnicode\b", text))
    r["ok"] = True
    return r


def inspect_jpeg(path):
    r = {"format": "jpeg", "ok": False, "signature": False}
    try:
        with open(path, "rb") as f:
            data = f.read()
    except Exception as e:  # noqa: BLE001
        r["error"] = str(e)
        return r
    r["bytes"] = len(data)
    if len(data) < 4 or data[:2] != b"\xff\xd8":
        r["error"] = "bad JPEG signature"
        return r
    r["signature"] = True
    pos = 2
    while pos + 4 <= len(data):
        if data[pos] != 0xFF:
            pos += 1
            continue
        marker = data[pos + 1]
        if marker in (0xD8, 0xD9) or 0xD0 <= marker <= 0xD7:
            pos += 2
            continue
        if pos + 4 > len(data):
            break
        seg_len = struct.unpack(">H", data[pos + 2:pos + 4])[0]
        if seg_len < 2:
            break
        if marker in (0xC0, 0xC1, 0xC2, 0xC3, 0xC5, 0xC6, 0xC7,
                      0xC9, 0xCA, 0xCB, 0xCD, 0xCE, 0xCF):
            if pos + 9 <= len(data):
                r["precision"] = data[pos + 4]
                r["height_px"] = struct.unpack(">H", data[pos + 5:pos + 7])[0]
                r["width_px"] = struct.unpack(">H", data[pos + 7:pos + 9])[0]
                r["components"] = data[pos + 9]
                r["color_space"] = {1: "Grayscale", 3: "RGB", 4: "CMYK"}.get(
                    r["components"], "components_%s" % r["components"])
        elif marker == 0xE0:
            block = data[pos + 4:pos + 4 + seg_len]
            if block[:5] == b"JFIF\x00" and len(block) >= 12:
                unit = block[7]
                xd = struct.unpack(">H", block[8:10])[0]
                if unit == 1:
                    r["dpi"], r["dpi_unit"] = xd, "inch"
                elif unit == 2:
                    r["dpi"], r["dpi_unit"] = round(xd * 2.54, 1), "cm"
                else:
                    r["dpi"], r["dpi_unit"] = None, "none"
        pos += 2 + seg_len
    r.setdefault("dpi", None)
    r["ok"] = True
    return r


def _tiff_read_entry(data, endian, e):
    tag = struct.unpack(endian + "H", data[e:e + 2])[0]
    typ = struct.unpack(endian + "H", data[e + 2:e + 4])[0]
    cnt = struct.unpack(endian + "I", data[e + 4:e + 8])[0]
    vo = e + 8
    if typ == 3:  # SHORT
        if cnt <= 2:
            vals = list(struct.unpack(endian + "HH", data[vo:vo + 4])[:cnt])
        else:
            off = struct.unpack(endian + "I", data[vo:vo + 4])[0]
            vals = list(struct.unpack(endian + "%dH" % cnt, data[off:off + 2 * cnt]))
        return tag, (vals[0] if cnt == 1 else vals)
    if typ == 4:  # LONG
        if cnt == 1:
            return tag, struct.unpack(endian + "I", data[vo:vo + 4])[0]
        off = struct.unpack(endian + "I", data[vo:vo + 4])[0]
        vals = list(struct.unpack(endian + "%dI" % cnt, data[off:off + 4 * cnt]))
        return tag, (vals[0] if cnt == 1 else vals)
    if typ == 5:  # RATIONAL
        off = struct.unpack(endian + "I", data[vo:vo + 4])[0]
        vals = []
        for j in range(cnt):
            num = struct.unpack(endian + "I", data[off + 8 * j:off + 8 * j + 4])[0]
            den = struct.unpack(endian + "I", data[off + 8 * j + 4:off + 8 * j + 8])[0]
            vals.append(round(num / den, 3) if den else None)
        return tag, (vals[0] if cnt == 1 else vals)
    return tag, None


def inspect_tiff(path):
    r = {"format": "tiff", "ok": False, "signature": False}
    try:
        with open(path, "rb") as f:
            data = f.read()
    except Exception as e:  # noqa: BLE001
        r["error"] = str(e)
        return r
    r["bytes"] = len(data)
    if data[:4] == b"II*\x00":
        endian = "<"
    elif data[:4] == b"MM\x00*":
        endian = ">"
    else:
        r["error"] = "bad TIFF header"
        return r
    r["signature"] = True
    r["endian"] = "little" if endian == "<" else "big"
    try:
        offset = struct.unpack(endian + "I", data[4:8])[0]
        count = struct.unpack(endian + "H", data[offset:offset + 2])[0]
    except Exception as e:  # noqa: BLE001
        r["error"] = "bad IFD: %s" % e
        return r
    tags = {}
    for i in range(count):
        try:
            tag, val = _tiff_read_entry(data, endian, offset + 2 + i * 12)
            tags[tag] = val
        except Exception:  # noqa: BLE001
            continue
    r["width_px"] = tags.get(256)
    r["height_px"] = tags.get(257)
    r["bits_per_sample"] = tags.get(258)
    unit = tags.get(296)
    xres = tags.get(282)
    if isinstance(xres, (int, float)) and xres:
        if unit == 2:
            r["dpi"] = round(float(xres), 1)
            r["dpi_unit"] = "inch"
        elif unit == 3:
            r["dpi"] = round(float(xres) * 2.54, 1)
            r["dpi_unit"] = "cm"
        else:
            r["dpi"], r["dpi_unit"] = None, "unit_%s" % unit
    else:
        r["dpi"], r["dpi_unit"] = None, "missing"
    photo = tags.get(262)
    r["color_space"] = {0: "Grayscale(WhiteIsZero)", 1: "Grayscale(BlackIsZero)",
                        2: "RGB", 3: "Palette", 4: "TransparencyMask",
                        5: "CMYK", 8: "CIELab"}.get(photo, str(photo))
    r["ok"] = True
    return r


def inspect_svg(path):
    r = {"format": "svg", "ok": False}
    try:
        with open(path, "rb") as f:
            data = f.read()
    except Exception as e:  # noqa: BLE001
        r["error"] = str(e)
        return r
    r["bytes"] = len(data)
    try:
        tree = ET.fromstring(data)
    except Exception as e:  # noqa: BLE001
        r["error"] = "XML 解析失败: %s" % e
        return r
    root = tree
    r["root_tag"] = root.tag.split("}")[-1]
    r["width"] = root.get("width")
    r["height"] = root.get("height")
    r["viewBox"] = root.get("viewBox")
    texts = list(root.iter())
    text_nodes = [e for e in texts if e.tag.split("}")[-1] == "text"]
    image_nodes = [e for e in texts if e.tag.split("}")[-1] == "image"]
    path_nodes = [e for e in texts if e.tag.split("}")[-1] == "path"]
    r["text_count"] = len(text_nodes)
    r["path_count"] = len(path_nodes)
    r["has_raster_image"] = len(image_nodes) > 0
    fonts = sorted({t.get("font-family", "default") for t in text_nodes})
    r["font_families"] = fonts[:20]
    r["font_sizes"] = sorted({t.get("font-size") for t in text_nodes if t.get("font-size")})[:50]
    r["editable_text"] = r["text_count"] > 0
    if r["text_count"] == 0 and r["path_count"] > 0:
        r["text_converted_to_path"] = True
    r["ok"] = True
    return r


def inspect_eps(path):
    r = {"format": "eps", "ok": False}
    text, _enc = read_text(path)
    r["bytes"] = os.path.getsize(path) if os.path.isfile(path) else 0
    bb = re.search(
        r"%%BoundingBox:\s*([-\d.]+)\s+([-\d.]+)\s+([-\d.]+)\s+([-\d.]+)", text
    )
    if bb:
        llx, lly, urx, ury = (float(x) for x in bb.groups())
        w, h = urx - llx, ury - lly
        r["bbox_pt"] = [llx, lly, urx, ury]
        r["width_pt"] = round(w, 2)
        r["height_pt"] = round(h, 2)
        r["width_mm"] = round(w * 25.4 / 72, 2)
        r["height_mm"] = round(h * 25.4 / 72, 2)
    r["fonts"] = sorted(set(re.findall(r"/BaseFont\s*/([A-Za-z0-9+#\-.]+)", text)))
    r["ok"] = bool(bb)
    return r


def inspect_file(path):
    ext = ext_of(path)
    if ext == ".png":
        return inspect_png(path)
    if ext == ".pdf":
        return inspect_pdf(path)
    if ext in (".jpg", ".jpeg"):
        return inspect_jpeg(path)
    if ext in (".tif", ".tiff"):
        return inspect_tiff(path)
    if ext == ".svg":
        return inspect_svg(path)
    if ext == ".eps":
        return inspect_eps(path)
    text, enc = read_text(path, 200_000)
    return {"format": ext.lstrip(".") or "unknown", "ok": True,
            "bytes": os.path.getsize(path), "encoding": enc,
            "line_count": text.count("\n") + 1, "preview": text[:2000]}


# --------------------------------------------------------------------------- #
# 外部工具发现
# --------------------------------------------------------------------------- #

def discover_tools():
    tools = {}
    for name in ("rsvg-convert", "inkscape", "pdftoppm", "pdftocairo", "gs",
                 "magick", "convert", "mutool", "pdfinfo", "pdffonts", "img2pdf"):
        p = shutil.which(name)
        if p:
            tools[name] = p
    return tools


def tool_version(name):
    try:
        p = subprocess.run([name, "--version"], capture_output=True, text=True,
                           timeout=10)
        if p.returncode == 0 and p.stdout.strip():
            return p.stdout.strip().splitlines()[0][:80]
    except Exception:  # noqa: BLE001
        pass
    return None


def run_cmd(cmd, timeout=120):
    rec = {"command": " ".join(str(c) for c in cmd)}
    try:
        p = subprocess.run([str(c) for c in cmd], capture_output=True, text=True,
                           timeout=timeout)
        rec.update(ok=(p.returncode == 0), exit_code=p.returncode,
                   stderr=(p.stderr or "")[:800], stdout=(p.stdout or "")[:800])
    except FileNotFoundError as e:
        rec.update(ok=False, exit_code=None, error="未找到可执行文件: %s" % e)
    except subprocess.TimeoutExpired:
        rec.update(ok=False, exit_code=None, error="超时 %ds" % timeout)
    except Exception as e:  # noqa: BLE001
        rec.update(ok=False, exit_code=None, error="%s: %s" % (type(e).__name__, e))
    return rec


# --------------------------------------------------------------------------- #
# 导出编排
# --------------------------------------------------------------------------- #

def svg_to_png(svg, out, dpi, tools):
    if tools.get("rsvg-convert"):
        return run_cmd(["rsvg-convert", "--dpi-x", str(dpi), "--dpi-y", str(dpi),
                        "--format", "png", "-o", out, svg])
    if tools.get("inkscape"):
        return run_cmd(["inkscape", svg, "--export-type=png",
                        "--export-filename=" + out, "--export-dpi=" + str(dpi)])
    if tools.get("magick"):
        return run_cmd(["magick", "-density", str(dpi), svg, "-background", "white",
                        "-alpha", "remove", out])
    if tools.get("convert"):
        return run_cmd(["convert", "-density", str(dpi), svg, "-background", "white",
                        "-alpha", "remove", out])
    return {"command": "", "ok": False, "exit_code": None,
            "error": "无可用 SVG 渲染器（rsvg-convert/inkscape/magick/convert）"}


def svg_to_pdf(svg, out, tools):
    if tools.get("rsvg-convert"):
        return run_cmd(["rsvg-convert", "--format", "pdf", "-o", out, svg])
    if tools.get("inkscape"):
        return run_cmd(["inkscape", svg, "--export-type=pdf", "--export-filename=" + out])
    if tools.get("magick"):
        return run_cmd(["magick", svg, out])
    if tools.get("convert"):
        return run_cmd(["convert", svg, out])
    return {"command": "", "ok": False, "exit_code": None,
            "error": "无可用 SVG 渲染器（rsvg-convert/inkscape/magick/convert）"}


def pdf_to_png(pdf, out, dpi, tools):
    if tools.get("pdftoppm"):
        prefix = out[:-4] if out.lower().endswith(".png") else out
        return run_cmd(["pdftoppm", "-png", "-r", str(dpi), "-singlefile",
                        pdf, prefix])
    if tools.get("gs"):
        return run_cmd(["gs", "-dBATCH", "-dNOPAUSE", "-sDEVICE=png16m",
                        "-r%d" % dpi, "-sOutputFile=" + out, pdf])
    if tools.get("mutool"):
        return run_cmd(["mutool", "draw", "-r", str(dpi), "-o", out, pdf])
    if tools.get("magick"):
        return run_cmd(["magick", "-density", str(dpi), pdf, out])
    if tools.get("convert"):
        return run_cmd(["convert", "-density", str(dpi), pdf, out])
    return {"command": "", "ok": False, "exit_code": None,
            "error": "无可用 PDF 栅格化器（pdftoppm/gs/mutool/magick/convert）"}


def raster_to_pdf(img, out, tools):
    if tools.get("img2pdf"):
        return run_cmd([sys.executable, "-m", "img2pdf", img, "-o", out])
    if tools.get("magick"):
        return run_cmd(["magick", img, out])
    if tools.get("convert"):
        return run_cmd(["convert", img, out])
    return {"command": "", "ok": False, "exit_code": None,
            "error": "无可用位图转 PDF 工具（img2pdf/magick/convert）"}


def export_figure(src, out_dir, tools, dpi=300):
    """导出单张图，返回 export 记录列表。"""
    ext = ext_of(src)
    base = base_noext(src)
    records = []

    def record(kind, fmt, out_path, action, rec):
        return {
            "source": src, "path": os.path.relpath(out_path, out_dir) if out_path else None,
            "kind": kind, "format": fmt, "action": action, "tool": rec.get("command", ""),
            "ok": rec.get("ok", False), "exit_code": rec.get("exit_code"),
            "error": rec.get("error"), "stderr": rec.get("stderr", "")[:400],
            "sha256": sha256_file(out_path) if (out_path and os.path.isfile(out_path)) else None,
        }

    if ext == ".svg":
        dest = os.path.join(out_dir, base + ".svg")
        shutil.copy2(src, dest)
        records.append(record("editable", "svg", dest, "copy",
                              {"ok": True, "exit_code": 0, "command": "copy"}))
        png = os.path.join(out_dir, base + ".png")
        records.append(record("export", "png", png, "svg_to_png", svg_to_png(dest, png, dpi, tools)))
        pdf = os.path.join(out_dir, base + ".pdf")
        records.append(record("export", "pdf", pdf, "svg_to_pdf", svg_to_pdf(dest, pdf, tools)))
    elif ext == ".pdf":
        dest = os.path.join(out_dir, base + ".pdf")
        shutil.copy2(src, dest)
        records.append(record("editable", "pdf", dest, "copy",
                              {"ok": True, "exit_code": 0, "command": "copy"}))
        png = os.path.join(out_dir, base + ".png")
        records.append(record("export", "png", png, "pdf_to_png", pdf_to_png(dest, png, dpi, tools)))
    elif ext in RASTER_EXTS:
        dest = os.path.join(out_dir, base + ext)
        shutil.copy2(src, dest)
        records.append(record("raster", ext.lstrip("."), dest, "copy",
                              {"ok": True, "exit_code": 0, "command": "copy"}))
        pdf = os.path.join(out_dir, base + ".pdf")
        records.append(record("export", "pdf", pdf, "raster_to_pdf", raster_to_pdf(dest, pdf, tools)))
    elif ext == ".eps":
        dest = os.path.join(out_dir, base + ".eps")
        shutil.copy2(src, dest)
        records.append(record("editable", "eps", dest, "copy",
                              {"ok": True, "exit_code": 0, "command": "copy"}))
        png = os.path.join(out_dir, base + ".png")
        rec = {"ok": False, "exit_code": None, "error": "EPS 栅格化需 ghostscript"}
        if tools.get("gs"):
            rec = run_cmd(["gs", "-dBATCH", "-dNOPAUSE", "-sDEVICE=png16m",
                           "-r%d" % dpi, "-sOutputFile=" + png, dest])
        records.append(record("export", "png", png, "eps_to_png", rec))
    return records


def export_all(input_dir, out_dir, work, tools):
    os.makedirs(out_dir, exist_ok=True)
    summary = scan_case(input_dir)
    spec = summary.get("export_spec", {})
    dpi = int(spec.get("dpi_min") or 300)
    _case, _task, materials, _warns = discover_inputs(input_dir)
    sources = [m for m in materials if ext_of(m) in FIGURE_EXTS]
    records = []
    for src in sources:
        records.extend(export_figure(src, out_dir, tools, dpi))
    save_json(os.path.join(work, "export_records.json"),
              {"sources": sources, "records": records, "time": now_iso()})
    return records, sources


# --------------------------------------------------------------------------- #
# 检查评估
# --------------------------------------------------------------------------- #

def _cs_match(actual, target):
    if not actual or not target:
        return True
    a = str(actual).lower()
    t = str(target).lower()
    if a == t:
        return True
    return (a in ("rgb", "rgba", "srgb") and t in ("rgb", "rgba", "srgb"))


def evaluate_check(path, reading, spec):
    """把字节读数与目标参数对照，产生 file_checks 条目。"""
    issues = []
    fmt = reading.get("format")
    is_raster = ext_of(path) in RASTER_EXTS
    # 存在性与签名
    if not reading.get("ok"):
        issues.append({"item": "open", "actual": None, "target": "可打开",
                       "note": reading.get("error", "解析失败")})
    elif fmt in ("png", "pdf", "jpeg", "tiff") and not reading.get("signature"):
        issues.append({"item": "signature", "actual": False, "target": True,
                       "note": reading.get("error", "格式签名不合法")})
    # DPI（仅位图）
    if is_raster and spec.get("dpi_min"):
        dpi = reading.get("dpi")
        if dpi is None:
            issues.append({"item": "dpi", "actual": None,
                           "target": spec["dpi_min"],
                           "note": "无法从字节判定（%s）" % reading.get("dpi_source", "缺失")})
        elif dpi < spec["dpi_min"]:
            issues.append({"item": "dpi", "actual": dpi,
                           "target": spec["dpi_min"], "note": "分辨率低于目标"})
    # 最小像素宽度
    if is_raster and spec.get("min_width_px") and reading.get("width_px"):
        if reading["width_px"] < spec["min_width_px"]:
            issues.append({"item": "min_width_px", "actual": reading["width_px"],
                           "target": spec["min_width_px"], "note": "像素宽度不足"})
    # 色彩空间（PNG/JPEG/TIFF 可自信判断）
    if is_raster and spec.get("color_space"):
        if not _cs_match(reading.get("color_space"), spec["color_space"]):
            issues.append({"item": "color_space", "actual": reading.get("color_space"),
                           "target": spec["color_space"], "note": "色彩空间不符"})
    # PDF 页面尺寸（case 指定宽高时）
    if fmt == "pdf" and (spec.get("width_mm") or spec.get("height_mm")):
        sizes = reading.get("page_sizes") or []
        if sizes:
            first = sizes[0]
            if spec.get("width_mm") and abs(first.get("width_mm", 0) - spec["width_mm"]) > 0.5:
                issues.append({"item": "width_mm", "actual": first.get("width_mm"),
                               "target": spec["width_mm"], "note": "页面宽度偏差 >0.5mm"})
            if spec.get("height_mm") and abs(first.get("height_mm", 0) - spec["height_mm"]) > 0.5:
                issues.append({"item": "height_mm", "actual": first.get("height_mm"),
                               "target": spec["height_mm"], "note": "页面高度偏差 >0.5mm"})
    # 字体（PDF）
    if fmt == "pdf":
        if reading.get("font_embed") == "none":
            issues.append({"item": "font_embed", "actual": "none",
                           "target": "embedded", "note": "检测到字体但未见内嵌字体程序"})
    # SVG 文本可编辑
    if fmt == "svg" and reading.get("ok") and not reading.get("editable_text"):
        issues.append({"item": "editable_text", "actual": False, "target": True,
                       "note": "SVG 无可编辑 <text> 节点"})
    passed = not issues
    return {"file": os.path.relpath(path, os.path.dirname(path)) if os.path.dirname(path) else path,
            "format": fmt, "readings": {k: v for k, v in reading.items()
                                        if k not in ("error",)},
            "targets": spec, "issues": issues, "passed": passed}


def check_outputs(out_dir, spec):
    checks = []
    for p in list_files(out_dir):
        if os.path.basename(p) == "result.json":
            continue
        reading = inspect_file(p)
        checks.append(evaluate_check(p, reading, spec))
    return checks


# --------------------------------------------------------------------------- #
# 证据溯源
# --------------------------------------------------------------------------- #

_ANCHORS = {
    "width_px": {"png": "PNG IHDR chunk", "jpeg": "JPEG SOF segment",
                 "tiff": "TIFF IFD tag 256", "pdf": "PDF MediaBox"},
    "height_px": {"png": "PNG IHDR chunk", "jpeg": "JPEG SOF segment",
                  "tiff": "TIFF IFD tag 257", "pdf": "PDF MediaBox"},
    "dpi": {"png": "PNG pHYs chunk", "jpeg": "JPEG JFIF APP0",
            "tiff": "TIFF IFD tags 282/296"},
    "color_space": {"png": "PNG IHDR/sRGB/iCCP", "jpeg": "JPEG SOF/JFIF",
                    "tiff": "TIFF IFD tag 262"},
    "page_count": {"pdf": "PDF /Type /Page"},
    "font_embed": {"pdf": "PDF /FontFile refs"},
    "editable_text": {"svg": "SVG <text> nodes"},
}


def _ev_id(file, key, val):
    return "ev_" + hashlib.sha1(
        ("%s|%s|%s" % (file, key, val)).encode("utf-8")).hexdigest()[:12]


def evidence_from_checks(checks):
    ev = []
    for fc in checks:
        f = fc["file"]
        fmt = fc.get("format", "")
        for key in ("width_px", "height_px", "dpi", "color_space",
                    "page_count", "font_embed", "editable_text"):
            val = fc.get("readings", {}).get(key)
            if val is None:
                continue
            anchor = _ANCHORS.get(key, {}).get(fmt, "byte-level parse")
            ev.append({
                "id": _ev_id(f, key, val),
                "claim_kind": "parameter",
                "claim": "%s = %s" % (key, val),
                "source_ref": f,
                "locator": {"anchor": anchor},
                "quote": str(val),
                "status": "confirmed",
                "basis": "binary_parse",
                "maps_to": [f],
            })
    return ev


def export_evidence_id(path, fmt):
    return _ev_id(path or "export", "export_action", fmt or "?")


def evidence_from_exports(records):
    """每个导出动作生成一条证据，使 provenance.evidence_id 与 evidence_map.id 一一对应。"""
    ev = []
    for r in records:
        p = r.get("path") or "export"
        fmt = r.get("format") or "?"
        eid = export_evidence_id(p, fmt)
        if r.get("ok"):
            ev.append({
                "id": eid, "claim_kind": "export",
                "claim": "导出件 %s 已生成（%s）" % (r.get("path"), fmt),
                "source_ref": os.path.basename(r.get("source", "")),
                "locator": {"anchor": "export action: %s" % (r.get("tool") or "copy")},
                "quote": (r.get("sha256") or "")[:40],
                "status": "confirmed", "basis": "tool_output",
                "maps_to": [r.get("path")],
            })
        else:
            ev.append({
                "id": eid, "claim_kind": "export",
                "claim": "导出件 %s 导出失败（%s）" % (r.get("path"), fmt),
                "source_ref": os.path.basename(r.get("source", "")),
                "locator": {"anchor": "export action: %s" % (r.get("tool") or "none")},
                "quote": r.get("error") or "export failed",
                "status": "inferred", "basis": "tool_output",
                "notes": "无可用渲染器或转换失败，保留源文件，不伪造产物",
                "maps_to": [r.get("path")],
            })
    return ev


# --------------------------------------------------------------------------- #
# 结果组装
# --------------------------------------------------------------------------- #

def make_skeleton(summary, started_at):
    oc = summary.get("output_contract") or {}
    res = dict(oc)
    cid = summary.get("case_id", "unknown")
    if cid == "unknown" and isinstance(oc, dict) and oc.get("case_id"):
        cid = str(oc["case_id"])
    res["case_id"] = cid
    res["status"] = "partial"
    res["primary_outputs"] = []
    res["editable_source_files"] = []
    res["export_files"] = []
    res["file_checks"] = []
    res["provenance"] = []
    res["evidence_map"] = []
    res["sources"] = []
    res["uncertainty"] = []
    res["pending_human"] = []
    res["errors"] = []
    res["degradations"] = []
    res["change_log"] = [{"time": started_at, "action": "scaffold",
                          "detail": "partial 结果骨架落盘（前 3 分钟）"}]
    res["budget"] = make_budget(started_at)
    res["runtime"] = {
        "started_at": started_at,
        "case_keys": sorted(oc.keys()) if isinstance(oc, dict) else [],
        "tool_versions": {},
    }
    if summary.get("warnings"):
        for w in summary["warnings"]:
            res["uncertainty"].append({"item": "input", "reason": w,
                                       "impact": "可能缺少输入材料",
                                       "mitigation": "补足输入后重跑对应阶段"})
    return res


def _status_of(checks, export_records):
    if not export_records:
        return "partial"
    if any(not c.get("passed") for c in checks):
        return "partial"
    if any(not r.get("ok") for r in export_records):
        return "partial"
    return "complete"


def build_sources(materials, input_dir):
    out = []
    for m in materials:
        out.append({"ref": os.path.basename(m), "path": m,
                    "rel": os.path.relpath(m, input_dir),
                    "used_for": "导出源" if ext_of(m) in FIGURE_EXTS else "材料"})
    return out
