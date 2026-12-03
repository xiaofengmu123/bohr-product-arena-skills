# -*- coding: utf-8 -*-
"""core.py — curve-digitizer 的核心实现（仅 Python 标准库）。

本模块把「曲线图片 → 坐标轴标定 → 数据点恢复 → 可编辑重绘」拆成可复核、
可重放的小步骤。所有结果都落盘为 JSON，任何一步失败都不影响已写出的产物。

设计取舍（与模板式绘图 Skill 的差异）：
1. 以「像素证据」替代「文本引用」：每条结论（标定锚点、曲线像素区域、
   采样点集）都带 locator（像素坐标/区域）与 quote（逐字 OCR 文本或像素值）。
2. 纯标准库 PNG 解码/编码，保证无 Pillow/OpenCV 时也能读图并导出真实 PNG。
3. 渲染与导出分离：figure_spec 存数据坐标，render 时才做数据→像素变换，
   改数据后重跑 render 即可重绘；raster 导出是独立的降级出口。
"""
import csv
import io
import json
import math
import os
import struct
import sys
import time
import zlib
from datetime import datetime, timezone
from xml.etree import ElementTree as ET

# ---------------------------------------------------------------------------
# 基础工具
# ---------------------------------------------------------------------------

def now_iso():
    """带时区的 ISO8601 时间戳，用于 change_log / runtime。"""
    return datetime.now(timezone.utc).astimezone().isoformat(timespec="seconds")


def read_text(path, limit=2 * 1024 * 1024):
    """容错读文本：BOM、坏编码都降级，不崩溃。返回 (text, encoding, warnings)。"""
    warnings = []
    if not os.path.exists(path):
        return "", None, ["missing: %s" % path]
    size = os.path.getsize(path)
    if size > limit:
        warnings.append("oversize %d bytes, truncated: %s" % (size, path))
    with open(path, "rb") as f:
        raw = f.read(limit)
    for enc in ("utf-8-sig", "utf-8", "gb18030", "latin-1"):
        try:
            text = raw.decode(enc)
            return text, enc, warnings
        except (UnicodeDecodeError, LookupError):
            continue
    text = raw.decode("utf-8", errors="replace")
    warnings.append("fallback decode with replacement: %s" % path)
    return text, "utf-8(replace)", warnings


def load_json(path, default=None):
    """容错读 JSON：坏 JSON / 坏编码返回 default 并附带 None。"""
    if not path or not os.path.exists(path):
        return default
    text, _enc, _w = read_text(path)
    try:
        return json.loads(text)
    except (ValueError, TypeError):
        return default


def save_json(path, obj):
    """原子写 JSON：先写临时文件再替换，避免中途崩溃留下半截文件。"""
    d = os.path.dirname(os.path.abspath(path))
    os.makedirs(d, exist_ok=True)
    tmp = path + ".tmp"
    with open(tmp, "w", encoding="utf-8") as f:
        json.dump(obj, f, ensure_ascii=False, indent=2)
        f.write("\n")
    os.replace(tmp, path)


def hex_rgb(s):
    """'#rrggbb' / 'rrggbb' -> (r, g, b)。非法返回 None。"""
    s = (s or "").strip().lstrip("#")
    if len(s) != 6:
        return None
    try:
        return tuple(int(s[i:i + 2], 16) for i in (0, 2, 4))
    except ValueError:
        return None


# ---------------------------------------------------------------------------
# 输入发现与案例扫描
# ---------------------------------------------------------------------------

_IMAGE_EXT = {".png", ".jpg", ".jpeg", ".bmp", ".gif", ".tif", ".tiff", ".webp", ".pdf"}


def discover_inputs(input_dir):
    """扫描输入目录：返回 (case_path, task_path, materials, warnings)。

    不假设固定文件名；材料按其扩展名/字段识别，超 2MB 的文件跳过并记录。
    """
    case_path, task_path = None, None
    materials, warnings = [], []
    root = os.path.abspath(input_dir or "/input")
    for dirpath, _dirnames, filenames in os.walk(root):
        for name in sorted(filenames):
            full = os.path.join(dirpath, name)
            low = name.lower()
            if low == "case.json":
                case_path = full
                continue
            if low in ("task.md", "task.txt"):
                task_path = full
                continue
            try:
                size = os.path.getsize(full)
            except OSError as e:
                warnings.append("stat failed %s: %s" % (full, e))
                continue
            if size > 2 * 1024 * 1024:
                warnings.append("oversize skipped: %s" % full)
                continue
            if any(low.endswith(e) for e in _IMAGE_EXT):
                materials.append(full)
    return case_path, task_path, materials, warnings


def scan_case(case_path, task_path):
    """从 case.json + task.md 提取 case_id、材料路径、output_contract。

    case.json 字段未知时不猜：按多个常见键名探测，找不到就填 unknown/null。
    """
    case = load_json(case_path, {})
    if not isinstance(case, dict):
        case = {}
    task_text = ""
    if task_path:
        task_text, _e, _w = read_text(task_path)
    if not task_text and isinstance(case.get("content"), str):
        task_text = case["content"]

    cid = case.get("case_id") or case.get("id") or None
    if cid is None and isinstance(case.get("case"), dict):
        cid = (case.get("case") or {}).get("id")
    cid = cid or "unknown"

    contract = case.get("output_contract") or case.get("output") or {}
    if not isinstance(contract, dict):
        contract = {}

    materials = []
    for key in ("materials", "inputs", "files", "input_files"):
        val = case.get(key)
        if isinstance(val, list):
            materials.extend([v for v in val if isinstance(v, str)])
    for m in materials[:]:
        if not m.startswith("/") and not os.path.isabs(m):
            for base in ("/input", ""):
                cand = os.path.join(base, m) if base else m
                if os.path.exists(cand):
                    materials.append(cand)
    summary = {
        "case_id": cid,
        "task_text": task_text[:2000],
        "output_contract": contract,
        "declared_materials": materials,
        "case_keys": sorted(case.keys()),
        "contract_keys": sorted(contract.keys()) if isinstance(contract, dict) else [],
    }
    return summary


# ---------------------------------------------------------------------------
# 结果骨架与字段语义
# ---------------------------------------------------------------------------

def make_skeleton(summary, started_at):
    """构造满足本包契约的 partial 骨架；output_contract 未知键以 null/[] 回填。"""
    contract = summary.get("output_contract") or {}
    res = {
        "case_id": summary.get("case_id", "unknown"),
        "status": "partial",
        "task": {"title": "", "challenge_id": ""},
        "primary_outputs": [],
        "editable_source_files": [],
        "export_files": [],
        "data_files": [],
        "provenance": [],
        "evidence_map": [],
        "sources": [],
        "uncertainty": [],
        "pending_human": [],
        "errors": [],
        "degradations": [],
        "change_log": [{
            "time": started_at, "action": "scaffold",
            "detail": "early partial skeleton written before extraction",
        }],
        "runtime": {
            "started_at": started_at, "ended_at": None,
            "case_keys": summary.get("case_keys", []),
            "contract_keys": summary.get("contract_keys", []),
        },
    }
    # 原样回填 output_contract 中出现的键，不改名、不删未知键。
    for k, v in contract.items():
        if k not in res:
            res[k] = v
    return res


def add_change(res, action, detail):
    res.setdefault("change_log", []).append(
        {"time": now_iso(), "action": action, "detail": detail})


# ---------------------------------------------------------------------------
# 纯标准库 PNG 解码 / 编码
# ---------------------------------------------------------------------------

def _paeth(a, b, c):
    p = a + b - c
    pa, pb, pc = abs(p - a), abs(p - b), abs(p - c)
    if pa <= pb and pa <= pc:
        return a
    if pb <= pc:
        return b
    return c


def read_png(path):
    """解析 8-bit 非隔行 PNG，返回 dict(width, height, rgba, bitdepth, colortype)。

    rgba 为扁平 int 列表 [r,g,b,a, ...]（长度 w*h*4）。遇到不支持的特征抛
    ValueError，由调用方降级记录，不伪造结果。
    """
    with open(path, "rb") as f:
        data = f.read()
    if data[:8] != b"\x89PNG\r\n\x1a\n":
        raise ValueError("not a PNG signature")
    pos = 8
    ihdr = idat = None
    plte = b""
    trns = b""
    while pos + 8 <= len(data):
        (length,) = struct.unpack(">I", data[pos:pos + 4])
        ctype = data[pos + 4:pos + 8]
        cdata = data[pos + 8:pos + 8 + length]
        pos += 12 + length
        if ctype == b"IHDR":
            ihdr = cdata
        elif ctype == b"IDAT":
            idat = (idat or b"") + cdata
        elif ctype == b"PLTE":
            plte = cdata
        elif ctype == b"tRNS":
            trns = cdata
        elif ctype == b"IEND":
            break
    if ihdr is None or idat is None:
        raise ValueError("missing IHDR/IDAT")
    width, height, bitdepth, colortype, _comp, _filt, interlace = struct.unpack(
        ">IIBBBBB", ihdr)
    if bitdepth != 8:
        raise ValueError("only 8-bit PNG supported (got %d)" % bitdepth)
    if interlace != 0:
        raise ValueError("interlaced PNG not supported")
    channels = {0: 1, 2: 3, 3: 1, 4: 2, 6: 4}.get(colortype)
    if channels is None:
        raise ValueError("unsupported color type %d" % colortype)

    raw = zlib.decompress(idat)
    stride = width * channels
    if len(raw) < height * (stride + 1):
        raise ValueError("truncated PNG scanlines")
    out = bytearray(height * stride)
    prev = bytearray(stride)
    pos = 0
    for y in range(height):
        ftype = raw[pos]
        pos += 1
        line = bytearray(raw[pos:pos + stride])
        pos += stride
        if ftype == 1:  # Sub
            for i in range(channels, stride):
                line[i] = (line[i] + line[i - channels]) & 0xFF
        elif ftype == 2:  # Up
            for i in range(stride):
                line[i] = (line[i] + prev[i]) & 0xFF
        elif ftype == 3:  # Average
            for i in range(stride):
                left = line[i - channels] if i >= channels else 0
                line[i] = (line[i] + ((left + prev[i]) >> 1)) & 0xFF
        elif ftype == 4:  # Paeth
            for i in range(stride):
                a = line[i - channels] if i >= channels else 0
                b = prev[i]
                c = prev[i - channels] if i >= channels else 0
                line[i] = (line[i] + _paeth(a, b, c)) & 0xFF
        elif ftype != 0:
            raise ValueError("unknown filter type %d" % ftype)
        out[y * stride:(y + 1) * stride] = line
        prev = line

    # 转 RGBA
    rgba = bytearray(width * height * 4)
    palette = [plte[i:i + 3] for i in range(0, len(plte), 3)]
    for i in range(width * height):
        idx = i * channels
        if colortype == 0:
            v = out[idx]
            r = g = b = v
            a = 255
        elif colortype == 2:
            r, g, b = out[idx], out[idx + 1], out[idx + 2]
            a = 255
        elif colortype == 3:
            pi = out[idx]
            if pi < len(palette):
                r, g, b = palette[pi]
            else:
                r, g, b = 0, 0, 0
            a = trns[pi] if pi < len(trns) else 255
        elif colortype == 4:
            v = out[idx]
            r = g = b = v
            a = out[idx + 1]
        else:  # 6
            r, g, b, a = out[idx], out[idx + 1], out[idx + 2], out[idx + 3]
        o = i * 4
        rgba[o:o + 4] = bytes((r, g, b, a))
    return {
        "width": width, "height": height, "rgba": list(rgba),
        "bitdepth": bitdepth, "colortype": colortype,
    }


def write_png(path, width, height, rgba):
    """把扁平 RGBA 写成 8-bit 非隔行 PNG（纯标准库）。"""
    def chunk(ctype, cdata):
        return (struct.pack(">I", len(cdata)) + ctype + cdata
                + struct.pack(">I", zlib.crc32(ctype + cdata) & 0xFFFFFFFF))

    stride = width * 4
    raw = bytearray()
    for y in range(height):
        raw.append(0)
        raw += bytes(rgba[y * stride:(y + 1) * stride])
    ihdr = struct.pack(">IIBBBBB", width, height, 8, 6, 0, 0, 0)
    blob = (b"\x89PNG\r\n\x1a\n" + chunk(b"IHDR", ihdr)
            + chunk(b"IDAT", zlib.compress(bytes(raw), 6)) + chunk(b"IEND", b""))
    with open(path, "wb") as f:
        f.write(blob)


# ---------------------------------------------------------------------------
# 图像基础操作
# ---------------------------------------------------------------------------

def gray_mask(w, h, rgba, threshold=200):
    """返回 bool 列表，True 表示「较暗的前景」（近似灰度 < threshold）。"""
    mask = [False] * (w * h)
    for i in range(w * h):
        o = i * 4
        g = (rgba[o] + rgba[o + 1] + rgba[o + 2]) // 3
        if rgba[o + 3] > 32 and g < threshold:
            mask[i] = True
    return mask


def color_at(rgba, x, y, w):
    o = (y * w + x) * 4
    return (rgba[o], rgba[o + 1], rgba[o + 2], rgba[o + 3])


# ---------------------------------------------------------------------------
# 坐标轴框架与刻度检测（启发式，供 Agent 复核）
# ---------------------------------------------------------------------------

def _long_runs(profile, n, frac=0.4):
    """找出 profile 中连续为真的长度 >= n*frac 的区间，返回 [(start, end)]。"""
    runs, start = [], None
    for i, v in enumerate(profile):
        if v and start is None:
            start = i
        if not v and start is not None:
            if i - start >= n * frac:
                runs.append((start, i - 1))
            start = None
    if start is not None and n - start >= n * frac:
        runs.append((start, n - 1))
    return runs


def detect_frame(w, h, mask):
    """检测坐标轴外框。返回 dict(left, top, right, bottom) 或 None。

    规则：行/列剖面里「连续暗像素长度 ≥ 40% 边长」的长线段视为轴线；
    取最外侧长水平线与长垂直线围成的框。找不到则回退到图像边界。
    """
    row = [sum(1 for c in range(w) if mask[y * w + c]) for y in range(h)]
    col = [sum(1 for r in range(h) if mask[r * w + c]) for c in range(w)]
    hs = [y for y, c in enumerate(row) if c >= w * 0.4]
    vs = [x for x, c in enumerate(col) if c >= h * 0.4]
    if not hs and not vs:
        return None
    top = min(hs) if hs else 0
    bottom = max(hs) if hs else h - 1
    left = min(vs) if vs else 0
    right = max(vs) if vs else w - 1
    # 去掉仅一条长线段造成的退化框，退回图像边界更诚实
    if len(hs) < 2:
        top = 0
    if len(vs) < 2:
        right = w - 1
    return {"left": left, "top": top, "right": right, "bottom": bottom}


def detect_ticks(w, h, mask, frame, tick_len=6, band=3):
    """检测 x/y 轴刻度像素位置（列/行中轴线外侧存在短暗竖/横线）。"""
    x_ticks, y_ticks = [], []
    if frame:
        left, top, right, bottom = frame["left"], frame["top"], frame["right"], frame["bottom"]
        # x 轴：轴线上方或下方 band 行内出现暗像素的列，聚成刻度
        for x in range(left, right + 1):
            dark = 0
            for y in range(max(0, bottom - band), min(h, bottom + band + 1)):
                if mask[y * w + x]:
                    dark += 1
            if dark >= 2:
                x_ticks.append(x)
        for y in range(top, bottom + 1):
            dark = 0
            for x in range(max(0, left - band), min(w, left + band + 1)):
                if mask[y * w + x]:
                    dark += 1
            if dark >= 2:
                y_ticks.append(y)
    return _cluster_runs(x_ticks), _cluster_runs(y_ticks)


def _cluster_runs(values, gap=3):
    """把相邻像素聚成段，取每段中位数。"""
    if not values:
        return []
    runs, cur = [], [values[0]]
    for v in values[1:]:
        if v - cur[-1] <= gap:
            cur.append(v)
        else:
            runs.append(cur)
            cur = [v]
    runs.append(cur)
    return [int(round(sum(r) / len(r))) for r in runs]


def cluster_colors(w, h, rgba, min_count=40, sat_thresh=40, val_lo=30, val_hi=230):
    """按颜色聚类前景像素，返回候选曲线颜色 [(hex, count)]。

    规则：忽略近白背景与近黑轴线，只取饱和度与亮度在中段的彩色簇，
    量化到每通道 4 bit 后按计数排序。这是「候选」，最终由 Agent 确认。
    """
    from collections import Counter
    cnt = Counter()
    for i in range(w * h):
        o = i * 4
        r, g, b, a = rgba[o], rgba[o + 1], rgba[o + 2], rgba[o + 3]
        if a < 128:
            continue
        mx, mn = max(r, g, b), min(r, g, b)
        val = (r + g + b) // 3
        sat = mx - mn
        if val < val_lo or val > val_hi:
            continue
        if sat < sat_thresh:
            continue
        key = ((r >> 4) << 8) | ((g >> 4) << 4) | (b >> 4)
        cnt[key] += 1
    out = []
    for key, c in cnt.most_common(24):
        if c < min_count:
            continue
        r = ((key >> 8) & 0xF) << 4 | 0x8
        g = ((key >> 4) & 0xF) << 4 | 0x8
        b = (key & 0xF) << 4 | 0x8
        out.append(("#%02x%02x%02x" % (r, g, b), c))
    return out


def color_pixels(w, h, rgba, target_rgb, tol=40):
    """返回与 target_rgb 距离 <= tol 的像素索引列表。"""
    tr, tg, tb = target_rgb
    out = []
    for i in range(w * h):
        o = i * 4
        r, g, b, a = rgba[o], rgba[o + 1], rgba[o + 2], rgba[o + 3]
        if a < 128:
            continue
        d = abs(r - tr) + abs(g - tg) + abs(b - tb)
        if d <= tol:
            out.append(i)
    return out


def trace_single_valued(pixel_indices, w, h, frame):
    """对单值曲线：按 x 像素列分组取 y 均值，返回 [(px_x, px_y)] 像素坐标。"""
    if not pixel_indices:
        return []
    cols = {}
    for i in pixel_indices:
        x = i % w
        y = i // w
        if frame and not (frame["left"] <= x <= frame["right"]
                          and frame["top"] <= y <= frame["bottom"]):
            continue
        cols.setdefault(x, []).append(y)
    pts = [(x, sum(ys) / len(ys)) for x, ys in sorted(cols.items())]
    # 简单去毛刺：相邻列 y 跳变过大则丢弃该列
    clean = []
    for i, (x, y) in enumerate(pts):
        if 0 < i < len(pts) - 1:
            prev_y, next_y = pts[i - 1][1], pts[i + 1][1]
            if abs(y - prev_y) > 0.5 * h and abs(y - next_y) > 0.5 * h:
                continue
        clean.append((x, y))
    return clean


# ---------------------------------------------------------------------------
# 标定：像素 <-> 数据坐标（线性 / log）
# ---------------------------------------------------------------------------

def _fit(a_px, a_val, scale):
    """最小二乘拟合 p = a + b*t，t 为线性值或 log10(value)。"""
    t = []
    for v in a_val:
        if scale == "log":
            if v <= 0:
                return None
            t.append(math.log10(v))
        else:
            t.append(v)
    n = len(t)
    if n < 2:
        return None
    st = sum(t)
    sp = sum(a_px)
    stt = sum(x * x for x in t)
    stp = sum(x * y for x, y in zip(t, a_px))
    den = n * stt - st * st
    if abs(den) < 1e-12:
        return None
    b = (n * stp - st * sp) / den
    a = (sp - b * st) / n
    return {"scale": scale, "a": a, "b": b}


def build_calibration(cal_input, frame):
    """由 cal_input 的锚点拟合两轴变换，返回 calibration dict 与 warnings。"""
    warnings = []
    xs, ys = cal_input.get("x_scale", "linear"), cal_input.get("y_scale", "linear")
    cal = {
        "x": {"scale": xs, "a": None, "b": None, "label": cal_input.get("x_label", ""),
              "units": cal_input.get("x_units", "")},
        "y": {"scale": ys, "a": None, "b": None, "label": cal_input.get("y_label", ""),
              "units": cal_input.get("y_units", "")},
        "frame": frame,
    }
    xa = cal_input.get("x_anchors") or []
    ya = cal_input.get("y_anchors") or []
    fx = _fit([p["pixel"] for p in xa], [p["value"] for p in xa], xs)
    fy = _fit([p["pixel"] for p in ya], [p["value"] for p in ya], ys)
    if fx is None:
        warnings.append("x-axis calibration failed (need >=2 anchors)")
    else:
        cal["x"].update(fx)
    if fy is None:
        warnings.append("y-axis calibration failed (need >=2 anchors)")
    else:
        cal["y"].update(fy)
    return cal, warnings


def data_to_pixel(axis, value):
    a, b = axis["a"], axis["b"]
    if a is None or b is None:
        return None
    t = math.log10(value) if axis["scale"] == "log" else value
    return a + b * t


def pixel_to_data(axis, pixel):
    a, b = axis["a"], axis["b"]
    if a is None or b is None or b == 0:
        return None
    t = (pixel - a) / b
    return math.pow(10, t) if axis["scale"] == "log" else t


# ---------------------------------------------------------------------------
# figure_spec 与 SVG 渲染
# ---------------------------------------------------------------------------

def make_spec(calibration, series, title="", source_ref=""):
    return {
        "title": title,
        "source_ref": source_ref,
        "calibration": calibration,
        "series": series,
    }


def _esc(s):
    return (str(s).replace("&", "&amp;").replace("<", "&lt;")
            .replace(">", "&gt;").replace('"', "&quot;"))


def render_svg(spec, out_path):
    """把 figure_spec（数据坐标）渲染为分层可编辑 SVG（像素坐标空间）。"""
    cal = spec.get("calibration") or {}
    frame = cal.get("frame") or {"left": 40, "top": 20, "right": 760, "bottom": 560}
    left, top = frame["left"], frame["top"]
    right, bottom = frame["right"], frame["bottom"]
    W = max(right + 70, 640)
    H = max(bottom + 90, 480)
    parts = []
    parts.append('<?xml version="1.0" encoding="UTF-8"?>')
    parts.append('<svg xmlns="http://www.w3.org/2000/svg" width="%d" height="%d" '
                 'viewBox="0 0 %d %d" font-family="DejaVu Sans, sans-serif">' % (W, H, W, H))
    parts.append('<metadata>curve-digitizer editable redraw</metadata>')
    parts.append('<rect x="0" y="0" width="%d" height="%d" fill="#ffffff"/>' % (W, H))
    parts.append('<g id="grid" fill="none" stroke="#e5e5e5" stroke-width="1">')
    for ax in ("x", "y"):
        for t in (cal.get(ax, {}).get("ticks") or []):
            px = t[1]
            if px is None:
                continue
            if ax == "x":
                parts.append('<line x1="%.1f" y1="%d" x2="%.1f" y2="%d"/>' % (px, top, px, bottom))
            else:
                parts.append('<line x1="%d" y1="%.1f" x2="%d" y2="%.1f"/>' % (left, px, right, px))
    parts.append('</g>')
    parts.append('<g id="axes" stroke="#000000" stroke-width="1.2" fill="none">')
    parts.append('<rect x="%d" y="%d" width="%d" height="%d"/>' % (left, top, right - left, bottom - top))
    parts.append('</g>')
    parts.append('<g id="tick-marks" stroke="#000000" stroke-width="1">')
    for ax in ("x", "y"):
        for t in (cal.get(ax, {}).get("ticks") or []):
            px = t[1]
            if px is None:
                continue
            if ax == "x":
                parts.append('<line x1="%.1f" y1="%d" x2="%.1f" y2="%d"/>' % (px, bottom, px, bottom + 4))
            else:
                parts.append('<line x1="%d" y1="%.1f" x2="%d" y2="%.1f"/>' % (left - 4, px, left, px))
    parts.append('</g>')
    parts.append('<g id="curves" fill="none" stroke-width="2">')
    for s in spec.get("series") or []:
        eid = _esc(s.get("evidence_id", ""))
        src = _esc(s.get("source_ref", ""))
        color = s.get("color", "#c0392b")
        pts = s.get("points") or []
        if not pts:
            continue
        d = "M"
        for (x, y) in pts:
            px = data_to_pixel(cal["x"], x)
            py = data_to_pixel(cal["y"], y)
            if px is None or py is None:
                continue
            d += " %.1f,%.1f" % (px, py)
        parts.append('<path id="%s" data-evidence-id="%s" data-source-ref="%s" '
                     'data-label="%s" d="%s" stroke="%s"/>' % (
                         _esc(s.get("id", "s")), eid, src, _esc(s.get("label", "")), d, color))
    parts.append('</g>')
    parts.append('<g id="labels" fill="#000000" font-size="12">')
    for ax in ("x", "y"):
        for t in (cal.get(ax, {}).get("ticks") or []):
            px = t[1]
            if px is None:
                continue
            lbl = "%g" % t[0]
            if ax == "x":
                parts.append('<text x="%.1f" y="%d" text-anchor="middle">%s</text>' % (px, bottom + 18, _esc(lbl)))
            else:
                parts.append('<text x="%d" y="%.1f" text-anchor="end" dominant-baseline="middle">%s</text>' % (left - 8, px, _esc(lbl)))
    xlab = cal.get("x", {}).get("label") or ""
    ylab = cal.get("y", {}).get("label") or ""
    if xlab:
        parts.append('<text x="%.1f" y="%d" text-anchor="middle" font-size="13">%s</text>' % ((left + right) / 2, H - 12, _esc(xlab)))
    if ylab:
        parts.append('<text x="16" y="%.1f" text-anchor="middle" transform="rotate(-90 16 %.1f)" font-size="13">%s</text>' % ((top + bottom) / 2, (top + bottom) / 2, _esc(ylab)))
    if spec.get("title"):
        parts.append('<text x="%.1f" y="%d" text-anchor="middle" font-size="15" font-weight="bold">%s</text>' % ((left + right) / 2, max(16, top - 14), _esc(spec["title"])))
    parts.append('</g>')
    # 数据驱动的图例：与 series 同源
    if any(s.get("label") for s in spec.get("series") or []):
        parts.append('<g id="legend" font-size="11" fill="#000000">')
        lx, ly = right - 140, top + 12
        for s in spec.get("series") or []:
            if not s.get("label"):
                continue
            parts.append('<line x1="%d" y1="%.1f" x2="%d" y2="%.1f" stroke="%s" stroke-width="2"/>'
                         % (lx, ly + 3.5, lx + 24, ly + 3.5, s.get("color", "#c0392b")))
            parts.append('<text x="%d" y="%.1f">%s</text>' % (lx + 30, ly + 7, _esc(s["label"])))
            ly += 18
        parts.append('</g>')
    parts.append('</svg>')
    with open(out_path, "w", encoding="utf-8") as f:
        f.write("\n".join(parts) + "\n")


# ---------------------------------------------------------------------------
# 栅格导出（纯标准库 PNG 兜底 + 外部工具 PDF）
# ---------------------------------------------------------------------------

def _draw_line(buf, w, h, x0, y0, x1, y1, color):
    x0, y0, x1, y1 = int(round(x0)), int(round(y0)), int(round(x1)), int(round(y1))
    dx, dy = abs(x1 - x0), -abs(y1 - y0)
    sx = 1 if x0 < x1 else -1
    sy = 1 if y0 < y1 else -1
    err = dx + dy
    while True:
        if 0 <= x0 < w and 0 <= y0 < h:
            o = (y0 * w + x0) * 4
            buf[o:o + 3] = bytes(color)
        if x0 == x1 and y0 == y1:
            break
        e2 = 2 * err
        if e2 >= dy:
            err += dy
            x0 += sx
        if e2 <= dx:
            err += dx
            y0 += sy


def rasterize_png(spec, out_path, width=1600, height=1000):
    """把 spec 的曲线+坐标轴栅格化为真实 PNG（无外部渲染器时的兜底）。"""
    frame = spec.get("calibration", {}).get("frame") or {
        "left": 100, "top": 60, "right": 1500, "bottom": 880}
    cal = spec.get("calibration", {})
    buf = bytearray(width * height * 4)
    for i in range(width * height):
        buf[i * 4:i * 4 + 4] = bytes((255, 255, 255, 255))
    left, top = frame["left"], frame["top"]
    right, bottom = frame["right"], frame["bottom"]
    grid = (229, 229, 229)
    for ax in ("x", "y"):
        for t in (cal.get(ax, {}).get("ticks") or []):
            px = t[1]
            if px is None:
                continue
            if ax == "x":
                _draw_line(buf, width, height, px, top, px, bottom, grid)
            else:
                _draw_line(buf, width, height, left, px, right, px, grid)
    black = (0, 0, 0)
    _draw_line(buf, width, height, left, top, right, top, black)
    _draw_line(buf, width, height, left, bottom, right, bottom, black)
    _draw_line(buf, width, height, left, top, left, bottom, black)
    _draw_line(buf, width, height, right, top, right, bottom, black)
    for s in spec.get("series") or []:
        color = hex_rgb(s.get("color", "#c0392b")) or (192, 57, 43)
        pts = s.get("points") or []
        prev = None
        for (x, y) in pts:
            px = data_to_pixel(cal["x"], x)
            py = data_to_pixel(cal["y"], y)
            if px is None or py is None:
                prev = None
                continue
            if prev is not None:
                _draw_line(buf, width, height, prev[0], prev[1], px, py, color)
            prev = (px, py)
    write_png(out_path, width, height, list(buf))


def try_external_pdf(svg_path, out_dir, work_dir):
    """尝试用外部工具导出 PDF，返回 (records, used_tools)。找不到工具就诚实降级。"""
    tools = [
        ("rsvg-convert", ["rsvg-convert", "-f", "pdf", "-o", "{out}", svg_path]),
        ("inkscape", ["inkscape", svg_path, "--export-type=pdf", "--export-filename={out}"]),
        ("cairosvg", ["python", "-m", "cairosvg", svg_path, "-o", "{out}"]),
    ]
    used = []
    for name, cmd in tools:
        if _which(cmd[0]):
            out = os.path.join(out_dir, "figure.pdf")
            try:
                import subprocess
                cmd = [out if a == "{out}" else a for a in cmd]
                subprocess.run(cmd, check=True, timeout=120,
                               stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
                used.append(name)
                return [{"path": os.path.basename(out), "format": "pdf",
                         "tool": name, "note": "vector PDF via %s" % name}], used
            except Exception as e:
                used.append(name + ":failed")
    return [], used


def _which(cmd):
    """PATH 中查找可执行文件（跨平台，含 .exe）。"""
    import shutil
    if cmd in ("python",) or "/" in cmd or "\\" in cmd:
        try:
            return shutil.which(cmd) or None
        except Exception:
            return None
    return shutil.which(cmd)


# ---------------------------------------------------------------------------
# CSV
# ---------------------------------------------------------------------------

def write_points_csv(path, points, columns=("x", "y")):
    with open(path, "w", newline="", encoding="utf-8") as f:
        wr = csv.writer(f)
        wr.writerow(list(columns))
        for p in points:
            wr.writerow(["%.9g" % v for v in p])


# ---------------------------------------------------------------------------
# 校验与合并
# ---------------------------------------------------------------------------

def svg_parseable(path):
    try:
        ET.parse(path)
        return True
    except Exception:
        return False


def validate_result(result_path, output_dir):
    """校验 result.json 契约与产物存在性，返回 (errors, warnings)。"""
    res = load_json(result_path)
    errors, warnings = [], []
    if not isinstance(res, dict):
        return ["result.json 不是 JSON 对象"], []
    for key in ("case_id", "status", "primary_outputs", "editable_source_files",
                "export_files", "sources", "uncertainty", "pending_human",
                "change_log", "runtime"):
        if key not in res:
            errors.append("result.json 缺字段: %s" % key)
    if res.get("status") not in ("complete", "partial", "failed"):
        errors.append("status 非法: %r" % res.get("status"))
    for item in res.get("evidence_map", []):
        if not item.get("locator"):
            errors.append("evidence %s 缺 locator" % item.get("id", "?"))
        if not item.get("quote"):
            errors.append("evidence %s 缺 quote" % item.get("id", "?"))
    for rec in res.get("primary_outputs", []):
        p = os.path.join(output_dir, rec.get("path", ""))
        if not os.path.exists(p):
            errors.append("主产物缺失: %s" % rec.get("path"))
    for rec in res.get("editable_source_files", []):
        p = os.path.join(output_dir, rec.get("path", ""))
        if rec.get("kind") == "svg" and os.path.exists(p) and not svg_parseable(p):
            errors.append("SVG 不可解析: %s" % rec.get("path"))
        elif not os.path.exists(p):
            warnings.append("可编辑源文件缺失: %s" % rec.get("path"))
    for rec in res.get("export_files", []):
        p = os.path.join(output_dir, rec.get("path", ""))
        if rec.get("status") == "failed":
            continue
        if not os.path.exists(p):
            errors.append("导出件缺失: %s" % rec.get("path"))
        else:
            with open(p, "rb") as f:
                head = f.read(8)
            if rec.get("format") == "pdf" and not head.startswith(b"%PDF-"):
                errors.append("PDF 头非法: %s" % rec.get("path"))
            if rec.get("format") == "png" and not head.startswith(b"\x89PNG"):
                errors.append("PNG 头非法: %s" % rec.get("path"))
    return errors, warnings


def merge_result(result_path, evidence_path, spec_path, work_dir, out_dir):
    """把 evidence_map / figure_spec / provenance 合并进 result.json。"""
    res = load_json(result_path, {})
    evidence = load_json(evidence_path, []) or []
    spec = load_json(spec_path, {}) or {}
    res["evidence_map"] = evidence
    if spec.get("calibration"):
        res["calibration"] = spec["calibration"]
    res["provenance"] = []
    seen = set()
    for ev in evidence:
        for el in ev.get("maps_to", []):
            if el in seen:
                continue
            seen.add(el)
            res["provenance"].append({
                "element": el, "kind": ev.get("claim_kind", "element"),
                "evidence_id": ev.get("id", ""), "source_ref": ev.get("source_ref", ""),
                "mapping": ev.get("claim", ""), "version": "v1",
                "confirmed": ev.get("status") == "confirmed",
            })
    add_change(res, "merge", "merged %d evidence entries, %d provenance"
               % (len(evidence), len(res["provenance"])))
    save_json(result_path, res)
    return res


# ---------------------------------------------------------------------------
# 自测用的合成曲线图生成器（证明「图 → 数据 → 重绘」闭环可跑）
# ---------------------------------------------------------------------------

def synth_image(path, width=800, height=560):
    """生成一张可数字化的合成曲线图：白底、黑框、灰网格、红正弦曲线。"""
    frame = {"left": 90, "top": 40, "right": 760, "bottom": 490}
    rgba = bytearray(width * height * 4)
    for i in range(width * height):
        rgba[i * 4:i * 4 + 4] = bytes((255, 255, 255, 255))
    black, grid = (0, 0, 0), (225, 225, 225)
    # 先画网格（浅灰），再画黑色外框，避免外框被网格覆盖
    for x in range(frame["left"] + 1, frame["right"]):
        _draw_line(rgba, width, height, x, frame["top"], x, frame["bottom"], grid)
    for y in range(frame["top"] + 1, frame["bottom"]):
        _draw_line(rgba, width, height, frame["left"], y, frame["right"], y, grid)
    _draw_line(rgba, width, height, frame["left"], frame["top"], frame["right"], frame["top"], black)
    _draw_line(rgba, width, height, frame["left"], frame["bottom"], frame["right"], frame["bottom"], black)
    _draw_line(rgba, width, height, frame["left"], frame["top"], frame["left"], frame["bottom"], black)
    _draw_line(rgba, width, height, frame["right"], frame["top"], frame["right"], frame["bottom"], black)
    # 刻度：x=0..2π，y=-1..1
    for k in range(7):
        x = 90 + k * (670 / 6)
        _draw_line(rgba, width, height, x, 490, x, 496, black)
    for k in range(5):
        y = 490 - (k + 1) * (450 / 4)
        _draw_line(rgba, width, height, 84, y, 90, y, black)
    red = (220, 40, 40)
    prev = None
    for xpix in range(90, 761):
        t = (xpix - 90) / 670 * 6.283185307
        y = 490 - ((math.sin(t) + 1) / 2) * 450
        if prev:
            _draw_line(rgba, width, height, prev[0], prev[1], xpix, y, red)
        prev = (xpix, y)
    write_png(path, width, height, list(rgba))
    return frame
