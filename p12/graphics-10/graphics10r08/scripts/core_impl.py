#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""core_impl.py — 科研绘图「规范导出与文件检查」Skill 的实现层。

只依赖 Python 标准库。核心能力：
  1) 发现 /input 下的 case.json、task.md 与图件/脚本材料（不假设固定文件名）
  2) 解析 output_contract 与导出规范（DPI/色彩空间/格式/字体/尺寸）
  3) 用纯标准库做二进制级文件解析：PNG / JPEG / PDF / SVG / TIFF / BMP / GIF / EPS
  4) 逐项比对规范，产出 file_checks 合规报告
  5) 检测外部渲染器，best-effort 导出/转换，并对产物复检
  6) 组装 result.json（回填 output_contract 全部字段 + 核心字段）

本模块是「文件检查」这一侧重点的落点：检查不依赖任何第三方库，逐字节读取
图件头与元数据，把「期刊要求」变成可机器判定的 pass/fail 项。
"""
import json
import os
import re
import shutil
import struct
import subprocess
import sys
import time
import zlib
import xml.etree.ElementTree as ET

FIGURE_EXT = {".png", ".jpg", ".jpeg", ".pdf", ".svg", ".tif", ".tiff",
              ".bmp", ".gif", ".eps", ".ps"}
SCRIPT_EXT = {".py", ".r", ".m", ".sh"}
DATA_EXT = {".json", ".csv", ".tsv", ".md", ".txt", ".yaml", ".yml"}

DEFAULT_SPEC = {
    "formats": ["pdf", "png"],   # 默认交付：矢量 PDF + 预览 PNG
    "dpi_min": 300,
    "lineart_dpi_min": 600,
    "color_space": None,         # None=不强制；"rgb"/"cmyk" 为强制
    "fonts_embedded": True,
    "no_type3": True,
    "no_base64_svg": True,
    "min_line_pt": None,
    "target_size": None,         # {"unit": "in|mm|pt", "w":.., "h":..}
}

# 与外部工具无关的固定工具名集合（仅用于报告，不参与判定）
TOOL_NAMES = ["rsvg-convert", "inkscape", "convert", "magick",
              "pdftoppm", "pdftocairo", "gs"]


def now_iso():
    return time.strftime("%Y-%m-%dT%H:%M:%S%z", time.localtime())


# ---------------------------------------------------------------- 基础 IO
def load_json(path):
    """容错读取 JSON：BOM、常见编码、坏 JSON 均降级为 (None, error)。"""
    if not path or not os.path.exists(path):
        return None, "文件不存在: %s" % (path or "<空>")
    try:
        with open(path, "rb") as f:
            raw = f.read()
    except OSError as e:
        return None, "读取失败: %s" % e
    for enc in ("utf-8-sig", "utf-8", "gbk", "latin-1"):
        try:
            text = raw.decode(enc)
            return json.loads(text), None
        except (UnicodeDecodeError, json.JSONDecodeError):
            continue
    return None, "无法解析 JSON（编码/格式错误）"


def read_text(path):
    if not path or not os.path.exists(path):
        return None, "文件不存在: %s" % (path or "<空>")
    try:
        with open(path, "rb") as f:
            raw = f.read()
    except OSError as e:
        return None, "读取失败: %s" % e
    for enc in ("utf-8-sig", "utf-8", "gbk", "latin-1"):
        try:
            return raw.decode(enc), None
        except UnicodeDecodeError:
            continue
    return raw.decode("latin-1", errors="replace"), "使用了 latin-1 降级解码"


def save_json(path, obj):
    os.makedirs(os.path.dirname(os.path.abspath(path)), exist_ok=True)
    with open(path, "w", encoding="utf-8") as f:
        json.dump(obj, f, ensure_ascii=False, indent=2)


def read_binary(path):
    try:
        with open(path, "rb") as f:
            return f.read(), None
    except OSError as e:
        return None, str(e)


# ---------------------------------------------------------------- 输入发现
def discover_inputs(input_dir):
    """扫描输入目录：case.json、task.md、图件/脚本/数据材料。"""
    case_path = os.path.join(input_dir, "case.json")
    task_path = os.path.join(input_dir, "task.md")
    materials, warnings = [], []
    if not os.path.isdir(input_dir):
        return None, None, [], ["输入目录不存在: %s" % input_dir]
    if not os.path.exists(case_path):
        case_path = None
        warnings.append("未找到 case.json")
    if not os.path.exists(task_path):
        task_path = None
        warnings.append("未找到 task.md")
    for root, dirs, files in os.walk(input_dir):
        dirs[:] = [d for d in dirs if d != "__pycache__"]
        for fn in files:
            if fn in ("case.json", "task.md"):
                continue
            p = os.path.join(root, fn)
            ext = os.path.splitext(fn)[1].lower()
            if ext not in (FIGURE_EXT | SCRIPT_EXT | DATA_EXT):
                continue
            try:
                if os.path.getsize(p) > 2 * 1024 * 1024:
                    warnings.append("跳过超大文件(>2MB): %s" % fn)
                    continue
                materials.append(p)
            except OSError as e:
                warnings.append("无法读取 %s: %s" % (fn, e))
    return case_path, task_path, materials, warnings


def parse_output_contract(case_obj):
    """把 output_contract 归一化为有序字段名列表；兼容 list / dict / JSON Schema。"""
    if not isinstance(case_obj, dict):
        return [], {}
    oc = (case_obj.get("output_contract") or case_obj.get("outputContract")
          or case_obj.get("output_schema"))
    fields, raw = [], {}
    if isinstance(oc, dict):
        raw = oc
        for key in ("required", "fields", "keys", "outputs"):
            v = oc.get(key)
            if isinstance(v, list):
                fields.extend(str(x) for x in v)
        props = oc.get("properties") or oc.get("schema")
        if isinstance(props, dict):
            fields.extend(props.keys())
    elif isinstance(oc, list):
        fields.extend(str(x) for x in oc)
    seen, out = set(), []
    for f in fields:
        if f not in seen:
            seen.add(f)
            out.append(f)
    return out, raw


def _apply_spec(spec, d):
    for k, v in (d or {}).items():
        if not isinstance(v, (str, int, float, bool, list, dict)):
            continue
        kl = str(k).lower()
        if kl in ("format", "formats"):
            if isinstance(v, str):
                spec["formats"] = [v]
            elif isinstance(v, list):
                spec["formats"] = [str(x) for x in v]
        elif kl in ("dpi", "dpi_min", "min_dpi", "resolution"):
            try:
                spec["dpi_min"] = int(v)
            except (TypeError, ValueError):
                pass
        elif kl in ("colorspace", "color_space", "color_mode"):
            if isinstance(v, str):
                spec["color_space"] = v.lower()
        elif kl in ("fonts_embedded", "embed_fonts"):
            spec["fonts_embedded"] = bool(v)
        elif kl == "size" and isinstance(v, dict):
            spec["target_size"] = v
        elif kl in ("min_line_pt", "line_width_pt", "hairline"):
            try:
                spec["min_line_pt"] = float(v)
            except (TypeError, ValueError):
                pass


def parse_spec(case_obj, task_text):
    spec = dict(DEFAULT_SPEC)
    spec["formats"] = list(DEFAULT_SPEC["formats"])
    if isinstance(case_obj, dict):
        for key in ("export_spec", "spec", "requirements", "export", "targets"):
            v = case_obj.get(key)
            if isinstance(v, dict):
                _apply_spec(spec, v)
    text = (task_text or "") + "\n"
    if isinstance(case_obj, dict):
        text += json.dumps(case_obj, ensure_ascii=False)
    # 从文本抓格式关键词
    for fmt in ("tiff", "png", "pdf", "svg", "eps", "jpeg"):
        if re.search(r"(?<![a-z])%s(?![a-z])" % re.escape(fmt), text, re.I):
            if fmt not in spec["formats"]:
                spec["formats"].append(fmt)
    # 抓 DPI
    m = re.search(r"(\d{2,4})\s*(?:dpi|DPI|dots? per inch|像素/英寸)", text)
    if m:
        try:
            spec["dpi_min"] = int(m.group(1))
        except ValueError:
            pass
    m = re.search(r"(?:≥|>=\s*|不低于|至少)\s*(\d{2,4})\s*(?:dpi|DPI)", text)
    if m:
        try:
            spec["dpi_min"] = int(m.group(1))
        except ValueError:
            pass
    # 色彩空间
    if re.search(r"CMYK|cmyk|印刷", text):
        if spec["color_space"] is None:
            spec["color_space"] = "cmyk"
    elif re.search(r"RGB|rgb|sRGB|数字阅读|在线", text):
        if spec["color_space"] is None:
            spec["color_space"] = "rgb"
    return spec


# ---------------------------------------------------------------- 二进制解析
def inspect_file(path):
    """按扩展名分发到各解析器；返回统一结构。"""
    data, err = read_binary(path)
    ext = os.path.splitext(path)[1].lower()
    if data is None:
        return {"format": ext.lstrip("."), "path": path, "ok": False,
                "errors": [err], "warnings": []}
    if ext == ".png":
        info = inspect_png(data)
    elif ext in (".jpg", ".jpeg"):
        info = inspect_jpeg(data)
    elif ext == ".pdf":
        info = inspect_pdf(data)
    elif ext == ".svg":
        info = inspect_svg(data)
    elif ext in (".tif", ".tiff"):
        info = inspect_tiff(data)
    elif ext == ".bmp":
        info = inspect_bmp(data)
    elif ext == ".gif":
        info = inspect_gif(data)
    elif ext in (".eps", ".ps"):
        info = inspect_eps(data)
    else:
        info = {"format": ext.lstrip("."), "ok": True,
                "errors": [], "warnings": ["不支持的文件类型，仅记录"]}
    info["path"] = path
    return info


PNG_SIG = b"\x89PNG\r\n\x1a\n"
_PNG_CT = {0: "grayscale", 2: "RGB", 3: "palette",
           4: "gray+alpha", 6: "RGBA"}


def inspect_png(data):
    info = {"format": "png", "ok": True, "errors": [], "warnings": []}
    if not data.startswith(PNG_SIG):
        info["ok"] = False
        info["errors"].append("PNG 签名错误（非 PNG 或已损坏）")
        return info
    pos, idat_parts = 8, []
    while pos + 8 <= len(data):
        ln = struct.unpack(">I", data[pos:pos + 4])[0]
        typ = data[pos + 4:pos + 8].decode("ascii", "replace")
        body = data[pos + 8:pos + 8 + ln]
        if pos + 12 + ln <= len(data):
            crc_stored = struct.unpack(">I", data[pos + 8 + ln:pos + 12 + ln])[0]
            crc_calc = zlib.crc32(data[pos + 4:pos + 8 + ln]) & 0xffffffff
            if crc_stored != crc_calc:
                info["warnings"].append("chunk %s 的 CRC 校验失败（数据可能损坏）" % typ)
        if typ == "IHDR" and ln >= 13:
            w, h, bd, ct = struct.unpack(">IIBB", body[:10])
            info["width"], info["height"], info["bit_depth"] = w, h, bd
            info["color_type"] = _PNG_CT.get(ct, "type%d" % ct)
        elif typ == "pHYs" and ln >= 9:
            px, py, unit = struct.unpack(">IIB", body[:9])
            if unit == 1:
                info["dpi_x"] = round(px * 0.0254, 1)
                info["dpi_y"] = round(py * 0.0254, 1)
        elif typ == "IDAT":
            idat_parts.append(body)
        elif typ == "IEND":
            break
        pos += 12 + ln
    if idat_parts:
        try:
            zlib.decompress(b"".join(idat_parts))
            info["idat_ok"] = True
        except Exception as e:
            info["ok"] = False
            info["errors"].append("IDAT 像素流解压失败: %s" % e)
    if "width" not in info:
        info["ok"] = False
        info["errors"].append("缺少 IHDR 头")
    return info


def inspect_jpeg(data):
    info = {"format": "jpeg", "ok": True, "errors": [], "warnings": []}
    if not data.startswith(b"\xff\xd8"):
        info["ok"] = False
        info["errors"].append("缺少 JPEG SOI 标记")
        return info
    pos = 2
    while pos + 4 <= len(data):
        if data[pos] != 0xff:
            pos += 1
            continue
        marker = data[pos + 1]
        if marker == 0xd8:
            pos += 2
            continue
        if marker == 0xda or marker == 0xd9:  # SOS / EOI
            break
        ln = struct.unpack(">H", data[pos + 2:pos + 4])[0]
        if marker in (0xc0, 0xc1, 0xc2, 0xc3) and pos + 9 <= len(data):
            h, w = struct.unpack(">HH", data[pos + 5:pos + 9])
            info["height"], info["width"], info["precision"] = h, w, data[pos + 4]
        elif marker == 0xe0 and pos + 14 <= len(data) and data[pos + 4:pos + 9] == b"JFIF\x00":
            units = data[pos + 9]
            xd = struct.unpack(">H", data[pos + 10:pos + 12])[0]
            yd = struct.unpack(">H", data[pos + 12:pos + 14])[0]
            if units == 1:
                info["dpi_x"], info["dpi_y"] = xd, yd
            elif units == 2:
                info["dpi_x"] = round(xd * 2.54, 1)
                info["dpi_y"] = round(yd * 2.54, 1)
        pos += 2 + ln
    if "width" not in info:
        info["ok"] = False
        info["errors"].append("未找到 SOF 尺寸段（JPEG 头不完整）")
    return info


def inspect_pdf(data):
    info = {"format": "pdf", "ok": True, "errors": [], "warnings": []}
    text = data.decode("latin-1", errors="replace")
    m = re.match(r"%PDF-(\d\.\d)", text)
    info["version"] = m.group(1) if m else None
    if not m:
        info["ok"] = False
        info["errors"].append("缺少 %PDF- 文件头")
    if "%%EOF" not in text:
        info["warnings"].append("缺少 %%EOF 结尾标记（文件可能被截断）")
    pages = re.findall(r"/Type\s*/\s*Page[^s]", text)
    info["pages"] = len(pages) if pages else None
    mb = re.findall(r"/MediaBox\s*\[([^\]]+)\]", text)
    if mb:
        nums = [float(x) for x in re.findall(r"[-+]?\d*\.?\d+", mb[0])]
        if len(nums) >= 4:
            info["mediabox"] = nums[:4]
    info["fonts"] = {
        "basefonts": sorted(set(re.findall(r"/BaseFont\s*/([^\s/>\[\]]+)", text))),
        "embedded_markers": len(re.findall(r"/FontFile(?:2|3)?\b", text)),
        "type3": len(re.findall(r"/Subtype\s*/\s*Type3\b", text)),
    }
    cs = []
    if re.search(r"/DeviceRGB|/CalRGB", text):
        cs.append("RGB")
    if re.search(r"/DeviceCMYK|/ICCBased", text):
        cs.append("CMYK")
    if re.search(r"/DeviceGray|/CalGray", text):
        cs.append("Gray")
    info["color_space"] = cs
    if "FlateDecode" in text:
        info["warnings"].append("含压缩对象流，字体/色彩信息可能不完整（抽样检查）")
    return info


def inspect_svg(data):
    info = {"format": "svg", "ok": True, "errors": [], "warnings": []}
    try:
        root = ET.fromstring(data)
    except Exception as e:
        info["ok"] = False
        info["errors"].append("SVG XML 解析失败: %s" % e)
        return info
    info["root"] = root.tag.split("}")[-1]
    info["width"] = root.get("width")
    info["height"] = root.get("height")
    info["viewBox"] = root.get("viewBox")
    info["text_elements"] = len(list(root.iter("{http://www.w3.org/2000/svg}text")))
    txt = data.decode("utf-8", "replace") if isinstance(data, bytes) else str(data)
    info["base64_images"] = len(re.findall(r"data:image/", txt))
    return info


def inspect_tiff(data):
    info = {"format": "tiff", "ok": True, "errors": [], "warnings": []}
    if len(data) < 8:
        info["ok"] = False
        info["errors"].append("文件过短，非 TIFF")
        return info
    if data[:2] == b"II":
        endian = "<"
        info["byte_order"] = "little"
    elif data[:2] == b"MM":
        endian = ">"
        info["byte_order"] = "big"
    else:
        info["ok"] = False
        info["errors"].append("无效字节序（非 TIFF）")
        return info
    if struct.unpack(endian + "H", data[2:4])[0] != 42:
        info["ok"] = False
        info["errors"].append("缺少 TIFF magic 42")
        return info
    ifd_off = struct.unpack(endian + "I", data[4:8])[0]
    _parse_ifd(data, ifd_off, endian, info)
    return info


_TIFF_TYPE_SIZE = {1: 1, 2: 1, 3: 2, 4: 4, 5: 8, 6: 1, 7: 1,
                   8: 2, 9: 4, 10: 8, 11: 4, 12: 8}


def _parse_ifd(data, off, endian, info):
    if off + 2 > len(data):
        info["errors"].append("IFD 偏移越界")
        return
    n = struct.unpack(endian + "H", data[off:off + 2])[0]
    tags = {}
    for i in range(n):
        e = off + 2 + 12 * i
        if e + 12 > len(data):
            break
        tag, typ, cnt = struct.unpack(endian + "HHI", data[e:e + 8])
        size = _TIFF_TYPE_SIZE.get(typ, 1)
        total = size * cnt
        if total <= 4:
            raw = data[e + 8:e + 12]
        else:
            voff = struct.unpack(endian + "I", data[e + 8:e + 12])[0]
            if voff + total > len(data):
                continue
            raw = data[voff:voff + total]
        tags[tag] = _read_tiff_value(raw, typ, cnt, endian)
    _map_tiff_tags(tags, info)


def _read_tiff_value(raw, typ, cnt, endian):
    if typ == 3:  # SHORT
        fmt = endian + "H" * cnt
        vals = list(struct.unpack(fmt, raw[:2 * cnt]))
        return vals[0] if cnt == 1 else vals
    if typ == 4 or typ == 9:  # LONG
        fmt = endian + "I" * cnt
        vals = list(struct.unpack(fmt, raw[:4 * cnt]))
        return vals[0] if cnt == 1 else vals
    if typ == 5 or typ == 10:  # RATIONAL
        num = struct.unpack(endian + "I", raw[0:4])[0]
        den = struct.unpack(endian + "I", raw[4:8])[0]
        return num / den if den else 0.0
    if typ == 1:
        return raw[0] if cnt == 1 else list(raw[:cnt])
    return raw[:cnt * 2].decode("latin-1", "replace").strip("\x00") if typ == 2 else None


_PHOTOMETRIC = {0: "WhiteIsZero", 1: "BlackIsZero", 2: "RGB", 3: "palette",
                4: "transparency-mask", 5: "CMYK", 6: "YCbCr", 8: "CIELab"}
_RES_UNIT = {1: "none", 2: "inch", 3: "cm"}


def _map_tiff_tags(tags, info):
    if 256 in tags:
        info["width"] = int(tags[256])
    if 257 in tags:
        info["height"] = int(tags[257])
    if 258 in tags:
        info["bit_depth"] = tags[258]
    if 259 in tags:
        info["compression"] = int(tags[259])
    if 262 in tags:
        info["color_type"] = _PHOTOMETRIC.get(int(tags[262]), int(tags[262]))
    if 282 in tags or 283 in tags:
        unit = tags.get(296, 2)
        dpi_x = float(tags.get(282, tags.get(283, 0)))
        dpi_y = float(tags.get(283, tags.get(282, 0)))
        if _RES_UNIT.get(unit) == "cm":
            dpi_x = round(dpi_x * 2.54, 1)
            dpi_y = round(dpi_y * 2.54, 1)
        info["dpi_x"], info["dpi_y"] = dpi_x, dpi_y
        info["resolution_unit"] = _RES_UNIT.get(unit, unit)


def inspect_bmp(data):
    info = {"format": "bmp", "ok": True, "errors": [], "warnings": []}
    if not data.startswith(b"BM"):
        info["ok"] = False
        info["errors"].append("缺少 BM 签名")
        return info
    if len(data) < 30:
        info["ok"] = False
        info["errors"].append("BMP 头部过短")
        return info
    info["width"] = struct.unpack("<I", data[18:22])[0]
    info["height"] = abs(struct.unpack("<i", data[22:26])[0])
    info["bit_depth"] = struct.unpack("<H", data[28:30])[0]
    return info


def inspect_gif(data):
    info = {"format": "gif", "ok": True, "errors": [], "warnings": []}
    if data[:6] not in (b"GIF87a", b"GIF89a"):
        info["ok"] = False
        info["errors"].append("缺少 GIF 签名")
        return info
    info["width"] = struct.unpack("<H", data[6:8])[0]
    info["height"] = struct.unpack("<H", data[8:10])[0]
    return info


def inspect_eps(data):
    info = {"format": "eps", "ok": True, "errors": [], "warnings": []}
    txt = data.decode("latin-1", "replace")
    if not txt.startswith("%!PS"):
        info["ok"] = False
        info["errors"].append("缺少 %!PS 头")
        return info
    bb = re.findall(r"%%BoundingBox:\s*([\d\s.\-]+)", txt)
    info["bounding_box"] = bb[0].split() if bb else None
    info["basefonts"] = sorted(set(re.findall(r"/([A-Za-z0-9+#,\-]+)\s+[^\n]*FontType", txt)))
    return info


# ---------------------------------------------------------------- 规范比对
def check_against_spec(rel, info, spec):
    """把一条 inspect 结果与规范比对，产出 pass/fail 项。"""
    fmt = (info.get("format") or "").lower()
    is_raster = fmt in ("png", "jpeg", "tiff", "bmp", "gif")
    is_pdf = fmt == "pdf"
    is_svg = fmt == "svg"
    items = []

    def add(check, requirement, actual, passed, level, detail=""):
        items.append({"file": rel, "check": check, "requirement": requirement,
                      "actual": actual, "pass": passed, "level": level,
                      "detail": detail})

    if is_raster:
        dpi = info.get("dpi_x") or info.get("dpi_y")
        thr = spec.get("dpi_min", 300)
        if dpi:
            passed = float(dpi) >= float(thr) - 0.5
            add("dpi", ">=%d dpi" % thr, "%.0f dpi" % float(dpi), passed,
                "error" if not passed else "info",
                "内嵌分辨率 x=%s y=%s" % (info.get("dpi_x"), info.get("dpi_y")))
        else:
            add("dpi", ">=%d dpi" % thr, "未知（无分辨率元数据）", False, "warn",
                "%sx%s px 但未内嵌 DPI/物理尺寸，无法判定有效分辨率"
                % (info.get("width"), info.get("height")))
        if spec.get("color_space") and fmt == "tiff":
            want = spec["color_space"].lower()
            actual_cs = str(info.get("color_type", ""))
            if want == "cmyk":
                passed = "CMYK" in actual_cs
                add("color_space", "CMYK", actual_cs or "未知", passed,
                    "error" if not passed else "info", "")
            elif want == "rgb":
                passed = actual_cs in ("RGB", "YCbCr")
                add("color_space", "RGB", actual_cs or "未知", passed,
                    "warn" if not passed else "info", "")

    if is_pdf:
        fonts = info.get("fonts", {})
        base = len(fonts.get("basefonts", []))
        emb = fonts.get("embedded_markers", 0)
        if spec.get("fonts_embedded"):
            if base > 0 and emb == 0:
                add("font_embedding", "全部字体需嵌入",
                    "未检测到 FontFile 嵌入标记（%d 个基础字体）" % base,
                    False, "error", "字体列表: %s" % ", ".join(fonts["basefonts"][:6]))
            elif base > 0:
                add("font_embedding", "全部字体需嵌入",
                    "检测到 %d 个嵌入标记 / %d 个基础字体" % (emb, base),
                    True, "info", "")
        if spec.get("no_type3") and fonts.get("type3", 0) > 0:
            add("font_type3", "不得使用 Type3 字体", "检测到 %d 处 Type3" % fonts["type3"],
                False, "error", "")
        if spec.get("color_space"):
            want = spec["color_space"].lower()
            cs = info.get("color_space", [])
            cs_str = "/".join(cs) if cs else "未识别"
            if want == "cmyk":
                add("color_space", "CMYK", cs_str, "CMYK" in cs,
                    "error" if "CMYK" not in cs else "info", "")
            elif want == "rgb":
                ok = ("RGB" in cs) and ("CMYK" not in cs)
                add("color_space", "RGB", cs_str, ok,
                    "warn" if not ok else "info", "")

    if is_svg and spec.get("no_base64_svg"):
        n = info.get("base64_images", 0)
        add("svg_no_base64", "SVG 不得内嵌 base64 位图", "%d 个 base64 位图" % n,
            n == 0, "error" if n > 0 else "info", "")

    return items


# ---------------------------------------------------------------- 渲染/导出
def find_tools():
    return {n: shutil.which(n) for n in TOOL_NAMES}


def _rec(source, target, fmt, tool, cmd, ok, note, status=None):
    return {"source": os.path.basename(source), "target": os.path.basename(target),
            "target_path": target, "format": fmt, "tool": tool, "ok": ok,
            "status": status or ("ok" if ok else "failed"),
            "note": note, "cmd": cmd}


def export_one(src, target_fmt, out_dir, spec, tools):
    base = os.path.splitext(os.path.basename(src))[0]
    src_ext = os.path.splitext(src)[1].lower().lstrip(".")
    if src_ext == "jpg":
        src_ext = "jpeg"
    if src_ext == "tif":
        src_ext = "tiff"
    tf = target_fmt.lower()
    if tf == "tif":
        tf = "tiff"
    if tf == "jpg":
        tf = "jpeg"
    out_path = os.path.join(out_dir, "%s.%s" % (base, tf if tf != "jpeg" else "jpg"))
    if src_ext == tf:
        try:
            shutil.copy2(src, out_path)
            return _rec(src, out_path, tf, "copy", ["copy"], True, "同格式透传")
        except OSError as e:
            return _rec(src, out_path, tf, None, [], False, str(e))
    route = (src_ext, tf)
    dpi = int(spec.get("dpi_min") or 300)
    tool, cmd = None, None
    if route == ("svg", "png"):
        if tools.get("rsvg-convert"):
            tool, cmd = "rsvg-convert", [tools["rsvg-convert"], "--dpi-x", str(dpi),
                                         "--dpi-y", str(dpi), "-o", out_path, src]
        elif tools.get("inkscape"):
            tool, cmd = "inkscape", [tools["inkscape"], src, "--export-type=png",
                                     "--export-filename", out_path, "--export-dpi", str(dpi)]
        elif tools.get("convert"):
            tool, cmd = "convert", [tools["convert"], "-density", str(dpi), src, out_path]
        elif tools.get("magick"):
            tool, cmd = "magick", [tools["magick"], "-density", str(dpi), src, out_path]
    elif route == ("svg", "pdf"):
        if tools.get("rsvg-convert"):
            tool, cmd = "rsvg-convert", [tools["rsvg-convert"], "-f", "pdf", "-o", out_path, src]
        elif tools.get("inkscape"):
            tool, cmd = "inkscape", [tools["inkscape"], src, "--export-type=pdf",
                                     "--export-filename", out_path]
    elif route == ("pdf", "png"):
        if tools.get("pdftoppm"):
            tool, cmd = "pdftoppm", [tools["pdftoppm"], "-png", "-r", str(dpi),
                                     src, os.path.join(out_dir, base)]
        elif tools.get("gs"):
            tool, cmd = "gs", [tools["gs"], "-dBATCH", "-dNOPAUSE", "-sDEVICE=png16m",
                               "-r", str(dpi), "-o", out_path, src]
        elif tools.get("convert"):
            tool, cmd = "convert", [tools["convert"], "-density", str(dpi), src, out_path]
    elif route == ("pdf", "svg"):
        if tools.get("pdftocairo"):
            tool, cmd = "pdftocairo", [tools["pdftocairo"], "-svg", src, out_path]
        elif tools.get("inkscape"):
            tool, cmd = "inkscape", [tools["inkscape"], src, "--export-type=svg",
                                     "--export-filename", out_path]
    elif route in (("png", "pdf"), ("png", "tiff"), ("jpeg", "pdf"), ("jpeg", "png"),
                   ("tiff", "png"), ("bmp", "png"), ("gif", "png")):
        if tools.get("convert"):
            tool, cmd = "convert", [tools["convert"], src, out_path]
        elif tools.get("magick"):
            tool, cmd = "magick", [tools["magick"], src, out_path]
    if not cmd:
        missing = [n for n in ("rsvg-convert", "inkscape", "convert", "magick",
                               "pdftoppm", "pdftocairo", "gs") if not tools.get(n)]
        return _rec(src, out_path, tf, None, [], False,
                    "无可用渲染/转换工具（缺失: %s）" % ", ".join(missing),
                    "not_attempted")
    try:
        p = subprocess.run(cmd, capture_output=True, timeout=180)
        if tool == "pdftoppm" and not os.path.exists(out_path):
            cand = sorted(f for f in os.listdir(out_dir)
                          if f.startswith(base) and f.lower().endswith(".png"))
            if cand:
                out_path = os.path.join(out_dir, cand[0])
        if p.returncode != 0 or not os.path.exists(out_path):
            err = (p.stderr or b"").decode("utf-8", "replace")[:300]
            return _rec(src, out_path, tf, tool, cmd, False,
                        err or "退出码 %d" % p.returncode)
        return _rec(src, out_path, tf, tool, cmd, True, "")
    except Exception as e:
        return _rec(src, out_path, tf, tool, cmd, False, str(e))


# ---------------------------------------------------------------- 结果组装
def make_skeleton(summary, started_at):
    res = {
        "case_id": summary.get("case_id", "unknown"),
        "status": "partial",
        "primary_outputs": [],
        "export_files": [],
        "file_metadata": [],
        "file_checks": [],
        "compliance": {"total": 0, "passed": 0, "failed": 0, "warnings": 0},
        "sources": [],
        "editable_source_files": [],
        "uncertainty": [],
        "pending_human": [],
        "errors": [],
        "degradations": [],
        "change_log": [{"time": started_at, "action": "scaffold",
                        "detail": "落盘 partial 骨架；尚未完成文件检查与导出"}],
        "runtime": {"started_at": started_at, "case_keys": summary.get("case_keys", [])},
    }
    return res


def scan_cases(case_obj):
    """从 case.json 中取 case_id 等标识信息。"""
    if not isinstance(case_obj, dict):
        return {"case_id": "unknown", "case_keys": []}
    cid = (case_obj.get("case_id") or case_obj.get("id")
           or case_obj.get("challenge_id") or case_obj.get("challengeId") or "unknown")
    keys = sorted(k for k in case_obj.keys()
                  if not isinstance(case_obj[k], (dict, list)))
    return {"case_id": str(cid), "case_keys": keys}


def _append_log(res, action, detail):
    res.setdefault("change_log", []).append(
        {"time": now_iso(), "action": action, "detail": detail})


_PLURAL_HINT = ("files", "list", "log", "logs", "map", "maps", "checks",
                "sources", "provenance", "evidence", "errors", "warnings",
                "items", "entries", "notes", "records", "artifacts")


def _guess_default(field):
    f = field.lower()
    if f in ("case_id", "id", "status", "task", "title", "description", "note"):
        return None
    return [] if any(h in f for h in _PLURAL_HINT) else None


def build_result(summary, spec, contract_fields, inspections, spec_items,
                 export_records, sources, uncertainty, errors, degradations,
                 pending_human, started_at, input_warnings):
    res = make_skeleton(summary, started_at)
    # 图件元数据（逐文件）与合规项（逐条判定）分开存放
    res["file_metadata"] = [
        {"file": rel, **{k: v for k, v in info.items() if k != "path"}}
        for rel, info in inspections]
    res["file_checks"] = list(spec_items)
    passed = sum(1 for c in spec_items if c.get("pass"))
    failed = sum(1 for c in spec_items if not c.get("pass") and c.get("level") == "error")
    warned = sum(1 for c in spec_items if not c.get("pass") and c.get("level") == "warn")
    res["compliance"] = {"total": len(spec_items), "passed": passed,
                         "failed": failed, "warnings": warned}
    res["export_files"] = [{"path": os.path.basename(r["target_path"]),
                            "format": r["format"], "tool": r["tool"],
                            "ok": r["ok"], "status": r["status"], "note": r["note"]}
                           for r in export_records]
    res["sources"] = sources
    res["editable_source_files"] = [
        {"path": os.path.basename(r["target_path"]), "kind": "svg", "layers": True,
         "editable_text": True, "note": ""}
        for r in export_records if r["format"] == "svg" and r["ok"]]
    # 主产物：优先取导出成功且合规的图件，否则取源图件
    res["primary_outputs"] = [
        {"path": os.path.basename(r["target_path"]), "kind": r["format"]}
        for r in export_records if r["ok"]]
    res["uncertainty"] = uncertainty
    res["pending_human"] = pending_human
    res["errors"] = errors
    res["degradations"] = degradations
    if input_warnings:
        res["degradations"].extend(input_warnings)
    res["runtime"]["spec"] = spec
    res["runtime"]["finished_at"] = now_iso()
    # 回填 output_contract 要求的全部字段（未知键给 null/[]，不静默省略）
    for f in contract_fields:
        if f not in res:
            res[f] = _guess_default(f)
    # 若契约要求 provenance/evidence_map，用真实检查结果填充（每条均可溯源到图件）
    if "provenance" in res and not res.get("provenance") and inspections:
        res["provenance"] = [
            {"element": rel, "kind": "file", "source_ref": rel,
             "mapping": {k: v for k, v in info.items() if k != "path"},
             "version": "v1", "confirmed": bool(info.get("ok"))}
            for rel, info in inspections]
    if "evidence_map" in res and not res.get("evidence_map") and spec_items:
        res["evidence_map"] = [
            {"id": "ev_%03d" % (i + 1), "claim_kind": c.get("check"),
             "claim": c.get("requirement"), "source_ref": c.get("file"),
             "locator": {"file": c.get("file")}, "quote": str(c.get("actual")),
             "status": "confirmed" if c.get("pass") else "not_reported",
             "basis": "binary_parse", "maps_to": [c.get("file")]}
            for i, c in enumerate(spec_items)]
    # 状态判定
    res["status"] = _decide_status(summary, inspections, spec_items, export_records,
                                   errors, spec)
    _append_log(res, "finalize",
                "组装终版 result.json；compliance=%s" % json.dumps(res["compliance"],
                                                                  ensure_ascii=False))
    return res


def _decide_status(summary, inspections, spec_items, export_records, errors, spec):
    if errors and not inspections and not export_records:
        return "input_error"
    if not inspections:
        return "insufficient_evidence"
    blocking = [c for c in spec_items if c.get("level") == "error" and not c.get("pass")]
    required = spec.get("formats", [])
    produced = {r["format"] for r in export_records if r["ok"]}
    source_formats = {os.path.splitext(rel)[1].lstrip(".").lower()
                      for rel, _ in inspections}
    missing_required = [f for f in required
                        if f not in produced and f not in source_formats]
    if blocking or missing_required:
        return "partial"
    return "complete"


def validate_result(result_path, output_dir):
    """校验 result.json 契约与产物可打开性；返回 (errors, warnings)。"""
    obj, err = load_json(result_path)
    if err:
        return ["result.json 不可解析: %s" % err], []
    errors, warnings = [], []
    for key in ("case_id", "status", "export_files", "file_checks",
                "sources", "uncertainty", "change_log"):
        if key not in obj:
            errors.append("缺少必需字段: %s" % key)
    status = obj.get("status")
    if status not in ("complete", "partial", "insufficient_evidence",
                      "input_error", "ok", "failed"):
        warnings.append("status 取值为非标准值: %r" % status)
    # 校验 export_files 中的实际文件存在且可解析
    for rec in obj.get("export_files", []):
        p = rec.get("path")
        if not p:
            errors.append("export_files 记录缺少 path")
            continue
        fp = os.path.join(output_dir, os.path.basename(p))
        if not os.path.exists(fp):
            errors.append("产物不存在: %s" % fp)
            continue
        info = inspect_file(fp)
        if not info.get("ok"):
            errors.append("产物解析失败: %s (%s)" % (fp, "; ".join(info.get("errors", []))))
    return errors, warnings
