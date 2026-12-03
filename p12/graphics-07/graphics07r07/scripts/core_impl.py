#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""core_impl.py — 荧光显微组图与比例尺 Skill 的核心实现。

设计取向（本版侧重点：鲁棒性）：
  * 输入「先发现、后假设」：扫描目录识别材料，不假设固定文件名/键名。
  * 全部 I/O 使用多编码回退 + JSON 容错；坏 JSON、坏编码、缺参数、空目录、
    超大文件都只降级不崩溃。
  * 单文件扫描上限与单图嵌入上限可经环境变量覆盖（FIG_MAX_FILE_BYTES /
    FIG_MAX_EMBED_BYTES），便于自检与超大输入处理。
  * 比例尺只依据材料中的逐字数值（像素尺寸、物理长度）计算；缺失时标记
    not_reported / pending_human，绝不编造 µm、nm、像素尺寸或放大倍率。
  * 渲染确定性：固定网格布局、固定字号与配色，重复运行结果一致。
  * 仅依赖 Python 标准库；外部转换/导出工具经 subprocess 调用，缺失时保留
    SVG 并如实记录 failed 项，不伪造 PNG/PDF。
"""
import base64
import datetime
import json
import math
import os
import re
import shutil
import struct
import subprocess
import sys
import xml.etree.ElementTree as ET
from xml.sax.saxutils import escape as xml_escape

HERE = os.path.dirname(os.path.abspath(__file__))

# ---------------------------------------------------------------------------
# 可配置上限（环境变量优先，便于自检）
# ---------------------------------------------------------------------------
def _env_int(name, default):
    val = os.environ.get(name)
    if val is None:
        return default
    try:
        return int(val)
    except (TypeError, ValueError):
        return default


MAX_FILE_BYTES = _env_int("FIG_MAX_FILE_BYTES", 20 * 1024 * 1024)
MAX_EMBED_BYTES = _env_int("FIG_MAX_EMBED_BYTES", 8 * 1024 * 1024)
MAX_TEXT_BYTES = _env_int("FIG_MAX_TEXT_BYTES", 4 * 1024 * 1024)

IMG_EXTS = {".png", ".jpg", ".jpeg", ".tif", ".tiff", ".bmp", ".gif",
            ".webp", ".svg", ".eps", ".pdf"}
META_EXTS = {".json", ".yaml", ".yml", ".csv", ".tsv", ".txt", ".md", ".xml"}
EMBEDDABLE = {".png", ".jpg", ".jpeg"}

REQUIRED_KEYS = [
    "case_id", "status", "primary_outputs", "editable_source_files",
    "export_files", "assets", "panels", "scale_bars", "provenance",
    "evidence_map", "sources", "uncertainty", "pending_human", "errors",
    "degradations", "change_log", "runtime",
]

STATUSES = {"complete", "partial", "failed", "insufficient_evidence",
            "input_error"}

NICE_LENGTHS = [0.05, 0.1, 0.2, 0.5, 1.0, 2.0, 5.0, 10.0, 20.0, 25.0,
                50.0, 100.0, 200.0, 500.0, 1000.0]


# ---------------------------------------------------------------------------
# 基础工具
# ---------------------------------------------------------------------------
def now_iso():
    return datetime.datetime.now(datetime.timezone.utc).isoformat().replace(
        "+00:00", "Z")


def read_text_file(path, max_bytes=MAX_TEXT_BYTES):
    """多编码回退读取文本；失败返回空串，绝不抛异常。"""
    try:
        with open(path, "rb") as fh:
            data = fh.read(max_bytes)
    except OSError:
        return ""
    for enc in ("utf-8-sig", "utf-8", "gbk", "latin-1"):
        try:
            return data.decode(enc)
        except (UnicodeDecodeError, LookupError):
            continue
    return data.decode("utf-8", errors="replace")


def load_json(path, default=None):
    """容错 JSON 读取：BOM、坏编码、坏 JSON 都返回 default。"""
    if not path or not os.path.exists(path):
        return default
    text = read_text_file(path, MAX_TEXT_BYTES)
    if not text or not text.strip():
        return default
    for candidate in (text, text.lstrip("\ufeff")):
        try:
            return json.loads(candidate)
        except (json.JSONDecodeError, ValueError):
            continue
    return default


def save_json(path, obj):
    """原子写盘：先写临时文件再替换。"""
    directory = os.path.dirname(os.path.abspath(path))
    os.makedirs(directory, exist_ok=True)
    tmp = path + ".tmp"
    with open(tmp, "w", encoding="utf-8") as fh:
        json.dump(obj, fh, ensure_ascii=False, indent=2)
    os.replace(tmp, path)


def safe_size(path):
    try:
        return os.path.getsize(path)
    except OSError:
        return None


def is_under(path, root):
    try:
        return os.path.commonpath([os.path.abspath(path),
                                   os.path.abspath(root)]) == os.path.abspath(root)
    except ValueError:
        return False


# ---------------------------------------------------------------------------
# 输入发现与案例解析
# ---------------------------------------------------------------------------
def locate_case_task(input_dir):
    case_path = os.path.join(input_dir, "case.json")
    task_path = os.path.join(input_dir, "task.md")
    if not os.path.exists(case_path):
        case_path = _find_first(input_dir, "case.json")
    if not os.path.exists(task_path):
        task_path = _find_first(input_dir, "task.md")
    return case_path, task_path


def _find_first(root, target_name):
    if not os.path.isdir(root):
        return os.path.join(root, target_name)
    for cur, _dirs, files in os.walk(root):
        for name in files:
            if name.lower() == target_name.lower():
                return os.path.join(cur, name)
    return os.path.join(root, target_name)


def discover_inputs(input_dir, skip_paths=()):
    """扫描输入目录，返回 (图像文件, 元数据文件, 警告列表)。"""
    skip = {os.path.abspath(p) for p in skip_paths if p}
    images, metas, warnings = [], [], []
    if not os.path.isdir(input_dir):
        warnings.append("输入目录不存在: %s" % input_dir)
        return images, metas, warnings
    for cur, _dirs, files in os.walk(input_dir):
        _dirs.sort()
        for name in sorted(files):
            path = os.path.join(cur, name)
            if os.path.abspath(path) in skip:
                continue
            try:
                size = os.path.getsize(path)
            except OSError as exc:
                warnings.append("无法读取 %s: %s" % (name, exc))
                continue
            if size == 0:
                warnings.append("空文件跳过: %s" % name)
                continue
            if size > _env_int("FIG_MAX_FILE_BYTES", MAX_FILE_BYTES):
                warnings.append("超过大小上限跳过: %s (%d 字节)" % (name, size))
                continue
            ext = os.path.splitext(name)[1].lower()
            if ext in IMG_EXTS:
                images.append(path)
            elif ext in META_EXTS:
                metas.append(path)
    return images, metas, warnings


def scan_cases_and_tasks(case_path, task_path):
    summary = {"case_id": "unknown", "case_keys": [],
               "output_contract": None, "task_title": "", "task_first_line": ""}
    case = None
    if case_path and os.path.exists(case_path):
        case = load_json(case_path)
        if isinstance(case, dict):
            summary["case_keys"] = sorted(case.keys())
            cid = case.get("case_id") or case.get("id") or case.get("caseId")
            summary["case_id"] = str(cid) if cid else "unknown"
            summary["output_contract"] = case.get("output_contract") or \
                case.get("outputContract")
    if task_path and os.path.exists(task_path):
        text = read_text_file(task_path, 200000)
        lines = [ln.strip() for ln in text.splitlines() if ln.strip()]
        if lines:
            summary["task_first_line"] = lines[0][:200]
        for ln in lines:
            if ln.startswith("#"):
                summary["task_title"] = ln.lstrip("# ").strip()[:200]
                break
        if not summary["task_title"] and lines:
            summary["task_title"] = lines[0][:200]
    return summary


# ---------------------------------------------------------------------------
# 骨架与结果基础结构
# ---------------------------------------------------------------------------
def make_skeleton(summary, started_at):
    contract = summary.get("output_contract")
    res = {
        "case_id": summary.get("case_id", "unknown"),
        "status": "partial",
        "primary_outputs": [],
        "editable_source_files": [],
        "export_files": [],
        "assets": [],
        "panels": [],
        "scale_bars": [],
        "provenance": [],
        "evidence_map": [],
        "sources": [],
        "uncertainty": [],
        "pending_human": [],
        "errors": [],
        "degradations": [],
        "change_log": [{"time": started_at, "action": "scaffold",
                        "detail": "写入初始 partial 骨架"}],
        "runtime": {"started_at": started_at,
                    "case_keys": summary.get("case_keys", []),
                    "output_contract_keys":
                        sorted(contract) if isinstance(contract, dict) else []},
    }
    apply_output_contract(res, contract)
    return res


def apply_output_contract(res, contract):
    """把 case.json 的 output_contract 键原样回填：缺值给 null，不删未知键。"""
    if not isinstance(contract, dict):
        return
    res.setdefault("output_contract", contract)
    for key in contract:
        res.setdefault(key, None)


def default_result(result_path):
    if result_path and os.path.exists(result_path):
        res = load_json(result_path)
        if isinstance(res, dict):
            return res
    return make_skeleton({"case_id": "unknown", "case_keys": [],
                          "output_contract": None, "task_title": "",
                          "task_first_line": ""}, now_iso())


# ---------------------------------------------------------------------------
# 图像头信息解析（仅标准库）
# ---------------------------------------------------------------------------
def image_info(path):
    ext = os.path.splitext(path)[1].lower()
    info = {"path": path, "format": ext.lstrip("."), "width_px": None,
            "height_px": None, "pixel_size_um": None, "pixel_size_unit": None,
            "pixel_size_basis": None}
    try:
        if ext == ".png":
            parsed = _png_info(path)
        elif ext in (".tif", ".tiff"):
            parsed = _tiff_info(path)
        elif ext in (".jpg", ".jpeg"):
            parsed = _jpeg_info(path)
        else:
            parsed = {"format": ext.lstrip(".")}
        info.update(parsed)
    except Exception as exc:  # 任何解析异常都不应中断管线
        info["parse_error"] = str(exc)
    info["bytes"] = safe_size(path)
    return info


def _png_info(path):
    info = {"format": "png"}
    with open(path, "rb") as fh:
        if fh.read(8) != b"\x89PNG\r\n\x1a\n":
            return info
        while True:
            head = fh.read(8)
            if len(head) < 8:
                break
            length = struct.unpack(">I", head[:4])[0]
            ctype = head[4:8]
            data = fh.read(length)
            fh.read(4)  # CRC
            if ctype == b"IHDR" and len(data) >= 10:
                info["width_px"], info["height_px"], info["bit_depth"], \
                    info["color_type"] = struct.unpack(">IIBB", data[:10])
            elif ctype == b"pHYs" and len(data) >= 9:
                ppux, ppuy, unit = struct.unpack(">IIB", data[:9])
                if unit == 1 and ppux:
                    info["pixel_size_um"] = round(1e6 / ppux, 6)
                    info["pixel_size_unit"] = "um"
                    info["pixel_size_basis"] = "PNG pHYs (px/m)"
            elif ctype == b"IEND":
                break
            if length > 64 * 1024 * 1024:
                break
    return info


def _tiff_info(path):
    info = {"format": "tiff"}
    with open(path, "rb") as fh:
        head = fh.read(8)
        if len(head) < 8:
            return info
        if head[:2] == b"II":
            endian = "<"
        elif head[:2] == b"MM":
            endian = ">"
        else:
            return info
        if struct.unpack(endian + "H", head[2:4])[0] != 42:
            return info
        ifd_off = struct.unpack(endian + "I", head[4:8])[0]
        fh.seek(ifd_off)
        count_raw = fh.read(2)
        if len(count_raw) < 2:
            return info
        count = min(struct.unpack(endian + "H", count_raw)[0], 4096)
        tags = {}
        for _ in range(count):
            entry = fh.read(12)
            if len(entry) < 12:
                break
            tag, typ, cnt, val = struct.unpack(endian + "HHII", entry)
            sizes = {1: 1, 2: 1, 3: 2, 4: 4, 5: 8, 6: 1, 7: 1, 8: 2,
                     9: 4, 10: 8, 11: 4, 12: 8}
            total = sizes.get(typ, 1) * cnt
            if total <= 4:
                raw = val.to_bytes(4, "little" if endian == "<" else "big")
                data = raw[:total]
            else:
                cur = fh.tell()
                fh.seek(val)
                data = fh.read(min(total, 1024 * 1024))
                fh.seek(cur)
            tags[tag] = (typ, cnt, data)

        def tval(tag):
            if tag not in tags:
                return None
            typ, cnt, data = tags[tag]
            if typ == 3 and cnt >= 1:
                return struct.unpack(endian + "H", data[:2])[0]
            if typ == 4 and cnt >= 1:
                return struct.unpack(endian + "I", data[:4])[0]
            if typ == 5 and cnt >= 1 and len(data) >= 8:
                num = struct.unpack(endian + "I", data[:4])[0]
                den = struct.unpack(endian + "I", data[4:8])[0]
                return (num / den) if den else None
            return None

        w, h = tval(256), tval(257)
        if w:
            info["width_px"] = w
        if h:
            info["height_px"] = h
        desc = tags.get(270, (0, 0, b""))[2]
        if desc:
            try:
                desc_text = desc.decode("utf-8", errors="replace")
            except Exception:
                desc_text = ""
            m = re.search(r'PhysicalSizeX["\s:=]+([0-9.eE+\-]+)', desc_text)
            if m:
                info["pixel_size_um"] = float(m.group(1))
                info["pixel_size_unit"] = "um"
                info["pixel_size_basis"] = "OME-XML PhysicalSizeX"
                info["ome_xml"] = True
        xres, runit = tval(282), tval(296)
        if info.get("pixel_size_um") is None and xres and runit:
            if runit == 3:  # cm
                info["pixel_size_um"] = round(1e4 / xres, 6)
                info["pixel_size_unit"] = "um"
                info["pixel_size_basis"] = "TIFF ResolutionUnit=cm"
            elif runit == 2:  # inch
                info["pixel_size_um"] = round(25400 / xres, 6)
                info["pixel_size_unit"] = "um"
                info["pixel_size_basis"] = "TIFF ResolutionUnit=inch"
    return info


def _jpeg_info(path):
    info = {"format": "jpeg"}
    markers = {0xC0, 0xC1, 0xC2, 0xC3, 0xC5, 0xC6, 0xC7, 0xC9, 0xCA,
               0xCB, 0xCD, 0xCE, 0xCF}
    with open(path, "rb") as fh:
        if fh.read(2) != b"\xff\xd8":
            return info
        while True:
            b = fh.read(1)
            if not b:
                break
            while b == b"\xff":
                b = fh.read(1)
                if not b:
                    break
            if not b or b == b"\xd8" or b == b"\xd9":
                if not b or b == b"\xd9":
                    break
                continue
            marker = b[0]
            if marker in markers:
                ln = struct.unpack(">H", fh.read(2))[0]
                fh.read(1)
                h = struct.unpack(">H", fh.read(2))[0]
                w = struct.unpack(">H", fh.read(2))[0]
                info["width_px"] = w
                info["height_px"] = h
                break
            ln = struct.unpack(">H", fh.read(2))[0]
            if ln < 2:
                break
            fh.seek(ln - 2, 1)
    return info


# ---------------------------------------------------------------------------
# 元数据文本抽取（键值对 + 结构化 JSON 双通道）
# ---------------------------------------------------------------------------
def normalize_key(key):
    return re.sub(r"[^0-9a-z]", "", str(key).lower())


_FIELD_PATTERNS = {
    "pixel_size": {normalize_key(x) for x in [
        "pixel_size", "pixelsize", "pixel size", "pixel_size_um",
        "pixelsizeum", "pixel_size_nm", "physical_size_x", "physicalsizex",
        "physical_size", "pixel_spacing", "pixelspacing", "voxel_size_x",
        "voxelsizex", "microns_per_pixel", "um_per_px", "um_per_pixel",
        "nm_per_pixel", "micrometer_per_pixel", "scalex", "resolution_x",
        "pixel_size_x"]},
    "scale_bar": {normalize_key(x) for x in [
        "scale_bar", "scalebar", "scale bar", "scale_bar_um", "scale_bar_nm",
        "scale_bar_length", "bar_length", "barlength", "scale_length",
        "scalelength", "scalebar_um", "scalebar_nm", "scale_bar_px"]},
    "channel": {normalize_key(x) for x in [
        "channel", "stain", "dye", "fluorophore", "fluor", "color", "colour",
        "wavelength", "excitation", "emission", "target", "antibody", "probe"]},
    "panel_label": {normalize_key(x) for x in [
        "panel", "panellabel", "panel_label", "label", "letter",
        "figure_label", "subfigure", "subpanel", "panel_id"]},
    "unit": {normalize_key(x) for x in [
        "unit", "pixel_size_unit", "length_unit", "units", "scale_unit"]},
    "magnification": {normalize_key(x) for x in [
        "magnification", "mag", "objective", "zoom", "lens", "n_a", "na"]},
}


def match_fields(norm):
    return [name for name, pat in _FIELD_PATTERNS.items() if norm in pat]


def parse_number(value):
    m = re.search(r"[-+]?\d+(?:\.\d+)?(?:[eE][-+]?\d+)?", str(value))
    if not m:
        return None
    try:
        return float(m.group(0))
    except ValueError:
        return None


def looks_like_filename(s):
    s = str(s).strip().strip("\"'").strip("[]{} ")
    low = s.lower()
    if not low or " " in low and "." not in low:
        return None
    if any(low.endswith(ext) for ext in IMG_EXTS):
        return s
    return None


def split_kv(line):
    for sep in (":", "=", "\t", ","):
        if sep in line:
            key, val = line.split(sep, 1)
            key = key.strip().strip("\"'")
            if key:
                return key, val.strip().rstrip(",").strip("\"'")
    return None


def _fact(source_ref, locator, quote, key, value, fields, numeric,
          filename_context, basis):
    return {"source_ref": source_ref, "locator": locator, "quote": quote,
            "key": key, "value": str(value), "fields": fields,
            "numeric": numeric, "filename_context": filename_context,
            "basis": basis}


def walk_json(obj, path, source_ref, facts, filename_context=None):
    if isinstance(obj, dict):
        for key, value in obj.items():
            key_str = str(key)
            ctx = filename_context
            fctx = looks_like_filename(key_str)
            if fctx:
                ctx = os.path.basename(fctx)
            fields = match_fields(normalize_key(key_str))
            if fields and not isinstance(value, (dict, list)):
                facts.append(_fact(source_ref,
                                   {"file": source_ref,
                                    "path": ".".join(path + [key_str])},
                                   json.dumps({key_str: value},
                                              ensure_ascii=False),
                                   key_str, value, fields, parse_number(value),
                                   ctx, "structured"))
            walk_json(value, path + [key_str], source_ref, facts, ctx)
    elif isinstance(obj, list):
        for idx, value in enumerate(obj):
            walk_json(value, path + [str(idx)], source_ref, facts,
                      filename_context)


def scan_metadata_file(path):
    source_ref = os.path.basename(path)
    facts = []
    obj = load_json(path)
    if isinstance(obj, (dict, list)):
        walk_json(obj, [], source_ref, facts)
        return _dedupe_facts(facts)
    text = read_text_file(path, MAX_TEXT_BYTES)
    filename_context = None
    for idx, raw in enumerate(text.splitlines()):
        line = raw.strip()
        if not line or line.startswith(("#", "//", "{", "[")):
            continue
        head = line.split(":", 1)[0].split("=", 1)[0].split(",", 1)[0]
        fctx = looks_like_filename(head)
        if fctx and (line.rstrip().endswith(":") or
                     line.rstrip().endswith("{") or
                     line.rstrip().endswith("[")):
            filename_context = os.path.basename(fctx)
            continue
        kv = split_kv(line)
        if not kv:
            continue
        key, val = kv
        fields = match_fields(normalize_key(key))
        if not fields:
            continue
        facts.append(_fact(source_ref, {"file": source_ref, "line": idx + 1},
                           raw, key, val, fields, parse_number(val),
                           filename_context, "text"))
    return _dedupe_facts(facts)


def _dedupe_facts(facts):
    seen, unique = set(), []
    for f in facts:
        marker = (f["quote"], f["key"], f["filename_context"])
        if marker in seen:
            continue
        seen.add(marker)
        unique.append(f)
    return unique


# ---------------------------------------------------------------------------
# 证据映射
# ---------------------------------------------------------------------------
def describe_fact(fact):
    unit_note = " µm/px" if "pixel_size" in fact["fields"] else ""
    if fact["numeric"] is not None:
        return "%s = %s%s" % (fact["key"], fact["value"], unit_note)
    return "%s = %s" % (fact["key"], fact["value"])


def build_evidence(image_infos, facts):
    evidence = []

    def add(claim_kind, claim, source_ref, locator, quote, status, basis,
            maps_to=None, notes=""):
        eid = "ev_%03d" % (len(evidence) + 1)
        evidence.append({"id": eid, "claim_kind": claim_kind, "claim": claim,
                         "source_ref": source_ref, "locator": locator,
                         "quote": quote, "status": status, "basis": basis,
                         "maps_to": maps_to or [], "notes": notes})
        return eid

    fact_to_id = {}
    for fact in facts:
        kind = "numeric" if fact["numeric"] is not None else "attribute"
        eid = add(kind, describe_fact(fact), fact["source_ref"],
                  fact["locator"], fact["quote"], "confirmed", fact["basis"],
                  notes="filename_context=%s" %
                        (fact.get("filename_context") or ""))
        fact_to_id[id(fact)] = eid

    header_to_id = {}
    for img, info in image_infos.items():
        if info.get("pixel_size_um") is not None:
            quote = "%s => %s %s/px" % (info.get("pixel_size_basis", ""),
                                        info["pixel_size_um"],
                                        info.get("pixel_size_unit", "um"))
            eid = add("pixel_size",
                      "像素尺寸 %s µm/px" % info["pixel_size_um"],
                      os.path.basename(img),
                      {"file": os.path.basename(img),
                       "field": info.get("pixel_size_basis", "")},
                      quote, "confirmed", "image_metadata", notes=quote)
            header_to_id[img] = eid
    return evidence, fact_to_id, header_to_id


# ---------------------------------------------------------------------------
# 元数据到图像的归属 + 面板组装
# ---------------------------------------------------------------------------
def _pick(flist, field, base, stem):
    for f in flist:
        ctx = f.get("filename_context") or ""
        if ctx and (stem.lower() in ctx.lower() or
                    ctx.lower() in base.lower()):
            return f
    return None


def assign_facts(images, facts):
    px = [f for f in facts if "pixel_size" in f["fields"]
          and f["numeric"] is not None]
    sb = [f for f in facts if "scale_bar" in f["fields"]
          and f["numeric"] is not None]
    ch = [f for f in facts if "channel" in f["fields"]]
    lb = [f for f in facts if "panel_label" in f["fields"]]
    assignments = {}
    for img in images:
        base = os.path.basename(img)
        stem = os.path.splitext(base)[0]
        a = {"pixel_size": None, "scale_bar": None, "channel": None,
             "label": None,
             "ev": {"pixel_size": None, "scale_bar": None, "channel": None,
                    "label": None}}
        for flist, field in ((px, "pixel_size"), (sb, "scale_bar"),
                             (ch, "channel"), (lb, "label")):
            f = _pick(flist, field, base, stem)
            if f:
                a[field] = f["numeric"] if field in (
                    "pixel_size", "scale_bar") else f["value"]
                a["ev"][field] = f
        assignments[img] = a
    if len(images) == 1:
        a = assignments[images[0]]
        if a["pixel_size"] is None and len(px) == 1:
            a["pixel_size"] = px[0]["numeric"]
            a["ev"]["pixel_size"] = px[0]
        if a["scale_bar"] is None and len(sb) == 1:
            a["scale_bar"] = sb[0]["numeric"]
            a["ev"]["scale_bar"] = sb[0]
    return assignments


def choose_nice_length(pixel_size_um, width_px):
    if not width_px or width_px <= 0:
        width_px = 512
    target = pixel_size_um * width_px * 0.2
    return float(min(NICE_LENGTHS, key=lambda n: abs(n - target)))


def ensure_embeddable(info, work_dir):
    src = info.get("path") or info.get("source")
    info["path"] = src
    if info["format"] in ("png", "jpeg"):
        info["raster_path"] = src
        info["mime"] = "image/png" if info["format"] == "png" else "image/jpeg"
        return True
    out_png = os.path.join(work_dir, "converted_" +
                           os.path.splitext(os.path.basename(src))[0] +
                           ".png")
    ok, note = convert_image(info["path"], out_png)
    if ok:
        info["raster_path"] = out_png
        info["mime"] = "image/png"
        info["converted"] = True
        info["convert_note"] = note
        return True
    info["raster_path"] = None
    info["render_error"] = "无法转换为可嵌入格式（%s）" % note
    return False


def convert_image(src, dst):
    candidates = [("magick", ["magick", src, dst]),
                  ("convert", ["convert", src, dst])]
    for tool, cmd in candidates:
        try:
            res = subprocess.run(cmd, capture_output=True, timeout=90)
            if res.returncode == 0 and os.path.exists(dst) and \
                    os.path.getsize(dst) > 0:
                return True, tool
        except (OSError, subprocess.TimeoutExpired):
            continue
    return False, "无可用转换工具（magick/convert）"


def build_panels(images, image_infos, facts, fact_to_id, header_to_id):
    assignments = assign_facts(images, facts)
    panels, uncertainty = [], []
    for idx, img in enumerate(images):
        info = image_infos[img]
        a = assignments[img]
        panel = {
            "label": a["label"] if a["label"] else chr(65 + min(idx, 25)),
            "source": img,
            "rel": os.path.basename(img),
            "format": info.get("format"),
            "width_px": info.get("width_px"),
            "height_px": info.get("height_px"),
            "channel": a["channel"],
            "pixel_size_um": info.get("pixel_size_um") or a["pixel_size"],
            "pixel_size_unit": "um",
            "pixel_size_basis": info.get("pixel_size_basis") or
                (a["ev"]["pixel_size"]["basis"]
                 if a["ev"]["pixel_size"] else None),
            "scale_bar_um": a["scale_bar"],
            "scale_bar_basis": "explicit" if a["scale_bar"] else "auto",
            "pixel_size_evidence_id":
                header_to_id.get(img) or
                (fact_to_id.get(id(a["ev"]["pixel_size"]))
                 if a["ev"]["pixel_size"] else None),
            "scale_bar_evidence_id":
                fact_to_id.get(id(a["ev"]["scale_bar"]))
                if a["ev"]["scale_bar"] else None,
            "channel_evidence_id":
                fact_to_id.get(id(a["ev"]["channel"]))
                if a["ev"]["channel"] else None,
            "raster_path": None,
            "mime": None,
            "render_error": info.get("render_error"),
        }
        panels.append(panel)
        if panel.get("pixel_size_um") is None:
            uncertainty.append({
                "item": "比例尺:%s" % panel["label"],
                "reason": "图像与材料均未提供像素尺寸（µm/px）",
                "impact": "无法计算真实物理长度，不绘制比例尺",
                "mitigation": "补充 pixel_size_um 或带 OME-XML/pHYs 的图像后重跑",
            })
        elif panel.get("pixel_size_um") <= 0:
            uncertainty.append({
                "item": "比例尺:%s" % panel["label"],
                "reason": "像素尺寸为 %s，非正数" % panel["pixel_size_um"],
                "impact": "比例尺长度无意义，不绘制",
                "mitigation": "核对像素尺寸单位与数值",
            })
    return panels, uncertainty


def compute_scale_bars(panels):
    bars = []
    for p in panels:
        bar = {"panel": p["label"], "pixel_size_um": p.get("pixel_size_um"),
               "pixel_size_unit": "um", "status": "not_reported",
               "scale_bar_um": None, "scale_bar_px": None,
               "evidence_id": p.get("pixel_size_evidence_id"),
               "notes": ""}
        px = p.get("pixel_size_um")
        if px and px > 0:
            bar["pixel_size_um"] = px
            if p.get("scale_bar_um") and p["scale_bar_um"] > 0:
                length = float(p["scale_bar_um"])
                basis = "explicit"
            else:
                length = choose_nice_length(px, p.get("width_px"))
                basis = "auto"
            bar["scale_bar_um"] = length
            bar["scale_bar_px"] = round(length / px, 4)
            bar["scale_bar_basis"] = basis
            bar["evidence_id"] = (p.get("scale_bar_evidence_id") or
                                  p.get("pixel_size_evidence_id"))
            bar["status"] = "confirmed" if basis == "explicit" else "computed"
            if basis == "auto":
                bar["notes"] = ("按图像宽度 20% 自动选取；如需特定长度请在"
                                "材料中显式给出 scale_bar_um")
            p["scale_bar_um"] = length
            p["scale_bar_px"] = bar["scale_bar_px"]
        bars.append(bar)
    return bars


def build_spec(summary, panels, scale_bars, evidence, sources, uncertainty,
               extra_uncertainty):
    for u in extra_uncertainty:
        if u not in uncertainty:
            uncertainty.append(u)
    spec = {
        "case_id": summary.get("case_id", "unknown"),
        "task_title": summary.get("task_title", ""),
        "layout": compute_layout(panels),
        "panels": panels,
        "scale_bars": scale_bars,
        "evidence_map": evidence,
        "provenance": [{"element": "panel:%s" % p["label"], "kind": "panel",
                        "evidence_id": p.get("pixel_size_evidence_id"),
                        "source_ref": p["rel"], "mapping":
                        "label=%s" % p["label"], "version": "v1",
                        "confirmed": p.get("pixel_size_evidence_id") is not None}
                       for p in panels],
        "sources": sources,
        "uncertainty": uncertainty,
    }
    return spec


def compute_layout(panels):
    n = max(1, len(panels))
    cols = 1
    for c in (1, 2, 3, 4):
        if c * c >= n:
            cols = c
            break
    cols = min(cols, 4)
    rows = int(math.ceil(n / cols))
    cell_w, cell_h, margin, gap = 560, 460, 60, 40
    canvas_w = margin * 2 + cols * cell_w + (cols - 1) * gap
    canvas_h = margin * 2 + rows * cell_h + (rows - 1) * gap + 70
    return {"columns": cols, "rows": rows, "cell_w": cell_w,
            "cell_h": cell_h, "margin": margin, "gap": gap,
            "canvas_w": int(canvas_w), "canvas_h": int(canvas_h)}


# ---------------------------------------------------------------------------
# SVG 渲染
# ---------------------------------------------------------------------------
def format_length(um):
    if um >= 1:
        return ("%g" % um) + " µm"
    return ("%g" % (um * 1000)) + " nm"


def prepare_raster(panel, output_dir):
    raster = panel.get("raster_path")
    if not raster or not os.path.exists(raster):
        return None, "missing"
    size = safe_size(raster) or 0
    if size <= _env_int("FIG_MAX_EMBED_BYTES", MAX_EMBED_BYTES):
        try:
            with open(raster, "rb") as fh:
                raw = fh.read()
            data_uri = "data:%s;base64,%s" % (
                panel.get("mime", "image/png"),
                base64.b64encode(raw).decode("ascii"))
            return data_uri, "embedded"
        except OSError:
            return None, "read_failed"
    dest = os.path.join(output_dir, os.path.basename(raster))
    try:
        shutil.copy2(raster, dest)
        return os.path.basename(raster), "external"
    except OSError:
        return None, "copy_failed"


def render_svg(spec, out_path):
    output_dir = os.path.dirname(os.path.abspath(out_path)) or "."
    os.makedirs(output_dir, exist_ok=True)
    layout = spec.get("layout") or compute_layout(spec.get("panels", []))
    panels = spec.get("panels", [])
    cell_w, cell_h, margin, gap = (layout["cell_w"], layout["cell_h"],
                                   layout["margin"], layout["gap"])
    cols = layout["columns"]

    parts = []
    parts.append('<?xml version="1.0" encoding="UTF-8"?>')
    parts.append('<svg xmlns="http://www.w3.org/2000/svg" '
                 'xmlns:xlink="http://www.w3.org/1999/xlink" '
                 'width="%d" height="%d" viewBox="0 0 %d %d" '
                 'role="img" aria-label="fluorescence microscopy panel figure">'
                 % (layout["canvas_w"], layout["canvas_h"],
                    layout["canvas_w"], layout["canvas_h"]))
    parts.append("  <metadata>")
    meta = {"case_id": spec.get("case_id", "unknown"),
            "task_title": spec.get("task_title", ""),
            "generated_by": "sci-microscopy-panel-skill",
            "panel_count": len(panels)}
    parts.append("    <!-- %s -->" % xml_escape(json.dumps(meta,
                                                          ensure_ascii=False)))
    parts.append("  </metadata>")
    parts.append("  <defs>")
    parts.append("    <style>")
    parts.append("      .panel-frame { fill:none; stroke:#333333; "
                 "stroke-width:1.5; }")
    parts.append("      .panel-label { font: bold 26px sans-serif; "
                 "fill:#ffffff; stroke:#000000; stroke-width:0.8; "
                 "paint-order:stroke; }")
    parts.append("      .scale-bar { fill:#ffffff; stroke:#000000; "
                 "stroke-width:1; }")
    parts.append("      .scale-text { font: 20px sans-serif; fill:#ffffff; "
                 "stroke:#000000; stroke-width:0.8; paint-order:stroke; }")
    parts.append("      .channel-text { font: 16px sans-serif; fill:#ffffff; "
                 "stroke:#000000; stroke-width:0.7; paint-order:stroke; }")
    parts.append("      .placeholder { fill:#f2f2f2; stroke:#999999; "
                 "stroke-width:1; stroke-dasharray:6 4; }")
    parts.append("      .placeholder-text { font: 16px sans-serif; "
                 "fill:#555555; }")
    parts.append("      .panel-title { font: 22px sans-serif; "
                 "fill:#222222; }")
    parts.append("    </style>")
    parts.append("  </defs>")
    if spec.get("task_title"):
        parts.append('  <text class="panel-title" x="%d" y="40">%s</text>'
                     % (margin, xml_escape(spec["task_title"])))
    parts.append('  <g id="panels">')

    for i, panel in enumerate(panels):
        col = i % cols
        row = i // cols
        cell_x = margin + col * (cell_w + gap)
        cell_y = margin + row * (cell_h + gap) + 20
        label = panel.get("label", chr(65 + i))
        evid = panel.get("pixel_size_evidence_id") or ""
        src = panel.get("source_ref") or panel.get("rel") or ""
        parts.append('    <g id="panel-%s" data-evidence-id="%s" '
                     'data-source-ref="%s">' % (label, xml_escape(evid),
                                                xml_escape(src)))
        parts.append('      <rect class="panel-frame" x="%d" y="%d" '
                     'width="%d" height="%d"/>' % (cell_x, cell_y, cell_w,
                                                   cell_h))

        href, mode = prepare_raster(panel, output_dir)
        w = panel.get("width_px") or 512
        h = panel.get("height_px") or 512
        scale = min((cell_w - 60) / w, (cell_h - 90) / h)
        disp_w = max(1, int(w * scale))
        disp_h = max(1, int(h * scale))
        img_x = cell_x + (cell_w - disp_w) // 2
        img_y = cell_y + (cell_h - disp_h) // 2 + 8

        if href:
            parts.append('      <image x="%d" y="%d" width="%d" height="%d" '
                         'href="%s" preserveAspectRatio="xMidYMid meet"/>'
                         % (img_x, img_y, disp_w, disp_h, href))
        else:
            reason = panel.get("render_error") or mode
            parts.append('      <rect class="placeholder" x="%d" y="%d" '
                         'width="%d" height="%d"/>' % (img_x, img_y, disp_w,
                                                       disp_h))
            parts.append('      <text class="placeholder-text" x="%d" y="%d">'
                         '%s</text>' % (img_x + 12, img_y + 26,
                                        xml_escape("无法渲染: " + reason)))

        parts.append('      <text class="panel-label" x="%d" y="%d">%s</text>'
                     % (img_x + 12, img_y + 30, xml_escape(label)))
        channel = panel.get("channel")
        if channel:
            parts.append('      <text class="channel-text" x="%d" y="%d">%s'
                         '</text>' % (img_x + 12, img_y + 54,
                                      xml_escape(str(channel))))

        bar_px = panel.get("scale_bar_px")
        bar_um = panel.get("scale_bar_um")
        if bar_px and bar_um:
            bar_len = bar_px * scale
            bx = img_x + 14
            by = img_y + disp_h - 26
            parts.append('      <rect class="scale-bar" x="%d" y="%d" '
                         'width="%d" height="6"/>' % (bx, by - 6,
                                                      int(bar_len)))
            parts.append('      <text class="scale-text" x="%d" y="%d">%s'
                         '</text>' % (bx, by - 10,
                                      xml_escape(format_length(bar_um))))
        parts.append('    </g>')
    parts.append("  </g>")
    parts.append("</svg>")
    with open(out_path, "w", encoding="utf-8") as fh:
        fh.write("\n".join(parts))
    return out_path


def svg_inventory(path):
    inventory = {"elements": 0, "images": 0, "scale_bars": 0,
                 "panels": 0, "evidence_attrs": 0, "parse_ok": False}
    if not os.path.exists(path):
        return inventory
    text = read_text_file(path, MAX_TEXT_BYTES)
    inventory["elements"] = text.count("<")
    inventory["images"] = text.count("<image ")
    inventory["scale_bars"] = text.count('class="scale-bar"')
    inventory["panels"] = text.count('<g id="panel-')
    inventory["evidence_attrs"] = text.count("data-evidence-id=")
    try:
        ET.parse(path)
        inventory["parse_ok"] = True
    except Exception:
        inventory["parse_ok"] = False
    return inventory


# ---------------------------------------------------------------------------
# 导出
# ---------------------------------------------------------------------------
def measure_png(path, tool):
    info = {"tool": tool}
    try:
        with open(path, "rb") as fh:
            if fh.read(8) != b"\x89PNG\r\n\x1a\n":
                return info
            head = fh.read(8)
            length = struct.unpack(">I", head[:4])[0]
            data = fh.read(length)
            w, h, bd, ct = struct.unpack(">IIBB", data[:10])
            info["width_px"], info["height_px"] = w, h
            info["bit_depth"] = bd
            ctmap = {0: "Gray", 2: "RGB", 3: "Palette", 4: "Gray+Alpha",
                     6: "RGBA"}
            info["color_space"] = ctmap.get(ct, "unknown")
            info["size_bytes"] = os.path.getsize(path)
    except Exception as exc:
        info["error"] = str(exc)
    return info


def export_png(svg_path, png_path):
    candidates = [
        ("rsvg-convert", ["rsvg-convert", "-w", "1600", "-o", png_path,
                          svg_path]),
        ("inkscape", ["inkscape", "--export-type=png", "--export-filename",
                      png_path, "--export-width", "1600", svg_path]),
        ("magick", ["magick", "-density", "300", svg_path, "-resize",
                    "1600x", png_path]),
        ("convert", ["convert", "-density", "300", svg_path, "-resize",
                     "1600x", png_path]),
    ]
    for tool, cmd in candidates:
        try:
            res = subprocess.run(cmd, capture_output=True, timeout=120)
            if res.returncode == 0 and os.path.exists(png_path) and \
                    os.path.getsize(png_path) > 0:
                return True, measure_png(png_path, tool)
        except (OSError, subprocess.TimeoutExpired):
            continue
    return False, {"reason": "无可用导出工具（rsvg-convert/inkscape/magick）"}


def export_pdf(svg_path, pdf_path):
    candidates = [
        ("rsvg-convert", ["rsvg-convert", "-f", "pdf", "-o", pdf_path,
                          svg_path]),
        ("inkscape", ["inkscape", "--export-type=pdf", "--export-filename",
                      pdf_path, svg_path]),
    ]
    for tool, cmd in candidates:
        try:
            res = subprocess.run(cmd, capture_output=True, timeout=120)
            if res.returncode == 0 and os.path.exists(pdf_path) and \
                    os.path.getsize(pdf_path) > 0:
                return True, {"tool": tool, "size_bytes":
                              os.path.getsize(pdf_path)}
        except (OSError, subprocess.TimeoutExpired):
            continue
    return False, {"reason": "无可用导出工具（rsvg-convert/inkscape）"}


def build_export_record(path, fmt, ok, info):
    record = {"path": os.path.basename(path), "format": fmt,
              "status": "ok" if ok else "failed"}
    record.update({k: v for k, v in (info or {}).items() if k != "reason"})
    if not ok:
        record["reason"] = (info or {}).get("reason", "导出失败")
    return record


# ---------------------------------------------------------------------------
# 校验
# ---------------------------------------------------------------------------
def run_validate(result_path, output_dir):
    issues, warnings = [], []
    res = load_json(result_path)
    if not isinstance(res, dict):
        issues.append("result.json 无法解析或不是 JSON 对象")
        return issues, warnings
    for key in REQUIRED_KEYS:
        if key not in res:
            issues.append("缺少必需字段: %s" % key)
    if res.get("status") not in STATUSES:
        issues.append("非法 status: %r" % res.get("status"))
    if not res.get("case_id"):
        warnings.append("case_id 为空")
    for i, ev in enumerate(res.get("evidence_map", []) or []):
        if not ev.get("locator") or not ev.get("quote"):
            issues.append("evidence_map[%d] 缺 locator 或 quote" % i)
    out_dir = output_dir or os.path.dirname(result_path)
    for fe in res.get("editable_source_files", []) or []:
        p = fe.get("path")
        if p and not os.path.exists(os.path.join(out_dir, p)):
            issues.append("可编辑源文件不存在: %s" % p)
    for fe in res.get("export_files", []) or []:
        p = fe.get("path")
        if p and fe.get("status") == "ok" and \
                not os.path.exists(os.path.join(out_dir, p)):
            issues.append("导出文件不存在: %s" % p)
    svg = os.path.join(out_dir, "figure.svg")
    if os.path.exists(svg):
        try:
            ET.parse(svg)
        except Exception as exc:
            issues.append("figure.svg 解析失败: %s" % exc)
    else:
        warnings.append("figure.svg 尚未生成")
    for s in res.get("scale_bars", []) or []:
        if s.get("status") in ("confirmed", "computed") and not \
                (s.get("pixel_size_um") and s.get("scale_bar_px")):
            issues.append("scale_bar %s 数值缺失" % s.get("panel"))
    return issues, warnings


# ---------------------------------------------------------------------------
# 高层 run_* 入口（main.py 调用）
# ---------------------------------------------------------------------------
def run_scaffold(input_dir, out_dir, work_dir):
    started = now_iso()
    os.makedirs(out_dir, exist_ok=True)
    os.makedirs(work_dir, exist_ok=True)
    case_path, task_path = locate_case_task(input_dir)
    summary = scan_cases_and_tasks(case_path, task_path)
    res = make_skeleton(summary, started)
    if summary["case_id"] == "unknown" and not summary["case_keys"]:
        res["uncertainty"].append({
            "item": "case.json",
            "reason": "未找到 /input/case.json 或内容为空/不可解析",
            "impact": "缺少案例标识与 output_contract，仅生成骨架",
            "mitigation": "补足输入后重跑 scaffold",
        })
    out_path = os.path.join(out_dir, "result.json")
    save_json(out_path, res)
    return {"case_id": res["case_id"], "out": out_path,
            "summary": summary}


def run_extract(input_dir, out_dir, work_dir):
    started = now_iso()
    os.makedirs(out_dir, exist_ok=True)
    os.makedirs(work_dir, exist_ok=True)
    case_path, task_path = locate_case_task(input_dir)
    summary = scan_cases_and_tasks(case_path, task_path)
    images, metas, warnings = discover_inputs(
        input_dir, skip_paths=[case_path, task_path])
    result_path = os.path.join(out_dir, "result.json")
    res = default_result(result_path)

    image_infos = {}
    report_images = []
    for img in images:
        info = image_info(img)
        info["rel"] = os.path.relpath(img, input_dir) if is_under(
            img, input_dir) else os.path.basename(img)
        image_infos[img] = info
        report_images.append({k: v for k, v in info.items()
                              if k != "path" and v is not None})

    facts = []
    report_metas = []
    for mf in metas:
        fs = scan_metadata_file(mf)
        facts.extend(fs)
        report_metas.append({"path": mf, "rel": os.path.basename(mf),
                             "facts": len(fs)})

    evidence, fact_to_id, header_to_id = build_evidence(image_infos, facts)
    panels, uncertainty = build_panels(images, image_infos, facts,
                                       fact_to_id, header_to_id)
    # 为每个面板补 raster 信息（不可嵌入的转 PNG）
    for p in panels:
        info = image_infos.get(p["source"])
        if info:
            p["format"] = info.get("format")
            p["width_px"] = info.get("width_px")
            p["height_px"] = info.get("height_px")
            ensure_embeddable(p, work_dir)
    scale_bars = compute_scale_bars(panels)

    sources = []
    for img in images:
        sources.append({"ref": os.path.basename(img), "path": img,
                        "used_for": "显微图像面板"})
    for mf in metas:
        sources.append({"ref": os.path.basename(mf), "path": mf,
                        "used_for": "像素尺寸/比例尺/通道元数据"})

    errors, degradations = [], []
    for p in panels:
        if p.get("render_error"):
            errors.append({"item": "面板:%s" % p["label"],
                           "reason": p["render_error"]})
    if warnings:
        for w in warnings:
            degradations.append({"item": "输入扫描", "reason": w})

    spec = build_spec(summary, panels, scale_bars, evidence, sources,
                      uncertainty, [])
    save_json(os.path.join(work_dir, "extraction_report.json"), {
        "case": summary, "images": report_images, "meta_files": report_metas,
        "warnings": warnings, "facts": len(facts), "time": started})
    save_json(os.path.join(work_dir, "evidence_map.json"), evidence)
    save_json(os.path.join(work_dir, "figure_spec.json"), spec)

    res["evidence_map"] = evidence
    res["panels"] = panels
    res["scale_bars"] = scale_bars
    res["provenance"] = spec["provenance"]
    res["sources"] = sources
    res["uncertainty"] = _dedupe(res.get("uncertainty", []) + uncertainty)
    res["errors"] = _dedupe(res.get("errors", []) + errors)
    res["degradations"] = _dedupe(res.get("degradations", []) + degradations)
    res["change_log"].append({"time": started, "action": "extract",
                              "detail": "发现 %d 图、%d 元数据文件、%d 条事实"
                              % (len(images), len(metas), len(facts))})
    save_json(result_path, res)
    return {"ok": True, "images": len(images), "metas": len(metas),
            "facts": len(facts), "result": result_path}


def run_render(spec_path, svg_path):
    spec = load_json(spec_path)
    if not isinstance(spec, dict) or "panels" not in spec:
        return {"ok": False, "error": "figure_spec.json 缺失或不可解析"}
    render_svg(spec, svg_path)
    inventory = svg_inventory(svg_path)
    inventory["out"] = svg_path
    inventory["ok"] = inventory["parse_ok"]
    return inventory


def run_export(svg_path, out_dir, work_dir):
    os.makedirs(out_dir, exist_ok=True)
    os.makedirs(work_dir, exist_ok=True)
    if not os.path.exists(svg_path):
        records = [{"path": "figure.svg", "format": "svg", "status": "failed",
                    "reason": "SVG 不存在"}]
        save_json(os.path.join(work_dir, "export_records.json"),
                  {"svg": svg_path, "records": records, "time": now_iso()})
        return records
    base = os.path.splitext(os.path.basename(svg_path))[0] or "figure"
    png_path = os.path.join(out_dir, base + ".png")
    pdf_path = os.path.join(out_dir, base + ".pdf")
    ok_png, info_png = export_png(svg_path, png_path)
    ok_pdf, info_pdf = export_pdf(svg_path, pdf_path)
    records = [build_export_record(png_path, "png", ok_png, info_png),
               build_export_record(pdf_path, "pdf", ok_pdf, info_pdf)]
    save_json(os.path.join(work_dir, "export_records.json"),
              {"svg": svg_path, "records": records, "time": now_iso()})
    return records


def decide_status(res, out_dir):
    svg_path = os.path.join(out_dir, "figure.svg")
    if not os.path.exists(svg_path):
        return "failed" if res.get("errors") else "partial"
    has_render_error = any(p.get("render_error")
                           for p in res.get("panels", []) or [])
    has_ok_export = any(e.get("status") == "ok"
                        for e in res.get("export_files", []) or [])
    if has_render_error:
        return "partial"
    return "complete" if has_ok_export else "partial"


def run_merge(result_path, evidence_path, spec_path, out_dir, work_dir):
    started = now_iso()
    res = default_result(result_path)
    evidence = load_json(evidence_path, []) or []
    spec = load_json(spec_path, {}) or {}
    if evidence:
        res["evidence_map"] = _dedupe_evidence(evidence)
    if spec:
        res["panels"] = spec.get("panels", [])
        res["scale_bars"] = spec.get("scale_bars", [])
        res["provenance"] = spec.get("provenance", [])
        res["sources"] = _dedupe(res.get("sources", []) +
                                 spec.get("sources", []))
        res["uncertainty"] = _dedupe(res.get("uncertainty", []) +
                                     spec.get("uncertainty", []))
    svg_path = os.path.join(out_dir, "figure.svg")
    if os.path.exists(svg_path):
        res["primary_outputs"] = [{"path": "figure.svg", "kind": "svg",
                                   "note": "分层可编辑源文件（含比例尺）"}]
        res["editable_source_files"] = [
            {"path": "figure.svg", "kind": "svg", "layers": True,
             "editable_text": True,
             "note": "比例尺由 material 数值驱动，改 spec 可重绘"}]
    rec_path = os.path.join(work_dir, "export_records.json")
    records = load_json(rec_path, {})
    if records:
        res["export_files"] = records.get("records", [])
    for asset in _collect_assets(out_dir):
        res["assets"].append(asset)
    res["assets"] = _dedupe(res["assets"])
    res["status"] = decide_status(res, out_dir)
    res["change_log"].append({"time": started, "action": "merge",
                              "detail": "合并证据/图稿/导出记录，置 status=%s"
                              % res["status"]})
    save_json(result_path, res)
    return res


def _collect_assets(out_dir):
    assets = []
    if not os.path.isdir(out_dir):
        return assets
    for name in sorted(os.listdir(out_dir)):
        stem = os.path.splitext(name)[0].lower()
        if stem == "figure":
            continue  # 标准产物（figure.svg/png/pdf）不计入 assets
        if name.startswith("converted_") or \
                os.path.splitext(name)[1].lower() in IMG_EXTS:
            assets.append({"path": name, "kind": "raster",
                           "note": "SVG 外部引用或转换中间产物"})
    return assets


def _dedupe(items):
    seen, out = [], []
    for item in items:
        marker = json.dumps(item, ensure_ascii=False, sort_keys=True)
        if marker in seen:
            continue
        seen.append(marker)
        out.append(item)
    return out


def _dedupe_evidence(items):
    seen, out = [], []
    for item in items:
        eid = item.get("id") or json.dumps(item, ensure_ascii=False,
                                           sort_keys=True)
        if eid in seen:
            continue
        seen.append(eid)
        out.append(item)
    return out
