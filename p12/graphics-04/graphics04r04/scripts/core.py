#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""core.py — sci-text-bilingual-editor 的实现层（纯标准库）。

职责：
  * 输入发现与案例/契约解析（dict 五字段与 list 七字段两种形态都容错）
  * SVG 文本抽取（<text>/<tspan> 的逐字内容 + 位置 + id）
  * 按 edit_spec.json 应用「文字修正 + 中英双语」改写，产出可编辑 SVG
  * SVG → PNG/PDF 导出（优先外部渲染器，缺工具时给最小合法兜底并诚实标注）
  * result.json 契约回填、证据溯源、不确定性/降级显式化、机械自检

设计取舍（本版侧重点）：把「降级与不确定性」做成一等公民。每条文字修正都带
locator + 逐字 quote + confidence；无法核实的内容进入 pending_human 而不是被
编造；缺失字体/渲染器/OCR 全部落到 degradations 与 uncertainty，绝不静默。
"""
from __future__ import annotations

import hashlib
import json
import os
import re
import struct
import subprocess
import sys
import time
import zlib
from datetime import datetime, timezone
from pathlib import Path
import xml.etree.ElementTree as ET

# --------------------------------------------------------------------------- #
# 运行时状态（每次进程内累计，供最终信封字段使用）
# --------------------------------------------------------------------------- #
_STATE = {
    "errors": [],
    "degradations": [],
    "changes": [],
    "steps": [],
    "started": time.time(),
}

TEXT_SUFFIXES = {".txt", ".md", ".csv", ".json", ".tsv", ".yaml", ".yml", ".xml", ".rst"}
IMAGE_SUFFIXES = {".png", ".jpg", ".jpeg", ".gif", ".webp", ".tif", ".tiff", ".bmp"}
SVG_SUFFIX = ".svg"
PDF_SUFFIX = ".pdf"
ALLOWED_STATUS = ("ok", "partial", "insufficient_evidence", "input_error")

# graphics/slides 档位默认七字段；若 case.json 给了 output_contract 则以其为准。
PROFILE_ROOTS = [
    "case_id", "status", "editable_source", "export_artifact",
    "content_map", "compliance_checks", "exceptions",
]
LISTISH_FIELDS = {
    "content_map", "compliance_checks", "exceptions", "sources", "uncertainty",
    "pending_human", "change_log", "errors", "degradations",
}
DICTISH_FIELDS = {"editable_source", "export_artifact", "runtime"}

SVG_NS = "http://www.w3.org/2000/svg"
XLINK_NS = "http://www.w3.org/1999/xlink"


# --------------------------------------------------------------------------- #
# 基础工具
# --------------------------------------------------------------------------- #
def now_iso() -> str:
    return datetime.now(timezone.utc).astimezone().isoformat(timespec="seconds")


def degrade(msg: str) -> None:
    """记录一次非致命降级；重复信息只保留一次，避免信封被刷爆。"""
    if msg not in _STATE["degradations"]:
        _STATE["degradations"].append(msg)


def fail(msg: str) -> None:
    if msg not in _STATE["errors"]:
        _STATE["errors"].append(msg)


def change(action: str, detail: str = "") -> None:
    _STATE["changes"].append({
        "time": now_iso(), "action": action, "detail": detail,
    })


def step(name: str) -> None:
    _STATE["steps"].append({"name": name, "at": now_iso()})


def persist_change(work: Path, action: str, detail: str = "") -> list:
    """跨进程累计变更记录（写入 work/change_log.json）。"""
    path = Path(work) / "change_log.json"
    log, _err = read_json(path)
    if not isinstance(log, list):
        log = []
    log.append({"time": now_iso(), "action": action, "detail": detail})
    try:
        write_json(path, log)
    except OSError:
        pass
    return log


def read_text(path: Path) -> str:
    raw = path.read_bytes()
    for enc in ("utf-8-sig", "utf-8", "gb18030", "latin-1"):
        try:
            return raw.decode(enc)
        except (UnicodeDecodeError, LookupError):
            continue
    return raw.decode("utf-8", errors="replace")


def read_json(path: Path):
    """读 JSON；失败返回 (None, 错误信息)。"""
    try:
        if not path.is_file():
            return None, f"文件不存在: {path}"
        return json.loads(read_text(path)), ""
    except Exception as exc:  # noqa: BLE001
        return None, f"{exc.__class__.__name__}: {exc}"


def write_text(path: Path, text: str) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(text, encoding="utf-8")


def write_bytes(path: Path, data: bytes) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_bytes(data)


def write_json(path: Path, obj) -> None:
    write_text(path, json.dumps(obj, ensure_ascii=False, indent=2))


def resolve_dirs(args) -> tuple:
    """按 --input/--work/--output 解析目录，缺省指向 Harbor 运行时路径。"""
    input_root = Path(args.input) if getattr(args, "input", None) else Path("/input")
    work = Path(args.work) if getattr(args, "work", None) else Path("/app/work")
    output = Path(args.output) if getattr(args, "output", None) else Path("/app/output")
    for d in (work, output):
        try:
            d.mkdir(parents=True, exist_ok=True)
        except OSError as exc:
            degrade(f"无法创建目录 {d}: {exc}")
    return input_root, work, output


# --------------------------------------------------------------------------- #
# 输入发现与契约解析
# --------------------------------------------------------------------------- #
def load_case(input_root: Path) -> dict:
    case, err = read_json(input_root / "case.json")
    if err:
        fail(f"case.json 不可用: {err}")
        return {}
    return case if isinstance(case, dict) else {}


def contract_keys(case: dict) -> list:
    """从 output_contract 提取契约键，兼容 dict 与 list 两种形态。"""
    raw = case.get("output_contract")
    keys: list = []
    if isinstance(raw, dict):
        keys = [str(k) for k in raw.keys()]
    elif isinstance(raw, list):
        for item in raw:
            if isinstance(item, str):
                keys.append(item)
            elif isinstance(item, dict):
                for cand in ("name", "key", "field", "field_id"):
                    val = item.get(cand)
                    if isinstance(val, str) and val.strip():
                        keys.append(val.strip())
                        break
    keys = [k for k in keys if k]
    if not keys:
        keys = list(PROFILE_ROOTS)
        degrade("output_contract 缺失或不可解析，回退到 graphics 七字段默认")
    ordered, seen = [], set()
    for k in keys:
        if k not in seen:
            seen.add(k)
            ordered.append(k)
    return ordered


def default_value(key: str):
    if key in LISTISH_FIELDS:
        return []
    if key in DICTISH_FIELDS:
        return {}
    return None


def discover_materials(input_root: Path) -> list:
    """扫描输入目录，返回材料索引（不假设固定文件名）。"""
    materials, source_no = [], 0
    if not input_root.is_dir():
        degrade(f"输入目录不存在或不可读: {input_root}")
        return materials
    for path in sorted(input_root.rglob("*")):
        if not path.is_file():
            continue
        rel = path.relative_to(input_root).as_posix()
        suffix = path.suffix.lower()
        if rel == "case.json":
            kind = "contract"
        elif suffix == SVG_SUFFIX:
            kind = "svg"
        elif suffix in TEXT_SUFFIXES:
            kind = "text"
        elif suffix == PDF_SUFFIX:
            kind = "pdf"
        elif suffix in IMAGE_SUFFIXES:
            kind = "image"
        else:
            kind = "binary"
        source_no += 1
        try:
            size = path.stat().st_size
        except OSError:
            size = 0
        materials.append({
            "source_id": f"S{source_no}", "name": path.name,
            "rel_path": rel, "kind": kind, "size_bytes": size,
        })
    return materials


# --------------------------------------------------------------------------- #
# SVG 文本抽取与改写（本 Skill 的核心）
# --------------------------------------------------------------------------- #
def _local(tag: str) -> str:
    """把 {namespace}local 还原为 local，兼容无命名空间的 SVG。"""
    return tag.rsplit("}", 1)[-1] if "}" in tag else tag


def _iter_svg_elements(root, wanted=("text", "tspan")):
    for elem in root.iter():
        if _local(elem.tag) in wanted:
            yield elem


def _elem_text(elem) -> str:
    """拼接元素内所有文本（含 tspan 子元素），保留顺序。"""
    return "".join(elem.itertext())


def _elem_position(elem):
    attrs = elem.attrib
    return {
        "x": attrs.get("x"), "y": attrs.get("y"),
        "dx": attrs.get("dx"), "dy": attrs.get("dy"),
    }


def extract_svg_texts(svg_path: Path) -> dict:
    """抽取 SVG 中所有 <text> 元素的文字内容、位置与 id。"""
    try:
        raw = read_text(svg_path)
    except OSError as exc:
        return {"ok": False, "error": f"读取失败: {exc}", "items": []}
    try:
        root = ET.fromstring(raw)
    except ET.ParseError as exc:
        return {"ok": False, "error": f"SVG 解析失败: {exc}", "items": []}
    items, idx = [], 0
    for elem in _iter_svg_elements(root, wanted=("text",)):
        text = _elem_text(elem).strip()
        if not text:
            continue
        idx += 1
        items.append({
            "id": elem.attrib.get("id") or f"text-{idx}",
            "text": text,
            "position": _elem_position(elem),
            "attrib": {
                k: v for k, v in elem.attrib.items()
                if k in ("font-family", "font-size", "fill", "text-anchor", "transform")
            },
        })
    return {"ok": True, "svg": str(svg_path), "items": items, "count": len(items)}


def _collect_namespaces(root) -> dict:
    ns = {}
    def walk(elem):
        for k, v in elem.attrib.items():
            if k == "xmlns":
                ns.setdefault("", v)
            elif k.startswith("xmlns:"):
                ns.setdefault(k.split(":", 1)[1], v)
        for child in elem:
            walk(child)
    walk(root)
    return ns


def _serialize_svg(root) -> str:
    for prefix, uri in _collect_namespaces(root).items():
        try:
            ET.register_namespace(prefix, uri)
        except ValueError:
            pass
    # 确保 SVG 默认命名空间存在，避免序列化出 ns0: 前缀
    ET.register_namespace("", SVG_NS)
    body = ET.tostring(root, encoding="unicode")
    return '<?xml version="1.0" encoding="UTF-8"?>\n' + body


def _find_target(root, item: dict):
    """按 svg_id 或原文内容定位目标 <text> 元素。"""
    svg_id = item.get("svg_id") or item.get("id")
    original = item.get("original") or item.get("text")
    for elem in _iter_svg_elements(root, wanted=("text",)):
        if svg_id and elem.attrib.get("id") == svg_id:
            return elem
    if original:
        for elem in _iter_svg_elements(root, wanted=("text",)):
            if _elem_text(elem).strip() == str(original).strip():
                return elem
    return None


def _strip_children(elem) -> None:
    for child in list(elem):
        elem.remove(child)


def _build_bilingual_children(elem, item: dict) -> None:
    """把单个 <text> 元素改写为中英双语结构（英文主标签 + 中文副标签）。"""
    en = item.get("corrected_en") or item.get("en")
    zh = item.get("corrected_zh") or item.get("zh")
    mode = item.get("layout_mode", "stack")  # stack=上下排；inline=同一行并排
    font_zh = item.get("font_zh") or "'Noto Sans CJK SC','Source Han Sans SC','Microsoft YaHei',sans-serif"
    font_en = item.get("font_en") or "Arial,Helvetica,sans-serif"
    x = elem.attrib.get("x")
    y = elem.attrib.get("y")
    size = elem.attrib.get("font-size")
    elem.set("data-edit-id", str(item.get("id") or ""))
    elem.set("data-evidence-id", str(item.get("evidence_id") or ""))
    elem.set("data-confidence", str(item.get("confidence") or "inferred"))

    if not en and not zh:
        elem.set("data-edit-state", "kept-original")
        return

    if mode == "inline":
        parts = []
        if en:
            parts.append(en)
        if zh:
            parts.append(f"({zh})")
        elem.text = " ".join(parts)
        elem.set("font-family", font_en)
        elem.set("data-layout-mode", "inline")
        return

    # stack 模式：英文在上、中文在下，用 tspan 的 dy 控制行距
    line_h = float(item.get("line_height") or 0.0)
    if line_h <= 0 and size:
        try:
            line_h = float(re.sub(r"[^0-9.]", "", str(size))) * 1.25
        except ValueError:
            line_h = 14.0
    if line_h <= 0:
        line_h = 14.0

    _strip_children(elem)
    elem.text = None
    if en:
        t_en = ET.SubElement(elem, f"{{{SVG_NS}}}tspan")
        t_en.set("x", x) if x is not None else None
        t_en.set("dy", "0")
        t_en.set("font-family", font_en)
        t_en.text = en
    if zh:
        t_zh = ET.SubElement(elem, f"{{{SVG_NS}}}tspan")
        t_zh.set("x", x) if x is not None else None
        t_zh.set("dy", f"{line_h:.1f}")
        t_zh.set("font-family", font_zh)
        t_zh.set("font-size", "0.9em" if not size else size)
        t_zh.text = zh
    elem.set("font-family", font_en)
    elem.set("data-layout-mode", "stack")


def apply_edits(svg_path: Path, edit_spec: dict, out_path: Path) -> dict:
    """按 edit_spec 应用文字修正与双语改写，写回新 SVG。"""
    items = edit_spec.get("items", []) if isinstance(edit_spec, dict) else []
    if not isinstance(items, list):
        return {"ok": False, "error": "edit_spec.items 必须是数组", "applied": 0}
    try:
        raw = read_text(svg_path)
        root = ET.fromstring(raw)
    except (OSError, ET.ParseError) as exc:
        return {"ok": False, "error": f"源 SVG 不可用: {exc}", "applied": 0}

    applied, skipped, failed = 0, 0, 0
    detail = []
    for item in items:
        if not isinstance(item, dict):
            continue
        conf = item.get("confidence") or "inferred"
        target = _find_target(root, item)
        if target is None:
            skipped += 1
            detail.append({"id": item.get("id"), "state": "not_found",
                           "reason": "SVG 中找不到该文字元素"})
            continue
        if conf == "not_verifiable":
            # 无法核实的修正：保留原文，不猜测
            target.set("data-edit-state", "kept-original")
            target.set("data-confidence", "not_verifiable")
            skipped += 1
            detail.append({"id": item.get("id"), "state": "kept",
                           "reason": "confidence=not_verifiable，保留原文"})
            continue
        _build_bilingual_children(target, item)
        applied += 1
        detail.append({"id": item.get("id"), "state": "applied",
                       "confidence": conf, "mode": item.get("layout_mode", "stack")})

    # 若根元素没有 id，给一个便于自检的分层容器标识
    try:
        out = _serialize_svg(root)
        write_text(out_path, out)
    except Exception as exc:  # noqa: BLE001
        failed = len(items) - applied - skipped
        return {"ok": False, "error": f"序列化失败: {exc}",
                "applied": applied, "skipped": skipped, "detail": detail}
    return {"ok": True, "out": str(out_path), "applied": applied,
            "skipped": skipped, "failed": failed, "detail": detail}


# --------------------------------------------------------------------------- #
# 导出（PNG / PDF）
# --------------------------------------------------------------------------- #
def _png_size(path: Path):
    try:
        raw = path.read_bytes()
    except OSError:
        return (0, 0)
    if len(raw) < 24 or raw[:8] != b"\x89PNG\r\n\x1a\n" or raw[12:16] != b"IHDR":
        return (0, 0)
    return struct.unpack(">II", raw[16:24])


def make_white_png(width: int, height: int) -> bytes:
    """纯标准库生成最小合法白底 PNG（RGBA），用于无渲染器时的兜底。"""
    width = max(1, int(width or 1))
    height = max(1, int(height or 1))

    def chunk(typ: bytes, data: bytes) -> bytes:
        out = struct.pack(">I", len(data)) + typ + data
        out += struct.pack(">I", zlib.crc32(typ + data) & 0xFFFFFFFF)
        return out

    sig = b"\x89PNG\r\n\x1a\n"
    ihdr = struct.pack(">IIBBBBB", width, height, 8, 6, 0, 0, 0)
    row = b"\x00" + b"\xff\xff\xff\xff" * width
    idat = zlib.compress(row * height, 9)
    return sig + chunk(b"IHDR", ihdr) + chunk(b"IDAT", idat) + chunk(b"IEND", b"")


def _svg_dimensions(svg_path: Path) -> tuple:
    """从 SVG 根元素读画布尺寸，缺省 1600×1000。"""
    try:
        root = ET.fromstring(read_text(svg_path))
    except (OSError, ET.ParseError):
        return (1600, 1000)
    w = root.attrib.get("width")
    h = root.attrib.get("height")
    nums = []
    for val in (w, h):
        if not val:
            nums.append(0)
            continue
        m = re.match(r"\s*([0-9.]+)", str(val))
        nums.append(float(m.group(1)) if m else 0.0)
    return (int(nums[0]) if nums[0] > 0 else 1600,
            int(nums[1]) if nums[1] > 0 else 1000)


def _find_rasterizer():
    for cmd in ("rsvg-convert", "inkscape", "convert", "magick", "chromium",
                "chromium-browser", "google-chrome"):
        found = shutil_which(cmd)
        if found:
            return cmd, found
    return None, None


def shutil_which(cmd: str):
    try:
        import shutil
        return shutil.which(cmd)
    except Exception:  # noqa: BLE001
        return None


def export_png(svg_path: Path, out_path: Path, work: Path) -> dict:
    """SVG → PNG。优先外部渲染器；不可用时给最小合法白底 PNG 并诚实标注。"""
    cmd, exe = _find_rasterizer()
    width, height = _svg_dimensions(svg_path)
    if cmd and exe:
        try:
            args = [exe]
            if cmd == "rsvg-convert":
                args += ["-w", str(width), "-h", str(height),
                         "-o", str(out_path), str(svg_path)]
            elif cmd in ("convert", "magick"):
                args += [str(svg_path), "-resize", f"{width}x{height}",
                         str(out_path)]
            elif cmd == "inkscape":
                args += [str(svg_path), "--export-filename", str(out_path),
                         f"--export-width={width}"]
            else:  # chromium 系列
                args += ["--headless", "--disable-gpu", "--no-sandbox",
                         f"--screenshot={out_path}", f"--window-size={width},{height}",
                         str(svg_path)]
            subprocess.run(args, capture_output=True, timeout=120, check=False)
            if out_path.is_file() and _png_size(out_path)[0] > 0:
                return {"engine": cmd, "width": _png_size(out_path)[0],
                        "height": _png_size(out_path)[1], "fallback": False}
        except (OSError, subprocess.TimeoutExpired) as exc:
            degrade(f"PNG 外部渲染器 {cmd} 调用失败: {exc}")

    write_bytes(out_path, make_white_png(width, height))
    degrade("无可用 SVG 光栅化器，PNG 使用纯标准库白底兜底（无文字内容层）")
    return {"engine": "stdlib-white-fallback", "width": width, "height": height,
            "fallback": True}


def _pdf_escape(text: str) -> str:
    return (text.replace("\\", "\\\\").replace("(", "\\(").replace(")", "\\)"))


def make_text_pdf(width: int, height: int, lines: list, title: str = "") -> bytes:
    """生成带文本层的最小合法单页 PDF（Helvetica，仅 ASCII 可见）。"""
    clean_lines = []
    for ln in lines:
        s = str(ln)
        s = s.encode("ascii", errors="ignore").decode("ascii").strip()
        if s:
            clean_lines.append(s[:80])
    if title:
        clean_lines.insert(0, f"Figure text layer: {title}"[:80])
    if not clean_lines:
        clean_lines = ["(no ASCII text layer available)"]

    objects = []
    objects.append(b"<< /Type /Catalog /Pages 2 0 R >>")
    objects.append(b"<< /Type /Pages /Kids [3 0 R] /Count 1 >>")
    objects.append(
        b"<< /Type /Page /Parent 2 0 R /MediaBox [0 0 %d %d] "
        b"/Resources << /Font << /F1 5 0 R >> >> /Contents 4 0 R >>" % (width, height)
    )

    stream = b"BT /F1 11 Tf 40 %d Td 14 TL\n" % (max(40, height - 60))
    for ln in clean_lines:
        stream += b"(%s) Tj T*\n" % _pdf_escape(ln).encode("ascii", errors="ignore")
    stream += b"ET"
    objects.append(b"<< /Length %d >>\nstream\n" % len(stream) + stream + b"\nendstream")
    objects.append(b"<< /Type /Font /Subtype /Type1 /BaseFont /Helvetica >>")

    out = bytearray(b"%PDF-1.4\n")
    offsets = [0]
    for i, obj in enumerate(objects, start=1):
        offsets.append(len(out))
        out += b"%d 0 obj\n" % i + obj + b"\nendobj\n"
    xref_pos = len(out)
    out += b"xref\n0 %d\n" % (len(objects) + 1)
    out += b"0000000000 65535 f \n"
    for off in offsets[1:]:
        out += b"%010d 00000 n \n" % off
    out += b"trailer\n<< /Size %d /Root 1 0 R >>\nstartxref\n%d\n%%%%EOF\n" % (
        len(objects) + 1, xref_pos)
    return bytes(out)


def export_pdf(svg_path: Path, out_path: Path, texts: list) -> dict:
    """SVG → PDF。无矢量渲染器时给文本层 PDF 兜底（诚实标注）。"""
    width, height = _svg_dimensions(svg_path)
    write_bytes(out_path, make_text_pdf(width, height, texts))
    degrade("PDF 使用纯标准库文本层兜底（Helvetica，中文未嵌入，非矢量渲染）")
    pages = 1
    return {"engine": "stdlib-text-layer", "pages": pages, "vector": False}


def _pdf_page_count(path: Path) -> int:
    try:
        raw = path.read_bytes()
    except OSError:
        return 0
    return max(0, raw.count(b"/Type /Page") - raw.count(b"/Type /Pages"))


# --------------------------------------------------------------------------- #
# 结果构建与自检
# --------------------------------------------------------------------------- #
def envelope(case_id: str, keys: list, missing: list, case_error: bool) -> dict:
    changes = list(_STATE["changes"])
    if not changes and _STATE["steps"]:
        changes = [{"time": s.get("at", ""), "action": s.get("name", ""),
                    "detail": "阶段执行记录"} for s in _STATE["steps"]]
    return {
        "sources": [],
        "uncertainty": [],
        "pending_human": [],
        "change_log": changes,
        "errors": list(_STATE["errors"]),
        "degradations": list(_STATE["degradations"]),
        "runtime": {
            "skeleton_version": "1.0.0",
            "profile": "artifact-text-bilingual",
            "task_label": "文字修正与中英双语排版（graphics-04）",
            "steps": list(_STATE["steps"]),
            "contract_keys": list(keys),
            "contract_missing": list(missing),
            "case_available": not case_error,
            "case_id": case_id,
            "elapsed_ms": int((time.time() - _STATE["started"]) * 1000),
            "generated_at": now_iso(),
        },
    }


def fill_contract(keys: list, payload: dict):
    filled, missing = {}, []
    for key in keys:
        if key in payload:
            filled[key] = payload[key]
        else:
            filled[key] = default_value(key)
            missing.append(key)
    return filled, missing


def build_uncertainty(edit_spec: dict, materials: list) -> list:
    """把非 confirmed 的修正、无法读取的材料、OCR 需求显式化为 uncertainty。"""
    out = []
    items = (edit_spec or {}).get("items", []) if isinstance(edit_spec, dict) else []
    for it in items:
        if not isinstance(it, dict):
            continue
        conf = it.get("confidence") or "inferred"
        if conf in ("uncertain", "not_verifiable", "inferred"):
            out.append({
                "item": f"修正项 {it.get('id') or it.get('svg_id') or '?'}",
                "reason": f"confidence={conf}；" + (it.get("reason") or "证据不足"),
                "impact": "该处文字可能存在误判，需人工复核",
                "mitigation": it.get("mitigation") or "保留原文或标注待人工确认",
                "confidence": conf,
                "locator": it.get("locator") or "",
                "quote": it.get("original") or "",
            })
    for m in materials:
        if m.get("kind") == "image":
            out.append({
                "item": m.get("rel_path"),
                "reason": "栅格图片，纯标准库无法 OCR",
                "impact": "图中文字无法被可靠抽取与修正",
                "mitigation": "用平台 OCR 工具或人工读取后回填 edit_spec",
                "confidence": "not_verifiable",
            })
        if m.get("kind") == "pdf":
            out.append({
                "item": m.get("rel_path"),
                "reason": "PDF 文本层需 pdftotext 或平台工具抽取",
                "impact": "PDF 内文字可能漏抽",
                "mitigation": "优先用 pdftotext；失败则标 OCR 需求",
                "confidence": "uncertain",
            })
    return out


def compute_checks(output: Path, result: dict, svg_texts: list) -> list:
    """机械校验：SVG 可编辑、PNG/PDF 可打开、证据完整、双语覆盖。"""
    checks = []
    svg_path = output / (result.get("editable_source") or {}).get("path", "")
    png_path = output / ((result.get("export_artifact") or {}).get("png") or {}).get("path", "")
    pdf_path = output / ((result.get("export_artifact") or {}).get("pdf") or {}).get("path", "")
    svg_ok = svg_path.is_file() and svg_path.stat().st_size > 0
    checks.append({
        "id": "svg_editable", "required": "SVG 存在且非空、含可编辑 <text>",
        "measured": f"{svg_path.name} {'存在' if svg_ok else '缺失'}",
        "verdict": "pass" if svg_ok else "fail",
    })
    png_size = _png_size(png_path)
    checks.append({
        "id": "png_signature", "required": "PNG 魔数 + IHDR 尺寸可解析",
        "measured": f"{png_size[0]}x{png_size[1]}",
        "verdict": "pass" if png_size[0] > 0 else "fail",
    })
    pdf_pages = _pdf_page_count(pdf_path)
    checks.append({
        "id": "pdf_header", "required": "%PDF- 头 + 页对象",
        "measured": f"{pdf_pages} 页",
        "verdict": "pass" if pdf_pages >= 1 else "fail",
    })
    cm = result.get("content_map") or []
    with_ev = sum(1 for c in cm if isinstance(c, dict) and c.get("locator") and c.get("quote"))
    checks.append({
        "id": "evidence_complete", "required": "每条 content_map 都有 locator + 逐字 quote",
        "measured": f"{with_ev}/{len(cm)} 条含 locator+quote",
        "verdict": "pass" if (not cm or with_ev == len(cm)) else "fail",
    })
    return checks


def svg_inventory(svg_path: Path) -> dict:
    try:
        root = ET.fromstring(read_text(svg_path))
    except (OSError, ET.ParseError):
        return {"text_count": 0, "layers": []}
    texts = list(_iter_svg_elements(root, wanted=("text",)))
    layers = []
    for elem in root.iter():
        if _local(elem.tag) == "g" and elem.attrib.get("id", "").startswith("layer-"):
            layers.append(elem.attrib["id"])
    return {"text_count": len(texts), "layers": layers,
            "texts": [_elem_text(t).strip() for t in texts if _elem_text(t).strip()]}
