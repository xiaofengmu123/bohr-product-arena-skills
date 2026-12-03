#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""core_impl.py — 荧光显微组图 Skill 的核心实现（仅标准库，确定性优先）。

设计目标
--------
1. 所有输出可复核：result.json 的每个科学结论都带 locator + 逐字 quote。
2. 同输入两次运行，除 runtime 时间戳与 change_log 时间戳外的全部字段、
   figure_spec.json 与 figure.svg 逐字节一致（无随机数、排序写盘、定点舍入）。
3. 任何异常都先落盘合法 partial 结果，再降级，绝不因缺材料/缺软件而崩溃或编造。

仅依赖标准库；位图导出通过 subprocess 调用外部渲染器（rsvg-convert / inkscape /
ImageMagick / chromium），找不到渲染器时如实记录 failed，不伪造 PNG/PDF。
"""
import hashlib
import json
import math
import os
import re
import struct
import subprocess
import sys
import zlib
from datetime import datetime, timezone

# ---------------------------------------------------------------------------
# 常量与荧光团默认配色（确定性查表，case.json 可覆盖）
# ---------------------------------------------------------------------------
IMAGE_EXTS = {".tif", ".tiff", ".png", ".jpg", ".jpeg", ".bmp", ".gif"}
TEXT_MAX_BYTES = 2 * 1024 * 1024
IMAGE_MAX_BYTES = 4 * 1024 * 1024 * 1024
ALLOWED_STATUS = {"complete", "partial", "failed", "insufficient_evidence", "input_error"}
FLUOROPHORE_COLORS = {
    "dapi": "#0055FF", "hoechst": "#0055FF", "draq5": "#AA0000",
    "gfp": "#00AA00", "egfp": "#00AA00", "yfp": "#DDDD00", "fitc": "#00AA00",
    "alexa488": "#00AA00", "cfp": "#00AACC", "bfp": "#0000FF",
    "mcherry": "#FF0000", "rfp": "#FF0000", "tdtomato": "#FF5500",
    "alexa555": "#FFAA00", "alexa568": "#FF5500", "alexa594": "#FF0000",
    "cy3": "#FFAA00", "cy5": "#AA00AA", "alexa647": "#AA00AA", "farred": "#AA00AA",
    "bf": "#808080", "brightfield": "#808080", "phase": "#808080",
    "dic": "#808080", "differential": "#808080", "differentialinterference": "#808080",
    "merged": "#FFFFFF", "merge": "#FFFFFF", "overlay": "#FFFFFF",
}


def now_iso():
    """ISO8601 UTC 时间戳（仅用于 runtime/change_log，不属于确定性内容）。"""
    return datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")


def sha256_hex(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest()


def _read_bytes_utf8(path):
    """按 utf-8-sig 读取文本，容错 BOM 与非法编码，失败返回 None。"""
    try:
        with open(path, "rb") as f:
            raw = f.read()
        if raw.startswith(b"\xef\xbb\xbf"):
            raw = raw[3:]
        return raw.decode("utf-8")
    except (OSError, UnicodeDecodeError):
        try:
            return raw.decode("utf-8", "replace")
        except Exception:
            return None


def read_text(path):
    if not path or not os.path.isfile(path):
        return ""
    if os.path.getsize(path) > TEXT_MAX_BYTES:
        return ""
    return _read_bytes_utf8(path) or ""


def load_json(path):
    """容错读取 JSON：BOM、坏编码、坏 JSON 都返回 (None, err) 而不抛异常。"""
    if not path or not os.path.isfile(path):
        return None, "文件不存在: %s" % (path or "")
    if os.path.getsize(path) > TEXT_MAX_BYTES:
        return None, "文件超过 %d 字节上限，跳过" % TEXT_MAX_BYTES
    text = _read_bytes_utf8(path)
    if text is None:
        return None, "无法按 UTF-8 解码: %s" % path
    try:
        return json.loads(text), None
    except ValueError as exc:
        return None, "JSON 解析失败(%s): %s" % (path, exc)


def save_json(path, obj):
    """确定性写盘：sort_keys + 固定缩进，末尾换行；自动建目录。"""
    d = os.path.dirname(os.path.abspath(path))
    if d:
        os.makedirs(d, exist_ok=True)
    with open(path, "w", encoding="utf-8", newline="\n") as f:
        json.dump(obj, f, ensure_ascii=False, indent=2, sort_keys=True)
        f.write("\n")


def dumps_json(obj):
    return json.dumps(obj, ensure_ascii=False, indent=2, sort_keys=True)


# ---------------------------------------------------------------------------
# 输入发现与案例扫描
# ---------------------------------------------------------------------------
def discover_inputs(input_dir):
    """发现 case.json、task.md 与图像材料；不假设固定文件名与键名。"""
    case_path = os.path.join(input_dir, "case.json")
    task_path = os.path.join(input_dir, "task.md")
    if not os.path.isfile(case_path):
        for root, _dirs, files in os.walk(input_dir):
            for f in files:
                if f.lower() == "case.json":
                    case_path = os.path.join(root, f)
                    break
            if os.path.isfile(case_path):
                break
    materials, warnings = [], []
    if os.path.isdir(input_dir):
        for root, dirs, files in os.walk(input_dir):
            dirs.sort()
            for f in sorted(files):
                if os.path.splitext(f.lower())[1] not in IMAGE_EXTS:
                    continue
                p = os.path.join(root, f)
                size = os.path.getsize(p)
                if size <= IMAGE_MAX_BYTES:
                    materials.append(p)
                else:
                    warnings.append({"file": p, "reason": "超过图像大小上限，跳过"})
    return case_path, task_path, materials, warnings


def _norm_key(k):
    return re.sub(r"[^a-z0-9]", "", str(k).lower())


def scan_cases_and_tasks(case_path, task_path):
    case, err = load_json(case_path)
    case = case if isinstance(case, dict) else {}
    if err and case_path and os.path.isfile(case_path):
        case["_load_error"] = err
    keys = sorted(_norm_key(k) for k in case.keys()) if case else []
    cid = None
    for k in ("case_id", "id", "challenge_id", "challengeId", "armiId"):
        if case.get(k) not in (None, ""):
            cid = str(case.get(k))
            break
    if cid is None:
        cid = "unknown"
    contract = case.get("output_contract")
    if not isinstance(contract, dict):
        contract = {}
    task_text = read_text(task_path)
    return {"case_id": cid, "case_keys": keys, "output_contract": contract,
            "task_text": task_text, "raw_case": case,
            "case_load_error": case.get("_load_error")}


def _default_for(v):
    if isinstance(v, dict):
        return {}
    if isinstance(v, list):
        return []
    if isinstance(v, bool):
        return False
    if isinstance(v, (int, float)):
        return None
    return None


def make_skeleton(summary, started_at):
    cid = summary.get("case_id") or "unknown"
    contract = summary.get("output_contract") or {}
    res = {
        "case_id": cid,
        "status": "partial",
        "primary_outputs": [],
        "editable_source_files": [],
        "export_files": [],
        "figure_spec": {},
        "scale_bars": [],
        "provenance": [],
        "evidence_map": [],
        "sources": [],
        "uncertainty": [],
        "pending_human": [],
        "errors": [],
        "degradations": [],
        "change_log": [{"time": started_at, "action": "scaffold",
                        "detail": "写入 partial 结果骨架"}],
        "runtime": {"started_at": started_at, "case_keys": summary.get("case_keys", []),
                    "content_sha256": None},
    }
    # 回填题目 output_contract 中未覆盖的键，不改名、不删除
    for k, v in contract.items():
        if k not in res:
            res[k] = _default_for(v) if v is not None else None
    if summary.get("case_load_error"):
        res["errors"].append({"item": "case.json",
                              "reason": summary["case_load_error"],
                              "impact": "案例契约可能不完整", "mitigation": "修复输入 JSON 后重跑"})
        res["status"] = "input_error" if not summary.get("case_keys") else "partial"
    return res


# ---------------------------------------------------------------------------
# 图像元数据解析（PNG / TIFF / OME-TIFF），仅读头部，不读像素数据
# ---------------------------------------------------------------------------
def _png_chunks(path):
    with open(path, "rb") as f:
        sig = f.read(8)
        if sig != b"\x89PNG\r\n\x1a\n":
            yield ("__ERR__", b"not a png")
            return
        while True:
            hdr = f.read(8)
            if len(hdr) < 8:
                return
            (length,) = struct.unpack(">I", hdr[:4])
            ctype = hdr[4:8].decode("ascii", "replace")
            data = f.read(length)
            f.read(4)  # CRC
            yield (ctype, data)
            if ctype == "IEND":
                return


def parse_png(path):
    info = {"format": "png", "width": None, "height": None, "pixel_size": None,
            "pixel_size_unit": None, "pixel_size_source": None,
            "pixel_size_quote": None, "text": {}, "physical": {}}
    for ctype, data in _png_chunks(path):
        if ctype == "__ERR__":
            return None, "非 PNG 文件"
        if ctype == "IHDR" and len(data) >= 8:
            info["width"], info["height"] = struct.unpack(">II", data[:8])
        elif ctype == "pHYs" and len(data) >= 9:
            x_ppu, y_ppu, unit = struct.unpack(">IIB", data)
            info["physical"] = {"x_ppu": x_ppu, "y_ppu": y_ppu, "unit": unit}
            if unit == 1 and x_ppu:
                info["pixel_size"] = 1e6 / float(x_ppu)
                info["pixel_size_unit"] = "um"
                info["pixel_size_source"] = "PNG pHYs"
                info["pixel_size_quote"] = "pHYs: %d pixels/meter (unit=1)" % x_ppu
        elif ctype in ("tEXt", "iTXt", "zTXt"):
            try:
                if ctype == "tEXt":
                    kw, val = data.split(b"\x00", 1)
                    text = val.decode("utf-8", "replace")
                elif ctype == "iTXt":
                    _kw, _cflag, _cm, _lm, _lt, _rest = data.split(b"\x00", 5)
                    text = _rest.decode("utf-8", "replace")
                else:  # zTXt
                    kw, _cm, rest = data.split(b"\x00", 2)
                    text = zlib.decompress(rest).decode("utf-8", "replace")
                info["text"][kw.decode("latin-1", "replace")] = text
                info = _scan_text_for_pixelsize(info, text, "PNG tEXt:%s" % kw.decode("latin-1", "replace"))
            except Exception:
                continue
    if info["width"] is None:
        return None, "PNG 缺少 IHDR"
    return info, None


def _scan_text_for_pixelsize(info, text, source):
    # ImageJ 风格 "pixelWidth=0.1325" / "unit=um"
    m = re.search(r"(?im)pixelwidth\s*=\s*([0-9.eE+-]+)", text)
    if m:
        val = float(m.group(1))
        u = "um"
        mu = re.search(r"(?im)unit\s*=\s*([A-Za-z\u00b5]+)", text)
        if mu:
            u = mu.group(1).strip().lower()
        info["pixel_size"] = val
        info["pixel_size_unit"] = u
        info["pixel_size_source"] = source
        info["pixel_size_quote"] = (m.group(0) + ((" unit=" + u) if mu else "")).strip()
    return info


def _tiff_type_size(t):
    return {1: 1, 2: 1, 3: 2, 4: 4, 5: 8, 6: 1, 7: 1, 8: 2, 9: 4, 10: 8, 11: 4, 12: 8}.get(t, 1)


def _tiff_read_value(f, endian, typ, cnt, value_off, base):
    size = _tiff_type_size(typ)
    total = size * cnt
    if total <= 4:
        raw = value_off[:total]
    else:
        off = struct.unpack(endian + "I", value_off)[0]
        f.seek(base + off)
        raw = f.read(total)
    if typ == 3:  # SHORT
        return [struct.unpack(endian + "H", raw[i:i + 2])[0] for i in range(0, len(raw), 2)]
    if typ == 4 or typ == 13:  # LONG / IFD
        return [struct.unpack(endian + "I", raw[i:i + 4])[0] for i in range(0, len(raw), 4)]
    if typ == 1:
        return list(raw)
    if typ == 2:  # ASCII
        return raw.split(b"\x00", 1)[0].decode("latin-1", "replace")
    if typ == 5:  # RATIONAL
        vals = []
        for i in range(0, len(raw), 8):
            num, den = struct.unpack(endian + "II", raw[i:i + 8])
            vals.append(num / den if den else 0.0)
        return vals[0] if len(vals) == 1 else vals
    if typ == 12:  # DOUBLE
        return struct.unpack(endian + "d", raw[:8])[0]
    return raw


def parse_tiff(path):
    try:
        f = open(path, "rb")
    except OSError as exc:
        return None, "无法打开: %s" % exc
    with f:
        header = f.read(8)
        if len(header) < 8:
            return None, "文件过短，非 TIFF"
        if header[:2] == b"II":
            endian = "<"
        elif header[:2] == b"MM":
            endian = ">"
        else:
            return None, "非 TIFF（缺少 II/MM 魔数）"
        if struct.unpack(endian + "H", header[2:4])[0] != 42:
            return None, "非 TIFF（magic != 42）"
        ifd_off = struct.unpack(endian + "I", header[4:8])[0]
        info = {"format": "tiff", "width": None, "height": None, "pixel_size": None,
                "pixel_size_unit": None, "pixel_size_source": None,
                "pixel_size_quote": None, "description": None, "resolution": {}}
        f.seek(ifd_off)
        (count,) = struct.unpack(endian + "H", f.read(2))
        entries = []
        for _ in range(count):
            entry = f.read(12)
            if len(entry) < 12:
                break
            tag, typ, cnt = struct.unpack(endian + "HHI", entry[:8])
            entries.append((tag, typ, cnt, entry[8:12]))
        # 先取分辨率与描述，再据此推导像素尺寸
        xres = yres = None
        resunit = 2  # 默认 inch
        desc = None
        for tag, typ, cnt, value_off in entries:
            if tag == 256:
                info["width"] = _tiff_read_value(f, endian, typ, cnt, value_off, ifd_off)
            elif tag == 257:
                info["height"] = _tiff_read_value(f, endian, typ, cnt, value_off, ifd_off)
            elif tag == 270:
                desc = _tiff_read_value(f, endian, typ, cnt, value_off, ifd_off)
            elif tag == 282:
                xres = _tiff_read_value(f, endian, typ, cnt, value_off, ifd_off)
            elif tag == 283:
                yres = _tiff_read_value(f, endian, typ, cnt, value_off, ifd_off)
            elif tag == 296:
                rv = _tiff_read_value(f, endian, typ, cnt, value_off, ifd_off)
                resunit = rv[0] if isinstance(rv, list) else rv
        info["description"] = desc
        if xres is not None:
            info["resolution"]["x"] = xres
            info["resolution"]["unit"] = resunit
            # DPI -> µm/px：µm_per_px = 25400 / DPI
            if xres > 0 and resunit == 2:
                info["pixel_size"] = 25400.0 / float(xres)
                info["pixel_size_unit"] = "um"
                info["pixel_size_source"] = "TIFF XResolution"
                info["pixel_size_quote"] = "XResolution=%s, ResolutionUnit=2(inch)" % xres
        if desc:
            info = _scan_ome_pixelsize(info, desc)
            info = _scan_text_for_pixelsize(info, desc, "TIFF ImageDescription")
        return info, None


def _scan_ome_pixelsize(info, text):
    m = re.search(r'PhysicalSizeX\s*=\s*["\']([0-9.eE+-]+)["\']', text)
    if m:
        val = float(m.group(1))
        unit = "um"
        mu = re.search(r'PhysicalSizeXUnit\s*=\s*["\']([^"\']+)["\']', text)
        if mu:
            unit = mu.group(1).strip().lower()
        info["pixel_size"] = val
        info["pixel_size_unit"] = unit
        info["pixel_size_source"] = "OME-TIFF PhysicalSizeX"
        info["pixel_size_quote"] = (m.group(0) + ((' PhysicalSizeXUnit="%s"' % unit) if mu else "")).strip()
    return info


def _unit_to_um(unit):
    u = str(unit or "um").strip().lower()
    if u in ("nm", "nanometer", "nanometre", "nanometers"):
        return 1e-3
    if u in ("um", "µm", "micron", "micrometer", "micrometre", "micrometers"):
        return 1.0
    if u in ("m", "meter", "metre", "meters"):
        return 1e6
    if u in ("mm", "millimeter", "millimetre"):
        return 1e3
    if u in ("cm", "centimeter"):
        return 1e4
    return 1.0  # 未知单位按 µm 处理，并在 uncertainty 标注


def extract_image_metadata(path):
    """按魔数判断格式并解析元数据；返回 (meta, error)。"""
    try:
        with open(path, "rb") as f:
            magic = f.read(8)
    except OSError as exc:
        return None, "无法打开: %s" % exc
    if magic[:8] == b"\x89PNG\r\n\x1a\n":
        return parse_png(path)
    if magic[:2] in (b"II", b"MM"):
        return parse_tiff(path)
    ext = os.path.splitext(path.lower())[1]
    if ext in (".jpg", ".jpeg"):
        return {"format": "jpeg", "width": None, "height": None,
                "pixel_size": None, "pixel_size_unit": None,
                "pixel_size_source": None, "pixel_size_quote": None,
                "note": "JPEG 无标准物理尺寸元数据，需 case.json 或配套元数据"}, None
    return None, "不支持的图像格式（仅 PNG/TIFF/JPEG 可解析元数据）"


# ---------------------------------------------------------------------------
# 像素尺寸汇总与比例尺计算（确定性纯函数）
# ---------------------------------------------------------------------------
def normalize_pixel_size_um(meta, case):
    """优先级：case.json 显式字段 > 图像内嵌元数据。返回 dict 或 None。"""
    src = None
    value = unit = None
    quote = None
    # 显式字段：pixel_size / pixel_size_um / pixel_size_nm / scale_um_per_px 等
    for k in ("pixel_size_um", "pixel_size", "um_per_px", "micron_per_px"):
        if case.get(k) not in (None, ""):
            value, unit, src = float(case[k]), "um", "case.json:%s" % k
            quote = "%s=%s" % (k, case[k])
            break
    if value is None and case.get("pixel_size_nm") not in (None, ""):
        value, unit, src = float(case["pixel_size_nm"]), "nm", "case.json:pixel_size_nm"
        quote = "pixel_size_nm=%s" % case["pixel_size_nm"]
    if value is None and case.get("scale_um_per_px") not in (None, ""):
        value, unit, src = float(case["scale_um_per_px"]), "um", "case.json:scale_um_per_px"
        quote = "scale_um_per_px=%s" % case["scale_um_per_px"]
    if value is None and isinstance(meta, dict) and meta.get("pixel_size"):
        value = float(meta["pixel_size"])
        unit = meta.get("pixel_size_unit") or "um"
        src = meta.get("pixel_size_source") or "image_metadata"
        quote = meta.get("pixel_size_quote") or ("pixel_size=%s" % value)
    if value is None or value <= 0:
        return None
    return {"value_um": value * _unit_to_um(unit), "raw_value": value,
            "unit": unit, "source": src, "quote": quote}


def nice_number(value):
    """取 1/2/5×10^n 的'好看'值；确定性，无随机。"""
    if value is None or value <= 0:
        return 0.0
    exp = math.floor(math.log10(value))
    base = 10.0 ** exp
    m = value / base
    if m < 1.5:
        n = 1
    elif m < 3.5:
        n = 2
    elif m < 7.5:
        n = 5
    else:
        n = 10
    return n * base


def choose_scalebar(pixel_size_um, width_px, target_fraction=0.2):
    """由像素尺寸与图宽推导比例尺（确定性）。像素尺寸未知返回 None。"""
    if not pixel_size_um or pixel_size_um <= 0 or not width_px or width_px <= 0:
        return None
    fov_um = width_px * pixel_size_um
    length_um = nice_number(fov_um * target_fraction)
    px = length_um / pixel_size_um
    label, unit = length_um, "µm"
    if length_um < 1.0:
        label, unit = length_um * 1000.0, "nm"
    return {"length": round(label, 3), "unit": unit,
            "length_um": round(length_um, 4),
            "pixels": round(px, 2), "fov_um": round(fov_um, 3)}


# ---------------------------------------------------------------------------
# figure_spec 与证据构建（确定性）
# ---------------------------------------------------------------------------
def _channel_color(channel, case):
    if isinstance(case.get("channel_colors"), dict):
        for k, v in case["channel_colors"].items():
            if _norm_key(k) == _norm_key(channel or ""):
                return str(v)
    return FLUOROPHORE_COLORS.get(_norm_key(channel or ""), "#999999")


def build_figure_spec(case, materials, metas, scalebars):
    case = case or {}
    grid = case.get("grid") or {}
    if not isinstance(grid, dict):
        grid = {}
    n = max(len(materials), 1)
    cols = int(grid.get("cols") or math.ceil(math.sqrt(n)))
    rows = int(grid.get("rows") or math.ceil(n / cols))
    cell_w = int(grid.get("cell_width") or 520)
    cell_h = int(grid.get("cell_height") or 420)
    gap = int(grid.get("gap") or 24)
    margin = int(grid.get("margin") or 60)
    title = str(case.get("title") or case.get("figure_title") or "")
    width = margin * 2 + cols * cell_w + (cols - 1) * gap
    height = margin * 2 + rows * cell_h + (rows - 1) * gap
    if title:
        height += 60
    panels = []
    labels = case.get("panel_labels") or []
    channels = case.get("channels") or []
    for i, m in enumerate(materials):
        meta = metas.get(m, {}) or {}
        row, col = divmod(i, cols)
        x = margin + col * (cell_w + gap)
        y = margin + row * (cell_h + gap) + (60 if title else 0)
        rel = os.path.basename(m)
        channel = channels[i] if isinstance(channels, list) and i < len(channels) else (meta.get("channel") or rel)
        label = labels[i] if isinstance(labels, list) and i < len(labels) else chr(65 + i)
        sb = scalebars.get(m)
        w_px = meta.get("width") or int(case.get("default_width") or 512)
        panels.append({
            "id": "p%d" % (i + 1),
            "label": str(label),
            "image_ref": rel,
            "channel": str(channel),
            "color": _channel_color(channel, case),
            "x": x, "y": y, "width": cell_w, "height": cell_h,
            "source_width_px": w_px,
            "scale_bar": sb,
        })
    return {"canvas": {"width_px": width, "height_px": height, "unit": "px"},
            "grid": {"rows": rows, "cols": cols, "cell_width": cell_w,
                     "cell_height": cell_h, "gap": gap, "margin": margin},
            "title": title, "panels": panels,
            "renderer": "deterministic-svg-v1",
            "content_note": "scale bar 由像素尺寸推导，未知像素尺寸时不绘制"}


def build_evidence(case, materials, metas, scalebars):
    """为每张图源、每个像素尺寸、每个比例尺生成 evidence_map 条目。"""
    ev, prov = [], []
    for i, m in enumerate(materials):
        meta = metas.get(m, {}) or {}
        pid = "p%d" % (i + 1)
        loc = {"file": os.path.basename(m)}
        quote = "image file=%s" % os.path.basename(m)
        if meta.get("width"):
            loc.update({"width_px": meta["width"], "height_px": meta["height"]})
            quote = "IHDR width=%s height=%s" % (meta["width"], meta["height"])
        ev.append({"id": "ev_src_%02d" % (i + 1), "claim_kind": "source",
                   "claim": "panel 图像来源 %s" % pid, "source_ref": os.path.basename(m),
                   "locator": loc, "quote": quote, "status": "confirmed",
                   "basis": "file_metadata", "maps_to": [pid], "notes": ""})
        prov.append({"element": pid, "kind": "panel", "evidence_id": "ev_src_%02d" % (i + 1),
                     "source_ref": os.path.basename(m), "mapping": "panel id=%s label=%s" % (pid, chr(65 + i)),
                     "version": "v1", "confirmed": True})
    for i, m in enumerate(materials):
        meta = metas.get(m, {}) or {}
        if not (isinstance(meta, dict) and meta.get("pixel_size")):
            continue
        pid = "p%d" % (i + 1)
        sb = scalebars.get(m) or {}
        eid = "ev_px_%02d" % (i + 1)
        n = normalize_pixel_size_um(meta, case or {})
        vum = (n or {}).get("value_um")
        ev.append({"id": eid, "claim_kind": "scale",
                   "claim": "像素尺寸=%.5f %s/px（来源 %s）" % (
                       meta.get("pixel_size"), meta.get("pixel_size_unit"),
                       meta.get("pixel_size_source") or "image_metadata"),
                   "source_ref": os.path.basename(m),
                   "locator": {"file": os.path.basename(m),
                               "tag": meta.get("pixel_size_source") or "image_metadata"},
                   "quote": meta.get("pixel_size_quote") or ("pixel_size=%s" % meta.get("pixel_size")),
                   "status": "confirmed", "basis": "file_metadata", "maps_to": [pid],
                   "notes": "归一化为 %.5f µm/px" % vum if vum else ""})
        prov.append({"element": pid + ":scalebar", "kind": "scalebar", "evidence_id": eid,
                     "source_ref": os.path.basename(m),
                     "mapping": "scalebar length=%s %s" % (sb.get("length"), sb.get("unit")),
                     "version": "v1", "confirmed": True})
    return ev, prov


# ---------------------------------------------------------------------------
# SVG 渲染（分层、可编辑、确定性）
# ---------------------------------------------------------------------------
def _esc(s):
    return (str(s).replace("&", "&amp;").replace("<", "&lt;").replace(">", "&gt;")
            .replace('"', "&quot;"))


def render_svg(spec, out_path):
    c = spec.get("canvas", {})
    w = int(c.get("width_px", 1600))
    h = int(c.get("height_px", 1000))
    panels = spec.get("panels", [])
    title = spec.get("title", "")
    lines = []
    lines.append('<?xml version="1.0" encoding="UTF-8"?>')
    lines.append('<svg xmlns="http://www.w3.org/2000/svg" '
                 'xmlns:xlink="http://www.w3.org/1999/xlink" '
                 'width="%d" height="%d" viewBox="0 0 %d %d">' % (w, h, w, h))
    lines.append('  <metadata>generated by sci-microscopy-panel v1; deterministic layout</metadata>')
    lines.append('  <g id="layer-background" data-layer="background">')
    lines.append('    <rect x="0" y="0" width="%d" height="%d" fill="#ffffff"/>' % (w, h))
    if title:
        lines.append('    <text x="%d" y="36" font-family="Arial,Helvetica,sans-serif" '
                     'font-size="26" font-weight="bold" fill="#111111">%s</text>' % (int(w / 2), _esc(title)))
    lines.append('  </g>')
    lines.append('  <g id="layer-panels" data-layer="panels">')
    for p in panels:
        pid = _esc(p.get("id", ""))
        col = _esc(p.get("color", "#999999"))
        lines.append('    <g id="panel-%s" data-panel="%s" data-channel="%s">' % (
            pid, pid, _esc(p.get("channel", ""))))
        lines.append('      <rect x="%d" y="%d" width="%d" height="%d" fill="#f5f5f5" '
                     'stroke="%s" stroke-width="3"/>' % (
            p.get("x", 0), p.get("y", 0), p.get("width", 0), p.get("height", 0), col))
        lines.append('      <image x="%d" y="%d" width="%d" height="%d" '
                     'xlink:href="%s" preserveAspectRatio="xMidYMid meet" '
                     'data-source-ref="%s"/>' % (
            p.get("x", 0), p.get("y", 0), p.get("width", 0), p.get("height", 0),
            _esc(p.get("image_ref", "")), _esc(p.get("image_ref", ""))))
        lines.append('      <text x="%d" y="%d" font-family="Arial,Helvetica,sans-serif" '
                     'font-size="20" font-weight="bold" fill="#111111">%s</text>' % (
            p.get("x", 0) + 8, p.get("y", 0) + 24, _esc(p.get("label", ""))))
        sb = p.get("scale_bar") or {}
        if sb and sb.get("pixels"):
            sbw = float(sb["pixels"])
            sx = p.get("x", 0) + p.get("width", 0) - 16 - sbw
            sy = p.get("y", 0) + p.get("height", 0) - 18
            lines.append('      <g id="scalebar-%s" data-evidence-id="%s" data-scalebar="%s">' % (
                pid, _esc(sb.get("evidence_id", "")), _esc("%s %s" % (sb.get("length"), sb.get("unit")))))
            lines.append('        <line x1="%.1f" y1="%d" x2="%.1f" y2="%d" stroke="#000000" '
                         'stroke-width="7" stroke-linecap="round"/>' % (sx, sy, sx + sbw, sy))
            lines.append('        <line x1="%.1f" y1="%d" x2="%.1f" y2="%d" stroke="#ffffff" '
                         'stroke-width="4" stroke-linecap="round"/>' % (sx, sy, sx + sbw, sy))
            lines.append('        <text x="%.1f" y="%d" font-family="Arial,Helvetica,sans-serif" '
                         'font-size="16" fill="#ffffff" stroke="#000000" stroke-width="0.6" '
                         'paint-order="stroke">%s %s</text>' % (
                sx, sy - 6, _esc(sb.get("length")), _esc(sb.get("unit"))))
            lines.append('      </g>')
        lines.append('    </g>')
    lines.append('  </g>')
    lines.append('  <g id="layer-legend" data-layer="legend">')
    ly = h - 12
    for p in panels:
        lines.append('    <rect x="%d" y="%d" width="14" height="14" fill="%s"/>' % (
            int(w - 320), ly - 12, _esc(p.get("color", "#999999"))))
        lines.append('    <text x="%d" y="%d" font-family="Arial,Helvetica,sans-serif" '
                     'font-size="14" fill="#111111">%s</text>' % (
            int(w - 300), ly, _esc(p.get("channel", ""))))
        ly -= 22
    lines.append('  </g>')
    lines.append('</svg>')
    d = os.path.dirname(os.path.abspath(out_path))
    if d:
        os.makedirs(d, exist_ok=True)
    with open(out_path, "w", encoding="utf-8", newline="\n") as f:
        f.write("\n".join(lines) + "\n")
    return out_path


def svg_inventory(path):
    try:
        import xml.etree.ElementTree as ET
        root = ET.parse(path).getroot()
        ns = {"s": "http://www.w3.org/2000/svg"}
        counts = {"g": 0, "image": 0, "line": 0, "text": 0, "rect": 0}
        for tag in counts:
            counts[tag] = len(root.findall(".//s:%s" % tag, ns))
        eb = root.findall(".//s:*[@data-evidence-id]", ns)
        return {"ok": True, "counts": counts, "evidence_links": len(eb)}
    except Exception as exc:
        return {"ok": False, "error": str(exc)}


# ---------------------------------------------------------------------------
# 导出（外部渲染器探测 + 诚实降级）
# ---------------------------------------------------------------------------
def _run_cmd(cmd, timeout=120):
    try:
        r = subprocess.run(cmd, capture_output=True, text=True, timeout=timeout)
        return r.returncode == 0, r.stdout, r.stderr
    except FileNotFoundError:
        return False, "", "未找到可执行文件"
    except Exception as exc:
        return False, "", str(exc)


def export_svg(svg, out_dir, work):
    """把 SVG 导出为 PNG/PDF；依次探测渲染器，失败如实记录。"""
    os.makedirs(out_dir, exist_ok=True)
    os.makedirs(work, exist_ok=True)
    base = os.path.splitext(os.path.basename(svg))[0]
    png = os.path.join(out_dir, base + ".png")
    pdf = os.path.join(out_dir, base + ".pdf")
    records = []
    png_ok = pdf_ok = False
    if os.path.exists(svg):
        if _run_cmd(["rsvg-convert", "-w", "1600", "-h", "1000", "-o", png, svg])[0]:
            png_ok = os.path.isfile(png)
        elif _run_cmd(["inkscape", svg, "--export-type=png", "--export-width=1600",
                       "--export-filename=" + png])[0]:
            png_ok = os.path.isfile(png)
        elif _run_cmd(["magick", svg, "-resize", "1600x", png])[0] or \
                _run_cmd(["convert", svg, "-resize", "1600x", png])[0]:
            png_ok = os.path.isfile(png)
        if png_ok:
            try:
                size = os.path.getsize(png)
            except OSError:
                size = None
            records.append({"path": os.path.basename(png), "format": "png",
                            "width_px": 1600, "height_px": 1000, "dpi": None,
                            "color_space": "RGB", "tool": "external-renderer",
                            "bytes": size, "status": "ok", "note": ""})
        else:
            records.append({"path": os.path.basename(png), "format": "png",
                            "status": "failed", "reason": "无可用位图渲染器(rsvg-convert/inkscape/magick)",
                            "note": "SVG 源文件仍保留，可手工导出"})
        if _run_cmd(["rsvg-convert", "-f", "pdf", "-o", pdf, svg])[0]:
            pdf_ok = os.path.isfile(pdf)
        elif _run_cmd(["inkscape", svg, "--export-type=pdf", "--export-filename=" + pdf])[0]:
            pdf_ok = os.path.isfile(pdf)
        if pdf_ok:
            records.append({"path": os.path.basename(pdf), "format": "pdf",
                            "status": "ok", "tool": "external-renderer", "note": ""})
        else:
            records.append({"path": os.path.basename(pdf), "format": "pdf",
                            "status": "failed", "reason": "无可用 PDF 渲染器",
                            "note": "SVG 源文件仍保留"})
    return records


# ---------------------------------------------------------------------------
# 契约校验
# ---------------------------------------------------------------------------
def validate_result(result_path, output_dir):
    res, err = load_json(result_path)
    if res is None:
        return ["result.json 不可解析: %s" % err], []
    errors, warnings = [], []
    if not res.get("case_id"):
        errors.append("缺少 case_id")
    if res.get("status") not in ALLOWED_STATUS:
        errors.append("status 非法: %r（应为 %s）" % (res.get("status"), ALLOWED_STATUS))
    for field in ("primary_outputs", "editable_source_files", "export_files",
                  "provenance", "evidence_map", "sources", "uncertainty",
                  "pending_human", "change_log", "runtime"):
        if not isinstance(res.get(field), list) and field != "runtime":
            errors.append("字段 %s 应为数组" % field)
    if not isinstance(res.get("runtime"), dict):
        errors.append("runtime 应为对象")
    # 产物文件存在性与可打开性
    def _check(path, expect):
        if not path:
            return
        p = path if os.path.isabs(path) else os.path.join(output_dir, path)
        if not os.path.isfile(p):
            errors.append("产物不存在: %s" % path)
            return
        if expect == "svg":
            try:
                import xml.etree.ElementTree as ET
                ET.parse(p)
            except Exception as exc:
                errors.append("SVG 不可解析: %s (%s)" % (path, exc))
        elif expect == "pdf":
            with open(p, "rb") as f:
                if f.read(5) != b"%PDF-":
                    errors.append("PDF 魔数错误: %s" % path)
        elif expect == "png":
            with open(p, "rb") as f:
                if f.read(8) != b"\x89PNG\r\n\x1a\n":
                    errors.append("PNG 魔数错误: %s" % path)
    for item in res.get("primary_outputs", []):
        if isinstance(item, dict):
            _check(item.get("path"), None)
    for item in res.get("editable_source_files", []):
        if isinstance(item, dict):
            _check(item.get("path"), "svg")
    for item in res.get("export_files", []):
        if isinstance(item, dict) and item.get("status") not in ("failed", "skipped"):
            fmt = str(item.get("format", "")).lower()
            _check(item.get("path"), fmt if fmt in ("svg", "pdf", "png") else None)
    # 证据完整性
    for i, e in enumerate(res.get("evidence_map", [])):
        if not isinstance(e, dict):
            continue
        if "locator" not in e:
            errors.append("evidence_map[%d] 缺少 locator" % i)
        if "quote" not in e:
            errors.append("evidence_map[%d] 缺少 quote" % i)
    for i, sb in enumerate(res.get("scale_bars", [])):
        for k in ("length", "unit", "pixels"):
            if k not in sb:
                errors.append("scale_bars[%d] 缺少 %s" % (i, k))
    return errors, warnings


# ---------------------------------------------------------------------------
# 合并收尾
# ---------------------------------------------------------------------------
def merge_result(result_path, evidence_path, spec_path, work, output_dir):
    res, err = load_json(result_path)
    if res is None:
        return {"case_id": "unknown", "status": "failed",
                "errors": [{"item": "result.json", "reason": err}]}
    evidence, _ = load_json(evidence_path) if evidence_path and os.path.isfile(evidence_path) else (None, None)
    spec, _ = load_json(spec_path) if spec_path and os.path.isfile(spec_path) else (None, None)
    res["evidence_map"] = evidence if isinstance(evidence, list) else res.get("evidence_map", [])
    res["figure_spec"] = spec if isinstance(spec, dict) else res.get("figure_spec", {})
    # 从 figure_spec 汇总 scale_bars
    sbs = []
    if isinstance(spec, dict):
        for p in spec.get("panels", []):
            sb = p.get("scale_bar")
            if sb:
                sb2 = dict(sb)
                sb2["panel"] = p.get("id")
                sb2["evidence_id"] = sb.get("evidence_id", "")
                sbs.append(sb2)
    res["scale_bars"] = sbs
    # 从 evidence_map 汇总 provenance（若提取阶段未写入）
    if not res.get("provenance"):
        res["provenance"] = [{"element": e.get("maps_to", [None])[0] if e.get("maps_to") else None,
                              "kind": e.get("claim_kind"), "evidence_id": e.get("id"),
                              "source_ref": e.get("source_ref"), "mapping": e.get("claim"),
                              "version": "v1", "confirmed": e.get("status") == "confirmed"}
                             for e in res.get("evidence_map", [])]
    # 导出记录合并
    rec_path = os.path.join(work, "export_records.json")
    records, _ = load_json(rec_path) if os.path.isfile(rec_path) else (None, None)
    if isinstance(records, dict):
        res["export_files"] = records.get("records", res.get("export_files", []))
    svg_path = os.path.join(output_dir, "figure.svg")
    if os.path.isfile(svg_path):
        try:
            with open(svg_path, "rb") as f:
                content_sha = sha256_hex(f.read())
        except OSError:
            content_sha = None
        res["runtime"]["content_sha256"] = content_sha
        if not res.get("primary_outputs"):
            res["primary_outputs"] = [{"path": "figure.svg", "kind": "svg"}]
        if not res.get("editable_source_files"):
            res["editable_source_files"] = [{"path": "figure.svg", "kind": "svg",
                                             "layers": True, "editable_text": True,
                                             "note": "分层 SVG；data-evidence-id 互指证据"}]
    # 状态判定
    if os.path.isfile(svg_path):
        has_export = any(isinstance(x, dict) and x.get("status") == "ok"
                         for x in res.get("export_files", []))
        blocking = [e for e in res.get("errors", []) if "case_id" in str(e)]
        res["status"] = "complete" if has_export and not blocking else "partial"
    elif res.get("status") != "insufficient_evidence":
        res["status"] = "failed"
    save_json(result_path, res)
    return res


def run_extract(input_dir, out_dir, work):
    """提取阶段完整编排：发现材料 → 解析元数据 → 计算比例尺 → 写 work 与 result.json。"""
    os.makedirs(out_dir, exist_ok=True)
    os.makedirs(work, exist_ok=True)
    case_path, task_path, materials, warnings = discover_inputs(input_dir)
    summary = scan_cases_and_tasks(case_path, task_path)
    case = summary.get("raw_case") or {}
    started_at = now_iso()
    result_path = os.path.join(out_dir, "result.json")
    if os.path.isfile(result_path):
        res, _ = load_json(result_path)
    else:
        res = make_skeleton(summary, started_at)
    res = res if isinstance(res, dict) else make_skeleton(summary, started_at)

    metas = {}
    for m in materials:
        meta, err = extract_image_metadata(m)
        metas[m] = meta or {}
        if err and meta is None:
            metas[m]["_parse_error"] = err
    # 比例尺（确定性）
    scalebars = {}
    for i, m in enumerate(materials):
        n = normalize_pixel_size_um(metas.get(m, {}), case)
        if n:
            width = metas.get(m, {}).get("width") or int(case.get("default_width") or 512)
            sb = choose_scalebar(n["value_um"], width, float(case.get("scalebar_fraction") or 0.2))
            if sb:
                sb["evidence_id"] = "ev_px_%02d" % (i + 1)
                scalebars[m] = sb
        else:
            scalebars[m] = None

    spec = build_figure_spec(case, materials, metas, scalebars)
    ev, prov = build_evidence(case, materials, metas, scalebars)

    # sources
    sources = []
    if case_path and os.path.isfile(case_path):
        sources.append({"ref": "case.json", "path": case_path,
                        "locator": "root", "used_for": "案例契约与像素尺寸"})
    if task_path and os.path.isfile(task_path):
        sources.append({"ref": "task.md", "path": task_path,
                        "locator": "root", "used_for": "任务要求与评分维度"})
    for m in materials:
        sources.append({"ref": os.path.basename(m), "path": m,
                        "locator": "file", "used_for": "panel 图像与比例尺依据"})

    # uncertainty / pending_human：比例尺缺像素尺寸必须显式声明，不得编造
    res["uncertainty"] = [u for u in res.get("uncertainty", []) if u.get("item") != "pixel_size"]
    res["pending_human"] = list(res.get("pending_human", []))
    for m in materials:
        n = normalize_pixel_size_um(metas.get(m, {}), case)
        if not n:
            res["uncertainty"].append({
                "item": "pixel_size",
                "reason": "材料 %s 缺少像素尺寸（无 pHYs/OME-TIFF/XResolution 且 case.json 未提供）" % os.path.basename(m),
                "impact": "该 panel 不绘制比例尺，避免编造物理尺度",
                "mitigation": "补充 pixel_size_um 字段或内嵌校准元数据后重跑",
            })
    if any(m and m.get("_parse_error") for m in metas.values()):
        for m in materials:
            if metas.get(m, {}).get("_parse_error"):
                res["degradations"].append({"file": os.path.basename(m),
                                            "reason": metas[m].get("_parse_error"),
                                            "action": "跳过该材料的元数据解析"})
    if not materials:
        res["uncertainty"].append({"item": "materials",
                                   "reason": "未发现图像材料", "impact": "无 panel 可绘制",
                                   "mitigation": "在 /input 下补充图像后重跑"})

    res["sources"] = sources
    res["evidence_map"] = ev
    res["provenance"] = prov
    res["scale_bars"] = [dict(sb, panel=p.get("id"))
                         for p in spec.get("panels", []) if p.get("scale_bar")
                         for sb in [p.get("scale_bar")]]
    res["figure_spec"] = spec
    res["change_log"].append({"time": started_at, "action": "extract",
                              "detail": "解析 %d 份材料，生成 %d 条证据，%d 个比例尺" % (
                                  len(materials), len(ev), len(res["scale_bars"]))})

    report = {"case": summary, "materials": materials, "warnings": warnings,
              "metas": {os.path.basename(k): v for k, v in metas.items()},
              "scalebars": {os.path.basename(k): v for k, v in scalebars.items() if v}}
    save_json(os.path.join(work, "extraction_report.json"), report)
    save_json(os.path.join(work, "evidence_map.json"), ev)
    save_json(os.path.join(work, "figure_spec.json"), spec)
    save_json(result_path, res)
    return {"ok": True, "case_id": res.get("case_id"), "materials": len(materials),
            "evidence": len(ev), "scalebars": len(res.get("scale_bars", [])),
            "spec": os.path.join(work, "figure_spec.json"),
            "report": os.path.join(work, "extraction_report.json"),
            "uncertainty": len(res.get("uncertainty", []))}
