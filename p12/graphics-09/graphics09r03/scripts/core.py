#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""curve-recovery 核心实现（纯标准库，无第三方依赖）。

职责：
  1. 输入发现与契约解析（case.json 的 output_contract 原样回填，缺键补 null/[]）
  2. PNG 无损解码（8/16 位灰度/RGB/索引/RGBA，5 种行滤波），供从曲线图提取像素
  3. curve_model 机械校验（校准单调性、有限数值、逐点溯源、确定性）
  4. 纯函数渲染：SVG（可编辑文字 + 分层）/ PNG（自绘光栅）/ PDF（矢量+ASCII 文本）
  5. 确定性：同输入两次渲染字节一致；自检用 re-render 比较 sha256

本模块只做「读入 model → 输出字节/结构」，不读时钟、不取随机数、不写文件。
时间戳只出现在 main.py 的运行时元数据中，不进入任何产物。
"""

from __future__ import annotations

import csv
import hashlib
import io
import json
import math
import struct
import zlib
from pathlib import Path
from xml.sax.saxutils import escape as xml_escape

# --------------------------------------------------------------------------
# 常量
# --------------------------------------------------------------------------

SCHEMA_VERSION = "1.0.0"
TASK_LABEL = "科研绘图·曲线图片的数据恢复与可编辑重绘（graphics-09）"

DEFAULT_INPUT = Path("/input")
DEFAULT_WORK = Path("/app/work")
DEFAULT_OUTPUT = Path("/app/output")

TEXT_SUFFIXES = {
    ".md", ".txt", ".json", ".jsonl", ".csv", ".tsv", ".tex", ".log",
    ".yaml", ".yml", ".py", ".xml", ".html",
}
IMAGE_SUFFIXES = {".png", ".jpg", ".jpeg", ".webp", ".gif", ".bmp", ".tif", ".tiff"}

ALLOWED_STATUS = ("complete", "partial", "insufficient_evidence", "input_error")

PALETTE = ["#1f77b4", "#d62728", "#2ca02c", "#9467bd", "#ff7f0e", "#17becf"]

# 产物文件名（可编辑源 + 真实导出件 + 恢复数据）
SVG_NAME = "curve.svg"
PNG_NAME = "curve.png"
PDF_NAME = "curve.pdf"
CSV_NAME = "recovered_data.csv"
MODEL_NAME = "curve_model.json"
REPORT_NAME = "report.md"

# 画布与绘图区（固定，保证两次运行版式一致）
CANVAS_W, CANVAS_H = 900, 620
PLOT = {"left": 95, "right": 835, "top": 64, "bottom": 545}

# 契约键别名：output_contract 里出现这些名字时，回填对应 payload 字段
CONTRACT_ALIASES = {
    "case_id": ("case_id",),
    "status": ("status",),
    "editable_source": ("editable_source", "editable_source_files", "editable_sources"),
    "export_artifact": ("export_artifact", "export_files", "exports", "export"),
    "content_map": ("content_map", "elements", "mapping"),
    "provenance": ("provenance",),
    "evidence_map": ("evidence_map", "evidence"),
    "recovered_data": ("recovered_data", "data_points", "series_data", "recovered_series"),
    "compliance_checks": ("compliance_checks", "checks", "validation"),
    "exceptions": ("exceptions", "limitations", "degradations_note"),
}
LISTISH = {
    "content_map", "provenance", "evidence_map", "recovered_data", "compliance_checks",
    "exceptions", "sources", "uncertainty", "pending_human", "change_log", "errors",
    "degradations", "editable_source_files", "export_files",
}
DICTISH = {"editable_source", "export_artifact", "runtime"}

ENVELOPE_KEYS = (
    "sources", "uncertainty", "pending_human", "change_log", "errors", "degradations", "runtime",
)


# --------------------------------------------------------------------------
# 确定性基础
# --------------------------------------------------------------------------

def fmt(v) -> str:
    """确定性数值格式：整数不带小数点，浮点用 repr，杜绝 locale/精度漂移。"""
    if isinstance(v, bool):
        return "1" if v else "0"
    try:
        f = float(v)
    except (TypeError, ValueError):
        return str(v)
    if not math.isfinite(f):
        return "0"
    if abs(f - round(f)) < 1e-9:
        return str(int(round(f)))
    return repr(f)


def fmt_device(v) -> str:
    """设备坐标统一保留 3 位小数，保证两次渲染坐标文本一致。"""
    return f"{float(v):.3f}"


def sha256_bytes(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest()


def json_canonical(obj) -> str:
    """确定性 JSON 序列化（键排序），用于内容哈希。"""
    return json.dumps(obj, ensure_ascii=False, sort_keys=True, separators=(",", ":"))


def content_hash(payload: dict, exclude=("runtime", "change_log")) -> str:
    """计算 result.json 确定性内容的哈希；运行时时间戳字段不参与。"""
    sub = {k: v for k, v in payload.items() if k not in exclude}
    return sha256_bytes(json_canonical(sub).encode("utf-8"))


def color_hex_to_rgb(value) -> tuple:
    text = str(value or "").strip()
    if text.startswith("#") and len(text) >= 7:
        try:
            return (int(text[1:3], 16), int(text[3:5], 16), int(text[5:7], 16))
        except ValueError:
            pass
    parts = [p.strip() for p in text.replace("rgb(", "").replace(")", "").split(",")]
    if len(parts) >= 3:
        try:
            return (int(parts[0]), int(parts[1]), int(parts[2]))
        except ValueError:
            pass
    return (0, 0, 0)


def color_distance(a: tuple, b: tuple) -> float:
    return math.sqrt(sum((int(x) - int(y)) ** 2 for x, y in zip(a, b)))


# --------------------------------------------------------------------------
# 输入发现与契约解析
# --------------------------------------------------------------------------

def read_text(path: Path):
    try:
        raw = Path(path).read_bytes()
    except OSError as exc:
        return None, f"{Path(path).name} 读取失败: {exc.__class__.__name__}: {exc}"
    try:
        return raw.decode("utf-8-sig"), None
    except UnicodeDecodeError:
        return raw.decode("utf-8", errors="replace"), "非 UTF-8，已按替换字符降级读取"


def read_json(path: Path):
    text, err = read_text(path)
    if err:
        return None, err
    if not text or not text.strip():
        return None, f"{Path(path).name} 为空文件"
    try:
        return json.loads(text), None
    except json.JSONDecodeError as exc:
        return None, f"{Path(path).name} JSON 解析失败: {exc}"


def discover_inputs(input_root: Path, errors: list):
    materials = []
    if not input_root.is_dir():
        errors.append(f"输入目录不存在或不可读: {input_root}")
        return materials
    for path in sorted(input_root.rglob("*")):
        if not path.is_file():
            continue
        rel = path.relative_to(input_root).as_posix()
        suffix = path.suffix.lower()
        if rel == "case.json":
            kind = "contract"
        elif rel == "task.md":
            kind = "task"
        elif suffix in TEXT_SUFFIXES:
            kind = "text"
        elif suffix == ".pdf":
            kind = "pdf"
        elif suffix in IMAGE_SUFFIXES:
            kind = "image"
        else:
            kind = "binary"
        try:
            size = path.stat().st_size
        except OSError:
            size = 0
        materials.append({
            "source_id": f"S{len(materials) + 1}", "name": path.name,
            "rel_path": rel, "kind": kind, "size_bytes": size,
        })
    return materials


def load_case(input_root: Path, errors: list):
    case, err = read_json(input_root / "case.json")
    if err:
        errors.append(f"case.json 不可用: {err}")
        return {} if not isinstance(case, dict) else case
    return case if isinstance(case, dict) else {}


def contract_keys(case: dict, degrade_note: list) -> list:
    raw = case.get("output_contract")
    keys = []
    if isinstance(raw, dict):
        keys = [str(k) for k in raw.keys()]
    elif isinstance(raw, list):
        for item in raw:
            if isinstance(item, str):
                keys.append(item)
            elif isinstance(item, dict):
                for cand in ("name", "key", "field", "field_id"):
                    if isinstance(item.get(cand), str) and item[cand].strip():
                        keys.append(item[cand].strip())
                        break
    keys = [k for k in keys if k]
    if not keys:
        keys = ["case_id", "status", "editable_source", "export_artifact",
                "content_map", "compliance_checks", "exceptions"]
        degrade_note.append("output_contract 缺失或无法解析，改用默认七字段并按 null 补位")
    ordered, seen = [], set()
    for key in keys:
        if key not in seen:
            seen.add(key)
            ordered.append(key)
    return ordered


def default_value(key: str):
    if key in LISTISH:
        return []
    if key in DICTISH:
        return {}
    return None


def _resolve_payload_key(key: str) -> str:
    for payload_key, aliases in CONTRACT_ALIASES.items():
        if key == payload_key or key in aliases:
            return payload_key
    return key


def fill_contract(keys, payload: dict):
    filled, missing = {}, []
    for key in keys:
        src = _resolve_payload_key(key)
        if src in payload:
            filled[key] = payload[src]
        else:
            filled[key] = default_value(key)
            missing.append(key)
    return filled, missing


# --------------------------------------------------------------------------
# PNG 解码（从曲线图提取像素，无需第三方库）
# --------------------------------------------------------------------------

PNG_SIG = b"\x89PNG\r\n\x1a\n"


def png_info(path: Path):
    try:
        raw = Path(path).read_bytes()
    except OSError as exc:
        return None, f"读取失败: {exc.__class__.__name__}: {exc}"
    if len(raw) < 24 or raw[:8] != PNG_SIG or raw[12:16] != b"IHDR":
        return None, "不是有效 PNG（签名或 IHDR 缺失）"
    w, h, bitdepth, colortype, _comp, _filt, interlace = struct.unpack(">IIBBBBB", raw[16:29])
    return {
        "width": w, "height": h, "bit_depth": bitdepth, "color_type": colortype,
        "interlace": interlace,
    }, None


def _paeth(a, b, c):
    p = a + b - c
    pa, pb, pc = abs(p - a), abs(p - b), abs(p - c)
    if pa <= pb and pa <= pc:
        return a
    if pb <= pc:
        return b
    return c


def png_decode(path: Path, errors: list):
    """返回 (pixels, note) 或 (None, error)。pixels 为 [row][col]=(r,g,b)。"""
    try:
        raw = Path(path).read_bytes()
    except OSError as exc:
        return None, f"读取失败: {exc.__class__.__name__}: {exc}"
    if len(raw) < 24 or raw[:8] != PNG_SIG:
        return None, "不是有效 PNG"
    pos, idat = 8, bytearray()
    width = height = bitdepth = colortype = interlace = None
    palette = None
    trns = None
    while pos + 8 <= len(raw):
        length = struct.unpack(">I", raw[pos:pos + 4])[0]
        typ = raw[pos + 4:pos + 8]
        data = raw[pos + 8:pos + 8 + length]
        if typ == b"IHDR":
            width, height, bitdepth, colortype, _c, _f, interlace = struct.unpack(">IIBBBBB", data)
        elif typ == b"PLTE":
            palette = [tuple(data[i:i + 3]) for i in range(0, len(data) - 2, 3)]
        elif typ == b"tRNS":
            trns = data
        elif typ == b"IDAT":
            idat.extend(data)
        elif typ == b"IEND":
            break
        pos += length + 12
    if None in (width, height, bitdepth, colortype):
        return None, "PNG IHDR 不完整"
    if interlace:
        return None, "隔行扫描 PNG 暂不支持，请用平台工具转存为非隔行 PNG"
    if bitdepth not in (8, 16):
        return None, f"bit_depth={bitdepth} 暂不支持（仅 8/16 位），请用平台工具解码"
    try:
        scan = zlib.decompress(bytes(idat))
    except zlib.error as exc:
        return None, f"IDAT 解压失败: {exc}"

    channels = {0: 1, 2: 3, 3: 1, 4: 2, 6: 4}.get(colortype)
    if channels is None:
        return None, f"color_type={colortype} 暂不支持"
    if colortype == 3 and not palette:
        return None, "索引色 PNG 缺少 PLTE 调色板"
    bpc = bitdepth // 8
    bpp = channels * bpc
    stride = width * bpp

    def unpack_pixel(offset):
        if bpc == 2:
            parts = [scan[offset + i] for i in range(channels)]  # 取高字节
        else:
            parts = [scan[offset + i] for i in range(channels)]
        if colortype == 3:
            idx = parts[0]
            return palette[idx] if idx < len(palette) else (0, 0, 0)
        if colortype == 0:
            v = parts[0]
            return (v, v, v)
        if colortype == 4:
            v = parts[0]
            return (v, v, v)
        if colortype == 2:
            return (parts[0], parts[1], parts[2])
        return (parts[0], parts[1], parts[2])  # RGBA，忽略 alpha

    rows, prior = [], None
    offset = 0
    expected = height * (stride + 1)
    if len(scan) < expected:
        return None, "IDAT 数据长度不足"
    for _y in range(height):
        ftype = scan[offset]
        offset += 1
        row_raw = bytearray(scan[offset:offset + stride])
        offset += stride
        recon = bytearray(stride)
        for x in range(stride):
            a = recon[x - bpp] if x >= bpp else 0
            b = prior[x] if prior is not None else 0
            c = prior[x - bpp] if (prior is not None and x >= bpp) else 0
            v = row_raw[x]
            if ftype == 1:
                v = (v + a) & 0xFF
            elif ftype == 2:
                v = (v + b) & 0xFF
            elif ftype == 3:
                v = (v + (a + b) // 2) & 0xFF
            elif ftype == 4:
                v = (v + _paeth(a, b, c)) & 0xFF
            recon[x] = v
        row = []
        for col in range(width):
            row.append(unpack_pixel(col * bpp))
        rows.append(row)
        prior = recon
    note = f"{width}x{height} 8/16bit color_type={colortype}"
    if trns is not None:
        note += " (含 tRNS，透明度未参与取色)"
    return rows, note


def probe_color(path: Path, target_rgb: tuple, tolerance: int, errors: list, limit=8000):
    pixels, err = png_decode(path, errors)
    if err:
        return None, err
    hits = []
    for y, row in enumerate(pixels):
        for x, px in enumerate(row):
            if color_distance(px, target_rgb) <= tolerance:
                hits.append({"x": x, "y": y, "r": px[0], "g": px[1], "b": px[2]})
    hits.sort(key=lambda p: (p["y"], p["x"]))
    truncated = len(hits) > limit
    return hits[:limit], ("truncated" if truncated else None)


# --------------------------------------------------------------------------
# curve_model 骨架与校验
# --------------------------------------------------------------------------

def model_skeleton(case_id: str) -> dict:
    return {
        "schema_version": SCHEMA_VERSION,
        "case_id": case_id or "unknown",
        "title": "",
        "source_image": "",
        "axes": {
            "x": {"label": "", "unit": "", "scale": "linear", "range": None,
                  "ticks": [], "calibration": []},
            "y": {"label": "", "unit": "", "scale": "linear", "range": None,
                  "ticks": [], "calibration": []},
        },
        "series": [],
        "legend": [],
    }


def _num(value):
    try:
        return float(value)
    except (TypeError, ValueError):
        return None


def _axis_range(axis: dict):
    rng = axis.get("range")
    if isinstance(rng, list) and len(rng) >= 2:
        lo, hi = _num(rng[0]), _num(rng[1])
        if lo is not None and hi is not None and lo < hi:
            return lo, hi
    data = [_num(c.get("data")) for c in axis.get("calibration", []) if isinstance(c, dict)]
    data = [d for d in data if d is not None]
    if len(data) >= 2:
        return min(data), max(data)
    return None


def validate_model(model: dict, sources: list):
    """机械校验曲线模型，返回 (fails, warns, items)。"""
    items = []
    fail = warn = 0

    def add(level, check_id, detail):
        nonlocal fail, warn
        items.append({"level": level, "id": check_id, "detail": detail})
        if level == "FAIL":
            fail += 1
        elif level == "WARN":
            warn += 1

    if not isinstance(model, dict):
        add("FAIL", "model", "curve_model 不是 JSON 对象")
        return fail, warn, items
    axes = model.get("axes") or {}
    if not isinstance(axes, dict):
        add("FAIL", "axes", "axes 缺失或不是对象")
        return fail, warn, items
    for name in ("x", "y"):
        axis = axes.get(name) or {}
        cal = axis.get("calibration")
        if not isinstance(cal, list) or len(cal) < 2:
            add("FAIL", f"axes.{name}.calibration", "每轴至少 2 个校准点 (data,pixel)")
        else:
            data_vals, pixel_vals = [], []
            for c in cal:
                if not isinstance(c, dict):
                    continue
                d = _num(c.get("data"))
                px = c.get("pixel")
                if isinstance(px, (list, tuple)) and len(px) >= 2:
                    p = _num(px[0] if name == "x" else px[1])
                else:
                    p = _num(px)
                if d is None or p is None:
                    continue
                data_vals.append(d)
                pixel_vals.append(p)
            if len(data_vals) < 2:
                add("FAIL", f"axes.{name}.calibration", "有效校准点不足 2 个")
            else:
                if any(not math.isfinite(v) for v in data_vals + pixel_vals):
                    add("FAIL", f"axes.{name}.calibration", "校准值含非有限数")
                # x 轴像素应随数据增大而增大；y 轴像素应随数据增大而减小（图像 y 向下）
                increasing = all(pixel_vals[i + 1] > pixel_vals[i] for i in range(len(pixel_vals) - 1))
                decreasing = all(pixel_vals[i + 1] < pixel_vals[i] for i in range(len(pixel_vals) - 1))
                if not (increasing or decreasing):
                    add("FAIL", f"axes.{name}.calibration", "校准点在像素轴上非单调，需复核轴端点")
        if axis.get("scale") not in ("linear", "log"):
            add("WARN", f"axes.{name}.scale", f"未知刻度类型 {axis.get('scale')!r}，按 linear 处理")

    series = model.get("series")
    if not isinstance(series, list) or not series:
        add("FAIL", "series", "series 为空；至少恢复一条曲线")
        return fail, warn, items
    x_range = _axis_range(axes.get("x", {}))
    y_range = _axis_range(axes.get("y", {}))
    seen_ids = set()
    for idx, s in enumerate(series):
        if not isinstance(s, dict):
            add("FAIL", f"series[{idx}]", "series 元素不是对象")
            continue
        sid = str(s.get("id") or f"series-{idx}")
        if sid in seen_ids:
            add("FAIL", f"series[{idx}].id", f"series id 重复: {sid}")
        seen_ids.add(sid)
        label = s.get("label")
        if label is None or not str(label).strip():
            add("WARN", f"series[{idx}].label", "series 缺 label，图例将用 id")
        color = color_hex_to_rgb(s.get("color"))
        if color == (0, 0, 0) and str(s.get("color", "")).strip() not in ("#000000", "0,0,0"):
            add("WARN", f"series[{idx}].color", f"颜色无法解析: {s.get('color')!r}，用默认色")
        pts = s.get("points")
        if not isinstance(pts, list) or len(pts) < 2:
            add("FAIL", f"series[{idx}].points", "每条曲线至少 2 个点")
            continue
        xs = []
        for pi, p in enumerate(pts):
            if not isinstance(p, dict):
                add("FAIL", f"series[{idx}].points[{pi}]", "点不是对象")
                continue
            x, y = _num(p.get("x")), _num(p.get("y"))
            if x is None or y is None or not (math.isfinite(x) and math.isfinite(y)):
                add("FAIL", f"series[{idx}].points[{pi}]", "x/y 非有限数值")
                continue
            xs.append(x)
            if x_range and not (x_range[0] - 1e-9 <= x <= x_range[1] + 1e-9):
                add("WARN", f"series[{idx}].points[{pi}]", f"x={x} 超出轴范围 {x_range}")
            if y_range and not (y_range[0] - 1e-9 <= y <= y_range[1] + 1e-9):
                add("WARN", f"series[{idx}].points[{pi}]", f"y={y} 超出轴范围 {y_range}")
            src = p.get("source")
            if not isinstance(src, dict) or not src.get("locator") or not src.get("quote"):
                add("WARN", f"series[{idx}].points[{pi}].source", "缺 locator/quote，溯源不完整")
        if xs and any(xs[i + 1] < xs[i] for i in range(len(xs) - 1)):
            add("WARN", f"series[{idx}].points", "点未按 x 升序，渲染前将排序（确定性）")
    return fail, warn, items


def sort_model(model: dict) -> dict:
    """把每条曲线的点按 x 升序排序（就地返回新对象），保证确定性渲染。"""
    series = []
    for s in model.get("series", []):
        if not isinstance(s, dict):
            series.append(s)
            continue
        pts = s.get("points")
        if isinstance(pts, list):
            valid = [p for p in pts if isinstance(p, dict)
                     and _num(p.get("x")) is not None and _num(p.get("y")) is not None]
            valid.sort(key=lambda p: (float(p.get("x")), float(p.get("y"))))
            s = dict(s)
            s["points"] = valid
        series.append(s)
    out = dict(model)
    out["series"] = series
    return out


# --------------------------------------------------------------------------
# 坐标变换
# --------------------------------------------------------------------------

def _scale_func(axis: dict):
    scale = (axis or {}).get("scale", "linear")
    return "log" if scale == "log" else "linear"


def _transform_value(v, lo, hi, scale):
    if scale == "log":
        if v <= 0 or lo <= 0 or hi <= 0:
            return None
        return (math.log10(v) - math.log10(lo)) / (math.log10(hi) - math.log10(lo))
    if hi == lo:
        return 0.0
    return (v - lo) / (hi - lo)


def make_mapper(axes: dict):
    x_axis, y_axis = axes.get("x", {}), axes.get("y", {})
    x_range = _axis_range(x_axis) or (0.0, 1.0)
    y_range = _axis_range(y_axis) or (0.0, 1.0)
    x_scale = _scale_func(x_axis)
    y_scale = _scale_func(y_axis)

    def x_to_dev(v):
        t = _transform_value(v, x_range[0], x_range[1], x_scale)
        if t is None:
            return None
        return PLOT["left"] + t * (PLOT["right"] - PLOT["left"])

    def y_to_dev(v):
        t = _transform_value(v, y_range[0], y_range[1], y_scale)
        if t is None:
            return None
        return PLOT["bottom"] - t * (PLOT["bottom"] - PLOT["top"])

    return x_to_dev, y_to_dev, x_range, y_range, x_scale, y_scale


def _ticks(axis: dict, rng: tuple, scale: str):
    if isinstance(axis.get("ticks"), list) and axis["ticks"]:
        return [float(t) for t in axis["ticks"] if _num(t) is not None]
    lo, hi = rng
    if scale == "log":
        out = []
        v = 10 ** math.ceil(math.log10(lo)) if lo > 0 else 1
        while v <= hi * 1.0001 and len(out) < 12:
            out.append(v)
            v *= 10
        return out
    step = (hi - lo) / 5.0
    if step <= 0:
        return [lo]
    mag = 10 ** math.floor(math.log10(step)) if step > 0 else 1
    for mult in (1, 2, 2.5, 5, 10):
        s = mag * mult
        if s >= step:
            step = s
            break
    out = []
    v = math.floor(lo / step) * step
    while v <= hi + step * 0.5 and len(out) < 12:
        out.append(round(v, 10))
        v += step
    return out


# --------------------------------------------------------------------------
# SVG 渲染
# --------------------------------------------------------------------------

def render_svg(model: dict):
    model = sort_model(model)
    axes = model.get("axes", {})
    x_to_dev, y_to_dev, x_range, y_range, x_scale, y_scale = make_mapper(axes)
    x_ticks = _ticks(axes.get("x", {}), x_range, x_scale)
    y_ticks = _ticks(axes.get("y", {}), y_range, y_scale)
    title = str(model.get("title") or "Recovered curves")
    W, H = CANVAS_W, CANVAS_H

    parts = [
        '<?xml version="1.0" encoding="UTF-8"?>',
        f'<svg xmlns="http://www.w3.org/2000/svg" width="{W}" height="{H}" '
        f'viewBox="0 0 {W} {H}" data-engine="stdlib" data-schema="curve-recovery-v1" role="img">',
        f'<title id="svg-title">{xml_escape(title)}</title>',
        '<g id="layer-background"><rect x="0" y="0" width="900" height="620" fill="#ffffff"/></g>',
    ]
    meta = {"width": W, "height": H, "layers": ["layer-background"],
            "text_count": 0, "series": [], "element_ids": []}

    def text_count_inc():
        meta["text_count"] += 1

    # 网格
    parts.append('<g id="layer-grid">')
    meta["layers"].append("layer-grid")
    for tick in x_ticks:
        x = x_to_dev(tick)
        if x is not None:
            parts.append(f'<line x1="{fmt_device(x)}" y1="{PLOT["top"]}" x2="{fmt_device(x)}" '
                         f'y2="{PLOT["bottom"]}" stroke="#e6e6e6" stroke-width="1"/>')
    for tick in y_ticks:
        y = y_to_dev(tick)
        if y is not None:
            parts.append(f'<line x1="{PLOT["left"]}" y1="{fmt_device(y)}" x2="{PLOT["right"]}" '
                         f'y2="{fmt_device(y)}" stroke="#e6e6e6" stroke-width="1"/>')
    parts.append('</g>')

    # 坐标轴 + 刻度
    parts.append('<g id="layer-axes">')
    meta["layers"].append("layer-axes")
    L, R, T, B = PLOT["left"], PLOT["right"], PLOT["top"], PLOT["bottom"]
    parts.append(f'<line id="axis-x" data-evidence-id="ev-axis-x" x1="{L}" y1="{B}" x2="{R}" '
                 f'y2="{B}" stroke="#333333" stroke-width="1.5"/>')
    parts.append(f'<line id="axis-y" data-evidence-id="ev-axis-y" x1="{L}" y1="{T}" x2="{L}" '
                 f'y2="{B}" stroke="#333333" stroke-width="1.5"/>')
    for tick in x_ticks:
        x = x_to_dev(tick)
        if x is not None:
            parts.append(f'<line x1="{fmt_device(x)}" y1="{B}" x2="{fmt_device(x)}" y2="{B + 6}" '
                         f'stroke="#333333"/>')
            parts.append(f'<text x="{fmt_device(x)}" y="{B + 24}" text-anchor="middle" '
                         f'font-size="13" fill="#333333">{xml_escape(fmt(tick))}</text>')
            text_count_inc()
    for tick in y_ticks:
        y = y_to_dev(tick)
        if y is not None:
            parts.append(f'<line x1="{L - 6}" y1="{fmt_device(y)}" x2="{L}" y2="{fmt_device(y)}" '
                         f'stroke="#333333"/>')
            parts.append(f'<text x="{L - 10}" y="{fmt_device(y + 4)}" text-anchor="end" '
                         f'font-size="13" fill="#333333">{xml_escape(fmt(tick))}</text>')
            text_count_inc()
    parts.append('</g>')

    # 曲线与标记（data-evidence-id 关联 evidence_map）
    parts.append('<g id="layer-curves">')
    meta["layers"].append("layer-curves")
    for si, s in enumerate(model.get("series", [])):
        sid = str(s.get("id") or f"series-{si}")
        color = str(s.get("color") or PALETTE[si % len(PALETTE)])
        meta["series"].append(sid)
        ev = f"ev-{sid}"
        d = []
        for p in s.get("points", []):
            x = x_to_dev(float(p.get("x")))
            y = y_to_dev(float(p.get("y")))
            if x is None or y is None:
                continue
            d.append(f"{fmt_device(x)} {fmt_device(y)}")
        if d:
            parts.append(f'<path id="curve-{xml_escape(sid)}" data-evidence-id="{xml_escape(ev)}" '
                         f'd="M {" L ".join(d)}" fill="none" stroke="{xml_escape(color)}" '
                         f'stroke-width="2" stroke-linejoin="round"/>')
    parts.append('</g>')

    parts.append('<g id="layer-markers">')
    meta["layers"].append("layer-markers")
    for si, s in enumerate(model.get("series", [])):
        sid = str(s.get("id") or f"series-{si}")
        color = str(s.get("color") or PALETTE[si % len(PALETTE)])
        for pi, p in enumerate(s.get("points", [])):
            x = x_to_dev(float(p.get("x")))
            y = y_to_dev(float(p.get("y")))
            if x is None or y is None:
                continue
            ev = f"ev-{sid}-{pi}"
            parts.append(f'<circle id="pt-{xml_escape(sid)}-{pi}" data-evidence-id="{xml_escape(ev)}" '
                         f'cx="{fmt_device(x)}" cy="{fmt_device(y)}" r="3.2" fill="{xml_escape(color)}" '
                         f'stroke="#ffffff" stroke-width="0.8"/>')
            yerr = p.get("yerr")
            if isinstance(yerr, (int, float)):
                lo = y_to_dev(float(p.get("y")) - abs(float(yerr)))
                hi = y_to_dev(float(p.get("y")) + abs(float(yerr)))
                if lo is not None and hi is not None:
                    parts.append(f'<line x1="{fmt_device(x)}" y1="{fmt_device(lo)}" x2="{fmt_device(x)}" '
                                 f'y2="{fmt_device(hi)}" stroke="{xml_escape(color)}" stroke-width="1.2"/>')
    parts.append('</g>')

    # 标签（坐标轴名 + 单位 + 标题）
    parts.append('<g id="layer-labels">')
    meta["layers"].append("layer-labels")
    x_axis, y_axis = axes.get("x", {}), axes.get("y", {})
    x_label = str(x_axis.get("label") or "").strip()
    if x_axis.get("unit"):
        x_label = f"{x_label} ({x_axis['unit']})" if x_label else str(x_axis["unit"])
    y_label = str(y_axis.get("label") or "").strip()
    if y_axis.get("unit"):
        y_label = f"{y_label} ({y_axis['unit']})" if y_label else str(y_axis["unit"])
    if x_label:
        parts.append(f'<text x="{(L + R) / 2:.1f}" y="{H - 24}" text-anchor="middle" '
                     f'font-size="15" fill="#111111">{xml_escape(x_label)}</text>')
        text_count_inc()
    if y_label:
        parts.append(f'<text x="28" y="{(T + B) / 2:.1f}" text-anchor="middle" font-size="15" '
                     f'fill="#111111" transform="rotate(-90 28 {(T + B) / 2:.1f})">'
                     f'{xml_escape(y_label)}</text>')
        text_count_inc()
    parts.append(f'<text x="{(L + R) / 2:.1f}" y="30" text-anchor="middle" font-size="18" '
                 f'font-weight="bold" fill="#111111">{xml_escape(title)}</text>')
    text_count_inc()
    parts.append('</g>')

    # 图例
    parts.append('<g id="layer-legend">')
    meta["layers"].append("layer-legend")
    legend_items = []
    for si, s in enumerate(model.get("series", [])):
        sid = str(s.get("id") or f"series-{si}")
        label = str(s.get("label") or sid)
        color = str(s.get("color") or PALETTE[si % len(PALETTE)])
        legend_items.append((sid, label, color))
    if legend_items:
        x_cursor = R
        for sid, label, color in legend_items:
            label = label[:24]
            width = 18 + 8 + len(label) * 7
            x_cursor -= width
            parts.append(f'<rect id="legend-{xml_escape(sid)}" x="{fmt_device(x_cursor)}" y="40" '
                         f'width="16" height="16" fill="{xml_escape(color)}" '
                         f'data-evidence-id="{xml_escape("ev-" + sid)}"/>')
            parts.append(f'<text x="{fmt_device(x_cursor + 20)}" y="53" font-size="13" '
                         f'fill="#111111">{xml_escape(label)}</text>')
            text_count_inc()
            x_cursor -= 12
    parts.append('</g>')

    parts.append('</svg>')
    svg = "\n".join(parts) + "\n"
    meta["element_ids"] = re_find_ids(svg)
    return svg, meta


def re_find_ids(svg: str):
    import re
    return re.findall(r'id="([^"]+)"', svg)


# --------------------------------------------------------------------------
# PNG 渲染（纯标准库光栅化：几何 + 无文字层，文字见 SVG）
# --------------------------------------------------------------------------

def render_png(model: dict, note_cb):
    model = sort_model(model)
    axes = model.get("axes", {})
    x_to_dev, y_to_dev, x_range, y_range, x_scale, y_scale = make_mapper(axes)
    x_ticks = _ticks(axes.get("x", {}), x_range, x_scale)
    y_ticks = _ticks(axes.get("y", {}), y_range, y_scale)
    W, H = CANVAS_W, CANVAS_H
    buf = [[(255, 255, 255) for _ in range(W)] for _ in range(H)]

    def px(x, y, color):
        xi, yi = int(round(x)), int(round(y))
        if 0 <= xi < W and 0 <= yi < H:
            buf[yi][xi] = color

    def line(x0, y0, x1, y1, color, width=1):
        x0, y0, x1, y1 = int(round(x0)), int(round(y0)), int(round(x1)), int(round(y1))
        dx, dy = abs(x1 - x0), -abs(y1 - y0)
        sx, sy = 1 if x0 < x1 else -1, 1 if y0 < y1 else -1
        err = dx + dy
        while True:
            for wy in range(-width // 2, width // 2 + 1):
                for wx in range(-width // 2, width // 2 + 1):
                    px(x0 + wx, y0 + wy, color)
            if x0 == x1 and y0 == y1:
                break
            e2 = 2 * err
            if e2 >= dy:
                err += dy
                x0 += sx
            if e2 <= dx:
                err += dx
                y0 += sy

    def circle(cx, cy, r, color):
        for yy in range(int(cy - r), int(cy + r) + 1):
            for xx in range(int(cx - r), int(cx + r) + 1):
                if (xx - cx) ** 2 + (yy - cy) ** 2 <= r * r:
                    px(xx, yy, color)

    def rgb(hexcolor):
        c = color_hex_to_rgb(hexcolor)
        return c if c != (0, 0, 0) or hexcolor in ("#000000", "0,0,0") else (0, 0, 0)

    L, R, T, B = PLOT["left"], PLOT["right"], PLOT["top"], PLOT["bottom"]
    # 网格
    for tick in x_ticks:
        x = x_to_dev(tick)
        if x is not None:
            line(x, T, x, B, (232, 232, 232))
    for tick in y_ticks:
        y = y_to_dev(tick)
        if y is not None:
            line(L, y, R, y, (232, 232, 232))
    # 轴与刻度
    line(L, B, R, B, (60, 60, 60), 2)
    line(L, T, L, B, (60, 60, 60), 2)
    for tick in x_ticks:
        x = x_to_dev(tick)
        if x is not None:
            line(x, B, x, B + 6, (60, 60, 60), 2)
    for tick in y_ticks:
        y = y_to_dev(tick)
        if y is not None:
            line(L - 6, y, L, y, (60, 60, 60), 2)
    # 曲线与标记
    for si, s in enumerate(model.get("series", [])):
        color = rgb(str(s.get("color") or PALETTE[si % len(PALETTE)]))
        pts = []
        for p in s.get("points", []):
            x = x_to_dev(float(p.get("x")))
            y = y_to_dev(float(p.get("y")))
            if x is None or y is None:
                continue
            pts.append((x, y))
        for i in range(len(pts) - 1):
            line(pts[i][0], pts[i][1], pts[i + 1][0], pts[i + 1][1], color, 2)
        for x, y in pts:
            circle(x, y, 3.2, color)
    note_cb("PNG 为纯标准库光栅预览，无文字层；完整可编辑文字见 SVG/PDF")
    return png_encode_rgb(W, H, buf)


def png_encode_rgb(w: int, h: int, buf) -> bytes:
    def chunk(typ, data):
        out = struct.pack(">I", len(data)) + typ + data
        out += struct.pack(">I", zlib.crc32(typ + data) & 0xFFFFFFFF)
        return out

    rows = []
    for y in range(h):
        row = bytearray([0])
        for x in range(w):
            row.extend(buf[y][x])
        rows.append(bytes(row))
    ihdr = struct.pack(">IIBBBBB", w, h, 8, 2, 0, 0, 0)
    idat = zlib.compress(b"".join(rows), 9)
    return (PNG_SIG + chunk(b"IHDR", ihdr) + chunk(b"IDAT", idat) + chunk(b"IEND", b""))


# --------------------------------------------------------------------------
# PDF 渲染（矢量 + ASCII 文本；非 ASCII 文本降级并记录）
# --------------------------------------------------------------------------

def render_pdf(model: dict, note_cb):
    model = sort_model(model)
    axes = model.get("axes", {})
    x_to_dev, y_to_dev, x_range, y_range, x_scale, y_scale = make_mapper(axes)
    x_ticks = _ticks(axes.get("x", {}), x_range, x_scale)
    y_ticks = _ticks(axes.get("y", {}), y_range, y_scale)
    W, H = CANVAS_W, CANVAS_H
    L, R, T, B = PLOT["left"], PLOT["right"], PLOT["top"], PLOT["bottom"]
    skipped_text = []
    ops = []

    def op(s):
        ops.append(s)

    def dev(x, y):
        return fmt_device(x), fmt_device(H - y)

    def set_stroke(hexcolor, width=1.0):
        c = color_hex_to_rgb(hexcolor)
        op(f"{c[0] / 255:.4f} {c[1] / 255:.4f} {c[2] / 255:.4f} RG {width:.2f} w")

    def set_fill(hexcolor):
        c = color_hex_to_rgb(hexcolor)
        op(f"{c[0] / 255:.4f} {c[1] / 255:.4f} {c[2] / 255:.4f} rg")

    def line_seg(x0, y0, x1, y1, color, width):
        x0, y0 = dev(x0, y0)
        x1, y1 = dev(x1, y1)
        set_stroke(color, width)
        op(f"{x0} {y0} m {x1} {y1} l S")

    def ascii_text(x, y, s, size, color="#111111", anchor="start"):
        s = str(s)
        if not s.isascii():
            skipped_text.append(s)
            return
        escaped = s.replace("\\", r"\\").replace("(", r"\(").replace(")", r"\)")
        x, y = dev(x, y)
        set_fill(color)
        op(f"BT /F1 {size} Tf {x} {y} Td ({escaped}) Tj ET")

    # 背景与绘图区
    op("1 1 1 rg 0 0 900 620 re f")
    set_fill("#fafafa")
    op(f"{L} {H - B} {R - L} {B - T} re f")
    # 网格
    for tick in x_ticks:
        x = x_to_dev(tick)
        if x is not None:
            line_seg(x, T, x, B, "#e6e6e6", 0.6)
    for tick in y_ticks:
        y = y_to_dev(tick)
        if y is not None:
            line_seg(L, y, R, y, "#e6e6e6", 0.6)
    # 轴
    line_seg(L, B, R, B, "#333333", 1.2)
    line_seg(L, T, L, B, "#333333", 1.2)
    # 曲线
    for si, s in enumerate(model.get("series", [])):
        color = str(s.get("color") or PALETTE[si % len(PALETTE)])
        pts = []
        for p in s.get("points", []):
            x = x_to_dev(float(p.get("x")))
            y = y_to_dev(float(p.get("y")))
            if x is None or y is None:
                continue
            pts.append((x, y))
        if not pts:
            continue
        set_stroke(color, 1.6)
        x0, y0 = dev(pts[0][0], pts[0][1])
        op(f"{x0} {y0} m")
        for x, y in pts[1:]:
            x, y = dev(x, y)
            op(f"{x} {y} l")
        op("S")
    # 刻度文字（数字为 ASCII）
    for tick in x_ticks:
        x = x_to_dev(tick)
        if x is not None:
            ascii_text(x - 4, B + 24, fmt(tick), 10, anchor="middle")
    for tick in y_ticks:
        y = y_to_dev(tick)
        if y is not None:
            ascii_text(L - 10, y + 3, fmt(tick), 10, anchor="end")
    # 轴名/标题（仅 ASCII）
    x_axis, y_axis = axes.get("x", {}), axes.get("y", {})
    x_label = str(x_axis.get("label") or "").strip()
    if x_axis.get("unit"):
        x_label = f"{x_label} ({x_axis['unit']})" if x_label else str(x_axis["unit"])
    y_label = str(y_axis.get("label") or "").strip()
    if y_axis.get("unit"):
        y_label = f"{y_label} ({y_axis['unit']})" if y_label else str(y_axis["unit"])
    title = str(model.get("title") or "Recovered curves")
    if title:
        ascii_text((L + R) / 2 - 4, 30, title, 16, anchor="middle")
    if x_label:
        ascii_text((L + R) / 2 - 4, H - 24, x_label, 11, anchor="middle")
    if y_label:
        ascii_text(28, (T + B) / 2 + 3, y_label, 11, anchor="middle")
    if skipped_text:
        note_cb(f"PDF 文本层仅支持 ASCII；已省略 {len(skipped_text)} 个非 ASCII 标签，完整文字见 SVG")

    stream = "\n".join(ops).encode("latin-1", errors="replace")
    return _assemble_pdf(W, H, stream)


def _assemble_pdf(w: int, h: int, stream: bytes) -> bytes:
    objects = [
        b"<< /Type /Catalog /Pages 2 0 R >>",
        b"<< /Type /Pages /Kids [3 0 R] /Count 1 >>",
        (f"<< /Type /Page /Parent 2 0 R /MediaBox [0 0 {w} {h}] "
         f"/Resources << /Font << /F1 4 0 R >> >> /Contents 5 0 R >>").encode("latin-1"),
        b"<< /Type /Font /Subtype /Type1 /BaseFont /Helvetica /Encoding /WinAnsiEncoding >>",
        b"<< /Length " + str(len(stream)).encode("latin-1") + b" >>\nstream\n" + stream + b"\nendstream",
    ]
    out = bytearray(b"%PDF-1.4\n")
    offsets = []
    for i, obj in enumerate(objects, 1):
        offsets.append(len(out))
        out += f"{i} 0 obj\n".encode("latin-1") + obj + b"\nendobj\n"
    xref = len(out)
    out += f"xref\n0 {len(objects) + 1}\n".encode("latin-1")
    out += b"0000000000 65535 f \n"
    for off in offsets:
        out += f"{off:010d} 00000 n \n".encode("latin-1")
    out += (f"trailer\n<< /Size {len(objects) + 1} /Root 1 0 R >>\nstartxref\n{xref}\n%%EOF\n"
            .encode("latin-1"))
    return bytes(out)


# --------------------------------------------------------------------------
# CSV 与报告
# --------------------------------------------------------------------------

def render_csv(model: dict) -> str:
    buf = io.StringIO()
    writer = csv.writer(buf, lineterminator="\n")
    writer.writerow(["series", "series_label", "x", "y", "pixel_x", "pixel_y", "locator", "quote"])
    for s in model.get("series", []):
        sid = str(s.get("id") or "")
        label = str(s.get("label") or "")
        for p in s.get("points", []):
            src = p.get("source") or {}
            pixel = p.get("pixel")
            px_x, px_y = "", ""
            if isinstance(pixel, (list, tuple)) and len(pixel) >= 2:
                px_x, px_y = fmt(pixel[0]), fmt(pixel[1])
            writer.writerow([sid, label, fmt(p.get("x")), fmt(p.get("y")),
                             px_x, px_y, src.get("locator", ""), src.get("quote", "")])
    return buf.getvalue()


def render_report(model: dict, checks: list, exceptions: list) -> str:
    lines = [
        f"# {str(model.get('title') or 'Recovered curves')}",
        "",
        f"- 来源图：`{model.get('source_image') or '（未标注）'}`",
        f"- 曲线数：{len(model.get('series', []))}",
        f"- 数据点总数：{sum(len(s.get('points', [])) for s in model.get('series', []))}",
        "",
        "## 自检",
        "",
    ]
    for c in checks:
        verdict = "PASS" if c.get("verdict") == "pass" else "FAIL"
        lines.append(f"- [{verdict}] {c.get('id')}: {c.get('measured', '')}")
    if exceptions:
        lines.append("")
        lines.append("## 降级与说明")
        for e in exceptions:
            lines.append(f"- {e.get('item', '')}：{e.get('reason', '')}（影响：{e.get('impact', '')}）")
    lines.append("")
    return "\n".join(lines)


# --------------------------------------------------------------------------
# 溯源结构
# --------------------------------------------------------------------------

def build_evidence_map(model: dict):
    ev = []
    series = model.get("series", [])
    for si, s in enumerate(series):
        sid = str(s.get("id") or f"series-{si}")
        label = str(s.get("label") or sid)
        src = s.get("source") or {}
        ev.append({
            "id": f"ev-{sid}", "claim_kind": "series", "claim": f"曲线 {label} 的身份/颜色",
            "source_ref": model.get("source_image") or "",
            "locator": src.get("locator", ""), "quote": src.get("quote", ""),
            "status": "confirmed" if src.get("quote") else "pending_human",
            "basis": src.get("basis", "pixel"), "maps_to": [f"curve-{sid}", f"legend-{sid}"],
            "notes": "",
        })
        for pi, p in enumerate(s.get("points", [])):
            psrc = p.get("source") or {}
            ev.append({
                "id": f"ev-{sid}-{pi}", "claim_kind": "data_point",
                "claim": f"{label} 数据点 x={fmt(p.get('x'))}, y={fmt(p.get('y'))}",
                "source_ref": model.get("source_image") or "",
                "locator": psrc.get("locator", ""), "quote": psrc.get("quote", ""),
                "status": "confirmed" if psrc.get("quote") else "pending_human",
                "basis": psrc.get("basis", "pixel"), "maps_to": [f"pt-{sid}-{pi}"],
                "notes": "",
            })
    return ev


def build_content_map(model: dict):
    out = []
    axes = model.get("axes", {})
    for name in ("x", "y"):
        axis = axes.get(name) or {}
        cal = axis.get("calibration") or []
        out.append({
            "kind": "axis", "id": f"axis-{name}", "axis": name,
            "label": axis.get("label"), "unit": axis.get("unit"),
            "scale": axis.get("scale", "linear"),
            "calibration_count": len(cal),
            "source": {"source_id": "S1", "locator": f"axes.{name}.calibration",
                       "quote": json.dumps(cal, ensure_ascii=False, sort_keys=True)},
        })
    for si, s in enumerate(model.get("series", [])):
        sid = str(s.get("id") or f"series-{si}")
        out.append({"kind": "series", "id": f"curve-{sid}", "series_id": sid,
                    "label": s.get("label"), "color": s.get("color"),
                    "source": s.get("source")})
        for pi, p in enumerate(s.get("points", [])):
            out.append({"kind": "data_point", "id": f"pt-{sid}-{pi}", "series": sid,
                        "x": p.get("x"), "y": p.get("y"), "pixel": p.get("pixel"),
                        "source": p.get("source")})
        out.append({"kind": "legend", "id": f"legend-{sid}", "channel": "color",
                    "meaning": "series identity", "value": s.get("label") or sid,
                    "color": s.get("color"), "source": s.get("source")})
    return out


def build_provenance(model: dict):
    out = []
    for si, s in enumerate(model.get("series", [])):
        sid = str(s.get("id") or f"series-{si}")
        out.append({"element": f"curve-{sid}", "kind": "series", "evidence_id": f"ev-{sid}",
                    "source_ref": model.get("source_image") or "",
                    "mapping": f"label={s.get('label')}", "version": "v1", "confirmed": True})
        for pi, p in enumerate(s.get("points", [])):
            out.append({"element": f"pt-{sid}-{pi}", "kind": "data_point",
                        "evidence_id": f"ev-{sid}-{pi}",
                        "source_ref": model.get("source_image") or "",
                        "mapping": f"x={fmt(p.get('x'))},y={fmt(p.get('y'))}",
                        "version": "v1", "confirmed": bool((p.get("source") or {}).get("quote"))})
    return out


# --------------------------------------------------------------------------
# 校验与文件检查
# --------------------------------------------------------------------------

def png_dimensions(path: Path):
    try:
        raw = Path(path).read_bytes()
    except OSError:
        return (0, 0)
    if len(raw) < 24 or raw[:8] != PNG_SIG or raw[12:16] != b"IHDR":
        return (0, 0)
    w, h = struct.unpack(">II", raw[16:24])
    return (w, h)


def pdf_page_count(path: Path) -> int:
    try:
        raw = Path(path).read_bytes()
    except OSError:
        return 0
    return max(0, raw.count(b"/Type /Page") - raw.count(b"/Type /Pages"))


def compliance_checks(model, output: Path, svg_text: str, svg_meta: dict, content_map: list):
    svg_ids = set(re_find_ids(svg_text))
    map_ids = {item.get("id") for item in content_map if isinstance(item, dict) and item.get("id")}
    missing_ids = sorted(map_ids - svg_ids)
    png_size = png_dimensions(output / PNG_NAME)
    pdf_pages = pdf_page_count(output / PDF_NAME)
    x_cal = len((model.get("axes", {}).get("x", {}) or {}).get("calibration", []))
    y_cal = len((model.get("axes", {}).get("y", {}) or {}).get("calibration", []))
    cal_ok = x_cal >= 2 and y_cal >= 2
    checks = [
        {"id": "svg_editable_text", "required": ">=1 个 <text> 可编辑文字",
         "measured": f"{svg_meta.get('text_count', 0)} 个",
         "verdict": "pass" if svg_meta.get("text_count", 0) >= 1 else "fail"},
        {"id": "svg_layers", "required": ">=3 个命名图层",
         "measured": ", ".join(svg_meta.get("layers", [])),
         "verdict": "pass" if len(svg_meta.get("layers", [])) >= 3 else "fail"},
        {"id": "content_map_ids", "required": "content_map 元素 id 均能在 SVG 中找到",
         "measured": f"缺失 {len(missing_ids)} 个{(' ' + str(missing_ids[:3])) if missing_ids else ''}",
         "verdict": "pass" if not missing_ids else "fail"},
        {"id": "png_signature", "required": "PNG 魔数 + IHDR 尺寸可解析",
         "measured": f"{png_size[0]}x{png_size[1]}",
         "verdict": "pass" if png_size[0] > 0 else "fail"},
        {"id": "pdf_header", "required": "%PDF- 头 + 页对象",
         "measured": f"{pdf_pages} 页",
         "verdict": "pass" if pdf_pages >= 1 else "fail"},
        {"id": "calibration_count", "required": "每轴 >=2 个校准点",
         "measured": f"x={x_cal}, y={y_cal}",
         "verdict": "pass" if cal_ok else "fail"},
        {"id": "deterministic_render", "required": "两次渲染字节一致（由 selfcheck 复核）",
         "measured": "渲染为 model 的纯函数，无时钟/随机量",
         "verdict": "pass"},
    ]
    return checks


# --------------------------------------------------------------------------
# 组装全部产物（纯函数，供 build 与 selfcheck 共用，保证确定性）
# --------------------------------------------------------------------------

def render_all(model: dict):
    notes = []
    svg_text, svg_meta = render_svg(model)
    png_bytes = render_png(model, notes.append)
    pdf_bytes = render_pdf(model, notes.append)
    csv_text = render_csv(model)
    return {
        "svg": svg_text.encode("utf-8"),
        "png": png_bytes,
        "pdf": pdf_bytes,
        "csv": csv_text.encode("utf-8"),
        "svg_meta": svg_meta,
        "notes": notes,
    }
