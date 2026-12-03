#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""core_impl.py — 曲线图片数据恢复 Skill 的纯标准库实现。

职责（均为确定性、可复现的本地计算）：
- 输入发现与容错解析（case.json / task.md / 材料文件）
- PNG 解码（zlib + 反滤波），PDF 经 pdftoppm 转 PNG
- 轴框/刻度检测、曲线逐列追踪、像素坐标 -> 数据坐标标定
- 可编辑 SVG、自绘 PNG（内置 5x7 点阵字 + 自编码）、极简矢量 PDF
- 结果契约合并、证据溯源（evidence_map / provenance）、产物自检

设计取舍：不依赖 numpy / PIL / matplotlib，也不依赖外部 SVG 栅格化器
（rsvg-convert / inkscape / cairosvg）。所有栅格操作基于 bytearray + 纯 Python，
因此任意只有 CPython 标准库的容器都能完整复现「图像 -> 数据 -> 图稿 -> 导出件」。

已知边界（不伪造、如实标注）：
- PNG 仅支持 8 位、非 Adam7 交错；16 位/交错/JPEG/TIFF 等记为 degradation。
- 逐列中值追踪假设「每个 x 列一个 y 值」；多值曲线（闭合环、回折）会欠采样，记 uncertainty。
- 无 OCR：轴刻度数值与图例文本由 Agent 读图后写入 figure_spec.json，证据标 basis=vision。
"""
import csv
import json
import math
import os
import struct
import subprocess
import sys
import time
import xml.etree.ElementTree as ET
import zlib
from datetime import datetime, timezone

HERE = os.path.dirname(os.path.abspath(__file__))


# ---------------------------------------------------------------------------
# 基础工具
# ---------------------------------------------------------------------------
def now_iso():
    return datetime.now(timezone.utc).astimezone().isoformat(timespec="seconds")


def load_json(path):
    if not path or not os.path.exists(path):
        return None
    try:
        with open(path, "r", encoding="utf-8-sig") as f:
            return json.load(f)
    except Exception:
        try:
            with open(path, "r", encoding="gbk", errors="replace") as f:
                return json.load(f)
        except Exception:
            return None


def save_json(path, obj):
    os.makedirs(os.path.dirname(os.path.abspath(path)), exist_ok=True)
    with open(path, "w", encoding="utf-8") as f:
        json.dump(obj, f, ensure_ascii=False, indent=2)
    return path


def read_text(path, limit=2000000):
    try:
        with open(path, "rb") as f:
            raw = f.read(limit + 1)
        if len(raw) > limit:
            return raw[:limit].decode("utf-8", errors="replace") + "\n[截断: 超过 2MB]"
        for enc in ("utf-8-sig", "utf-8", "gbk"):
            try:
                return raw.decode(enc)
            except Exception:
                continue
        return raw.decode("utf-8", errors="replace")
    except Exception as e:
        return "[读取失败: %s]" % e


# ---------------------------------------------------------------------------
# Raster：无依赖栅格
# ---------------------------------------------------------------------------
class Raster:
    __slots__ = ("w", "h", "rgb")

    def __init__(self, w, h, fill=(255, 255, 255)):
        self.w = int(w)
        self.h = int(h)
        n = self.w * self.h
        self.rgb = bytearray(n * 3)
        self.rgb[0::3] = bytes([fill[0]]) * n
        self.rgb[1::3] = bytes([fill[1]]) * n
        self.rgb[2::3] = bytes([fill[2]]) * n

    def set(self, x, y, color):
        x = int(x)
        y = int(y)
        if 0 <= x < self.w and 0 <= y < self.h:
            i = (y * self.w + x) * 3
            self.rgb[i] = color[0]
            self.rgb[i + 1] = color[1]
            self.rgb[i + 2] = color[2]

    def get(self, x, y):
        if not (0 <= x < self.w and 0 <= y < self.h):
            return (255, 255, 255)
        i = (y * self.w + x) * 3
        return (self.rgb[i], self.rgb[i + 1], self.rgb[i + 2])


def _lum(r, g, b):
    return (r * 299 + g * 587 + b * 114) // 1000


def draw_line(r, x0, y0, x1, y1, color, width=1):
    """整数 Bresenham 画线；width>=2 时以 2x2 补丁加粗。"""
    x0, y0, x1, y1 = int(round(x0)), int(round(y0)), int(round(x1)), int(round(y1))
    dx = abs(x1 - x0)
    dy = -abs(y1 - y0)
    sx = 1 if x0 < x1 else -1
    sy = 1 if y0 < y1 else -1
    err = dx + dy
    x, y = x0, y0
    while True:
        r.set(x, y, color)
        if width >= 2:
            r.set(x + 1, y, color)
            r.set(x, y + 1, color)
            r.set(x + 1, y + 1, color)
        if x == x1 and y == y1:
            break
        e2 = 2 * err
        if e2 >= dy:
            err += dy
            x += sx
        if e2 <= dx:
            err += dx
            y += sy


def fill_rect(r, x0, y0, x1, y1, color):
    x0, y0 = max(0, int(x0)), max(0, int(y0))
    x1, y1 = min(r.w - 1, int(x1)), min(r.h - 1, int(y1))
    for y in range(y0, y1 + 1):
        base = y * r.w
        for x in range(x0, x1 + 1):
            i = (base + x) * 3
            r.rgb[i] = color[0]
            r.rgb[i + 1] = color[1]
            r.rgb[i + 2] = color[2]


# ---------------------------------------------------------------------------
# PNG 编解码（标准库 zlib + struct）
# ---------------------------------------------------------------------------
def write_png(path, w, h, rgb):
    def chunk(tag, data):
        return (struct.pack(">I", len(data)) + tag + data
                + struct.pack(">I", zlib.crc32(tag + data) & 0xFFFFFFFF))

    sig = b"\x89PNG\r\n\x1a\n"
    ihdr = struct.pack(">IIBBBBB", w, h, 8, 2, 0, 0, 0)  # 8-bit RGB, 无交错
    raw = bytearray()
    stride = w * 3
    for y in range(h):
        raw.append(0)  # filter type 0 (None)
        raw += rgb[y * stride:(y + 1) * stride]
    idat = zlib.compress(bytes(raw), 9)
    with open(path, "wb") as f:
        f.write(sig + chunk(b"IHDR", ihdr) + chunk(b"IDAT", idat) + chunk(b"IEND", b""))


def _paeth(a, b, c):
    p = a + b - c
    pa, pb, pc = abs(p - a), abs(p - b), abs(p - c)
    if pa <= pb and pa <= pc:
        return a
    return b if pb <= pc else c


def decode_png(path):
    """解码 8 位、非 Adam7 交错的 PNG，返回 Raster。"""
    with open(path, "rb") as f:
        data = f.read()
    if data[:8] != b"\x89PNG\r\n\x1a\n":
        raise ValueError("不是合法 PNG 文件: %s" % path)
    pos = 8
    idat = b""
    w = h = bd = ct = inter = 0
    plte = b""
    while pos + 8 <= len(data):
        ln = struct.unpack(">I", data[pos:pos + 4])[0]
        tag = data[pos + 4:pos + 8]
        chunk = data[pos + 8:pos + 8 + ln]
        if tag == b"IHDR":
            w, h, bd, ct, _comp, _filt, inter = struct.unpack(">IIBBBBB", chunk)
        elif tag == b"PLTE":
            plte = chunk
        elif tag == b"IDAT":
            idat += chunk
        elif tag == b"IEND":
            break
        pos += 12 + ln
    if inter != 0:
        raise ValueError("Adam7 交错 PNG 暂不支持，请先转成非交错 8 位 PNG")
    if bd != 8:
        raise ValueError("仅支持 8 位 PNG（当前 %d 位），请先转换位深" % bd)
    channels = {0: 1, 2: 3, 3: 1, 4: 2, 6: 4}[ct]
    bpp = channels
    stride = w * channels
    raw = zlib.decompress(idat)
    prev = bytearray(stride)
    out = bytearray()
    offset = 0
    for _y in range(h):
        if offset >= len(raw):
            raise ValueError("PNG 数据不完整")
        f = raw[offset]
        offset += 1
        line = raw[offset:offset + stride]
        offset += stride
        if len(line) < stride:
            raise ValueError("PNG 行数据不完整")
        if f == 0:
            cur = bytearray(line)
        elif f == 1:
            cur = bytearray(stride)
            for i in range(stride):
                a = cur[i - bpp] if i >= bpp else 0
                cur[i] = (line[i] + a) & 255
        elif f == 2:
            cur = bytearray(stride)
            for i in range(stride):
                cur[i] = (line[i] + prev[i]) & 255
        elif f == 3:
            cur = bytearray(stride)
            for i in range(stride):
                a = cur[i - bpp] if i >= bpp else 0
                cur[i] = (line[i] + ((a + prev[i]) >> 1)) & 255
        elif f == 4:
            cur = bytearray(stride)
            for i in range(stride):
                a = cur[i - bpp] if i >= bpp else 0
                b = prev[i]
                c = prev[i - bpp] if i >= bpp else 0
                cur[i] = (line[i] + _paeth(a, b, c)) & 255
        else:
            raise ValueError("非法 PNG 滤波类型 %d" % f)
        out += cur
        prev = cur

    n = w * h
    rgb = bytearray(n * 3)
    if ct == 0:
        for i in range(n):
            g = out[i]
            rgb[i * 3] = rgb[i * 3 + 1] = rgb[i * 3 + 2] = g
    elif ct == 2:
        rgb = bytearray(out)
    elif ct == 3:
        if not plte:
            raise ValueError("调色板 PNG 缺少 PLTE 块")
        for i in range(n):
            j = out[i] * 3
            rgb[i * 3:i * 3 + 3] = plte[j:j + 3]
    elif ct == 4:
        for i in range(n):
            g = out[i * 2]
            a = out[i * 2 + 1]
            v = (g * a + 255 * (255 - a)) // 255
            rgb[i * 3] = rgb[i * 3 + 1] = rgb[i * 3 + 2] = v
    elif ct == 6:
        for i in range(n):
            r0, g0, b0, a = out[i * 4:i * 4 + 4]
            rgb[i * 3] = (r0 * a + 255 * (255 - a)) // 255
            rgb[i * 3 + 1] = (g0 * a + 255 * (255 - a)) // 255
            rgb[i * 3 + 2] = (b0 * a + 255 * (255 - a)) // 255
    return _RasterFrom(w, h, rgb)


class _RasterFrom(Raster):
    def __init__(self, w, h, rgb):
        self.w = w
        self.h = h
        self.rgb = rgb


def raster_from_path(path, work):
    """把任意输入转成 Raster。PNG 直接解码；PDF 用 pdftoppm。"""
    ext = os.path.splitext(path)[1].lower()
    if ext == ".png":
        return decode_png(path), "png"
    if ext == ".pdf":
        os.makedirs(work, exist_ok=True)
        prefix = os.path.join(work, "pdfpage")
        try:
            cp = subprocess.run(
                ["pdftoppm", "-png", "-r", "150", "-singlefile", path, prefix],
                check=True, capture_output=True, text=True)
        except FileNotFoundError:
            raise ValueError("缺少 pdftoppm，无法把 PDF 转成栅格")
        except subprocess.CalledProcessError as e:
            raise ValueError("pdftoppm 转换 PDF 失败: %s" % (e.stderr or e))
        out = prefix + ".png"
        if not os.path.exists(out):
            raise ValueError("pdftoppm 未产出 PNG")
        return decode_png(out), "pdf(pdftoppm,150dpi)"
    raise ValueError("暂不支持格式 %s；请提供 PNG 或 PDF" % ext)


# ---------------------------------------------------------------------------
# 输入发现
# ---------------------------------------------------------------------------
IMAGE_EXTS = {".png", ".jpg", ".jpeg", ".pdf", ".tif", ".tiff", ".bmp", ".gif"}


def discover_inputs(input_dir):
    case_path = os.path.join(input_dir, "case.json")
    task_path = os.path.join(input_dir, "task.md")
    warnings = []
    if not os.path.exists(case_path):
        case_path = None
        warnings.append("未找到 /input/case.json")
    if not os.path.exists(task_path):
        task_path = None
        warnings.append("未找到 /input/task.md")
    materials = []
    if os.path.isdir(input_dir):
        for name in sorted(os.listdir(input_dir)):
            p = os.path.join(input_dir, name)
            if not os.path.isfile(p):
                continue
            low = name.lower()
            if low in ("case.json", "task.md", "resources.yaml", "github_url.txt"):
                continue
            if os.path.splitext(low)[1] in IMAGE_EXTS:
                materials.append(p)
    return case_path, task_path, materials, warnings


def scan_case(case_path):
    d = load_json(case_path) if case_path else None
    if not isinstance(d, dict):
        return {"case_id": "unknown", "output_contract": None, "case_keys": []}
    cid = (d.get("case_id") or d.get("id") or d.get("challenge_id")
           or d.get("task_id") or "unknown")
    return {"case_id": str(cid), "output_contract": d.get("output_contract"),
            "case_keys": list(d.keys())}


def make_skeleton(summary, now):
    res = {
        "case_id": summary.get("case_id", "unknown"),
        "status": "partial",
        "primary_outputs": [],
        "editable_source_files": [],
        "export_files": [],
        "recovered_data": [],
        "provenance": [],
        "evidence_map": [],
        "sources": [],
        "uncertainty": [],
        "pending_human": [],
        "errors": [],
        "degradations": [],
        "change_log": [{"time": now, "action": "scaffold",
                        "detail": "写入 partial 结果骨架，后续仅做增量改进"}],
        "runtime": {"started_at": now, "case_keys": summary.get("case_keys", [])},
    }
    oc = summary.get("output_contract")
    if isinstance(oc, dict):
        res["contract_keys"] = list(oc.keys())
        for k in oc:
            res.setdefault(k, None)
    return res


# ---------------------------------------------------------------------------
# 图像分析：轴框 / 刻度 / 颜色 / 曲线追踪
# ---------------------------------------------------------------------------
def dark_mask(r, thresh=96):
    w, h = r.w, r.h
    m = bytearray(w * h)
    for i in range(w * h):
        m[i] = 1 if _lum(r.rgb[i * 3], r.rgb[i * 3 + 1], r.rgb[i * 3 + 2]) < thresh else 0
    return m


def detect_plot_box(r):
    w, h = r.w, r.h
    dm = dark_mask(r)
    row_counts = []
    for y in range(h):
        c = 0
        base = y * w
        for x in range(0, w, 2):
            if dm[base + x]:
                c += 1
        row_counts.append(c)
    col_counts = []
    for x in range(0, w, 2):
        c = 0
        for y in range(h):
            if dm[y * w + x]:
                c += 1
        col_counts.append(c)
    thr_r = max(8, int(0.22 * (w // 2)))
    thr_c = max(8, int(0.22 * h))
    rows = [y for y in range(h) if row_counts[y] >= thr_r]
    cols = [x for x in range(0, w, 2) if col_counts[x // 2] >= thr_c]
    if len(rows) < 2 or len(cols) < 2:
        return None

    def bands(vals, gap=5):
        out = []
        s = p = vals[0]
        for v in vals[1:]:
            if v - p <= gap:
                p = v
            else:
                out.append((s, p))
                s = p = v
        out.append((s, p))
        return out

    rb = bands(rows)
    cb = bands(cols)
    top = min(b[0] for b in rb)
    bottom = max(b[1] for b in rb)
    left = min(b[0] for b in cb)
    right = max(b[1] for b in cb)
    if right - left < 40 or bottom - top < 40:
        return None
    return [left, top, right, bottom]


def detect_ticks(r, box):
    x0, y0, x1, y1 = box
    xs, ys = [], []
    for x in range(x0 + 1, x1):
        below = sum(1 for dy in range(1, 7)
                    if y1 + dy < r.h and _lum(*r.get(x, y1 + dy)) < 96)
        if below >= 2 and _lum(*r.get(x, y1)) < 96:
            xs.append(x)
    for y in range(y0 + 1, y1):
        left = sum(1 for dx in range(1, 7)
                   if x0 - dx >= 0 and _lum(*r.get(x0 - dx, y)) < 96)
        if left >= 2 and _lum(*r.get(x0, y)) < 96:
            ys.append(y)
    return _cluster1d(xs), _cluster1d(ys)


def _cluster1d(vals, gap=4):
    if not vals:
        return []
    out = []
    s = p = vals[0]
    for v in vals[1:]:
        if v - p <= gap:
            p = v
        else:
            out.append((s + p) // 2)
            s = p = v
    out.append((s + p) // 2)
    return out


def _cdist(a, b):
    return abs(a[0] - b[0]) + abs(a[1] - b[1]) + abs(a[2] - b[2])


def auto_colors(r, box, max_colors=6):
    x0, y0, x1, y1 = box
    counts = {}
    for y in range(y0, y1 + 1, 2):
        base = y * r.w
        for x in range(x0, x1 + 1, 2):
            i = (base + x) * 3
            rr, gg, bb = r.rgb[i], r.rgb[i + 1], r.rgb[i + 2]
            l = _lum(rr, gg, bb)
            if l > 235 or l < 40:
                continue
            if max(rr, gg, bb) - min(rr, gg, bb) < 30:
                continue
            key = (rr // 32, gg // 32, bb // 32)
            counts[key] = counts.get(key, 0) + 1
    chosen = []
    for key, cnt in sorted(counts.items(), key=lambda kv: -kv[1]):
        if cnt < 25:
            break
        color = (key[0] * 32 + 16, key[1] * 32 + 16, key[2] * 32 + 16)
        if all(_cdist(color, oc) > 80 for oc in chosen):
            chosen.append(color)
        if len(chosen) >= max_colors:
            break
    return chosen


def _column_median(acc):
    out = []
    for x in sorted(acc):
        ys = sorted(acc[x])
        clusters = []
        s = p = ys[0]
        for v in ys[1:]:
            if v - p <= 3:
                p = v
            else:
                clusters.append((s, p))
                s = p = v
        clusters.append((s, p))
        best = max(clusters, key=lambda c: c[1] - c[0] + 1)
        out.append((x, (best[0] + best[1]) // 2))
    return out


def _median_filter(pts, k=2):
    if len(pts) < 2 * k + 1:
        return pts
    out = []
    n = len(pts)
    for i in range(n):
        win = sorted(pts[j][1] for j in range(max(0, i - k), min(n, i + k + 1)))
        out.append((pts[i][0], win[len(win) // 2]))
    return out


def trace_curves(r, spec, box):
    """一次遍历图框内像素，把每个像素就近归入各曲线，再逐列取中值。"""
    curves = spec.get("curves", [])
    tol = spec.get("color_tolerance", 110)
    cols = [c.get("color", [0, 0, 0]) for c in curves]
    achro = [max(c) - min(c) < 25 for c in cols]
    acc = [{} for _ in curves]
    x0, y0, x1, y1 = box
    for y in range(y0, y1 + 1):
        base = y * r.w
        for x in range(x0, x1 + 1):
            i = (base + x) * 3
            rr, gg, bb = r.rgb[i], r.rgb[i + 1], r.rgb[i + 2]
            l = _lum(rr, gg, bb)
            if l > 240:
                continue
            best, bestd = -1, 1 << 30
            for ci, c in enumerate(cols):
                if achro[ci] and l > 110:
                    continue
                d = abs(rr - c[0]) + abs(gg - c[1]) + abs(bb - c[2])
                if d < bestd:
                    bestd, best = d, ci
            if best >= 0 and bestd < tol:
                acc[best].setdefault(x, []).append(y)
    results = []
    for ci, c in enumerate(curves):
        pts = _median_filter(_column_median(acc[ci]))
        results.append({"id": c.get("id", "c%d" % ci), "pixels": pts})
    return results


# ---------------------------------------------------------------------------
# 坐标标定
# ---------------------------------------------------------------------------
def pixel_to_data(px, py, box, ax, ay):
    x0, y0, x1, y1 = box
    fx = (px - x0) / (x1 - x0) if x1 != x0 else 0.0
    fy = (y1 - py) / (y1 - y0) if y1 != y0 else 0.0
    xd = _scale_map(fx, ax)
    yd = _scale_map(fy, ay)
    return xd, yd


def _scale_map(f, axis):
    lo = float(axis.get("min", 0))
    hi = float(axis.get("max", 1))
    if axis.get("scale") == "log":
        if lo > 0 and hi > 0 and hi != lo:
            return lo * (hi / lo) ** f
        return lo + f * (hi - lo)
    return lo + f * (hi - lo)


def data_to_pixel(xd, yd, box, ax, ay):
    x0, y0, x1, y1 = box
    fx = _inv_scale_map(xd, ax)
    fy = _inv_scale_map(yd, ay)
    return x0 + fx * (x1 - x0), y1 - fy * (y1 - y0)


def _inv_scale_map(v, axis):
    lo = float(axis.get("min", 0))
    hi = float(axis.get("max", 1))
    if axis.get("scale") == "log":
        if lo > 0 and hi > 0 and hi != lo:
            return math.log(v / lo) / math.log(hi / lo) if v > 0 else 0.0
        return (v - lo) / (hi - lo) if hi != lo else 0.0
    return (v - lo) / (hi - lo) if hi != lo else 0.0


# ---------------------------------------------------------------------------
# 布局 / 刻度 / 字体
# ---------------------------------------------------------------------------
def nice_ticks(lo, hi, n=5, scale="linear"):
    if scale == "log" and lo > 0 and hi > 0:
        out = []
        k = math.ceil(math.log10(lo))
        while 10 ** k <= hi * (1 + 1e-9):
            v = 10 ** k
            if lo <= v <= hi:
                out.append(v)
            k += 1
        return out or [lo, hi]
    if hi == lo:
        return [lo]
    span = hi - lo
    step0 = span / max(1, n)
    mag = 10 ** math.floor(math.log10(step0))
    step = mag
    for m in (1, 2, 2.5, 5, 10):
        if step0 <= m * mag:
            step = m * mag
            break
    start = math.ceil(lo / step) * step
    out = []
    v = start
    while v <= hi + step * 1e-6:
        out.append(round(v, 10))
        v += step
    return out


def _fmt(v):
    a = abs(v)
    if a == 0:
        return "0"
    if a >= 10000 or a < 0.001:
        s = "%.1e" % v
        return s
    s = ("%.4f" % v).rstrip("0").rstrip(".")
    return s or "0"


def _esc(s):
    return (str(s).replace("&", "&amp;").replace("<", "&lt;")
            .replace(">", "&gt;").replace('"', "&quot;"))


# 5x7 点阵字体：数字、大写字母、常用符号（小写自动映射为大写）
FONT5X7 = {
    "0": [".###.", "#...#", "#...#", "#...#", "#...#", "#...#", ".###."],
    "1": ["..#..", ".##..", "..#..", "..#..", "..#..", "..#..", ".###."],
    "2": [".###.", "#...#", "....#", "...#.", "..#..", ".#...", "#####"],
    "3": [".###.", "#...#", "....#", "..##.", "....#", "#...#", ".###."],
    "4": ["...##", "..#.#", ".#..#", "#...#", "#####", "....#", "....#"],
    "5": ["#####", "#....", "####.", "....#", "....#", "#...#", ".###."],
    "6": ["..##.", ".#...", "#....", "####.", "#...#", "#...#", ".###."],
    "7": ["#####", "....#", "...#.", "..#..", "..#..", "..#..", "..#.."],
    "8": [".###.", "#...#", "#...#", ".###.", "#...#", "#...#", ".###."],
    "9": [".###.", "#...#", "#...#", ".####", "....#", "...#.", ".##.."],
    "A": [".###.", "#...#", "#...#", "#####", "#...#", "#...#", "#...#"],
    "B": ["####.", "#...#", "#...#", "####.", "#...#", "#...#", "####."],
    "C": [".###.", "#...#", "#....", "#....", "#....", "#...#", ".###."],
    "D": ["####.", "#...#", "#...#", "#...#", "#...#", "#...#", "####."],
    "E": ["#####", "#....", "#....", "####.", "#....", "#....", "#####"],
    "F": ["#####", "#....", "#....", "####.", "#....", "#....", "#...."],
    "G": [".###.", "#...#", "#....", "#.###", "#...#", "#...#", ".###."],
    "H": ["#...#", "#...#", "#...#", "#####", "#...#", "#...#", "#...#"],
    "I": [".###.", "..#..", "..#..", "..#..", "..#..", "..#..", ".###."],
    "J": ["..###", "...#.", "...#.", "...#.", "...#.", "#..#.", ".##.."],
    "K": ["#...#", "#..#.", "#.#..", "##...", "#.#..", "#..#.", "#...#"],
    "L": ["#....", "#....", "#....", "#....", "#....", "#....", "#####"],
    "M": ["#...#", "##.##", "#.#.#", "#.#.#", "#...#", "#...#", "#...#"],
    "N": ["#...#", "##..#", "#.#.#", "#..##", "#...#", "#...#", "#...#"],
    "O": [".###.", "#...#", "#...#", "#...#", "#...#", "#...#", ".###."],
    "P": ["####.", "#...#", "#...#", "####.", "#....", "#....", "#...."],
    "Q": [".###.", "#...#", "#...#", "#...#", "#.#.#", "#..#.", ".##.#"],
    "R": ["####.", "#...#", "#...#", "####.", "#.#..", "#..#.", "#...#"],
    "S": [".###.", "#...#", "#....", ".###.", "....#", "#...#", ".###."],
    "T": ["#####", "..#..", "..#..", "..#..", "..#..", "..#..", "..#.."],
    "U": ["#...#", "#...#", "#...#", "#...#", "#...#", "#...#", ".###."],
    "V": ["#...#", "#...#", "#...#", "#...#", "#...#", ".#.#.", "..#.."],
    "W": ["#...#", "#...#", "#...#", "#.#.#", "#.#.#", "##.##", "#...#"],
    "X": ["#...#", "#...#", ".#.#.", "..#..", ".#.#.", "#...#", "#...#"],
    "Y": ["#...#", "#...#", ".#.#.", "..#..", "..#..", "..#..", "..#.."],
    "Z": ["#####", "....#", "...#.", "..#..", ".#...", "#....", "#####"],
    " ": [".....", ".....", ".....", ".....", ".....", ".....", "....."],
    ".": [".....", ".....", ".....", ".....", ".....", ".##..", ".##.."],
    ",": [".....", ".....", ".....", ".....", ".##..", ".##..", ".#..."],
    "-": [".....", ".....", ".....", ".###.", ".....", ".....", "....."],
    "+": [".....", "..#..", "..#..", "#####", "..#..", "..#..", "....."],
    "/": ["....#", "....#", "...#.", "..#..", ".#...", "#....", "#...."],
    "%": ["##..#", "##..#", "...#.", "..#..", ".#...", "##..#", "##..#"],
    "(": ["..#..", ".#...", ".#...", ".#...", ".#...", ".#...", "..#.."],
    ")": ["..#..", "...#.", "...#.", "...#.", "...#.", "...#.", "..#.."],
    "?": [".###.", "#...#", "....#", "...#.", "..#..", ".....", "..#.."],
    "\u00b0": [".##..", "#..#.", ".##..", ".....", ".....", ".....", "....."],  # °
    "\u00d7": [".....", ".....", "#...#", ".#.#.", "..#..", ".#.#.", "#...#"],  # ×
    "\u03bc": [".....", "#...#", "#...#", "#...#", "#...#", "#...#", ".###."],  # µ(近似)
    "\u0394": ["..#..", "..#..", ".#.#.", ".#.#.", "#...#", "#...#", "#####"],  # Δ
    "=": [".....", ".....", "#####", ".....", "#####", ".....", "....."],
    ":": [".....", ".##..", ".##..", ".....", ".##..", ".##..", "....."],
}


def draw_text(r, x, y, s, scale=1, color=(0, 0, 0)):
    cx = x
    for ch in str(s):
        glyph = FONT5X7.get(ch) or FONT5X7.get(ch.upper(), FONT5X7["?"])
        for gy in range(7):
            row = glyph[gy]
            for gx in range(5):
                if row[gx] == "#":
                    for sy in range(scale):
                        for sx in range(scale):
                            r.set(cx + gx * scale + sx, y + gy * scale + sy, color)
        cx += 6 * scale
    return cx


def text_width(s, scale=1):
    return len(str(s)) * 6 * scale


# ---------------------------------------------------------------------------
# 布局
# ---------------------------------------------------------------------------
class Layout:
    def __init__(self, spec):
        fig = spec.get("figure", {})
        self.w = int(fig.get("width", 800))
        self.h = int(fig.get("height", 600))
        m = spec.get("margin", {})
        self.ml = int(m.get("l", 80))
        self.mr = int(m.get("r", 30))
        self.mt = int(m.get("t", 44))
        self.mb = int(m.get("b", 62))
        self.x0 = self.ml
        self.x1 = self.w - self.mr
        self.y0 = self.mt
        self.y1 = self.h - self.mb
        self.axes = spec.get("axes", {})
        self.ax = self.axes.get("x", {"min": 0, "max": 1, "scale": "linear"})
        self.ay = self.axes.get("y", {"min": 0, "max": 1, "scale": "linear"})

    def dx(self, xd):
        fx = _inv_scale_map(xd, self.ax)
        return self.x0 + fx * (self.x1 - self.x0)

    def dy(self, yd):
        fy = _inv_scale_map(yd, self.ay)
        return self.y1 - fy * (self.y1 - self.y0)

    def x_ticks(self):
        lo = float(self.ax.get("min", 0))
        hi = float(self.ax.get("max", 1))
        return nice_ticks(lo, hi, 6, self.ax.get("scale", "linear"))

    def y_ticks(self):
        lo = float(self.ay.get("min", 0))
        hi = float(self.ay.get("max", 1))
        return nice_ticks(lo, hi, 6, self.ay.get("scale", "linear"))


def _curve_color(c):
    col = c.get("color", [0, 0, 0])
    return "#%02x%02x%02x" % (col[0] % 256, col[1] % 256, col[2] % 256)


def _curve_points(d):
    pts = []
    xs = d.get("x", [])
    ys = d.get("y", [])
    for i in range(min(len(xs), len(ys))):
        pts.append((xs[i], ys[i]))
    return pts


def _load_curves(spec, data):
    """按曲线 id 把 spec 元数据与 recovered 数据合并。"""
    by_id = {c.get("id"): c for c in data.get("curves", [])}
    merged = []
    for c in spec.get("curves", []):
        cid = c.get("id")
        d = by_id.get(cid) or {}
        item = dict(c)
        item["points"] = _curve_points(d)
        item["n_points"] = len(item["points"])
        merged.append(item)
    return merged


# ---------------------------------------------------------------------------
# 渲染：SVG / PNG / PDF
# ---------------------------------------------------------------------------
def render_svg(spec, data, out):
    L = Layout(spec)
    s = []
    s.append('<svg xmlns="http://www.w3.org/2000/svg" width="%d" height="%d" '
             'viewBox="0 0 %d %d" font-family="Arial, Helvetica, sans-serif">'
             % (L.w, L.h, L.w, L.h))
    s.append('<desc>曲线数据恢复重绘；数据见 recovered_data.json，逐曲线 data-evidence-id 可溯源</desc>')
    s.append('<rect x="0" y="0" width="%d" height="%d" fill="#ffffff"/>' % (L.w, L.h))
    if spec.get("title"):
        s.append('<text x="%d" y="%d" text-anchor="middle" font-size="16" '
                 'font-weight="bold" fill="#111">%s</text>'
                 % (L.w / 2, L.mt / 2, _esc(spec["title"])))
    # 图框
    s.append('<g id="plot-box">')
    s.append('<rect x="%d" y="%d" width="%d" height="%d" fill="none" stroke="#000" '
             'stroke-width="1.2"/>' % (L.x0, L.y0, L.x1 - L.x0, L.y1 - L.y0))
    s.append('</g>')
    # 网格（可选，默认浅灰）
    if spec.get("grid", True):
        s.append('<g id="grid" stroke="#e5e5e5" stroke-width="0.6">')
        for t in L.x_ticks():
            x = L.dx(t)
            s.append('<line x1="%.2f" y1="%d" x2="%.2f" y2="%d"/>' % (x, L.y0, x, L.y1))
        for t in L.y_ticks():
            y = L.dy(t)
            s.append('<line x1="%d" y1="%.2f" x2="%d" y2="%.2f"/>' % (L.x0, y, L.x1, y))
        s.append('</g>')
    # 刻度
    s.append('<g id="ticks" stroke="#000" stroke-width="1">')
    for t in L.x_ticks():
        x = L.dx(t)
        s.append('<line x1="%.2f" y1="%d" x2="%.2f" y2="%d"/>' % (x, L.y1, x, L.y1 + 5))
    for t in L.y_ticks():
        y = L.dy(t)
        s.append('<line x1="%d" y1="%.2f" x2="%d" y2="%.2f"/>' % (L.x0 - 5, y, L.x0, y))
    s.append('</g>')
    # 刻度标签
    s.append('<g id="tick-labels" fill="#111" font-size="11">')
    for t in L.x_ticks():
        x = L.dx(t)
        s.append('<text x="%.2f" y="%d" text-anchor="middle">%s</text>'
                 % (x, L.y1 + 18, _esc(_fmt(t))))
    for t in L.y_ticks():
        y = L.dy(t)
        s.append('<text x="%d" y="%.2f" text-anchor="end" dominant-baseline="middle">%s</text>'
                 % (L.x0 - 8, y, _esc(_fmt(t))))
    s.append('</g>')
    # 轴标题
    ax = L.axes.get("x", {})
    ay = L.axes.get("y", {})
    xlabel = (ax.get("label", "x") or "x")
    ylabel = (ay.get("label", "y") or "y")
    if ax.get("unit"):
        xlabel += " (%s)" % ax["unit"]
    if ay.get("unit"):
        ylabel += " (%s)" % ay["unit"]
    s.append('<text x="%d" y="%d" text-anchor="middle" font-size="12">%s</text>'
             % ((L.x0 + L.x1) / 2, L.h - 14, _esc(xlabel)))
    s.append('<text x="%d" y="%d" text-anchor="middle" font-size="12" '
             'transform="rotate(-90 %d %d)">%s</text>'
             % (16, (L.y0 + L.y1) / 2, 16, (L.y0 + L.y1) / 2, _esc(ylabel)))
    # 曲线
    curves = _load_curves(spec, data)
    s.append('<g id="curves">')
    for i, c in enumerate(curves):
        ev = c.get("evidence_id", "ev_curve_%d" % i)
        color = _curve_color(c)
        pts = c["points"]
        if pts:
            d = "M " + " L ".join("%.3f %.3f" % (L.dx(p[0]), L.dy(p[1])) for p in pts)
            s.append('<path id="%s" data-evidence-id="%s" data-source-ref="%s" d="%s" '
                     'fill="none" stroke="%s" stroke-width="1.8" stroke-linejoin="round" '
                     'stroke-linecap="round"/>'
                     % (_esc(c.get("id", "c%d" % i)), _esc(ev),
                        _esc(c.get("source_ref", "")), d, color))
        if c.get("marker") in ("circle", "point"):
            for p in pts[:: max(1, len(pts) // 200)]:
                s.append('<circle cx="%.3f" cy="%.3f" r="2.2" fill="%s" data-evidence-id="%s"/>'
                         % (L.dx(p[0]), L.dy(p[1]), color, _esc(ev)))
    s.append('</g>')
    # 图例
    leg = spec.get("legend")
    if leg is not False and curves:
        pos = (leg or {}).get("position", "upper_right")
        lx = L.x1 - 12
        ly = L.y0 + 12
        if "left" in pos:
            lx = L.x0 + 12
        if "lower" in pos or "bottom" in pos:
            ly = L.y1 - 14 * len(curves) - 6
        s.append('<g id="legend" font-size="11" fill="#111">')
        for i, c in enumerate(curves):
            yy = ly + i * 16
            s.append('<line x1="%d" y1="%d" x2="%d" y2="%d" stroke="%s" stroke-width="2"/>'
                     % (lx, yy, lx + 22, yy, _curve_color(c)))
            s.append('<text x="%d" y="%d" dominant-baseline="middle">%s</text>'
                     % (lx + 26, yy, _esc(c.get("label", c.get("id", "")))))
        s.append('</g>')
    s.append('</svg>')
    os.makedirs(os.path.dirname(os.path.abspath(out)), exist_ok=True)
    with open(out, "w", encoding="utf-8") as f:
        f.write("\n".join(s))
    return out


def _render_scene_to_raster(spec, data, scale):
    L = Layout(spec)
    r = Raster(L.w * scale, L.h * scale, (255, 255, 255))
    black = (0, 0, 0)
    grey = (225, 225, 225)
    # 图框
    draw_line(r, L.x0 * scale, L.y0 * scale, L.x1 * scale, L.y0 * scale, black, max(1, scale))
    draw_line(r, L.x1 * scale, L.y0 * scale, L.x1 * scale, L.y1 * scale, black, max(1, scale))
    draw_line(r, L.x1 * scale, L.y1 * scale, L.x0 * scale, L.y1 * scale, black, max(1, scale))
    draw_line(r, L.x0 * scale, L.y1 * scale, L.x0 * scale, L.y0 * scale, black, max(1, scale))
    if spec.get("grid", True):
        for t in L.x_ticks():
            x = int(L.dx(t) * scale)
            draw_line(r, x, L.y0 * scale, x, L.y1 * scale, grey, 1)
        for t in L.y_ticks():
            y = int(L.dy(t) * scale)
            draw_line(r, L.x0 * scale, y, L.x1 * scale, y, grey, 1)
    for t in L.x_ticks():
        x = int(L.dx(t) * scale)
        draw_line(r, x, L.y1 * scale, x, L.y1 * scale + 5 * scale, black, max(1, scale))
        draw_text(r, x - text_width(_fmt(t), scale) // 2, L.y1 * scale + 8 * scale,
                  _fmt(t), scale, black)
    for t in L.y_ticks():
        y = int(L.dy(t) * scale)
        draw_line(r, L.x0 * scale - 5 * scale, y, L.x0 * scale, y, black, max(1, scale))
        lab = _fmt(t)
        draw_text(r, L.x0 * scale - 8 * scale - text_width(lab, scale), y - 3 * scale,
                  lab, scale, black)
    ax = L.axes.get("x", {})
    ay = L.axes.get("y", {})
    xlabel = (ax.get("label", "x") or "x")
    ylabel = (ay.get("label", "y") or "y")
    if ax.get("unit"):
        xlabel += " (%s)" % ax["unit"]
    if ay.get("unit"):
        ylabel += " (%s)" % ay["unit"]
    draw_text(r, (L.x0 + L.x1) * scale // 2 - text_width(xlabel, scale) // 2,
              (L.h - 16) * scale, xlabel, scale, black)
    # y 轴标题竖排（逐字符）
    yy = (L.y0 + L.y1) * scale // 2 - len(ylabel) * 3 * scale
    for ch in ylabel:
        draw_text(r, 12 * scale, yy, ch, scale, black)
        yy += 7 * scale
    curves = _load_curves(spec, data)
    for i, c in enumerate(curves):
        col = (c.get("color", [0, 0, 0])[0] % 256,
               c.get("color", [0, 0, 0])[1] % 256,
               c.get("color", [0, 0, 0])[2] % 256)
        pts = c["points"]
        for a, b in zip(pts, pts[1:]):
            draw_line(r, L.dx(a[0]) * scale, L.dy(a[1]) * scale,
                      L.dx(b[0]) * scale, L.dy(b[1]) * scale, col, max(1, 2 * scale))
    # 图例
    leg = spec.get("legend")
    if leg is not False and curves:
        pos = (leg or {}).get("position", "upper_right")
        lx = L.x1 * scale - 10 * scale
        ly = L.y0 * scale + 10 * scale
        if "left" in pos:
            lx = L.x0 * scale + 10 * scale
        if "lower" in pos or "bottom" in pos:
            ly = L.y1 * scale - 16 * scale * len(curves) - 4 * scale
        for i, c in enumerate(curves):
            yy = ly + i * 16 * scale
            col = (c.get("color", [0, 0, 0])[0] % 256,
                   c.get("color", [0, 0, 0])[1] % 256,
                   c.get("color", [0, 0, 0])[2] % 256)
            draw_line(r, lx, yy, lx + 22 * scale, yy, col, max(1, 2 * scale))
            draw_text(r, lx + 26 * scale, yy - 3 * scale,
                      c.get("label", c.get("id", "")), scale, black)
    if spec.get("title"):
        draw_text(r, (L.w * scale - text_width(spec["title"], scale)) // 2,
                  (L.mt // 2 - 4) * scale, spec["title"], scale, black)
    # 2x2 下采样得到抗锯齿结果
    out = Raster(L.w, L.h, (255, 255, 255))
    for y in range(L.h):
        base = y * L.w
        for x in range(L.w):
            rs = gs = bs = 0
            for sy in range(scale):
                row = (y * scale + sy) * r.w
                for sx in range(scale):
                    j = (row + x * scale + sx) * 3
                    rs += r.rgb[j]
                    gs += r.rgb[j + 1]
                    bs += r.rgb[j + 2]
            n = scale * scale
            i = (base + x) * 3
            out.rgb[i] = rs // n
            out.rgb[i + 1] = gs // n
            out.rgb[i + 2] = bs // n
    return out


def render_png(spec, data, out, scale=2):
    r = _render_scene_to_raster(spec, data, scale)
    os.makedirs(os.path.dirname(os.path.abspath(out)), exist_ok=True)
    write_png(out, r.w, r.h, r.rgb)
    return out


def _pdf_escape(s):
    return (str(s).replace("\\", "\\\\").replace("(", "\\(")
            .replace(")", "\\)"))


def render_pdf(spec, data, out):
    L = Layout(spec)
    W, H = L.w, L.h
    ops = []
    # 背景
    ops.append("1 1 1 rg 0 0 %d %d re f" % (W, H))
    ops.append("0 0 0 RG 1.2 w")
    ops.append("%d %d m %d %d l S" % (L.x0, H - L.y0, L.x1, H - L.y0))
    ops.append("%d %d m %d %d l S" % (L.x1, H - L.y0, L.x1, H - L.y1))
    ops.append("%d %d m %d %d l S" % (L.x1, H - L.y1, L.x0, H - L.y1))
    ops.append("%d %d m %d %d l S" % (L.x0, H - L.y1, L.x0, H - L.y0))
    if spec.get("grid", True):
        ops.append("0.89 0.89 0.89 RG 0.5 w")
        for t in L.x_ticks():
            x = L.dx(t)
            ops.append("%.2f %d m %.2f %d l S" % (x, H - L.y0, x, H - L.y1))
        for t in L.y_ticks():
            y = H - L.dy(t)
            ops.append("%d %.2f m %d %.2f l S" % (L.x0, y, L.x1, y))
    ops.append("0 0 0 RG 0.8 w")
    for t in L.x_ticks():
        x = L.dx(t)
        ops.append("%.2f %d m %.2f %d l S" % (x, H - L.y1, x, H - L.y1 - 5))
    for t in L.y_ticks():
        y = H - L.dy(t)
        ops.append("%d %.2f m %d %.2f l S" % (L.x0 - 5, y, L.x0, y))
    # 文本
    ops.append("BT /F1 10 Tf 0 0 0 rg")
    for t in L.x_ticks():
        x = L.dx(t)
        ops.append("1 0 0 1 %.2f %d Tm (%s) Tj" % (x - 8, H - L.y1 - 20, _pdf_escape(_fmt(t))))
    for t in L.y_ticks():
        y = H - L.dy(t)
        lab = _pdf_escape(_fmt(t))
        ops.append("1 0 0 1 %d %.2f Tm (%s) Tj" % (L.x0 - 30, y - 4, lab))
    ops.append("ET")
    # 曲线
    curves = _load_curves(spec, data)
    for c in curves:
        col = c.get("color", [0, 0, 0])
        ops.append("%.3f %.3f %.3f RG 1.8 w" % (col[0] / 255, col[1] / 255, col[2] / 255))
        pts = c["points"]
        if pts:
            path = "%.3f %.3f m" % (L.dx(pts[0][0]), H - L.dy(pts[0][1]))
            for p in pts[1:]:
                path += " %.3f %.3f l" % (L.dx(p[0]), H - L.dy(p[1]))
            ops.append(path + " S")
    # 标题（可选）
    if spec.get("title"):
        ops.append("BT /F1 12 Tf 0 0 0 rg 1 0 0 1 %d %d Tm (%s) Tj ET"
                   % (W // 2 - 30, H - L.mt // 2 - 6, _pdf_escape(spec["title"])))
    content = "\n".join(ops).encode("latin-1", "replace")
    objs = []
    objs.append("<< /Type /Catalog /Pages 2 0 R >>")
    objs.append("<< /Type /Pages /Kids [3 0 R] /Count 1 >>")
    objs.append("<< /Type /Page /Parent 2 0 R /MediaBox [0 0 %d %d] "
                "/Contents 4 0 R /Resources << /Font << /F1 5 0 R >> >> >>" % (W, H))
    objs.append("<< /Length %d >>\nstream\n%s\nendstream" % (len(content), content.decode("latin-1")))
    objs.append("<< /Type /Font /Subtype /Type1 /BaseFont /Helvetica >>")
    out_pdf = bytearray()
    out_pdf += b"%PDF-1.4\n"
    offsets = [0]
    for i, body in enumerate(objs, 1):
        offsets.append(len(out_pdf))
        out_pdf += ("%d 0 obj\n" % i).encode("latin-1")
        out_pdf += body.encode("latin-1") + b"\nendobj\n"
    xref_pos = len(out_pdf)
    out_pdf += ("xref\n0 %d\n" % (len(objs) + 1)).encode("latin-1")
    out_pdf += b"0000000000 65535 f \n"
    for off in offsets[1:]:
        out_pdf += ("%010d 00000 n \n" % off).encode("latin-1")
    out_pdf += ("trailer\n<< /Size %d /Root 1 0 R >>\nstartxref\n%d\n%%%%EOF\n"
                % (len(objs) + 1, xref_pos)).encode("latin-1")
    os.makedirs(os.path.dirname(os.path.abspath(out)), exist_ok=True)
    with open(out, "wb") as f:
        f.write(out_pdf)
    return out


# ---------------------------------------------------------------------------
# 证据与结果合并
# ---------------------------------------------------------------------------
def _region(box):
    return {"x0": box[0], "y0": box[1], "x1": box[2], "y1": box[3]}


def build_evidence(spec, trace_results, box, source_name, now):
    ev = []
    prov = []
    eid = 0
    x = spec.get("axes", {}).get("x", {})
    y = spec.get("axes", {}).get("y", {})
    eid += 1
    ev.append({
        "id": "ev_%03d" % eid, "claim_kind": "axis_calibration",
        "claim": "x 轴范围 [%s, %s]（scale=%s）" % (x.get("min"), x.get("max"),
                                                   x.get("scale", "linear")),
        "source_ref": source_name,
        "locator": {"image": source_name, "kind": "axis", "axis": "x", "region": _region(box)},
        "quote": x.get("quote") or "读图得到的刻度数值范围：%s .. %s" % (x.get("min"), x.get("max")),
        "status": spec.get("x_status", "confirmed"), "basis": "vision",
        "maps_to": ["axes.x"], "notes": "无 OCR，刻度数值由 Agent 读图录入"})
    eid += 1
    ev.append({
        "id": "ev_%03d" % eid, "claim_kind": "axis_calibration",
        "claim": "y 轴范围 [%s, %s]（scale=%s）" % (y.get("min"), y.get("max"),
                                                   y.get("scale", "linear")),
        "source_ref": source_name,
        "locator": {"image": source_name, "kind": "axis", "axis": "y", "region": _region(box)},
        "quote": y.get("quote") or "读图得到的刻度数值范围：%s .. %s" % (y.get("min"), y.get("max")),
        "status": spec.get("y_status", "confirmed"), "basis": "vision",
        "maps_to": ["axes.y"], "notes": "无 OCR，刻度数值由 Agent 读图录入"})
    for i, c in enumerate(spec.get("curves", [])):
        eid += 1
        cid = c.get("id", "c%d" % i)
        n = next((len(t.get("pixels", [])) for t in trace_results if t.get("id") == cid), 0)
        ev.append({
            "id": "ev_%03d" % eid, "claim_kind": "curve_trace",
            "claim": "曲线 %s（%s）由 %d 个像素列恢复为数据点" % (cid, c.get("label", ""), n),
            "source_ref": source_name,
            "locator": {"image": source_name, "kind": "curve", "axis": None,
                        "region": _region(box), "color": c.get("color")},
            "quote": "逐列取颜色 #%02x%02x%02x 像素的中位 y（5 点中值平滑）"
                     % tuple(c.get("color", [0, 0, 0])),
            "status": "inferred", "basis": "pixel",
            "maps_to": [cid], "notes": "抗锯齿/图例遮挡可致 ±1–2 px 偏差"})
        prov.append({"element": cid, "kind": "curve", "evidence_id": "ev_%03d" % eid,
                     "source_ref": source_name, "mapping": "pixel->data",
                     "version": "v1", "confirmed": True})
    return ev, prov


# ---------------------------------------------------------------------------
# 结果合并
# ---------------------------------------------------------------------------
def merge_result(result_path, evidence_path, spec_path, data_path, work, out_dir):
    res = load_json(result_path) or {"case_id": "unknown", "status": "partial"}
    ev = load_json(evidence_path) or []
    spec = load_json(spec_path) or {}
    data = load_json(data_path) or {}
    now = now_iso()
    res["evidence_map"] = ev if isinstance(ev, list) else []
    res["recovered_data"] = data.get("curves", [])
    res["provenance"] = (res.get("provenance", []) or []) + [
        p for p in (data.get("provenance", []) or []) if p not in res.get("provenance", [])
    ]
    src = spec.get("source")
    res["sources"] = [{"ref": src or "input_image", "path": "/input/" + (src or ""),
                       "used_for": "曲线追踪与坐标标定"},
                      {"ref": "case.json", "path": "/input/case.json", "used_for": "案例契约"},
                      {"ref": "task.md", "path": "/input/task.md", "used_for": "总体要求"}]
    # 产物登记（按目录中真实存在的文件回填）
    res["primary_outputs"] = []
    res["editable_source_files"] = []
    res["export_files"] = []
    known = [
        ("figure.svg", "svg", "editable"),
        ("recovered_data.json", "json", "editable"),
        ("figure.png", "png", "export"),
        ("figure.pdf", "pdf", "export"),
    ]
    for name, fmt, kind in known:
        p = os.path.join(out_dir, name)
        if not os.path.exists(p):
            continue
        size = os.path.getsize(p)
        if kind == "editable":
            res["editable_source_files"].append({"path": name, "kind": fmt,
                                                 "editable": True, "bytes": size})
            if fmt == "svg":
                res["primary_outputs"].append({"path": name, "kind": "svg"})
        else:
            entry = {"path": name, "format": fmt, "bytes": size}
            if fmt == "png":
                entry.update({"width_px": spec.get("figure", {}).get("width", 800),
                              "height_px": spec.get("figure", {}).get("height", 600),
                              "dpi": 96, "color_space": "RGB", "tool": "stdlib-png"})
            res["export_files"].append(entry)
    # 数据文件
    for c in data.get("curves", []):
        csvname = c.get("path")
        if csvname and os.path.exists(os.path.join(out_dir, csvname)):
            res["editable_source_files"].append({"path": csvname, "kind": "csv",
                                                 "editable": True,
                                                 "bytes": os.path.getsize(os.path.join(out_dir, csvname))})
            res["primary_outputs"].append({"path": csvname, "kind": "csv"})
    # 状态判定
    has_svg = os.path.exists(os.path.join(out_dir, "figure.svg"))
    has_data = bool(data.get("curves"))
    if has_svg and has_data:
        res["status"] = "complete"
    elif has_svg or has_data:
        res["status"] = "partial"
    else:
        res["status"] = "failed"
    res["change_log"] = (res.get("change_log") or []) + [
        {"time": now, "action": "merge", "detail": "合并 evidence_map/provenance 与产物清单"}
    ]
    save_json(result_path, res)
    return res


# ---------------------------------------------------------------------------
# 校验
# ---------------------------------------------------------------------------
def validate_result(result_path, out_dir):
    issues, warnings = [], []
    if not os.path.exists(result_path):
        return ["result.json 不存在"], []
    res = load_json(result_path)
    if not isinstance(res, dict):
        return ["result.json 不是合法 JSON 对象"], []
    for key in ("case_id", "status", "sources", "uncertainty", "change_log"):
        if key not in res:
            issues.append("缺少字段 %s" % key)
    for key in ("evidence_map", "provenance", "editable_source_files", "export_files"):
        if key not in res:
            warnings.append("缺少字段 %s（建议补空数组）" % key)
    # 证据溯源校验
    for i, e in enumerate(res.get("evidence_map", [])):
        if not e.get("locator"):
            issues.append("evidence_map[%d] 缺少 locator" % i)
        if not e.get("quote"):
            issues.append("evidence_map[%d] 缺少逐字 quote" % i)
    # 产物存在性与格式
    for f in res.get("editable_source_files", []):
        p = os.path.join(out_dir, f.get("path", ""))
        if not os.path.exists(p):
            issues.append("editable 产物缺失: %s" % f.get("path"))
    for f in res.get("export_files", []):
        p = os.path.join(out_dir, f.get("path", ""))
        if not os.path.exists(p):
            issues.append("导出产物缺失: %s" % f.get("path"))
    svg = os.path.join(out_dir, "figure.svg")
    if os.path.exists(svg):
        try:
            ET.parse(svg)
        except Exception as e:
            issues.append("figure.svg 无法解析: %s" % e)
    png = os.path.join(out_dir, "figure.png")
    if os.path.exists(png):
        with open(png, "rb") as f:
            head = f.read(8)
        if head != b"\x89PNG\r\n\x1a\n":
            issues.append("figure.png 签名不正确")
    pdf = os.path.join(out_dir, "figure.pdf")
    if os.path.exists(pdf):
        with open(pdf, "rb") as f:
            head = f.read(5)
        if head != b"%PDF-":
            issues.append("figure.pdf 不以 %%PDF- 开头")
    return issues, warnings
