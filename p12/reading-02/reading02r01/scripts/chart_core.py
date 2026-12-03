# -*- coding: utf-8 -*-
"""chart_core.py — 科研图表解析核心（仅 Python 标准库）。

本模块不依赖任何第三方包，提供科研图表解析所需的基础能力：

1. 图像读取：PNG 完整解码（8/16 位、灰度/调色板/RGB/RGBA、自适应滤波），
   JPEG 读取尺寸；均按魔数识别，失败时返回可解释错误而不是崩溃。
2. 像素级启发式：坐标轴（长暗线）、刻度（垂直短暗段）、误差线候选、
   比例尺候选、灰度/彩色判别、亮度统计。所有启发式结果标注为
   ``candidate``（需视觉/OCR 复核），不冒充确定结论。
3. 像素→数据坐标标定：线性轴与对数轴最小二乘标定，曲线数字化。
4. 证据溯源：evidence_map 结构构建与校验。每条结论必须含
   ``locator`` + 逐字 ``quote``，缺失即报错。
5. 单位与有效数字规范化。

设计取舍（区别于通用 PDF 解析 Skill）：以"每条结论都可回到图中位置 +
逐字引文"为核心，证据结构按 claim 分组，一个 claim 可携带多条独立证据
（OCR 文本、像素测量、表格单元格），并显式区分 direct_read / inferred /
uncertain 三类证据强度。
"""

from __future__ import annotations

import json
import math
import struct
import zlib
from dataclasses import dataclass, field, asdict
from typing import Any, Dict, List, Optional, Tuple

# ---------------------------------------------------------------------------
# 通用工具
# ---------------------------------------------------------------------------

PNG_MAGIC = b"\x89PNG\r\n\x1a\n"
JPEG_MAGIC = b"\xff\xd8\xff"

STATUS_VALUES = ("ok", "partial", "insufficient_evidence", "input_error")
CLAIM_TYPES = (
    "axis", "tick", "unit", "series", "datapoint", "trend", "errorbar",
    "significance", "scalebar", "panel", "caption", "table_cell",
    "table_row", "table_column", "gap", "not_reported", "conflict",
)
EVIDENCE_STRENGTH = ("direct_read", "inferred", "uncertain")


def safe_json_loads(text: str) -> Tuple[Optional[Any], Optional[str]]:
    """容错 JSON 解析：返回 (对象, 错误)。坏 JSON 不抛异常。"""
    if not isinstance(text, str):
        return None, "input is not str"
    for cand in (text, text.lstrip("\ufeff"), text.strip()):
        if not cand:
            continue
        try:
            return json.loads(cand), None
        except json.JSONDecodeError as exc:
            err = f"{exc.__class__.__name__}: {exc}"
            continue
    return None, "json decode failed"


def read_text_file(path: str, limit: int = 2 * 1024 * 1024) -> Tuple[str, Optional[str]]:
    """按 utf-8-sig 读取文本，超限截断并报错；坏编码用 errors=replace 降级。"""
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


def atomic_write_json(path: str, obj: Any) -> None:
    """原子写 JSON：先写临时文件再替换，避免中途崩溃留下损坏产物。"""
    import os
    import tempfile
    os.makedirs(os.path.dirname(path) or ".", exist_ok=True)
    tmp_fd, tmp_path = tempfile.mkstemp(
        prefix=".result.", suffix=".tmp", dir=os.path.dirname(path) or "."
    )
    try:
        with os.fdopen(tmp_fd, "w", encoding="utf-8") as fh:
            json.dump(obj, fh, ensure_ascii=False, indent=2)
            fh.write("\n")
        os.replace(tmp_path, path)
    except Exception:
        try:
            os.unlink(tmp_path)
        except OSError:
            pass
        raise


def atomic_write_text(path: str, text: str) -> None:
    import os
    import tempfile
    os.makedirs(os.path.dirname(path) or ".", exist_ok=True)
    tmp_fd, tmp_path = tempfile.mkstemp(
        prefix=".text.", suffix=".tmp", dir=os.path.dirname(path) or "."
    )
    try:
        with os.fdopen(tmp_fd, "w", encoding="utf-8") as fh:
            fh.write(text)
        os.replace(tmp_path, path)
    except Exception:
        try:
            os.unlink(tmp_path)
        except OSError:
            pass
        raise


def sig_figs(value: float, n: int = 4) -> str:
    """按有效数字输出数值（保留精度意识，不虚假精确）。"""
    if value == 0:
        return "0"
    try:
        return f"{value:.{n}g}"
    except (TypeError, ValueError):
        return str(value)


# ---------------------------------------------------------------------------
# 图像读取
# ---------------------------------------------------------------------------

@dataclass
class Raster:
    """内存光栅：width/height/mode/channels/bits，pixel(x,y) 返回通道元组。"""
    width: int
    height: int
    mode: str          # grayscale | rgb | rgba | palette
    channels: int
    bits: int
    _rows: List[bytes] = field(repr=False)
    _palette: List[Tuple[int, int, int]] = field(default_factory=list, repr=False)

    def pixel(self, x: int, y: int) -> Tuple[int, ...]:
        if not (0 <= x < self.width and 0 <= y < self.height):
            raise IndexError(f"pixel out of range: ({x},{y})")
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
            return vals
        if self.channels == 4:
            return (vals[0], vals[1], vals[2])
        return vals

    def luminance(self, x: int, y: int) -> int:
        r, g, b = self.pixel(x, y)[:3]
        return (2126 * r + 7152 * g + 722 * b) // 10000


def _paeth(a: int, b: int, c: int) -> int:
    p = a + b - c
    pa, pb, pc = abs(p - a), abs(p - b), abs(p - c)
    if pa <= pb and pa <= pc:
        return a
    if pb <= pc:
        return b
    return c


def load_png(path: str) -> Raster:
    """解码 PNG；支持非隔行、8/16 位、灰度/调色板/RGB/RGBA。"""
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
            width, height, bit_depth, color_type, _comp, _filt, interlace = \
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
    """按魔数读取光栅；返回 (Raster, format)。"""
    with open(path, "rb") as fh:
        head = fh.read(16)
    if head.startswith(PNG_MAGIC):
        return load_png(path), "png"
    if head.startswith(JPEG_MAGIC):
        w, h = load_jpeg_size(path)
        return Raster(w, h, "jpeg-meta", 3, 8, [], []), "jpeg"
    raise ValueError("unsupported image format (not PNG/JPEG)")


# ---------------------------------------------------------------------------
# 像素级启发式（候选，需视觉/OCR 复核）
# ---------------------------------------------------------------------------

def image_stats(ras: Raster) -> Dict[str, Any]:
    """亮度统计与灰度/彩色判别。"""
    n = ras.width * ras.height
    if n == 0:
        return {"width": ras.width, "height": ras.height, "error": "empty image"}
    total = 0
    color_diff = 0
    hist = [0] * 16
    cnt = 0
    step = max(1, int((n / 200000) ** 0.5) or 1)
    for y in range(0, ras.height, step):
        for x in range(0, ras.width, step):
            px = ras.pixel(x, y)[:3]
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


def _dark(ras: Raster, x: int, y: int, thresh: int = 100) -> bool:
    return ras.luminance(x, y) < thresh


def find_axis_lines(ras: Raster, dark_thresh: int = 100,
                    min_run: float = 0.25) -> List[Dict[str, Any]]:
    """寻找长水平/垂直暗线（坐标轴候选）。返回候选列表（已标 heuristic）。"""
    w, h = ras.width, ras.height
    candidates: List[Dict[str, Any]] = []
    # 水平线：逐行扫描连续暗段
    min_h_run = int(w * min_run)
    for y in range(h):
        run_start = -1
        for x in range(w + 1):
            dark = x < w and _dark(ras, x, y, dark_thresh)
            if dark and run_start < 0:
                run_start = x
            elif not dark and run_start >= 0:
                if x - run_start >= min_h_run:
                    candidates.append({
                        "orientation": "horizontal",
                        "y": y, "x0": run_start, "x1": x - 1,
                        "length": x - run_start,
                    })
                run_start = -1
        if len(candidates) > 40:
            break
    # 垂直线：逐列扫描
    min_v_run = int(h * min_run)
    for x in range(w):
        run_start = -1
        for y in range(h + 1):
            dark = y < h and _dark(ras, x, y, dark_thresh)
            if dark and run_start < 0:
                run_start = y
            elif not dark and run_start >= 0:
                if y - run_start >= min_v_run:
                    candidates.append({
                        "orientation": "vertical",
                        "x": x, "y0": run_start, "y1": y - 1,
                        "length": y - run_start,
                    })
                run_start = -1
        if len(candidates) > 40:
            break
    return candidates


def find_ticks(ras: Raster, axis: Dict[str, Any], dark_thresh: int = 100,
               tick_len: Tuple[int, int] = (4, 24), min_ticks: int = 2) -> List[Dict[str, Any]]:
    """在给定轴线上寻找短垂直/水平暗段（刻度候选）。"""
    ticks: List[Dict[str, Any]] = []
    lo, hi = tick_len
    if axis["orientation"] == "horizontal":
        y, x0, x1 = axis["y"], axis["x0"], axis["x1"]
        for x in range(x0, x1):
            up = down = 0
            while y - up - 1 >= 0 and _dark(ras, x, y - up - 1, dark_thresh) and up < hi:
                up += 1
            while y + down + 1 < ras.height and _dark(ras, x, y + down + 1, dark_thresh) and down < hi:
                down += 1
            if lo <= up + down <= hi:
                ticks.append({"x": x, "y": y, "dir": "up" if up >= down else "down",
                              "length": max(up, down)})
    else:
        x, y0, y1 = axis["x"], axis["y0"], axis["y1"]
        for y in range(y0, y1):
            left = right = 0
            while x - left - 1 >= 0 and _dark(ras, x - left - 1, y, dark_thresh) and left < hi:
                left += 1
            while x + right + 1 < ras.width and _dark(ras, x + right + 1, y, dark_thresh) and right < hi:
                right += 1
            if lo <= left + right <= hi:
                ticks.append({"x": x, "y": y, "dir": "left" if left >= right else "right",
                              "length": max(left, right)})
    if len(ticks) < min_ticks:
        return []
    return ticks


def find_vertical_error_bar(ras: Raster, cx: int, cy: int, dark_thresh: int = 100,
                            max_len: int = 80) -> Optional[Dict[str, Any]]:
    """在给定数据点位置上下扫描暗色竖直段（误差线候选）。"""
    up = 0
    while cy - up - 1 >= 0 and _dark(ras, cx, cy - up - 1, dark_thresh) and up < max_len:
        up += 1
    down = 0
    while cy + down + 1 < ras.height and _dark(ras, cx, cy + down + 1, dark_thresh) and down < max_len:
        down += 1
    total = up + down
    if total < 4:
        return None
    return {"x": cx, "y0": cy - up, "y1": cy + down, "length": total}


def find_scale_bar(ras: Raster, dark_thresh: int = 120,
                   min_len: float = 0.05, max_len: float = 0.9) -> List[Dict[str, Any]]:
    """寻找底部横向均匀暗条（比例尺候选）。返回候选，不猜测长度值。"""
    w, h = ras.width, ras.height
    cands: List[Dict[str, Any]] = []
    lo, hi = int(w * min_len), int(w * max_len)
    for y in range(int(h * 0.55), h):
        run_start = -1
        for x in range(w + 1):
            dark = x < w and _dark(ras, x, y, dark_thresh)
            if dark and run_start < 0:
                run_start = x
            elif not dark and run_start >= 0:
                if lo <= x - run_start <= hi:
                    # 检查该条高度均匀（上下各一行非暗）
                    height = 1
                    while y + height < h and _dark(ras, run_start, y + height, dark_thresh):
                        height += 1
                    if 2 <= height <= 12:
                        cands.append({"x0": run_start, "x1": x - 1, "y": y,
                                      "length_px": x - run_start, "height_px": height,
                                      "value": None, "unit": None,
                                      "note": "candidate; measure label by OCR"})
                run_start = -1
        if len(cands) >= 5:
            break
    return cands


# ---------------------------------------------------------------------------
# 像素→数据坐标标定
# ---------------------------------------------------------------------------

def _least_squares(pxs: List[float], vals: List[float]) -> Tuple[float, float, float]:
    """一维最小二乘 vals = a*px + b；返回 (a, b, max_residual)。"""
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
    resid = max(abs(v - (a * x + b)) for x, v in zip(pxs, vals))
    return a, b, resid


@dataclass
class Calibration:
    """线性轴标定：像素坐标 → 数据坐标。"""
    axis: str                       # x | y
    scale: str                      # linear | log
    a: float = 0.0                  # data = a*pixel + b（线性）
    b: float = 0.0
    max_residual: float = 0.0
    unit: Optional[str] = None
    n_points: int = 0

    def to_data(self, px: float) -> float:
        raw = self.a * px + self.b
        if self.scale == "log":
            return 10.0 ** raw
        return raw

    @staticmethod
    def fit(axis: str, pixel_positions: List[float], data_values: List[float],
            scale: str = "linear", unit: Optional[str] = None) -> "Calibration":
        if scale == "log":
            if any(v <= 0 for v in data_values):
                raise ValueError("log scale requires positive data values")
            data_values = [math.log10(v) for v in data_values]
        if len(pixel_positions) != len(data_values) or len(pixel_positions) < 2:
            raise ValueError("need >=2 matched calibration points")
        a, b, resid = _least_squares(pixel_positions, data_values)
        return Calibration(axis=axis, scale=scale, a=a, b=b,
                           max_residual=resid, unit=unit, n_points=len(pixel_positions))


def pixel_to_data(px: float, py: float, cx: Calibration, cy: Calibration) -> Dict[str, Any]:
    """应用 x/y 标定，把像素坐标换算为数据坐标（附原始像素与标定残差）。"""
    return {
        "x": cx.to_data(px), "y": cy.to_data(py),
        "x_unit": cx.unit, "y_unit": cy.unit,
        "pixel": [round(px, 2), round(py, 2)],
        "calibration_residual": {"x": round(cx.max_residual, 5),
                                 "y": round(cy.max_residual, 5)},
    }


# ---------------------------------------------------------------------------
# 证据溯源：evidence_map
# ---------------------------------------------------------------------------

@dataclass
class Evidence:
    locator: str                       # 必须：定位（如 fig1.panelA.axis.x）
    quote: str                         # 必须：逐字引文（OCR/图注/表格原文）
    locator_type: str = "panel_region"  # pixel | panel_region | table_cell | caption | figure
    bbox_norm: Optional[List[float]] = None
    quote_source: str = "ocr"          # ocr | pixel | caption | table | given
    method: str = ""


@dataclass
class Claim:
    claim_id: str
    claim_type: str                    # 见 CLAIM_TYPES
    subject: str
    statement: str
    strength: str = "uncertain"        # direct_read | inferred | uncertain
    status: str = "not_reported"       # reported | not_reported | source_conflict | extraction_failed
    evidence: List[Evidence] = field(default_factory=list)
    value: Optional[Dict[str, Any]] = None
    unit: Optional[Dict[str, Any]] = None


def claim_to_dict(c: Claim) -> Dict[str, Any]:
    d = asdict(c)
    return d


def new_evidence_map(schema_version: str = "1.0") -> Dict[str, Any]:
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
        ev = c.get("evidence", [])
        status = c.get("status", "not_reported")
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
    prefix = None
    magnitude = 1.0
    for p in sorted(_SI_PREFIXES, key=len, reverse=True):
        if text.startswith(p) and len(text) > len(p):
            prefix = p
            magnitude = _SI_PREFIXES[p]
            base = text[len(p):]
            return {"symbol": text, "prefix": p, "base": base, "magnitude": magnitude}
    return {"symbol": text, "prefix": None, "base": text, "magnitude": 1.0}


def combine_value_unit(value: Optional[Any], unit: Optional[str]) -> Optional[Dict[str, Any]]:
    return {"value": value, "unit": normalize_unit(unit)}


if __name__ == "__main__":
    print("chart_core.py: importable module; run main.py or selftest.py instead.")
