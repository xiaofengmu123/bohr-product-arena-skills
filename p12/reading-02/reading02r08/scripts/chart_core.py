# -*- coding: utf-8 -*-
"""chart_core.py — 科研图表解析核心（仅 Python 标准库，Python >= 3.8）。

本模块不依赖任何第三方包，提供把一张科研图表读成“可复核结构化结果”的
确定性基础能力：

1. 图像读取：PNG 完整解码（8/16 位、灰度/调色板/RGB/RGBA/灰度+Alpha、
   自适应滤波）；JPEG 仅读尺寸。均按魔数识别，失败返回可解释错误。
2. 像素启发式（全部标注 ``candidate``，视觉/OCR 才是权威读数）：
   投影法坐标轴定位、刻度聚类、柱状/箱线候选、误差线候选、比例尺候选、
   面板网格分割、彩色曲线系列提取、图表类型候选分类。
3. 像素→数据坐标标定：线性/对数轴最小二乘，报告 R² 与最大残差；
   曲线数字化输出像素坐标 + 数据坐标 + 标定残差。
4. 证据溯源：evidence_map（claim + evidence）构建与校验，每条已报告
   结论必须含 ``locator`` + 逐字 ``quote``。
5. 单位规范化、有效数字、表格文件解析。

设计取舍：与通用 PDF 解析 Skill 不同，本模块把“读得准 / 提得全 / 讲得清 /
交得出”四类结论统一建模为 claim（证据强度三档 direct_read / inferred /
uncertain，状态四态 reported / not_reported / source_conflict /
extraction_failed），并把“像素→数据标定残差”当作读数可信度的可复核指标。
"""

from __future__ import annotations

import csv
import io
import json
import math
import os
import struct
import zlib
from dataclasses import dataclass, field, asdict
from typing import Any, Dict, List, Optional, Tuple

# ---------------------------------------------------------------------------
# 常量与枚举
# ---------------------------------------------------------------------------

PNG_MAGIC = b"\x89PNG\r\n\x1a\n"
JPEG_MAGIC = b"\xff\xd8\xff"

STATUS_VALUES = ("ok", "partial", "insufficient_evidence", "input_error")

CLAIM_TYPES = (
    "axis", "tick", "unit", "series", "datapoint", "trend", "errorbar",
    "significance", "scalebar", "panel", "caption", "calibration",
    "curve", "chart_type", "table_cell", "table_row", "table_column",
    "gap", "not_reported", "conflict",
)

EVIDENCE_STRENGTH = ("direct_read", "inferred", "uncertain")
CLAIM_STATUS = ("reported", "not_reported", "source_conflict", "extraction_failed")
LOCATOR_TYPES = ("pixel", "panel_region", "table_cell", "caption", "figure", "series_pixel")

CHART_TYPES = (
    "line_plot", "scatter", "bar_chart", "box_plot", "spectrum",
    "microscopy", "heatmap", "multi_panel", "unknown",
)


# ---------------------------------------------------------------------------
# 通用工具
# ---------------------------------------------------------------------------

def safe_json_loads(text: str) -> Tuple[Optional[Any], Optional[str]]:
    """容错 JSON 解析：返回 (对象, 错误)；坏 JSON 不抛异常。"""
    if not isinstance(text, str):
        return None, "input is not str"
    for cand in (text, text.lstrip("\ufeff"), text.strip()):
        if not cand:
            continue
        try:
            return json.loads(cand), None
        except json.JSONDecodeError as exc:
            err = f"{exc.__class__.__name__}: {exc}"
    return None, "json decode failed"


def read_text_file(path: str, limit: int = 2 * 1024 * 1024) -> Tuple[str, Optional[str]]:
    """按 utf-8-sig 读取文本，超限拒绝；坏编码多重降级，绝不崩溃。"""
    try:
        with open(path, "rb") as fh:
            raw = fh.read()
    except OSError as exc:
        return "", f"read failed: {exc}"
    if len(raw) > limit:
        return "", f"file exceeds {limit} bytes, skipped"
    if raw.startswith(b"\xef\xbb\xbf"):
        raw = raw[3:]
    for enc in ("utf-8", "utf-16-le", "utf-16-be", "gb18030", "latin-1"):
        try:
            return raw.decode(enc), None
        except (UnicodeDecodeError, ValueError):
            continue
    return raw.decode("utf-8", errors="replace"), "decode fallback (replace)"


def _atomic_write(path: str, content: str) -> None:
    """原子写：先写临时文件再替换，避免中途崩溃留下损坏产物。"""
    import tempfile
    os.makedirs(os.path.dirname(path) or ".", exist_ok=True)
    tmp_fd, tmp_path = tempfile.mkstemp(
        prefix=".chart.", suffix=".tmp", dir=os.path.dirname(path) or ".")
    try:
        with os.fdopen(tmp_fd, "w", encoding="utf-8") as fh:
            fh.write(content)
        os.replace(tmp_path, path)
    except Exception:
        try:
            os.unlink(tmp_path)
        except OSError:
            pass
        raise


def atomic_write_json(path: str, obj: Any) -> None:
    _atomic_write(path, json.dumps(obj, ensure_ascii=False, indent=2) + "\n")


def atomic_write_text(path: str, text: str) -> None:
    _atomic_write(path, text)


def sig_figs(value: float, n: int = 4) -> str:
    """按有效数字输出，避免虚假精确。"""
    if value == 0:
        return "0"
    try:
        return f"{value:.{n}g}"
    except (TypeError, ValueError):
        return str(value)


def median(vals: List[float]) -> float:
    if not vals:
        return 0.0
    s = sorted(vals)
    m = len(s) // 2
    return s[m] if len(s) % 2 else (s[m - 1] + s[m]) / 2.0


def _runs(ids: List[int]) -> List[Tuple[int, int]]:
    """把递增整数合并为连续区间 [(start, end), ...]。"""
    if not ids:
        return []
    runs: List[Tuple[int, int]] = []
    s = p = ids[0]
    for i in ids[1:]:
        if i == p + 1:
            p = i
        else:
            runs.append((s, p))
            s = p = i
    runs.append((s, p))
    return runs


# ---------------------------------------------------------------------------
# 图像读取
# ---------------------------------------------------------------------------

@dataclass
class Raster:
    """内存光栅：width/height/mode/channels/bits；pixel(x,y) 返回 RGB 三元组。"""
    width: int
    height: int
    mode: str          # grayscale | rgb | rgba | palette | jpeg-meta
    channels: int
    bits: int
    _rows: List[bytes] = field(repr=False)
    _palette: List[Tuple[int, int, int]] = field(default_factory=list, repr=False)

    def pixel(self, x: int, y: int) -> Tuple[int, int, int]:
        if not (0 <= x < self.width and 0 <= y < self.height):
            raise IndexError(f"pixel out of range: ({x},{y})")
        if self.mode == "jpeg-meta":
            raise ValueError("JPEG pixel data not decoded (size only)")
        row = self._rows[y]
        bpp = self.channels * (self.bits // 8)
        off = x * bpp
        step = self.bits // 8
        vals = tuple(row[off + i * step] for i in range(self.channels))
        if self.mode == "palette":
            idx = row[off]
            return self._palette[idx] if idx < len(self._palette) else (0, 0, 0)
        if self.channels == 1:
            return (vals[0], vals[0], vals[0])
        if self.channels == 2:
            return (vals[0], vals[0], vals[0])
        if self.channels == 3:
            return (vals[0], vals[1], vals[2])
        return (vals[0], vals[1], vals[2])

    def luminance(self, x: int, y: int) -> int:
        r, g, b = self.pixel(x, y)
        return (2126 * r + 7152 * g + 722 * b) // 10000


def _paeth(a: int, b: int, c: int) -> int:
    p = a + b - c
    pa, pb, pc = abs(p - a), abs(p - b), abs(p - c)
    if pa <= pb and pa <= pc:
        return a
    return b if pb <= pc else c


def load_png(path: str) -> Raster:
    """解码 PNG；支持非隔行、8/16 位、灰度/调色板/RGB/RGBA/灰度+Alpha。"""
    with open(path, "rb") as fh:
        data = fh.read()
    if not data.startswith(PNG_MAGIC):
        raise ValueError("not a PNG file")
    pos = 8
    width = height = bit_depth = color_type = interlace = 0
    palette: List[Tuple[int, int, int]] = []
    idat = bytearray()
    while pos + 8 <= len(data):
        length = struct.unpack(">I", data[pos:pos + 4])[0]
        ctype = data[pos + 4:pos + 8].decode("latin-1")
        chunk = data[pos + 8:pos + 8 + length]
        pos += 12 + length
        if ctype == "IHDR":
            width, height, bit_depth, color_type, _c, _f, interlace = \
                struct.unpack(">IIBBBBB", chunk)
        elif ctype == "PLTE":
            for i in range(0, len(chunk), 3):
                palette.append((chunk[i], chunk[i + 1], chunk[i + 2]))
        elif ctype == "IDAT":
            idat += chunk
        elif ctype == "IEND":
            break
    if interlace != 0:
        raise ValueError("interlaced PNG not supported")
    channels = {0: 1, 2: 3, 3: 1, 4: 2, 6: 4}.get(color_type)
    if channels is None:
        raise ValueError(f"unsupported PNG color type {color_type}")
    mode = {0: "grayscale", 2: "rgb", 3: "palette", 4: "grayscale", 6: "rgba"}[color_type]
    bpp = channels * (bit_depth // 8)
    raw = zlib.decompress(bytes(idat))
    stride = width * bpp
    row_len = stride + 1
    if len(raw) < height * row_len:
        raise ValueError("truncated PNG pixel data")
    rows: List[bytes] = []
    for i in range(height):
        ft = raw[i * row_len]
        line = bytearray(raw[i * row_len + 1:(i + 1) * row_len])
        prev = rows[i - 1] if i > 0 else None
        if ft == 1:  # Sub
            for j in range(bpp, stride):
                line[j] = (line[j] + line[j - bpp]) & 0xFF
        elif ft == 2:  # Up
            if prev is not None:
                for j in range(stride):
                    line[j] = (line[j] + prev[j]) & 0xFF
        elif ft == 3:  # Average
            for j in range(stride):
                left = line[j - bpp] if j >= bpp else 0
                up = prev[j] if prev is not None else 0
                line[j] = (line[j] + ((left + up) // 2)) & 0xFF
        elif ft == 4:  # Paeth
            for j in range(stride):
                a = line[j - bpp] if j >= bpp else 0
                b = prev[j] if prev is not None else 0
                c = prev[j - bpp] if prev is not None and j >= bpp else 0
                line[j] = (line[j] + _paeth(a, b, c)) & 0xFF
        rows.append(bytes(line))
    return Raster(width, height, mode, channels, bit_depth, rows, palette)


def load_jpeg_size(path: str) -> Tuple[int, int]:
    """仅解析 JPEG SOF 标记读取宽高，不做完整解码。"""
    with open(path, "rb") as fh:
        data = fh.read()
    if not data.startswith(JPEG_MAGIC):
        raise ValueError("not a JPEG file")
    pos = 2
    while pos + 4 <= len(data):
        if data[pos] != 0xFF:
            pos += 1
            continue
        marker = data[pos + 1]
        if marker in (0xD8, 0x01) or 0xD0 <= marker <= 0xD7:
            pos += 2
            continue
        seg_len = struct.unpack(">H", data[pos + 2:pos + 4])[0]
        if 0xC0 <= marker <= 0xCF and marker not in (0xC4, 0xC8, 0xCC):
            if pos + 9 <= len(data):
                h, w = struct.unpack(">HH", data[pos + 5:pos + 9])
                return w, h
        pos += 2 + seg_len
    raise ValueError("SOF marker not found in JPEG")


def load_raster(path: str) -> Tuple[Raster, str]:
    """按魔数读取光栅；返回 (Raster, format)。JPEG 仅尺寸，像素分析受限。"""
    with open(path, "rb") as fh:
        head = fh.read(16)
    if head.startswith(PNG_MAGIC):
        return load_png(path), "png"
    if head.startswith(JPEG_MAGIC):
        w, h = load_jpeg_size(path)
        return Raster(w, h, "jpeg-meta", 3, 8, [], []), "jpeg"
    raise ValueError("unsupported image format (not PNG/JPEG)")


# ---------------------------------------------------------------------------
# 投影与像素启发式（候选，需视觉/OCR 复核）
# ---------------------------------------------------------------------------

def project(ras: Raster, dark_thresh: int = 100, target: int = 400000) -> Dict[str, Any]:
    """行列暗像素密度投影（抽样），供轴定位/面板分割复用。"""
    w, h = ras.width, ras.height
    if w <= 0 or h <= 0:
        return {"row_density": [], "col_density": [], "step": 1,
                "row_dark": [], "col_dark": [], "row_count": [], "col_count": []}
    s = max(1, int((w * h / target) ** 0.5))
    row_dark = [0] * h
    col_dark = [0] * w
    row_cnt = [0] * h
    col_cnt = [0] * w
    for y in range(0, h, s):
        for x in range(0, w, s):
            if ras.luminance(x, y) < dark_thresh:
                row_dark[y] += 1
                col_dark[x] += 1
            row_cnt[y] += 1
            col_cnt[x] += 1
    row_density = [row_dark[i] / row_cnt[i] if row_cnt[i] else 0.0 for i in range(h)]
    col_density = [col_dark[i] / col_cnt[i] if col_cnt[i] else 0.0 for i in range(w)]
    return {"row_density": row_density, "col_density": col_density,
            "row_dark": row_dark, "col_dark": col_dark,
            "row_count": row_cnt, "col_count": col_cnt, "step": s}


def _extent_h(ras: Raster, y0: int, y1: int, dark_thresh: int) -> Tuple[int, int]:
    w = ras.width
    step = max(1, w // 512)
    xs = [x for x in range(0, w, step)
          if any(ras.luminance(x, y) < dark_thresh for y in range(y0, y1 + 1))]
    return (min(xs), max(xs)) if xs else (0, w - 1)


def _extent_v(ras: Raster, x0: int, x1: int, dark_thresh: int) -> Tuple[int, int]:
    h = ras.height
    step = max(1, h // 512)
    ys = [y for y in range(0, h, step)
          if any(ras.luminance(x, y) < dark_thresh for x in range(x0, x1 + 1))]
    return (min(ys), max(ys)) if ys else (0, h - 1)


def find_axis_lines(ras: Raster, dark_thresh: int = 100, min_frac: float = 0.4) -> List[Dict[str, Any]]:
    """投影法定位长水平/垂直暗线（坐标轴候选），按长度降序返回。"""
    pr = project(ras, dark_thresh)
    w, h = ras.width, ras.height
    cands: List[Dict[str, Any]] = []
    rows = [i for i in range(h) if pr["row_density"][i] >= min_frac]
    for y0, y1 in _runs(rows):
        mid = (y0 + y1) // 2
        x0, x1 = _extent_h(ras, y0, y1, dark_thresh)
        cands.append({"orientation": "horizontal", "y": mid, "y0": y0, "y1": y1,
                      "x0": x0, "x1": x1, "length": x1 - x0 + 1,
                      "density": round(pr["row_density"][mid], 3), "heuristic": True})
    cols = [i for i in range(w) if pr["col_density"][i] >= min_frac]
    for x0, x1 in _runs(cols):
        mid = (x0 + x1) // 2
        y0, y1 = _extent_v(ras, x0, x1, dark_thresh)
        cands.append({"orientation": "vertical", "x": mid, "x0": x0, "x1": x1,
                      "y0": y0, "y1": y1, "length": y1 - y0 + 1,
                      "density": round(pr["col_density"][mid], 3), "heuristic": True})
    cands.sort(key=lambda c: -c["length"])
    return cands


def _tick_summary(cur: List[Tuple[int, int]]) -> Dict[str, Any]:
    xs = [p[0] for p in cur]
    ls = [p[1] for p in cur]
    return {"pos": sum(xs) // len(xs), "pixel": round(sum(xs) / len(xs), 2),
            "length": max(ls), "width_px": len(cur)}


def find_ticks(ras: Raster, axis: Dict[str, Any], dark_thresh: int = 100,
               tick_len: Tuple[int, int] = (3, 40), min_ticks: int = 2,
               gap: int = 3) -> List[Dict[str, Any]]:
    """在给定轴上寻找短垂直/水平暗段（刻度候选），按位置聚类。"""
    lo, hi = tick_len
    positions: List[Tuple[int, int]] = []
    if axis.get("orientation") == "horizontal":
        y = axis["y"]
        x0 = max(0, axis.get("x0", 0))
        x1 = min(ras.width - 1, axis.get("x1", ras.width - 1))
        for x in range(x0, x1 + 1):
            up = down = 0
            yy = y - 1
            while yy >= 0 and ras.luminance(x, yy) < dark_thresh and up < hi:
                up += 1
                yy -= 1
            yy = y + 1
            while yy < ras.height and ras.luminance(x, yy) < dark_thresh and down < hi:
                down += 1
                yy += 1
            if lo <= up + down <= hi:
                positions.append((x, max(up, down)))
    else:
        x = axis["x"]
        y0 = max(0, axis.get("y0", 0))
        y1 = min(ras.height - 1, axis.get("y1", ras.height - 1))
        for y in range(y0, y1 + 1):
            left = right = 0
            xx = x - 1
            while xx >= 0 and ras.luminance(xx, y) < dark_thresh and left < hi:
                left += 1
                xx -= 1
            xx = x + 1
            while xx < ras.width and ras.luminance(xx, y) < dark_thresh and right < hi:
                right += 1
                xx += 1
            if lo <= left + right <= hi:
                positions.append((y, max(left, right)))
    if len(positions) < min_ticks:
        return []
    positions.sort(key=lambda t: t[0])
    ticks: List[Dict[str, Any]] = []
    cur: List[Tuple[int, int]] = []
    for p in positions:
        if not cur or p[0] - cur[-1][0] <= gap:
            cur.append(p)
        else:
            ticks.append(_tick_summary(cur))
            cur = [p]
    if cur:
        ticks.append(_tick_summary(cur))
    return ticks


def detect_bars(ras: Raster, dark_thresh: int = 100, min_h: int = 4,
                max_h: int = 80, min_count: int = 3,
                region: Tuple[float, float] = (0.3, 1.0)) -> List[Dict[str, Any]]:
    """在下部区域找短竖暗段（柱状/箱线候选），相邻列合并为同一柱。"""
    w, h = ras.width, ras.height
    y_start = int(h * region[0])
    step = max(1, w // 600)
    runs: List[Dict[str, int]] = []
    for x in range(0, w, step):
        run = 0
        start = -1
        for y in range(y_start, h):
            if ras.luminance(x, y) < dark_thresh:
                if start < 0:
                    start = y
                run += 1
            else:
                if run >= min_h:
                    runs.append({"x": x, "top": start, "bottom": y - 1, "length": run})
                run = 0
                start = -1
        if run >= min_h:
            runs.append({"x": x, "top": start, "bottom": h - 1, "length": run})
    runs = [r for r in runs if r["length"] <= max_h]
    if len(runs) < min_count:
        return []
    runs.sort(key=lambda r: r["x"])
    bars: List[Dict[str, Any]] = []
    cur: List[Dict[str, int]] = []
    for r in runs:
        if (not cur
                or (r["x"] - cur[-1]["x"] <= step + 1
                    and abs(r["top"] - cur[-1]["top"]) <= step + 1
                    and abs(r["length"] - cur[-1]["length"]) <= step + 1)):
            cur.append(r)
        else:
            bars.append(_bar_summary(cur))
            cur = [r]
    if cur:
        bars.append(_bar_summary(cur))
    return bars


def _bar_summary(cur: List[Dict[str, int]]) -> Dict[str, Any]:
    xs = [r["x"] for r in cur]
    tops = [r["top"] for r in cur]
    lens = [r["length"] for r in cur]
    return {"x": sum(xs) // len(xs), "top": min(tops), "length": max(lens),
            "width_px": len(cur), "heuristic": True}


def detect_error_bars(ras: Raster, dark_thresh: int = 100, min_h: int = 4,
                      max_h: int = 60) -> List[Dict[str, Any]]:
    """找细竖直段 + 端点横帽（误差线候选）。仅候选，语义须由图注确认。"""
    w, h = ras.width, ras.height
    step = max(1, w // 600)
    out: List[Dict[str, Any]] = []
    for x in range(0, w, step):
        run = 0
        start = -1
        for y in range(0, h):
            if ras.luminance(x, y) < dark_thresh:
                if start < 0:
                    start = y
                run += 1
            else:
                if min_h <= run <= max_h and _has_cap(ras, x, start, y - 1, dark_thresh):
                    out.append({"x": x, "y0": start, "y1": y - 1, "length": run,
                                "heuristic": True})
                run = 0
                start = -1
        if min_h <= run <= max_h and _has_cap(ras, x, start, h - 1, dark_thresh):
            out.append({"x": x, "y0": start, "y1": h - 1, "length": run, "heuristic": True})
        if len(out) >= 60:
            break
    return out


def _has_cap(ras: Raster, x: int, y0: int, y1: int, dark_thresh: int) -> bool:
    """检查细竖段端点处是否存在 >=2px 的横向暗帽。"""
    for y in (y0, y1):
        cnt = 0
        for dx in range(-3, 4):
            xx = x + dx
            if 0 <= xx < ras.width and ras.luminance(xx, y) < dark_thresh:
                cnt += 1
        if cnt >= 3:
            return True
    return False


def find_scale_bar(ras: Raster, dark_thresh: int = 120,
                   min_len: float = 0.05, max_len: float = 0.9) -> List[Dict[str, Any]]:
    """底部横向均匀暗条（比例尺候选）。长度值与单位由 OCR 确认，不猜测。"""
    w, h = ras.width, ras.height
    cands: List[Dict[str, Any]] = []
    lo, hi = int(w * min_len), int(w * max_len)
    for y in range(int(h * 0.55), h):
        run_start = -1
        for x in range(w + 1):
            dark = x < w and ras.luminance(x, y) < dark_thresh
            if dark and run_start < 0:
                run_start = x
            elif not dark and run_start >= 0:
                if lo <= x - run_start <= hi:
                    height = 1
                    while y + height < h and ras.luminance(run_start, y + height) < dark_thresh:
                        height += 1
                    if 2 <= height <= 12:
                        cands.append({"x0": run_start, "x1": x - 1, "y": y,
                                      "length_px": x - run_start, "height_px": height,
                                      "value": None, "unit": None,
                                      "note": "candidate; measure label by OCR",
                                      "heuristic": True})
                run_start = -1
        if len(cands) >= 5:
            break
    return cands


def extract_series(ras: Raster, box: Optional[Tuple[int, int, int, int]] = None,
                   dark_thresh: int = 60, light_thresh: int = 205,
                   sat_thresh: int = 40, max_series: int = 12) -> List[Dict[str, Any]]:
    """按量化颜色提取彩色曲线/系列候选像素（折线数字化候选）。"""
    w, h = ras.width, ras.height
    x0, y0, x1, y1 = box or (0, 0, w - 1, h - 1)
    x0, y0 = max(0, x0), max(0, y0)
    x1, y1 = min(w - 1, x1), min(h - 1, y1)
    s = max(1, int(((x1 - x0 + 1) * (y1 - y0 + 1)) ** 0.5 / 500))
    counts: Dict[Tuple[int, int, int], int] = {}
    positions: Dict[Tuple[int, int, int], List[Tuple[int, int]]] = {}
    for y in range(y0, y1 + 1, s):
        for x in range(x0, x1 + 1, s):
            px = ras.pixel(x, y)
            lum = (2126 * px[0] + 7152 * px[1] + 722 * px[2]) // 10000
            if lum < dark_thresh or lum > light_thresh:
                continue
            if max(px) - min(px) < sat_thresh:
                continue
            key = tuple(c // 24 * 24 for c in px)
            counts[key] = counts.get(key, 0) + 1
            positions.setdefault(key, []).append((x, y))
    series: List[Dict[str, Any]] = []
    for key, n in sorted(counts.items(), key=lambda kv: -kv[1])[:max_series]:
        if n < 20:
            continue
        pts = sorted(positions[key])
        collapsed: List[Dict[str, Any]] = []
        i = 0
        while i < len(pts):
            xs = pts[i][0]
            ys: List[int] = []
            while i < len(pts) and pts[i][0] == xs:
                ys.append(pts[i][1])
                i += 1
            collapsed.append({"x": xs, "y": round(median([float(v) for v in ys]), 2)})
        series.append({"color_rgb": list(key), "sample_count": n,
                       "points": collapsed[:200], "note": "candidate polyline"})
    return series


def segment_panels(ras: Raster, dark_thresh: int = 100, min_frac: float = 0.85,
                   edge_margin: float = 0.02) -> Dict[str, Any]:
    """按近满幅暗线分割子图网格（多子图候选）。"""
    pr = project(ras, dark_thresh)
    w, h = ras.width, ras.height
    mx, my = int(w * edge_margin), int(h * edge_margin)
    h_runs = _runs([i for i in range(my, h - my) if pr["row_density"][i] >= min_frac])
    v_runs = _runs([i for i in range(mx, w - mx) if pr["col_density"][i] >= min_frac])
    h_seps = [(a + b) // 2 for a, b in h_runs]
    v_seps = [(a + b) // 2 for a, b in v_runs]
    xs = [0] + v_seps + [w]
    ys = [0] + h_seps + [h]
    panels: List[Dict[str, Any]] = []
    for i in range(len(xs) - 1):
        for j in range(len(ys) - 1):
            x0, x1 = xs[i], xs[i + 1]
            y0, y1 = ys[j], ys[j + 1]
            if x1 - x0 < 4 or y1 - y0 < 4:
                continue
            panels.append({"panel_id": f"p{j}{i}", "bbox": [x0, y0, x1, y1],
                           "bbox_norm": [round(x0 / w, 4), round(y0 / h, 4),
                                         round(x1 / w, 4), round(y1 / h, 4)]})
    return {"h_separators": h_seps, "v_separators": v_seps, "panels": panels}


def classify_chart_type(ras: Raster, axes: List[Dict[str, Any]],
                        series: List[Dict[str, Any]], bars: List[Dict[str, Any]],
                        scalebars: List[Dict[str, Any]],
                        panels: Dict[str, Any]) -> Dict[str, Any]:
    """图表类型候选分类：输出信号 + 候选排序，供视觉/OCR 确认。"""
    stats = image_stats(ras)
    signals = {
        "has_axis": len(axes) > 0,
        "n_axes": len(axes),
        "has_scalebar": len(scalebars) > 0,
        "n_colored_series": len(series),
        "n_bars": len(bars),
        "n_panels": len(panels.get("panels", [])),
        "is_color": stats.get("color_mode") == "color",
    }
    candidates: List[str] = []
    if signals["has_scalebar"] and not signals["has_axis"]:
        candidates.append("microscopy")
    if signals["n_colored_series"] > 0:
        candidates.append("curve_scatter")
    if signals["has_axis"] and signals["n_bars"] >= 3:
        candidates.append("bar_chart")
    if signals["has_axis"] and signals["n_colored_series"] == 0 and signals["n_bars"] < 3:
        candidates.append("line_or_xy_plot")
    if signals["n_panels"] > 1:
        candidates.append("multi_panel")
    if signals["is_color"] and not signals["has_axis"] and not signals["has_scalebar"]:
        candidates.append("image_or_heatmap")
    if not candidates:
        candidates.append("unknown")
    return {"signals": signals, "candidates": candidates, "heuristic": True}


# ---------------------------------------------------------------------------
# 像素→数据坐标标定与曲线数字化
# ---------------------------------------------------------------------------

def _least_squares(pxs: List[float], vals: List[float]) -> Tuple[float, float, float, float]:
    """一维最小二乘 vals = a*px + b；返回 (a, b, max_residual, r2)。"""
    n = len(pxs)
    sx = sum(pxs)
    sy = sum(vals)
    sxx = sum(x * x for x in pxs)
    sxy = sum(x * y for x, y in zip(pxs, vals))
    denom = n * sxx - sx * sx
    if abs(denom) < 1e-12:
        raise ValueError("degenerate calibration points")
    a = (n * sxy - sx * sy) / denom
    b = (sy - a * sx) / n
    mean = sy / n
    ss_res = sum((v - (a * x + b)) ** 2 for x, v in zip(pxs, vals))
    ss_tot = sum((v - mean) ** 2 for v in vals)
    r2 = 1.0 - ss_res / ss_tot if ss_tot > 1e-12 else 1.0
    resid = max(abs(v - (a * x + b)) for x, v in zip(pxs, vals))
    return a, b, resid, r2


@dataclass
class Calibration:
    """坐标轴标定：像素坐标 → 数据坐标。"""
    axis: str                       # x | y
    scale: str                      # linear | log
    a: float = 0.0                  # 线性：data = a*pixel + b；对数：log10(data)=a*pixel+b
    b: float = 0.0
    max_residual: float = 0.0
    r2: float = 1.0
    unit: Optional[str] = None
    n_points: int = 0

    def to_data(self, px: float) -> float:
        raw = self.a * px + self.b
        return 10.0 ** raw if self.scale == "log" else raw

    @staticmethod
    def fit(axis: str, pixel_positions: List[float], data_values: List[float],
            scale: str = "linear", unit: Optional[str] = None) -> "Calibration":
        if scale == "log":
            if any(v <= 0 for v in data_values):
                raise ValueError("log scale requires positive data values")
            data_values = [math.log10(v) for v in data_values]
        if len(pixel_positions) != len(data_values) or len(pixel_positions) < 2:
            raise ValueError("need >=2 matched calibration points")
        a, b, resid, r2 = _least_squares(pixel_positions, data_values)
        return Calibration(axis=axis, scale=scale, a=a, b=b, max_residual=resid,
                           r2=r2, unit=unit, n_points=len(pixel_positions))


def pixel_to_data(px: float, py: float, cx: Calibration, cy: Calibration) -> Dict[str, Any]:
    """应用 x/y 标定，把像素坐标换算为数据坐标（附原始像素与标定残差）。"""
    return {
        "x": cx.to_data(px), "y": cy.to_data(py),
        "x_unit": cx.unit, "y_unit": cy.unit,
        "pixel": [round(px, 2), round(py, 2)],
        "calibration": {
            "x": {"scale": cx.scale, "r2": round(cx.r2, 6),
                  "max_residual": round(cx.max_residual, 6)},
            "y": {"scale": cy.scale, "r2": round(cy.r2, 6),
                  "max_residual": round(cy.max_residual, 6)},
        },
    }


# ---------------------------------------------------------------------------
# 证据溯源：evidence_map
# ---------------------------------------------------------------------------

@dataclass
class Evidence:
    locator: str                              # 必须：定位（如 fig1.panelA.axis.x）
    quote: str                                # 必须：逐字引文（OCR/图注/表格原文）
    locator_type: str = "panel_region"        # pixel | panel_region | table_cell | caption | figure | series_pixel
    bbox_norm: Optional[List[float]] = None
    quote_source: str = "ocr"                 # ocr | pixel | caption | table | given
    method: str = ""


@dataclass
class Claim:
    claim_id: str
    claim_type: str                           # 见 CLAIM_TYPES
    subject: str
    statement: str
    strength: str = "uncertain"               # direct_read | inferred | uncertain
    status: str = "not_reported"              # reported | not_reported | source_conflict | extraction_failed
    evidence: List[Evidence] = field(default_factory=list)
    value: Optional[Dict[str, Any]] = None
    unit: Optional[Dict[str, Any]] = None


def claim_to_dict(c: Claim) -> Dict[str, Any]:
    return asdict(c)


def new_evidence_map(schema_version: str = "1.1") -> Dict[str, Any]:
    return {"schema": schema_version, "claims": [], "gaps": [], "conflicts": []}


def validate_evidence_map(em: Dict[str, Any]) -> List[str]:
    """校验 evidence_map：每条已报告结论必须含 locator + 逐字 quote。"""
    problems: List[str] = []
    if not isinstance(em, dict):
        return ["evidence_map must be an object"]
    claims = em.get("claims")
    if not isinstance(claims, list):
        return ["evidence_map.claims must be a list"]
    seen: set = set()
    for c in claims:
        if not isinstance(c, dict):
            problems.append("claim must be an object")
            continue
        cid = c.get("claim_id")
        if not cid:
            problems.append("claim missing claim_id")
            continue
        if cid in seen:
            problems.append(f"duplicate claim_id {cid}")
        seen.add(cid)
        if c.get("claim_type") not in CLAIM_TYPES:
            problems.append(f"claim {cid}: unknown claim_type {c.get('claim_type')!r}")
        if c.get("strength") not in EVIDENCE_STRENGTH:
            problems.append(f"claim {cid}: unknown strength {c.get('strength')!r}")
        status = c.get("status", "not_reported")
        if status not in CLAIM_STATUS:
            problems.append(f"claim {cid}: unknown status {status!r}")
        ev = c.get("evidence", [])
        if status in ("reported", "source_conflict") and not ev:
            problems.append(f"claim {cid}: reported but no evidence")
        for e in ev:
            if not isinstance(e, dict):
                problems.append(f"claim {cid}: evidence must be an object")
                continue
            if not e.get("locator"):
                problems.append(f"claim {cid}: evidence missing locator")
            q = e.get("quote")
            if q is None or (isinstance(q, str) and not q.strip()):
                problems.append(f"claim {cid}: evidence missing verbatim quote")
    return problems


# ---------------------------------------------------------------------------
# 单位规范化
# ---------------------------------------------------------------------------

_SI_PREFIXES = {
    "p": 1e-12, "n": 1e-9, "u": 1e-6, "µ": 1e-6, "μ": 1e-6, "m": 1e-3,
    "c": 1e-2, "d": 1e-1, "k": 1e3, "M": 1e6, "G": 1e9, "T": 1e12,
}


def normalize_unit(raw: Optional[str]) -> Optional[Dict[str, Any]]:
    """把单位字符串规范化为 {symbol, prefix, base, magnitude}；无法识别时原样保留。"""
    if raw is None:
        return None
    text = str(raw).strip()
    if not text:
        return None
    for p in sorted(_SI_PREFIXES, key=len, reverse=True):
        if text.startswith(p) and len(text) > len(p):
            return {"symbol": text, "prefix": p, "base": text[len(p):],
                    "magnitude": _SI_PREFIXES[p]}
    return {"symbol": text, "prefix": None, "base": text, "magnitude": 1.0}


def combine_value_unit(value: Optional[Any], unit: Optional[str]) -> Optional[Dict[str, Any]]:
    return {"value": value, "unit": normalize_unit(unit)}


# ---------------------------------------------------------------------------
# 表格文件解析
# ---------------------------------------------------------------------------

def parse_table_file(path: str, rel: Optional[str] = None,
                     table_id: str = "tbl1") -> Dict[str, Any]:
    """解析 CSV/TSV/Markdown/空白分隔文本表，输出带 locator 的单元格列表。"""
    text, err = read_text_file(path)
    if err and not text:
        return {"table_id": table_id, "rel": rel, "error": err, "n_rows": 0,
                "n_cols": 0, "cells": [], "headers": []}
    base = os.path.basename(path).lower()
    if base.endswith(".tsv") or "\t" in text[:300]:
        rows = _parse_csv(text, delimiter="\t")
    elif base.endswith(".csv") or (base.endswith((".txt", ".dat")) and "," in text[:300]):
        rows = _parse_csv(text, delimiter=",")
    elif "|" in text[:300]:
        rows = _parse_md_table(text)
    else:
        rows = _parse_plain(text)
    return _table_result(table_id, rel, rows)


def _parse_csv(text: str, delimiter: str) -> List[List[str]]:
    reader = csv.reader(io.StringIO(text), delimiter=delimiter)
    rows = [[c.strip() for c in row] for row in reader if any(c.strip() for c in row)]
    return rows


def _parse_md_table(text: str) -> List[List[str]]:
    rows: List[List[str]] = []
    for line in text.splitlines():
        if "|" not in line:
            continue
        cells = [c.strip() for c in line.strip().strip("|").split("|")]
        if cells and any(c and not set(c) <= {"-", ":", " "} for c in cells):
            rows.append(cells)
    return rows


def _parse_plain(text: str) -> List[List[str]]:
    return [[c for c in line.split()] for line in text.splitlines() if line.split()]


def _table_result(table_id: str, rel: Optional[str], rows: List[List[str]]) -> Dict[str, Any]:
    n_cols = max((len(r) for r in rows), default=0)
    cells: List[Dict[str, Any]] = []
    for ri, row in enumerate(rows, 1):
        for ci, val in enumerate(row, 1):
            cells.append({"locator": f"{table_id}.r{ri}.c{ci}", "value": val,
                          "row": ri, "column": ci})
    return {
        "table_id": table_id, "rel": rel,
        "n_rows": len(rows), "n_cols": n_cols,
        "headers": rows[0] if rows else [],
        "rows": rows,
        "cells": cells,
    }


def image_stats(ras: Raster) -> Dict[str, Any]:
    """亮度统计与灰度/彩色判别（抽样）。"""
    n = ras.width * ras.height
    if n == 0:
        return {"width": ras.width, "height": ras.height, "error": "empty image"}
    total = 0
    color_diff = 0
    hist = [0] * 16
    cnt = 0
    step = max(1, int((n / 200000) ** 0.5))
    for y in range(0, ras.height, step):
        for x in range(0, ras.width, step):
            px = ras.pixel(x, y)
            lum = (2126 * px[0] + 7152 * px[1] + 722 * px[2]) // 10000
            total += lum
            color_diff += max(px) - min(px)
            hist[min(15, lum // 16)] += 1
            cnt += 1
    if cnt == 0:
        return {"width": ras.width, "height": ras.height, "error": "no samples"}
    mean = total / cnt
    return {
        "width": ras.width, "height": ras.height,
        "mean_luminance": round(mean, 1),
        "mean_color_diff": round(color_diff / cnt, 1),
        "color_mode": "color" if color_diff / cnt > 8 else "grayscale-ish",
        "luminance_histogram_16": hist,
        "sampled_pixels": cnt,
        "note": "heuristic; authoritative read requires vision/OCR",
    }


if __name__ == "__main__":
    print("chart_core.py: importable module; run main.py or selftest.py instead.")
