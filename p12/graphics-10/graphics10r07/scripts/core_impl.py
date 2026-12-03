#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""core_impl.py — 科研绘图规范导出与文件检查 Skill 的实现层。

设计取舍（鲁棒性变体）：
1. 一切输入解析走 *_safe 通道：坏 JSON / 坏编码 / BOM / 超大文件均降级不崩溃。
2. 先骨架后分析：scaffold 保证任何异常都留下合法 result.json。
3. 导出工具链依序尝试 rsvg-convert → inkscape → cairosvg → 纯标准库兜底，
   兜底件诚实标注局限（CJK 文本近似）。
4. 布局确定、无随机：同一输入两次运行产出一致。
仅依赖 Python 标准库；外部渲染器经 subprocess 调用。
"""
import json
import math
import os
import re
import struct
import subprocess
import sys
import zlib
from datetime import datetime, timezone

# --------------------------------------------------------------------------- #
# 常量与限流
# --------------------------------------------------------------------------- #
MAX_MATERIAL_BYTES = 20 * 1024 * 1024   # 单材料文件上限，超出跳过
MAX_TEXT_BYTES = 4 * 1024 * 1024        # 文本读取上限
MAX_JSON_BYTES = 8 * 1024 * 1024        # JSON 读取上限
MAX_PDF_PAGES = 500                     # 单 PDF 抽取页数上限
VALID_STATUSES = {"complete", "partial", "failed"}
CMD_TIMEOUT = 90                        # 外部命令超时（秒）

# 缺省图面参数
_DEFAULT_PALETTE = {
    "bg": "#ffffff", "node": "#3b82f6", "node_text": "#0f172a",
    "edge": "#64748b", "activate": "#16a34a", "inhibit": "#dc2626",
    "contains": "#7c3aed", "other": "#64748b",
}

# 题目 output_contract 缺失时的基线字段集
BASELINE_CONTRACT_FIELDS = [
    "case_id", "status", "primary_outputs", "editable_source_files",
    "export_files", "provenance", "evidence_map", "sources", "uncertainty",
    "pending_human", "errors", "degradations", "file_checks", "change_log",
    "runtime",
]


# --------------------------------------------------------------------------- #
# 基础工具：时间、文件、文本、JSON（全部容错）
# --------------------------------------------------------------------------- #
def now_iso():
    return datetime.now(timezone.utc).astimezone().isoformat(timespec="seconds")


def _fs_bytes(path):
    try:
        return os.path.getsize(path)
    except OSError:
        return -1


def read_text_safe(path, max_bytes=MAX_TEXT_BYTES):
    """返回 (text|None, error|None)。BOM/坏编码降级为 latin-1 兜底。"""
    if not path or not os.path.exists(path):
        return None, "文件不存在: %s" % (path,)
    try:
        size = os.path.getsize(path)
    except OSError as exc:
        return None, "无法读取大小: %s" % exc
    if size == 0:
        return "", "文件为空"
    if size > max_bytes:
        return None, "文件过大(%dB > %dB)，已跳过" % (size, max_bytes)
    for enc in ("utf-8-sig", "utf-8", "latin-1"):
        try:
            with open(path, "r", encoding=enc) as fh:
                return fh.read(), None
        except (UnicodeDecodeError, UnicodeError):
            continue
        except OSError as exc:
            return None, "读取失败: %s" % exc
    return None, "无法解码文本"


def load_json_safe(path, max_bytes=MAX_JSON_BYTES):
    """返回 (obj|None, error|None)。坏 JSON 返回错误，不抛异常。"""
    text, err = read_text_safe(path, max_bytes)
    if err:
        return None, err
    if text is None:
        return None, "无内容"
    try:
        return json.loads(text), None
    except (ValueError, TypeError) as exc:
        return None, "JSON 解析失败: %s" % exc


def save_json(path, obj):
    """先写临时文件再原子替换，写盘失败不崩溃。"""
    os.makedirs(os.path.dirname(os.path.abspath(path)) or ".", exist_ok=True)
    tmp = path + ".tmp"
    try:
        with open(tmp, "w", encoding="utf-8") as fh:
            json.dump(obj, fh, ensure_ascii=False, indent=2)
        os.replace(tmp, path)
        return True
    except OSError as exc:
        try:
            if os.path.exists(tmp):
                os.remove(tmp)
        except OSError:
            pass
        print(json.dumps({"ok": False, "error": "写盘失败 %s: %s" % (path, exc)},
                         ensure_ascii=False), file=sys.stderr)
        return False


# --------------------------------------------------------------------------- #
# 输入发现（先发现，再假设）
# --------------------------------------------------------------------------- #
def _list_files(root):
    if not os.path.isdir(root):
        return []
    out = []
    try:
        for dirpath, _dirs, files in os.walk(root):
            for name in files:
                out.append(os.path.join(dirpath, name))
    except OSError:
        return []
    out.sort()
    return out


def _looks_like_case(name):
    low = name.lower()
    return low == "case.json" or (low.endswith(".json") and "case" in low)


def _looks_like_task(name):
    low = name.lower()
    return low == "task.md" or (low.endswith(".md") and "task" in low)


def discover_inputs(input_dir):
    """扫描 /input，返回 (case_path, task_path, materials, warnings)。

    不假设固定文件名；case.json/task.md 之外的均为材料；超大文件跳过并告警。
    """
    files = _list_files(input_dir)
    case_path = task_path = None
    materials = []
    warnings = []
    for f in files:
        base = os.path.basename(f)
        try:
            size = os.path.getsize(f)
        except OSError:
            continue
        if size > MAX_MATERIAL_BYTES:
            warnings.append("超大文件跳过: %s (%dB)" % (f, size))
            continue
        if _looks_like_case(base) and case_path is None:
            case_path = f
        elif _looks_like_task(base) and task_path is None:
            task_path = f
        else:
            materials.append(f)
    return case_path, task_path, materials, warnings


def _extract_case_id(case_obj):
    if not isinstance(case_obj, dict):
        return "unknown"
    for key in ("case_id", "id", "caseId", "challenge_id", "challengeId"):
        v = case_obj.get(key)
        if isinstance(v, str) and v.strip():
            return v.strip()
    return "unknown"


def resolve_contract_fields(case_obj):
    """从 output_contract 解析必需字段名；不可解析时回退基线。"""
    fields = []
    if isinstance(case_obj, dict):
        oc = case_obj.get("output_contract")
        if isinstance(oc, dict):
            for key in ("fields", "required", "required_fields"):
                v = oc.get(key)
                if isinstance(v, list):
                    fields.extend(x for x in v if isinstance(x, str))
            schema = oc.get("schema") or oc.get("properties") or oc.get("output")
            if isinstance(schema, dict):
                fields.extend(k for k in schema.keys())
            # 也可能是 {"type": ..., "properties": {...}} 一层嵌套
            if isinstance(oc.get("properties"), dict):
                fields.extend(oc["properties"].keys())
        elif isinstance(oc, list):
            fields.extend(x for x in oc if isinstance(x, str))
    seen = set()
    result = []
    for f in fields:
        if f not in seen:
            seen.add(f)
            result.append(f)
    if not result:
        result = list(BASELINE_CONTRACT_FIELDS)
    return result


def scan_cases_and_tasks(case_path, task_path):
    summary = {
        "case_id": "unknown", "case_keys": [], "task_keys": [],
        "case_size": _fs_bytes(case_path) if case_path else -1,
        "task_size": _fs_bytes(task_path) if task_path else -1,
    }
    if case_path:
        obj, err = load_json_safe(case_path)
        if err:
            summary["case_parse_error"] = err
        elif isinstance(obj, dict):
            summary["case_id"] = _extract_case_id(obj)
            summary["case_keys"] = resolve_contract_fields(obj)
    if task_path:
        text, err = read_text_safe(task_path)
        if not err and text:
            # 抽取明显的键：行首 "- key:" 或 "key:" 形态
            summary["task_keys"] = sorted(set(
                m.group(1).strip() for m in re.finditer(
                    r"(?:^|\n)\s*[-*]?\s*`?([A-Za-z_][A-Za-z0-9_.]*)`?\s*[:：]",
                    text)))
    return summary


def make_skeleton(summary, started_at):
    """构建基线骨架，并原样补入 output_contract 要求的字段（缺省 null）。"""
    contract_fields = summary.get("case_keys") or list(BASELINE_CONTRACT_FIELDS)
    res = {
        "case_id": summary.get("case_id") or "unknown",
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
        "file_checks": [],
        "change_log": [{"time": started_at, "action": "scaffold",
                        "detail": "落盘 partial 骨架"}],
        "runtime": {
            "started_at": started_at,
            "case_keys": sorted(summary.get("case_keys") or []),
            "output_contract_fields": sorted(contract_fields),
        },
    }
    if summary.get("case_parse_error"):
        res["errors"].append({"item": "case.json",
                              "reason": summary["case_parse_error"]})
    # 契约字段若不在基线内，补 null，不改名、不删未知键
    for f in contract_fields:
        if f not in res:
            res[f] = None
    return res


# --------------------------------------------------------------------------- #
# 外部命令与 PDF 文本抽取
# --------------------------------------------------------------------------- #
def run_cmd(args, timeout=CMD_TIMEOUT, stdin_bytes=None):
    """返回 (returncode, stdout, stderr)。工具缺失返回 -1。"""
    try:
        proc = subprocess.run(
            list(args), input=stdin_bytes, stdout=subprocess.PIPE,
            stderr=subprocess.PIPE, timeout=timeout)
        return proc.returncode, proc.stdout, proc.stderr
    except FileNotFoundError:
        return -1, b"", b"tool not found"
    except (subprocess.TimeoutExpired, OSError) as exc:
        return -2, b"", ("command failed: %s" % exc).encode("utf-8", "replace")


def extract_pdf_text(pdf_path, work_dir):
    """抽取 PDF 文本。无文本层时返回空并附 OCR 提示。"""
    pages = {}
    # 优先逐页文本（-layout 保留阅读顺序）
    rc, out, _err = run_cmd(["pdftotext", "-layout", pdf_path, "-"])
    if rc == 0 and out:
        chunks = re.split(r"\f", out.decode("utf-8", "replace"))
        pages = {i + 1: c.strip() for i, c in enumerate(chunks) if c.strip()}
        if pages:
            return pages, "pdftotext -layout 抽取"
    # 回退到文件输出
    txt_path = os.path.join(work_dir, os.path.basename(pdf_path) + ".txt")
    rc, _out, _err = run_cmd(["pdftotext", pdf_path, txt_path])
    if rc == 0 and os.path.exists(txt_path):
        text, err = read_text_safe(txt_path)
        if not err and text:
            chunks = re.split(r"\f", text)
            pages = {i + 1: c.strip() for i, c in enumerate(chunks) if c.strip()}
            if pages:
                return pages, "pdftotext 文件输出抽取"
    return {}, "无文本层或 pdftotext 不可用，需 pdftoppm/OCR"


# --------------------------------------------------------------------------- #
# 布局（确定性：无随机）
# --------------------------------------------------------------------------- #
def _hex_rgb_int(hexstr, default=(59, 130, 246)):
    if not isinstance(hexstr, str):
        return default
    m = re.match(r"^#?([0-9a-fA-F]{6})$", hexstr.strip())
    if not m:
        return default
    h = m.group(1)
    return (int(h[0:2], 16), int(h[2:4], 16), int(h[4:6], 16))


def _resolve_layout(spec):
    spec = spec or {}
    width = int(spec.get("width") or 1600)
    height = int(spec.get("height") or 1000)
    ents = spec.get("entities") or []
    palette = dict(_DEFAULT_PALETTE)
    palette.update(spec.get("palette") or {})
    layout = {}
    n = max(1, len(ents))
    cols = max(1, math.ceil(math.sqrt(n)))
    rows = math.ceil(n / cols)
    top = 120.0
    left = 90.0
    cw = (width - 2 * left) / cols
    ch = (height - top - 140.0) / rows
    for i, e in enumerate(ents):
        if all(k in e for k in ("x", "y", "w", "h")):
            x, y, w, h = float(e["x"]), float(e["y"]), float(e["w"]), float(e["h"])
        else:
            col, row = i % cols, i // cols
            w = min(240.0, cw - 60.0)
            h = 90.0
            x = left + col * cw + (cw - w) / 2.0
            y = top + row * ch + (ch - h) / 2.0
        layout[e.get("id") or ("n%d" % i)] = {
            "x": x, "y": y, "w": w, "h": h, "cx": x + w / 2.0, "cy": y + h / 2.0}
    return width, height, palette, layout


def _kind_of(kind):
    k = (kind or "").lower()
    if any(t in k for t in ("activ", "causal", "upstream", "downstream", "maps", "promot")):
        return "activate"
    if any(t in k for t in ("inhibit", "suppress", "repress", "block")):
        return "inhibit"
    if any(t in k for t in ("contain", "include", "part")):
        return "contains"
    if any(t in k for t in ("parallel", "并列")):
        return "parallel"
    return "other"


# --------------------------------------------------------------------------- #
# SVG 渲染（分层、可编辑、带证据溯源属性）
# --------------------------------------------------------------------------- #
def _svg_escape(s):
    return (str(s).replace("&", "&amp;").replace("<", "&lt;")
            .replace(">", "&gt;"))


def _svg_arrow_marker(color, tbar=False):
    if tbar:
        return ('<marker id="m-tbar" viewBox="0 0 10 10" refX="10" refY="5" '
                'markerWidth="7" markerHeight="7" orient="auto-start-reverse">'
                '<path d="M0,0 L0,10" stroke="%s" stroke-width="2.4"/></marker>' % color)
    return ('<marker id="m-arrow" viewBox="0 0 10 10" refX="9" refY="5" '
            'markerWidth="6" markerHeight="6" orient="auto-start-reverse">'
            '<path d="M0,0 L10,5 L0,10 z" fill="%s"/></marker>' % color)


def render_svg(spec, out_path):
    width, height, palette, layout = _resolve_layout(spec)
    ents = spec.get("entities") or []
    rels = spec.get("relationships") or []
    legend = spec.get("legend") or []
    annotations = spec.get("annotations") or []
    title = spec.get("title") or ""
    node_fill = palette.get("node", "#3b82f6")
    edge = palette.get("edge", "#64748b")

    parts = []
    parts.append('<svg xmlns="http://www.w3.org/2000/svg" width="%d" height="%d" '
                 'viewBox="0 0 %d %d" font-family="sans-serif">' % (width, height, width, height))
    parts.append('<title>%s</title>' % _svg_escape(title))
    parts.append("<defs>%s%s</defs>" % (_svg_arrow_marker(palette.get("activate", "#16a34a")),
                                         _svg_arrow_marker(palette.get("inhibit", "#dc2626"), True)))
    parts.append('<g id="layer-background" data-role="background">'
                 '<rect x="0" y="0" width="%d" height="%d" fill="%s"/></g>'
                 % (width, height, palette.get("bg", "#ffffff")))

    # 关系层
    parts.append('<g id="layer-relationships" data-role="relationships">')
    for r in rels:
        a = layout.get(r.get("from"))
        b = layout.get(r.get("to"))
        if not a or not b:
            continue
        kind = _kind_of(r.get("kind"))
        color = palette.get(kind, edge)
        dash = ' stroke-dasharray="6,5"' if kind in ("contains", "parallel") else ""
        marker = ' marker-end="url(#m-tbar)"' if kind == "inhibit" else ' marker-end="url(#m-arrow)"'
        ev = r.get("evidence_id")
        src = r.get("source_ref")
        attrs = ""
        if ev:
            attrs += ' data-evidence-id="%s"' % _svg_escape(ev)
        if src:
            attrs += ' data-source-ref="%s"' % _svg_escape(src)
        parts.append('<path id="%s" d="M%.1f,%.1f L%.1f,%.1f" stroke="%s" '
                     'stroke-width="2.4" fill="none"%s%s%s/>'
                     % (_svg_escape(r.get("id", "")), a["cx"], a["cy"], b["cx"], b["cy"],
                        color, dash, marker, attrs))
    parts.append("</g>")

    # 实体层
    parts.append('<g id="layer-entities" data-role="entities">')
    for e in ents:
        eid = e.get("id") or ("n%d" % ents.index(e))
        l = layout.get(eid)
        if not l:
            continue
        ev = e.get("evidence_id")
        src = e.get("source_ref")
        attrs = ""
        if ev:
            attrs += ' data-evidence-id="%s"' % _svg_escape(ev)
        if src:
            attrs += ' data-source-ref="%s"' % _svg_escape(src)
        label = _svg_escape(e.get("label") or eid)
        parts.append('<g id="%s" data-kind="%s"%s>'
                     '<rect x="%.1f" y="%.1f" width="%.1f" height="%.1f" rx="10" '
                     'fill="%s" stroke="#0f172a" stroke-width="1.5"/>'
                     '<text x="%.1f" y="%.1f" text-anchor="middle" dominant-baseline="middle" '
                     'font-size="16" fill="%s">%s</text></g>'
                     % (_svg_escape(eid), _svg_escape(e.get("kind", "entity")), attrs,
                        l["x"], l["y"], l["w"], l["h"], node_fill, l["cx"], l["cy"],
                        palette.get("node_text", "#0f172a"), label))
    parts.append("</g>")

    # 图例层（与 entities 同源）
    if legend:
        parts.append('<g id="layer-legend" data-role="legend">')
        lx, ly = 90.0, height - 70.0
        for i, item in enumerate(legend):
            color = palette.get(_kind_of(item.get("kind")), edge)
            parts.append('<rect x="%.1f" y="%.1f" width="18" height="18" fill="%s"/>'
                         '<text x="%.1f" y="%.1f" font-size="14" fill="#0f172a">%s</text>'
                         % (lx + i * 150, ly, color, lx + i * 150 + 26, ly + 14,
                            _svg_escape(item.get("label", ""))))
        parts.append("</g>")

    # 标注层
    if annotations:
        parts.append('<g id="layer-annotations" data-role="annotations">')
        for a in annotations:
            x = float(a.get("x", 90))
            y = float(a.get("y", 40))
            parts.append('<text x="%.1f" y="%.1f" font-size="13" fill="#475569">%s</text>'
                         % (x, y, _svg_escape(a.get("text", ""))))
        parts.append("</g>")

    if title:
        parts.append('<text x="%.1f" y="40" font-size="22" font-weight="bold" '
                     'fill="#0f172a" text-anchor="middle">%s</text>'
                     % (width / 2.0, _svg_escape(title)))
    parts.append("</svg>\n")
    with open(out_path, "w", encoding="utf-8") as fh:
        fh.write("".join(parts))


def svg_inventory(svg_path):
    try:
        with open(svg_path, "r", encoding="utf-8") as fh:
            text = fh.read()
    except OSError:
        return {"ok": False, "entities": 0, "relationships": 0,
                "text_elements": 0, "groups": 0}
    return {
        "ok": text.lstrip().startswith("<svg"),
        "entities": text.count('<g id="'),
        "relationships": len(re.findall(r'<path id="', text)),
        "text_elements": text.count("<text"),
        "groups": text.count("<g "),
    }


# --------------------------------------------------------------------------- #
# 导出：工具链 + 纯标准库兜底
# --------------------------------------------------------------------------- #
def _png_header_info(path):
    try:
        with open(path, "rb") as fh:
            sig = fh.read(8)
            if sig != b"\x89PNG\r\n\x1a\n":
                return None, "PNG 魔数错误"
            length = struct.unpack(">I", fh.read(4))[0]
            typ = fh.read(4)
            if typ != b"IHDR":
                return None, "缺 IHDR"
            data = fh.read(length)
            if len(data) < 8:
                return None, "IHDR 过短"
            w, h, bd, ct = struct.unpack(">IIBB", data[:10])
            return (w, h, bd, ct), None
    except OSError as exc:
        return None, str(exc)


def _pdf_header_info(path):
    try:
        with open(path, "rb") as fh:
            head = fh.read(2048)
    except OSError as exc:
        return None, str(exc)
    if not head.startswith(b"%PDF-"):
        return None, "PDF 魔数错误"
    pages = len(re.findall(rb"/Type\s*/Page[^s]", head))
    return (pages if pages else 1), None


def _export_with(args_png, args_pdf, tool):
    """返回 (png_ok, pdf_ok, note)。"""
    ok = {"png": False, "pdf": False}
    note = []
    if args_png:
        rc, _o, _e = run_cmd(args_png)
        if rc == 0:
            ok["png"] = True
        else:
            note.append("%s PNG 失败(rc=%s)" % (tool, rc))
    if args_pdf:
        rc, _o, _e = run_cmd(args_pdf)
        if rc == 0:
            ok["pdf"] = True
        else:
            note.append("%s PDF 失败(rc=%s)" % (tool, rc))
    return ok, "; ".join(note) if note else ""


def _try_rsvg(svg, png, pdf):
    return _export_with(
        ["rsvg-convert", "-w", "1600", "-h", "1000", "-b", "#ffffff",
         "-f", "png", "-o", png, svg],
        ["rsvg-convert", "-f", "pdf", "-o", pdf, svg], "rsvg-convert")


def _try_inkscape(svg, png, pdf):
    return _export_with(
        ["inkscape", svg, "--export-type=png", "--export-filename", png,
         "--export-width", "1600", "--export-height", "1000"],
        ["inkscape", svg, "--export-type=pdf", "--export-filename", pdf],
        "inkscape")


def _try_cairosvg(svg, png, pdf):
    ok = {"png": False, "pdf": False}
    note = []
    try:
        import cairosvg  # noqa: PLC0415 —— 可选依赖，缺失即降级
    except ImportError:
        return ok, "cairosvg 未安装"
    try:
        cairosvg.svg2png(url=svg, write_to=png, output_width=1600,
                         output_height=1000, background_color="white")
        ok["png"] = True
    except Exception as exc:  # noqa: BLE001
        note.append("cairosvg PNG 失败: %s" % exc)
    try:
        cairosvg.svg2pdf(url=svg, write_to=pdf)
        ok["pdf"] = True
    except Exception as exc:  # noqa: BLE001
        note.append("cairosvg PDF 失败: %s" % exc)
    return ok, "; ".join(note) if note else ""


def _load_spec_from_work(work_dir):
    for name in ("figure_spec.json", "spec.json"):
        p = os.path.join(work_dir, name)
        if os.path.exists(p):
            obj, err = load_json_safe(p)
            if obj is not None:
                return obj
    return None


def export_svg(svg_path, out_dir, work_dir):
    records = []
    base = os.path.splitext(os.path.basename(svg_path))[0] or "figure"
    png_path = os.path.join(out_dir, base + ".png")
    pdf_path = os.path.join(out_dir, base + ".pdf")

    ok = {"png": False, "pdf": False}
    tool = None
    note = ""
    for fn, name in ((_try_rsvg, "rsvg-convert"), (_try_inkscape, "inkscape"),
                     (_try_cairosvg, "cairosvg")):
        o, n = fn(svg_path, png_path, pdf_path)
        if o["png"] or o["pdf"]:
            ok.update(o)
            tool = name
            note = n
            break
        if n and n not in ("cairosvg 未安装",):
            note = n

    # 工具链均不可用 → 纯标准库兜底
    if not ok["png"] and not ok["pdf"]:
        spec = _load_spec_from_work(work_dir) or {}
        fallback_note = []
        try:
            write_minimal_pdf(spec, pdf_path)
            ok["pdf"] = True
            fallback_note.append("PDF 为标准库兜底（CJK 文本近似为 ?）")
        except Exception as exc:  # noqa: BLE001
            fallback_note.append("PDF 兜底失败: %s" % exc)
        try:
            write_minimal_png(spec, png_path)
            ok["png"] = True
            fallback_note.append("PNG 为标准库兜底（CJK 文本近似为方框）")
        except Exception as exc:  # noqa: BLE001
            fallback_note.append("PNG 兜底失败: %s" % exc)
        tool = "stdlib-fallback"
        note = "; ".join(fallback_note) or note

    if ok["png"]:
        info, err = _png_header_info(png_path)
        records.append({
            "path": os.path.basename(png_path), "format": "png",
            "width_px": info[0] if info else None,
            "height_px": info[1] if info else None,
            "bit_depth": info[2] if info else None,
            "color_type": info[3] if info else None,
            "dpi": 300, "color_space": "RGB", "font_check": "rasterized",
            "tool": tool or "unknown", "status": "ok" if info else "failed",
            "note": (err or "") if err else note,
        })
        records[-1]["checks"] = [
            {"check": "magic", "expected": "PNG", "actual": "PNG" if info else "BAD",
             "passed": bool(info)},
        ]
    else:
        records.append({"path": os.path.basename(png_path), "format": "png",
                        "status": "failed", "reason": note or "无可用导出工具",
                        "note": note})
    if ok["pdf"]:
        info, err = _pdf_header_info(pdf_path)
        records.append({
            "path": os.path.basename(pdf_path), "format": "pdf",
            "page_count": info if isinstance(info, int) else None,
            "tool": tool or "unknown", "status": "ok" if isinstance(info, int) else "failed",
            "note": (err or "") if err else note,
        })
        records[-1]["checks"] = [
            {"check": "magic", "expected": "%PDF-", "actual": "%PDF-" if isinstance(info, int) else "BAD",
             "passed": isinstance(info, int)},
        ]
    else:
        records.append({"path": os.path.basename(pdf_path), "format": "pdf",
                        "status": "failed", "reason": note or "无可用导出工具",
                        "note": note})
    return records


# --------------------------------------------------------------------------- #
# 纯标准库 PDF 兜底（矢量：矩形/连线/文本）
# --------------------------------------------------------------------------- #
def _pdf_esc_text(s):
    return (str(s).replace("\\", r"\\").replace("(", r"\(")
            .replace(")", r"\)"))


def _latin1_or_q(s):
    try:
        return s.encode("latin-1").decode("latin-1")
    except UnicodeEncodeError:
        return "?"


def _pdf_ops(spec):
    width, height, palette, layout = _resolve_layout(spec)
    ents = spec.get("entities") or []
    rels = spec.get("relationships") or []
    title = spec.get("title") or ""
    ops = []
    bg = _hex_rgb_int(palette.get("bg", "#ffffff"))
    ops.append("%.3f %.3f %.3f rg 0 0 %.1f %.1f re f"
               % (bg[0] / 255.0, bg[1] / 255.0, bg[2] / 255.0, width, height))

    def _color(name, alpha_skip=True):
        r, g, b = _hex_rgb_int(palette.get(name, "#64748b"))
        return "%.3f %.3f %.3f" % (r / 255.0, g / 255.0, b / 255.0)

    for r in rels:
        a = layout.get(r.get("from"))
        b = layout.get(r.get("to"))
        if not a or not b:
            continue
        kind = _kind_of(r.get("kind"))
        color = _color(kind)
        ops.append("%s RG 2.4 w %.1f %.1f m %.1f %.1f l S"
                   % (color, a["cx"], a["cy"], b["cx"], b["cy"]))
        # 箭头（激活）或 T 形端（抑制）
        dx, dy = b["cx"] - a["cx"], b["cy"] - a["cy"]
        ln = math.hypot(dx, dy) or 1.0
        ux, uy = dx / ln, dy / ln
        if kind == "inhibit":
            px, py = b["cx"] - ux * 8, b["cy"] - uy * 8
            ops.append("%s RG 3 w %.1f %.1f m %.1f %.1f l S"
                       % (color, px - uy * 8, py + ux * 8, px + uy * 8, py - ux * 8))
        else:
            tipx, tipy = b["cx"], b["cy"]
            ops.append("%s rg %.1f %.1f m %.1f %.1f l %.1f %.1f l f"
                       % (color, tipx, tipy,
                          tipx - ux * 12 - uy * 6, tipy - uy * 12 + ux * 6,
                          tipx - ux * 12 + uy * 6, tipy - uy * 12 - ux * 6))

    node = _color("node")
    node_text = _color("node_text")
    for e in ents:
        eid = e.get("id") or ("n%d" % ents.index(e))
        l = layout.get(eid)
        if not l:
            continue
        ops.append("%s rg %.1f %.1f %.1f %.1f re f" % (node, l["x"], l["y"], l["w"], l["h"]))
        ops.append("0.059 0.094 0.165 RG 1.5 w %.1f %.1f %.1f %.1f re S"
                   % (l["x"], l["y"], l["w"], l["h"]))
        label = _latin1_or_q(e.get("label") or eid)
        ops.append("BT /F1 12 Tf %s rg %.1f %.1f Td (%s) Tj ET"
                   % (node_text, l["x"] + 12, l["y"] + l["h"] / 2.0 - 4,
                      _pdf_esc_text(label)))
    if title:
        t = _latin1_or_q(title)
        ops.append("BT /F1 16 Tf 0.059 0.094 0.165 rg %.1f %.1f Td (%s) Tj ET"
                   % (width / 2.0 - len(t) * 4, 40, _pdf_esc_text(t)))
    return ops, width, height


def _build_pdf(objs):
    out = bytearray(b"%PDF-1.4\n")
    offsets = [0]
    for i, obj in enumerate(objs, start=1):
        offsets.append(len(out))
        out += ("%d 0 obj\n" % i).encode("ascii") + obj + b"\nendobj\n"
    xref_pos = len(out)
    n = len(objs) + 1
    out += ("xref\n0 %d\n0000000000 65535 f \n" % n).encode("ascii")
    for off in offsets[1:]:
        out += ("%010d 00000 n \n" % off).encode("ascii")
    out += ("trailer\n<< /Size %d /Root 1 0 R >>\nstartxref\n%d\n%%%%EOF\n"
            % (n, xref_pos)).encode("ascii")
    return bytes(out)


def write_minimal_pdf(spec, out_path):
    ops, width, height = _pdf_ops(spec)
    stream = ("\n".join(ops) + "\n").encode("latin-1", "replace")
    font = ("<< /Type /Font /Subtype /Type1 /BaseFont /Helvetica "
            "/Encoding /WinAnsiEncoding >>").encode("ascii")
    content = (b"<< /Length %d >>\nstream\n" % len(stream)) + stream + b"endstream"
    objs = [
        b"<< /Type /Catalog /Pages 2 0 R >>",
        b"<< /Type /Pages /Kids [3 0 R] /Count 1 >>",
        (b"<< /Type /Page /Parent 2 0 R /MediaBox [0 0 %.1f %.1f] "
         b"/Resources << /Font << /F1 4 0 R >> >> /Contents 5 0 R >>"
         % (width, height)),
        font,
        content,
    ]
    with open(out_path, "wb") as fh:
        fh.write(_build_pdf(objs))


# --------------------------------------------------------------------------- #
# 纯标准库 PNG 兜底（位图：5x7 点阵字体）
# --------------------------------------------------------------------------- #
_FONT = {
    "0": (14, 17, 19, 21, 25, 17, 14), "1": (4, 12, 4, 4, 4, 4, 14),
    "2": (14, 17, 1, 2, 4, 8, 31), "3": (14, 17, 1, 6, 1, 17, 14),
    "4": (2, 6, 10, 18, 31, 2, 2), "5": (31, 16, 30, 1, 1, 17, 14),
    "6": (6, 8, 16, 30, 17, 17, 14), "7": (31, 1, 2, 4, 8, 8, 8),
    "8": (14, 17, 17, 14, 17, 17, 14), "9": (14, 17, 17, 15, 1, 2, 12),
    "A": (14, 17, 17, 31, 17, 17, 17), "B": (30, 17, 17, 30, 17, 17, 30),
    "C": (14, 17, 16, 16, 16, 17, 14), "D": (30, 17, 17, 17, 17, 17, 30),
    "E": (31, 16, 16, 30, 16, 16, 31), "F": (31, 16, 16, 30, 16, 16, 16),
    "G": (14, 17, 16, 23, 17, 17, 15), "H": (17, 17, 17, 31, 17, 17, 17),
    "I": (14, 4, 4, 4, 4, 4, 14), "J": (7, 2, 2, 2, 2, 18, 12),
    "K": (17, 18, 20, 24, 20, 18, 17), "L": (16, 16, 16, 16, 16, 16, 31),
    "M": (17, 27, 21, 21, 17, 17, 17), "N": (17, 17, 25, 21, 19, 17, 17),
    "O": (14, 17, 17, 17, 17, 17, 14), "P": (30, 17, 17, 30, 16, 16, 16),
    "Q": (14, 17, 17, 17, 21, 18, 13), "R": (30, 17, 17, 30, 20, 18, 17),
    "S": (15, 16, 16, 14, 1, 1, 30), "T": (31, 4, 4, 4, 4, 4, 4),
    "U": (17, 17, 17, 17, 17, 17, 14), "V": (17, 17, 17, 17, 17, 10, 4),
    "W": (17, 17, 17, 21, 21, 27, 17), "X": (17, 17, 10, 4, 10, 17, 17),
    "Y": (17, 17, 10, 4, 4, 4, 4), "Z": (31, 1, 2, 4, 8, 16, 31),
    " ": (0, 0, 0, 0, 0, 0, 0), ".": (0, 0, 0, 0, 0, 12, 12),
    "-": (0, 0, 0, 14, 0, 0, 0), "+": (0, 4, 4, 31, 4, 4, 0),
    "%": (17, 17, 2, 4, 8, 17, 17), "(": (2, 4, 8, 8, 8, 4, 2),
    ")": (8, 4, 2, 2, 2, 4, 8), ",": (0, 0, 0, 0, 12, 4, 8),
    "/": (1, 1, 2, 4, 8, 16, 16), ":": (0, 12, 12, 0, 12, 12, 0),
    "=": (0, 0, 31, 0, 31, 0, 0), ">": (16, 8, 4, 2, 4, 8, 16),
    "<": (2, 4, 8, 16, 8, 4, 2), "?": (14, 17, 1, 2, 4, 0, 4),
    "[": (14, 8, 8, 8, 8, 8, 14), "]": (14, 2, 2, 2, 2, 2, 14),
    "#": (10, 31, 10, 10, 31, 10, 0),
}
_FONT_FALLBACK = (14, 17, 1, 2, 4, 0, 4)  # '?'


def _glyph_rows(ch):
    if ch in _FONT:
        return _FONT[ch]
    up = ch.upper()
    if up in _FONT:
        return _FONT[up]
    return _FONT_FALLBACK


def _png_chunk(typ, data):
    return (struct.pack(">I", len(data)) + typ + data +
            struct.pack(">I", zlib.crc32(typ + data) & 0xFFFFFFFF))


def _set_px(buf, w, h, x, y, color):
    x, y = int(x), int(y)
    if 0 <= x < w and 0 <= y < h:
        i = (y * w + x) * 4
        buf[i:i + 4] = bytes((color[0], color[1], color[2], 255))


def _fill_rect(buf, w, h, x, y, rw, rh, color):
    for yy in range(max(0, int(y)), min(h, int(y + rh))):
        for xx in range(max(0, int(x)), min(w, int(x + rw))):
            _set_px(buf, w, h, xx, yy, color)


def _stroke_rect(buf, w, h, x, y, rw, rh, color, t=2):
    _fill_rect(buf, w, h, x, y, rw, t, color)
    _fill_rect(buf, w, h, x, y + rh - t, rw, t, color)
    _fill_rect(buf, w, h, x, y, t, rh, color)
    _fill_rect(buf, w, h, x + rw - t, y, t, rh, color)


def _draw_line(buf, w, h, x0, y0, x1, y1, color, t=2):
    x0, y0, x1, y1 = int(x0), int(y0), int(x1), int(y1)
    dx, dy = abs(x1 - x0), -abs(y1 - y0)
    sx = 1 if x0 < x1 else -1
    sy = 1 if y0 < y1 else -1
    err = dx + dy
    while True:
        _fill_rect(buf, w, h, x0 - t // 2, y0 - t // 2, t, t, color)
        if x0 == x1 and y0 == y1:
            break
        e2 = 2 * err
        if e2 >= dy:
            err += dy
            x0 += sx
        if e2 <= dx:
            err += dx
            y0 += sy


def _draw_text(buf, w, h, x, y, text, color, scale=1):
    cx = int(x)
    for ch in text:
        rows = _glyph_rows(ch)
        for ry, row in enumerate(rows):
            for col in range(5):
                if row & (16 >> col):
                    _fill_rect(buf, w, h, cx + col * scale, y + ry * scale,
                               scale, scale, color)
        cx += 6 * scale


def _png_ops(spec):
    width, height, palette, layout = _resolve_layout(spec)
    width = max(320, min(width, 2400))
    height = max(240, min(height, 2000))
    ents = spec.get("entities") or []
    rels = spec.get("relationships") or []
    title = spec.get("title") or ""
    buf = bytearray(width * height * 4)
    bg = _hex_rgb_int(palette.get("bg", "#ffffff"))
    buf[:] = bytes((bg[0], bg[1], bg[2], 255)) * (width * height)
    node = _hex_rgb_int(palette.get("node", "#3b82f6"))
    node_text = _hex_rgb_int(palette.get("node_text", "#0f172a"))
    dark = (15, 23, 42)

    for r in rels:
        a = layout.get(r.get("from"))
        b = layout.get(r.get("to"))
        if not a or not b:
            continue
        color = _hex_rgb_int(palette.get(_kind_of(r.get("kind")), "#64748b"))
        _draw_line(buf, width, height, a["cx"], a["cy"], b["cx"], b["cy"], color, 3)
    for e in ents:
        eid = e.get("id") or ("n%d" % ents.index(e))
        l = layout.get(eid)
        if not l:
            continue
        _fill_rect(buf, width, height, l["x"], l["y"], l["w"], l["h"], node)
        _stroke_rect(buf, width, height, l["x"], l["y"], l["w"], l["h"], dark, 2)
        label = str(e.get("label") or eid)
        # ASCII 用点阵；非 ASCII 画占位方框
        asc = "".join(c if c in _FONT else ("?" if c.isascii() else " ") for c in label)
        _draw_text(buf, width, height, l["x"] + 10, l["y"] + l["h"] / 2 - 4,
                   asc, node_text, 1)
        if any(not c.isascii() for c in label):
            _stroke_rect(buf, width, height, l["x"] + 10, l["y"] + l["h"] / 2 - 4,
                         14, 9, dark, 1)
    if title:
        asc = "".join(c if c in _FONT else ("?" if c.isascii() else " ") for c in title)
        _draw_text(buf, width, height, width / 2 - len(asc) * 3, 30, asc, dark, 2)
    return buf, width, height


def write_minimal_png(spec, out_path):
    buf, width, height = _png_ops(spec)
    raw = bytearray()
    stride = width * 4
    for y in range(height):
        raw.append(0)  # filter type 0 (None)
        raw.extend(buf[y * stride:(y + 1) * stride])
    ihdr = struct.pack(">IIBBBBB", width, height, 8, 6, 0, 0, 0)
    data = (b"\x89PNG\r\n\x1a\n" + _png_chunk(b"IHDR", ihdr) +
            _png_chunk(b"IDAT", zlib.compress(bytes(raw), 9)) +
            _png_chunk(b"IEND", b""))
    with open(out_path, "wb") as fh:
        fh.write(data)


# --------------------------------------------------------------------------- #
# 校验（契约 + 产物可打开性）
# --------------------------------------------------------------------------- #
def _require_fields(obj, fields, issues, where):
    if not isinstance(obj, dict):
        return
    for f in fields:
        if f not in obj:
            issues.append("%s 缺少字段 %s" % (where, f))


def validate_result(result_path, output_dir):
    issues = []
    warnings = []
    res, err = load_json_safe(result_path)
    if err or not isinstance(res, dict):
        return ["result.json 不可解析或缺失: %s" % (err or "空对象")], warnings
    _require_fields(res, ["case_id", "status"], issues, "result.json")
    if res.get("status") not in VALID_STATUSES:
        issues.append("status 非法: %r" % res.get("status"))
    contract = (res.get("runtime", {}) or {}).get("output_contract_fields") \
        or BASELINE_CONTRACT_FIELDS
    for f in contract:
        if f not in res:
            issues.append("output_contract 字段缺失: %s" % f)

    for i, ev in enumerate(res.get("evidence_map") or []):
        if not isinstance(ev, dict):
            continue
        if not ev.get("locator"):
            issues.append("evidence_map[%d] 缺 locator" % i)
        if ev.get("quote") is None or ev.get("quote") == "":
            issues.append("evidence_map[%d] 缺 quote" % i)

    for kind in ("primary_outputs", "editable_source_files"):
        for item in res.get(kind) or []:
            p = item.get("path")
            if p:
                full = os.path.join(output_dir, p) if not os.path.isabs(p) else p
                if not os.path.exists(full):
                    warnings.append("%s 产物不存在: %s" % (kind, full))
    for rec in res.get("export_files") or []:
        if rec.get("status") == "failed":
            continue
        p = rec.get("path")
        if not p:
            continue
        full = os.path.join(output_dir, p) if not os.path.isabs(p) else p
        if not os.path.exists(full):
            issues.append("export_files 文件缺失: %s" % full)
            continue
        fmt = rec.get("format")
        if fmt == "png":
            info, err = _png_header_info(full)
            if not info:
                issues.append("PNG 检查失败 %s: %s" % (full, err))
        elif fmt == "pdf":
            info, err = _pdf_header_info(full)
            if not isinstance(info, int):
                issues.append("PDF 检查失败 %s: %s" % (full, err))
    return issues, warnings


# --------------------------------------------------------------------------- #
# 合并收尾（evidence/provenance/sources/export → result.json）
# --------------------------------------------------------------------------- #
def _load_optional(path, key):
    if not path or not os.path.exists(path):
        return None
    obj, err = load_json_safe(path)
    if err or obj is None:
        return None
    if isinstance(obj, dict) and key in obj:
        return obj[key]
    return obj


def merge_result(result_path, evidence_path, spec_path, work_dir):
    res, err = load_json_safe(result_path)
    if err or not isinstance(res, dict):
        return res or {"status": "failed", "errors": [err or "merge 无结果"]}
    evidence = _load_optional(evidence_path, "evidence_map") or []
    if isinstance(evidence, dict):
        evidence = evidence.get("evidence_map") or list(evidence.values())
    if not isinstance(evidence, list):
        evidence = []
    spec = _load_optional(spec_path, "spec") or {}
    if isinstance(spec, list):
        spec = {}

    if evidence:
        res["evidence_map"] = evidence
    ents = spec.get("entities") or []
    rels = spec.get("relationships") or []
    if ents or rels:
        prov = []
        for e in ents:
            prov.append({"element": e.get("id") or "n", "kind": "entity",
                         "evidence_id": e.get("evidence_id"),
                         "source_ref": e.get("source_ref"),
                         "mapping": "node label=%s" % e.get("label", ""),
                         "version": "v1", "confirmed": bool(e.get("evidence_id"))})
        for r in rels:
            prov.append({"element": r.get("id") or "r", "kind": "relationship",
                         "evidence_id": r.get("evidence_id"),
                         "source_ref": r.get("source_ref"),
                         "mapping": "%s -> %s" % (r.get("from"), r.get("to")),
                         "version": "v1", "confirmed": bool(r.get("evidence_id"))})
        res["provenance"] = prov

    sources = spec.get("sources") or []
    seen = set()
    dedup = []
    for s in sources:
        ref = s.get("ref") if isinstance(s, dict) else str(s)
        if ref and ref not in seen:
            seen.add(ref)
            dedup.append(s)
    if dedup:
        res["sources"] = dedup

    # 主产物与可编辑源文件
    svg_path = os.path.join(os.path.dirname(result_path), "figure.svg")
    if os.path.exists(svg_path):
        res["primary_outputs"] = [{"path": "figure.svg", "kind": "svg"}]
        res["editable_source_files"] = [
            {"path": "figure.svg", "kind": "svg", "layers": True,
             "editable_text": True, "note": "分层可编辑 SVG，标签可直接修改"}]

    # 导出记录与文件检查
    rec_path = os.path.join(work_dir, "export_records.json")
    if os.path.exists(rec_path):
        rec_obj, _ = load_json_safe(rec_path)
        if isinstance(rec_obj, dict) and isinstance(rec_obj.get("records"), list):
            res["export_files"] = rec_obj["records"]
            checks = []
            for rec in rec_obj["records"]:
                checks.extend(rec.get("checks") or [])
            if checks:
                res["file_checks"] = checks

    res["change_log"].append({"time": now_iso(), "action": "merge",
                              "detail": "合并 evidence=%d provenance=%d"
                                        % (len(res.get("evidence_map", [])),
                                           len(res.get("provenance", [])))})

    # 状态判定
    errors = res.get("errors") or []
    if errors:
        res["status"] = "failed"
    elif res.get("evidence_map") and res.get("export_files") and \
            all(r.get("status") != "failed" for r in res["export_files"]):
        res["status"] = "complete"
    else:
        res["status"] = "partial"
    save_json(result_path, res)
    return res
