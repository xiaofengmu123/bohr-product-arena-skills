#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""fluoresce_core.py — 荧光显微组图与比例尺 Skill 核心实现（仅 Python 标准库）。

设计取舍（相对参考包 sci-figure-editor 的差异，属于本包的可说明创新）：
1. 领域专用：面向荧光显微多通道组图 + 比例尺，不做通用机制图。
2. 校验顺序不同：先「标定(calibrate)」→ 再「布局(render)」→ 再「导出(export)」
   → 最后「契约(validate/merge)」。标定不通过就不出图，避免画完才发现尺子错。
3. 中间表示拆分：calibration.json（标定记录表，含 μm/px 与证据）与
   figure_spec.json（组图布局）分离，比例尺长度由标定表派生；改标定值重跑
   render 即可重绘，不手改 SVG。
4. 比例尺可机器复核：SVG 中写入 data-source-width-px / data-display-scale /
   data-um-per-px / data-scale-px / data-scale-label-um，validate 会重新量算
   图上比例尺的物理长度并与标注数字比对（学术诚信检查）。
5. 渲染器纯标准库生成分层 SVG；PNG 解码/合成用 zlib 自实现（见 _png 部分），
   SVG→PNG/PDF 导出通过外部 rsvg-convert / ImageMagick / Inkscape 逐级降级。
"""
import base64
import csv
import io
import json
import os
import re
import shutil
import struct
import subprocess
import sys
import zlib
from datetime import datetime, timezone

try:
    from xml.sax.saxutils import escape as _xml_escape
except Exception:  # pragma: no cover
    _xml_escape = None

# --------------------------------------------------------------------------- #
# 通用工具
# --------------------------------------------------------------------------- #

MAX_FILE_BYTES = 2 * 1024 * 1024  # 单文件扫描上限 2MB（图像除外，可放大）
MAX_IMAGE_BYTES = 64 * 1024 * 1024

IMAGE_EXTS = (".png", ".tif", ".tiff", ".jpg", ".jpeg", ".bmp", ".gif")
META_EXTS = (".json", ".yaml", ".yml", ".csv", ".txt", ".md")


def now_iso():
    return datetime.now(timezone.utc).astimezone().isoformat(timespec="seconds")


def read_text(path):
    """容错读文本：BOM、utf-8-sig、gb18030、latin-1 逐级降级。返回 (text, err)。"""
    try:
        raw = open(path, "rb").read()
    except Exception as e:
        return "", "读取失败: %s" % e
    for enc in ("utf-8-sig", "utf-8", "gb18030", "latin-1"):
        try:
            return raw.decode(enc), ""
        except Exception:
            continue
    return raw.decode("latin-1", "replace"), "编码降级为 latin-1"


def load_json(path):
    """容错读 JSON。返回 (obj_or_None, err)。"""
    text, err = read_text(path)
    if err:
        return None, err
    if not text.strip():
        return None, "空文件"
    try:
        return json.loads(text), ""
    except Exception as e:
        # 去掉注释、尾逗号等常见脏 JSON 再试
        cleaned = re.sub(r"//[^\n]*|/\*.*?\*/", "", text, flags=re.S)
        try:
            return json.loads(cleaned), ""
        except Exception as e2:
            return None, "JSON 解析失败: %s" % e2


def save_json(path, obj):
    os.makedirs(os.path.dirname(os.path.abspath(path)) or ".", exist_ok=True)
    with open(path, "w", encoding="utf-8") as f:
        json.dump(obj, f, ensure_ascii=False, indent=2)
    return path


def xml_escape(s):
    if _xml_escape is not None:
        return _xml_escape(s)
    return (str(s).replace("&", "&amp;").replace("<", "&lt;")
            .replace(">", "&gt;").replace('"', "&quot;").replace("'", "&apos;"))


def safe_name(s):
    s = re.sub(r"[^0-9A-Za-z._-]+", "_", str(s).strip())
    return s or "unnamed"


# --------------------------------------------------------------------------- #
# 纯标准库图像 I/O（尺寸探测 + PNG 解码/编码/合成）
# --------------------------------------------------------------------------- #

PNG_SIG = b"\x89PNG\r\n\x1a\n"


def _chunks(data):
    i = 8
    out = []
    while i + 8 <= len(data):
        (length,) = struct.unpack(">I", data[i:i + 4])
        ctype = data[i + 4:i + 8]
        cdata = data[i + 8:i + 8 + length]
        out.append((ctype, cdata))
        i += 12 + length
    return out


def _paeth(a, b, c):
    p = a + b - c
    pa, pb, pc = abs(p - a), abs(p - b), abs(p - c)
    if pa <= pb and pa <= pc:
        return a
    if pb <= pc:
        return b
    return c


def png_info(data):
    if not data.startswith(PNG_SIG):
        return None
    for ctype, cdata in _chunks(data):
        if ctype == b"IHDR" and len(cdata) >= 13:
            w, h, depth, ctype_byte, comp, filt, interlace = struct.unpack(">IIBBBBB", cdata[:13])
            return {"width": w, "height": h, "bit_depth": depth,
                    "color_type": ctype_byte, "interlace": interlace,
                    "format": "png"}
    return None


def _png_mode(color_type):
    return {0: "L", 2: "RGB", 3: "L", 4: "LA", 6: "RGBA"}.get(color_type)


def _png_channels(color_type):
    return {0: 1, 2: 3, 3: 1, 4: 2, 6: 4}.get(color_type, 1)


def png_decode(data):
    """解码 8/16 位 PNG（灰度/调色板/RGB/RGBA），返回 dict(w,h,mode,pixels)。"""
    info = png_info(data)
    if not info:
        return None
    w, h, depth, ct = info["width"], info["height"], info["bit_depth"], info["color_type"]
    if info["interlace"] != 0:
        return None  # 隔行扫描罕见，交给外部工具
    if ct not in (0, 2, 3, 4, 6):
        return None
    idat = b""
    plte = None
    for ctype, cdata in _chunks(data):
        if ctype == b"IDAT":
            idat += cdata
        elif ctype == b"PLTE":
            plte = cdata
    try:
        raw = zlib.decompress(idat)
    except Exception:
        return None
    bpc = max(1, depth // 8)  # bytes per sample
    ch = _png_channels(ct)
    bpp = bpc * ch
    stride = w * bpp
    scan = []
    for y in range(h):
        row = bytearray(raw[y * (stride + 1):(y + 1) * (stride + 1)])
        f = row[0]
        recon = bytearray(row[1:])
        if f == 1:
            for i in range(bpp, stride):
                recon[i] = (recon[i] + recon[i - bpp]) & 0xFF
        elif f == 2:
            if y > 0:
                prev = scan[-1]
                for i in range(stride):
                    recon[i] = (recon[i] + prev[i]) & 0xFF
        elif f == 3:
            if y > 0:
                prev = scan[-1]
                for i in range(stride):
                    left = recon[i - bpp] if i >= bpp else 0
                    recon[i] = (recon[i] + ((left + prev[i]) >> 1)) & 0xFF
            else:
                for i in range(bpp, stride):
                    recon[i] = (recon[i] + (recon[i - bpp] >> 1)) & 0xFF
        elif f == 4:
            if y > 0:
                prev = scan[-1]
                for i in range(stride):
                    a = recon[i - bpp] if i >= bpp else 0
                    b = prev[i]
                    c = prev[i - bpp] if i >= bpp else 0
                    recon[i] = (recon[i] + _paeth(a, b, c)) & 0xFF
            else:
                for i in range(bpp, stride):
                    recon[i] = (recon[i] + recon[i - bpp]) & 0xFF
        scan.append(bytes(recon))
    if bpc == 2:
        # 16 位降采样到 8 位（取高字节即 >>8），供显示与合成
        scan = [bytes(row[i] for i in range(0, len(row), 2)) for row in scan]
    if ct == 3:
        if not plte:
            return None
        lut = [plte[i:i + 3] for i in range(0, len(plte), 3)]
        px = bytearray()
        for row in scan:
            for v in row:
                if v < len(lut):
                    px += lut[v]
                else:
                    px += b"\x00\x00\x00"
        mode = "RGB"
    elif ct in (0, 4, 2, 6):
        if depth < 8:
            # 1/2/4 位灰度解包
            scale = 255 // ((1 << depth) - 1)
            unpacked = []
            step = 8 // depth
            for row in scan:
                nr = bytearray()
                for byte in row:
                    for k in range(step - 1, -1, -1):
                        nr.append(((byte >> (k * depth)) & ((1 << depth) - 1)) * scale)
                unpacked.append(bytes(nr))
            scan = unpacked
            if ct in (4, 6):
                return None  # 低位深带 alpha 罕见
        mode = _png_mode(ct)
        px = b"".join(scan)
    else:
        return None
    return {"w": w, "h": h, "mode": mode, "pixels": px}


def encode_png(raster):
    """把 raster dict(w,h,mode,pixels) 编码为 PNG bytes。"""
    w, h, mode = raster["w"], raster["h"], raster["mode"]
    ch = {"L": 1, "LA": 2, "RGB": 3, "RGBA": 4}[mode]
    ct = {"L": 0, "LA": 4, "RGB": 2, "RGBA": 6}[mode]

    def chunk(t, d):
        return struct.pack(">I", len(d)) + t + d + struct.pack(">I", zlib.crc32(t + d) & 0xFFFFFFFF)

    ihdr = struct.pack(">IIBBBBB", w, h, 8, ct, 0, 0, 0)
    raw = bytearray()
    stride = w * ch
    px = raster["pixels"]
    for y in range(h):
        raw.append(0)
        raw += px[y * stride:(y + 1) * stride]
    idat = zlib.compress(bytes(raw), 9)
    return PNG_SIG + chunk(b"IHDR", ihdr) + chunk(b"IDAT", idat) + chunk(b"IEND", b"")


def img_probe(path):
    """探测常见格式的宽度/高度，纯标准库（不完整解码）。"""
    try:
        with open(path, "rb") as f:
            head = f.read(2)
            f.seek(0)
            data = f.read()
    except Exception:
        return None
    if len(data) < 24:
        return None
    if head == b"\x89P":
        return png_info(data)
    if head == b"\xff\xd8":
        i = 2
        while i + 9 < len(data):
            if data[i] != 0xFF:
                i += 1
                continue
            marker = data[i + 1]
            if marker in (0xC0, 0xC1, 0xC2, 0xC3, 0xC5, 0xC6, 0xC7, 0xC9, 0xCA, 0xCB, 0xCD, 0xCE, 0xCF):
                h, w = struct.unpack(">HH", data[i + 5:i + 9])
                return {"width": w, "height": h, "format": "jpeg"}
            if marker in (0xD8, 0xD9) or 0xD0 <= marker <= 0xD7:
                i += 2
                continue
            (seg,) = struct.unpack(">H", data[i + 2:i + 4])
            i += 2 + seg
        return None
    if data[:2] in (b"II", b"MM"):
        return _tiff_info(data)
    if data[:4] == b"GIF8":
        w, h = struct.unpack("<HH", data[6:10])
        return {"width": w, "height": h, "format": "gif"}
    if data[:2] == b"BM":
        w, h = struct.unpack("<II", data[18:26])
        return {"width": w, "height": h, "format": "bmp"}
    return None


def _tiff_info(data):
    endian = "<" if data[:2] == b"II" else ">"
    (magic,) = struct.unpack(endian + "H", data[2:4])
    if magic != 42:
        return None
    (offset,) = struct.unpack(endian + "I", data[4:8])
    out = {"format": "tiff"}
    try:
        while offset:
            (n,) = struct.unpack(endian + "H", data[offset:offset + 2])
            for k in range(n):
                entry = offset + 2 + k * 12
                tag, typ, cnt, val = struct.unpack(endian + "HHII", data[entry:entry + 12])
                if tag == 256 and typ == 3:
                    out["width"] = val
                elif tag == 256 and typ == 4:
                    (out["width"],) = struct.unpack(endian + "I", data[entry + 8:entry + 12])
                elif tag == 257 and typ == 3:
                    out["height"] = val
                elif tag == 257 and typ == 4:
                    (out["height"],) = struct.unpack(endian + "I", data[entry + 8:entry + 12])
                elif tag == 282 and typ == 5:  # XResolution
                    (out["xres_numer"],) = struct.unpack(endian + "I", data[entry + 8:entry + 12])
                    out["xres_denom"] = val
                elif tag == 296 and typ == 3:  # ResolutionUnit
                    out["res_unit"] = val
            (offset,) = struct.unpack(endian + "I", data[offset + 2 + n * 12:offset + 2 + n * 12 + 4])
    except Exception:
        pass
    return out if "width" in out and "height" in out else None


def merge_channels(rasters, colors, method="add"):
    """多通道灰度/彩色合成。method: add(荧光叠加) | max(最大投影)。返回 RGB raster。"""
    if not rasters:
        return None
    w, h = rasters[0]["w"], rasters[0]["h"]
    out = bytearray(w * h * 3)
    for ri, r in enumerate(rasters):
        if r["w"] != w or r["h"] != h:
            continue
        cr, cg, cb = colors[ri] if ri < len(colors) else (255, 255, 255)
        px = r["pixels"]
        ch = 1 if r["mode"] == "L" else 3 if r["mode"] in ("RGB",) else None
        if ch is None:
            ch = 4
        for p in range(w * h):
            if ch == 1:
                v = px[p]
            elif ch >= 3:
                v = (px[p * ch] + px[p * ch + 1] + px[p * ch + 2]) // 3
            else:
                v = 0
            if method == "max":
                out[p * 3] = max(out[p * 3], v * cr // 255)
                out[p * 3 + 1] = max(out[p * 3 + 1], v * cg // 255)
                out[p * 3 + 2] = max(out[p * 3 + 2], v * cb // 255)
            else:
                out[p * 3] = min(255, out[p * 3] + v * cr // 255)
                out[p * 3 + 1] = min(255, out[p * 3 + 1] + v * cg // 255)
                out[p * 3 + 2] = min(255, out[p * 3 + 2] + v * cb // 255)
    return {"w": w, "h": h, "mode": "RGB", "pixels": bytes(out)}


# --------------------------------------------------------------------------- #
# 输入发现
# --------------------------------------------------------------------------- #

def discover_inputs(input_dir):
    case_path, task_path = None, None
    images, metas, others = [], [], []
    warnings = []
    if not os.path.isdir(input_dir):
        return case_path, task_path, images, metas, warnings
    for name in sorted(os.listdir(input_dir)):
        p = os.path.join(input_dir, name)
        if not os.path.isfile(p):
            continue
        low = name.lower()
        try:
            size = os.path.getsize(p)
        except OSError:
            continue
        if low == "case.json":
            case_path = p
        elif low == "task.md":
            task_path = p
        elif low.endswith(IMAGE_EXTS):
            if size > MAX_IMAGE_BYTES:
                warnings.append("图像过大跳过: %s" % name)
                continue
            images.append(p)
        elif low.endswith(META_EXTS):
            if size > MAX_FILE_BYTES:
                warnings.append("元数据过大跳过: %s" % name)
                continue
            metas.append(p)
        else:
            others.append(p)
    return case_path, task_path, images, metas, warnings


def find_case_id(case):
    if not isinstance(case, dict):
        return "unknown"
    for k in ("case_id", "id", "caseId", "challenge_id", "challengeId", "armiId"):
        if isinstance(case.get(k), str) and case[k].strip():
            return case[k].strip()
    return "unknown"


def parse_output_contract(case):
    """从 case.json 提取 output_contract 的必需字段（原样回填全部键）。"""
    if not isinstance(case, dict):
        return {"required": [], "raw": None}
    oc = case.get("output_contract")
    if oc is None:
        # 兼容嵌套/异名
        for k in ("output", "contract", "result_schema", "output_schema"):
            if isinstance(case.get(k), dict):
                oc = case[k]
                break
    if not isinstance(oc, dict):
        return {"required": [], "raw": oc}
    fields = []
    for key in ("fields", "required_fields", "required", "keys"):
        if isinstance(oc.get(key), list):
            fields = [f for f in oc[key] if isinstance(f, str)]
            break
    if not fields and isinstance(oc.get("required"), str):
        fields = [oc["required"]]
    return {"required": fields, "raw": oc}


# --------------------------------------------------------------------------- #
# 标定提取（核心：μm/pixel 的溯源）
# --------------------------------------------------------------------------- #

_CAL_KEYS = (
    "um_per_px", "um_per_pixel", "microns_per_pixel", "micrometer_per_pixel",
    "pixel_size_um", "pixel_size", "pixelsize", "scale_um", "scale",
    "calibration", "calibration_um_per_px", "px_per_um", "pixels_per_um",
    "pixels_per_micron", "voxel_size_um", "spatial_calibration",
)
_OBJ_KEYS = ("objective", "objective_mag", "objective_magnification", "mag", "magnification")
_CAM_KEYS = ("camera_pixel_size", "camera_pixel_size_um", "pixel_size_camera",
             "sensor_pixel_size", "ccd_pixel_size")


def _first_num(obj, keys, default=None):
    for k in keys:
        v = obj.get(k) if isinstance(obj, dict) else None
        if v is None:
            continue
        if isinstance(v, (int, float)):
            return float(v)
        if isinstance(v, str):
            m = re.search(r"-?\d+(?:\.\d+)?", v)
            if m:
                return float(m.group(1))
    return default


def _parse_simple_yaml(text):
    """极简 YAML：仅平铺 key: value 与短列表，够用即可（无 PyYAML 依赖）。"""
    out = {}
    for line in text.splitlines():
        line = line.split("#", 1)[0].strip()
        if not line or ":" not in line:
            continue
        k, v = line.split(":", 1)
        k = k.strip().strip("'\"")
        v = v.strip().strip("'\"")
        if v in ("", "null", "~"):
            out[k] = None
        elif re.fullmatch(r"-?\d+", v):
            out[k] = int(v)
        elif re.fullmatch(r"-?\d+(\.\d+)?", v):
            out[k] = float(v)
        elif v.lower() in ("true", "false"):
            out[k] = v.lower() == "true"
        elif v.startswith("[") and v.endswith("]"):
            out[k] = [x.strip().strip("'\"") for x in v[1:-1].split(",") if x.strip()]
        else:
            out[k] = v
    return out


def _scan_metadata_files(metas):
    """把 sidecar 元数据扫成一个扁平 dict，记录 key 来源文件（用于溯源）。"""
    flat = {}
    notes = []
    for p in metas:
        text, err = read_text(p)
        if err:
            notes.append({"file": p, "error": err})
            continue
        low = p.lower()
        if low.endswith(".json"):
            obj, e = load_json(p)
            if obj is None:
                notes.append({"file": p, "error": e})
                continue
            flat[p] = obj
        elif low.endswith((".yaml", ".yml")):
            flat[p] = _parse_simple_yaml(text)
        elif low.endswith(".csv"):
            rows = list(csv.DictReader(io.StringIO(text)))
            if rows:
                flat[p] = rows
        else:
            flat[p] = text
    return flat, notes


def _channel_of_name(name, hints):
    """从文件名/元数据推测通道名与伪彩。hints 为 case 中的通道映射。"""
    if isinstance(hints, dict):
        for ch, pat in hints.items():
            if isinstance(pat, str) and pat.lower() in name.lower():
                return ch
    for ch in ("DAPI", "Hoechst", "GFP", "EGFP", "FITC", "RFP", "mCherry", "mRFP",
               "tdTomato", "Cy3", "Cy5", "Alexa", "TexasRed", "TRITC", "Alexa488",
               "Alexa546", "Alexa647", "Brightfield", "BF", "DIC", "Phase", "Merge", "merge"):
        if ch.lower() in name.lower():
            return ch
    return None


_CHANNEL_COLORS = {
    "dapi": (0, 0, 255), "hoechst": (0, 0, 255),
    "gfp": (0, 255, 0), "egfp": (0, 255, 0), "fitc": (0, 255, 0), "alexa488": (0, 255, 0),
    "rfp": (255, 0, 0), "mcherry": (255, 0, 0), "mrfp": (255, 0, 0), "tdtomato": (255, 0, 0),
    "cy3": (255, 128, 0), "cy5": (255, 0, 255), "alexa546": (255, 128, 0),
    "alexa647": (255, 0, 255), "texasred": (255, 0, 0), "tritc": (255, 0, 0),
    "brightfield": (255, 255, 255), "bf": (255, 255, 255), "dic": (255, 255, 255),
    "phase": (255, 255, 255), "merge": (255, 255, 255),
}


def hex_color(rgb):
    return "#%02X%02X%02X" % tuple(rgb)


def hex_to_rgb(s):
    if isinstance(s, str) and re.fullmatch(r"#?[0-9A-Fa-f]{6}", s):
        s = s.lstrip("#")
        return tuple(int(s[i:i + 2], 16) for i in (0, 2, 4))
    return (255, 255, 255)


def extract_calibration(input_dir, case, images, metas):
    """返回 (calibration, evidence, warnings)。calibration.panels 每条含溯源。"""
    cal = {"unit": "um", "panels": [], "defaults": {}}
    evidence = []
    warnings = []
    case_units = case.get("unit", "um") if isinstance(case, dict) else "um"

    # 1) 全局标定（case 顶层 / output_contract / 直接字段）
    global_um_per_px, global_quote = None, ""
    for gk in _CAL_KEYS:
        if isinstance(case, dict) and case.get(gk) is not None:
            global_um_per_px = _first_num(case, (gk,), None)
            global_quote = str(case.get(gk))
            break
    if global_um_per_px is None and isinstance(case.get("calibration"), dict):
        for gk in _CAL_KEYS:
            if case["calibration"].get(gk) is not None:
                global_um_per_px = _first_num(case["calibration"], (gk,), None)
                global_quote = str(case["calibration"].get(gk))
                break
    global_source = "case.json(顶层标定字段)"

    # 2) 逐图/逐面板标定（case.panels / case.images / case.channels）
    panel_map = {}
    panels_cfg = None
    if isinstance(case, dict):
        for k in ("panels", "images", "channels", "fields"):
            if isinstance(case.get(k), list):
                panels_cfg = case[k]
                break
    if panels_cfg:
        for item in panels_cfg:
            if not isinstance(item, dict):
                continue
            name = (item.get("file") or item.get("path") or item.get("name")
                    or item.get("id") or "")
            key = str(name).lower()
            panel_map[key] = item

    # 3) sidecar 元数据
    flat, mnotes = _scan_metadata_files(metas)
    warnings.extend(mnotes)

    def sidecar_lookup(img_name):
        for sp, obj in flat.items():
            if isinstance(obj, dict):
                # 元数据里直接给本文件标定
                for kk in _CAL_KEYS:
                    if kk in obj and (img_name.lower() in str(obj.get("file", "")).lower()
                                      or "file" not in obj):
                        return obj, "sidecar:%s:%s" % (os.path.basename(sp), kk)
            elif isinstance(obj, list):
                for row in obj:
                    if isinstance(row, dict) and img_name.lower() in str(
                            row.get("file", "")).lower():
                        return row, "sidecar:%s(row)" % os.path.basename(sp)
        return None, None

    for img in images:
        name = os.path.basename(img)
        probe = img_probe(img)
        if not probe:
            warnings.append({"item": name, "reason": "无法解析图像尺寸", "impact": "跳过",
                             "mitigation": "检查文件格式或转 PNG"})
            continue
        w, h = probe["width"], probe["height"]
        rec = {"id": "img_%03d" % (len(cal["panels"]) + 1),
               "image": img, "name": name, "width_px": w, "height_px": h,
               "format": probe.get("format", "?")}
        um_per_px, src, quote_hint = None, None, ""

        # 逐图配置优先
        cfg = panel_map.get(name.lower()) or panel_map.get(name) or {}
        if isinstance(cfg, dict):
            um_per_px = _first_num(cfg, _CAL_KEYS, None)
            if um_per_px is not None:
                src = "case.json:%s" % (cfg.get("file") or cfg.get("id") or "panel")
                for ck in _CAL_KEYS:
                    if cfg.get(ck) is not None:
                        quote_hint = str(cfg.get(ck))
                        break
            # 物镜/相机像元 → μm/px = camera_pixel_size / total_mag
            if um_per_px is None:
                cam = _first_num(cfg, _CAM_KEYS, None)
                obj = _first_num(cfg, _OBJ_KEYS, None)
                total = _first_num(cfg, ("total_mag", "total_magnification", "magnification"), obj)
                if cam and total:
                    um_per_px = cam / total
                    src = "case.json:%s(相机%.4gμm/总倍%.4gx)" % (name, cam, total)
                    quote_hint = "camera=%s, magnification=%s" % (cam, total)

        # sidecar
        if um_per_px is None:
            srow, ssrc = sidecar_lookup(name)
            if srow:
                um_per_px = _first_num(srow, _CAL_KEYS, None)
                for ck in _CAL_KEYS:
                    if srow.get(ck) is not None:
                        quote_hint = str(srow.get(ck))
                        break
                if um_per_px is None:
                    cam = _first_num(srow, _CAM_KEYS, None)
                    obj = _first_num(srow, _OBJ_KEYS, None)
                    total = _first_num(srow, ("total_mag", "magnification"), obj)
                    if cam and total:
                        um_per_px = cam / total
                        quote_hint = "camera=%s, magnification=%s" % (cam, total)
                if um_per_px is not None:
                    src = ssrc

        # TIFF XResolution（DPI）→ 英寸/点 → 微米/点
        if um_per_px is None and probe.get("format") == "tiff" and "xres_numer" in probe:
            denom = probe.get("xres_denom") or 1
            dpi = probe["xres_numer"] / denom if denom else 0
            unit = probe.get("res_unit", 2)  # 2=inch, 3=cm
            if dpi and unit == 2:
                um_per_px = 25400.0 / dpi  # 1 inch = 25400 µm
                src = "tiff:XResolution(%g dpi)" % dpi
                quote_hint = "XResolution=%g dpi" % dpi
            elif dpi and unit == 3:
                um_per_px = 10000.0 / dpi
                src = "tiff:XResolution(%g dots/cm)" % dpi
                quote_hint = "XResolution=%g dots/cm" % dpi

        if um_per_px is None:
            um_per_px = global_um_per_px
            src = global_source if global_um_per_px else None
            quote_hint = global_quote

        # 通道与颜色
        channel = None
        cfg2 = cfg if isinstance(cfg, dict) else {}
        if cfg2.get("channel"):
            channel = cfg2["channel"]
        else:
            channel = _channel_of_name(name, case.get("channel_hints") if isinstance(case, dict) else None)
        color_rgb = None
        if cfg2.get("color"):
            cv = cfg2["color"]
            if isinstance(cv, str) and re.fullmatch(r"#?[0-9A-Fa-f]{6}", cv):
                color_rgb = tuple(int(cv.lstrip("#")[i:i + 2], 16) for i in (0, 2, 4))
            elif isinstance(cv, (list, tuple)) and len(cv) == 3:
                color_rgb = tuple(int(x) for x in cv)
        if color_rgb is None and channel:
            color_rgb = _CHANNEL_COLORS.get(channel.lower())

        rec.update({
            "um_per_px": um_per_px,
            "calibration_source": src,
            "channel": channel,
            "channel_color": hex_color(color_rgb) if color_rgb else None,
            "unit": cfg2.get("unit", case_units) if isinstance(cfg2, dict) else case_units,
            "role": cfg2.get("role") if isinstance(cfg2, dict) else "panel",
        })

        if um_per_px is None or um_per_px <= 0:
            rec["calibration_status"] = "missing"
            warnings.append({"item": name, "reason": "未找到 μm/pixel 标定",
                             "impact": "无法绘制有效比例尺", "mitigation": "在 case.json 或 sidecar 提供 um_per_px"})
        else:
            rec["calibration_status"] = "ok"
        cal["panels"].append(rec)

        # 证据条目（locator + 逐字 quote）
        quote = quote_hint or ("(图像 %s 无标定记录)" % name)
        evidence.append({
            "id": "ev_%03d" % (len(evidence) + 1),
            "claim_kind": "calibration",
            "claim": "%s μm/pixel=%s" % (name, um_per_px if um_per_px else "未报告"),
            "source_ref": os.path.basename(img) if um_per_px is None else (src or "未知"),
            "locator": {"file": name, "source": src or "未报告"},
            "quote": quote,
            "status": "confirmed" if (um_per_px and src) else "not_reported",
            "basis": "text" if src else "missing",
            "maps_to": [rec["id"]],
            "notes": "",
        })

    # 合并分组：同名多通道 → merge 面板
    cal = _assign_merge_groups(cal, case)
    return cal, evidence, warnings


def _assign_merge_groups(cal, case):
    """识别 case 中声明的 merge 组，并把合成面板追加进 panels（同视野通道叠加）。"""
    groups = []
    if not (isinstance(case, dict) and isinstance(case.get("merges"), list)):
        cal["merges"] = groups
        return cal
    panels_by_name = {p["name"]: p for p in cal["panels"]}
    panels_by_channel = {p.get("channel"): p for p in cal["panels"] if p.get("channel")}
    for mi, mg in enumerate(case["merges"]):
        if not isinstance(mg, dict):
            continue
        files = mg.get("channels") or mg.get("files") or []
        if isinstance(files, str):
            files = [files]
        members = []
        for f in files:
            if isinstance(f, dict):
                f = f.get("file") or f.get("channel") or f.get("name")
            p = panels_by_name.get(str(f)) or panels_by_channel.get(str(f))
            if p and p not in members:
                members.append(p)
        if len(members) < 2:
            continue
        ums = {m["um_per_px"] for m in members if m.get("um_per_px")}
        um = members[0]["um_per_px"] if ums else None
        if len(ums) > 1:
            cal.setdefault("merge_warnings", []).append(
                {"item": str(files), "reason": "merge 通道 μm/px 不一致: %s" % sorted(map(str, ums)),
                 "impact": "合成图比例尺可能失真", "mitigation": "仅同标定通道才可 merge"})
        mid = mg.get("id") or ("merge_%03d" % (mi + 1))
        cal["panels"].append({
            "id": mid, "name": mid, "kind": "merge",
            "image": members[0]["image"],
            "merge_files": [m["image"] for m in members],
            "merge_channels": [m.get("channel") or os.path.basename(m["image"]) for m in members],
            "merge_colors": [m.get("channel_color") for m in members],
            "merge_method": mg.get("method", "add"),
            "width_px": members[0]["width_px"],
            "height_px": members[0]["height_px"],
            "um_per_px": um,
            "calibration_source": members[0].get("calibration_source"),
            "channel": "merge", "channel_color": None,
            "unit": members[0].get("unit", cal.get("unit", "um")),
            "calibration_status": "ok" if (um and um > 0) else "missing",
        })
        groups.append({"id": mid, "channels": files,
                       "method": mg.get("method", "add"), "label": mg.get("label")})
    cal["merges"] = groups
    return cal


# --------------------------------------------------------------------------- #
# 比例尺数学（关键科学正确性）
# --------------------------------------------------------------------------- #

def pick_nice(target):
    """取 1/2/5×10^n 中 ≤ target 的最大值。"""
    if target <= 0:
        return 1.0
    exp = 10 ** int(math_floor_log10(target))
    for m in (5, 2, 1):
        if m * exp <= target:
            return float(m * exp)
    return exp


def math_floor_log10(x):
    import math
    return math.floor(math.log10(x))


def compute_scale_bar(um_per_px, img_w, img_h, unit="um"):
    """选「漂亮」比例尺长度（约图宽 12%），返回 (label_val, scale_px, frac, warnings)。"""
    target_px = 0.12 * img_w
    target_val = target_px * um_per_px
    nice = pick_nice(target_val)
    scale_px = nice / um_per_px
    frac = scale_px / img_w if img_w else 0
    warns = []
    if not (0.04 <= frac <= 0.30):
        warns.append("比例尺占图宽 %.0f%%，偏离建议区间 4%%–30%%" % (frac * 100))
    return nice, scale_px, frac, warns


def fmt_num(v):
    if abs(v - round(v)) < 1e-9:
        return str(int(round(v)))
    s = ("%.6g" % v)
    return s


# --------------------------------------------------------------------------- #
# 组图布局与成图规格
# --------------------------------------------------------------------------- #

DEFAULT_COLS = 3
PANEL_DISPLAY_W = 460
PANEL_GAP = 40
PAD = 60
LABEL_SIZE = 34
BAR_LINE = 8
BAR_LABEL_SIZE = 30


def build_figure_spec(cal, case, work, out):
    """由标定表生成组图规格：布局 + 每面板显示比例 + 比例尺显示参数。"""
    panels = cal.get("panels", [])
    if not panels:
        return None
    cfg = case if isinstance(case, dict) else {}
    cols = int(cfg.get("cols") or cfg.get("columns") or DEFAULT_COLS)
    cols = max(1, min(cols, 8))
    rows = (len(panels) + cols - 1) // cols

    display_w = int(cfg.get("panel_width") or PANEL_DISPLAY_W)
    gap = int(cfg.get("gap") or PANEL_GAP)
    pad = int(cfg.get("pad") or PAD)

    cell_w = display_w
    cell_h = display_w  # 初始，按实际比例更新
    placements = []
    bar_warns = []
    for i, p in enumerate(panels):
        r, c = divmod(i, cols)
        factor = display_w / p["width_px"]
        disp_h = p["height_px"] * factor
        x = pad + c * (cell_w + gap)
        y = pad + r * (cell_h + gap)
        entry = {
            "id": p["id"], "label": chr(65 + i) if i < 26 else "P%d" % (i + 1),
            "image": p["image"], "name": p["name"],
            "x": x, "y": y, "w": display_w, "h": disp_h,
            "factor": factor, "source_width_px": p["width_px"],
            "source_height_px": p["height_px"],
            "channel": p.get("channel"), "color": p.get("channel_color"),
            "kind": p.get("kind", "single"),
        }
        if p.get("kind") == "merge":
            entry.update({
                "merge_files": p.get("merge_files", []),
                "merge_channels": p.get("merge_channels", []),
                "merge_colors": p.get("merge_colors", []),
                "merge_method": p.get("merge_method", "add"),
            })
        if p.get("um_per_px") and p["um_per_px"] > 0:
            nice, spx, frac, warns = compute_scale_bar(
                p["um_per_px"], p["width_px"], p["height_px"], p.get("unit", "um"))
            entry.update({
                "scale_label_val": nice, "scale_px": spx, "scale_frac": frac,
                "scale_unit": p.get("unit", "um"),
                "scale_display_len": spx * factor,
                "um_per_px": p["um_per_px"],
                "calibration_source": p.get("calibration_source"),
            })
            for wmsg in warns:
                bar_warns.append({"item": p["name"], "reason": wmsg})
        else:
            entry.update({"scale_label_val": None, "scale_px": None,
                          "scale_display_len": None, "scale_unit": p.get("unit", "um"),
                          "um_per_px": None, "calibration_source": None})
        placements.append(entry)

    # 统一每行 cell 高度，使行间不重叠
    max_h_per_row = {}
    for i, e in enumerate(placements):
        r = i // cols
        max_h_per_row[r] = max(max_h_per_row.get(r, 0), e["h"])
    for i, e in enumerate(placements):
        e["_row_h"] = max_h_per_row[i // cols]
    y_cursor = pad
    row_y = {}
    for r in range(rows):
        row_y[r] = y_cursor
        y_cursor += max_h_per_row.get(r, cell_h) + gap
    for i, e in enumerate(placements):
        e["y"] = row_y[i // cols]

    width = pad * 2 + cols * cell_w + (cols - 1) * gap
    height = y_cursor - gap + pad
    title = cfg.get("title") or cfg.get("figure_title") or "荧光显微组图"
    spec = {
        "case_id": find_case_id(case),
        "title": title,
        "canvas": {"width": width, "height": height,
                   "background": cfg.get("background") or "#000000"},
        "unit": cal.get("unit", "um"),
        "panels": placements,
        "merges": cal.get("merges", []),
        "legend": cfg.get("legend"),
        "bar_warnings": bar_warns,
        "font": cfg.get("font") or "Arial, Helvetica, sans-serif",
    }
    return spec


def prepare_panel_images(spec, work, out):
    """准备嵌进 SVG 的面板图片：单通道直接复制，merge 组合同视野通道成 PNG。写 assets/。"""
    assets_dir = os.path.join(out, "assets")
    os.makedirs(assets_dir, exist_ok=True)
    results, warnings = [], []
    for e in spec["panels"]:
        dest_name = "panel_%s.png" % safe_name(e["id"])
        dest = os.path.join(assets_dir, dest_name)
        merged = False
        if e.get("kind") == "merge" and e.get("merge_files"):
            rasters = []
            for f in e["merge_files"]:
                try:
                    with open(f, "rb") as fh:
                        r = png_decode(fh.read())
                except Exception:
                    r = None
                if r:
                    rasters.append(r)
            if len(rasters) >= 2:
                colors = [hex_to_rgb(c) for c in (e.get("merge_colors") or [])]
                while len(colors) < len(rasters):
                    colors.append((255, 255, 255))
                merged_r = merge_channels(rasters, colors, e.get("merge_method", "add"))
                if merged_r:
                    with open(dest, "wb") as fh:
                        fh.write(encode_png(merged_r))
                    merged = True
        if not merged:
            src = e["image"]
            if os.path.abspath(src) != os.path.abspath(dest):
                shutil.copyfile(src, dest)
            else:
                merged = True  # 已是 assets 内文件
            if e.get("kind") == "merge" and not merged:
                warnings.append({"item": e["id"],
                                 "reason": "merge 通道无法解码（非 8/16 位 PNG 或无解码能力）",
                                 "impact": "该面板退回单通道原图", "mitigation": "提供 8/16 位 PNG"})
        e["embedded"] = "assets/" + dest_name
        results.append({"panel": e["id"], "embedded": e["embedded"],
                        "merged": merged, "kind": e.get("kind", "single")})
    return results, warnings


def render_svg(spec, out_path, work):
    """渲染分层可编辑 SVG。图元带 data-* 溯源属性，比例尺长度可机器复核。"""
    cv = spec["canvas"]
    W, H = cv["width"], cv["height"]
    bg = cv["background"]
    font = spec["font"]
    unit = spec.get("unit", "um")
    parts = []
    parts.append('<?xml version="1.0" encoding="UTF-8"?>')
    parts.append('<svg xmlns="http://www.w3.org/2000/svg" '
                 'xmlns:xlink="http://www.w3.org/1999/xlink" '
                 'width="%d" height="%d" viewBox="0 0 %d %d">' % (W, H, W, H))
    parts.append('  <metadata>荧光显微组图与比例尺 | case=%s | unit=%s</metadata>'
                 % (xml_escape(spec.get("case_id", "")), xml_escape(unit)))
    parts.append('  <rect width="%d" height="%d" fill="%s"/>' % (W, H, xml_escape(bg)))

    parts.append('  <g id="panels" role="micrograph-panels">')
    for e in spec["panels"]:
        parts.append('    <image id="%s" data-evidence-id="%s" x="%.2f" y="%.2f" '
                     'width="%.2f" height="%.2f" preserveAspectRatio="xMidYMid meet" '
                     'xlink:href="%s"/>' % (
                         xml_escape(e["id"]), xml_escape("ev_%s" % e["id"].replace("img_", "")),
                         e["x"], e["y"], e["w"], e["h"], xml_escape(e["embedded"])))
    parts.append('  </g>')

    parts.append('  <g id="scalebars" role="scale-bars">')
    for e in spec["panels"]:
        if not e.get("scale_px"):
            continue
        x0 = e["x"] + e["w"] - 30 - e["scale_display_len"]
        y0 = e["y"] + e["h"] - 40
        lbl = "%s %s" % (fmt_num(e["scale_label_val"]), xml_escape(e["scale_unit"]))
        parts.append('    <g data-source-ref="%s" data-source-width-px="%d" '
                     'data-display-scale="%.6f" data-um-per-px="%.6g" '
                     'data-scale-px="%.4f" data-scale-label-um="%.6g" '
                     'data-evidence-id="%s">' % (
                         xml_escape(e.get("calibration_source") or ""),
                         e["source_width_px"], e["factor"], e["um_per_px"],
                         e["scale_px"], e["scale_label_val"],
                         xml_escape("ev_%s" % e["id"].replace("img_", ""))))
        parts.append('      <line x1="%.2f" y1="%.2f" x2="%.2f" y2="%.2f" '
                     'stroke="#FFFFFF" stroke-width="%d"/>' % (x0, y0, x0 + e["scale_display_len"], y0, BAR_LINE))
        parts.append('      <text x="%.2f" y="%.2f" font-family="%s" font-size="%d" '
                     'fill="#FFFFFF" text-anchor="middle">%s</text>'
                     % (x0 + e["scale_display_len"] / 2.0, y0 - 10, xml_escape(font), BAR_LABEL_SIZE, lbl))
        parts.append('    </g>')
    parts.append('  </g>')

    parts.append('  <g id="labels" role="panel-labels">')
    for e in spec["panels"]:
        parts.append('    <text x="%.2f" y="%.2f" font-family="%s" font-size="%d" '
                     'font-weight="bold" fill="#FFFFFF" data-panel="%s">%s</text>'
                     % (e["x"] + 12, e["y"] + LABEL_SIZE, xml_escape(font), LABEL_SIZE,
                        xml_escape(e["id"]), xml_escape(e["label"])))
    parts.append('  </g>')

    if spec.get("legend"):
        parts.append('  <g id="legend" role="channel-legend">')
        parts.append('    <text x="%.2f" y="%.2f" font-family="%s" font-size="%d" '
                     'fill="#FFFFFF">%s</text>'
                     % (PAD, H - 24, xml_escape(font), 24, xml_escape(spec["legend"])))
        parts.append('  </g>')

    parts.append('</svg>')
    svg = "\n".join(parts) + "\n"
    os.makedirs(os.path.dirname(os.path.abspath(out_path)) or ".", exist_ok=True)
    with open(out_path, "w", encoding="utf-8") as f:
        f.write(svg)
    return svg


def svg_inventory(path):
    try:
        txt = open(path, encoding="utf-8").read()
    except Exception as e:
        return {"error": str(e)}
    return {
        "images": len(re.findall(r"<image\b", txt)),
        "scalebars": len(re.findall(r"data-scale-px=", txt)),
        "labels": len(re.findall(r'<text\b[^>]*data-panel=', txt)),
        "bytes": os.path.getsize(path),
    }


# --------------------------------------------------------------------------- #
# 导出
# --------------------------------------------------------------------------- #

def find_converters():
    found = []
    for name, args in (
        ("rsvg-convert", ["--version"]),
        ("magick", ["-version"]),
        ("convert", ["-version"]),
        ("inkscape", ["--version"]),
    ):
        try:
            r = subprocess.run([name] + args, stdout=subprocess.DEVNULL,
                               stderr=subprocess.DEVNULL, timeout=15)
            if r.returncode == 0:
                found.append(name)
        except Exception:
            continue
    return found


def export_svg(svg_path, out_dir, work):
    records = []
    converters = find_converters()
    base = os.path.splitext(os.path.basename(svg_path))[0]
    svg_abs = os.path.abspath(svg_path)
    png = os.path.join(out_dir, base + ".png")
    pdf = os.path.join(out_dir, base + ".pdf")

    png_ok = False
    if "rsvg-convert" in converters:
        try:
            r = subprocess.run(["rsvg-convert", "-w", "1600", "-h", "1000",
                                "-b", "#000000", "-o", png, svg_abs],
                               stdout=subprocess.DEVNULL, stderr=subprocess.PIPE, timeout=120)
            png_ok = (r.returncode == 0 and os.path.exists(png))
            tool = "rsvg-convert"
        except Exception:
            png_ok, tool = False, "rsvg-convert"
    if not png_ok and ("magick" in converters or "convert" in converters):
        tool = "magick" if "magick" in converters else "convert"
        try:
            r = subprocess.run([tool, "-density", "300", svg_abs, png],
                               stdout=subprocess.DEVNULL, stderr=subprocess.PIPE, timeout=120)
            png_ok = (r.returncode == 0 and os.path.exists(png))
        except Exception:
            png_ok = False
    if not png_ok and "inkscape" in converters:
        tool = "inkscape"
        try:
            r = subprocess.run(["inkscape", svg_abs, "--export-type=png",
                                "--export-filename", png, "--export-dpi", "300"],
                               stdout=subprocess.DEVNULL, stderr=subprocess.PIPE, timeout=120)
            png_ok = (r.returncode == 0 and os.path.exists(png))
        except Exception:
            png_ok = False

    if png_ok:
        probe = img_probe(png) or {}
        records.append({"path": base + ".png", "format": "png", "tool": tool,
                        "width_px": probe.get("width"), "height_px": probe.get("height"),
                        "dpi": 300, "color_space": "RGB", "font_check": "rasterized",
                        "status": "ok"})
    else:
        records.append({"path": base + ".png", "format": "png", "tool": None,
                        "status": "failed", "reason": "无可用 SVG 渲染器",
                        "available": converters})

    pdf_ok = False
    if "rsvg-convert" in converters:
        try:
            r = subprocess.run(["rsvg-convert", "-f", "pdf", "-o", pdf, svg_abs],
                               stdout=subprocess.DEVNULL, stderr=subprocess.PIPE, timeout=120)
            pdf_ok = (r.returncode == 0 and os.path.exists(pdf) and
                      open(pdf, "rb").read(5) == b"%PDF-")
            tool_pdf = "rsvg-convert"
        except Exception:
            pdf_ok, tool_pdf = False, "rsvg-convert"
    if not pdf_ok and ("magick" in converters or "convert" in converters):
        tool_pdf = "magick" if "magick" in converters else "convert"
        try:
            r = subprocess.run([tool_pdf, svg_abs, pdf],
                               stdout=subprocess.DEVNULL, stderr=subprocess.PIPE, timeout=120)
            pdf_ok = (r.returncode == 0 and os.path.exists(pdf))
        except Exception:
            pdf_ok = False
    if pdf_ok:
        records.append({"path": base + ".pdf", "format": "pdf", "tool": tool_pdf,
                        "status": "ok"})
    else:
        records.append({"path": base + ".pdf", "format": "pdf", "tool": None,
                        "status": "failed", "reason": "无可用 PDF 渲染器",
                        "available": converters})
    return records


# --------------------------------------------------------------------------- #
# 校验
# --------------------------------------------------------------------------- #

def validate_calibration(cal):
    issues, warnings = [], []
    for p in cal.get("panels", []):
        if p.get("calibration_status") == "missing":
            issues.append("面板 %s 缺 μm/pixel 标定" % p["name"])
        elif p.get("um_per_px", 0) <= 0:
            issues.append("面板 %s μm/pixel 非正: %s" % (p["name"], p.get("um_per_px")))
        elif p.get("width_px", 0) > 0:
            if p["um_per_px"] * p["width_px"] < 0.5:
                warnings.append("面板 %s 视野宽仅 %.3g µm，请确认标定" % (
                    p["name"], p["um_per_px"] * p["width_px"]))
    return issues, warnings


def validate_svg_scalebars(svg_path):
    """比例尺诚信检查：重算 SVG 中每条比例尺的物理长度并与标注对比。"""
    issues = []
    try:
        txt = open(svg_path, encoding="utf-8").read()
    except Exception as e:
        return ["无法读取 SVG: %s" % e]
    bar_tags = re.findall(r'<g\b[^>]*data-scale-px="[^"]*"[^>]*>', txt)
    if not bar_tags:
        issues.append("SVG 中未发现比例尺图元")
    for tag in bar_tags:
        def _attr(name):
            m = re.search(name + r'="([\d.eE+-]+)"', tag)
            return float(m.group(1)) if m else None
        um = _attr("data-um-per-px")
        spx = _attr("data-scale-px")
        lbl = _attr("data-scale-label-um")
        factor = _attr("data-display-scale")
        if None in (um, spx, lbl, factor):
            issues.append("比例尺图元缺溯源属性: %s" % tag[:80])
            continue
        computed = spx * um
        if abs(computed - lbl) > max(1e-6, abs(lbl) * 1e-3):
            issues.append("比例尺标注 %.6g um 与像素长度×标定(%.6g)不一致"
                          % (lbl, computed))
        if spx * factor <= 0:
            issues.append("比例尺显示长度为非正")
    return issues


def validate_result(result_path, output_dir):
    """校验 result.json 契约完整性与产物可打开性。返回 (errors, warnings)。"""
    errors, warnings = [], []
    obj, err = load_json(result_path)
    if obj is None:
        return ["result.json 不可解析: %s" % err], []
    if not isinstance(obj, dict):
        return ["result.json 顶层不是对象"], []
    for k in ("case_id", "status", "sources", "uncertainty", "change_log"):
        if k not in obj:
            errors.append("result.json 缺字段 %s" % k)
    if obj.get("case_id") in (None, ""):
        errors.append("case_id 缺失")
    if obj.get("status") not in ("complete", "partial", "failed"):
        errors.append("status 取值非法: %r" % obj.get("status"))
    # 产物存在性（failed/skipped 的导出件为如实降级，不算缺失）
    for group in ("primary_outputs", "editable_source_files", "export_files"):
        for item in obj.get(group, []) or []:
            if not isinstance(item, dict) or not item.get("path"):
                continue
            if group == "export_files" and item.get("status") in ("failed", "skipped"):
                continue
            p = os.path.join(output_dir, item["path"])
            if not os.path.exists(p):
                errors.append("%s 指向缺失文件: %s" % (group, item["path"]))
    for item in obj.get("editable_source_files", []) or []:
        if isinstance(item, dict) and item.get("path", "").endswith(".svg"):
            p = os.path.join(output_dir, item["path"])
            if os.path.exists(p):
                txt = open(p, encoding="utf-8", errors="replace").read()
                if "<svg" not in txt and "<SVG" not in txt:
                    errors.append("SVG 源文件非法: %s" % item["path"])
    # 证据溯源完整性
    for ev in obj.get("evidence_map", []) or []:
        if not isinstance(ev, dict):
            continue
        if not ev.get("locator") or not ev.get("quote"):
            errors.append("evidence_map 条目 %s 缺 locator/quote" % ev.get("id", "?"))
    return errors, warnings


# --------------------------------------------------------------------------- #
# 结果骨架与合并
# --------------------------------------------------------------------------- #

def make_skeleton(case, contract, phase="scaffold"):
    case_id = find_case_id(case) if isinstance(case, dict) else "unknown"
    res = {
        "case_id": case_id,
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
        "change_log": [{"time": now_iso(), "action": phase,
                        "detail": "骨架落盘，后续增量改进"}],
        "runtime": {"started_at": now_iso(), "phase": phase,
                    "contract_fields": contract.get("required", [])},
    }
    return res


def merge_result(result_path, calibration, spec, work, evidence, warnings):
    obj, _ = load_json(result_path)
    if not isinstance(obj, dict):
        obj = {}
    out_dir = os.path.dirname(os.path.abspath(result_path))

    # 主产物与可编辑源文件
    svg_name = "figure.svg"
    svg_path = os.path.join(out_dir, svg_name)
    obj["primary_outputs"] = [{"path": svg_name, "kind": "svg"}]
    obj["editable_source_files"] = [{
        "path": svg_name, "kind": "svg", "layers": True,
        "editable_text": True, "note": "分层组图；比例尺为矢量，长度可复核",
    }] if os.path.exists(svg_path) else []

    # 导出记录回填
    rec_path = os.path.join(work, "export_records.json")
    if os.path.exists(rec_path):
        recs, _ = load_json(rec_path)
        obj["export_files"] = (recs or {}).get("records", []) or []
    else:
        obj.setdefault("export_files", [])

    # 状态判定：所有面板已标定且 SVG 已产出 → complete；否则 partial
    if not isinstance(spec, dict) or not spec.get("panels"):
        obj["status"] = "failed"
    elif os.path.exists(svg_path) and all(
            e.get("scale_px") for e in spec.get("panels", [])):
        obj["status"] = "complete"
    else:
        obj["status"] = "partial"
    # 标定与图元 provenance
    prov, evmap = [], evidence or []
    if isinstance(calibration, dict):
        for p in calibration.get("panels", []):
            prov.append({
                "element": p["id"], "kind": "micrograph_panel",
                "evidence_id": "ev_%s" % p["id"].replace("img_", ""),
                "source_ref": p["name"], "mapping": "panel image=%s" % p["name"],
                "um_per_px": p.get("um_per_px"),
                "calibration_source": p.get("calibration_source"),
                "version": "v1", "confirmed": p.get("calibration_status") == "ok",
            })
    if isinstance(spec, dict):
        for e in spec.get("panels", []):
            prov.append({
                "element": "scalebar_" + e["id"], "kind": "scale_bar",
                "source_ref": e.get("calibration_source", ""),
                "mapping": "label=%s %s, px=%.4f" % (
                    fmt_num(e.get("scale_label_val") or 0), e.get("scale_unit", ""),
                    e.get("scale_px") or 0),
                "um_per_px": e.get("um_per_px"),
                "version": "v1",
                "confirmed": bool(e.get("scale_px")),
            })
    obj["provenance"] = prov
    obj["evidence_map"] = evmap

    # sources
    seen = set()
    srcs = []
    for p in (calibration or {}).get("panels", []):
        if p["image"] not in seen:
            seen.add(p["image"])
            srcs.append({"ref": p["name"], "path": p["image"],
                         "used_for": "显微面板/比例尺标定",
                         "um_per_px": p.get("um_per_px")})
    obj["sources"] = srcs
    if warnings:
        obj.setdefault("uncertainty", [])
        for w in warnings:
            if isinstance(w, dict):
                obj["uncertainty"].append({"item": w.get("item", ""),
                                           "reason": w.get("reason", ""),
                                           "impact": w.get("impact", ""),
                                           "mitigation": w.get("mitigation", "")})
    obj["change_log"].append({"time": now_iso(), "action": "merge",
                              "detail": "合并标定/证据/溯源，provenance=%d evidence=%d"
                                        % (len(prov), len(evmap))})
    save_json(result_path, obj)
    return obj
