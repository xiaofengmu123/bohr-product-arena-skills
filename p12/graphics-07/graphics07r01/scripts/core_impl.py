#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""荧光显微组图与比例尺 Skill 核心实现（纯 Python 标准库）。

职责边界
--------
本模块只做可复核、确定性的机械工作：
1. 输入发现与容错解析（case.json / task.md / 图像 / 元数据 sidecar）。
2. PNG/TIFF 头解析与像素解码，PNG 编码（zlib 即标准库）。
3. 比例尺物理：µm/px 标定 -> 1-2-5×10^n 取整 -> 像素长度。
4. 荧光通道加法合并（LUT 配色，色盲友好）。
5. 合成图渲染：可编辑 SVG（矢量标尺/文字）与像素 PNG（内嵌 5×7 位图字体）。
6. result.json 契约回填与证据溯源（evidence_map：locator + 逐字 quote）。

不做：统计数值计算、艺术美化、编造缺失标定/基因名/浓度。任何无法核验的
数量一律写 uncertainty/pending_human，绝不伪造。
"""
import base64
import datetime
import json
import math
import os
import re
import struct
import zlib

# ----------------------------------------------------------------------------
# 通用工具
# ----------------------------------------------------------------------------

IMAGE_EXTS = (".png", ".tif", ".tiff", ".jpg", ".jpeg", ".bmp", ".gif")
SIDECAR_EXTS = (".json", ".yaml", ".yml", ".txt", ".csv", ".tsv", ".md")
IGNORED_NAMES = {"case.json", "task.md"}


def now_iso():
    return datetime.datetime.now(datetime.timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")


def load_text(path, limit=2 * 1024 * 1024):
    """UTF-8 读取，容错 BOM / 坏编码；超限返回 None。"""
    try:
        size = os.path.getsize(path)
    except OSError:
        return None
    if size > limit:
        return None
    try:
        raw = open(path, "rb").read()
    except OSError:
        return None
    for enc in ("utf-8-sig", "utf-8", "gb18030", "latin-1"):
        try:
            return raw.decode(enc)
        except UnicodeDecodeError:
            continue
    return raw.decode("latin-1", errors="replace")


def load_json(path):
    """解析 JSON，容错 BOM / 尾逗号（保守清洗）；失败返回 None 并记录原因。"""
    txt = load_text(path)
    if txt is None:
        return None, "read_failed"
    try:
        return json.loads(txt), "ok"
    except json.JSONDecodeError:
        # 去除 BOM 后重试；再失败则尝试去掉尾部逗号（常见的坏 JSON 形态）。
        try:
            return json.loads(txt.lstrip("\ufeff")), "ok"
        except json.JSONDecodeError:
            pass
        cleaned = re.sub(r",\s*([}\]])", r"\1", txt)
        try:
            return json.loads(cleaned), "ok_trailing_comma_stripped"
        except json.JSONDecodeError as e:
            return None, "bad_json: %s" % e


def save_json(path, obj):
    tmp = path + ".tmp"
    with open(tmp, "w", encoding="utf-8") as f:
        json.dump(obj, f, ensure_ascii=False, indent=2)
    os.replace(tmp, path)


def walk_files(root, max_depth=4):
    out = []
    for dirpath, dirnames, filenames in os.walk(root):
        depth = os.path.relpath(dirpath, root).count(os.sep)
        if depth > max_depth:
            dirnames[:] = []
            continue
        for fn in sorted(filenames):
            out.append(os.path.join(dirpath, fn))
    return out


def discover_inputs(input_dir):
    """扫描输入目录：case.json、task.md、材料文件、元数据 sidecar。"""
    warnings = []
    case_path, task_path = None, None
    materials, sidecars = [], []
    if not os.path.isdir(input_dir):
        warnings.append("input dir missing: %s" % input_dir)
        return case_path, task_path, materials, sidecars, warnings
    for p in walk_files(input_dir):
        name = os.path.basename(p)
        low = name.lower()
        if low == "case.json":
            case_path = p
        elif low == "task.md":
            task_path = p
        elif low.endswith(IMAGE_EXTS):
            materials.append(p)
        elif low.endswith(SIDECAR_EXTS) and low not in IGNORED_NAMES:
            sidecars.append(p)
    if case_path is None:
        # 容错：文件名大小写不同或位于子目录
        for p in walk_files(input_dir):
            if os.path.basename(p).lower() == "case.json":
                case_path = p
                break
    return case_path, task_path, materials, sidecars, warnings


def scan_cases_and_tasks(case_path, task_path):
    """读取 case.json / task.md，返回可核对摘要（用于骨架与证据）。"""
    summary = {"case_id": "unknown", "case_keys": [], "output_contract": {},
               "task_head": "", "case_note": ""}
    if case_path:
        data, note = load_json(case_path)
        summary["case_note"] = note
        if isinstance(data, dict):
            cid = data.get("case_id") or data.get("id") or data.get("caseId")
            summary["case_id"] = str(cid) if cid else "unknown"
            summary["case_keys"] = sorted(data.keys())
            oc = data.get("output_contract")
            summary["output_contract"] = oc if isinstance(oc, dict) else {}
    if task_path:
        txt = load_text(task_path)
        if txt:
            head = txt.strip().splitlines()[:12]
            summary["task_head"] = "\n".join(head)
    return summary


def make_skeleton(summary, started_at):
    oc = summary.get("output_contract") or {}
    # 原样回填 output_contract 全部键；未知值填 null，数组字段由契约决定。
    result = dict(oc)
    result.setdefault("case_id", summary.get("case_id", "unknown"))
    result.setdefault("status", "partial")
    result.setdefault("primary_outputs", [])
    result.setdefault("editable_source_files", [])
    result.setdefault("export_files", [])
    result.setdefault("provenance", [])
    result.setdefault("sources", [])
    result.setdefault("uncertainty", [])
    result.setdefault("pending_human", [])
    result.setdefault("errors", [])
    result.setdefault("degradations", [])
    result.setdefault("change_log", [])
    result["runtime"] = {"started_at": started_at, "case_keys": summary.get("case_keys", [])}
    result["change_log"].append({
        "time": started_at, "action": "scaffold",
        "detail": "partial 结果骨架落盘；case_id=%s" % result.get("case_id"),
    })
    return result


# ----------------------------------------------------------------------------
# 位图字体（5×7，仅用于像素 PNG 中的标尺数值与面板字母）
# ----------------------------------------------------------------------------

def _glyph(*rows):
    out = []
    for r in rows:
        v = 0
        for i, ch in enumerate(r):
            if ch == "#":
                v |= 1 << (4 - i)
        out.append(v)
    return out


FONT5X7 = {
    "0": _glyph(".###.", "#...#", "#..##", "#.#.#", "##..#", "#...#", ".###."),
    "1": _glyph("..#..", ".##..", "..#..", "..#..", "..#..", "..#..", ".###."),
    "2": _glyph(".###.", "#...#", "....#", "...#.", "..#..", ".#...", "#####"),
    "3": _glyph("#####", "....#", "...#.", "....#", "....#", "#...#", ".###."),
    "4": _glyph("...#.", "..##.", ".#.#.", "#...#", "#####", "....#", "....#"),
    "5": _glyph("#####", "#....", "####.", "....#", "....#", "#...#", ".###."),
    "6": _glyph(".###.", "#....", "####.", "#...#", "#...#", "#...#", ".###."),
    "7": _glyph("#####", "....#", "...#.", "..#..", ".#...", ".#...", ".#..."),
    "8": _glyph(".###.", "#...#", "#...#", ".###.", "#...#", "#...#", ".###."),
    "9": _glyph(".###.", "#...#", "#...#", ".####", "....#", "....#", ".###."),
    "A": _glyph(".###.", "#...#", "#...#", "#####", "#...#", "#...#", "#...#"),
    "B": _glyph("####.", "#...#", "#...#", "####.", "#...#", "#...#", "####."),
    "C": _glyph(".###.", "#...#", "#....", "#....", "#....", "#...#", ".###."),
    "D": _glyph("####.", "#...#", "#...#", "#...#", "#...#", "#...#", "####."),
    "E": _glyph("#####", "#....", "#....", "####.", "#....", "#....", "#####"),
    "F": _glyph("#####", "#....", "#....", "####.", "#....", "#....", "#...."),
    "G": _glyph(".###.", "#...#", "#....", "#.###", "#...#", "#...#", ".####"),
    "H": _glyph("#...#", "#...#", "#...#", "#####", "#...#", "#...#", "#...#"),
    "I": _glyph(".###.", "..#..", "..#..", "..#..", "..#..", "..#..", ".###."),
    "J": _glyph("....#", "....#", "....#", "....#", "....#", "#...#", ".###."),
    "K": _glyph("#...#", "#..#.", "#.#..", "##...", "#.#..", "#..#.", "#...#"),
    "L": _glyph("#....", "#....", "#....", "#....", "#....", "#....", "#####"),
    "M": _glyph("#...#", "##.##", "#.#.#", "#.#.#", "#...#", "#...#", "#...#"),
    "N": _glyph("#...#", "##..#", "#.#.#", "#..##", "#...#", "#...#", "#...#"),
    "O": _glyph(".###.", "#...#", "#...#", "#...#", "#...#", "#...#", ".###."),
    "P": _glyph("####.", "#...#", "#...#", "####.", "#....", "#....", "#...."),
    "Q": _glyph(".###.", "#...#", "#...#", "#...#", "#.#.#", "#..#.", ".##.#"),
    "R": _glyph("####.", "#...#", "#...#", "####.", "#.#..", "#..#.", "#...#"),
    "S": _glyph(".####", "#....", "#....", ".###.", "....#", "....#", "####."),
    "T": _glyph("#####", "..#..", "..#..", "..#..", "..#..", "..#..", "..#.."),
    "U": _glyph("#...#", "#...#", "#...#", "#...#", "#...#", "#...#", ".###."),
    "V": _glyph("#...#", "#...#", "#...#", "#...#", "#...#", ".#.#.", "..#.."),
    "W": _glyph("#...#", "#...#", "#...#", "#.#.#", "#.#.#", "##.##", "#...#"),
    "X": _glyph("#...#", "#...#", ".#.#.", "..#..", ".#.#.", "#...#", "#...#"),
    "Y": _glyph("#...#", "#...#", ".#.#.", "..#..", "..#..", "..#..", "..#.."),
    "Z": _glyph("#####", "....#", "...#.", "..#..", ".#...", "#....", "#####"),
    " ": _glyph(".....", ".....", ".....", ".....", ".....", ".....", "....."),
    ".": _glyph(".....", ".....", ".....", ".....", ".....", ".##..", ".##.."),
    "-": _glyph(".....", ".....", ".....", ".###.", ".....", ".....", "....."),
    "/": _glyph("....#", "....#", "...#.", "..#..", ".#...", "#....", "#...."),
    "(": _glyph("...#.", "..#..", ".#...", ".#...", ".#...", "..#..", "...#."),
    ")": _glyph(".#...", "..#..", "...#.", "...#.", "...#.", "..#..", ".#..."),
    "%": _glyph("#...#", "....#", "...#.", "..#..", ".#...", "#....", "#...#"),
    "x": _glyph(".....", ".....", ".#.#.", "..#..", ".#.#.", ".....", "....."),
    "m": _glyph(".....", ".....", "#####", "#.#.#", "#.#.#", "#.#.#", "#.#.#"),
    "u": _glyph(".....", ".....", "#...#", "#...#", "#...#", "#...#", ".###."),
    "~": _glyph(".....", ".###.", "#.#.#", ".#.#.", ".....", ".....", "....."),
}

# 微符号 μ 用近似字形；SVG 中输出真字符 μ。
FONT5X7["µ"] = _glyph("#...#", "#...#", "#...#", "#.#.#", "#.#.#", "#.#.#", ".###.")
FONT5X7["×"] = _glyph(".....", ".....", "#...#", ".#.#.", "..#..", ".#.#.", "#...#")


def draw_text(buf, W, x, y, text, color, scale=1):
    """在 RGB 字节缓冲区（扁平 bytearray，宽 W）上绘制 5×7 位图文本。"""
    h = len(buf) // (W * 3)
    cx, cy = x, y
    for ch in text:
        g = FONT5X7.get(ch) or FONT5X7["?"]
        for gy in range(7):
            row = g[gy]
            for gx in range(5):
                if row & (1 << (4 - gx)):
                    for sy in range(scale):
                        for sx in range(scale):
                            px = cx + gx * scale + sx
                            py = cy + gy * scale + sy
                            if 0 <= px < W and 0 <= py < h:
                                o = (py * W + px) * 3
                                buf[o:o + 3] = bytes(color)
        cx += 6 * scale


# ----------------------------------------------------------------------------
# PNG 编解码（8/16 位灰度、RGB、RGBA、调色板）
# ----------------------------------------------------------------------------

_PNG_SIG = b"\x89PNG\r\n\x1a\n"


def _png_crc(data):
    crc = 0xFFFFFFFF
    for b in data:
        crc ^= b
        for _ in range(8):
            crc = (crc >> 1) ^ (0xEDB88320 if crc & 1 else 0)
    return crc ^ 0xFFFFFFFF


def _png_chunk(typ, data):
    return (struct.pack(">I", len(data)) + typ + data +
            struct.pack(">I", _png_crc(typ + data)))


def _paeth(a, b, c):
    p = a + b - c
    pa, pb, pc = abs(p - a), abs(p - b), abs(p - c)
    if pa <= pb and pa <= pc:
        return a
    if pb <= pc:
        return b
    return c


def _unfilter(data, width, height, bpp):
    stride = width * bpp
    prev = bytearray(stride)
    out = bytearray()
    pos = 0
    for _y in range(height):
        if pos >= len(data):
            raise ValueError("PNG 数据不足")
        ft = data[pos]
        pos += 1
        if pos + stride > len(data):
            raise ValueError("PNG 行数据不足")
        line = bytearray(data[pos:pos + stride])
        pos += stride
        if ft == 0:
            pass
        elif ft == 1:
            for i in range(bpp, stride):
                line[i] = (line[i] + line[i - bpp]) & 0xFF
        elif ft == 2:
            for i in range(stride):
                line[i] = (line[i] + prev[i]) & 0xFF
        elif ft == 3:
            for i in range(stride):
                a = line[i - bpp] if i >= bpp else 0
                line[i] = (line[i] + ((a + prev[i]) // 2)) & 0xFF
        elif ft == 4:
            for i in range(stride):
                a = line[i - bpp] if i >= bpp else 0
                b = prev[i]
                c = prev[i - bpp] if i >= bpp else 0
                line[i] = (line[i] + _paeth(a, b, c)) & 0xFF
        else:
            raise ValueError("PNG 不支持滤镜 %d" % ft)
        out += line
        prev = line
    return bytes(out)


class ImageData:
    """归一化图像：width, height, channels(1/3/4), depth, pixels(8-bit 行主序)。"""

    def __init__(self, width, height, channels, depth, pixels, source="", note=""):
        self.width = width
        self.height = height
        self.channels = channels
        self.depth = depth
        self.pixels = pixels
        self.source = source
        self.note = note


def read_png(path):
    raw = open(path, "rb").read()
    if not raw.startswith(_PNG_SIG):
        raise ValueError("非 PNG 文件")
    pos = 8
    width = height = depth = ctype = None
    idat = bytearray()
    palette = []
    while pos + 8 <= len(raw):
        (ln,) = struct.unpack(">I", raw[pos:pos + 4])
        typ = raw[pos + 4:pos + 8].decode("latin-1")
        body = raw[pos + 8:pos + 8 + ln]
        pos += 12 + ln
        if typ == "IHDR":
            width, height, depth, ctype, comp, filt, inter = struct.unpack(">IIBBBBB", body)
            if comp != 0 or filt != 0:
                raise ValueError("PNG 压缩/滤镜方法不支持")
            if inter != 0:
                raise ValueError("隔行 PNG 不支持（请先转存为逐行 PNG）")
        elif typ == "IDAT":
            idat += body
        elif typ == "PLTE":
            palette = [body[i:i + 3] for i in range(0, len(body), 3)]
        elif typ == "IEND":
            break
    if width is None:
        raise ValueError("PNG 缺少 IHDR")
    decomp = zlib.decompress(bytes(idat))
    chmap = {0: 1, 2: 3, 3: 1, 4: 2, 6: 4}
    channels = chmap.get(ctype)
    if channels is None:
        raise ValueError("PNG 颜色类型 %d 不支持" % ctype)
    if depth not in (8, 16):
        raise ValueError("PNG 位深 %d 不支持（仅 8/16）" % depth)
    bpp = channels * (depth // 8)
    raw_px = _unfilter(decomp, width, height, bpp)
    # 归一化到 8-bit
    if depth == 16:
        px = bytearray()
        for i in range(0, len(raw_px), 2):
            px.append(raw_px[i])
        raw_px = bytes(px)
        note = "16-bit -> 8-bit（取高字节显示）"
    else:
        note = "8-bit"
    if ctype == 3:
        if not palette:
            raise ValueError("调色板 PNG 缺少 PLTE")
        out = bytearray()
        for idx in raw_px:
            rgb = palette[idx]
            out += rgb
        channels = 3
        raw_px = bytes(out)
        note += "; palette -> RGB"
    if ctype == 4:
        # grayscale + alpha -> 去 alpha（灰度）
        out = bytearray()
        for i in range(0, len(raw_px), 2):
            out.append(raw_px[i])
        channels = 1
        raw_px = bytes(out)
        note += "; alpha dropped"
    if ctype == 6:
        note += "; alpha kept"
    return ImageData(width, height, channels, depth, raw_px, source=path, note=note)


def encode_png(width, height, rgb_bytes, color_type=2):
    """编码 8-bit RGB（color_type=2）PNG。"""
    ihdr = struct.pack(">IIBBBBB", width, height, 8, color_type, 0, 0, 0)
    stride = width * 3
    raw = bytearray()
    for y in range(height):
        raw.append(0)  # filter none
        raw += rgb_bytes[y * stride:(y + 1) * stride]
    comp = zlib.compress(bytes(raw), 6)
    return (_PNG_SIG + _png_chunk(b"IHDR", ihdr) +
            _png_chunk(b"IDAT", comp) + _png_chunk(b"IEND", b""))


def encode_gray_png(width, height, gray_bytes):
    """编码 8-bit 灰度（color_type=0）PNG，供自检/示例合成图像使用。"""
    ihdr = struct.pack(">IIBBBBB", width, height, 8, 0, 0, 0, 0)
    stride = width
    raw = bytearray()
    for y in range(height):
        raw.append(0)  # filter none
        raw += gray_bytes[y * stride:(y + 1) * stride]
    comp = zlib.compress(bytes(raw), 6)
    return (_PNG_SIG + _png_chunk(b"IHDR", ihdr) +
            _png_chunk(b"IDAT", comp) + _png_chunk(b"IEND", b""))


def read_jpeg_dims(path):
    """只读 JPEG 头部尺寸（不解码像素）。"""
    raw = open(path, "rb").read()
    if not raw.startswith(b"\xff\xd8"):
        raise ValueError("非 JPEG 文件")
    pos = 2
    while pos + 4 <= len(raw):
        if raw[pos] != 0xFF:
            pos += 1
            continue
        marker = raw[pos + 1]
        if marker in (0xC0, 0xC1, 0xC2, 0xC3, 0xC5, 0xC6, 0xC7,
                      0xC9, 0xCA, 0xCB, 0xCD, 0xCE, 0xCF):
            h, w = struct.unpack(">HH", raw[pos + 5:pos + 9])
            comp = raw[pos + 9]
            return w, h, comp
        if marker in (0xD8, 0x01) or 0xD0 <= marker <= 0xD7:
            pos += 2
            continue
        (ln,) = struct.unpack(">H", raw[pos + 2:pos + 4])
        pos += 2 + ln
    raise ValueError("JPEG 尺寸未知")


# ----------------------------------------------------------------------------
# TIFF 解码（未压缩 / PackBits / LZW / Deflate；灰度、RGB；8/16 位）
# ----------------------------------------------------------------------------

class _MsbBitReader:
    def __init__(self, data):
        self.data = data
        self.pos = 0
        self.bit = 0

    def read(self, n):
        v = 0
        for _ in range(n):
            if self.pos >= len(self.data):
                return -1
            v = (v << 1) | ((self.data[self.pos] >> (7 - self.bit)) & 1)
            self.bit += 1
            if self.bit == 8:
                self.bit = 0
                self.pos += 1
        return v


def _tiff_lzw_decode(data):
    reader = _MsbBitReader(data)
    clear = 256
    eoi = 257
    code_size = 9
    table = {i: bytes([i]) for i in range(256)}
    next_code = 258
    out = bytearray()
    prev = b""
    while True:
        code = reader.read(code_size)
        if code < 0:
            break
        if code == eoi:
            break
        if code == clear:
            table = {i: bytes([i]) for i in range(256)}
            next_code = 258
            code_size = 9
            prev = b""
            continue
        if code in table:
            entry = table[code]
        elif code == next_code and prev:
            entry = prev + prev[:1]
        else:
            raise ValueError("TIFF LZW 非法码 %d" % code)
        out += entry
        if prev and next_code < 4096:
            table[next_code] = prev + entry[:1]
            next_code += 1
            if next_code == (1 << code_size) - 1 and code_size < 12:
                code_size += 1
        prev = entry
    return bytes(out)


def _packbits_decode(data):
    out = bytearray()
    i = 0
    n = len(data)
    while i < n:
        b = data[i]
        i += 1
        if b == 128:
            continue
        if b < 128:
            cnt = b + 1
            out += data[i:i + cnt]
            i += cnt
        else:
            cnt = 257 - b
            if i >= n:
                break
            out += bytes([data[i]]) * cnt
            i += 1
    return bytes(out)


_TIFF_TYPE_SIZE = {1: 1, 2: 1, 3: 2, 4: 4, 5: 8, 6: 1, 7: 1, 8: 2, 9: 4,
                   10: 8, 11: 4, 12: 8}


def _tiff_read_value(data, bo, typ, cnt, off):
    size = _TIFF_TYPE_SIZE.get(typ, 0)
    total = size * cnt
    if total <= 4:
        raw = struct.pack(bo + "I", off)[:total]
    else:
        raw = data[off:off + total]
    if typ == 3:  # SHORT
        return list(struct.unpack(bo + "%dH" % cnt, raw))
    if typ == 4:  # LONG
        return list(struct.unpack(bo + "%dI" % cnt, raw))
    if typ == 1:  # BYTE
        return list(raw)
    if typ in (2, 7):
        return raw.rstrip(b"\x00").decode("latin-1", "replace")
    if typ == 5:  # RATIONAL
        nums = struct.unpack(bo + "%dI" % (cnt * 2), raw)
        return [(nums[i], nums[i + 1]) for i in range(0, len(nums), 2)]
    return raw


def read_tiff(path):
    raw = open(path, "rb").read()
    if len(raw) < 8:
        raise ValueError("TIFF 太短")
    if raw[:2] == b"II":
        bo = "<"
    elif raw[:2] == b"MM":
        bo = ">"
    else:
        raise ValueError("非 TIFF 文件")
    (magic,) = struct.unpack(bo + "H", raw[2:4])
    if magic != 42:
        raise ValueError("TIFF 魔数错误")
    (ifd_off,) = struct.unpack(bo + "I", raw[4:8])
    (n,) = struct.unpack(bo + "H", raw[ifd_off:ifd_off + 2])
    tags = {}
    for i in range(n):
        off = ifd_off + 2 + i * 12
        tag, typ, cnt, val = struct.unpack(bo + "HHII", raw[off:off + 12])
        tags[tag] = _tiff_read_value(raw, bo, typ, cnt, val)

    def scalar(key, default):
        v = tags.get(key, default)
        if isinstance(v, (list, tuple)):
            return int(v[0]) if v else int(default)
        return int(v)

    width = scalar(256, 0)
    height = scalar(257, 0)
    bps = tags.get(258, [8])
    if isinstance(bps, (int, float)):
        bps = [bps]
    depth = int(bps[0])
    compression = scalar(259, 1)
    photo = scalar(262, 1)
    samples = scalar(277, 1)
    planar = scalar(284, 1)
    predictor = scalar(317, 1)
    strip_offsets = tags.get(273, [])
    strip_counts = tags.get(279, [])
    rows_per_strip = scalar(278, height or 1)
    if isinstance(strip_offsets, int):
        strip_offsets = [strip_offsets]
    if isinstance(strip_counts, int):
        strip_counts = [strip_counts]
    if not width or not height or not strip_offsets:
        raise ValueError("TIFF 缺少关键标签")
    if planar != 1:
        raise ValueError("TIFF planar=2 不支持")
    if predictor != 1:
        raise ValueError("TIFF predictor=%d 不支持" % predictor)
    if photo not in (0, 1, 2):
        raise ValueError("TIFF 光度解释 %d 不支持" % photo)
    channels = 3 if photo == 2 else 1
    if photo == 2 and samples != 3:
        raise ValueError("TIFF RGB 但 SamplesPerPixel=%d" % samples)
    if photo in (0, 1) and samples not in (1, 0):
        channels = samples if samples >= 1 else 1

    strip_bytes = bytearray()
    for off, cnt in zip(strip_offsets, strip_counts):
        seg = raw[off:off + cnt]
        if compression == 1:
            strip_bytes += seg
        elif compression in (8, 32946):
            strip_bytes += zlib.decompress(seg)
        elif compression == 32773:
            strip_bytes += _packbits_decode(seg)
        elif compression == 5:
            strip_bytes += _tiff_lzw_decode(seg)
        else:
            raise ValueError("TIFF 压缩 %d 不支持" % compression)

    bytes_per_sample = depth // 8
    bpp = channels * bytes_per_sample
    expected = width * height * bpp
    if len(strip_bytes) < expected:
        raise ValueError("TIFF 数据不足：%d < %d" % (len(strip_bytes), expected))
    strip_bytes = strip_bytes[:expected]

    if depth == 16:
        px8 = bytearray()
        for i in range(0, len(strip_bytes), 2):
            px8.append(strip_bytes[i])
        pixels = bytes(px8)
        note = "16-bit -> 8-bit（取高字节显示）"
    elif depth == 8:
        pixels = bytes(strip_bytes)
        note = "8-bit"
    else:
        raise ValueError("TIFF 位深 %d 不支持" % depth)

    # 光度解释 0 = WhiteIsZero（反相为 BlackIsZero 灰度显示）
    if photo == 0:
        pixels = bytes(255 - b for b in pixels)
        note += "; WhiteIsZero 反相"
    return ImageData(width, height, channels, depth, pixels, source=path, note=note)


def read_image(path):
    """按扩展名解码图像；JPEG/BMP/GIF 只读尺寸（需 PIL 才能合并像素）。"""
    low = path.lower()
    if low.endswith(".png"):
        return read_png(path), "png"
    if low.endswith((".tif", ".tiff")):
        return read_tiff(path), "tiff"
    if low.endswith((".jpg", ".jpeg")):
        w, h, c = read_jpeg_dims(path)
        return ImageData(w, h, c, 8, b"", source=path,
                         note="JPEG 仅读尺寸，像素合并需 PIL/ImageMagick"), "jpeg"
    if low.endswith(".bmp"):
        raw = open(path, "rb").read()
        if raw[:2] != b"BM":
            raise ValueError("非 BMP")
        w, h = struct.unpack("<ii", raw[18:26])
        return ImageData(abs(w), abs(h), 3, 8, b"", source=path,
                         note="BMP 仅读尺寸，像素合并需 PIL"), "bmp"
    if low.endswith(".gif"):
        raw = open(path, "rb").read()
        if raw[:6] not in (b"GIF87a", b"GIF89a"):
            raise ValueError("非 GIF")
        w, h = struct.unpack("<HH", raw[6:10])
        return ImageData(w, h, 3, 8, b"", source=path,
                         note="GIF 仅读尺寸，像素合并需 PIL"), "gif"
    raise ValueError("不支持的图像格式：%s" % low)


# ----------------------------------------------------------------------------
# 比例尺物理
# ----------------------------------------------------------------------------

def nice_1_2_5(lo, hi):
    """返回 1-2-5×10^n 序列中落在 [lo,hi] 内、离区间中点最近的值。"""
    lo = float(lo)
    hi = float(hi)
    candidates = []
    e_lo = math.floor(math.log10(lo)) - 1
    e_hi = math.ceil(math.log10(hi)) + 1
    for e in range(e_lo, e_hi + 1):
        for m in (1, 2, 5):
            v = m * (10.0 ** e)
            if lo - 1e-9 <= v <= hi + 1e-9:
                candidates.append(v)
    center = (lo + hi) / 2.0
    if candidates:
        return min(candidates, key=lambda v: abs(v - center))
    best = None
    for e in range(e_lo, e_hi + 1):
        for m in (1, 2, 5):
            v = m * (10.0 ** e)
            if best is None or abs(v - center) < abs(best - center):
                best = v
    return best


def compute_scale_bar(width_px, um_per_px, frac_lo=0.15, frac_hi=0.25):
    """由图像宽与标定计算标尺：返回 (bar_um, bar_px, field_um)。"""
    if um_per_px is None or um_per_px <= 0:
        raise ValueError("缺少有效 µm/px 标定")
    field_um = width_px * um_per_px
    bar_um = nice_1_2_5(field_um * frac_lo, field_um * frac_hi)
    bar_px = bar_um / um_per_px
    return bar_um, bar_px, field_um


def format_um(v):
    if v >= 1000:
        return "%.3g mm" % (v / 1000.0)
    if v < 1:
        return "%.0f nm" % (v * 1000.0)
    return "%.4g µm" % v


# ----------------------------------------------------------------------------
# 元数据发现与标定解析（证据溯源核心）
# ----------------------------------------------------------------------------

_CALIB_KEYS = ("um_per_px", "um_per_pixel", "micron_per_px", "pixel_size",
               "pixelsize", "pixel_size_um", "scale", "scale_um", "calibration",
               "umppx", "microns_per_pixel", "pixel_calibration")


def _find_calib(obj, path=(), hits=None):
    """递归查找标定数值与来源，返回 [(key_path, value, quote)]。"""
    if hits is None:
        hits = []
    if isinstance(obj, dict):
        for k, v in obj.items():
            kl = str(k).lower().replace(" ", "_").replace("-", "_")
            if kl in _CALIB_KEYS:
                if isinstance(v, (int, float)) and not isinstance(v, bool):
                    hits.append((path + (k,), float(v), v))
                elif isinstance(v, dict):
                    for kk in ("value", "um_per_px", "microns", "pixels", "um"):
                        if kk in v and isinstance(v[kk], (int, float)):
                            hits.append((path + (k, kk), float(v[kk]), v[kk]))
                            break
            _find_calib(v, path + (k,), hits)
    elif isinstance(obj, list):
        for i, v in enumerate(obj):
            _find_calib(v, path + (i,), hits)
    return hits


def _find_channels(obj, path=(), out=None):
    """查找通道描述（名称/颜色/路径），返回 [{name,color,path,key_path,quote}]。"""
    if out is None:
        out = []
    if isinstance(obj, dict):
        name = obj.get("name") or obj.get("channel") or obj.get("label")
        color = obj.get("color") or obj.get("colour") or obj.get("lut")
        fpath = obj.get("path") or obj.get("file") or obj.get("image")
        if isinstance(name, str):
            out.append({"name": name,
                        "color": color if isinstance(color, str) else None,
                        "path": fpath if isinstance(fpath, str) else None,
                        "key_path": list(path), "quote": name})
        for k, v in obj.items():
            kl = str(k).lower()
            if kl in ("channels", "images", "panels", "materials", "figure"):
                _find_channels(v, path + (k,), out)
            elif isinstance(v, (dict, list)):
                _find_channels(v, path + (k,), out)
    elif isinstance(obj, list):
        for i, v in enumerate(obj):
            _find_channels(v, path + (i,), out)
    return out


def parse_sidecar_meta(path):
    """从 sidecar 文本中抓取标定与通道线索（保守：只匹配显式数值）。"""
    txt = load_text(path)
    if not txt:
        return {}
    out = {"calib": [], "channels": []}
    for m in re.finditer(
            r"(?i)(um_per_px|micron_per_px|pixel\s*size|scale)\s*[:=]\s*([0-9.]+)",
            txt):
        out["calib"].append({"key": m.group(1), "value": float(m.group(2)),
                             "quote": m.group(0)})
    for m in re.finditer(r"(?i)\b(DAPI|GFP|RFP|mCherry|FITC|TRITC|Cy3|Cy5|"
                         r"Alexa\s*\d+|Hoechst|WGA|LC3|Phalloidin|NucBlue|"
                         r"EGFP|YFP|CFP|tdTomato)\b", txt):
        nm = m.group(0)
        if not any(c["name"] == nm for c in out["channels"]):
            out["channels"].append({"name": nm, "color": None, "quote": m.group(0)})
    return out


# 常见荧光通道默认 LUT（色盲友好优先：品红/绿替代红/绿）
_DEFAULT_LUTS = {
    "DAPI": "#00BFFF", "HOECHST": "#00BFFF", "NUCBLUE": "#00BFFF",
    "GFP": "#00FF00", "EGFP": "#00FF00", "FITC": "#00FF00",
    "ALEXA488": "#00FF00", "CFP": "#00FFFF", "YFP": "#FFD700",
    "RFP": "#FF3FFF", "MCHERRY": "#FF3FFF", "TDTOMATO": "#FF3FFF",
    "CY3": "#FF3FFF", "TRITC": "#FF3FFF", "CY5": "#FF3FFF",
    "FAR-RED": "#FF3FFF", "WGA": "#FF3FFF", "PHALLOIDIN": "#FF3FFF",
    "LC3": "#00FF00", "FM4-64": "#FF3FFF",
}


def lut_for(name):
    key = re.sub(r"[^A-Z0-9]", "", name.upper())
    for k, v in _DEFAULT_LUTS.items():
        if key == k or key.startswith(k) or k.startswith(key):
            return v
    return "#FFFFFF"


def _hex_rgb(color):
    c = (color or "#FFFFFF").strip().lstrip("#")
    if len(c) == 3:
        c = "".join(ch * 2 for ch in c)
    if len(c) != 6:
        return (255, 255, 255)
    try:
        return tuple(int(c[i:i + 2], 16) for i in (0, 2, 4))
    except ValueError:
        return (255, 255, 255)


# ----------------------------------------------------------------------------
# 通道合并
# ----------------------------------------------------------------------------

def merge_channels(images, luts):
    """加法合并各通道为 RGB 字节；像素过亮处饱和为白。"""
    if not images:
        raise ValueError("没有可合并的通道图像")
    w = images[0].width
    h = images[0].height
    rgb = [0] * (w * h * 3)
    for img, lut in zip(images, luts):
        if img.width != w or img.height != h:
            raise ValueError("通道尺寸不一致：%d×%d vs %d×%d" %
                             (w, h, img.width, img.height))
        gray = img.pixels
        r, g, b = _hex_rgb(lut)
        n = w * h
        if img.channels == 1:
            for i in range(n):
                v = gray[i]
                if v == 0:
                    continue
                rgb[3 * i] = min(255, rgb[3 * i] + v * r // 255)
                rgb[3 * i + 1] = min(255, rgb[3 * i + 1] + v * g // 255)
                rgb[3 * i + 2] = min(255, rgb[3 * i + 2] + v * b // 255)
        else:
            # RGB 图像按亮度加权，取其像素亮度作为单通道强度
            for i in range(n):
                rr = gray[3 * i]
                gg = gray[3 * i + 1]
                bb = gray[3 * i + 2]
                v = (rr * 299 + gg * 587 + bb * 114) // 1000
                if v == 0:
                    continue
                rgb[3 * i] = min(255, rgb[3 * i] + v * r // 255)
                rgb[3 * i + 1] = min(255, rgb[3 * i + 1] + v * g // 255)
                rgb[3 * i + 2] = min(255, rgb[3 * i + 2] + v * b // 255)
    return bytes(bytearray(rgb))


def _scale_rgb(rgb, sw, sh, dw, dh):
    """最近邻缩放到目标尺寸（保证标尺像素数不变时的清晰度可复核）。"""
    if sw == dw and sh == dh:
        return rgb
    out = bytearray(dw * dh * 3)
    for y in range(dh):
        sy = min(sh - 1, y * sh // dh)
        for x in range(dw):
            sx = min(sw - 1, x * sw // dw)
            src = (sy * sw + sx) * 3
            dst = (y * dw + x) * 3
            out[dst:dst + 3] = rgb[src:src + 3]
    return bytes(out)


def mean_luminance(rgb):
    n = len(rgb) // 3
    if n == 0:
        return 128
    total = 0
    for i in range(0, len(rgb), 3):
        total += rgb[i] * 299 + rgb[i + 1] * 587 + rgb[i + 2] * 114
    return total // (1000 * n)


# ----------------------------------------------------------------------------
# 图 spec 渲染（PNG 位图 + SVG）
# ----------------------------------------------------------------------------

def _bar_color(bg_lum):
    return (255, 255, 255) if bg_lum < 128 else (0, 0, 0)


def render_raster_png(spec):
    """按 spec 渲染像素 PNG，返回 bytes。"""
    W = int(spec.get("width", 1600))
    H = int(spec.get("height", 1000))
    bg = _hex_rgb(spec.get("background", "#000000"))
    panels = spec.get("panels", [])
    canvas = bytearray(W * H * 3)
    for i in range(W * H):
        canvas[3 * i:3 * i + 3] = bytes(bg)

    # 先算网格
    rows = max(1, int(spec.get("rows", 1)))
    cols = max(1, int(spec.get("cols", len(panels) or 1)))
    margin = int(spec.get("margin", 20))
    gap = int(spec.get("gap", 10))
    cell_w = (W - 2 * margin - (cols - 1) * gap) // cols
    cell_h = (H - 2 * margin - (rows - 1) * gap) // rows

    for idx, p in enumerate(panels):
        r, c = divmod(idx, cols)
        x0 = margin + c * (cell_w + gap)
        y0 = margin + r * (cell_h + gap)
        # 合并通道
        imgs = []
        luts = []
        for ch in p.get("channels", []):
            impath = ch.get("path")
            if not impath or not os.path.exists(impath):
                continue
            try:
                img, _fmt = read_image(impath)
            except Exception as e:  # noqa: BLE001
                continue
            if not img.pixels:
                continue
            imgs.append(img)
            luts.append(ch.get("color") or "#FFFFFF")
        if not imgs:
            # 无像素可显示：画占位 + 说明
            draw_rect(canvas, W, x0, y0, x0 + cell_w, y0 + cell_h, (32, 32, 32))
            draw_text(canvas, W, x0 + 6, y0 + 6, "NO DATA", (255, 128, 128), 2)
            continue
        merged = merge_channels(imgs, luts)
        # 等比缩放并居中
        sw, sh = imgs[0].width, imgs[0].height
        scale = min(cell_w / sw, cell_h / sh)
        dw, dh = max(1, int(sw * scale)), max(1, int(sh * scale))
        offx = x0 + (cell_w - dw) // 2
        offy = y0 + (cell_h - dh) // 2
        scaled = _scale_rgb(merged, sw, sh, dw, dh)
        _blit(canvas, W, scaled, offx, offy, dw, dh)

        # 比例尺
        if p.get("scale_bar"):
            sb = p["scale_bar"]
            bar_um = sb.get("um")
            umppx = sb.get("um_per_px")
            if umppx and bar_um:
                bar_px = int(round(bar_um / umppx * scale))
                bar_px = max(3, bar_px)
                lw = max(2, min(6, int(round(sh * scale * 0.012))))
                pad = max(6, int(round(min(dw, dh) * 0.05)))
                bx2 = offx + dw - pad
                bx1 = bx2 - bar_px
                by = offy + dh - pad
                col = _bar_color(mean_luminance(merged))
                draw_rect(canvas, W, bx1, by, bx2, by + lw, col)
                label = sb.get("label") or format_um(bar_um)
                draw_text(canvas, W, bx1, by - 12 - 4, label, col, 2)

        # 面板字母
        if p.get("letter"):
            col = (255, 255, 255) if mean_luminance(merged) < 128 else (0, 0, 0)
            draw_text(canvas, W, offx + 6, offy + 6, str(p["letter"]), col, 2)

    # 图注/通道图例（底部）
    legend = spec.get("legend")
    if legend and legend.get("items"):
        lx = margin
        ly = H - margin + 4
        for it in legend["items"]:
            if ly > H - 20:
                break
            col = _hex_rgb(it.get("color") or "#FFFFFF")
            draw_rect(canvas, W, lx, ly, lx + 16, ly + 16, col)
            draw_rect(canvas, W, lx, ly, lx + 16, ly + 16, (128, 128, 128), border=True)
            draw_text(canvas, W, lx + 22, ly + 1, it.get("name", "?").upper(), col, 1)
            lx += 22 + max(60, len(it.get("name", "")) * 10)
    return encode_png(W, H, bytes(canvas))


def draw_rect(buf, W, x0, y0, x1, y1, color, border=False):
    H = len(buf) // (W * 3)
    x0, x1 = max(0, min(x0, x1)), min(W - 1, max(x0, x1))
    y0, y1 = max(0, min(y0, y1)), min(H - 1, max(y0, y1))
    for y in range(y0, y1 + 1):
        for x in range(x0, x1 + 1):
            if border and not (x == x0 or x == x1 or y == y0 or y == y1):
                continue
            o = (y * W + x) * 3
            buf[o:o + 3] = bytes(color)


def _blit(buf, W, rgb, x0, y0, w, h):
    H = len(buf) // (W * 3)
    for y in range(h):
        py = y0 + y
        if py < 0 or py >= H:
            continue
        for x in range(w):
            px = x0 + x
            if px < 0 or px >= W:
                continue
            src = (y * w + x) * 3
            dst = (py * W + px) * 3
            buf[dst:dst + 3] = rgb[src:src + 3]


def render_svg(spec, out_path):
    """按 spec 渲染可编辑 SVG（矢量标尺/文字 + 内嵌合并位图）。"""
    W = int(spec.get("width", 1600))
    H = int(spec.get("height", 1000))
    bg = spec.get("background", "#000000")
    parts = [
        '<?xml version="1.0" encoding="UTF-8"?>',
        '<svg xmlns="http://www.w3.org/2000/svg" width="%d" height="%d" '
        'viewBox="0 0 %d %d">' % (W, H, W, H),
        '<rect width="%d" height="%d" fill="%s" data-evidence-id="canvas" '
        'data-source-ref="%s"/>' % (W, H, bg, spec.get("case_id", "unknown")),
    ]
    rows = max(1, int(spec.get("rows", 1)))
    cols = max(1, int(spec.get("cols", len(spec.get("panels", [])) or 1)))
    margin = int(spec.get("margin", 20))
    gap = int(spec.get("gap", 10))
    cell_w = (W - 2 * margin - (cols - 1) * gap) // cols
    cell_h = (H - 2 * margin - (rows - 1) * gap) // rows

    for idx, p in enumerate(spec.get("panels", [])):
        r, c = divmod(idx, cols)
        x0 = margin + c * (cell_w + gap)
        y0 = margin + r * (cell_h + gap)
        imgs, luts = [], []
        for ch in p.get("channels", []):
            impath = ch.get("path")
            if not impath or not os.path.exists(impath):
                continue
            try:
                img, _fmt = read_image(impath)
            except Exception:  # noqa: BLE001
                continue
            if not img.pixels:
                continue
            imgs.append(img)
            luts.append(ch.get("color") or "#FFFFFF")
        evid = p.get("evidence_id", "panel_%d" % idx)
        if imgs:
            merged = merge_channels(imgs, luts)
            sw, sh = imgs[0].width, imgs[0].height
            scale = min(cell_w / sw, cell_h / sh)
            dw, dh = max(1, int(sw * scale)), max(1, int(sh * scale))
            offx = x0 + (cell_w - dw) // 2
            offy = y0 + (cell_h - dh) // 2
            b64 = base64.b64encode(encode_png(sw, sh, merged)).decode("ascii")
            parts.append(
                '<image x="%d" y="%d" width="%d" height="%d" '
                'href="data:image/png;base64,%s" preserveAspectRatio="none" '
                'data-evidence-id="%s"/>' % (offx, offy, dw, dh, b64, evid))
            lum = mean_luminance(merged)
            text_col = "#FFFFFF" if lum < 128 else "#000000"
            if p.get("scale_bar"):
                sb = p["scale_bar"]
                umppx = sb.get("um_per_px")
                if umppx and sb.get("um"):
                    bar_px = sb["um"] / umppx * scale
                    pad = max(6, min(dw, dh) * 0.05)
                    bx2 = offx + dw - pad
                    bx1 = bx2 - bar_px
                    by = offy + dh - pad
                    label = sb.get("label") or format_um(sb["um"])
                    parts.append(
                        '<line x1="%.2f" y1="%.2f" x2="%.2f" y2="%.2f" '
                        'stroke="%s" stroke-width="%d" data-evidence-id="%s" '
                        'data-source-ref="%s"/>' % (bx1, by, bx2, by, text_col,
                                                     max(2, int(sh * scale * 0.012)),
                                                     sb.get("evidence_id", evid),
                                                     sb.get("source_ref", "")))
                    parts.append(
                        '<text x="%.2f" y="%.2f" font-family="Arial,Helvetica,'
                        'sans-serif" font-size="%d" fill="%s" '
                        'data-evidence-id="%s">%s</text>' % (
                            bx1, by - 8, max(12, int(sh * scale * 0.02)),
                            text_col, sb.get("evidence_id", evid), label))
            if p.get("letter"):
                parts.append(
                    '<text x="%d" y="%d" font-family="Arial,Helvetica,sans-serif" '
                    'font-size="%d" fill="%s" font-weight="bold">%s</text>' % (
                        offx + 8, offy + 22, max(18, int(cell_h * 0.05)),
                        text_col, p["letter"]))
        else:
            parts.append(
                '<rect x="%d" y="%d" width="%d" height="%d" fill="#202020" '
                'data-evidence-id="%s"/>' % (x0, y0, cell_w, cell_h, evid))
            parts.append('<text x="%d" y="%d" fill="#ff8080" '
                         'font-family="sans-serif">NO DATA</text>' % (x0 + 6, y0 + 18))

    legend = spec.get("legend")
    if legend and legend.get("items"):
        lx = margin
        ly = H - margin + 6
        for it in legend["items"]:
            col = it.get("color") or "#FFFFFF"
            parts.append('<rect x="%d" y="%d" width="14" height="14" fill="%s" '
                         'stroke="#808080"/>' % (lx, ly, col))
            parts.append('<text x="%d" y="%d" font-family="Arial,Helvetica,'
                         'sans-serif" font-size="14" fill="#CCCCCC">%s</text>' % (
                             lx + 20, ly + 12, it.get("name", "")))
            lx += 20 + max(60, len(it.get("name", "")) * 9)
    parts.append("</svg>")
    with open(out_path, "w", encoding="utf-8") as f:
        f.write("\n".join(parts))
    return out_path


# ----------------------------------------------------------------------------
# result.json 校验
# ----------------------------------------------------------------------------

_REQUIRED = ["case_id", "status", "primary_outputs", "editable_source_files",
             "export_files", "provenance", "sources", "uncertainty",
             "pending_human", "change_log"]


def validate_result(result_path, output_dir):
    errors, warnings = [], []
    try:
        res, note = load_json(result_path)
    except Exception as e:  # noqa: BLE001
        return ["result.json 无法解析：%s" % e], []
    if not isinstance(res, dict):
        return ["result.json 不是对象"], []
    for key in _REQUIRED:
        if key not in res:
            errors.append("缺少字段 %s" % key)
    cid = res.get("case_id")
    if not cid or cid == "unknown":
        warnings.append("case_id 缺失或为 unknown")
    for it in res.get("evidence_map", []):
        if not isinstance(it, dict):
            errors.append("evidence_map 项不是对象")
            continue
        if not it.get("locator"):
            errors.append("evidence_map %s 缺 locator" % it.get("id", "?"))
        if not it.get("quote"):
            errors.append("evidence_map %s 缺 quote" % it.get("id", "?"))
    for f in res.get("editable_source_files", []) + res.get("primary_outputs", []):
        p = f.get("path")
        if p and not os.path.isabs(p):
            full = os.path.join(output_dir, p)
            if not os.path.exists(full):
                warnings.append("产物不存在：%s" % p)
    for f in res.get("export_files", []):
        p = f.get("path")
        if p and f.get("status", "ok") != "failed" and not os.path.isabs(p):
            if not os.path.exists(os.path.join(output_dir, p)):
                errors.append("导出件缺失：%s" % p)
    return errors, warnings


# ----------------------------------------------------------------------------
# 结果合并
# ----------------------------------------------------------------------------

def merge_result(result_path, evidence_path, spec_path, work_dir):
    res, note = load_json(result_path)
    if not isinstance(res, dict):
        res = {"case_id": "unknown", "status": "partial"}
    evidence = {}
    if evidence_path and os.path.exists(evidence_path):
        ev, _n = load_json(evidence_path)
        if isinstance(ev, dict):
            evidence = ev
    spec = {}
    if spec_path and os.path.exists(spec_path):
        sp, _n = load_json(spec_path)
        if isinstance(sp, dict):
            spec = sp

    ev_map = evidence.get("evidence_map", [])
    prov = evidence.get("provenance", [])
    sources = evidence.get("sources", [])
    res["evidence_map"] = ev_map
    res["provenance"] = prov
    res["sources"] = sources or res.get("sources", [])
    for key in ("uncertainty", "pending_human", "errors", "degradations"):
        extra = evidence.get(key, [])
        if extra:
            res.setdefault(key, [])
            for it in extra:
                if it not in res[key]:
                    res[key].append(it)

    # 产物扫描：以 output 目录真实文件为准，不虚构路径
    out_dir = os.path.dirname(os.path.abspath(result_path))
    svg_path = os.path.join(out_dir, "figure.svg")
    png_path = os.path.join(out_dir, "figure.png")

    def _unique_append(lst, item):
        if lst is None:
            return [item]
        for old in lst:
            if old.get("path") == item.get("path"):
                return lst
        lst.append(item)
        return lst

    primary = res.get("primary_outputs") or []
    editable = res.get("editable_source_files") or []
    exports = res.get("export_files") or []

    if os.path.exists(svg_path):
        svg_size = os.path.getsize(svg_path)
        item = {"path": "figure.svg", "kind": "svg", "layers": True,
                "editable_text": True, "note": "矢量标尺/文字可独立编辑"}
        editable = _unique_append(editable, item)
        primary = _unique_append(primary, {"path": "figure.svg", "kind": "svg"})
        res["change_log"].append({"time": now_iso(), "action": "merge",
                                  "detail": "登记 SVG %d bytes" % svg_size})
    if os.path.exists(png_path):
        try:
            img = read_png(png_path)
            w, h = img.width, img.height
        except Exception:  # noqa: BLE001
            w, h = None, None
        png_size = os.path.getsize(png_path)
        exports = _unique_append(exports, {
            "path": "figure.png", "format": "png",
            "width_px": w, "height_px": h,
            "dpi": 300, "color_space": "RGB",
            "font_check": "rasterized", "tool": "pure-stdlib",
            "note": "像素标尺+5×7 位图字体；如需矢量文字请用 figure.svg",
        })
        if not any(p.get("path") == "figure.png" for p in primary):
            primary.append({"path": "figure.png", "kind": "png"})

    # 外部导出件（export 命令写的记录）
    export_records_path = os.path.join(work_dir, "export_records.json") if work_dir else ""
    if export_records_path and os.path.exists(export_records_path):
        recs, _n = load_json(export_records_path)
        if isinstance(recs, dict):
            for r in recs.get("records", []):
                if r.get("status") == "ok" and r.get("path"):
                    full = os.path.join(out_dir, r["path"])
                    if os.path.exists(full) and r["path"] != "figure.png":
                        exports = _unique_append(exports, {
                            "path": r["path"], "format": r.get("format", "png"),
                            "tool": r.get("tool"), "note": "外部渲染器导出",
                        })

    res["primary_outputs"] = primary
    res["editable_source_files"] = editable
    res["export_files"] = exports

    # 状态判定：产物存在 + 证据非空 + 无致命错误
    if res.get("status") != "failed":
        errs = res.get("errors", []) or []
        has_product = bool(primary or editable or exports)
        complete = bool(has_product and not errs and ev_map)
        res["status"] = "complete" if complete else "partial"
    res["change_log"].append({
        "time": now_iso(), "action": "merge",
        "detail": "合并 evidence_map=%d provenance=%d sources=%d；产物=%d" % (
            len(ev_map), len(prov), len(sources), len(primary)),
    })
    save_json(result_path, res)
    return res
