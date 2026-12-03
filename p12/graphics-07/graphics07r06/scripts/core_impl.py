#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""core_impl.py — 荧光显微组图与比例尺 Skill 核心实现（仅 Python 标准库）。

设计取舍（本版变体：中间表示与可复核）
------------------------------------
1. 中间表示优先：任何材料都先解析成两份结构化中间产物
   - plan.json        执行计划与决策（读到了什么、将产出什么、资源预算）
   - figure_model.json 解析完毕的图形模型（面板坐标、通道配色、比例尺像素长度全部落定）
   渲染（SVG / PDF / PNG）只是 figure_model.json 的纯函数，改模型即重绘，
   同一模型三次渲染结果逐位一致。
2. 可复核：figure_model 中每个数值、图元、比例尺都带 evidence_id / source_ref /
   locator / quote；比例尺的计算公式与输入参数显式记录，机器可复核。
3. 诚实降级：缺像素尺寸时绝不臆造比例尺长度，只标注 not_reported / pending_human。

仅依赖标准库；可选外部工具（rsvg-convert / inkscape / ImageMagick / Pillow）仅用于
把 TIFF 转 PNG 或把 SVG 光栅化为 PNG，缺失时按 §降级策略 降级，不阻塞主流程。
"""
import datetime
import json
import math
import os
import re
import shutil
import struct
import subprocess
import sys
import zlib

ISO_FORMAT = "%Y-%m-%dT%H:%M:%S%z"
MAX_TEXT_BYTES = 2 * 1024 * 1024

IMAGE_EXTS = {".png", ".jpg", ".jpeg", ".tif", ".tiff", ".gif", ".bmp", ".svg"}
TABLE_EXTS = {".csv", ".tsv", ".json", ".yaml", ".yml"}
TEXT_EXTS = {".md", ".txt", ".rst"}

# ----------------------------------------------------------------------------
# 基础工具
# ----------------------------------------------------------------------------
def now_iso():
    return datetime.datetime.now(datetime.timezone.utc).astimezone().strftime(ISO_FORMAT)


def read_text(path, limit=MAX_TEXT_BYTES):
    """容错读文本：utf-8-sig → utf-8 → latin-1 → bytes 兜底。"""
    for enc in ("utf-8-sig", "utf-8", "latin-1"):
        try:
            with open(path, "r", encoding=enc) as fh:
                return fh.read(limit)
        except UnicodeError:
            continue
        except OSError:
            return ""
    try:
        with open(path, "rb") as fh:
            return fh.read(limit).decode("latin-1", errors="replace")
    except OSError:
        return ""


def load_json(path, default=None):
    try:
        with open(path, "r", encoding="utf-8-sig") as fh:
            return json.load(fh)
    except Exception:
        return default


def save_json(path, obj):
    d = os.path.dirname(os.path.abspath(path))
    if d:
        os.makedirs(d, exist_ok=True)
    with open(path, "w", encoding="utf-8") as fh:
        json.dump(obj, fh, ensure_ascii=False, indent=2)
    return path


def rel(base, path):
    try:
        return os.path.relpath(path, base)
    except ValueError:
        return path


def safe_numeric(v):
    if isinstance(v, bool):
        return None
    if isinstance(v, (int, float)):
        return float(v)
    if isinstance(v, str):
        m = re.search(r"[-+]?\d+(?:\.\d+)?(?:[eE][-+]?\d+)?", v.strip())
        if m:
            try:
                return float(m.group(0))
            except ValueError:
                return None
    return None


# ----------------------------------------------------------------------------
# 输入发现与扫描
# ----------------------------------------------------------------------------
def discover_inputs(input_dir):
    """扫描输入目录（顶层 + 一层子目录），不假设固定文件名。"""
    case_path, task_path = None, None
    materials, warnings = [], []
    root = os.path.abspath(input_dir)
    if not os.path.isdir(root):
        return case_path, task_path, materials, ["输入目录不存在: %s" % input_dir]
    entries = []
    for dp, _dn, fn in os.walk(root):
        depth = dp[len(root):].count(os.sep)
        if depth > 1:
            continue
        for name in fn:
            entries.append(os.path.join(dp, name))
    for p in entries:
        base = os.path.basename(p)
        low = base.lower()
        if low == "case.json":
            case_path = p
        elif low == "task.md":
            task_path = p
        elif low.endswith(tuple(IMAGE_EXTS)):
            materials.append(p)
        elif low.endswith(tuple(TABLE_EXTS)) and low != "case.json":
            materials.append(p)
        elif low.endswith(tuple(TEXT_EXTS)) and low != "task.md":
            materials.append(p)
    if case_path is None and os.path.isfile(os.path.join(root, "case.json")):
        case_path = os.path.join(root, "case.json")
    if task_path is None and os.path.isfile(os.path.join(root, "task.md")):
        task_path = os.path.join(root, "task.md")
    return case_path, task_path, materials, warnings


def scan_case(case_path):
    """读 case.json，提取 case_id、title、output_contract 与全部事实线索。"""
    raw = load_json(case_path)
    if not isinstance(raw, dict):
        return {"case_id": "unknown", "raw": raw or {}, "output_contract": {},
                "facts": [], "error": "case.json 不是合法对象"}
    cid = raw.get("case_id") or raw.get("caseId") or raw.get("id") or raw.get("challenge_id")
    contract = raw.get("output_contract") or raw.get("outputContract") or raw.get("contract") or {}
    facts = extract_facts(raw, os.path.basename(case_path), "$")
    return {"case_id": cid or "unknown", "raw": raw,
            "title": raw.get("title") or raw.get("task_title") or "",
            "output_contract": contract if isinstance(contract, dict) else {},
            "facts": facts, "error": None}


def scan_task(task_path):
    if not task_path:
        return {"title": "", "text": ""}
    text = read_text(task_path)
    m = re.search(r"^#\s*(.+)$", text, re.M)
    return {"title": m.group(1).strip() if m else "", "text": text}


def extract_facts(obj, source_ref, path, out=None, depth=0):
    """递归抽取与比例尺/通道/布局相关的结构化事实，带 JSON 路径定位。"""
    if out is None:
        out = []
    if depth > 6:
        return out
    if isinstance(obj, dict):
        for k, v in obj.items():
            np = "%s.%s" % (path, k)
            if is_hint_key(k):
                out.append(make_fact(k, v, np, source_ref))
            extract_facts(v, source_ref, np, out, depth + 1)
    elif isinstance(obj, list):
        for i, v in enumerate(obj):
            extract_facts(v, source_ref, "%s[%d]" % (path, i), out, depth + 1)
    return out


HINT_RE = re.compile(r"(pixel|px|um|µm|micron|physical|resolution|scale|objective|"
                     r"magnification|mag|channel|merge|label|panel|na\b)", re.I)
UNIT_RE = re.compile(r"(µm|um|micron|nm|mm|cm|px|pixel)", re.I)


def is_hint_key(k):
    return bool(k) and bool(HINT_RE.search(str(k)))


def make_fact(key, value, path, source_ref):
    num = safe_numeric(value)
    unit = None
    if isinstance(value, str):
        mu = UNIT_RE.search(value)
        unit = mu.group(0) if mu else None
    return {"key": str(key), "path": path, "value": value, "numeric": num,
            "unit": unit, "source_ref": source_ref, "quote": str(value)}


def infer_scale_params(facts):
    """从事实线索推断像素尺寸（µm/pixel）与物镜倍率，绝不编造。"""
    pixel_um, pixel_ev = None, None
    mag, mag_ev = None, None
    sensor_um, sensor_ev = None, None
    for f in facts:
        k = (f.get("key") or "").lower()
        num = f.get("numeric")
        if num is None:
            continue
        if ("pixel" in k or "px" in k) and ("um" in k or "micron" in k or f.get("unit") in ("um", "µm", "micron")):
            if pixel_um is None:
                pixel_um, pixel_ev = num, f
        if ("magnification" in k or "objective" in k or re.search(r"\bmag\b", k)) and not ("pixel" in k):
            if mag is None:
                mag, mag_ev = num, f
        if ("pixel" in k or "px" in k) and ("camera" in k or "sensor" in k or "ccd" in k):
            if sensor_um is None and ("um" in k or f.get("unit") in ("um", "µm", "micron")):
                sensor_um, sensor_ev = num, f
    # 兜底：PhysicalSize / scale_um / *_um 等键名，数值量级合理（1e-4 ~ 1e3 µm）
    if pixel_um is None:
        for f in facts:
            k = (f.get("key") or "").lower()
            num = f.get("numeric")
            if num is None or not (("um" in k or "micron" in k) and
                                   re.search(r"size|scale|physical|pixel", k)):
                continue
            if 1e-4 <= num <= 1e3:
                pixel_um, pixel_ev = num, f
                break
    result = {"pixel_size_um": pixel_um, "pixel_size_evidence": pixel_ev,
              "magnification": mag, "magnification_evidence": mag_ev,
              "sensor_px_um": sensor_um, "sensor_px_evidence": sensor_ev}
    # 缺直接像素尺寸、但有物镜倍率 + 相机像素尺寸时换算
    if pixel_um is None and mag and sensor_um:
        pixel_um = sensor_um / mag
        result["pixel_size_um"] = pixel_um
        result["pixel_size_derived"] = True
        result["derivation"] = "sensor_px_um / magnification = %.6g / %.6g" % (sensor_um, mag)
    return result


# ----------------------------------------------------------------------------
# 图像探测（仅读头部，不解码像素）
# ----------------------------------------------------------------------------
def probe_image(path):
    """返回 {format,width,height,dpi,pixel_size_um_from_ome}，失败不抛异常。"""
    try:
        with open(path, "rb") as fh:
            head = fh.read(64 * 1024)
    except OSError:
        return {"format": "unknown", "error": "不可读"}
    if head[:8] == b"\x89PNG\r\n\x1a\n":
        return probe_png(path, head)
    if head[:2] == b"\xff\xd8":
        return probe_jpeg(head)
    if head[:4] in (b"II*\x00", b"MM\x00*"):
        return probe_tiff(path, head)
    if head[:6] in (b"GIF87a", b"GIF89a"):
        return {"format": "gif", "width": struct.unpack("<H", head[6:8])[0],
                "height": struct.unpack("<H", head[8:10])[0]}
    if head[:2] == b"BM":
        w = struct.unpack("<i", head[18:22])[0]
        h = struct.unpack("<i", head[22:26])[0]
        return {"format": "bmp", "width": abs(w), "height": abs(h)}
    return {"format": "unknown", "error": "未识别图像头"}


def probe_png(path, head):
    out = {"format": "png"}
    pos = 8
    while pos + 8 <= len(head):
        ln = struct.unpack(">I", head[pos:pos + 4])[0]
        tag = head[pos + 4:pos + 8]
        if tag == b"IHDR" and ln >= 8:
            w, h = struct.unpack(">II", head[pos + 8:pos + 16])
            out["width"], out["height"] = w, h
        if tag == b"pHYs" and ln >= 9:
            ppu_x = struct.unpack(">I", head[pos + 8:pos + 12])[0]
            if ppu_x:
                out["dpi"] = round(ppu_x / 39.3700787, 2)
        if tag == b"IEND":
            break
        pos += 12 + ln
    return out


def probe_jpeg(head):
    out = {"format": "jpeg"}
    pos = 2
    while pos + 9 <= len(head):
        if head[pos] != 0xFF:
            pos += 1
            continue
        marker = head[pos + 1]
        if marker in (0xC0, 0xC1, 0xC2, 0xC3, 0xC5, 0xC6, 0xC7, 0xC9, 0xCA, 0xCB, 0xCD, 0xCE, 0xCF):
            h = struct.unpack(">H", head[pos + 5:pos + 7])[0]
            w = struct.unpack(">H", head[pos + 7:pos + 9])[0]
            out["width"], out["height"] = w, h
            return out
        if marker in (0xD8, 0x01) or 0xD0 <= marker <= 0xD7:
            pos += 2
            continue
        if marker in (0xD9, 0xDA):
            break
        seglen = struct.unpack(">H", head[pos + 2:pos + 4])[0]
        pos += 2 + seglen
    return out


def probe_tiff(path, head):
    """读 TIFF IFD：宽高、分辨率、以及 OME-XML 中的 PhysicalSizeX（µm）。"""
    out = {"format": "tiff"}
    try:
        big = head[:2] == b"MM"
        end = ">" if big else "<"
        ifd_off = struct.unpack(end + "I", head[4:8])[0]
        with open(path, "rb") as fh:
            fh.seek(ifd_off)
            count = struct.unpack(end + "H", fh.read(2))[0]
            entries = fh.read(count * 12)
            fh.seek(ifd_off + 2 + count * 12)
            next_ifd = fh.read(4)
        for i in range(count):
            tag, typ, cnt = struct.unpack(end + "HHI", entries[i * 12:i * 12 + 8])
            val_off = entries[i * 12 + 8:i * 12 + 12]
            if tag == 256 and typ == 4:
                out["width"] = struct.unpack(end + "I", val_off[:4])[0]
            elif tag == 257 and typ == 4:
                out["height"] = struct.unpack(end + "I", val_off[:4])[0]
            elif tag == 282 and typ == 5:  # XResolution rational
                off = struct.unpack(end + "I", val_off[:4])[0]
                with open(path, "rb") as fh:
                    fh.seek(off)
                    num, den = struct.unpack(end + "II", fh.read(8))
                out["x_resolution"] = num / den if den else None
            elif tag == 296 and typ == 3:
                out["resolution_unit"] = struct.unpack(end + "H", val_off[:2])[0]
            elif tag == 270 and typ == 2:  # ImageDescription (含 OME-XML)
                off = struct.unpack(end + "I", val_off[:4])[0]
                with open(path, "rb") as fh:
                    fh.seek(off)
                    desc = fh.read(cnt).decode("utf-8", errors="replace")
                m = re.search(r'PhysicalSizeX="([0-9.eE+-]+)"', desc)
                if m:
                    out["pixel_size_um_from_ome"] = float(m.group(1))
                my = re.search(r'PhysicalSizeY="([0-9.eE+-]+)"', desc)
                if my:
                    out["pixel_size_um_y_from_ome"] = float(my.group(1))
    except Exception as exc:
        out["error"] = "TIFF 解析失败: %s" % exc
    return out


# ----------------------------------------------------------------------------
# 可选外部转换（TIFF -> PNG；SVG -> PNG）
# ----------------------------------------------------------------------------
def which(prog):
    return shutil.which(prog)


def convert_to_png(src, work):
    """尝试用外部工具把任意图像转成 PNG，失败返回 None。"""
    if src.lower().endswith((".png", ".jpg", ".jpeg")):
        return src
    os.makedirs(work, exist_ok=True)
    dst = os.path.join(work, "converted_" + os.path.basename(src).rsplit(".", 1)[0] + ".png")
    if os.path.exists(dst):
        return dst
    for tool in ("magick", "convert", "ffmpeg"):
        exe = which(tool)
        if not exe:
            continue
        try:
            if tool == "ffmpeg":
                subprocess.run([exe, "-y", "-i", src, dst],
                               capture_output=True, timeout=60, check=False)
            else:
                subprocess.run([exe, src, dst], capture_output=True, timeout=60, check=False)
            if os.path.exists(dst) and os.path.getsize(dst) > 0:
                return dst
        except Exception:
            continue
    # Pillow 作为可选外部工具（非标准库，通过子进程调用）
    py = sys.executable or "python"
    try:
        code = ("import sys;from PIL import Image;"
                "im=Image.open(sys.argv[1]);im.convert('RGB').save(sys.argv[2])")
        subprocess.run([py, "-c", code, src, dst], capture_output=True, timeout=60, check=False)
        if os.path.exists(dst) and os.path.getsize(dst) > 0:
            return dst
    except Exception:
        pass
    return None


def svg_to_png(svg_path, png_path):
    for tool in ("rsvg-convert", "inkscape", "magick", "convert", "chromium", "chrome"):
        exe = which(tool)
        if not exe:
            continue
        try:
            if tool == "rsvg-convert":
                subprocess.run([exe, "-o", png_path, svg_path],
                               capture_output=True, timeout=120, check=False)
            elif tool == "inkscape":
                subprocess.run([exe, "--without-gui", svg_path, "--export-png=" + png_path],
                               capture_output=True, timeout=120, check=False)
            elif tool in ("magick", "convert"):
                subprocess.run([exe, svg_path, png_path],
                               capture_output=True, timeout=120, check=False)
            else:
                subprocess.run([exe, "--headless", "--disable-gpu",
                                "--screenshot=" + png_path,
                                "--window-size=1600,1100", svg_path],
                               capture_output=True, timeout=120, check=False)
            if os.path.exists(png_path) and os.path.getsize(png_path) > 0:
                return True
        except Exception:
            continue
    return False


# ----------------------------------------------------------------------------
# 比例尺计算
# ----------------------------------------------------------------------------
NICE_LENGTHS = [0.1, 0.2, 0.5, 1, 2, 5, 10, 20, 25, 50, 100, 200, 500, 1000, 2000, 5000]


def choose_scale_length(pixel_size_um, display_w, display_h, display_scale=1.0):
    """选一个『好看』的整长度（µm），使比例尺在**显示后**的图像上约占 15% 短边。

    display_scale = 显示像素 / 原始像素；物理长度 L 对应显示像素 L/pixel_size_um*display_scale。
    """
    if not pixel_size_um or pixel_size_um <= 0 or not display_scale or display_scale <= 0:
        return None, None, None
    eff = pixel_size_um / display_scale  # 每个显示像素对应的物理长度（µm）
    target_px = 0.15 * min(display_w, display_h)
    best, best_len = None, None
    for L in NICE_LENGTHS:
        px = L / eff
        if 0.08 * min(display_w, display_h) <= px <= 0.35 * min(display_w, display_h):
            return L, round(px), display_scale
        if best is None or abs(px - target_px) < abs(best - target_px):
            best, best_len = px, L
    if best_len is None or best <= 0:
        return None, None, None
    return best_len, max(1, round(best)), display_scale


def channel_color(name, idx=0):
    n = (name or "").lower()
    rules = [
        (re.compile(r"dapi"), "#3f8cff"),
        (re.compile(r"fitc|gfp|egfp|alexa\s*488|cfp|yfp"), "#38d878"),
        (re.compile(r"tritc|rfp|mcherry|rhodamine|texas|dsred|alexa\s*568"), "#ff4f4f"),
        (re.compile(r"cy5|alexa\s*647|far"), "#ff43d6"),
        (re.compile(r"cy3|alexa\s*555"), "#ffb03a"),
        (re.compile(r"brightfield|dic|phase|merge|composite|bf"), "#e8e8e8"),
    ]
    for rx, color in rules:
        if rx.search(n):
            return color
    palette = ["#3f8cff", "#38d878", "#ff4f4f", "#ff43d6", "#ffb03a", "#40e0d0"]
    return palette[idx % len(palette)]


def xml_escape(s):
    return (str(s).replace("&", "&amp;").replace("<", "&lt;").replace(">", "&gt;")
            .replace('"', "&quot;"))


def pdf_escape(s):
    return (str(s).replace("\\", "\\\\").replace("(", "\\(").replace(")", "\\)"))


def ascii_um(s):
    """µ/µm 在纯 ASCII 导出路径中的等价表示。"""
    return str(s).replace("µm", "um").replace("µ", "u")


# ----------------------------------------------------------------------------
# 计划与模型构建（中间表示核心）
# ----------------------------------------------------------------------------
def build_plan(case, task, materials, warnings, t0):
    plan = {
        "schema_version": "1.0",
        "created_at": now_iso(),
        "case_id": case.get("case_id", "unknown"),
        "goal": "荧光显微组图与比例尺：把荧光图像按面板网格排版，绘制可溯源比例尺，导出可编辑源文件与合规导出件",
        "inputs": {
            "case": case.get("case_id", "unknown"),
            "n_materials": len(materials),
            "materials": [rel("/input", m) for m in materials],
            "warnings": warnings,
        },
        "decisions": {
            "figure_kind": "fluorescence_microscopy_panel",
            "render_backend": "pure-stdlib SVG + PDF，PNG 优先外部光栅化、失败用内置位图降级",
            "scale_bar_policy": "有像素尺寸才画，缺失标 not_reported，绝不编造长度",
            "determinism": "无随机；布局算法固定；同一输入重复运行产物一致",
        },
        "budget": {"total_seconds": 900, "max_model_requests": 64,
                   "first_partial_by_seconds": 180},
        "phases": [
            {"phase": 0, "name": "骨架", "action": "先写 status=partial 的 result.json", "seconds": 180, "requests": 8},
            {"phase": 1, "name": "抽取与建模", "action": "读材料 -> facts -> plan.json + figure_model.json", "seconds": 240, "requests": 20},
            {"phase": 2, "name": "成图导出", "action": "figure_model.json -> SVG/PDF/PNG + 校验", "seconds": 300, "requests": 20},
            {"phase": 3, "name": "复核收尾", "action": "逐条过自检清单 -> 终版 result.json", "seconds": 180, "requests": 16},
        ],
        "artifacts": ["/app/output/result.json", "/app/output/figure.svg",
                      "/app/output/figure.pdf", "/app/output/figure.png",
                      "/app/work/plan.json", "/app/work/figure_model.json",
                      "/app/work/evidence_map.json"],
    }
    return plan


def build_figure_model(case, task, materials, warnings, work):
    """把事实与材料解析成 render-ready 的 figure_model.json。"""
    t0 = now_iso()
    facts = case.get("facts", [])
    scale = infer_scale_params(facts)
    evidence = []
    uncertainty = []
    evid = [0]

    def add_evidence(kind, claim, ref, locator, quote, basis="text", status="confirmed", maps=None, notes=""):
        evid[0] += 1
        eid = "ev_%03d" % evid[0]
        evidence.append({"id": eid, "claim_kind": kind, "claim": claim,
                         "source_ref": ref, "locator": locator, "quote": quote,
                         "status": status, "basis": basis, "maps_to": maps or [], "notes": notes})
        return eid

    # 像素尺寸证据
    pixel_size = scale.get("pixel_size_um")
    px_ev_id = None
    if pixel_size is not None:
        src = scale.get("pixel_size_evidence") or {}
        derived = scale.get("pixel_size_derived")
        px_ev_id = add_evidence(
            "scale", "像素尺寸为 %.6g µm/pixel%s" % (pixel_size, "（由物镜倍率与相机像素尺寸换算）" if derived else ""),
            src.get("source_ref", "case.json"),
            src.get("path", "$"), src.get("quote", str(pixel_size)),
            status="inferred" if derived else "confirmed",
            notes=("换算: %s" % scale.get("derivation")) if derived else "")
    else:
        uncertainty.append({"item": "pixel_size_um", "reason": "材料中未发现像素尺寸/物镜倍率等线索",
                            "impact": "无法计算比例尺真实像素长度，面板不画比例尺并标 not_reported",
                            "mitigation": "人工补充 µm/pixel 或物镜倍率后重跑 model/render"})

    # 通道发现
    channel_names, channel_evs = [], []
    ch_ev = None
    for f in facts:
        k = (f.get("key") or "").lower()
        if ("channel" in k or "merge" in k) and isinstance(f.get("value"), (str, list)):
            if isinstance(f["value"], list):
                for item in f["value"]:
                    if isinstance(item, str) and item not in channel_names:
                        channel_names.append(item)
            elif f["value"] not in channel_names:
                channel_names.append(f["value"])
            if ch_ev is None:
                ch_ev = add_evidence("channel", "通道/标签清单: %s" % f["value"],
                                     f.get("source_ref", "case.json"), f.get("path", "$"), f.get("quote", ""))
    if ch_ev:
        channel_evs.append(ch_ev)

    # 材料面板
    panels = []
    img_materials = [m for m in materials if m.lower().endswith(tuple(IMAGE_EXTS))]
    other_materials = [m for m in materials if m not in img_materials]
    if not img_materials and other_materials:
        # 没有图像时，把表格/文本材料也当作面板占位（诚实标注），保证主产物仍生成
        img_materials = other_materials
    for i, m in enumerate(img_materials):
        ref = os.path.basename(m)
        probe = probe_image(m) if m.lower().endswith(tuple(IMAGE_EXTS)) else {"format": "data"}
        loc = "%s (rel %s)" % (ref, rel("/input", m))
        eid = add_evidence("panel", "面板 %s 使用材料 %s" % (chr(65 + i) if i < 26 else "P%d" % i, ref),
                           ref, loc, "文件 %s，格式 %s，%sx%s" % (
                               ref, probe.get("format"), probe.get("width", "?"), probe.get("height", "?")),
                           basis="file", maps=["panel_%s" % chr(65 + i)])
        if probe.get("pixel_size_um_from_ome") and pixel_size is None:
            pixel_size = probe["pixel_size_um_from_ome"]
            px_ev_id = add_evidence("scale", "像素尺寸来自 OME-TIFF PhysicalSizeX=%.6g µm" % pixel_size,
                                    ref, "TIFF ImageDescription", str(pixel_size), basis="file")
        panels.append({"id": "panel_%s" % (chr(65 + i) if i < 26 else "P%d" % i),
                       "label": chr(65 + i) if i < 26 else "P%d" % i,
                       "image": {"ref": ref, "abs_path": m, "format": probe.get("format", "unknown"),
                                 "src_w": probe.get("width"), "src_h": probe.get("height")},
                       "channels": (channel_names or ["channel"]),
                       "evidence_ids": [eid]})

    if not panels:
        panels = [{"id": "panel_A", "label": "A",
                   "image": {"ref": "", "abs_path": "", "format": "none"},
                   "channels": (channel_names or ["channel"]), "evidence_ids": []}]
        uncertainty.append({"item": "materials", "reason": "输入目录无可用图像/表格材料",
                            "impact": "以单个空面板占位，比例尺不可计算", "mitigation": "补充材料后重跑"})

    # 布局（确定性网格）；比例尺按图像显示后的物理尺寸换算（contain-fit 缩放因子参与）
    layout = compute_layout(len(panels), bool(channel_names))
    for p, cell in zip(panels, layout["cells"]):
        p.update(cell)
        p["label_x"] = cell["x"] + 8
        p["label_y"] = cell["y"] + 26
        src_w, src_h = p["image"].get("src_w"), p["image"].get("src_h")
        if src_w and src_h:
            s = min(cell["w"] / src_w, cell["h"] / src_h)
            dw, dh = src_w * s, src_h * s
            ix, iy = cell["x"] + (cell["w"] - dw) / 2, cell["y"] + (cell["h"] - dh) / 2
        else:
            s, dw, dh, ix, iy = 1.0, cell["w"], cell["h"], cell["x"], cell["y"]
        p["image"]["display"] = {"scale": round(s, 6), "x": ix, "y": iy, "w": dw, "h": dh}
        L, px, ds = choose_scale_length(pixel_size, dw, dh, s)
        if L and px:
            p["scale_bar"] = {"length_um": L, "length_px": px, "thickness_px": 6,
                              "display_scale": ds,
                              "x": ix + dw - 12 - px, "y": iy + dh - 22,
                              "color": "#ffffff", "computed": True, "evidence_id": px_ev_id,
                              "formula": "length_px = round(length_um / pixel_size_um * display_scale)"}
        else:
            p["scale_bar"] = {"computed": False, "reason": "像素尺寸未知，不画比例尺"}

    # 图例
    legend = None
    if channel_names:
        legend = {"x": layout["legend_x"], "y": layout["legend_y"],
                  "items": [{"label": c, "color": channel_color(c, j)}
                            for j, c in enumerate(channel_names)]}
    title = case.get("title") or task.get("title") or "荧光显微组图"
    canvas = layout["canvas"]

    model = {
        "schema_version": "1.0",
        "created_at": t0,
        "case_id": case.get("case_id", "unknown"),
        "figure_kind": "fluorescence_microscopy_panel",
        "title": {"text": title, "x": canvas["width_px"] / 2, "y": 42, "size_px": 30, "anchor": "middle"},
        "canvas": canvas,
        "panels": panels,
        "legend": legend,
        "scale": {"pixel_size_um": pixel_size, "derived": bool(scale.get("pixel_size_derived")),
                  "derivation": scale.get("derivation"), "evidence_id": px_ev_id},
        "evidence_map": evidence,
        "uncertainty": uncertainty,
        "warnings": warnings,
        "stats": {"n_panels": len(panels), "n_scalebars_computed": sum(1 for p in panels if p["scale_bar"].get("computed")),
                  "n_channels": len(channel_names), "pixel_size_known": pixel_size is not None},
    }
    return model


def compute_layout(n, has_legend):
    W, H = 1600, 1100
    margin, gap = 50, 24
    title_h = 76
    legend_h = 64 if has_legend else 20
    cols = min(4, max(1, int(math.ceil(math.sqrt(n)))))
    rows = max(1, int(math.ceil(n / cols)))
    gw = W - 2 * margin - (cols - 1) * gap
    gh = H - title_h - legend_h - 2 * margin - (rows - 1) * gap
    pw, ph = gw / cols, gh / rows
    cells = []
    for i in range(n):
        r, c = divmod(i, cols)
        cells.append({"x": margin + c * (pw + gap),
                      "y": title_h + margin + r * (ph + gap),
                      "w": pw, "h": ph})
    return {"canvas": {"width_px": W, "height_px": H, "background": "#0a0a0a"},
            "cells": cells, "legend_x": margin, "legend_y": H - legend_h + 14}


# ----------------------------------------------------------------------------
# 渲染：SVG / PDF / PNG 均为 figure_model 的纯函数
# ----------------------------------------------------------------------------
def render_svg(model, out_path):
    c = model["canvas"]
    W, H = c["width_px"], c["height_px"]
    parts = ['<?xml version="1.0" encoding="UTF-8"?>',
             '<svg xmlns="http://www.w3.org/2000/svg" width="%d" height="%d" '
             'viewBox="0 0 %d %d" font-family="Helvetica,Arial,sans-serif">' % (W, H, W, H),
             '<title>%s</title>' % xml_escape(model["title"]["text"]),
             '<rect x="0" y="0" width="%d" height="%d" fill="%s"/>' % (W, H, c["background"])]
    t = model["title"]
    parts.append('<text x="%g" y="%g" font-size="%d" fill="#ffffff" text-anchor="%s" '
                 'data-kind="title" data-evidence-id="title">%s</text>'
                 % (t["x"], t["y"], t.get("size_px", 30), t.get("anchor", "middle"),
                    xml_escape(t["text"])))
    for p in model["panels"]:
        parts.append(panel_svg(p))
    if model.get("legend"):
        parts.append(legend_svg(model["legend"]))
    if model.get("scale") and not model["scale"].get("pixel_size_um"):
        parts.append('<text x="%g" y="%g" font-size="14" fill="#ffb03a" data-kind="warning">%s</text>'
                     % (50, H - 14, xml_escape("比例尺未绘制：像素尺寸未知")))
    parts.append("</svg>")
    os.makedirs(os.path.dirname(os.path.abspath(out_path)) or ".", exist_ok=True)
    with open(out_path, "w", encoding="utf-8") as fh:
        fh.write("\n".join(parts))
    return out_path


def panel_svg(p):
    x, y, w, h = p["x"], p["y"], p["w"], p["h"]
    eids = " ".join(p.get("evidence_ids", []))
    parts = ['<g data-kind="panel" data-id="%s" data-evidence-id="%s">' % (p["id"], xml_escape(eids))]
    img = p["image"]
    disp = img.get("display") or {"x": x, "y": y, "w": w, "h": h, "scale": 1.0}
    parts.append('<rect x="%g" y="%g" width="%g" height="%g" fill="#111111" stroke="#3a3a3a" stroke-width="1"/>'
                 % (x, y, w, h))
    if img.get("abs_path") and img.get("format") in ("png", "jpeg", "gif", "svg"):
        parts.append('<image x="%g" y="%g" width="%g" height="%g" '
                     'href="%s" data-source-ref="%s" data-display-scale="%s"/>'
                     % (disp["x"], disp["y"], disp["w"], disp["h"],
                        xml_escape(img["abs_path"]), xml_escape(img["ref"]), disp["scale"]))
    else:
        parts.append('<text x="%g" y="%g" font-size="13" fill="#9a9a9a" text-anchor="middle">%s</text>'
                     % (x + w / 2, y + h / 2, xml_escape(img.get("ref") or "（无图像）")))
    parts.append('<text x="%g" y="%g" font-size="24" fill="#ffffff" font-weight="bold" '
                 'data-kind="panel-label">%s</text>' % (p["label_x"], p["label_y"], xml_escape(p["label"])))
    if p["scale_bar"].get("computed"):
        sb = p["scale_bar"]
        parts.append('<rect x="%g" y="%g" width="%g" height="%g" fill="%s" data-kind="scalebar" '
                     'data-evidence-id="%s" data-length-um="%s"/>'
                     % (sb["x"], sb["y"], sb["length_px"], sb["thickness_px"], sb["color"],
                        xml_escape(sb.get("evidence_id") or ""), sb["length_um"]))
        parts.append('<text x="%g" y="%g" font-size="15" fill="#ffffff" text-anchor="end" '
                     'data-kind="scalebar-label">%s µm</text>'
                     % (sb["x"] + sb["length_px"], sb["y"] - 5, sb["length_um"]))
    parts.append("</g>")
    return "\n".join(parts)


def legend_svg(legend):
    parts = ['<g data-kind="legend">']
    x = legend["x"]
    for it in legend["items"]:
        parts.append('<rect x="%g" y="%g" width="16" height="16" fill="%s"/>'
                     % (x, legend["y"], it["color"]))
        parts.append('<text x="%g" y="%g" font-size="16" fill="#ffffff">%s</text>'
                     % (x + 22, legend["y"] + 14, xml_escape(it["label"])))
        x += 24 + 8 * max(4, len(it["label"])) + 24
    parts.append("</g>")
    return "\n".join(parts)


def svg_inventory(svg_path):
    """统计 SVG 图元数量，供 validate 使用。"""
    txt = read_text(svg_path)
    return {"svg_bytes": os.path.getsize(svg_path),
            "n_panels": txt.count('data-kind="panel"'),
            "n_scalebars": txt.count('data-kind="scalebar"'),
            "n_legend_items": txt.count('data-kind="legend"') or txt.count('font-size="16"'),
            "n_evidence_refs": len(re.findall(r'data-evidence-id="[^"]+"', txt))}


# --- PDF ---------------------------------------------------------------
def _jpeg_dims(path):
    try:
        data = open(path, "rb").read()
    except OSError:
        return None, None, None
    if data[:2] != b"\xff\xd8":
        return None, None, None
    pos = 2
    while pos + 9 <= len(data):
        if data[pos] != 0xFF:
            pos += 1
            continue
        mk = data[pos + 1]
        if 0xC0 <= mk <= 0xCF and mk not in (0xC4, 0xC8, 0xCC):
            h = struct.unpack(">H", data[pos + 5:pos + 7])[0]
            w = struct.unpack(">H", data[pos + 7:pos + 9])[0]
            return w, h, data
        if mk in (0xD8, 0x01) or 0xD0 <= mk <= 0xD7:
            pos += 2
            continue
        if mk in (0xD9, 0xDA):
            break
        seg = struct.unpack(">H", data[pos + 2:pos + 4])[0]
        pos += 2 + seg
    return None, None, None


def render_pdf(model, out_path):
    c = model["canvas"]
    W, H = c["width_px"], c["height_px"]
    images = []
    content = []

    def esc(s):
        return pdf_escape(ascii_um(s))

    content.append("0.039 0.039 0.039 rg 0 0 %d %d re f" % (W, H))
    t = model["title"]
    content.append("1 1 1 rg BT /F1 %d Tf %g %g Td (%s) Tj ET"
                   % (t.get("size_px", 30), t["x"] - len(ascii_um(t["text"])) * 8, H - t["y"] - 12, esc(t["text"])))
    for p in model["panels"]:
        x, y, w, h = p["x"], p["y"], p["w"], p["h"]
        content.append("0.08 0.08 0.08 rg %g %g %g %g re f" % (x, y, w, h))
        content.append("0.23 0.23 0.23 RG 1 w %g %g %g %g re S" % (x, y, w, h))
        img = p["image"]
        disp = img.get("display") or {"x": x, "y": y, "w": w, "h": h}
        embedded = False
        if img.get("abs_path") and img.get("format") == "jpeg":
            jw, jh, jdata = _jpeg_dims(img["abs_path"])
            if jw and jh:
                num = 6 + len(images)
                images.append({"num": num, "w": jw, "h": jh, "data": jdata})
                content.append("q %g 0 0 %g %g %g cm /Im%d Do Q"
                               % (disp["w"], disp["h"], disp["x"], disp["y"], num))
                embedded = True
        if not embedded:
            content.append("BT /F1 13 Tf %g %g Td (%s) Tj ET"
                           % (x + w / 2 - len(ascii_um(img.get("ref") or "")) * 3.5,
                              y + h / 2, esc(img.get("ref") or "no image")))
        content.append("1 1 1 rg BT /F1 24 Tf %g %g Td (%s) Tj ET"
                       % (p["label_x"], H - p["label_y"], esc(p["label"])))
        if p["scale_bar"].get("computed"):
            sb = p["scale_bar"]
            content.append("1 1 1 rg %g %g %g %g re f" % (sb["x"], sb["y"], sb["length_px"], sb["thickness_px"]))
            content.append("BT /F1 15 Tf %g %g Td (%s um) Tj ET"
                           % (sb["x"] + sb["length_px"] - 46, H - (sb["y"] - 5), sb["length_um"]))
    if model.get("legend"):
        lg = model["legend"]
        x = lg["x"]
        yy = H - lg["y"] - 14
        for it in lg["items"]:
            r, g, b = _hex_color(it["color"])
            content.append("%g %g %g rg %g %g 16 16 re f" % (r / 255, g / 255, b / 255, x, yy))
            content.append("1 1 1 rg BT /F1 16 Tf %g %g Td (%s) Tj ET" % (x + 22, yy + 2, esc(it["label"])))
            x += 24 + 8 * max(4, len(it["label"])) + 24
    body = "\n".join(content)

    xobj_refs = " ".join("/Im%d %d 0 R" % (im["num"], im["num"]) for im in images)
    objs = [
        {"num": 1, "data": b"<< /Type /Catalog /Pages 2 0 R >>"},
        {"num": 2, "data": b"<< /Type /Pages /Kids [3 0 R] /Count 1 >>"},
        {"num": 3, "data": ("<< /Type /Page /Parent 2 0 R /MediaBox [0 0 %d %d] "
                            "/Resources << /Font << /F1 4 0 R >> /XObject << %s >> >> /Contents 5 0 R >>"
                            % (W, H, xobj_refs)).encode("latin-1", errors="replace")},
        {"num": 4, "data": b"<< /Type /Font /Subtype /Type1 /BaseFont /Helvetica /Encoding /WinAnsiEncoding >>"},
        {"num": 5, "stream": body.encode("latin-1", errors="replace")},
    ]
    for im in images:
        head = ("<< /Type /XObject /Subtype /Image /Width %d /Height %d /ColorSpace /DeviceRGB "
                "/BitsPerComponent 8 /Filter /DCTDecode /Length %d >>"
                % (im["w"], im["h"], len(im["data"]))).encode("latin-1", errors="replace")
        objs.append({"num": im["num"], "head": head, "stream": im["data"]})

    with open(out_path, "wb") as fh:
        fh.write(b"%PDF-1.4\n")
        offsets = []
        for o in sorted(objs, key=lambda z: z["num"]):
            offsets.append(fh.tell())
            if "head" in o:
                obj = (b"%d 0 obj\n" % o["num"] + o["head"] + b"\nstream\n"
                       + o["stream"] + b"\nendstream\nendobj\n")
            elif "stream" in o:
                hdr = b"<< /Length %d >>" % len(o["stream"])
                obj = (b"%d 0 obj\n" % o["num"] + hdr + b"\nstream\n"
                       + o["stream"] + b"\nendstream\nendobj\n")
            else:
                obj = b"%d 0 obj\n" % o["num"] + o["data"] + b"\nendobj\n"
            fh.write(obj)
        xref = fh.tell()
        fh.write(("xref\n0 %d\n0000000000 65535 f \n" % (len(objs) + 1)).encode("ascii"))
        for off in offsets:
            fh.write(("%010d 00000 n \n" % off).encode("ascii"))
        fh.write(("trailer\n<< /Size %d /Root 1 0 R >>\nstartxref\n%d\n%%%%EOF\n"
                  % (len(objs) + 1, xref)).encode("ascii"))
    return out_path


# --- PNG 降级光栅（纯标准库：zlib + 位图字体）--------------------------
FONT5X7 = {
    "A": ("01110", "10001", "10001", "11111", "10001", "10001", "10001"),
    "B": ("11110", "10001", "10001", "11110", "10001", "10001", "11110"),
    "C": ("01110", "10001", "10000", "10000", "10000", "10001", "01110"),
    "D": ("11100", "10010", "10001", "10001", "10001", "10010", "11100"),
    "E": ("11111", "10000", "10000", "11110", "10000", "10000", "11111"),
    "F": ("11111", "10000", "10000", "11110", "10000", "10000", "10000"),
    "G": ("01110", "10001", "10000", "10111", "10001", "10001", "01111"),
    "H": ("10001", "10001", "10001", "11111", "10001", "10001", "10001"),
    "I": ("11111", "00100", "00100", "00100", "00100", "00100", "11111"),
    "J": ("00111", "00010", "00010", "00010", "00010", "10010", "01100"),
    "K": ("10001", "10010", "10100", "11000", "10100", "10010", "10001"),
    "L": ("10000", "10000", "10000", "10000", "10000", "10000", "11111"),
    "M": ("10001", "11011", "10101", "10101", "10001", "10001", "10001"),
    "N": ("10001", "11001", "10101", "10011", "10001", "10001", "10001"),
    "O": ("01110", "10001", "10001", "10001", "10001", "10001", "01110"),
    "P": ("11110", "10001", "10001", "11110", "10000", "10000", "10000"),
    "Q": ("01110", "10001", "10001", "10001", "10101", "10010", "01101"),
    "R": ("11110", "10001", "10001", "11110", "10100", "10010", "10001"),
    "S": ("01111", "10000", "10000", "01110", "00001", "00001", "11110"),
    "T": ("11111", "00100", "00100", "00100", "00100", "00100", "00100"),
    "U": ("10001", "10001", "10001", "10001", "10001", "10001", "01110"),
    "V": ("10001", "10001", "10001", "10001", "10001", "01010", "00100"),
    "W": ("10001", "10001", "10001", "10101", "10101", "10101", "01010"),
    "X": ("10001", "10001", "01010", "00100", "01010", "10001", "10001"),
    "Y": ("10001", "10001", "01010", "00100", "00100", "00100", "00100"),
    "Z": ("11111", "00001", "00010", "00100", "01000", "10000", "11111"),
    "0": ("01110", "10001", "10011", "10101", "11001", "10001", "01110"),
    "1": ("00100", "01100", "00100", "00100", "00100", "00100", "01110"),
    "2": ("01110", "10001", "00001", "00010", "00100", "01000", "11111"),
    "3": ("11110", "00001", "00001", "01110", "00001", "00001", "11110"),
    "4": ("00010", "00110", "01010", "10010", "11111", "00010", "00010"),
    "5": ("11111", "10000", "10000", "11110", "00001", "00001", "11110"),
    "6": ("01110", "10000", "10000", "11110", "10001", "10001", "01110"),
    "7": ("11111", "00001", "00010", "00100", "01000", "01000", "01000"),
    "8": ("01110", "10001", "10001", "01110", "10001", "10001", "01110"),
    "9": ("01110", "10001", "10001", "01111", "00001", "00001", "01110"),
    " ": ("00000",) * 7,
    ".": ("00000", "00000", "00000", "00000", "00000", "01100", "01100"),
    "-": ("00000", "00000", "00000", "11111", "00000", "00000", "00000"),
    ":": ("00000", "01100", "01100", "00000", "01100", "01100", "00000"),
    "(": ("00010", "00100", "01000", "01000", "01000", "00100", "00010"),
    ")": ("01000", "00100", "00010", "00010", "00010", "00100", "01000"),
    "/": ("00001", "00010", "00010", "00100", "01000", "01000", "10000"),
    "+": ("00000", "00100", "00100", "11111", "00100", "00100", "00000"),
    "=": ("00000", "00000", "11111", "00000", "11111", "00000", "00000"),
    "%": ("11001", "11010", "00010", "00100", "01000", "01011", "10011"),
    ",": ("00000", "00000", "00000", "00000", "01100", "01100", "01000"),
    "?": ("01110", "10001", "00001", "00010", "00100", "00000", "00100"),
    "~": ("00000", "00000", "01010", "10101", "00000", "00000", "00000"),
    "_": ("00000", "00000", "00000", "00000", "00000", "00000", "11111"),
    "x": ("00000", "00000", "10001", "01010", "00100", "01010", "10001"),
    "u": ("00000", "00000", "10001", "10001", "10001", "10011", "01101"),
    "m": ("00000", "00000", "11010", "10101", "10101", "10101", "10101"),
}


def _hex_color(color):
    c = (color or "#ffffff").lstrip("#")
    if len(c) == 3:
        c = "".join(ch * 2 for ch in c)
    try:
        return int(c[0:2], 16), int(c[2:4], 16), int(c[4:6], 16)
    except Exception:
        return 255, 255, 255


def render_png_fallback(model, out_path):
    """纯标准库 PNG：面板框 + 比例尺 + 位图文字（非 ASCII 转写）。"""
    c = model["canvas"]
    W, H = c["width_px"], c["height_px"]
    buf = [bytearray(W * 4) for _ in range(H)]
    bg = _hex_color(c.get("background", "#0a0a0a"))
    for row in buf:
        for x in range(W):
            row[x * 4:x * 4 + 3] = bytes(bg)
            row[x * 4 + 3] = 255

    def fill_rect(x0, y0, w, h, color):
        r, g, b = _hex_color(color)
        for y in range(max(0, int(y0)), min(H, int(y0 + h))):
            row = buf[y]
            for x in range(max(0, int(x0)), min(W, int(x0 + w))):
                row[x * 4], row[x * 4 + 1], row[x * 4 + 2] = r, g, b

    def text(s, x, y, scale=1, color="#ffffff"):
        s = ascii_um(s).upper()
        for ch in s:
            pat = FONT5X7.get(ch)
            if pat is None:
                x += 6 * scale
                continue
            for ry, line in enumerate(pat):
                for rx, bit in enumerate(line):
                    if bit == "1":
                        fill_rect(x + rx * scale, y + ry * scale, scale, scale, color)
            x += 6 * scale

    for p in model["panels"]:
        x, y, w, h = p["x"], p["y"], p["w"], p["h"]
        fill_rect(x, y, w, h, "#151515")
        fill_rect(x, y, w, 1, "#3a3a3a")
        fill_rect(x, y + h - 1, w, 1, "#3a3a3a")
        fill_rect(x, y, 1, h, "#3a3a3a")
        fill_rect(x + w - 1, y, 1, h, "#3a3a3a")
        text(p["label"], p["label_x"], p["label_y"], 3)
        if p["scale_bar"].get("computed"):
            sb = p["scale_bar"]
            fill_rect(sb["x"], sb["y"], sb["length_px"], sb["thickness_px"], "#ffffff")
            text("%s UM" % sb["length_um"], sb["x"] + sb["length_px"] - 40, sb["y"] - 22, 2)
    if model.get("legend"):
        lg = model["legend"]
        text(" ".join(it["label"] for it in lg["items"]), lg["x"], lg["y"], 2)
    raw = b"".join(b"\x00" + bytes(row) for row in buf)
    _write_png(out_path, W, H, raw)


def _write_png(path, w, h, raw_rgba):
    def chunk(tag, data):
        return (struct.pack(">I", len(data)) + tag + data
                + struct.pack(">I", zlib.crc32(tag + data) & 0xFFFFFFFF))
    sig = b"\x89PNG\r\n\x1a\n"
    ihdr = struct.pack(">IIBBBBB", w, h, 8, 6, 0, 0, 0)
    with open(path, "wb") as fh:
        fh.write(sig + chunk(b"IHDR", ihdr)
                 + chunk(b"IDAT", zlib.compress(raw_rgba, 6)) + chunk(b"IEND", b""))
    return path


# ----------------------------------------------------------------------------
# 导出与校验
# ----------------------------------------------------------------------------
def export_svg(svg_path, out_dir, work, model):
    records = []
    os.makedirs(out_dir, exist_ok=True)
    os.makedirs(work, exist_ok=True)
    pdf_path = os.path.join(out_dir, "figure.pdf")
    render_pdf(model, pdf_path)
    records.append({"path": "figure.pdf", "format": "pdf", "tool": "pure-stdlib",
                    "note": "矢量导出，文字 Helvetica；µ 转写为 um", "ok": os.path.exists(pdf_path)})
    png_path = os.path.join(out_dir, "figure.png")
    ok = svg_to_png(svg_path, png_path)
    if not ok:
        render_png_fallback(model, png_path)
        records.append({"path": "figure.png", "format": "png", "tool": "pure-stdlib-rasterizer",
                        "note": "无外部光栅器，使用内置位图降级（面板/比例尺真实绘制，文字 5x7 位图，非 ASCII 转写）",
                        "ok": os.path.exists(png_path)})
    else:
        records.append({"path": "figure.png", "format": "png", "tool": "external",
                        "note": "外部光栅化 SVG", "ok": True})
    return records


# ----------------------------------------------------------------------------
# result.json 契约
# ----------------------------------------------------------------------------
def make_skeleton(scan, t0, contract=None):
    contract = contract or scan.get("output_contract") or {}
    res = {
        "case_id": scan.get("case_id", "unknown"),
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
        "change_log": [{"time": t0, "action": "scaffold", "detail": "落盘 partial 结果骨架"}],
        "runtime": {"started_at": t0, "case_keys": list((contract or {}).keys())},
        "intermediate_artifacts": {"plan": "/app/work/plan.json",
                                   "figure_model": "/app/work/figure_model.json",
                                   "evidence_map": "/app/work/evidence_map.json"},
    }
    ensure_contract_keys(res, contract)
    return res


def ensure_contract_keys(res, contract):
    """回填 output_contract 全部键：不改名、不删未知键，缺值给 null/[]。"""
    if not isinstance(contract, dict):
        return res
    for k, v in contract.items():
        if k in res:
            continue
        if isinstance(v, list):
            res[k] = []
        elif isinstance(v, dict):
            res[k] = {}
        else:
            res[k] = None
    return res


def merge_result(result_path, evidence, model, work):
    res = load_json(result_path, {})
    if not isinstance(res, dict):
        res = {}
    if evidence:
        res["evidence_map"] = evidence
    if model:
        res["intermediate_artifacts"] = {
            "plan": os.path.join(work, "plan.json"),
            "figure_model": os.path.join(work, "figure_model.json"),
            "evidence_map": os.path.join(work, "evidence_map.json"),
        }
        res["provenance"] = []
        for p in model.get("panels", []):
            res["provenance"].append({
                "element": p["id"], "kind": "panel",
                "evidence_id": (p.get("evidence_ids") or [None])[0],
                "source_ref": p["image"].get("ref", ""),
                "mapping": "panel label=%s channels=%s" % (p["label"], p["channels"]),
                "version": "v1", "confirmed": True})
        ev_by_id = {e.get("id"): e for e in (model.get("evidence_map") or [])}
        for p in model.get("panels", []):
            sb = p.get("scale_bar") or {}
            if sb.get("computed"):
                ev = ev_by_id.get(sb.get("evidence_id")) or {}
                res["provenance"].append({
                    "element": p["id"] + ".scale_bar", "kind": "scalebar",
                    "evidence_id": sb.get("evidence_id"),
                    "source_ref": ev.get("source_ref", ""),
                    "mapping": "length_um=%s length_px=%s display_scale=%s"
                               % (sb.get("length_um"), sb.get("length_px"), sb.get("display_scale")),
                    "version": "v1", "confirmed": True})
        res["uncertainty"] = (res.get("uncertainty") or []) + (model.get("uncertainty") or [])
        res["sources"] = []
        seen = set()
        for p in model.get("panels", []):
            ref = p["image"].get("ref")
            if ref and ref not in seen:
                seen.add(ref)
                res["sources"].append({"ref": ref, "path": p["image"].get("abs_path", ""),
                                       "locator": "panel %s" % p["label"], "used_for": "显微图像面板"})
    n_sb = sum(1 for p in model.get("panels", []) if (p.get("scale_bar") or {}).get("computed"))
    has_scale = (model or {}).get("scale", {}).get("pixel_size_um") is not None
    res["status"] = "complete" if (res.get("editable_source_files") and res.get("export_files") and has_scale) else "partial"
    res["change_log"] = (res.get("change_log") or []) + [
        {"time": now_iso(), "action": "merge",
         "detail": "合并 evidence_map(%d) / provenance(%d)；比例尺已计算 %d 条"
                   % (len(res.get("evidence_map", [])), len(res.get("provenance", [])), n_sb)}]
    save_json(result_path, res)
    return res


def validate_result(result_path, output_dir):
    issues, warns = [], []
    res = load_json(result_path)
    if not isinstance(res, dict):
        return ["result.json 缺失或不可解析"], warns
    for k in ("case_id", "status", "sources", "uncertainty", "change_log"):
        if k not in res:
            issues.append("result.json 缺字段 %s" % k)
    if not res.get("case_id"):
        warns.append("case_id 为空")
    for ev in res.get("evidence_map", []):
        if not ev.get("locator") or not ev.get("quote"):
            issues.append("evidence_map 缺 locator/quote: %s" % ev.get("id"))
    for f in res.get("export_files", []):
        p = os.path.join(output_dir, f.get("path", ""))
        if f.get("ok") and not os.path.exists(p):
            issues.append("导出件不存在: %s" % f.get("path"))
    svg = os.path.join(output_dir, "figure.svg")
    if os.path.exists(svg):
        try:
            import xml.etree.ElementTree as ET
            ET.parse(svg)
        except Exception as exc:
            issues.append("SVG 不可解析: %s" % exc)
    pdf = os.path.join(output_dir, "figure.pdf")
    if os.path.exists(pdf):
        with open(pdf, "rb") as fh:
            if fh.read(5) != b"%PDF-":
                issues.append("PDF 魔数错误")
    return issues, warns
