#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""core.py — 曲线图片数据恢复与可编辑重绘的实现层（纯 Python 标准库）。

职责边界
--------
本模块只做确定性、可复核的计算与产物生成；“看图像、读坐标、判标度”这类
需要视觉理解的步骤由运行 Agent 依据 SKILL.md 完成，并把观察结果写成
`digitize_spec.json` 交给本模块。这样把「可机器复核的数学/渲染」与「需视觉
的证据」分开，避免把 Agent 的猜测写进不可审计的代码。

功能：
  1. 输入发现与容错读取（utf-8-sig / 坏 JSON / 大文件上限）
  2. 图片头解析（PNG/JPEG/TIFF 宽高、位深、DPI）与纯标准库 PNG 解码/编码
  3. 坐标标定：线性 / log10 轴映射、残差、刻度校验、置信分级
  4. 曲线追踪：颜色采样、单值/多值排序、显式点、逐点不确定性估计
  5. 可编辑 SVG 渲染与外部渲染器导出（subprocess，缺失时诚实降级）
  6. result.json 骨架 / 合并 / 校验

约定：除少量明确说明的函数外，本模块通过抛出 ValueError 报告错误；
`main.py` 在命令边界统一捕获并写 failed 结果，保证进程不崩溃。
"""
import csv
import io
import json
import math
import os
import shutil
import struct
import subprocess
import sys
import tempfile
import time
import zlib
from collections import defaultdict

try:
    import xml.etree.ElementTree as ET
except Exception:  # pragma: no cover
    ET = None

# ---------------------------------------------------------------------------
# 基础工具
# ---------------------------------------------------------------------------

MAX_FILE_BYTES = 5 * 1024 * 1024  # 单材料文件上限，超过跳过并记录
MAX_JSON_BYTES = 2 * 1024 * 1024
TIME_FMT = "%Y-%m-%dT%H:%M:%SZ"


def now_iso():
    return time.strftime(TIME_FMT, time.gmtime())


def load_json(path, max_bytes=MAX_JSON_BYTES):
    """读取 JSON；坏编码/坏语法/超限时返回 None 并给出错误字符串。"""
    try:
        if os.path.getsize(path) > max_bytes:
            return None, "file exceeds %d bytes" % max_bytes
    except OSError as e:
        return None, "stat failed: %s" % e
    for enc in ("utf-8-sig", "utf-8", "latin-1"):
        try:
            with open(path, "r", encoding=enc) as f:
                return json.load(f), None
        except (UnicodeDecodeError, ValueError):
            continue
    # 最后一个可能失败在 json 语法，返回统一错误
    try:
        with open(path, "r", encoding="utf-8", errors="replace") as f:
            json.load(f)
    except ValueError as e:
        return None, "json parse failed: %s" % e
    return None, "unreadable json"


def save_json(path, obj, atomic=True):
    """原子写 JSON（先写临时文件再替换）。"""
    d = os.path.dirname(os.path.abspath(path)) or "."
    os.makedirs(d, exist_ok=True)
    tmp = os.path.join(d, ".tmp_%d_%d.json" % (os.getpid(), int(time.time() * 1000)))
    try:
        with open(tmp, "w", encoding="utf-8") as f:
            json.dump(obj, f, ensure_ascii=False, indent=2)
        if atomic:
            os.replace(tmp, path)
        else:
            shutil.copyfile(tmp, path)
    finally:
        if os.path.exists(tmp):
            try:
                os.remove(tmp)
            except OSError:
                pass


def read_text_any(path, max_bytes=MAX_FILE_BYTES):
    """容错读文本；返回 (text, warning)。"""
    warning = None
    try:
        if os.path.getsize(path) > max_bytes:
            return None, "file exceeds %d bytes" % max_bytes
    except OSError as e:
        return None, "stat failed: %s" % e
    for enc in ("utf-8-sig", "utf-8", "gb18030", "latin-1"):
        try:
            with open(path, "r", encoding=enc) as f:
                return f.read(), warning
        except UnicodeDecodeError:
            warning = "decode failed with %s" % enc
    with open(path, "r", encoding="utf-8", errors="replace") as f:
        return f.read(), "undecodable text replaced"


def clamp(v, lo, hi):
    return max(lo, min(hi, v))


def fmt_num(v, nd=6):
    """数值→短字符串，避免浮点噪声。"""
    if v is None:
        return ""
    if isinstance(v, float):
        if v == int(v) and abs(v) < 1e15:
            return str(int(v))
        return ("%.*g" % (nd, v))
    return str(v)


def esc_xml(s):
    return (str(s).replace("&", "&amp;").replace("<", "&lt;")
            .replace(">", "&gt;").replace('"', "&quot;"))


# ---------------------------------------------------------------------------
# 输入发现与 case/task 扫描
# ---------------------------------------------------------------------------

IMAGE_EXTS = (".png", ".jpg", ".jpeg", ".tif", ".tiff", ".bmp", ".gif", ".webp")
MATERIAL_EXTS = IMAGE_EXTS + (".pdf", ".csv", ".tsv", ".txt", ".json", ".md")


def _find_files(root, exts=None, recurse=True, max_files=200):
    out = []
    if not os.path.isdir(root):
        return out
    for dirpath, _dirs, names in os.walk(root):
        for n in sorted(names):
            if exts is None or n.lower().endswith(exts):
                out.append(os.path.join(dirpath, n))
                if len(out) >= max_files:
                    return out
        if not recurse:
            break
    return out


def discover_inputs(input_dir):
    """发现 /input 下的 case/task 与材料文件，返回 (case_path, task_path, materials, warnings)。"""
    warnings = []
    case_path = os.path.join(input_dir, "case.json")
    if not os.path.exists(case_path):
        alt = _find_files(input_dir, (".json",), recurse=True, max_files=50)
        alt = [p for p in alt if os.path.basename(p).lower() != "task.json"]
        case_path = alt[0] if alt else case_path
        if not os.path.exists(case_path):
            warnings.append("case.json not found")
    task_path = os.path.join(input_dir, "task.md")
    if not os.path.exists(task_path):
        alt = [p for p in _find_files(input_dir, (".md",), recurse=True, max_files=50)
               if "task" in os.path.basename(p).lower()]
        task_path = alt[0] if alt else task_path
        if not os.path.exists(task_path):
            warnings.append("task.md not found")
    materials = []
    for p in _find_files(input_dir, MATERIAL_EXTS):
        base = os.path.basename(p).lower()
        if base in ("case.json", "task.md"):
            continue
        if os.path.getsize(p) > MAX_FILE_BYTES:
            warnings.append("skip oversized material: %s" % p)
            continue
        materials.append(p)
    return case_path, task_path, materials, warnings


def _get_case_id(case_obj, case_path):
    for k in ("case_id", "caseId", "id", "challenge_id"):
        if isinstance(case_obj, dict) and case_obj.get(k):
            return str(case_obj[k])
    if case_path and os.path.basename(case_path).lower() != "case.json":
        return os.path.splitext(os.path.basename(case_path))[0]
    return "unknown"


def _extract_contract(case_obj):
    """提取 case 的输出契约。

    兼容三种形态：
      - {"output_contract": {"field": default, ...}}
      - {"output_contract": ["field", ...]}
      - {"output_contract": {"required_files": [...], "fields": {...}}}
    返回 (contract_keys, required_files)。
    """
    if not isinstance(case_obj, dict):
        return [], []
    oc = case_obj.get("output_contract")
    keys, files = [], []
    if isinstance(oc, dict):
        for k, v in oc.items():
            if k in ("required_files", "required_outputs", "files") and isinstance(v, list):
                files.extend([str(x) for x in v])
            else:
                keys.append(k)
        # 若 fields 子结构存在，也并入
        for sub in ("fields", "result_fields"):
            subv = oc.get(sub)
            if isinstance(subv, dict):
                keys.extend(subv.keys())
            elif isinstance(subv, list):
                keys.extend([str(x) for x in subv])
    elif isinstance(oc, list):
        keys = [str(x) for x in oc]
    # 去重保序
    seen = set()
    uniq = []
    for k in keys:
        if k not in seen:
            seen.add(k)
            uniq.append(k)
    return uniq, files


def scan_cases_and_tasks(case_path, task_path):
    """返回 case 摘要，供骨架与后续阶段使用。"""
    summary = {
        "case_id": "unknown", "case_path": case_path, "task_path": task_path,
        "case_keys": [], "output_contract_keys": [], "required_files": [],
        "task_title": "", "warnings": [],
    }
    if case_path and os.path.exists(case_path):
        obj, err = load_json(case_path)
        if err:
            summary["warnings"].append("case.json unreadable: %s" % err)
        elif isinstance(obj, dict):
            summary["case_id"] = _get_case_id(obj, case_path)
            summary["case_keys"] = sorted(obj.keys())
            summary["output_contract_keys"], summary["required_files"] = _extract_contract(obj)
            summary["task_title"] = str(obj.get("title") or obj.get("task") or "")
    if task_path and os.path.exists(task_path):
        text, _ = read_text_any(task_path)
        if text:
            for line in text.splitlines():
                line = line.strip()
                if line.startswith("#"):
                    summary["task_title"] = summary["task_title"] or line.lstrip("# ").strip()
                    break
    return summary


# ---------------------------------------------------------------------------
# 图片头解析与纯标准库 PNG 解码/编码
# ---------------------------------------------------------------------------

def _parse_png_header(path):
    with open(path, "rb") as f:
        sig = f.read(8)
        if sig != b"\x89PNG\r\n\x1a\n":
            raise ValueError("not a PNG")
        while True:
            hdr = f.read(8)
            if len(hdr) < 8:
                raise ValueError("truncated PNG")
            length = struct.unpack(">I", hdr[:4])[0]
            ctype = hdr[4:8]
            if ctype == b"IHDR":
                chunk = f.read(length + 4)
                w, h, bd, ct = struct.unpack(">IIBB", chunk[:10])
                return {"width": w, "height": h, "bit_depth": bd,
                        "color_type": ct, "format": "png", "dpi": None}
            f.seek(length + 4, 1)


def _parse_jpeg_header(path):
    with open(path, "rb") as f:
        if f.read(2) != b"\xff\xd8":
            raise ValueError("not a JPEG")
        w = h = dpi = None
        f.seek(2)
        while True:
            marker = f.read(2)
            if len(marker) < 2 or marker[0] != 0xFF:
                break
            m = marker[1]
            if m in (0xD8, 0x01) or (0xD0 <= m <= 0xD7):
                continue
            seg = f.read(2)
            if len(seg) < 2:
                break
            ln = struct.unpack(">H", seg)[0]
            body = f.read(max(0, ln - 2))
            if m == 0xE0 and len(body) >= 12:  # JFIF APP0 密度
                units = body[7]
                if units == 1:
                    xd = struct.unpack(">H", body[8:10])[0]
                    yd = struct.unpack(">H", body[10:12])[0]
                    dpi = (xd, yd) if (xd and yd) else None
                elif units == 2:
                    xd = struct.unpack(">H", body[8:10])[0]
                    yd = struct.unpack(">H", body[10:12])[0]
                    dpi = (int(round(xd * 2.54)), int(round(yd * 2.54))) if (xd and yd) else None
            elif m in (0xC0, 0xC1, 0xC2, 0xC3, 0xC5, 0xC6, 0xC7, 0xC9,
                       0xCA, 0xCB, 0xCD, 0xCE, 0xCF) and len(body) >= 5:
                h = struct.unpack(">H", body[1:3])[0]
                w = struct.unpack(">H", body[3:5])[0]
                break
            f.seek(ln - 2, 1)
        if w and h:
            return {"width": w, "height": h, "format": "jpeg", "dpi": dpi}
        raise ValueError("no SOF dimension found")


def _parse_tiff_header(path):
    with open(path, "rb") as f:
        hdr = f.read(8)
        if len(hdr) < 8:
            raise ValueError("truncated TIFF")
        if hdr[:2] == b"II":
            endian = "<"
        elif hdr[:2] == b"MM":
            endian = ">"
        else:
            raise ValueError("not a TIFF")
        magic = struct.unpack(endian + "H", hdr[2:4])[0]
        if magic != 42:
            raise ValueError("not a TIFF")
        ifd_off = struct.unpack(endian + "I", hdr[4:8])[0]
        f.seek(ifd_off)
        n = struct.unpack(endian + "H", f.read(2))[0]
        w = h = xres = yres = unit = None
        for _ in range(min(n, 64)):
            ent = f.read(12)
            if len(ent) < 12:
                break
            tag, typ = struct.unpack(endian + "HH", ent[:4])
            cnt, val = struct.unpack(endian + "II", ent[4:12])
            if typ == 3 and cnt == 1:  # SHORT
                val = struct.unpack(endian + "H", ent[8:10])[0]
            if tag == 256:
                w = val
            elif tag == 257:
                h = val
            elif tag == 282 and typ == 5:  # RATIONAL
                f.seek(val)
                num, den = struct.unpack(endian + "II", f.read(8))
                xres = num / den if den else None
            elif tag == 283 and typ == 5:
                f.seek(val)
                num, den = struct.unpack(endian + "II", f.read(8))
                yres = num / den if den else None
            elif tag == 296 and typ == 3:
                unit = val
        dpi = None
        if xres:
            dpi = (xres, yres if yres else xres)
            if unit == 3:
                dpi = (xres * 2.54, (yres or xres) * 2.54)
        if w and h:
            return {"width": w, "height": h, "format": "tiff", "dpi": dpi}
        raise ValueError("no dimension found")


def probe_image(path):
    """返回图片摘要 dict（width/height/dpi/format）或抛 ValueError。"""
    low = path.lower()
    if low.endswith(".png"):
        return _parse_png_header(path)
    if low.endswith((".jpg", ".jpeg")):
        return _parse_jpeg_header(path)
    if low.endswith((".tif", ".tiff")):
        return _parse_tiff_header(path)
    raise ValueError("unsupported image format for header probe: %s" % path)


def _paeth(a, b, c):
    p = a + b - c
    pa = abs(p - a)
    pb = abs(p - b)
    pc = abs(p - c)
    if pa <= pb and pa <= pc:
        return a
    if pb <= pc:
        return b
    return c


def decode_png(path):
    """解码 8-bit RGB/RGBA PNG，返回 PngImage。

    只支持 color_type 2 (RGB) 与 6 (RGBA)，bit_depth 8；其他类型抛异常，
    由上层降级为「视觉读点」并如实标注。
    """
    with open(path, "rb") as f:
        data = f.read()
    if data[:8] != b"\x89PNG\r\n\x1a\n":
        raise ValueError("not a PNG")
    pos = 8
    width = height = bit_depth = color_type = None
    idat = bytearray()
    while pos + 8 <= len(data):
        length = struct.unpack(">I", data[pos:pos + 4])[0]
        ctype = data[pos + 4:pos + 8]
        chunk = data[pos + 8:pos + 8 + length]
        if ctype == b"IHDR":
            width, height, bit_depth, color_type, _c, _f, _i = struct.unpack(
                ">IIBBBBB", chunk[:13])
        elif ctype == b"IDAT":
            idat += chunk
        elif ctype == b"IEND":
            break
        pos += 12 + length
    if width is None or height is None:
        raise ValueError("PNG missing IHDR")
    if bit_depth != 8:
        raise ValueError("PNG bit depth %d unsupported (need 8-bit)" % bit_depth)
    if color_type not in (2, 6):
        raise ValueError("PNG color type %d unsupported (need RGB/RGBA)" % color_type)
    channels = 4 if color_type == 6 else 3
    bpp = channels
    stride = width * channels
    raw = zlib.decompress(bytes(idat))
    expected = height * (stride + 1)
    if len(raw) < expected:
        raise ValueError("PNG IDAT truncated: %d < %d" % (len(raw), expected))
    pixels = bytearray(width * height * channels)
    prev = bytearray(stride)
    p = 0
    for y in range(height):
        ftype = raw[p]
        p += 1
        line = bytearray(raw[p:p + stride])
        p += stride
        for i in range(stride):
            a = line[i - bpp] if i >= bpp else 0
            b = prev[i]
            c = prev[i - bpp] if i >= bpp else 0
            v = line[i]
            if ftype == 1:
                v = (v + a) & 0xFF
            elif ftype == 2:
                v = (v + b) & 0xFF
            elif ftype == 3:
                v = (v + ((a + b) >> 1)) & 0xFF
            elif ftype == 4:
                v = (v + _paeth(a, b, c)) & 0xFF
            line[i] = v
        pixels[y * stride:(y + 1) * stride] = line
        prev = line
    return PngImage(width, height, channels, bytes(pixels))


class PngImage:
    __slots__ = ("width", "height", "channels", "pixels")

    def __init__(self, width, height, channels, pixels):
        self.width = width
        self.height = height
        self.channels = channels
        self.pixels = pixels

    def rgb(self, x, y):
        i = (y * self.width + x) * self.channels
        p = self.pixels
        return p[i], p[i + 1], p[i + 2]


def encode_png(path, width, height, rgb_rows):
    """写 8-bit RGB PNG（rgb_rows: 每行 bytes，长度 width*3）。"""
    sig = b"\x89PNG\r\n\x1a\n"

    def chunk(ctype, payload):
        return (struct.pack(">I", len(payload)) + ctype + payload
                + struct.pack(">I", zlib.crc32(ctype + payload) & 0xFFFFFFFF))

    ihdr = struct.pack(">IIBBBBB", width, height, 8, 2, 0, 0, 0)
    raw = b"".join(b"\x00" + row for row in rgb_rows)
    idat = zlib.compress(raw, 9)
    with open(path, "wb") as f:
        f.write(sig + chunk(b"IHDR", ihdr) + chunk(b"IDAT", idat) + chunk(b"IEND", b""))


# ---------------------------------------------------------------------------
# 坐标标定
# ---------------------------------------------------------------------------

def fit_affine(pairs):
    """最小二乘拟合 value = slope * px + intercept；返回 dict 或 None。"""
    n = len(pairs)
    if n < 2:
        return None
    sx = sy = sxx = sxy = 0.0
    for px, v in pairs:
        sx += px
        sy += v
        sxx += px * px
        sxy += px * v
    denom = n * sxx - sx * sx
    if abs(denom) < 1e-12:
        return None
    slope = (n * sxy - sx * sy) / denom
    intercept = (sy - slope * sx) / n
    resid = [v - (slope * px + intercept) for px, v in pairs]
    rms = (sum(r * r for r in resid) / n) ** 0.5
    return {"slope": slope, "intercept": intercept, "rms": rms, "residuals": resid}


def fit_log10(pairs):
    lp = [(px, math.log10(v)) for px, v in pairs if v is not None and v > 0]
    if len(lp) < 2:
        return None
    r = fit_affine(lp)
    if r is None:
        return None
    return {"slope": r["slope"], "intercept": r["intercept"],
            "rms_decades": r["rms"], "residuals_decades": r["residuals"]}


class AxisMap:
    """一个坐标轴的像素↔数据映射（线性或 log10）。"""

    def __init__(self, name, scale, vmin, vmax, params, label="", unit="",
                 anchor_count=0, residual=None, confidence="unknown"):
        self.name = name
        self.scale = scale          # "linear" | "log10" | "unknown"
        self.vmin = vmin
        self.vmax = vmax
        self.params = params        # linear: {slope,intercept,rms}; log10: {slope,intercept,rms_decades}
        self.label = label
        self.unit = unit
        self.anchor_count = anchor_count
        self.residual = residual
        self.confidence = confidence  # confirmed | inferred | unknown | not_reported

    def px_to_data(self, px):
        if self.scale == "log10":
            return 10.0 ** (self.params["slope"] * px + self.params["intercept"])
        return self.params["slope"] * px + self.params["intercept"]

    def data_to_px(self, data):
        if self.scale == "log10":
            if data <= 0:
                raise ValueError("log10 axis cannot map non-positive value")
            return (math.log10(data) - self.params["intercept"]) / self.params["slope"]
        return (data - self.params["intercept"]) / self.params["slope"]

    def px_uncertainty_data(self, half_px=0.5):
        """半像素在数据单位中的大小（用于逐点量化误差）。"""
        if self.scale == "log10":
            s = abs(self.params["slope"])
            return 10.0 ** (s * half_px) - 1.0  # 相对误差
        return abs(self.params["slope"]) * half_px

    def calibration_rms(self):
        if self.scale == "log10":
            return self.params.get("rms_decades", 0.0)  # 十进制对数残差
        return self.params.get("rms", 0.0)

    def to_dict(self):
        return {"name": self.name, "scale": self.scale, "vmin": self.vmin,
                "vmax": self.vmax, "label": self.label, "unit": self.unit,
                "anchor_count": self.anchor_count, "residual": self.residual,
                "confidence": self.confidence}


def _classify_confidence(anchor_count, declared_scale, fit_ok, residual, rms_tol):
    if not fit_ok:
        return "unknown"
    if declared_scale == "unknown":
        return "unknown"
    if anchor_count >= 2 and residual is not None and residual <= rms_tol:
        return "confirmed"
    if anchor_count >= 2:
        return "inferred"
    return "unknown"


def build_axis(name, axis_spec):
    """从 digitize_spec 的 axes.<name> 构造 AxisMap。

    axis_spec: {scale, min, max, label, unit, anchors:[{px,value}], tick_values:[...]}
    返回 (AxisMap, issues)，issues 为列表。
    """
    issues = []
    scale = axis_spec.get("scale", "unknown")
    anchors = axis_spec.get("anchors") or []
    vmin = axis_spec.get("min")
    vmax = axis_spec.get("max")
    pairs = [(a.get("px"), a.get("value")) for a in anchors
             if a.get("px") is not None and a.get("value") is not None]
    params = None
    residual = None
    fit_ok = False
    if scale == "log10":
        r = fit_log10(pairs)
        if r is not None and (vmin is None or vmax is None):
            # 用锚点数据值推导范围
            vals = sorted(a["value"] for a in anchors if a.get("value") and a["value"] > 0)
            if vals and vmin is None:
                vmin = vals[0]
            if vals and vmax is None:
                vmax = vals[-1]
        if r is not None:
            params = r
            residual = r["rms_decades"]
            fit_ok = True
    elif scale == "linear":
        r = fit_affine(pairs)
        if r is not None:
            params = r
            residual = r["rms"]
            fit_ok = True
        if r is not None and (vmin is None or vmax is None):
            vals = sorted(a["value"] for a in anchors if a.get("value") is not None)
            if vals and vmin is None:
                vmin = vals[0]
            if vals and vmax is None:
                vmax = vals[-1]
    else:
        issues.append("axis %s: scale unknown; data mapping disabled" % name)

    if fit_ok and (vmin is None or vmax is None):
        issues.append("axis %s: min/max missing and cannot be inferred from anchors" % name)

    # 残差容差：线性默认轴跨度的 1%（不足 1e-9 时放宽）；log10 默认 0.02 decade
    span = None
    if vmin is not None and vmax is not None:
        if scale == "log10" and vmin > 0 and vmax > 0:
            span = abs(math.log10(vmax) - math.log10(vmin))
        elif vmin != vmax:
            span = abs(vmax - vmin)
    if span:
        rms_tol = max(span * 0.01, 1e-9) if scale == "linear" else 0.02
    else:
        rms_tol = 0.02

    confidence = _classify_confidence(len(pairs), scale, fit_ok, residual, rms_tol)
    if scale in ("linear", "log10") and len(pairs) < 2:
        issues.append("axis %s: fewer than 2 anchors; mapping not confirmed" % name)
        confidence = "unknown"
        fit_ok = False
        params = None

    m = AxisMap(name, scale, vmin, vmax, params,
                label=axis_spec.get("label", ""), unit=axis_spec.get("unit", ""),
                anchor_count=len(pairs), residual=residual, confidence=confidence)
    if confidence != "confirmed" and scale not in ("unknown",):
        issues.append("axis %s: calibration confidence=%s (residual=%s)"
                      % (name, confidence, fmt_num(residual)))
    return m, issues


# ---------------------------------------------------------------------------
# 曲线追踪
# ---------------------------------------------------------------------------

def _color_dist(a, b):
    return math.sqrt(sum((x - y) * (x - y) for x, y in zip(a, b)))


def trace_color(img, bbox, color, tolerance):
    """在 bbox=[x0,y0,x1,y1) 内找与 color 距离 ≤ tolerance 的像素，返回 [(x,y),...]。"""
    x0, y0, x1, y1 = bbox
    x0 = clamp(int(x0), 0, img.width)
    x1 = clamp(int(x1), 0, img.width)
    y0 = clamp(int(y0), 0, img.height)
    y1 = clamp(int(y1), 0, img.height)
    tol2 = tolerance * tolerance
    pts = []
    for y in range(y0, y1):
        for x in range(x0, x1):
            r, g, b = img.rgb(x, y)
            d = (r - color[0]) ** 2 + (g - color[1]) ** 2 + (b - color[2]) ** 2
            if d <= tol2:
                pts.append((x, y))
    return pts


def thin_points(pts, target=4000):
    """扫描序稀疏采样，保留首尾。"""
    if len(pts) <= target:
        return pts
    step = len(pts) / target
    out = [pts[0]]
    i = step
    while int(i) < len(pts) - 1:
        out.append(pts[int(i)])
        i += step
    out.append(pts[-1])
    return out


def order_single_valued(pts):
    """单值曲线：按 x 分组取中位 y，返回有序 [(x,y),...]。"""
    groups = defaultdict(list)
    for x, y in pts:
        groups[x].append(y)
    out = []
    for x in sorted(groups):
        ys = sorted(groups[x])
        out.append((x, ys[len(ys) // 2]))
    return out


def order_polyline(pts, cell=4):
    """多值/回路曲线：贪心最近邻追踪，格子索引加速。"""
    if len(pts) <= 1:
        return list(pts)
    grid = defaultdict(list)
    for p in pts:
        grid[(p[0] // cell, p[1] // cell)].append(p)
    cur = min(pts, key=lambda p: (p[0], p[1]))
    ordered = [cur]
    unvisited = set(pts)
    unvisited.discard(cur)
    while unvisited:
        cx, cy = cur
        cx_cell, cy_cell = cx // cell, cy // cell
        best = None
        best_d = None
        for gy in (cy_cell - 1, cy_cell, cy_cell + 1):
            for gx in (cx_cell - 1, cx_cell, cx_cell + 1):
                for q in grid.get((gx, gy), ()):
                    if q not in unvisited:
                        continue
                    dx = q[0] - cx
                    dy = q[1] - cy
                    d = dx * dx + dy * dy
                    if best_d is None or d < best_d:
                        best_d = d
                        best = q
        if best is None:
            # 隔离点：从剩余任一点重启（多段曲线）
            best = next(iter(unvisited))
        ordered.append(best)
        unvisited.discard(best)
        cur = best
    return ordered


# ---------------------------------------------------------------------------
# 数据坐标换算与不确定性
# ---------------------------------------------------------------------------

def _point_uncertainty(axis, data_value):
    """单个点在数据单位中的不确定性（量化 + 标定残差）。"""
    quant = axis.px_uncertainty_data(0.5)
    resid = axis.calibration_rms()
    if axis.scale == "log10":
        # quant 与 resid 都是相对误差（小数），换算成绝对数据误差
        abs_quant = abs(data_value) * quant if data_value is not None else 0.0
        abs_resid = abs(data_value) * (10.0 ** resid - 1.0) if data_value is not None else 0.0
        return math.sqrt(abs_quant * abs_quant + abs_resid * abs_resid)
    return math.sqrt(quant * quant + resid * resid)


def pixels_to_data(x_axis, y_axis, pixel_points, half_px=0.5):
    """把像素点换算为数据点（含逐点不确定性）。返回 list[dict]。"""
    out = []
    for px, py in pixel_points:
        x = x_axis.px_to_data(px) if x_axis.params else None
        y = y_axis.px_to_data(py) if y_axis.params else None
        out.append({
            "px": px, "py": py,
            "x": x, "y": y,
            "ux": _point_uncertainty(x_axis, x) if x is not None else None,
            "uy": _point_uncertainty(y_axis, y) if y is not None else None,
        })
    return out


# ---------------------------------------------------------------------------
# 恢复数据写出
# ---------------------------------------------------------------------------

def write_recovered_data(out_dir, curves, meta):
    """写 recovered_data.json 与 recovered_data.csv，返回文件信息列表。"""
    os.makedirs(out_dir, exist_ok=True)
    json_path = os.path.join(out_dir, "recovered_data.json")
    csv_path = os.path.join(out_dir, "recovered_data.csv")
    save_json(json_path, {"meta": meta, "curves": curves})
    rows = []
    for c in curves:
        for i, p in enumerate(c.get("points", [])):
            rows.append({
                "curve_id": c.get("id", ""),
                "curve_label": c.get("label", ""),
                "index": i,
                "x": p.get("x"),
                "y": p.get("y"),
                "x_uncertainty": p.get("ux"),
                "y_uncertainty": p.get("uy"),
                "source_px_x": p.get("px"),
                "source_py_y": p.get("py"),
            })
    with open(csv_path, "w", encoding="utf-8", newline="") as f:
        w = csv.DictWriter(f, fieldnames=[
            "curve_id", "curve_label", "index", "x", "y",
            "x_uncertainty", "y_uncertainty", "source_px_x", "source_py_y"])
        w.writeheader()
        for r in rows:
            w.writerow(r)
    return [
        {"path": "recovered_data.json", "kind": "json", "curves": len(curves),
         "total_points": sum(len(c.get("points", [])) for c in curves)},
        {"path": "recovered_data.csv", "kind": "csv", "rows": len(rows)},
    ]


# ---------------------------------------------------------------------------
# SVG 渲染
# ---------------------------------------------------------------------------

def _norm_fn(scale, vmin, vmax):
    if vmin is None or vmax is None or vmin == vmax:
        return lambda v: 0.0
    if scale == "log10":
        lmin, lmax = math.log10(vmin), math.log10(vmax)
        if lmin == lmax:
            return lambda v: 0.0
        return lambda v: (math.log10(v) - lmin) / (lmax - lmin)
    return lambda v: (v - vmin) / (vmax - vmin)


def _nice_ticks(vmin, vmax, scale, n=6):
    """生成刻度值列表（用于当 spec 未给 tick_values 时的兜底，不是主要路径）。"""
    if vmin is None or vmax is None or vmin == vmax:
        return []
    if scale == "log10" and vmin > 0 and vmax > 0:
        lo, hi = math.floor(math.log10(vmin)), math.ceil(math.log10(vmax))
        out = []
        for d in range(lo, hi + 1):
            if vmin <= 10 ** d <= vmax:
                out.append(10 ** d)
        return out
    span = vmax - vmin
    step = 10 ** math.floor(math.log10(span / max(n, 1)))
    for m in (1, 2, 2.5, 5, 10):
        s = step * m
        if span / s <= n:
            step = s
            break
    start = math.floor(vmin / step) * step
    out = []
    v = start
    while v <= vmax + step * 1e-9:
        if v >= vmin - step * 1e-9:
            out.append(v)
        v += step
    return out


def _axis_ticks(axis_spec, axis_map):
    ticks = axis_spec.get("tick_values")
    if ticks:
        return list(ticks)
    return _nice_ticks(axis_map.vmin, axis_map.vmax, axis_map.scale)


def render_svg(spec, data_map, out_path, width=900, height=640):
    """data_map: {curve_id: [point_dict, ...]}；point 含 x,y,ux,uy。

    渲染为分层可编辑 SVG：白色背景、坐标框、网格、刻度与标签、标题、
    轴标签、曲线（含 data-evidence-id / data-source-ref 证据互指）、图例。
    """
    axes_spec = spec.get("axes", {})
    xspec = axes_spec.get("x", {})
    yspec = axes_spec.get("y", {})
    x_axis = build_axis("x", xspec)[0] if xspec else None
    y_axis = build_axis("y", yspec)[0] if yspec else None
    if x_axis is None or y_axis is None:
        raise ValueError("spec missing axes.x / axes.y")

    left, right, top, bottom = 90, 40, 50, 78
    pw = width - left - right
    ph = height - top - bottom
    nx = _norm_fn(x_axis.scale, x_axis.vmin, x_axis.vmax)
    ny = _norm_fn(y_axis.scale, y_axis.vmin, y_axis.vmax)

    def sx(v):
        return left + nx(v) * pw

    def sy(v):
        return top + ph - ny(v) * ph

    src_ref = spec.get("source", {}).get("ref", "")
    parts = []
    parts.append('<?xml version="1.0" encoding="UTF-8"?>')
    parts.append('<!-- sci-curve-digitizer | source: %s | spec: %s -->'
                 % (esc_xml(src_ref), esc_xml(spec.get("_spec_id", ""))))
    parts.append('<svg xmlns="http://www.w3.org/2000/svg" width="%d" height="%d" '
                 'viewBox="0 0 %d %d" font-family="Arial, Helvetica, sans-serif">'
                 % (width, height, width, height))
    parts.append('  <rect x="0" y="0" width="%d" height="%d" fill="#ffffff"/>' % (width, height))
    parts.append('  <g id="figure" data-source-ref="%s">' % esc_xml(src_ref))

    # 坐标框
    parts.append('    <g id="axes">')
    parts.append('      <rect x="%.2f" y="%.2f" width="%.2f" height="%.2f" '
                 'fill="none" stroke="#222222" stroke-width="1.2"/>' % (left, top, pw, ph))

    # 网格 + 刻度
    for axis, fn, ticklist, horizontal in (
            (x_axis, sx, _axis_ticks(xspec, x_axis), False),
            (y_axis, sy, _axis_ticks(yspec, y_axis), True)):
        label_c = "x-label" if axis.name == "x" else "y-label"
        for t in ticklist:
            if axis.scale == "log10" and t <= 0:
                continue
            try:
                p = fn(t)
            except (ValueError, OverflowError):
                continue
            if not (0 <= p <= (pw if not horizontal else ph)):
                continue
            if horizontal:
                y = sy(t)
                if top <= y <= top + ph:
                    parts.append('      <line x1="%.2f" y1="%.2f" x2="%.2f" y2="%.2f" '
                                 'stroke="#e0e0e0" stroke-width="0.6"/>'
                                 % (left, y, left + pw, y))
                    parts.append('      <line x1="%.2f" y1="%.2f" x2="%.2f" y2="%.2f" '
                                 'stroke="#222222" stroke-width="1"/>'
                                 % (left - 5, y, left, y))
                    parts.append('      <text x="%.2f" y="%.2f" font-size="11" '
                                 'text-anchor="end" dominant-baseline="middle" id="%s">%s</text>'
                                 % (left - 8, y, label_c, esc_xml(fmt_num(t))))
            else:
                x = sx(t)
                if left <= x <= left + pw:
                    parts.append('      <line x1="%.2f" y1="%.2f" x2="%.2f" y2="%.2f" '
                                 'stroke="#e0e0e0" stroke-width="0.6"/>'
                                 % (x, top, x, top + ph))
                    parts.append('      <line x1="%.2f" y1="%.2f" x2="%.2f" y2="%.2f" '
                                 'stroke="#222222" stroke-width="1"/>'
                                 % (x, top + ph, x, top + ph + 5))
                    parts.append('      <text x="%.2f" y="%.2f" font-size="11" '
                                 'text-anchor="middle" id="%s">%s</text>'
                                 % (x, top + ph + 18, label_c, esc_xml(fmt_num(t))))

    # 轴标签
    xlab = (xspec.get("label") or "")
    if xspec.get("unit"):
        xlab = "%s (%s)" % (xlab, xspec["unit"]) if xlab else xspec["unit"]
    ylab = (yspec.get("label") or "")
    if yspec.get("unit"):
        ylab = "%s (%s)" % (ylab, yspec["unit"]) if ylab else yspec["unit"]
    parts.append('      <text x="%.2f" y="%.2f" font-size="13" text-anchor="middle" '
                 'id="x-axis-label">%s</text>' % (left + pw / 2, height - 22, esc_xml(xlab)))
    parts.append('      <text x="%.2f" y="%.2f" font-size="13" text-anchor="middle" '
                 'transform="rotate(-90 %.2f %.2f)" id="y-axis-label">%s</text>'
                 % (22, top + ph / 2, 22, top + ph / 2, esc_xml(ylab)))
    parts.append('    </g>')

    # 标题
    title = spec.get("title") or ""
    if title:
        parts.append('    <text x="%.2f" y="%.2f" font-size="15" text-anchor="middle" '
                     'font-weight="bold" id="title">%s</text>'
                     % (left + pw / 2, top - 18, esc_xml(title)))

    # 曲线
    curves = spec.get("curves", [])
    legend_items = []
    parts.append('    <g id="curves">')
    for ci, c in enumerate(curves):
        cid = c.get("id") or ("c%d" % (ci + 1))
        pts = data_map.get(cid) or []
        color = c.get("color") or [0, 0, 0]
        colstr = "rgb(%d,%d,%d)" % tuple(int(v) for v in color)
        ev = c.get("evidence_id", "")
        style = c.get("style") or {}
        label = c.get("label") or cid
        parts.append('      <g id="curve-%s" data-evidence-id="%s" data-source-ref="%s" '
                     'data-curve-id="%s">' % (esc_xml(cid), esc_xml(ev),
                                              esc_xml(src_ref), esc_xml(cid)))
        xy = []
        for p in pts:
            if p.get("x") is None or p.get("y") is None:
                continue
            try:
                xy.append("%.2f,%.2f" % (sx(p["x"]), sy(p["y"])))
            except (ValueError, OverflowError):
                continue
        if xy:
            is_line = style.get("line", True)
            if is_line:
                parts.append('        <polyline points="%s" fill="none" stroke="%s" '
                             'stroke-width="%.1f" stroke-linejoin="round" stroke-linecap="round"/>'
                             % (" ".join(xy), colstr, float(style.get("width", 1.8))))
            marker = style.get("marker")
            if marker in ("circle", "square", "triangle"):
                r = float(style.get("marker_size", 2.6))
                for pt in xy:
                    px, py = [float(v) for v in pt.split(",")]
                    if marker == "circle":
                        parts.append('        <circle cx="%.2f" cy="%.2f" r="%.2f" fill="%s"/>'
                                     % (px, py, r, colstr))
                    elif marker == "square":
                        parts.append('        <rect x="%.2f" y="%.2f" width="%.2f" height="%.2f" '
                                     'fill="%s"/>' % (px - r, py - r, 2 * r, 2 * r, colstr))
                    else:
                        parts.append('        <path d="M%.2f %.2f L%.2f %.2f L%.2f %.2f Z" '
                                     'fill="%s"/>' % (px, py - r, px + r, py + r, px - r, py + r, colstr))
        parts.append('      </g>')
        legend_items.append((label, colstr, style))
    parts.append('    </g>')

    # 图例
    if legend_items:
        ly = top + 12
        parts.append('    <g id="legend" data-source-ref="%s">' % esc_xml(src_ref))
        for li, (label, colstr, style) in enumerate(legend_items):
            lx = left + pw - 190
            parts.append('      <line x1="%.2f" y1="%.2f" x2="%.2f" y2="%.2f" stroke="%s" '
                         'stroke-width="2"/>' % (lx, ly, lx + 22, ly, colstr))
            if style.get("marker") == "circle":
                parts.append('      <circle cx="%.2f" cy="%.2f" r="3" fill="%s"/>'
                             % (lx + 11, ly, colstr))
            parts.append('      <text x="%.2f" y="%.2f" font-size="11" id="legend-%d">%s</text>'
                         % (lx + 28, ly + 3, li, esc_xml(label)))
            ly += 18
        parts.append('    </g>')

    parts.append('  </g>')
    parts.append('</svg>')
    with open(out_path, "w", encoding="utf-8") as f:
        f.write("\n".join(parts) + "\n")
    return {"width": width, "height": height, "curves": len(legend_items)}


def svg_inventory(path):
    """解析 SVG 统计元素与可编辑文本。"""
    out = {"ok": True, "elements": 0, "text_elements": 0, "curves": 0}
    if ET is None or not os.path.exists(path):
        return {"ok": False, "error": "xml parser unavailable or file missing"}
    try:
        tree = ET.parse(path)
    except Exception as e:
        return {"ok": False, "error": "svg parse failed: %s" % e}
    root = tree.getroot()
    for el in root.iter():
        out["elements"] += 1
        tag = el.tag.split("}")[-1]
        if tag == "text":
            out["text_elements"] += 1
        if tag == "g" and el.get("data-curve-id"):
            out["curves"] += 1
    return out


# ---------------------------------------------------------------------------
# 导出（外部渲染器探测 + 诚实降级）
# ---------------------------------------------------------------------------

def find_renderer():
    """按优先级探测可用渲染器，返回 (tool, kind)。

    注意 Windows 上 `convert.exe` 是 NTFS 磁盘转换工具，不是 ImageMagick；
    对 `convert` 必须用 `--version` 输出含 "ImageMagick" 才认定，否则跳过。
    """
    for name, kind in (("rsvg-convert", "rsvg"), ("inkscape", "inkscape"),
                       ("magick", "imagemagick")):
        if shutil.which(name):
            return name, kind
    conv = shutil.which("convert")
    if conv:
        try:
            r = subprocess.run([conv, "--version"], stdout=subprocess.PIPE,
                               stderr=subprocess.PIPE, text=True, timeout=20)
            if "imagemagick" in (r.stdout + r.stderr).lower():
                return conv, "imagemagick"
        except Exception:
            pass
    return None, None


def _has_cairosvg():
    try:
        import cairosvg  # noqa: F401
        return True
    except Exception:
        return False


def export_svg(svg_path, out_dir, work_dir, width=900, height=640):
    """SVG → PNG/PDF。返回记录列表；失败时记录 reason 不伪造文件。"""
    os.makedirs(out_dir, exist_ok=True)
    os.makedirs(work_dir, exist_ok=True)
    records = []
    tool, kind = find_renderer()
    if tool is None and _has_cairosvg():
        tool, kind = "cairosvg", "cairosvg"

    png_path = os.path.join(out_dir, "figure.png")
    pdf_path = os.path.join(out_dir, "figure.pdf")

    if tool is None:
        records.append({"path": "figure.png", "format": "png", "status": "failed",
                        "reason": "no renderer (rsvg-convert/inkscape/magick/cairosvg) found"})
        records.append({"path": "figure.pdf", "format": "pdf", "status": "failed",
                        "reason": "no renderer found"})
        return records

    def run(cmd):
        try:
            r = subprocess.run(cmd, stdout=subprocess.PIPE, stderr=subprocess.PIPE,
                               timeout=180, text=True)
            return r.returncode == 0, (r.stderr or "").strip()
        except FileNotFoundError:
            return False, "command not found"
        except subprocess.TimeoutExpired:
            return False, "timeout"
        except OSError as e:
            return False, str(e)

    # PNG
    ok, err = False, ""
    try:
        if kind == "rsvg":
            ok, err = run([tool, "-o", png_path, "-w", str(width), "-h", str(height), svg_path])
        elif kind == "inkscape":
            ok, err = run([tool, svg_path, "--export-filename", png_path,
                           "--export-width", str(width), "--export-height", str(height)])
        elif kind == "imagemagick":
            ok, err = run([tool, "-density", "150", svg_path, "-resize",
                           "%dx%d" % (width, height), png_path])
        elif kind == "cairosvg":
            import cairosvg
            cairosvg.svg2png(url=svg_path, write_to=png_path, output_width=width,
                             output_height=height)
            ok, err = True, ""
    except Exception as e:
        ok, err = False, str(e)
    if ok and os.path.exists(png_path) and os.path.getsize(png_path) > 0:
        records.append({"path": "figure.png", "format": "png", "status": "ok",
                        "width_px": width, "height_px": height, "tool": tool,
                        "color_space": "RGB", "font_check": "rasterized"})
    else:
        records.append({"path": "figure.png", "format": "png", "status": "failed",
                        "tool": tool, "reason": err[:300] or "renderer returned non-zero"})

    # PDF
    ok, err = False, ""
    try:
        if kind == "rsvg":
            ok, err = run([tool, "-o", pdf_path, "-f", "pdf", svg_path])
        elif kind == "inkscape":
            ok, err = run([tool, svg_path, "--export-filename", pdf_path, "--export-type", "pdf"])
        elif kind == "imagemagick":
            ok, err = run([tool, svg_path, pdf_path])
        elif kind == "cairosvg":
            import cairosvg
            cairosvg.svg2pdf(url=svg_path, write_to=pdf_path)
            ok, err = True, ""
    except Exception as e:
        ok, err = False, str(e)
    if ok and os.path.exists(pdf_path) and os.path.getsize(pdf_path) > 0:
        records.append({"path": "figure.pdf", "format": "pdf", "status": "ok", "tool": tool})
    else:
        records.append({"path": "figure.pdf", "format": "pdf", "status": "failed",
                        "tool": tool, "reason": err[:300] or "renderer returned non-zero"})
    return records


# ---------------------------------------------------------------------------
# result.json 骨架 / 合并 / 校验
# ---------------------------------------------------------------------------

def _fill_contract_value(key):
    """未知契约键的启发式缺省值。"""
    kl = key.lower()
    if "file" in kl or "path" in kl:
        return []
    if "list" in kl or "items" in kl or "array" in kl:
        return []
    if "map" in kl or "meta" in kl or "info" in kl:
        return {}
    if "count" in kl or "num" in kl or "n_" in kl:
        return 0
    if "status" in kl:
        return "partial"
    return None


def make_skeleton(summary, started_at=None):
    started_at = started_at or now_iso()
    res = {"case_id": summary.get("case_id", "unknown"),
           "status": "partial",
           "primary_outputs": [],
           "recovered_data_files": [],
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
           "change_log": [{"time": started_at, "action": "scaffold",
                           "detail": "partial skeleton written before analysis"}],
           "runtime": {"started_at": started_at, "case_keys": summary.get("case_keys", []),
                       "output_contract_keys": summary.get("output_contract_keys", []),
                       "required_files": summary.get("required_files", [])}}
    # 原样回填契约键（未知键启发式给缺省）
    for k in summary.get("output_contract_keys", []):
        if k not in res:
            res[k] = _fill_contract_value(k)
    return res


def merge_result(result_path, spec_path, data_path, calibration_path, work_dir):
    """把标定/恢复数据/溯源合并进 result.json。"""
    res = load_json(result_path)[0] or {}
    spec = load_json(spec_path)[0] if spec_path and os.path.exists(spec_path) else {}
    data = load_json(data_path)[0] if data_path and os.path.exists(data_path) else {}
    cal = load_json(calibration_path)[0] if calibration_path and os.path.exists(calibration_path) else {}
    now = now_iso()

    src_ref = spec.get("source", {}).get("ref", "")
    src_path = spec.get("source", {}).get("path", "")

    # sources
    if src_ref and not any(s.get("ref") == src_ref for s in res.get("sources", [])):
        res.setdefault("sources", []).append({
            "ref": src_ref, "path": src_path or src_ref, "used_for": "curve digitization"})

    # evidence_map：坐标轴与曲线
    evmap = res.setdefault("evidence_map", [])
    existing_ids = {e.get("id") for e in evmap}
    axes = spec.get("axes", {})
    for aname, a in axes.items():
        ev_id = a.get("evidence_id") or ("ev_axis_%s" % aname)
        if ev_id not in existing_ids:
            evmap.append({
                "id": ev_id, "claim_kind": "axis",
                "claim": "%s-axis: scale=%s min=%s max=%s" % (
                    aname, a.get("scale", "unknown"), a.get("min"), a.get("max")),
                "source_ref": src_ref,
                "locator": a.get("locator") or {"pixels": a.get("anchors") or [],
                                                "note": "vision reading"},
                "quote": a.get("quote") or "",
                "status": "confirmed" if a.get("scale") in ("linear", "log10") else "unknown",
                "basis": a.get("basis", "vision"), "maps_to": [ev_id], "notes": ""})
            existing_ids.add(ev_id)
    for c in spec.get("curves", []):
        cid = c.get("id") or "c"
        ev_id = c.get("evidence_id") or ("ev_curve_%s" % cid)
        if ev_id not in existing_ids:
            evmap.append({
                "id": ev_id, "claim_kind": "curve",
                "claim": "curve %s label=%s color=%s" % (cid, c.get("label", ""), c.get("color")),
                "source_ref": src_ref,
                "locator": c.get("locator") or {"bbox": c.get("bbox"),
                                                "note": "color trace region"},
                "quote": c.get("quote") or "",
                "status": "confirmed" if c.get("trace") != "pending" else "pending_human",
                "basis": c.get("basis", "pixel"), "maps_to": [cid], "notes": ""})
            existing_ids.add(ev_id)

    # provenance
    prov = res.setdefault("provenance", [])
    if cal and isinstance(cal, dict):
        for aname, am in cal.get("axes", {}).items():
            prov.append({"element": "axis-%s" % aname, "kind": "axis",
                         "evidence_id": am.get("evidence_id", "ev_axis_%s" % aname),
                         "source_ref": src_ref,
                         "mapping": "scale=%s slope=%s intercept=%s" % (
                             am.get("scale"), fmt_num(am.get("params", {}).get("slope")),
                             fmt_num(am.get("params", {}).get("intercept"))),
                         "version": "v1", "confirmed": am.get("confidence") == "confirmed"})
    for c in spec.get("curves", []):
        cid = c.get("id") or "c"
        pts = data.get("curves", [])
        n = next((len(p.get("points", [])) for p in pts if p.get("id") == cid), 0)
        prov.append({"element": cid, "kind": "curve",
                     "evidence_id": c.get("evidence_id", "ev_curve_%s" % cid),
                     "source_ref": src_ref,
                     "mapping": "curve label=%s n_points=%d" % (c.get("label", ""), n),
                     "version": "v1", "confirmed": n > 0})

    # export_files：从 work 目录的 export_records.json 回填（诚实记录成功/失败）
    export_records_path = os.path.join(work_dir, "export_records.json")
    if os.path.exists(export_records_path):
        erec, eerr = load_json(export_records_path)
        if eerr is None and isinstance(erec, dict) and isinstance(erec.get("records"), list):
            res["export_files"] = erec["records"]

    # recovered_data_files / editable_source_files
    out_dir = os.path.dirname(os.path.abspath(result_path))
    json_data = os.path.join(out_dir, "recovered_data.json")
    csv_data = os.path.join(out_dir, "recovered_data.csv")
    rdf = res.setdefault("recovered_data_files", [])
    rdf[:] = []
    for p, kind in ((json_data, "json"), (csv_data, "csv")):
        if os.path.exists(p):
            rdf.append({"path": os.path.basename(p), "kind": kind, "bytes": os.path.getsize(p)})
    svg = os.path.join(out_dir, "figure.svg")
    if os.path.exists(svg):
        res["editable_source_files"] = [{
            "path": "figure.svg", "kind": "svg", "layers": True,
            "editable_text": True, "note": "recovered data rendered as editable polyline/text"}]
        res.setdefault("primary_outputs", []).append(
            {"path": "figure.svg", "kind": "svg"})
    else:
        res["editable_source_files"] = []

    # uncertainty / limitations（降级显式化）
    if cal and isinstance(cal, dict):
        for aname, am in cal.get("axes", {}).items():
            conf = am.get("confidence")
            if conf != "confirmed":
                res.setdefault("uncertainty", []).append({
                    "item": "axis-%s calibration" % aname,
                    "reason": "confidence=%s residual=%s" % (conf, fmt_num(am.get("residual"))),
                    "impact": "recovered %s values carry larger error bounds" % aname,
                    "mitigation": "provide ≥2 confirmed tick anchors or mark data not_reported"})
                res.setdefault("limitations", []).append({
                    "item": "axis-%s calibration level" % aname, "level": conf,
                    "evidence": "anchor_count=%d" % am.get("anchor_count"),
                    "impact": "x/y recovered values may be off by systematic axis error"})
    for c in spec.get("curves", []):
        cid = c.get("id") or "c"
        if c.get("trace") == "pending":
            res.setdefault("pending_human", []).append(
                {"item": "curve %s" % cid, "reason": "not traced yet or unreadable",
                 "action": "provide pixel points or verify color"})
    for warn in summary_like_issues(spec):
        res.setdefault("uncertainty", []).append(warn)

    res["change_log"].append({"time": now, "action": "merge",
                              "detail": "merged calibration+data+provenance into result.json"})
    save_json(result_path, res)
    return res


def summary_like_issues(spec):
    """把 spec 中的显式 issues 转为 uncertainty 条目。"""
    out = []
    for it in spec.get("_issues", []) or []:
        out.append({"item": "digitize_spec", "reason": it, "impact": "affects recovered data",
                    "mitigation": "review input image and spec"})
    return out


def validate_result(result_path, output_dir):
    """校验 result.json 契约与产物。返回 (errors, warnings)。"""
    errors, warnings = [], []
    res, err = load_json(result_path)
    if err or not isinstance(res, dict):
        return ["result.json missing or unparseable: %s" % err], []
    for key in ("case_id", "status"):
        if key not in res:
            errors.append("missing required key: %s" % key)
    # 契约键回填复核
    req = res.get("runtime", {}).get("output_contract_keys", [])
    for k in req:
        if k not in res:
            errors.append("output_contract key not backfilled: %s" % k)
    # 证据溯源硬约束
    for e in res.get("evidence_map", []):
        if not e.get("locator"):
            errors.append("evidence_map %s missing locator" % e.get("id"))
        if "quote" not in e:
            errors.append("evidence_map %s missing quote field" % e.get("id"))
    # 产物一致性
    status = res.get("status")
    for f in res.get("editable_source_files", []):
        p = os.path.join(output_dir, f.get("path", ""))
        if not os.path.exists(p):
            warnings.append("editable_source_files missing on disk: %s" % f.get("path"))
    exported = res.get("export_files", [])
    any_export_ok = any(f.get("status") == "ok" for f in exported)
    if status == "complete" and not any_export_ok and exported:
        warnings.append("status=complete but no export succeeded; consider partial")
    for f in exported:
        if f.get("status") == "ok":
            p = os.path.join(output_dir, f.get("path", ""))
            if not os.path.exists(p):
                errors.append("export_files claims ok but missing: %s" % f.get("path"))
    svg = os.path.join(output_dir, "figure.svg")
    if os.path.exists(svg):
        inv = svg_inventory(svg)
        if not inv.get("ok"):
            warnings.append("figure.svg parse: %s" % inv.get("error", "unknown"))
    # 空数组说明：sources/evidence_map 对真实案例应非空；uncertainty/limitations/
    # pending_human 在全部 confirmed 时合法为空，不强告警。
    for key in ("sources", "evidence_map"):
        if key in res and res[key] == [] and status == "complete":
            warnings.append("%s is empty but status=complete; state reason if relevant" % key)
    return errors, warnings


# ---------------------------------------------------------------------------
# 端到端小工具
# ---------------------------------------------------------------------------

def ensure_work(input_dir, out_dir, work_dir):
    for d in (input_dir, out_dir, work_dir):
        os.makedirs(d, exist_ok=True)
