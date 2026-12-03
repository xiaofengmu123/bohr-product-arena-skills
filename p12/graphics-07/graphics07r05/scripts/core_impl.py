#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""core_impl.py — 荧光显微组图 Skill 的实现层（仅标准库 + 可选加速器）。

本文件是 main.py 的调度对象，承担：
  - 输入发现与容错读取（utf-8-sig / BOM / 坏 JSON 降级）
  - output_contract 归一化与逐字段回填（本版核心强化点）
  - 图像尺寸探测（PNG / JPEG / TIFF 头解析，标准库）
  - 元数据解析与比例尺物理量换算（pixel size -> 实际 µm）
  - 分层可编辑 SVG 渲染（图元带 data-evidence-id / data-source-ref）
  - PNG/PDF 导出（外部渲染器经 subprocess 调用；PIL 仅作可选降级栅格化）
  - 结果契约校验与收尾

设计约束：脚本的硬依赖只有 Python 标准库。PIL / cairosvg / matplotlib
只在「可用时」作为可选增强导入，缺失时诚实降级，绝不影响主链路。
"""
import base64
import csv
import io
import json
import os
import re
import struct
import subprocess
import sys
import xml.etree.ElementTree as ET
from datetime import datetime, timezone

# ---------------------------------------------------------------------------
# 基础工具
# ---------------------------------------------------------------------------

UTF_ENCODINGS = ("utf-8-sig", "utf-8", "gb18030", "latin-1")

IMAGE_EXTS = {".png", ".jpg", ".jpeg", ".tif", ".tiff", ".bmp", ".gif", ".webp"}
META_EXTS = {".json", ".yaml", ".yml", ".csv", ".tsv", ".txt", ".md"}
PDF_EXTS = {".pdf"}

PIXEL_SIZE_KEYS = (
    "pixel_size_um", "pixel_size", "pixel_size_micron", "pixel_size_nm",
    "physical_pixel_size", "um_per_pixel", "um_per_px", "microns_per_pixel",
    "micron_per_pixel", "microns_per_px", "scale_um_per_px",
    "scale_microns_per_px", "spacing", "spacing_um", "resolution_um",
    "calibration", "calibration_um", "pixel_width_um", "pixel_width_nm",
    "voxel_size_um", "pixel_um", "xy_resolution", "xy_resolution_um",
)

SCALE_KEYS = ("scale_bar", "scale", "scalebar", "scale_bar_um", "scale_bar_length_um",
              "bar_um", "target_scale_um", "scale_length_um")

CHANNEL_KEYS = ("channels", "channel", "channels_info", "dyes", "stains",
                "fluorophores", "panels", "images", "image_meta")

FLUOROPHORE_COLORS = {
    "dapi": "#1f6fd6", "hoechst": "#2a6fd6", "hoescht": "#2a6fd6",
    "gfp": "#1fa03c", "egfp": "#1fa03c", "fitc": "#27b355", "alexa488": "#1fa03c",
    "alexa 488": "#1fa03c", "yfp": "#a8c400", "gfpuv": "#1fa03c",
    "tritc": "#d92626", "rhodamine": "#d92626", "alexa555": "#d92626",
    "alexa 555": "#d92626", "cy3": "#d92626", "mcherry": "#d92626", "rfp": "#d92626",
    "tdtomato": "#d92626", "texasred": "#d92626", "texas red": "#d92626",
    "alexa594": "#c62828", "alexa 594": "#c62828", "rhod": "#d92626",
    "cy5": "#9b26b6", "alexa647": "#9b26b6", "alexa 647": "#9b26b6",
    "alexa633": "#9b26b6", "alexa 633": "#9b26b6", "farred": "#9b26b6",
    "far red": "#9b26b6", "cy7": "#6a3ab2", "cy5.5": "#9b26b6",
    "merge": "#7f7f7f", "merged": "#7f7f7f", "composite": "#7f7f7f",
    "overlay": "#7f7f7f", "brightfield": "#9e9e9e", "bright field": "#9e9e9e",
    "dic": "#9e9e9e", "phase": "#9e9e9e", "bf": "#9e9e9e", "membrane": "#f29e1f",
    "hoechst33342": "#2a6fd6", "hoechst 33342": "#2a6fd6",
}

NICE_SCALE_LENGTHS = (0.1, 0.2, 0.5, 1, 2, 5, 10, 20, 50, 100, 200, 500,
                      1000, 2000, 5000, 10000, 20000, 50000, 100000)


def now_iso():
    return datetime.now(timezone.utc).astimezone().isoformat(timespec="seconds")


def load_text(path):
    """容错读取文本：多编码回退，坏编码取 latin-1 保底。"""
    with open(path, "rb") as f:
        raw = f.read()
    for enc in UTF_ENCODINGS:
        try:
            return raw.decode(enc)
        except (UnicodeDecodeError, LookupError):
            continue
    return raw.decode("latin-1", errors="replace")


def load_json(path):
    """容错读取 JSON；坏 JSON 返回 None，不抛异常。"""
    text = load_text(path)
    text = text.lstrip("\ufeff")
    try:
        return json.loads(text)
    except (ValueError, TypeError):
        return None


def save_json(path, data):
    os.makedirs(os.path.dirname(os.path.abspath(path)) or ".", exist_ok=True)
    with open(path, "w", encoding="utf-8") as f:
        json.dump(data, f, ensure_ascii=False, indent=2)
    return path


def save_text(path, text):
    os.makedirs(os.path.dirname(os.path.abspath(path)) or ".", exist_ok=True)
    with open(path, "w", encoding="utf-8") as f:
        f.write(text)
    return path


# ---------------------------------------------------------------------------
# 输入发现与案例扫描
# ---------------------------------------------------------------------------

def discover_inputs(input_dir):
    """扫描输入目录，不假设固定文件名/键名。返回发现清单。"""
    result = {
        "case_path": None, "task_path": None, "image_files": [],
        "metadata_files": [], "pdf_files": [], "other_files": [], "warnings": [],
    }
    if not os.path.isdir(input_dir):
        result["warnings"].append("input 目录不存在: %s" % input_dir)
        return result
    for root, _dirs, files in os.walk(input_dir):
        for fn in sorted(files):
            full = os.path.join(root, fn)
            low = fn.lower()
            if os.path.getsize(full) > 8 * 1024 * 1024:
                result["warnings"].append("超大文件已跳过(>8MB): %s" % fn)
                continue
            if low == "case.json" and result["case_path"] is None:
                result["case_path"] = full
            elif low == "task.md" and result["task_path"] is None:
                result["task_path"] = full
            else:
                ext = os.path.splitext(low)[1]
                if ext in IMAGE_EXTS:
                    result["image_files"].append(full)
                elif ext in PDF_EXTS:
                    result["pdf_files"].append(full)
                elif ext in META_EXTS:
                    result["metadata_files"].append(full)
                else:
                    result["other_files"].append(full)
    return result


def scan_case(case_path):
    """读取 case.json，返回案例摘要（case_id、output_contract、材料引用）。"""
    summary = {"case_id": "unknown", "case_path": case_path,
               "raw": None, "contract": None, "contract_source": None,
               "materials_hints": [], "warnings": []}
    if not case_path or not os.path.exists(case_path):
        summary["warnings"].append("未找到 case.json")
        return summary
    data = load_json(case_path)
    if not isinstance(data, dict):
        summary["warnings"].append("case.json 不是合法 JSON 对象，按空输入处理")
        return summary
    summary["raw"] = data
    # case_id 的多种键名
    for k in ("case_id", "caseId", "id", "challenge_id", "challengeId", "task_id"):
        if isinstance(data.get(k), (str, int)) and str(data.get(k)).strip():
            summary["case_id"] = str(data[k]).strip()
            break
    # output_contract 的多种位置
    for k in ("output_contract", "outputContract", "contract", "outputs_schema",
              "output_schema", "result_schema", "output"):
        if k in data and data[k] not in (None, "", []):
            summary["contract"] = data[k]
            summary["contract_source"] = k
            break
    # 材料引用提示（不直接作为真相，只作候选路径）
    for k in ("materials", "files", "inputs", "images", "sources", "data_files",
              "material_files"):
        val = data.get(k)
        if isinstance(val, str):
            summary["materials_hints"].append(val)
        elif isinstance(val, list):
            for item in val:
                if isinstance(item, str):
                    summary["materials_hints"].append(item)
                elif isinstance(item, dict):
                    for kk in ("path", "file", "src", "url"):
                        if isinstance(item.get(kk), str):
                            summary["materials_hints"].append(item[kk])
    return summary


# ---------------------------------------------------------------------------
# output_contract 归一化（本版核心：逐字段对齐）
# ---------------------------------------------------------------------------

def _field_from_dict(item):
    name = None
    for k in ("name", "key", "field", "id"):
        if isinstance(item.get(k), str) and item[k].strip():
            name = item[k].strip()
            break
    return name


def normalize_contract(contract):
    """把任意形状的 output_contract 归一化为字段描述列表。

    每项: {"name": str, "type": str|None, "required": bool, "items": dict|None,
           "properties": dict|None, "default": any}
    支持：dict 契约、JSON-Schema 风格(properties/required)、list[dict]、list[str]。
    """
    descriptors = []
    if isinstance(contract, dict):
        # JSON-Schema 风格
        if isinstance(contract.get("properties"), dict):
            required = set(contract.get("required") or [])
            for name, spec in contract["properties"].items():
                d = _descriptor(name, spec)
                if name in required:
                    d["required"] = True
                descriptors.append(d)
            return descriptors
        for name, spec in contract.items():
            descriptors.append(_descriptor(name, spec))
    elif isinstance(contract, list):
        for item in contract:
            if isinstance(item, str):
                descriptors.append({"name": item, "type": None, "required": True,
                                    "items": None, "properties": None, "default": None})
            elif isinstance(item, dict):
                name = _field_from_dict(item) or item.get("title") or item.get("label")
                if not name:
                    continue
                d = _descriptor(name, item)
                if item.get("required") is True or "required" not in item:
                    d["required"] = True
                descriptors.append(d)
    elif isinstance(contract, str) and contract.strip():
        # 逗号/换行分隔的字段名
        for name in re.split(r"[,;\n]", contract):
            name = name.strip()
            if name:
                descriptors.append({"name": name, "type": None, "required": True,
                                    "items": None, "properties": None, "default": None})
    return descriptors


def _descriptor(name, spec):
    d = {"name": name, "type": None, "required": False, "items": None,
         "properties": None, "default": None}
    if isinstance(spec, str):
        d["type"] = spec
        d["required"] = True
    elif isinstance(spec, dict):
        d["type"] = spec.get("type") or spec.get("kind")
        d["required"] = bool(spec.get("required", False))
        d["default"] = spec.get("default")
        d["items"] = spec.get("items")
        d["properties"] = spec.get("properties")
        if spec.get("enum"):
            d["default"] = spec["enum"][0] if spec["enum"] else None
        if spec.get("example") is not None:
            d["default"] = spec["example"]
    elif isinstance(spec, list):
        d["type"] = "array"
        d["items"] = {"type": spec[0]} if spec else None
        d["required"] = True
    elif isinstance(spec, (int, float)):
        d["type"] = "number"
        d["default"] = spec
        d["required"] = True
    elif isinstance(spec, bool):
        d["type"] = "boolean"
        d["default"] = spec
        d["required"] = True
    elif spec is None:
        d["type"] = None
    return d


# 已知语义字段名（归一化后小写去非字母数字）-> 上下文取值键
def _norm_name(name):
    return re.sub(r"[^a-z0-9]", "", str(name).lower())


SEMANTIC_FIELDS = {
    "caseid": "case_id", "id": "case_id", "challengeid": "case_id",
    "taskid": "case_id", "casename": "case_id",
    "status": "status", "state": "status", "resultstatus": "status",
    "primaryoutputs": "primary_outputs", "mainoutputs": "primary_outputs",
    "outputs": "outputs", "deliverables": "outputs", "artifacts": "outputs",
    "files": "outputs", "outputfiles": "outputs", "resultfiles": "outputs",
    "editablesourcefiles": "editable_source_files",
    "editablesourcefile": "editable_source_files",
    "sourcefiles": "editable_source_files", "editables": "editable_source_files",
    "svgfiles": "editable_source_files", "editablesvg": "editable_source_files",
    "exportfiles": "export_files", "exports": "export_files",
    "renderedfiles": "export_files", "rasterfiles": "export_files",
    "pngfiles": "export_files", "pdffiles": "export_files",
    "sources": "sources", "source": "sources", "materialsused": "sources",
    "inputs": "sources", "materials": "sources", "inputfiles": "sources",
    "uncertainty": "uncertainty", "limitations": "uncertainty",
    "caveats": "uncertainty", "unknowns": "uncertainty",
    "pendinghuman": "pending_human", "humanreview": "pending_human",
    "followups": "pending_human", "todo": "pending_human",
    "errors": "errors", "error": "errors", "issues": "errors",
    "degradations": "degradations", "warnings": "degradations",
    "provenance": "provenance", "evidence": "provenance",
    "traceability": "provenance",
    "evidencemap": "evidence_map", "evidencelist": "evidence_map",
    "changelog": "change_log", "log": "change_log", "history": "change_log",
    "revisions": "change_log", "revisionlog": "change_log",
    "runtime": "runtime", "metadata": "runtime", "runinfo": "runtime",
    "scalebars": "scale_bars", "scalebarinfo": "scale_bars",
}


def _type_default(desc):
    t = str(desc.get("type") or "").lower()
    if desc.get("default") is not None:
        return desc["default"]
    if t in ("array", "list"):
        return []
    if t in ("object", "map", "dict"):
        return {}
    if t in ("string", "str"):
        return ""
    if t in ("number", "integer", "int", "float"):
        return None
    if t in ("boolean", "bool"):
        return False
    # 未声明类型：按字段名语义兜底，未知一律 null
    return None


def resolve_field(desc, ctx, unrecognized):
    """返回 (value, recognized)。recognized=False 表示未识别的契约字段。"""
    key = SEMANTIC_FIELDS.get(_norm_name(desc["name"]))
    if key is not None and key in ctx:
        return ctx[key], True
    value = _type_default(desc)
    if _norm_name(desc["name"]) not in SEMANTIC_FIELDS:
        unrecognized.append(desc["name"])
    return value, False


# ---------------------------------------------------------------------------
# 图像尺寸探测（纯标准库头解析）
# ---------------------------------------------------------------------------

def read_png_dims(path):
    try:
        with open(path, "rb") as f:
            head = f.read(33)
        if head[:8] != b"\x89PNG\r\n\x1a\n":
            return None
        w = int.from_bytes(head[16:20], "big")
        h = int.from_bytes(head[20:24], "big")
        return (w, h)
    except OSError:
        return None


def read_jpeg_dims(path):
    try:
        with open(path, "rb") as f:
            data = f.read()
        if data[:2] != b"\xff\xd8":
            return None
        i = 2
        n = len(data)
        while i + 4 <= n:
            if data[i] != 0xFF:
                i += 1
                continue
            marker = data[i + 1]
            if marker in (0xD8, 0xD9):
                i += 2
                continue
            if 0xD0 <= marker <= 0xD7 or marker == 0x01:
                i += 2
                continue
            if 0xC0 <= marker <= 0xCF and marker not in (0xC4, 0xC8, 0xCC):
                if i + 9 > n:
                    break
                h = int.from_bytes(data[i + 5:i + 7], "big")
                w = int.from_bytes(data[i + 7:i + 9], "big")
                return (w, h)
            i += 2 + int.from_bytes(data[i + 2:i + 4], "big")
        return None
    except (OSError, IndexError):
        return None


def _tiff_value(data, entry, endian, typ, cnt):
    try:
        if typ in (1, 6, 7):  # BYTE/SBYTE/UNDEFINED
            return int.from_bytes(data[entry + 8:entry + 9], endian) if cnt == 1 else None
        if typ == 3:  # SHORT
            return int.from_bytes(data[entry + 8:entry + 10], endian) if cnt == 1 else None
        if typ == 4:  # LONG
            return int.from_bytes(data[entry + 8:entry + 12], endian) if cnt == 1 else None
        if typ == 5:  # RATIONAL
            return None
        return None
    except (IndexError, TypeError):
        return None


def read_tiff_dims(path):
    try:
        with open(path, "rb") as f:
            data = f.read()
        if len(data) < 8:
            return None
        if data[:2] == b"II":
            endian = "little"
        elif data[:2] == b"MM":
            endian = "big"
        else:
            return None
        if int.from_bytes(data[2:4], endian) != 42:
            return None
        ifd = int.from_bytes(data[4:8], endian)
        if ifd + 2 > len(data):
            return None
        n = int.from_bytes(data[ifd:ifd + 2], endian)
        w = h = None
        for k in range(min(n, 512)):
            e = ifd + 2 + k * 12
            if e + 12 > len(data):
                break
            tag = int.from_bytes(data[e:e + 2], endian)
            typ = int.from_bytes(data[e + 2:e + 4], endian)
            cnt = int.from_bytes(data[e + 4:e + 8], endian)
            if tag == 256:
                w = _tiff_value(data, e, endian, typ, cnt)
            elif tag == 257:
                h = _tiff_value(data, e, endian, typ, cnt)
        if w and h:
            return (w, h)
        return None
    except (OSError, IndexError):
        return None


def read_image_dims(path):
    low = path.lower()
    if low.endswith((".png",)):
        return read_png_dims(path)
    if low.endswith((".jpg", ".jpeg")):
        return read_jpeg_dims(path)
    if low.endswith((".tif", ".tiff")):
        return read_tiff_dims(path)
    return None


def image_format(path):
    low = path.lower()
    if low.endswith(".png"):
        return "png"
    if low.endswith((".jpg", ".jpeg")):
        return "jpeg"
    if low.endswith((".tif", ".tiff")):
        return "tiff"
    if low.endswith(".bmp"):
        return "bmp"
    if low.endswith(".gif"):
        return "gif"
    if low.endswith(".webp"):
        return "webp"
    return "image"


# ---------------------------------------------------------------------------
# 元数据解析
# ---------------------------------------------------------------------------

def _flatten_dict(d, prefix=""):
    out = {}
    for k, v in d.items():
        key = ("%s.%s" % (prefix, k)) if prefix else str(k)
        if isinstance(v, dict):
            out.update(_flatten_dict(v, key))
        else:
            out[key] = v
    return out


def parse_yaml_lite(text):
    """极简 YAML：平坦 key: value 与顶层 '- item' 列表。够用即可，不完整实现。"""
    root = {}
    list_root = []
    for raw in text.splitlines():
        line = raw.strip()
        if not line or line.startswith("#"):
            continue
        if line.startswith("- "):
            val = line[2:].strip()
            if ":" in val:
                k, v = val.split(":", 1)
                list_root.append({k.strip(): _scalar(v.strip())})
            else:
                list_root.append(_scalar(val))
            continue
        if ":" in line and not line.startswith(("http:", "https:")):
            k, v = line.split(":", 1)
            root[k.strip()] = _scalar(v.strip())
    if list_root and not root:
        return list_root
    if list_root:
        root.setdefault("items", list_root)
    return root


def _scalar(v):
    if v == "" or v is None:
        return None
    if v.lower() in ("true", "yes"):
        return True
    if v.lower() in ("false", "no"):
        return False
    if v.startswith("[") and v.endswith("]"):
        inner = v[1:-1]
        return [_scalar(x.strip()) for x in inner.split(",") if x.strip()]
    try:
        if re.match(r"^-?\d+$", v):
            return int(v)
        if re.match(r"^-?\d*\.\d+([eE][+-]?\d+)?$", v):
            return float(v)
    except ValueError:
        pass
    return v


def parse_metadata_file(path):
    """按 JSON -> CSV/TSV -> YAML-lite -> key:value 文本顺序解析。"""
    text = load_text(path)
    stripped = text.lstrip("\ufeff").strip()
    if not stripped:
        return None
    try:
        j = json.loads(stripped)
        if isinstance(j, (dict, list)):
            return j
    except (ValueError, TypeError):
        pass
    low = path.lower()
    if low.endswith((".csv", ".tsv")):
        delim = "\t" if low.endswith(".tsv") else ","
        try:
            rows = list(csv.reader(io.StringIO(stripped), delimiter=delim))
            if len(rows) >= 2:
                header = [h.strip() for h in rows[0]]
                out = []
                for r in rows[1:]:
                    if not r or not any(x.strip() for x in r):
                        continue
                    rec = {}
                    for i, h in enumerate(header):
                        if i < len(r):
                            rec[h] = _scalar(r[i].strip())
                    out.append(rec)
                return out
        except (csv.Error, ValueError):
            pass
    if path.lower().endswith((".yaml", ".yml")):
        y = parse_yaml_lite(stripped)
        if y:
            return y
    # 最后 key: value 文本
    kv = parse_yaml_lite(stripped)
    return kv if kv else None


def _find_key(data, candidates):
    """在 dict（含扁平化后）中按候选键查找。"""
    if not isinstance(data, dict):
        return None
    flat = _flatten_dict(data)
    for c in candidates:
        if c in data:
            return data[c]
        for k, v in flat.items():
            if k.lower() == c or k.lower().endswith("." + c):
                return v
    return None


def _as_float(v):
    if isinstance(v, (int, float)) and not isinstance(v, bool):
        return float(v)
    if isinstance(v, str):
        v = v.strip().replace(",", "")
        m = re.search(r"-?\d+(?:\.\d+)?(?:[eE][+-]?\d+)?", v)
        if m:
            try:
                return float(m.group(0))
            except ValueError:
                return None
    return None


def _unit_of(v):
    s = str(v).lower()
    if "nm" in s and "µ" not in s and "um" not in s:
        return "nm"
    return "µm"


def extract_scale_info(meta):
    """从元数据提取比例尺/像素尺寸信息。返回 dict，status 五态之一。"""
    info = {"pixel_size": None, "unit": "µm", "target_scale": None,
            "status": "not_reported", "source_key": None, "notes": ""}
    if meta is None:
        return info
    flat = _flatten_dict(meta) if isinstance(meta, dict) else {}
    # 像素物理尺寸
    for k in PIXEL_SIZE_KEYS:
        for key, val in flat.items():
            if key.lower() == k or key.lower().endswith("." + k):
                v = _as_float(val)
                if v is not None and v > 0:
                    info["pixel_size"] = v
                    info["unit"] = _unit_of(val) if isinstance(val, str) else "µm"
                    info["source_key"] = key
                    info["status"] = "confirmed"
                    break
        if info["pixel_size"] is not None:
            break
    if info["pixel_size"] is None and isinstance(meta, dict):
        v = _find_key(meta, PIXEL_SIZE_KEYS)
        f = _as_float(v)
        if f is not None and f > 0:
            info["pixel_size"] = f
            info["unit"] = _unit_of(v) if isinstance(v, str) else "µm"
            info["status"] = "confirmed"
    # 目标比例尺长度
    t = _find_key(meta, SCALE_KEYS) if isinstance(meta, dict) else None
    tf = _as_float(t)
    if tf is not None and tf > 0:
        info["target_scale"] = tf
        info["status"] = "confirmed"
    return info


def fluorophore_color(name):
    n = str(name).lower()
    for key, color in FLUOROPHORE_COLORS.items():
        if key in n:
            return color
    return "#5b5b5b"


def channel_name_from_filename(path):
    base = os.path.basename(path)
    stem = os.path.splitext(base)[0]
    # 去掉常见噪音
    stem = re.sub(r"(ch|channel|_|\.|\-|)[0-9]+$", "", stem, flags=re.I)
    for word in ("merge", "merged", "composite", "overlay", "dapi", "hoechst", "gfp",
                 "egfp", "fitc", "alexa488", "alexa 488", "yfp", "tritc", "rhodamine",
                 "alexa555", "cy3", "mcherry", "rfp", "tdtomato", "texasred", "cy5",
                 "alexa647", "cy7", "brightfield", "dic", "phase", "bf"):
        if word in stem.lower():
            return word
    return stem or base


def extract_channels(meta, image_files):
    """返回通道列表 [{name, color, file}]，优先元数据，否则从文件名推断。"""
    channels = []
    if isinstance(meta, dict):
        raw = _find_key(meta, CHANNEL_KEYS)
        if isinstance(raw, list):
            for item in raw:
                if isinstance(item, dict):
                    name = (item.get("name") or item.get("channel") or item.get("dye")
                            or item.get("label") or item.get("fluorophore") or "")
                    color = item.get("color") or item.get("colour") or fluorophore_color(name)
                    f = item.get("file") or item.get("path") or item.get("src") or ""
                    if name or f:
                        channels.append({"name": str(name), "color": str(color), "file": str(f)})
                elif isinstance(item, str):
                    channels.append({"name": item, "color": fluorophore_color(item), "file": ""})
    if channels:
        return channels
    for f in image_files:
        name = channel_name_from_filename(f)
        channels.append({"name": name, "color": fluorophore_color(name), "file": f})
    return channels


def nice_scale_length(target, pixel_size, img_width_px):
    """选择「好看」的比例尺长度，返回 (length, pixels) 或 (None, None)。"""
    if not pixel_size or pixel_size <= 0 or not img_width_px:
        return None, None
    for cand in NICE_SCALE_LENGTHS:
        px = cand / pixel_size
        if px >= 0.05 * img_width_px:
            if target:
                # 有目标：选最接近 target 且可见的长度
                best, best_px = cand, px
                for c2 in NICE_SCALE_LENGTHS:
                    p2 = c2 / pixel_size
                    if 0.04 * img_width_px <= p2 <= 0.7 * img_width_px:
                        if abs(c2 - target) < abs(best - target):
                            best, best_px = c2, p2
                return best, best_px
            return cand, px
    return NICE_SCALE_LENGTHS[-1], NICE_SCALE_LENGTHS[-1] / pixel_size


# ---------------------------------------------------------------------------
# figure_spec 构建
# ---------------------------------------------------------------------------

def build_figure_spec(summary, discover, meta, scale_info, ctx):
    """从材料与元数据构建 figure_spec.json（单一事实来源）。"""
    images = discover["image_files"] or discover["pdf_files"]
    channels = extract_channels(meta, images)
    global_scale = scale_info.get("pixel_size")
    panels = []
    evidence = []
    for i, img in enumerate(images):
        dims = read_image_dims(img)
        w, h = dims or (0, 0)
        fmt = image_format(img)
        rel = os.path.basename(img)
        ch = channels[i] if i < len(channels) else {
            "name": channel_name_from_filename(img),
            "color": fluorophore_color(channel_name_from_filename(img)), "file": img}
        # 每图可用自身像素尺寸（元数据或全局）
        ps = global_scale
        sb_status = scale_info["status"]
        if meta and isinstance(meta, dict):
            # 尝试按通道/文件名找单图像素尺寸
            for item in (meta.get("images") or meta.get("panels") or []):
                if isinstance(item, dict) and (item.get("file") == os.path.basename(img)
                                               or item.get("path") == rel):
                    v = _find_key(item, PIXEL_SIZE_KEYS)
                    f = _as_float(v)
                    if f and f > 0:
                        ps = f
                        sb_status = "confirmed"
                        break
        target = scale_info.get("target_scale")
        length, pixels = nice_scale_length(target, ps, w)
        scale_bar = {"length": length, "pixels": pixels, "unit": scale_info["unit"],
                     "pixel_size": ps, "status": sb_status}
        panels.append({
            "id": "p%d" % (i + 1),
            "label": chr(65 + i) if i < 26 else "P%d" % (i + 1),
            "image": {"path": img, "rel": rel, "format": fmt, "width_px": w,
                      "height_px": h, "embed": None},
            "channel": ch.get("name") or "",
            "color": ch.get("color") or fluorophore_color(ch.get("name")),
            "scale_bar": scale_bar,
        })
        # 证据条目（locator + 逐字 quote）
        if dims:
            quote = "图像尺寸 %d x %d px（文件 %s）" % (w, h, rel)
        else:
            quote = "图像文件存在：%s" % rel
        evidence.append({
            "id": "ev_%03d" % (i + 1),
            "claim_kind": "image",
            "claim": "面板 %s 使用图像 %s" % (panels[-1]["label"], rel),
            "source_ref": rel,
            "locator": {"file": img, "anchor": "header" if dims else "file"},
            "quote": quote,
            "status": "confirmed" if dims else "inferred",
            "basis": "header",
            "maps_to": [panels[-1]["id"]],
            "notes": "",
        })
    if scale_info["pixel_size"] is None and images:
        evidence.append({
            "id": "ev_scale", "claim_kind": "scale",
            "claim": "比例尺像素尺寸未在材料中报告",
            "source_ref": "metadata", "locator": {"file": "case.json", "anchor": "n/a"},
            "quote": "未找到像素尺寸（µm/px）字段",
            "status": "not_reported", "basis": "absence", "maps_to": ["scale_bars"],
            "notes": "未绘制比例尺，避免编造物理尺寸",
        })
    cols = 1 if len(panels) <= 1 else (2 if len(panels) <= 4 else 3)
    rows = max(1, (len(panels) + cols - 1) // cols)
    return {
        "case_id": summary["case_id"],
        "schema_version": "1.0",
        "title": ctx.get("title", "荧光显微组图"),
        "layout": {"cols": cols, "rows": rows, "width": 1600, "height": 1000,
                   "margin": 48, "panel_gap": 28, "panel_w": 420, "panel_h": 420},
        "panels": panels,
        "legend": [{"label": p["channel"], "color": p["color"]} for p in panels if p["channel"]],
        "provenance": [],
        "evidence_map": evidence,
        "scale_bars": [{"panel": p["id"], "length": p["scale_bar"]["length"],
                        "pixels": p["scale_bar"]["pixels"],
                        "unit": p["scale_bar"]["unit"],
                        "status": p["scale_bar"]["status"]} for p in panels],
        "warnings": discover["warnings"],
    }


# ---------------------------------------------------------------------------
# result.json 骨架（契约逐字段对齐）
# ---------------------------------------------------------------------------

def make_skeleton(summary, contract, ctx):
    """构建 result.json：契约全部字段 + 标准簿记字段。"""
    res = {}
    descriptors = normalize_contract(contract)
    unrecognized = []
    for desc in descriptors:
        val, _rec = resolve_field(desc, ctx, unrecognized)
        res[desc["name"]] = val
    # 标准簿记字段（确保存在，不覆盖契约已有值）
    std = {
        "case_id": summary["case_id"],
        "status": ctx.get("status", "partial"),
        "primary_outputs": ctx.get("primary_outputs", []),
        "editable_source_files": ctx.get("editable_source_files", []),
        "export_files": ctx.get("export_files", []),
        "sources": ctx.get("sources", []),
        "uncertainty": ctx.get("uncertainty", []),
        "pending_human": ctx.get("pending_human", []),
        "errors": ctx.get("errors", []),
        "degradations": ctx.get("degradations", []),
        "provenance": ctx.get("provenance", []),
        "evidence_map": ctx.get("evidence_map", []),
        "change_log": ctx.get("change_log", []),
        "runtime": ctx.get("runtime", {"started_at": now_iso()}),
    }
    for k, v in std.items():
        if k not in res:
            res[k] = v
    if unrecognized:
        res["degradations"] = list(res.get("degradations", []))
        res["degradations"].append({
            "item": "unrecognized_contract_fields",
            "detail": "契约含 %d 个未识别字段，已按类型缺省值回填: %s"
                      % (len(unrecognized), ", ".join(unrecognized)),
        })
    if res["change_log"] is None:
        res["change_log"] = []
    res["change_log"] = list(res["change_log"])
    res["change_log"].append({"time": now_iso(), "action": "scaffold",
                              "detail": "写入 partial 结果骨架，契约字段数=%d"
                                        % len(descriptors)})
    return res, descriptors


# ---------------------------------------------------------------------------
# SVG 渲染（分层可编辑）
# ---------------------------------------------------------------------------

def _esc(s):
    return (str(s).replace("&", "&amp;").replace("<", "&lt;")
            .replace(">", "&gt;").replace('"', "&quot;"))


def _embed_image(path, work, fmt, max_bytes=12 * 1024 * 1024):
    """把 PNG/JPEG 内嵌为 data URI；TIFF 尝试转换，过大则引用相对路径。"""
    try:
        size = os.path.getsize(path)
    except OSError:
        return None
    if fmt in ("png", "jpeg") and size <= max_bytes:
        with open(path, "rb") as f:
            b64 = base64.b64encode(f.read()).decode("ascii")
        return "data:image/%s;base64,%s" % (fmt, b64)
    if fmt == "tiff":
        png = _tiff_to_png(path, work)
        if png and os.path.exists(png) and os.path.getsize(png) <= max_bytes:
            with open(png, "rb") as f:
                b64 = base64.b64encode(f.read()).decode("ascii")
            return "data:image/png;base64,%s" % b64
    return None


def _tiff_to_png(path, work):
    """用可选 PIL 将 TIFF 转 PNG；无 PIL 返回 None。"""
    try:
        from PIL import Image  # 可选
    except ImportError:
        return None
    try:
        im = Image.open(path)
        out = os.path.join(work, "converted_" + os.path.basename(path) + ".png")
        im.convert("RGB").save(out, "PNG")
        return out
    except (OSError, ValueError, Exception):  # noqa: BLE001
        return None


def render_svg(spec, out_path, work="."):
    layout = spec.get("layout", {})
    W = int(layout.get("width", 1600))
    H = int(layout.get("height", 1000))
    margin = int(layout.get("margin", 48))
    gap = int(layout.get("panel_gap", 28))
    cols = max(1, int(layout.get("cols", 2)))
    rows = max(1, int(layout.get("rows", 1)))
    pw = layout.get("panel_w", 420)
    ph = layout.get("panel_h", 420)
    title = spec.get("title", "")

    def cell_x(c):
        return margin + c * (pw + gap)

    def cell_y(r):
        top = margin + (80 if title else 0)
        return top + r * (ph + gap)

    parts = []
    parts.append('<?xml version="1.0" encoding="UTF-8"?>')
    parts.append('<svg xmlns="http://www.w3.org/2000/svg" '
                 'xmlns:xlink="http://www.w3.org/1999/xlink" '
                 'width="%d" height="%d" viewBox="0 0 %d %d">' % (W, H, W, H))
    parts.append('  <metadata id="provenance">本图由 sci-micro-panel Skill 生成，'
                 '图元 data-evidence-id 可回溯到 sources/evidence_map。</metadata>')
    if title:
        parts.append('  <text x="%d" y="%d" font-family="Arial,Helvetica,sans-serif" '
                     'font-size="28" font-weight="bold" fill="#111111">%s</text>'
                     % (margin, margin + 10, _esc(title)))
    parts.append('  <g id="panels" data-kind="figure-panels">')
    for idx, p in enumerate(spec.get("panels", [])):
        c, r = idx % cols, idx // cols
        x, y = cell_x(c), cell_y(r)
        parts.append('    <g id="%s" data-evidence-id="%s" data-channel="%s" '
                     'data-source-ref="%s" data-kind="panel">'
                     % (_esc(p["id"]),
                        _esc(p.get("evidence_id", "ev_%03d" % (idx + 1))),
                        _esc(p.get("channel", "")),
                        _esc(os.path.basename(p["image"]["path"]))))
        parts.append('      <rect x="%d" y="%d" width="%d" height="%d" '
                     'fill="#000000" stroke="#888888" stroke-width="1"/>'
                     % (x, y, pw, ph))
        # 图像（data URI 或相对引用）；渲染时优先内嵌小图，超大/TIFF 回退引用
        href = p["image"].get("embed")
        if not href:
            href = _embed_image(p["image"]["path"], work, p["image"].get("format"))
        if not href:
            href = p["image"].get("rel", os.path.basename(p["image"]["path"]))
        parts.append('      <image x="%d" y="%d" width="%d" height="%d" '
                     'preserveAspectRatio="xMidYMid meet" xlink:href="%s" '
                     'data-source-ref="%s"/>'
                     % (x, y, pw, ph, _esc(href), _esc(os.path.basename(p["image"]["path"]))))
        # 面板字母
        parts.append('      <text x="%d" y="%d" font-family="Arial,Helvetica,sans-serif" '
                     'font-size="24" font-weight="bold" fill="#ffffff" '
                     'stroke="#000000" stroke-width="3" paint-order="stroke">%s</text>'
                     % (x + 10, y + 26, _esc(p["label"])))
        # 通道标签
        if p.get("channel"):
            parts.append('      <text x="%d" y="%d" text-anchor="end" '
                         'font-family="Arial,Helvetica,sans-serif" font-size="18" '
                         'fill="%s">%s</text>'
                         % (x + pw - 10, y + 24, _esc(p["color"]), _esc(p["channel"])))
        # 比例尺
        sb = p.get("scale_bar", {})
        if sb.get("pixels") and sb.get("status") != "not_reported":
            scale = pw / p["image"]["width_px"] if p["image"].get("width_px") else 1.0
            bar = sb["pixels"] * scale
            bx = x + pw - 12 - bar
            by = y + ph - 16
            parts.append('      <g id="%s-scalebar" data-kind="scale-bar" '
                         'data-length="%s" data-unit="%s" data-pixels="%s" '
                         'data-pixel-size="%s">'
                         % (_esc(p["id"]), _esc(sb.get("length")), _esc(sb.get("unit")),
                            _esc(sb.get("pixels")), _esc(sb.get("pixel_size"))))
            parts.append('        <rect x="%.1f" y="%d" width="%.1f" height="6" '
                         'fill="#ffffff" stroke="#000000" stroke-width="1"/>'
                         % (bx, by, bar))
            parts.append('        <text x="%.1f" y="%d" text-anchor="middle" '
                         'font-family="Arial,Helvetica,sans-serif" font-size="15" '
                         'fill="#ffffff" stroke="#000000" stroke-width="2" '
                         'paint-order="stroke">%s %s</text>'
                         % (bx + bar / 2, by - 6, _esc(sb.get("length")),
                            _esc(sb.get("unit"))))
            parts.append('      </g>')
        else:
            parts.append('      <text x="%d" y="%d" font-family="Arial,Helvetica,sans-serif" '
                         'font-size="14" fill="#ffdd00">比例尺未报告</text>'
                         % (x + 10, y + ph - 10))
        parts.append('    </g>')
    parts.append('  </g>')
    # 图例
    legend = spec.get("legend", [])
    if legend:
        lx = margin
        ly = cell_y(rows) + 12
        parts.append('  <g id="legend" data-kind="legend">')
        parts.append('    <text x="%d" y="%d" font-family="Arial,Helvetica,sans-serif" '
                     'font-size="16" font-weight="bold" fill="#111111">图例</text>'
                     % (lx, ly))
        ix = lx + 90
        iy = ly
        for i, item in enumerate(legend):
            label = str(item.get("label", ""))
            est_w = 24 + 16 + max(40, len(label) * 15)
            if ix + est_w > W - margin:
                ix = lx + 90
                iy += 26
            parts.append('      <rect x="%d" y="%d" width="14" height="14" fill="%s" '
                         'stroke="#666666" stroke-width="1"/>'
                         % (ix, iy - 11, _esc(item.get("color", "#999"))))
            parts.append('      <text x="%d" y="%d" font-family="Arial,Helvetica,sans-serif" '
                         'font-size="14" fill="#111111">%s</text>'
                         % (ix + 20, iy, _esc(label)))
            ix += est_w
        parts.append('  </g>')
    parts.append('</svg>')
    text = "\n".join(parts)
    save_text(out_path, text)
    return text


def svg_inventory(path):
    try:
        tree = ET.parse(path)
        root = tree.getroot()
        ns = {"s": "http://www.w3.org/2000/svg"}
        panels = root.findall(".//s:g[@data-kind='panel']", ns)
        scale_bars = root.findall(".//s:g[@data-kind='scale-bar']", ns)
        images = root.findall(".//s:image", ns)
        return {"panels": len(panels), "scale_bars": len(scale_bars),
                "images": len(images), "layers": True}
    except (ET.ParseError, OSError):
        return {"panels": 0, "scale_bars": 0, "images": 0, "layers": False}


# ---------------------------------------------------------------------------
# 导出（外部渲染器优先，PIL 可选降级）
# ---------------------------------------------------------------------------

def _run(cmd, timeout=180):
    try:
        proc = subprocess.run(cmd, capture_output=True, text=True, timeout=timeout)
        return proc.returncode == 0
    except (OSError, subprocess.TimeoutExpired):
        return False


def _which(name):
    try:
        r = subprocess.run(["where", name] if os.name == "nt" else ["which", name],
                           capture_output=True, text=True, timeout=15)
        if r.returncode == 0 and r.stdout.strip():
            return r.stdout.strip().splitlines()[0]
    except (OSError, subprocess.TimeoutExpired):
        pass
    return None


def _svg_to_png(svg, out_png, dpi=300):
    """按优先级调用外部渲染器；全失败返回 None。"""
    tools = []
    if _which("rsvg-convert"):
        tools.append(["rsvg-convert", "-d", str(int(dpi / 72 * 96)), "-p", str(int(dpi / 72 * 96)),
                      "-f", "png", "-o", out_png, svg])
    if _which("inkscape"):
        tools.append(["inkscape", svg, "--export-type=png", "--export-filename=%s" % out_png,
                      "--export-dpi=%d" % dpi])
    if _which("magick"):
        tools.append(["magick", "-density", "%d" % dpi, svg, out_png])
    for cmd in tools:
        if _run(cmd):
            if os.path.exists(out_png):
                return out_png
    # cairosvg 可选模块（经 subprocess 调用，避免硬依赖）
    try:
        code = ("import cairosvg,sys; cairosvg.svg2png(url=sys.argv[1], "
                "write_to=sys.argv[2], dpi=%d)" % dpi)
        if _run([sys.executable, "-c", code, svg, out_png]) and os.path.exists(out_png):
            return out_png
    except (OSError, ValueError):
        pass
    return None


def rasterize_spec_png(spec, out_png, dpi=300):
    """可选 PIL 栅格化：直接从 spec 拼图，不解析 SVG。无 PIL 返回 None。"""
    try:
        from PIL import Image, ImageDraw, ImageFont  # 可选
    except ImportError:
        return None
    try:
        scale = dpi / 72.0
        layout = spec.get("layout", {})
        W = int(layout.get("width", 1600) * scale)
        H = int(layout.get("height", 1000) * scale)
        margin = int(layout.get("margin", 48) * scale)
        gap = int(layout.get("panel_gap", 28) * scale)
        cols = max(1, int(layout.get("cols", 2)))
        pw = int(layout.get("panel_w", 420) * scale)
        ph = int(layout.get("panel_h", 420) * scale)
        canvas = Image.new("RGB", (W, H), "#ffffff")
        draw = ImageDraw.Draw(canvas)
        for idx, p in enumerate(spec.get("panels", [])):
            c, r = idx % cols, idx // cols
            x = margin + c * (pw + gap)
            y = margin + r * (ph + gap)
            src = p["image"].get("path")
            if src and os.path.exists(src):
                try:
                    im = Image.open(src).convert("RGB")
                    im = im.resize((pw, ph), Image.LANCZOS)
                    canvas.paste(im, (x, y))
                except (OSError, ValueError):
                    draw.rectangle([x, y, x + pw, y + ph], fill="#000000")
            else:
                draw.rectangle([x, y, x + pw, y + ph], fill="#000000")
            draw.rectangle([x, y, x + pw, y + ph], outline="#888888", width=1)
            # 比例尺
            sb = p.get("scale_bar", {})
            if sb.get("pixels") and p["image"].get("width_px"):
                scl = pw / p["image"]["width_px"]
                bar = int(sb["pixels"] * scl)
                bx = x + pw - 12 - bar
                by = y + ph - 16
                draw.rectangle([bx, by, bx + bar, by + 6], fill="#ffffff",
                               outline="#000000")
                draw.text((bx + bar // 2 - 20, by - 12),
                          "%s %s" % (sb.get("length"), sb.get("unit")), fill="#ffffff")
        canvas.save(out_png, "PNG")
        return out_png
    except (OSError, ValueError, Exception):  # noqa: BLE001
        return None


def export_svg(svg, spec, out_dir, work):
    os.makedirs(out_dir, exist_ok=True)
    os.makedirs(work, exist_ok=True)
    records = []
    base = os.path.splitext(os.path.basename(svg))[0]
    png_path = os.path.join(out_dir, base + ".png")
    pdf_path = os.path.join(out_dir, base + ".pdf")
    # PNG
    png = _svg_to_png(svg, png_path)
    png_tool = "rsvg-convert/inkscape/magick/cairosvg" if png else None
    if not png:
        png = rasterize_spec_png(spec, png_path)
        png_tool = "PIL-fallback" if png else None
    if png and os.path.exists(png_path):
        records.append({"path": os.path.basename(png_path), "format": "png",
                        "dpi": 300, "color_space": "RGB",
                        "font_check": "rasterized", "tool": png_tool,
                        "status": "ok", "note": ""})
    else:
        records.append({"path": os.path.basename(png_path), "format": "png",
                        "status": "failed", "tool": None,
                        "reason": "无可用渲染器（rsvg-convert/inkscape/magick/cairosvg/PIL）",
                        "note": "保留 SVG 源文件，未伪造 PNG"})
    # PDF
    pdf_ok = False
    pdf_tool = None
    if _which("rsvg-convert") and _run(["rsvg-convert", "-f", "pdf", "-o", pdf_path, svg]):
        pdf_ok, pdf_tool = True, "rsvg-convert"
    elif _which("inkscape") and _run(["inkscape", svg, "--export-type=pdf",
                                      "--export-filename=%s" % pdf_path]):
        pdf_ok, pdf_tool = True, "inkscape"
    elif _which("magick") and _run(["magick", "-density", "300", svg, pdf_path]):
        pdf_ok, pdf_tool = True, "magick"
    else:
        code = ("import cairosvg,sys; cairosvg.svg2pdf(url=sys.argv[1], "
                "write_to=sys.argv[2])")
        if _run([sys.executable, "-c", code, svg, pdf_path]):
            pdf_ok, pdf_tool = True, "cairosvg"
    if pdf_ok and os.path.exists(pdf_path):
        records.append({"path": os.path.basename(pdf_path), "format": "pdf",
                        "status": "ok", "tool": pdf_tool, "note": ""})
    else:
        records.append({"path": os.path.basename(pdf_path), "format": "pdf",
                        "status": "failed", "tool": None,
                        "reason": "无可用 PDF 渲染器", "note": "以 PNG 作为栅格化交付件"})
    return records


# ---------------------------------------------------------------------------
# 契约校验与收尾
# ---------------------------------------------------------------------------

def validate_result(result, output_dir, contract):
    """校验 result.json：契约字段齐全、必需值非空、产物可打开。"""
    issues, warnings = [], []
    descriptors = normalize_contract(contract)
    present = set(result.keys())
    for desc in descriptors:
        if desc["name"] not in present:
            issues.append("契约字段缺失: %s" % desc["name"])
            continue
        if desc.get("required") and result.get(desc["name"]) in (None, "", []):
            issues.append("契约必需字段为空: %s" % desc["name"])
    for key in ("case_id", "status", "change_log"):
        if result.get(key) in (None, "", []):
            issues.append("簿记字段缺失或为空: %s" % key)
    if result.get("status") not in ("complete", "partial", "failed",
                                    "insufficient_evidence", "input_error", "ok"):
        warnings.append("status 取值不规范: %r" % result.get("status"))
    # 主产物可打开性
    for item in result.get("editable_source_files", []) or []:
        p = item.get("path") if isinstance(item, dict) else item
        if not p:
            continue
        full = os.path.join(output_dir, p) if not os.path.isabs(p) else p
        if os.path.exists(full) and str(p).lower().endswith(".svg"):
            inv = svg_inventory(full)
            if not inv.get("layers"):
                issues.append("SVG 不可解析: %s" % p)
        elif not os.path.exists(full):
            warnings.append("editable_source_files 指向不存在文件: %s" % p)
    for item in result.get("export_files", []) or []:
        p = item.get("path") if isinstance(item, dict) else item
        if not p:
            continue
        full = os.path.join(output_dir, p) if not os.path.isabs(p) else p
        if os.path.exists(full):
            with open(full, "rb") as f:
                head = f.read(8)
            if str(p).lower().endswith(".png") and head[:8] != b"\x89PNG\r\n\x1a\n":
                issues.append("PNG 头无效: %s" % p)
            if str(p).lower().endswith(".pdf") and not head.startswith(b"%PDF-"):
                issues.append("PDF 头无效: %s" % p)
        elif item.get("status") != "failed":
            warnings.append("export_files 指向不存在文件且未标注失败: %s" % p)
    return issues, warnings


def finalize(result_path, spec, work, output_dir, contract):
    """把 figure_spec/证据合并进 result.json，置 status，补 change_log。"""
    if not os.path.exists(result_path):
        return None
    res = load_json(result_path)
    if not isinstance(res, dict):
        res = {}
    descriptors = normalize_contract(contract)
    # 主产物
    svg_name = "figure.svg"
    svg_full = os.path.join(output_dir, svg_name)
    primary = []
    editable = []
    if os.path.exists(svg_full):
        inv = svg_inventory(svg_full)
        primary.append({"path": svg_name, "kind": "svg"})
        editable.append({"path": svg_name, "kind": "svg", "layers": inv.get("layers"),
                         "editable_text": True,
                         "note": "分层可编辑；改标签/数据后重跑 render 可重绘"})
    exports = []
    for f in sorted(os.listdir(output_dir)):
        if f.endswith(".png") or f.endswith(".pdf"):
            exports.append({"path": f, "format": f.rsplit(".", 1)[1],
                            "status": "ok", "note": "由 export 步骤生成"})
    # 证据与溯源
    evidence = spec.get("evidence_map", [])
    provenance = []
    for ev in evidence:
        provenance.append({"element": ev.get("maps_to", [""])[0] if ev.get("maps_to") else "",
                           "kind": ev.get("claim_kind", "image"),
                           "evidence_id": ev.get("id", ""),
                           "source_ref": ev.get("source_ref", ""),
                           "mapping": "panel/scale-bar 图元 -> data-evidence-id",
                           "version": "v1", "confirmed": ev.get("status") == "confirmed"})
    sources = []
    for ev in evidence:
        src = ev.get("source_ref", "")
        if src and not any(s.get("ref") == src for s in sources):
            sources.append({"ref": src, "path": ev.get("locator", {}).get("file", src),
                            "locator": ev.get("locator", {}).get("anchor", ""),
                            "used_for": ev.get("claim_kind", "image")})
    # 填充标准字段
    ctx = {
        "case_id": spec.get("case_id", res.get("case_id", "unknown")),
        "status": res.get("status", "partial"),
        "primary_outputs": primary,
        "editable_source_files": editable,
        "export_files": exports or res.get("export_files", []),
        "sources": sources or res.get("sources", []),
        "uncertainty": res.get("uncertainty", []),
        "pending_human": res.get("pending_human", []),
        "errors": res.get("errors", []),
        "degradations": res.get("degradations", []),
        "provenance": provenance,
        "evidence_map": evidence,
        "change_log": res.get("change_log", []),
        "runtime": res.get("runtime", {"started_at": now_iso()}),
        "scale_bars": spec.get("scale_bars", []),
    }
    # 语义字段 "outputs"/"files" 合并主产物与导出件
    ctx["outputs"] = primary + list(exports)
    # 判断状态
    if spec["panels"] and os.path.exists(svg_full):
        status = "complete"
    elif os.path.exists(svg_full):
        status = "partial"
    else:
        status = "failed"
    if any(e.get("status") == "not_reported" for e in evidence):
        status = "partial" if status == "complete" else status
    if not spec["panels"]:
        status = "insufficient_evidence"
    ctx["status"] = status
    # 契约字段逐一对齐（契约字段按语义取值，未知字段按类型缺省）
    for desc in descriptors:
        val, _rec = resolve_field(desc, ctx, [])
        res[desc["name"]] = val
    # 标准簿记字段始终以本次计算值覆盖，避免残留 scaffold 旧值
    for k, v in ctx.items():
        res[k] = v
    res["runtime"]["finished_at"] = now_iso()
    if res.get("change_log") is None:
        res["change_log"] = []
    res["change_log"] = list(res["change_log"])
    res["change_log"].append({"time": now_iso(), "action": "finalize",
                              "detail": "合并 figure_spec/证据，status=%s，面板=%d，证据=%d"
                                        % (status, len(spec["panels"]), len(evidence))})
    save_json(result_path, res)
    return res
