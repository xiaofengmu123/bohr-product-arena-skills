# -*- coding: utf-8 -*-
"""pipeline.py — 荧光显微组图与比例尺 Skill 的核心实现（纯标准库）。

职责：
  - 输入发现与 output_contract 契约解析
  - PNG 头/完整解码（8/16-bit 灰度/RGB/RGBA，含全部五类滤波器）、PNG RGB 编码
  - TIFF 头探测（宽/高/OME-XML 物理像素尺寸）
  - 通道伪彩色、加权合并、中心裁剪与双线性缩放
  - figure_spec 校验（比例尺物理量纲是核心）、分层 SVG 渲染、导出与契约校验
所有函数不依赖 numpy / Pillow / 外部渲染器；外部渲染器只经 subprocess 调用并做降级。
"""
import base64
import csv
import io
import json
import math
import os
import re
import struct
import subprocess
import sys
import zlib
from datetime import datetime, timezone

HERE = os.path.dirname(os.path.abspath(__file__))
MAX_FILE_BYTES = 8 * 1024 * 1024
PNG_SIG = b"\x89PNG\r\n\x1a\n"

SKIP_BASENAMES = {"case.json", "task.md", "task.txt", "result.json"}
IMAGE_EXTS = {".png", ".tif", ".tiff", ".jpg", ".jpeg", ".bmp"}
STATUSES = {"complete", "partial", "failed", "insufficient_evidence", "input_error"}


# --------------------------------------------------------------------------
# 基础工具
# --------------------------------------------------------------------------

def now_iso():
    return datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")


def read_text(path, limit=MAX_FILE_BYTES):
    """容错读取文本：BOM / 坏编码 / 超限都降级，不抛异常。"""
    try:
        with open(path, "rb") as f:
            raw = f.read(limit + 1)
    except OSError as e:
        return "", "error: %s" % e
    truncated = len(raw) > limit
    raw = raw[:limit]
    if raw.startswith(b"\xef\xbb\xbf"):
        return raw[3:].decode("utf-8", errors="replace"), "utf-8-sig"
    for enc in ("utf-8", "gb18030", "latin-1"):
        try:
            text = raw.decode(enc)
            if truncated:
                text += "\n[truncated]"
            return text, enc
        except UnicodeDecodeError:
            continue
    text = raw.decode("utf-8", errors="replace")
    if truncated:
        text += "\n[truncated]"
    return text, "utf-8(replace)"


def load_json(path):
    if not path or not os.path.exists(path):
        return None
    text, _enc = read_text(path, MAX_FILE_BYTES)
    if not text.strip():
        return None
    try:
        return json.loads(text)
    except Exception:
        return None


def save_json(path, obj):
    d = os.path.dirname(os.path.abspath(path)) or "."
    os.makedirs(d, exist_ok=True)
    with open(path, "w", encoding="utf-8") as f:
        json.dump(obj, f, ensure_ascii=False, indent=2)


def esc(s):
    return (str(s).replace("&", "&amp;")
            .replace("<", "&lt;").replace(">", "&gt;"))


def to_float(s):
    if s is None:
        return None
    t = str(s).strip()
    if not t:
        return None
    t = t.replace(",", "")
    try:
        return float(t)
    except ValueError:
        return None


def append_uniq(lst, d):
    """按字典内容去重追加（用于 sources/uncertainty 等）。"""
    if d not in lst:
        lst.append(d)


PIXEL_SIZE_KEY = re.compile(r"pixel[\s_-]?size|pixelsize|physical[\s_-]?size", re.I)


def _find_pixel_size(obj, depth=0):
    """递归从 case.json 中找第一个正的像素尺寸（µm/px），容忍嵌套结构。"""
    if obj is None or depth > 4:
        return None
    if isinstance(obj, dict):
        for k, v in obj.items():
            if isinstance(k, str) and PIXEL_SIZE_KEY.search(k):
                f = to_float(v)
                if f is not None and f > 0:
                    return f
            r = _find_pixel_size(v, depth + 1)
            if r is not None:
                return r
    elif isinstance(obj, list):
        for v in obj:
            r = _find_pixel_size(v, depth + 1)
            if r is not None:
                return r
    return None


# --------------------------------------------------------------------------
# 输入发现与契约解析
# --------------------------------------------------------------------------

def is_image(fn):
    low = fn.lower()
    if os.path.basename(low) in SKIP_BASENAMES:
        return False
    return os.path.splitext(low)[1] in IMAGE_EXTS


def discover_inputs(input_dir):
    input_dir = os.path.abspath(input_dir or "/input")
    case_path = task_path = None
    materials, warnings = [], []
    if not os.path.isdir(input_dir):
        warnings.append("输入目录不存在: %s" % input_dir)
        return None, None, [], warnings
    for root, _dirs, files in os.walk(input_dir):
        for fn in sorted(files):
            p = os.path.join(root, fn)
            low = fn.lower()
            if low == "case.json" and case_path is None:
                case_path = p
            elif low in ("task.md", "task.txt") and task_path is None:
                task_path = p
            elif is_image(fn):
                materials.append(p)
    return case_path, task_path, materials, warnings


def scan_cases_and_tasks(case_path, task_path):
    summary = {
        "case_id": "unknown", "case_keys": [], "output_contract": None,
        "case_data": None, "task_text": "", "case_path": case_path,
        "task_path": task_path,
    }
    if case_path and os.path.exists(case_path):
        data = load_json(case_path)
        if isinstance(data, dict):
            summary["case_data"] = data
            for k in ("case_id", "id", "challenge_id", "challengeId"):
                if data.get(k):
                    summary["case_id"] = str(data[k])
                    break
            summary["case_keys"] = sorted(data.keys())
            summary["output_contract"] = (data.get("output_contract")
                                          or data.get("output_schema")
                                          or data.get("result_contract"))
    if task_path and os.path.exists(task_path):
        summary["task_text"], _enc = read_text(task_path, 300_000)
    return summary


def resolve_contract_fields(contract):
    """output_contract 可为 dict（required/fields/properties）或字段名列表。

    返回顶层字段名列表（去重、保序），不深入嵌套结构。
    """
    names = []
    if isinstance(contract, dict):
        for key in ("required", "required_fields", "fields", "result_fields"):
            v = contract.get(key)
            if isinstance(v, list):
                for item in v:
                    if isinstance(item, str) and item not in names:
                        names.append(item)
                    elif isinstance(item, dict) and item.get("name"):
                        n = str(item["name"])
                        if n not in names:
                            names.append(n)
        props = contract.get("properties") or contract.get("schema")
        if isinstance(props, dict):
            for k in props:
                if k not in names:
                    names.append(k)
        if not names:
            for k in contract:
                if k not in ("required", "required_fields", "fields",
                             "result_fields", "properties", "schema", "type"):
                    if k not in names:
                        names.append(k)
    elif isinstance(contract, list):
        for item in contract:
            if isinstance(item, str) and item not in names:
                names.append(item)
            elif isinstance(item, dict) and item.get("name"):
                n = str(item["name"])
                if n not in names:
                    names.append(n)
    return names


def make_skeleton(summary, started_at=None):
    started_at = started_at or now_iso()
    res = {
        "case_id": summary.get("case_id", "unknown"),
        "status": "partial",
        "primary_outputs": [],
        "editable_source_files": [],
        "export_files": [],
        "provenance": [],
        "evidence_map": [],
        "sources": [],
        "uncertainty": [],
        "pending_human": [],
        "errors": [],
        "degradations": [],
        "change_log": [{
            "time": started_at, "action": "scaffold",
            "detail": "写入 partial 结果骨架，后续只做增量改进",
        }],
        "runtime": {
            "started_at": started_at,
            "case_keys": summary.get("case_keys", []),
            "output_contract": summary.get("output_contract"),
        },
    }
    for f in resolve_contract_fields(summary.get("output_contract")):
        if f not in res:
            res[f] = None
    return res


# --------------------------------------------------------------------------
# PNG 头/完整解码与 RGB 编码（纯标准库）
# --------------------------------------------------------------------------

def png_probe(path):
    """只读 PNG 头，返回尺寸/位深/颜色类型。"""
    try:
        with open(path, "rb") as f:
            head = f.read(33)
    except OSError as e:
        return None, str(e)
    if len(head) < 33 or head[:8] != PNG_SIG:
        return None, "not a PNG"
    w = struct.unpack(">I", head[16:20])[0]
    h = struct.unpack(">I", head[20:24])[0]
    bd = head[24]
    ct = head[25]
    mode = {0: "L", 2: "RGB", 3: "palette", 4: "LA", 6: "RGBA"}.get(ct, "?")
    return {"w": w, "h": h, "bit_depth": bd, "color_type": ct, "mode": mode}, None


def png_decode(path):
    """解码 PNG 为 {'w','h','mode','pixels'}。

    支持 8/16-bit、颜色类型 0/2/4/6（不含 palette）；16-bit 下采样到 8-bit。
    pixels：mode L → 行内 int；RGB → (r,g,b)；RGBA → (r,g,b,a)；LA → (v,a)。
    """
    try:
        with open(path, "rb") as f:
            data = f.read()
    except OSError as e:
        return None, str(e)
    if len(data) < 8 or data[:8] != PNG_SIG:
        return None, "not a PNG"
    pos, ihdr, idat = 8, None, bytearray()
    while pos + 8 <= len(data):
        ln = struct.unpack(">I", data[pos:pos + 4])[0]
        typ = data[pos + 4:pos + 8]
        if pos + 12 + ln > len(data):
            break
        chunk = data[pos + 8:pos + 8 + ln]
        if typ == b"IHDR":
            ihdr = chunk
        elif typ == b"IDAT":
            idat += chunk
        elif typ == b"IEND":
            break
        pos += 12 + ln
    if ihdr is None or len(ihdr) < 13:
        return None, "no IHDR"
    w = struct.unpack(">I", ihdr[0:4])[0]
    h = struct.unpack(">I", ihdr[4:8])[0]
    bd = ihdr[8]
    ct = ihdr[9]
    if ct == 3:
        return None, "palette PNG unsupported"
    if bd not in (8, 16):
        return None, "unsupported bit depth %d" % bd
    ch = {0: 1, 2: 3, 4: 2, 6: 4}.get(ct)
    if ch is None:
        return None, "unsupported color type %d" % ct
    try:
        raw = zlib.decompress(bytes(idat))
    except zlib.error as e:
        return None, "zlib: %s" % e
    bpp = ch * (bd // 8)
    stride = w * bpp
    if len(raw) < h * (1 + stride):
        return None, "truncated scanlines"
    rows = []
    prev = bytearray(stride)
    off = 0
    for _y in range(h):
        ft = raw[off]
        off += 1
        line = bytearray(raw[off:off + stride])
        off += stride
        if ft == 1:
            for i in range(bpp, stride):
                line[i] = (line[i] + line[i - bpp]) & 0xFF
        elif ft == 2:
            for i in range(stride):
                line[i] = (line[i] + prev[i]) & 0xFF
        elif ft == 3:
            for i in range(stride):
                a = line[i - bpp] if i >= bpp else 0
                line[i] = (line[i] + ((a + prev[i]) >> 1)) & 0xFF
        elif ft == 4:
            for i in range(stride):
                a = line[i - bpp] if i >= bpp else 0
                b = prev[i]
                c = prev[i - bpp] if i >= bpp else 0
                p = a + b - c
                pa, pb, pc = abs(p - a), abs(p - b), abs(p - c)
                pr = a if (pa <= pb and pa <= pc) else (b if pb <= pc else c)
                line[i] = (line[i] + pr) & 0xFF
        elif ft != 0:
            return None, "unknown filter %d" % ft
        rows.append(bytes(line))
        prev = line

    mode = {1: "L", 3: "RGB", 4: "RGBA", 2: "LA"}[ch]
    out = []
    if bd == 8:
        for y in range(h):
            r = rows[y]
            if ch == 1:
                out.append([r[x] for x in range(w)])
            elif ch == 3:
                out.append([(r[3 * x], r[3 * x + 1], r[3 * x + 2])
                            for x in range(w)])
            elif ch == 4:
                out.append([(r[4 * x], r[4 * x + 1], r[4 * x + 2], r[4 * x + 3])
                            for x in range(w)])
            else:
                out.append([(r[2 * x], r[2 * x + 1]) for x in range(w)])
    else:  # 16-bit 下采样
        for y in range(h):
            r = rows[y]
            if ch == 1:
                out.append([((r[2 * x] << 8) | r[2 * x + 1]) >> 8
                            for x in range(w)])
            elif ch == 3:
                out.append([(((r[6 * x] << 8) | r[6 * x + 1]) >> 8,
                             ((r[6 * x + 2] << 8) | r[6 * x + 3]) >> 8,
                             ((r[6 * x + 4] << 8) | r[6 * x + 5]) >> 8)
                            for x in range(w)])
            elif ch == 4:
                out.append([(((r[8 * x] << 8) | r[8 * x + 1]) >> 8,
                             ((r[8 * x + 2] << 8) | r[8 * x + 3]) >> 8,
                             ((r[8 * x + 4] << 8) | r[8 * x + 5]) >> 8,
                             ((r[8 * x + 6] << 8) | r[8 * x + 7]) >> 8)
                            for x in range(w)])
            else:
                out.append([(((r[4 * x] << 8) | r[4 * x + 1]) >> 8,
                             ((r[4 * x + 2] << 8) | r[4 * x + 3]) >> 8)
                            for x in range(w)])
    return {"w": w, "h": h, "mode": mode, "pixels": out}, None


def _png_chunk(typ, data):
    return (struct.pack(">I", len(data)) + typ + data
            + struct.pack(">I", zlib.crc32(typ + data) & 0xFFFFFFFF))


def png_encode_rgb(path, w, h, pixels):
    """把 RGB 像素行（(r,g,b) 0-255）写成无滤镜 8-bit PNG。"""
    raw = bytearray()
    for row in pixels:
        raw.append(0)
        for r, g, b in row:
            raw += bytes((r & 0xFF, g & 0xFF, b & 0xFF))
    comp = zlib.compress(bytes(raw), 6)
    ihdr = struct.pack(">IIBBBBB", w, h, 8, 2, 0, 0, 0)
    with open(path, "wb") as f:
        f.write(PNG_SIG + _png_chunk(b"IHDR", ihdr)
                + _png_chunk(b"IDAT", comp) + _png_chunk(b"IEND", b""))


# --------------------------------------------------------------------------
# TIFF 头探测（宽/高 + OME-XML / 分辨率）
# --------------------------------------------------------------------------

def tiff_probe(path):
    """读 TIFF 头，返回宽/高/像素尺寸（µm/px）等。不解码像素。"""
    try:
        with open(path, "rb") as f:
            data = f.read(1 << 20)
    except OSError as e:
        return None, str(e)
    if len(data) < 8:
        return None, "truncated TIFF"
    if data[:2] == b"II":
        endian = "<"
    elif data[:2] == b"MM":
        endian = ">"
    else:
        return None, "not a TIFF"
    if struct.unpack(endian + "H", data[2:4])[0] != 42:
        return None, "bad TIFF magic"
    info = {}
    ifd_off = struct.unpack(endian + "I", data[4:8])[0]
    if ifd_off + 2 > len(data):
        return info, "IFD out of range"
    n = struct.unpack(endian + "H", data[ifd_off:ifd_off + 2])[0]
    pos = ifd_off + 2
    for _i in range(min(n, 256)):
        if pos + 12 > len(data):
            break
        tag, typ = struct.unpack(endian + "HH", data[pos:pos + 4])
        cnt = struct.unpack(endian + "I", data[pos + 4:pos + 8])[0]
        val_raw = data[pos + 8:pos + 12]
        pos += 12
        # SHORT=3, LONG=4, ASCII=2, RATIONAL=5
        if typ == 3:
            val = struct.unpack(endian + "H", val_raw[:2])[0]
        elif typ == 4:
            val = struct.unpack(endian + "I", val_raw)[0]
        elif typ == 5 and cnt >= 1:
            num = struct.unpack(endian + "I", val_raw[:4])[0]
            den = struct.unpack(endian + "I", val_raw[4:8])[0]
            val = (num / den) if den else 0.0
        elif typ == 2:
            off = struct.unpack(endian + "I", val_raw)[0]
            ln = cnt
            txt = data[off:off + ln].split(b"\x00")[0].decode("latin-1", "replace")
            val = txt
        else:
            val = None
        if tag == 256:
            info["w"] = int(val or 0)
        elif tag == 257:
            info["h"] = int(val or 0)
        elif tag == 270 and isinstance(val, str):
            info["description"] = val
        elif tag == 282:
            info["x_resolution"] = val
        elif tag == 283:
            info["y_resolution"] = val
        elif tag == 296:
            info["resolution_unit"] = int(val or 0)
    info["pixel_size_um"] = _tiff_pixel_size_um(info)
    return info, None


def _tiff_pixel_size_um(info):
    desc = info.get("description") or ""
    m = re.search(r'PhysicalSizeX=["\']?\s*([0-9.eE+-]+)', desc)
    if m:
        v = to_float(m.group(1))
        return v if (v is not None and v > 0) else None
    m = re.search(r'(?:PixelSize|pixelSize|Calibration)["\']?\s*[:=]?\s*([0-9.eE+-]+)', desc)
    if m:
        return to_float(m.group(1))
    # 分辨率兜底：unit=3(cm) → µm/px = 1e4 / res；unit=2(inch) → 25400 / res
    res = info.get("x_resolution") or info.get("y_resolution")
    unit = info.get("resolution_unit")
    if res and unit == 3:
        return 1e4 / res
    if res and unit == 2:
        return 25400.0 / res
    return None


def jpeg_probe(path):
    """只读 JPEG SOF 标记取宽/高，不解码像素。"""
    try:
        with open(path, "rb") as f:
            data = f.read(1 << 20)
    except OSError as e:
        return None, str(e)
    if len(data) < 4 or data[:2] != b"\xff\xd8":
        return None, "not a JPEG"
    pos = 2
    while pos + 4 <= len(data):
        if data[pos] != 0xFF:
            pos += 1
            continue
        marker = data[pos + 1]
        if marker in (0xC0, 0xC1, 0xC2):
            if pos + 9 <= len(data):
                h = struct.unpack(">H", data[pos + 5:pos + 7])[0]
                w = struct.unpack(">H", data[pos + 7:pos + 9])[0]
                return {"w": w, "h": h, "format": "jpeg"}, None
            break
        if marker in (0xD8, 0x01) or 0xD0 <= marker <= 0xD7:
            pos += 2
            continue
        ln = struct.unpack(">H", data[pos + 2:pos + 4])[0]
        pos += 2 + ln
    return {"format": "jpeg"}, None


def bmp_probe(path):
    try:
        with open(path, "rb") as f:
            data = f.read(64)
    except OSError as e:
        return None, str(e)
    if len(data) < 26 or data[:2] != b"BM":
        return None, "not a BMP"
    w = struct.unpack("<i", data[18:22])[0]
    h = struct.unpack("<i", data[22:26])[0]
    return {"w": abs(w), "h": abs(h), "format": "bmp"}, None


def probe_image(path):
    """统一图像头探测，返回 (info, note)。"""
    low = path.lower()
    if low.endswith(".png"):
        info, err = png_probe(path)
        if err:
            return None, err
        info["format"] = "png"
        return info, None
    if low.endswith((".tif", ".tiff")):
        info, err = tiff_probe(path)
        if err:
            return None, err
        if info is not None:
            info["format"] = "tiff"
        return info, None
    if low.endswith((".jpg", ".jpeg")):
        info, err = jpeg_probe(path)
        return info, err
    if low.endswith(".bmp"):
        info, err = bmp_probe(path)
        return info, err
    try:
        size = os.path.getsize(path)
    except OSError as e:
        return None, str(e)
    return {"format": os.path.splitext(low)[1].lstrip("."), "bytes": size}, None


# --------------------------------------------------------------------------
# 颜色解析 / 伪彩色 / 合并 / 裁剪 / 缩放
# --------------------------------------------------------------------------

def parse_color(s):
    t = str(s).strip().lstrip("#")
    if len(t) == 3:
        t = "".join(c * 2 for c in t)
    if len(t) != 6 or not re.fullmatch(r"[0-9a-fA-F]{6}", t):
        raise ValueError("bad color: %s" % s)
    return tuple(int(t[i:i + 2], 16) for i in (0, 2, 4))


def gray_display_range(pixels):
    vals = [v for row in pixels for v in row]
    if not vals:
        return 0, 255
    return min(vals), max(vals)


def tint_gray(pixels, color, dmin=None, dmax=None):
    """灰度行 → 按 channel.color 伪彩色 RGB 行。"""
    if dmin is None or dmax is None:
        dmin, dmax = gray_display_range(pixels)
    span = (dmax - dmin) or 1
    r, g, b = color
    out = []
    for row in pixels:
        orow = []
        for v in row:
            n = (v - dmin) * 255.0 / span
            n = 0.0 if n < 0 else (255.0 if n > 255 else n)
            orow.append((int(n * r / 255.0), int(n * g / 255.0), int(n * b / 255.0)))
        out.append(orow)
    return out


def merge_channels(channels, w, h):
    """叠加多个通道（每项含 pixels/color/dmin/dmax），返回 RGB 行。"""
    acc = [[[0.0, 0.0, 0.0] for _ in range(w)] for _ in range(h)]
    for ch in channels:
        pixels = ch["pixels"]
        color = ch["color"]
        dmin = ch.get("dmin")
        dmax = ch.get("dmax")
        if dmin is None or dmax is None:
            dmin, dmax = gray_display_range(pixels)
        span = (dmax - dmin) or 1
        r, g, b = color
        for y in range(h):
            row = pixels[y]
            arow = acc[y]
            for x in range(w):
                v = row[x]
                n = (v - dmin) * 255.0 / span
                n = 0.0 if n < 0 else (255.0 if n > 255 else n)
                arow[x][0] += n * r / 255.0
                arow[x][1] += n * g / 255.0
                arow[x][2] += n * b / 255.0
    out = []
    for y in range(h):
        orow = []
        for x in range(w):
            orow.append((min(255, int(round(acc[y][x][0]))),
                         min(255, int(round(acc[y][x][1]))),
                         min(255, int(round(acc[y][x][2])))))
        out.append(orow)
    return out


def crop_square(pixels, w, h):
    """中心裁剪到正方形，返回 (新行, 边长)。"""
    s = min(w, h)
    ox = (w - s) // 2
    oy = (h - s) // 2
    return [row[ox:ox + s] for row in pixels[oy:oy + s]], s


def resize_bilinear(pixels, w, h, nw, nh):
    """双线性缩放 RGB 行。"""
    out = []
    for y in range(nh):
        sy = (y + 0.5) * h / nh - 0.5
        y0 = int(math.floor(sy))
        fy = sy - y0
        y0 = max(0, y0)
        y1 = min(y0 + 1, h - 1)
        row_out = []
        for x in range(nw):
            sx = (x + 0.5) * w / nw - 0.5
            x0 = int(math.floor(sx))
            fx = sx - x0
            x0 = max(0, x0)
            x1 = min(x0 + 1, w - 1)
            p00 = pixels[y0][x0]
            p10 = pixels[y0][x1]
            p01 = pixels[y1][x0]
            p11 = pixels[y1][x1]
            comps = []
            for c in range(3):
                v = (p00[c] * (1 - fx) * (1 - fy) + p10[c] * fx * (1 - fy)
                     + p01[c] * (1 - fx) * fy + p11[c] * fx * fy)
                comps.append(int(round(v)))
            row_out.append(tuple(comps))
        out.append(row_out)
    return out


# --------------------------------------------------------------------------
# 比例尺物理量纲
# --------------------------------------------------------------------------

def nice_scale_length(target_px, pixel_size):
    """把目标像素长度换成 1/2/5 × 10^n 的物理长度（µm）。"""
    target_um = target_px * pixel_size
    if target_um <= 0:
        return None
    exp = math.floor(math.log10(target_um))
    base = target_um / (10 ** exp)
    nice = 1 if base < 1.5 else (2 if base < 3.5 else (5 if base < 7.5 else 10))
    return nice * (10 ** exp)


def compute_scale(panel_w_px, crop_w, pixel_size, length_um=None, target_frac=0.2):
    """返回 (length_um, bar_px, scale_factor)。"""
    if not pixel_size or pixel_size <= 0:
        return None, None, None
    if length_um is None or length_um <= 0:
        length_um = nice_scale_length(panel_w_px * target_frac, pixel_size)
        if length_um is None:
            return None, None, None
    scale_factor = panel_w_px / crop_w if crop_w else 1.0
    bar_px = length_um / pixel_size * scale_factor
    return length_um, bar_px, scale_factor


# --------------------------------------------------------------------------
# spec 校验
# --------------------------------------------------------------------------

def _err(errors, msg):
    errors.append(msg)


def validate_figure_spec(spec, manifest):
    """校验 spec 结构/比例尺/通道/图例同源，返回 (errors, warnings, scale_map)。"""
    errors, warnings = [], []
    scale_map = {}
    if not isinstance(spec, dict):
        return ["spec 不是 JSON 对象"], [], {}
    by_path = {m.get("path"): m for m in (manifest or {}).get("images", [])}

    canvas = spec.get("canvas") or {}
    panel_w = to_float(canvas.get("panel_w_px")) or 0
    if panel_w <= 0:
        _err(errors, "canvas.panel_w_px 必须 > 0")
    cols = int(canvas.get("cols") or 0)
    rows = int(canvas.get("rows") or 0)
    if cols <= 0 or rows <= 0:
        _err(errors, "canvas.cols/rows 必须 > 0")

    px_size = to_float(spec.get("pixel_size_um_per_px"))
    if px_size is None or px_size <= 0:
        _err(errors, "pixel_size_um_per_px 缺失或 ≤0：无法画物理比例尺（记 pending_human）")

    sb = spec.get("scale_bar") or {}
    length_um = to_float(sb.get("length_um"))

    channels = {}
    for ch in spec.get("channels") or []:
        cid = ch.get("id")
        if not cid:
            _err(errors, "channel 缺 id")
            continue
        if cid in channels:
            _err(errors, "channel id 重复: %s" % cid)
        channels[cid] = ch
        try:
            parse_color(ch.get("color"))
        except ValueError as e:
            _err(errors, "channel %s: %s" % (cid, e))
        src = ch.get("source")
        if not src or not os.path.exists(src):
            _err(errors, "channel %s source 不存在: %s" % (cid, src))

    panels = spec.get("panels") or []
    labels = []
    for p in panels:
        pid = p.get("id") or "?"
        lab = p.get("label")
        if not lab:
            _err(errors, "panel %s 缺 label" % pid)
        elif lab in labels:
            _err(errors, "panel label 重复: %s" % lab)
        else:
            labels.append(lab)
        kind = p.get("kind")
        if kind == "channel":
            if p.get("channel") not in channels:
                _err(errors, "panel %s 引用未知 channel: %s" % (pid, p.get("channel")))
        elif kind == "merge":
            ids = p.get("channels") or []
            if not ids:
                _err(errors, "panel %s(merge) 缺 channels" % pid)
            for cid in ids:
                if cid not in channels:
                    _err(errors, "panel %s 引用未知 channel: %s" % (pid, cid))
        elif kind == "image":
            if not p.get("source") or not os.path.exists(p.get("source")):
                _err(errors, "panel %s(image) source 不存在" % pid)
        else:
            _err(errors, "panel %s kind 非法: %s" % (pid, kind))

        # 比例尺量纲
        ch_src = None
        if kind == "channel" and p.get("channel") in channels:
            ch_src = channels[p["channel"]].get("source")
        elif kind == "merge":
            c0 = channels.get((p.get("channels") or [None])[0])
            ch_src = c0.get("source") if c0 else None
        elif kind == "image":
            ch_src = p.get("source")
        im = by_path.get(ch_src)
        if im and im.get("w") and im.get("h"):
            crop_w = min(im["w"], im["h"])
        else:
            crop_w = panel_w
            warnings.append("panel %s 源图尺寸未知，假定 scale_factor=1.0（先转 PNG 或核实原尺寸）" % pid)
        length, bar_px, sf = compute_scale(panel_w, crop_w, px_size, length_um)
        if length is None:
            _err(errors, "panel %s: 无法计算比例尺（pixel_size 缺失）" % pid)
        else:
            scale_map[pid] = {
                "length_um": length, "bar_px": round(bar_px, 3),
                "scale_factor": round(sf, 6), "crop_w": crop_w,
            }
            if bar_px < 6:
                warnings.append("panel %s 比例尺过短(%.1fpx)，建议增大 length_um" % (pid, bar_px))
            elif bar_px > panel_w * 0.8:
                warnings.append("panel %s 比例尺过长(%.1fpx)" % (pid, bar_px))

    return errors, warnings, scale_map


# --------------------------------------------------------------------------
# compose：通道伪彩色/合并/裁剪/缩放 → panels/*.png
# --------------------------------------------------------------------------

def stage_compose(spec_path, manifest_path, out_dir, work_dir):
    spec = load_json(spec_path) or {}
    manifest = load_json(manifest_path) or {}
    panels_dir = os.path.join(out_dir, "panels")
    os.makedirs(panels_dir, exist_ok=True)
    os.makedirs(work_dir, exist_ok=True)
    errors, warnings, scale_map = validate_figure_spec(spec, manifest)
    result = {"ok": not errors, "errors": errors, "warnings": warnings,
              "panels": [], "degradations": [], "scale_map": scale_map}
    if errors:
        save_json(os.path.join(work_dir, "scale_map.json"), scale_map)
        return result

    canvas = spec.get("canvas") or {}
    panel_w = int(round(to_float(canvas.get("panel_w_px"))))
    channels = {}
    for ch in spec.get("channels") or []:
        cid = ch["id"]
        dec, err = png_decode(ch["source"])
        if err or dec is None:
            result["degradations"].append(
                "channel %s 无法解码(%s)；需 Pillow/ImageMagick 转 8-bit PNG" % (cid, err))
            channels[cid] = None
            continue
        if dec["mode"] not in ("L", "LA"):
            result["degradations"].append(
                "channel %s 非灰度(mode=%s)，跳过伪彩色" % (cid, dec["mode"]))
            channels[cid] = None
            continue
        disp = ch.get("display") or {}
        channels[cid] = {
            "pixels": dec["pixels"],
            "color": parse_color(ch.get("color") or "#ffffff"),
            "dmin": to_float(disp.get("min")),
            "dmax": to_float(disp.get("max")),
            "w": dec["w"], "h": dec["h"],
        }

    panels_map = {}
    for p in spec.get("panels") or []:
        pid = p.get("id")
        out_png = os.path.join(panels_dir, "%s.png" % pid)
        try:
            if p.get("kind") == "channel":
                ch = channels.get(p.get("channel"))
                if ch is None:
                    raise RuntimeError("channel 未就绪")
                rgb = tint_gray(ch["pixels"], ch["color"], ch["dmin"], ch["dmax"])
            elif p.get("kind") == "merge":
                merge_ch = [channels[cid] for cid in p.get("channels") if channels.get(cid)]
                if len(merge_ch) != len(p.get("channels")):
                    raise RuntimeError("merge 通道未全部就绪")
                w0 = merge_ch[0]["w"]
                h0 = merge_ch[0]["h"]
                rgb = merge_channels(merge_ch, w0, h0)
            elif p.get("kind") == "image":
                dec, err = png_decode(p.get("source"))
                if err or dec is None:
                    # 非 PNG 或无法解码：原样复制（render 用相对路径引用）
                    ext = os.path.splitext(p.get("source"))[1] or ".png"
                    dst = os.path.join(panels_dir, pid + ext)
                    with open(p.get("source"), "rb") as fin, open(dst, "wb") as fout:
                        fout.write(fin.read())
                    panels_map[pid] = os.path.join("panels", pid + ext)
                    result["panels"].append({"id": pid, "file": panels_map[pid]})
                    continue
                if dec["mode"] == "L":
                    rgb = tint_gray(dec["pixels"], (255, 255, 255))
                elif dec["mode"] in ("RGB", "RGBA", "LA"):
                    rgb = [[tuple(v[:3]) for v in row] for row in dec["pixels"]]
                else:
                    raise RuntimeError("不可用模式 %s" % dec["mode"])
            else:
                raise RuntimeError("未知 panel kind")

            sq, crop_w = crop_square(rgb, len(rgb[0]), len(rgb))
            if panel_w != crop_w:
                sq = resize_bilinear(sq, crop_w, crop_w, panel_w, panel_w)
            png_encode_rgb(out_png, panel_w, panel_w, sq)
            panels_map[pid] = os.path.join("panels", "%s.png" % pid)
            result["panels"].append({"id": pid, "file": panels_map[pid],
                                     "w": panel_w, "h": panel_w})
        except Exception as e:
            result["degradations"].append("panel %s 生成失败: %s" % (pid, e))

    save_json(os.path.join(work_dir, "panels_map.json"), panels_map)
    save_json(os.path.join(work_dir, "scale_map.json"), scale_map)
    if result["degradations"] and not result["errors"]:
        result["ok"] = True  # 部分面板降级但管线可继续
    return result


# --------------------------------------------------------------------------
# render：spec + panels_map + scale_map → figure.svg
# --------------------------------------------------------------------------

def _evidence_attrs(evidence_id=None, source_ref=None):
    s = ""
    if evidence_id:
        s += ' data-evidence-id="%s"' % esc(evidence_id)
    if source_ref:
        s += ' data-source-ref="%s"' % esc(source_ref)
    return s


def render_svg(spec, manifest, panels_map, scale_map, svg_path):
    canvas = spec.get("canvas") or {}
    cols = int(canvas.get("cols") or 1)
    rows = int(canvas.get("rows") or 1)
    panel_w = int(round(to_float(canvas.get("panel_w_px")) or 800))
    gap = int(round(to_float(canvas.get("gap_px")) or 40))
    margin = int(round(to_float(canvas.get("margin_px")) or 80))
    bg = canvas.get("bg") or "#ffffff"
    W = margin * 2 + cols * panel_w + (cols - 1) * gap
    H = margin * 2 + rows * panel_w + (rows - 1) * gap

    sb = spec.get("scale_bar") or {}
    sb_color = sb.get("color") or "#ffffff"
    sb_thick = int(round(to_float(sb.get("thickness_px")) or 8))
    sb_font = int(round(to_float(sb.get("font_px")) or 34))
    sb_pos = sb.get("position") or "bottom-right"

    parts = []
    parts.append('<?xml version="1.0" encoding="UTF-8"?>')
    parts.append('<svg xmlns="http://www.w3.org/2000/svg" '
                 'xmlns:xlink="http://www.w3.org/1999/xlink" '
                 'width="%d" height="%d" viewBox="0 0 %d %d">' % (W, H, W, H))
    parts.append('<title>%s</title>' % esc("荧光显微组图 - %s" % spec.get("case_id", "")))
    parts.append('<rect x="0" y="0" width="%d" height="%d" fill="%s"/>' % (W, H, esc(bg)))

    channels = {c.get("id"): c for c in spec.get("channels") or []}
    panels = spec.get("panels") or []
    for idx, p in enumerate(panels):
        pid = p.get("id")
        col = idx % cols
        row = idx // cols
        x = margin + col * (panel_w + gap)
        y = margin + row * (panel_w + gap)
        img_rel = panels_map.get(pid) or os.path.join("panels", "%s.png" % pid)
        ev = p.get("evidence_id")
        src = p.get("source_ref")
        # 面板底 + 图像
        parts.append('<g id="panel-%s" data-panel-id="%s"%s>'
                     % (esc(pid), esc(pid), _evidence_attrs(ev, src)))
        parts.append('<rect x="%d" y="%d" width="%d" height="%d" fill="#000000" '
                     'stroke="#cccccc" stroke-width="1"/>' % (x, y, panel_w, panel_w))
        parts.append('<image x="%d" y="%d" width="%d" height="%d" '
                     'href="%s" preserveAspectRatio="xMidYMid meet"/>'
                     % (x, y, panel_w, panel_w, esc(img_rel)))
        # 面板字母（左上）
        parts.append('<text x="%d" y="%d" font-family="Arial, sans-serif" '
                     'font-size="%d" font-weight="bold" fill="#000000" '
                     'stroke="#ffffff" stroke-width="2" paint-order="stroke">%s</text>'
                     % (x + 18, y + sb_font + 14, sb_font, esc(p.get("label") or "")))
        # 比例尺（右下）
        sc = scale_map.get(pid) or {}
        if sc.get("bar_px"):
            bar_px = float(sc["bar_px"])
            length_um = sc["length_um"]
            if sb_pos == "bottom-right":
                bx = x + panel_w - bar_px - 18
                by = y + panel_w - sb_font - 22
                tx = x + panel_w - 18
                anchor = "end"
            else:
                bx = x + 18
                by = y + panel_w - sb_font - 22
                tx = x + 18
                anchor = "start"
            label = _fmt_um(length_um)
            parts.append('<rect x="%.2f" y="%d" width="%.2f" height="%d" fill="%s" '
                         'data-scale-um="%s"%s/>'
                         % (bx, by, bar_px, sb_thick, esc(sb_color),
                            _fmt_um(length_um), _evidence_attrs(sb.get("evidence_id"))))
            parts.append('<text x="%d" y="%d" font-family="Arial, sans-serif" '
                         'font-size="%d" fill="%s" text-anchor="%s" '
                         'stroke="%s" stroke-width="1" paint-order="stroke">%s</text>'
                         % (tx, by - 8, sb_font, esc(sb_color), anchor,
                            esc("#000000"), esc(label)))
        # 通道名（若给出）
        if p.get("channel") and channels.get(p["channel"]):
            ch = channels[p["channel"]]
            parts.append('<text x="%d" y="%d" font-family="Arial, sans-serif" '
                         'font-size="%d" fill="%s">%s</text>'
                         % (x + 18, y + sb_font * 2 + 18, int(sb_font * 0.8),
                            esc(ch.get("color") or "#ffffff"), esc(ch.get("name") or "")))
        parts.append('</g>')

    # 图例：只对 merge 面板，颜色与 channel.color 同源
    legend_items = []
    for p in panels:
        if p.get("kind") == "merge" and p.get("channels"):
            for cid in p["channels"]:
                ch = channels.get(cid)
                if ch:
                    legend_items.append((ch.get("name") or cid, ch.get("color") or "#ffffff"))
    if legend_items:
        lx = margin
        ly = H - margin + 16
        parts.append('<g id="legend">')
        parts.append('<text x="%d" y="%d" font-family="Arial, sans-serif" '
                     'font-size="%d" fill="#000000">Legend</text>'
                     % (lx, ly, int(sb_font * 0.9)))
        for i, (name, color) in enumerate(legend_items):
            cx = lx + i * (panel_w // max(1, len(legend_items)))
            parts.append('<rect x="%d" y="%d" width="26" height="26" fill="%s"/>'
                         % (cx, ly + 10, esc(color)))
            parts.append('<text x="%d" y="%d" font-family="Arial, sans-serif" '
                         'font-size="%d" fill="#000000">%s</text>'
                         % (cx + 34, ly + 30, int(sb_font * 0.8), esc(name)))
        parts.append('</g>')

    parts.append('</svg>')
    d = os.path.dirname(os.path.abspath(svg_path)) or "."
    os.makedirs(d, exist_ok=True)
    with open(svg_path, "w", encoding="utf-8") as f:
        f.write("\n".join(parts) + "\n")
    return {"svg": svg_path, "width": W, "height": H, "panels": len(panels)}


def _fmt_um(v):
    v = float(v)
    if v >= 1000:
        return "%g mm" % round(v / 1000, 4)
    if v >= 1:
        return "%g \u00b5m" % round(v, 4)
    return "%g nm" % round(v * 1000, 2)


# --------------------------------------------------------------------------
# SVG 校验辅助
# --------------------------------------------------------------------------

def svg_inventory(path):
    import xml.etree.ElementTree as ET
    try:
        ET.parse(path)
    except Exception as e:
        return {"ok": False, "error": "SVG 不可解析: %s" % e}
    ns = "{http://www.w3.org/2000/svg}"
    tree = ET.parse(path)
    root = tree.getroot()
    images = [e.get("href") or e.get("{http://www.w3.org/1999/xlink}href")
              for e in root.iter(ns + "image")]
    texts = [("".join(t.itertext())) for t in root.iter(ns + "text")]
    scales = [e.get("data-scale-um") for e in root.iter(ns + "rect")
              if e.get("data-scale-um")]
    return {"ok": True, "images": images, "texts": texts, "scales": scales}


# --------------------------------------------------------------------------
# export：SVG → PNG/PDF（外部渲染器优先，如实降级）
# --------------------------------------------------------------------------

def _run_external(cmd, timeout=120):
    try:
        proc = subprocess.run(cmd, stdout=subprocess.PIPE, stderr=subprocess.PIPE,
                              timeout=timeout)
        return proc.returncode == 0, (proc.stderr or b"").decode("utf-8", "replace")
    except FileNotFoundError:
        return False, "not found"
    except Exception as e:
        return False, str(e)


def export_svg(svg_path, out_dir, work_dir):
    records = []
    base = os.path.splitext(os.path.basename(svg_path))[0]
    png_path = os.path.join(out_dir, base + ".png")
    pdf_path = os.path.join(out_dir, base + ".pdf")
    cands = [
        ("rsvg-convert", ["rsvg-convert", "-w", "1600", "-f", "png",
                          "-o", png_path, svg_path],
         ["rsvg-convert", "-f", "pdf", "-o", pdf_path, svg_path]),
        ("inkscape", ["inkscape", svg_path, "-w", "1600", "-o", png_path],
         ["inkscape", svg_path, "-A", pdf_path]),
        ("cairosvg", [sys.executable, "-m", "cairosvg", "-f", "png",
                      "--output-width", "1600", "-o", png_path, svg_path],
         [sys.executable, "-m", "cairosvg", "-f", "pdf", "-o", pdf_path, svg_path]),
    ]
    png_done = pdf_done = None
    for name, png_cmd, pdf_cmd in cands:
        if not png_done:
            ok, err = _run_external(png_cmd)
            if ok and os.path.exists(png_path):
                png_done = {"tool": name, "cmd": png_cmd}
                records.append({"format": "png", "path": png_path, "status": "ok",
                                "tool": name})
        if not pdf_done:
            ok, err = _run_external(pdf_cmd)
            if ok and os.path.exists(pdf_path):
                pdf_done = {"tool": name, "cmd": pdf_cmd}
                records.append({"format": "pdf", "path": pdf_path, "status": "ok",
                                "tool": name})
        if png_done and pdf_done:
            break
    if not png_done:
        records.append({"format": "png", "path": png_path, "status": "failed",
                        "reason": "无可用外部渲染器(rsvg-convert/inkscape/cairosvg)"})
    if not pdf_done:
        records.append({"format": "pdf", "path": pdf_path, "status": "failed",
                        "reason": "无可用外部渲染器(rsvg-convert/inkscape/cairosvg)"})
    return records


# --------------------------------------------------------------------------
# validate：result.json 契约与产物
# --------------------------------------------------------------------------

def validate_result(result_path, output_dir):
    issues, warnings = [], []
    res = load_json(result_path)
    if res is None:
        return ["result.json 不存在或不可解析"], []
    if not res.get("case_id"):
        issues.append("case_id 缺失")
    if res.get("status") not in STATUSES:
        issues.append("status 非法: %r" % res.get("status"))
    # 契约字段已在 make_skeleton 回填；这里校验 evidence 硬约束
    for i, ev in enumerate(res.get("evidence_map") or []):
        if not ev.get("locator"):
            issues.append("evidence_map[%d] 缺 locator" % i)
        if not ev.get("quote"):
            issues.append("evidence_map[%d] 缺 quote" % i)
    if not res.get("change_log"):
        warnings.append("change_log 为空")

    out_dir = os.path.abspath(output_dir or "/app/output")
    for po in res.get("primary_outputs") or []:
        p = po.get("path")
        if not p:
            continue
        full = os.path.join(out_dir, p)
        if not os.path.exists(full):
            issues.append("主产物不存在: %s" % p)
    for ef in res.get("export_files") or []:
        p = ef.get("path")
        if not p:
            continue
        full = os.path.join(out_dir, p)
        if ef.get("status") == "failed":
            warnings.append("导出件失败已记录: %s (%s)" % (p, ef.get("reason", "")))
            continue
        if not os.path.exists(full):
            issues.append("导出件不存在: %s" % p)
            continue
        try:
            with open(full, "rb") as f:
                head = f.read(8)
        except OSError as e:
            issues.append("导出件不可读: %s (%s)" % (p, e))
            continue
        fmt = (ef.get("format") or "").lower()
        if fmt == "png" and head[:8] != PNG_SIG:
            issues.append("PNG 签名不符: %s" % p)
        if fmt == "pdf" and head[:5] != b"%PDF-":
            issues.append("PDF 签名不符: %s" % p)
    for sf in res.get("editable_source_files") or []:
        p = sf.get("path")
        if not p:
            continue
        full = os.path.join(out_dir, p)
        if not os.path.exists(full):
            issues.append("可编辑源文件不存在: %s" % p)
            continue
        if (p or "").lower().endswith(".svg"):
            inv = svg_inventory(full)
            if not inv.get("ok"):
                issues.append("SVG 不可解析: %s (%s)" % (p, inv.get("error")))
    return issues, warnings


# --------------------------------------------------------------------------
# finalize：合并 evidence/provenance/sources，定 status
# --------------------------------------------------------------------------

def merge_result(result_path, evidence_path, spec_path, work_dir):
    res = load_json(result_path) or {"case_id": "unknown", "status": "partial"}
    evidence = load_json(evidence_path) or {}
    spec = load_json(spec_path) or {}
    ev_list = evidence.get("evidence_map") or evidence.get("items") or []
    if isinstance(evidence, list):
        ev_list = evidence
    for ev in ev_list:
        append_uniq(res.setdefault("evidence_map", []), ev)

    prov = evidence.get("provenance") or []
    for p in prov:
        append_uniq(res.setdefault("provenance", []), p)
    for s in evidence.get("sources") or []:
        append_uniq(res.setdefault("sources", []), s)

    # 由 spec 派生面板/通道 provenance（若未显式给出；幂等，可重复运行）
    seen = {p.get("element") for p in res.get("provenance", []) if p.get("element")}
    for ch in spec.get("channels") or []:
        elem = "channel:%s" % ch.get("id")
        if elem not in seen:
            res.setdefault("provenance", []).append({
                "element": elem, "kind": "channel",
                "evidence_id": ch.get("evidence_id"), "source_ref": ch.get("source_ref"),
                "mapping": "name=%s color=%s" % (ch.get("name"), ch.get("color")),
                "confirmed": bool(ch.get("evidence_id")),
            })
            seen.add(elem)
    for p in spec.get("panels") or []:
        elem = "panel:%s" % p.get("id")
        if elem not in seen:
            res.setdefault("provenance", []).append({
                "element": elem, "kind": "panel",
                "evidence_id": p.get("evidence_id"), "source_ref": p.get("source_ref"),
                "mapping": "label=%s kind=%s" % (p.get("label"), p.get("kind")),
                "confirmed": bool(p.get("evidence_id")),
            })
            seen.add(elem)

    panels_map = load_json(os.path.join(work_dir, "panels_map.json")) or {}
    scale_map = load_json(os.path.join(work_dir, "scale_map.json")) or {}
    # 状态判定：只在 partial/ok 前提下可提级 complete
    has_errors = bool(res.get("errors"))
    has_svg = any((po.get("path") or "").endswith(".svg") for po in res.get("primary_outputs") or [])
    has_panels = bool(panels_map)
    if not has_errors and has_svg and has_panels and res.get("status") in ("partial", "complete", None):
        res["status"] = "complete"
    elif has_errors:
        res["status"] = "partial"
    res.setdefault("runtime", {})["finished_at"] = now_iso()
    res["runtime"]["panels_map"] = panels_map
    res["runtime"]["scale_map"] = scale_map
    save_json(result_path, res)
    return res


# --------------------------------------------------------------------------
# 各阶段入口
# --------------------------------------------------------------------------

def stage_scaffold(input_dir, out_dir, work_dir):
    os.makedirs(out_dir, exist_ok=True)
    os.makedirs(work_dir, exist_ok=True)
    case_path, task_path, _materials, _warnings = discover_inputs(input_dir)
    summary = scan_cases_and_tasks(case_path, task_path)
    res = make_skeleton(summary)
    if summary["case_id"] == "unknown":
        res["status"] = "insufficient_evidence" if not summary.get("case_data") else "partial"
        append_uniq(res["uncertainty"], {
            "item": "case.json", "reason": "未找到 /input/case.json 或缺少 case_id",
            "impact": "无法确认案例与契约", "mitigation": "补足输入后重跑 scaffold",
        })
    save_json(os.path.join(out_dir, "result.json"), res)
    return {"ok": True, "case_id": res["case_id"], "status": res["status"]}


def stage_inspect(input_dir, out_dir, work_dir):
    os.makedirs(work_dir, exist_ok=True)
    case_path, task_path, materials, warnings = discover_inputs(input_dir)
    summary = scan_cases_and_tasks(case_path, task_path)
    images, evidence, degradations = [], [], []
    for m in materials:
        rel = os.path.relpath(m, input_dir)
        info, err = probe_image(m)
        item = {"path": m, "rel": rel}
        if err:
            item["probe_error"] = err
            degradations.append("图像头探测失败 %s: %s" % (rel, err))
        else:
            for k in ("w", "h", "bit_depth", "mode", "format", "pixel_size_um"):
                if info.get(k) is not None:
                    item[k] = info[k]
        images.append(item)
        if info and info.get("w") and info.get("h"):
            evidence.append({
                "id": "ev_img_%d" % len(evidence),
                "claim_kind": "image_header",
                "claim": "%s 尺寸 %sx%s" % (rel, info.get("w"), info.get("h")),
                "source_ref": rel,
                "locator": {"file": rel, "anchor": "IHDR/IFD header"},
                "quote": "width=%s height=%s bit_depth=%s" % (
                    info.get("w"), info.get("h"), info.get("bit_depth")),
                "status": "confirmed", "basis": "binary_header", "maps_to": [],
                "notes": "",
            })
        if info and info.get("pixel_size_um"):
            evidence.append({
                "id": "ev_px_%d" % len(evidence),
                "claim_kind": "pixel_size",
                "claim": "%s 像素尺寸 %.6g µm/px" % (rel, info["pixel_size_um"]),
                "source_ref": rel,
                "locator": {"file": rel, "anchor": "OME-XML/IFD resolution"},
                "quote": "PhysicalSizeX=%s" % info["pixel_size_um"],
                "status": "confirmed", "basis": "metadata", "maps_to": [],
                "notes": "",
            })

    case_data = summary.get("case_data") or {}
    px = _find_pixel_size(case_data)
    manifest = {"case_id": summary["case_id"], "images": images,
                "pixel_size_um_per_px_hint": px}
    save_json(os.path.join(work_dir, "image_manifest.json"), manifest)
    save_json(os.path.join(work_dir, "inspect_evidence.json"),
              {"evidence_map": evidence, "sources": [
                  {"ref": rel, "path": m, "locator": "image header", "used_for": "组图"}
                  for m in materials]})
    save_json(os.path.join(work_dir, "inspect_report.json"),
              {"case": summary, "images": images, "warnings": warnings,
               "degradations": degradations, "materials": materials})
    # 回写 result.json 的 sources（增量）
    result_path = os.path.join(out_dir, "result.json")
    if not os.path.exists(result_path):
        res = make_skeleton(summary)
    else:
        res = load_json(result_path) or make_skeleton(summary)
    for m in materials:
        append_uniq(res.setdefault("sources", []), {
            "ref": os.path.relpath(m, input_dir), "path": m,
            "locator": "image", "used_for": "荧光显微组图",
        })
    res.setdefault("runtime", {})["image_manifest"] = os.path.join("work", "image_manifest.json")
    save_json(result_path, res)
    return {"ok": True, "materials": len(materials), "images": images,
            "degradations": degradations,
            "manifest": os.path.join(work_dir, "image_manifest.json")}


def stage_check(spec_path, manifest_path):
    spec = load_json(spec_path) or {}
    manifest = load_json(manifest_path) or {}
    errors, warnings, scale_map = validate_figure_spec(spec, manifest)
    return {"ok": not errors, "errors": errors, "warnings": warnings,
            "scale_map": scale_map}


def stage_render(spec_path, manifest_path, panels_map_path, scale_map_path, svg_path):
    spec = load_json(spec_path) or {}
    manifest = load_json(manifest_path) or {}
    panels_map = load_json(panels_map_path) or {}
    scale_map = load_json(scale_map_path) or {}
    errors, warnings, computed = validate_figure_spec(spec, manifest)
    if errors:
        return {"ok": False, "errors": errors, "warnings": warnings}
    scale_map = scale_map or computed
    info = render_svg(spec, manifest, panels_map, scale_map, svg_path)
    inv = svg_inventory(svg_path)
    return {"ok": True, "out": svg_path, "info": info, "inventory": inv,
            "errors": [], "warnings": warnings}


def stage_run(input_dir, out_dir, work_dir):
    steps = []
    try:
        r = stage_scaffold(input_dir, out_dir, work_dir)
        steps.append(("scaffold", r))
    except Exception as e:
        steps.append(("scaffold", {"ok": False, "error": str(e)}))
    try:
        r = stage_inspect(input_dir, out_dir, work_dir)
        steps.append(("inspect", r))
    except Exception as e:
        steps.append(("inspect", {"ok": False, "error": str(e)}))
    # 后续需要 Agent 撰写 spec；run 只负责前两阶段 + 已存在 spec 时的续跑
    spec_path = os.path.join(work_dir, "figure_spec.json")
    manifest_path = os.path.join(work_dir, "image_manifest.json")
    if os.path.exists(spec_path):
        try:
            r = stage_compose(spec_path, manifest_path, out_dir, work_dir)
            steps.append(("compose", r))
        except Exception as e:
            steps.append(("compose", {"ok": False, "error": str(e)}))
        try:
            r = stage_check(spec_path, manifest_path)
            steps.append(("check", r))
        except Exception as e:
            steps.append(("check", {"ok": False, "error": str(e)}))
        svg_path = os.path.join(out_dir, "figure.svg")
        panels_map_path = os.path.join(work_dir, "panels_map.json")
        scale_map_path = os.path.join(work_dir, "scale_map.json")
        try:
            r = stage_render(spec_path, manifest_path, panels_map_path,
                             scale_map_path, svg_path)
            steps.append(("render", r))
        except Exception as e:
            steps.append(("render", {"ok": False, "error": str(e)}))
        records = []
        if os.path.exists(svg_path):
            try:
                records = export_svg(svg_path, out_dir, work_dir)
                steps.append(("export", records))
            except Exception as e:
                steps.append(("export", {"ok": False, "error": str(e)}))
        # 增量回写 result.json：主产物/可编辑源/导出件
        result_path = os.path.join(out_dir, "result.json")
        res = load_json(result_path) or make_skeleton(
            {"case_id": "unknown", "case_keys": [], "output_contract": None})
        if os.path.exists(svg_path):
            if not any(po.get("path") == "figure.svg" for po in res.get("primary_outputs", [])):
                res.setdefault("primary_outputs", []).append(
                    {"path": "figure.svg", "kind": "svg"})
            if not any(sf.get("path") == "figure.svg" for sf in res.get("editable_source_files", [])):
                res.setdefault("editable_source_files", []).append(
                    {"path": "figure.svg", "kind": "svg", "layers": True,
                     "editable_text": True, "note": "分层可编辑，图元带 data-evidence-*"})
        for rec in records:
            if rec.get("status") == "ok":
                path = os.path.relpath(rec["path"], out_dir).replace(os.sep, "/")
                if not any(ef.get("path") == path for ef in res.get("export_files", [])):
                    res.setdefault("export_files", []).append({
                        "path": path, "format": rec.get("format"),
                        "status": "ok", "tool": rec.get("tool"), "note": "",
                    })
            else:
                path = os.path.relpath(rec["path"], out_dir).replace(os.sep, "/")
                res.setdefault("export_files", []).append({
                    "path": path, "format": rec.get("format"),
                    "status": "failed", "reason": rec.get("reason", ""),
                })
        res.setdefault("change_log", []).append({
            "time": now_iso(), "action": "run",
            "detail": "run 增量回写主产物/可编辑源/导出件",
        })
        save_json(result_path, res)
    return {"ok": True, "steps": steps}
