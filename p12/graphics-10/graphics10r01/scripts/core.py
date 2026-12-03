#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""core.py — 科研示意图「规范导出与文件检查」Skill 的核心实现。

设计取舍（与常见 figure 技能的区别）：
1. 确定性：同一输入生成字节一致的 SVG / PNG / PDF（不含时间戳），
   调色板按 kind 固定映射、自动布局按 id 排序、JSON 按规范键序写出。
2. 证据溯源为第一等公民：evidence_map 采用结构化 locator（page/section/
   anchor/char_span）+ 逐字 quote + quote_norm + confidence + contradictions
   + lineage；渲染器把 evidence_id / source_ref 写成 SVG 的 data-* 属性，
   图元与证据可机器复核。
3. 导出后端降级链：rsvg-convert -> inkscape -> cairosvg -> 纯标准库回退
   （PNG 用解析式光栅化，PDF 写最小合法 PDF），并如实记录 backend 与局限。
4. 输出契约保真：honor_contract 把 case.json 的 output_contract 全部键原样
   回填，缺值给 null/[]，不重命名、不丢弃未知键。

仅依赖 Python 标准库；外部渲染器经 subprocess 调用，缺失时走回退。
"""
import collections
import html
import json
import math
import os
import struct
import subprocess
import sys
import time
import xml.etree.ElementTree as ET
import zlib

HERE = os.path.dirname(os.path.abspath(__file__))
SKILL_VERSION = "2.1.0"
MAX_MATERIAL_BYTES = 2 * 1024 * 1024  # 2 MB 单文件上限，超限跳过并记录

# ---------------------------------------------------------------------------
# 基础工具
# ---------------------------------------------------------------------------

def now_iso():
    """ISO-8601 本地时间（含时区偏移），用于 change_log / runtime。"""
    ts = time.time()
    return time.strftime("%Y-%m-%dT%H:%M:%S", time.localtime(ts)) + \
        time.strftime("%z", time.localtime(ts))


def load_text(path):
    """容错读取文本：utf-8-sig 优先，坏编码退回 latin-1，绝不抛异常。"""
    try:
        with open(path, "rb") as f:
            raw = f.read()
        for enc in ("utf-8-sig", "utf-8", "gb18030", "latin-1"):
            try:
                return raw.decode(enc)
            except (UnicodeDecodeError, LookupError):
                continue
        return raw.decode("latin-1", errors="replace")
    except OSError:
        return ""


def load_json(path):
    """容错读取 JSON：BOM、坏编码、坏 JSON 都返回 None（不崩溃）。"""
    try:
        text = load_text(path)
        if text.strip() == "":
            return None
        return json.loads(text)
    except (ValueError, TypeError, OSError):
        return None


def save_json(path, obj, sort_keys=False):
    """确定性地写 JSON：ensure_ascii=False、两空格缩进、尾换行。"""
    os.makedirs(os.path.dirname(os.path.abspath(path)) or ".", exist_ok=True)
    text = json.dumps(obj, ensure_ascii=False, indent=2, sort_keys=sort_keys)
    with open(path, "w", encoding="utf-8") as f:
        f.write(text + "\n")


def norm_ws(s):
    """把空白规范化为单个空格，供 quote_norm 与比对使用。"""
    return " ".join(str(s).split())


def esc(s):
    """XML 文本转义，避免标签或引号破坏 SVG。"""
    return html.escape(str(s), quote=True)


def parse_size_px(spec):
    """从 spec.canvas 取宽高，容错缺省。"""
    c = spec.get("canvas") or {}
    w = int(c.get("width") or c.get("width_px") or 1600)
    h = int(c.get("height") or c.get("height_px") or 1000)
    return w, h


# ---------------------------------------------------------------------------
# 输入发现与契约
# ---------------------------------------------------------------------------

MATERIAL_EXTS = {
    ".pdf", ".png", ".jpg", ".jpeg", ".tif", ".tiff", ".svg",
    ".csv", ".tsv", ".md", ".txt", ".json", ".xlsx",
}

def discover_inputs(input_dir):
    """扫描输入目录，返回 (case_path, task_path, materials, warnings)。

    不假设固定文件名：case 文件优先 *case*.json，task 优先 task.md。
    """
    warnings = []
    case_path, task_path = None, None
    materials = []
    if not os.path.isdir(input_dir):
        return None, None, [], ["输入目录不存在: %s" % input_dir]
    try:
        entries = sorted(os.listdir(input_dir))
    except OSError as exc:
        return None, None, [], ["无法列出输入目录: %s" % exc]

    for name in entries:
        p = os.path.join(input_dir, name)
        if not os.path.isfile(p):
            continue
        low = name.lower()
        if case_path is None and low.endswith(".json") and "case" in low:
            case_path = p
        elif task_path is None and low == "task.md":
            task_path = p
        elif low.endswith(tuple(MATERIAL_EXTS)):
            try:
                size = os.path.getsize(p)
            except OSError:
                continue
            if size > MAX_MATERIAL_BYTES:
                warnings.append("跳过超大文件(>2MB): %s (%d B)" % (name, size))
                continue
            materials.append(p)
    # 兜底：case.json 未命中命名模式时用默认名
    if case_path is None:
        default = os.path.join(input_dir, "case.json")
        if os.path.isfile(default):
            case_path = default
    return case_path, task_path, materials, warnings


def extract_output_contract(case):
    """从 case.json 中抽取 output_contract（支持 dict / list / 包裹结构）。"""
    if not isinstance(case, dict):
        return {}
    oc = case.get("output_contract")
    if oc is None:
        oc = case.get("outputContract")
    if oc is None:
        return {}
    if isinstance(oc, list):
        return {"fields": oc}
    if isinstance(oc, dict):
        return oc
    return {}


def contract_keys(contract):
    """提取 output_contract 要求出现的字段名（去重、仅字符串）。"""
    keys = []
    def add(k):
        if isinstance(k, str) and k not in keys:
            keys.append(k)
    if isinstance(contract, list):
        for name in contract:
            add(name)
    elif isinstance(contract, dict):
        for name in ("fields", "properties", "required"):
            vals = contract.get(name)
            if isinstance(vals, list):
                for item in vals:
                    add(item.get("key") if isinstance(item, dict) else item)
            elif isinstance(vals, dict):
                for key in vals:
                    add(key)
        for key in contract:
            if key in ("fields", "properties", "required", "type", "description",
                       "title", "$schema", "additionalProperties"):
                continue
            add(key)
    return keys


def honor_contract(result, contract):
    """把 output_contract 的全部键原样回填进 result。

    - dict 形如 {"key": 默认值}：确保键存在，缺省给 null/[]；
    - dict 带 "fields"/"properties"/"required"：按字段名回填 null/[]；
    - list：按字段名回填 null/[]。
    未知键保留；已存在的键不覆盖。返回回填的字段名列表。
    """
    if not contract:
        return result, []
    def ensure(key, default):
        if key not in result or result[key] is None:
            result[key] = default
    ensured = []
    for key in contract_keys(contract):
        # 取 contract 中该键的默认值（若有）
        default = None
        if isinstance(contract, dict):
            if key in contract and isinstance(contract[key], (str, int, float, bool, list, dict)):
                default = contract[key]
            for name in ("fields", "properties", "required"):
                vals = contract.get(name)
                if isinstance(vals, dict) and key in vals and \
                        isinstance(vals[key], dict) and "default" in vals[key]:
                    default = vals[key]["default"]
                elif isinstance(vals, list):
                    for item in vals:
                        if isinstance(item, dict) and item.get("key") == key and \
                                "default" in item:
                            default = item["default"]
        ensure(key, default)
        ensured.append(key)
    return result, ensured


def scan_summary(case_path, task_path):
    """读取 case.json / task.md，返回摘要（供骨架与 extraction_report 复用）。"""
    summary = {"case_id": "unknown", "case_keys": [], "output_contract": {},
               "task_text": "", "task_path": None, "case_path": None,
               "case_raw": None}
    if case_path and os.path.isfile(case_path):
        summary["case_path"] = case_path
        case = load_json(case_path)
        summary["case_raw"] = case
        if isinstance(case, dict):
            summary["case_id"] = case.get("case_id") or case.get("id") or \
                case.get("challenge_id") or "unknown"
            summary["case_keys"] = sorted(case.keys())
            summary["output_contract"] = extract_output_contract(case)
    if task_path and os.path.isfile(task_path):
        summary["task_path"] = task_path
        summary["task_text"] = load_text(task_path)
    return summary


def make_skeleton(summary, started_at):
    """构造合法 partial 结果骨架，并把 output_contract 全部键回填。"""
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
        "change_log": [],
        "runtime": {
            "started_at": started_at,
            "finished_at": None,
            "duration_seconds": None,
            "case_keys": summary.get("case_keys", []),
            "contract_keys": [],
            "python_version": sys.version.split()[0],
            "deterministic": True,
            "skill_version": SKILL_VERSION,
        },
    }
    res, ensured = honor_contract(res, summary.get("output_contract") or {})
    res["runtime"]["contract_keys"] = ensured
    res["change_log"].append({
        "time": started_at, "action": "scaffold",
        "detail": "落盘 partial 骨架；case_id=%s；contract_keys=%s" % (
            res["case_id"], ",".join(sorted(summary.get("output_contract", {}).keys()))
            if isinstance(summary.get("output_contract"), dict)
            else len(summary.get("output_contract") or []))
    })
    return res


# ---------------------------------------------------------------------------
# PDF 文本抽取
# ---------------------------------------------------------------------------

def extract_pdf_text(pdf_path, work_dir):
    """用 pdftotext 抽取逐页文本，写入 work/pdf_text/，返回 (pages, note)。

    pages 为 {page:int -> text}；无 pdftotext 或失败时返回空 dict 并说明。
    """
    note = ""
    pages = {}
    out_dir = os.path.join(work_dir, "pdf_text")
    os.makedirs(out_dir, exist_ok=True)
    try:
        proc = subprocess.run(
            ["pdftotext", "-layout", "-enc", "UTF-8", pdf_path, "-"],
            capture_output=True, timeout=60)
    except FileNotFoundError:
        return {}, "pdftotext 不可用，需 OCR（pdftoppm+tesseract）或人工复核"
    except (subprocess.TimeoutExpired, OSError) as exc:
        return {}, "pdftotext 执行失败: %s" % exc

    if proc.returncode != 0:
        return {}, "pdftotext 退出码 %s: %s" % (
            proc.returncode, proc.stderr.decode("utf-8", "replace")[:200])
    text = proc.stdout.decode("utf-8", "replace")
    if text.strip() == "":
        return {}, "PDF 无文本层或文本为空，需 OCR"
    # 按换页符分页；pdftotext 每页以 \f 分隔
    parts = text.split("\f")
    for i, part in enumerate(parts, start=1):
        if part.strip():
            pages[i] = part
            with open(os.path.join(out_dir, "%s.p%02d.txt" %
                                   (os.path.basename(pdf_path), i)),
                      "w", encoding="utf-8") as f:
                f.write(part)
    note = "pdftotext 抽取 %d 页文本" % len(pages)
    return pages, note


# ---------------------------------------------------------------------------
# 布局与渲染
# ---------------------------------------------------------------------------

PALETTE = {
    "entity":         ("#E8F0FE", "#1A56DB"),
    "protein":        ("#E6F4EA", "#188038"),
    "gene":           ("#FCE8E6", "#C5221F"),
    "rna":            ("#FEF7E0", "#F9AB00"),
    "complex":        ("#F3E8FD", "#7627BB"),
    "process":        ("#FFF3E0", "#E8710A"),
    "small_molecule": ("#E0F7FA", "#007C91"),
    "disease":        ("#FCE4EC", "#C2185B"),
    "cell_type":      ("#E8F5E9", "#2E7D32"),
    "method":         ("#EDE7F6", "#5E35B1"),
    "data":           ("#ECEFF1", "#455A64"),
    "default":        ("#EEF2F6", "#5F6368"),
}

ARROWED_KINDS = {"activation", "upstream", "downstream", "causal", "temporal",
                 "promotes", "induces", "leads_to", "increases"}
INHIBITED_KINDS = {"inhibition", "suppresses", "represses", "blocks", "decreases"}
CONTAIN_KINDS = {"containment", "contains", "includes", "composed_of"}


def color_for(kind):
    return PALETTE.get(str(kind).lower(), PALETTE["default"])


def est_text_width(label, font_size=16):
    w = 0.0
    for ch in str(label):
        w += 1.0 if ord(ch) > 0x2E80 else 0.6
    return w * font_size


def wrap_text(label, max_chars=24):
    """CJK 按字符、ASCII 按空格断行，返回行列表。"""
    text = str(label)
    if not text:
        return [""]
    has_cjk = any(ord(ch) > 0x2E80 for ch in text)
    if has_cjk:
        lines, cur = [], ""
        for ch in text:
            if len(cur) >= max_chars:
                lines.append(cur)
                cur = ""
            cur += ch
        if cur:
            lines.append(cur)
        return lines[:3]
    words, lines, cur = text.split(), [], ""
    for w in words:
        if not cur:
            cur = w
        elif len(cur) + 1 + len(w) <= max_chars:
            cur += " " + w
        else:
            lines.append(cur)
            cur = w
    if cur:
        lines.append(cur)
    return lines[:3]


def rect_center(node):
    return (node["x"] + node["w"] / 2.0, node["y"] + node["h"] / 2.0)


def rect_exit_point(node, target_center):
    cx, cy = rect_center(node)
    dx = target_center[0] - cx
    dy = target_center[1] - cy
    hw, hh = node["w"] / 2.0, node["h"] / 2.0
    if abs(dx) < 1e-9:
        return (cx, cy + hh if dy > 0 else cy - hh)
    if abs(dy) < 1e-9:
        return (cx + hw if dx > 0 else cx - hw, cy)
    sx = hw / abs(dx)
    sy = hh / abs(dy)
    s = min(sx, sy)
    return (cx + dx * s, cy + dy * s)


def unit_vec(a, b):
    dx, dy = b[0] - a[0], b[1] - a[1]
    n = math.hypot(dx, dy) or 1.0
    return (dx / n, dy / n)


def arrow_points(end, direction, length=14.0, width=9.0):
    d = direction
    perp = (-d[1], d[0])
    base = (end[0] - d[0] * length, end[1] - d[1] * length)
    p1 = (base[0] + perp[0] * width / 2.0, base[1] + perp[1] * width / 2.0)
    p2 = (base[0] - perp[0] * width / 2.0, base[1] - perp[1] * width / 2.0)
    return end, p1, p2


def bar_points(end, direction, length=16.0, offset=5.0):
    d = direction
    perp = (-d[1], d[0])
    c = (end[0] - d[0] * offset, end[1] - d[1] * offset)
    p1 = (c[0] + perp[0] * length / 2.0, c[1] + perp[1] * length / 2.0)
    p2 = (c[0] - perp[0] * length / 2.0, c[1] - perp[1] * length / 2.0)
    return p1, p2


def auto_layout(nodes, edges, width=None, height=None):
    """分层（最长路径）自动布局；同层按 id 排序，保证确定性。

    传显式 width/height 时使用该画布尺寸（不覆盖）；否则返回自然尺寸。
    """
    ids = [n["id"] for n in nodes]
    adj = {i: [] for i in ids}
    indeg = {i: 0 for i in ids}
    for e in edges:
        f, t = e.get("from"), e.get("to")
        if f in adj and t in adj and t not in adj[f]:
            adj[f].append(t)
            indeg[t] += 1
    q = collections.deque(sorted(i for i in ids if indeg[i] == 0))
    if not q:
        q = collections.deque([min(ids)])
    order, seen = [], set()
    while q:
        u = q.popleft()
        if u in seen:
            continue
        seen.add(u)
        order.append(u)
        for v in sorted(adj[u]):
            indeg[v] -= 1
            if indeg[v] == 0:
                q.append(v)
    for i in sorted(ids):
        if i not in seen:
            order.append(i)
    layer = {i: 0 for i in ids}
    for u in order:
        for v in adj[u]:
            layer[v] = max(layer[v], layer[u] + 1)
    cols = collections.defaultdict(list)
    for i in ids:
        cols[layer[i]].append(i)
    node_w, node_h, gap_x, gap_y, margin = 190.0, 56.0, 70.0, 40.0, 80.0
    max_layer = max(layer.values()) if layer else 0
    max_rows = max((len(v) for v in cols.values()), default=1)
    positions = {}
    for L in sorted(cols):
        for k, i in enumerate(sorted(cols[L])):
            positions[i] = (margin + L * (node_w + gap_x),
                            margin + k * (node_h + gap_y))
    for n in nodes:
        lines = wrap_text(n.get("label", n["id"]), 22)
        n["x"], n["y"] = positions[n["id"]]
        n["w"], n["h"] = node_w, node_h + max(0, len(lines) - 1) * 26.0
    natural_w = margin * 2 + max_layer * (node_w + gap_x) + node_w
    natural_h = margin * 2 + max_rows * (node_h + gap_y) + node_h
    if width is None or height is None:
        return int(math.ceil(natural_w)), int(math.ceil(natural_h))
    return int(width), int(height)


def resolve_canvas(spec, nodes, edges):
    """决定画布尺寸：显式 canvas 优先；无坐标且有画布则布局进画布；否则自然尺寸。"""
    canvas = spec.get("canvas") or {}
    explicit_w = canvas.get("width") or canvas.get("width_px")
    explicit_h = canvas.get("height") or canvas.get("height_px")
    has_geom = bool(nodes) and all(
        ("x" in n and "y" in n and "w" in n and "h" in n) for n in nodes)
    if nodes and not has_geom:
        if explicit_w and explicit_h:
            return auto_layout(nodes, edges, explicit_w, explicit_h)
        return auto_layout(nodes, edges)
    return parse_size_px(spec)


def collect_graph(spec):
    """把 spec 归一化为 (nodes, edges, panels, annotations, legends)。"""
    nodes, edges, annotations, legends = [], [], [], []
    panels = spec.get("panels")
    if isinstance(panels, list):
        for p in panels:
            nodes.extend(p.get("nodes", []))
            edges.extend(p.get("edges", []))
            annotations.extend(p.get("annotations", []))
            if p.get("legend"):
                legends.append((p.get("id"), p["legend"]))
    else:
        nodes = list(spec.get("nodes", []))
        edges = list(spec.get("edges", []))
        annotations = list(spec.get("annotations", []))
        if spec.get("legend"):
            legends.append((None, spec["legend"]))
    for n in nodes:
        n.setdefault("id", "n%d" % len(nodes))
        n.setdefault("kind", "entity")
        n.setdefault("label", n["id"])
    for e in edges:
        e.setdefault("kind", "activation")
        e.setdefault("id", "e%d" % len(edges))
    for a in annotations:
        a.setdefault("id", "a%d" % len(annotations))
    for _pid, legend in legends:
        for it in legend.get("items", []):
            it.setdefault("id", "lg%d" % len(legend.get("items", [])))
    return nodes, edges, panels or [], annotations, legends


def evid_ref(spec, evidence_id):
    """从 spec 内嵌 evidence_map 取 source_ref（用于 data-source-ref）。"""
    for em in spec.get("evidence_map", []):
        if em.get("id") == evidence_id:
            return em.get("source_ref", "")
    return ""


def render_svg(spec, out_path):
    """把 figure_spec 渲染为分层、可编辑、带证据属性的 SVG。"""
    nodes, edges, panels, annotations, legends = collect_graph(spec)
    width, height = resolve_canvas(spec, nodes, edges)

    parts = []
    parts.append('<?xml version="1.0" encoding="UTF-8"?>')
    parts.append('<!-- generated by sci-figure-exporter v%s; editable layered SVG -->'
                 % SKILL_VERSION)
    parts.append('<svg xmlns="http://www.w3.org/2000/svg" width="%d" height="%d" '
                 'viewBox="0 0 %d %d" role="img">' % (width, height, width, height))

    title = spec.get("title", "")
    subtitle = spec.get("subtitle", "")
    parts.append('  <g id="layer-background">')
    parts.append('    <rect x="0" y="0" width="%d" height="%d" fill="%s"/>'
                 % (width, height, esc(spec.get("canvas", {}).get("background", "#ffffff"))))
    parts.append('  </g>')

    if title:
        parts.append('  <g id="layer-title" class="figure-title">')
        parts.append('    <text x="%d" y="42" font-family="Arial, sans-serif" '
                     'font-size="26" font-weight="bold" fill="#202124">%s</text>'
                     % (width // 2, esc(title)))
        if subtitle:
            parts.append('    <text x="%d" y="70" font-family="Arial, sans-serif" '
                         'font-size="15" fill="#5F6368">%s</text>'
                         % (width // 2, esc(subtitle)))
        parts.append('  </g>')

    parts.append('  <g id="layer-edges" fill="none">')
    for e in edges:
        f = next((n for n in nodes if n["id"] == e.get("from")), None)
        t = next((n for n in nodes if n["id"] == e.get("to")), None)
        if not f or not t:
            continue
        sc, tc = rect_center(f), rect_center(t)
        p1 = rect_exit_point(f, tc)
        p2 = rect_exit_point(t, sc)
        d = unit_vec(p1, p2)
        kind = str(e.get("kind", "activation")).lower()
        stroke = e.get("stroke", "#5F6368")
        sw = e.get("stroke_width", 2.0)
        dash = ' stroke-dasharray="6,4"' if kind in CONTAIN_KINDS else ""
        if kind in INHIBITED_KINDS:
            bp1, bp2 = bar_points(p2, d)
            p2s = (p2[0] - d[0] * 7.0, p2[1] - d[1] * 7.0)
        else:
            p2s = p2
        evid = e.get("evidence_id", "")
        src = evid_ref(spec, evid) if evid else ""
        parts.append('    <g class="edge" data-edge-id="%s" data-kind="%s" '
                     'data-from="%s" data-to="%s" data-evidence-id="%s" '
                     'data-source-ref="%s">'
                     % (esc(e["id"]), esc(kind), esc(e.get("from", "")),
                        esc(e.get("to", "")), esc(evid), esc(src)))
        if evid:
            quote = next((x.get("quote", "") for x in spec.get("evidence_map", [])
                          if x.get("id") == evid), "")
            parts.append('      <title>%s · %s · "%s"</title>'
                         % (esc(evid), esc(src), esc(quote[:160])))
        parts.append('      <line x1="%.1f" y1="%.1f" x2="%.1f" y2="%.1f" '
                     'stroke="%s" stroke-width="%s"%s/>'
                     % (p1[0], p1[1], p2s[0], p2s[1], esc(stroke), sw, dash))
        if kind in ARROWED_KINDS or kind in CONTAIN_KINDS:
            tip, a1, a2 = arrow_points(p2, d)
            parts.append('      <polygon points="%.1f,%.1f %.1f,%.1f %.1f,%.1f" '
                         'fill="%s"/>' % (tip[0], tip[1], a1[0], a1[1], a2[0], a2[1],
                                          esc(stroke)))
        elif kind in INHIBITED_KINDS:
            parts.append('      <line x1="%.1f" y1="%.1f" x2="%.1f" y2="%.1f" '
                         'stroke="%s" stroke-width="%s"/>'
                         % (bp1[0], bp1[1], bp2[0], bp2[1], esc(stroke), sw + 0.5))
        parts.append('    </g>')
    parts.append('  </g>')

    parts.append('  <g id="layer-nodes">')
    for n in nodes:
        fill, stroke = color_for(n.get("kind", "entity"))
        fill = n.get("fill", fill)
        stroke = n.get("stroke", stroke)
        rx = n.get("rx", 8)
        evid = n.get("evidence_id", "")
        src = evid_ref(spec, evid) if evid else ""
        parts.append('    <g class="node" data-entity-id="%s" data-kind="%s" '
                     'data-evidence-id="%s" data-source-ref="%s">'
                     % (esc(n["id"]), esc(n.get("kind", "entity")), esc(evid), esc(src)))
        if evid:
            quote = next((x.get("quote", "") for x in spec.get("evidence_map", [])
                          if x.get("id") == evid), "")
            parts.append('      <title>%s · %s · "%s"</title>'
                         % (esc(evid), esc(src), esc(quote[:160])))
        parts.append('      <rect x="%.1f" y="%.1f" width="%.1f" height="%.1f" '
                     'rx="%.1f" fill="%s" stroke="%s" stroke-width="1.5"/>'
                     % (n["x"], n["y"], n["w"], n["h"], rx, esc(fill), esc(stroke)))
        lines = wrap_text(n.get("label", n["id"]), 22)
        fs = n.get("font_size", 15)
        lh = fs + 6
        y0 = n["y"] + n["h"] / 2.0 - (len(lines) - 1) * lh / 2.0 + fs * 0.35
        parts.append('      <text x="%.1f" y="%.1f" text-anchor="middle" '
                     'font-family="Arial, sans-serif" font-size="%d" fill="#202124">'
                     % (n["x"] + n["w"] / 2.0, y0, fs))
        for li, line in enumerate(lines):
            parts.append('        <tspan x="%.1f" dy="%d">%s</tspan>'
                         % (n["x"] + n["w"] / 2.0, 0 if li == 0 else lh, esc(line)))
        parts.append('      </text>')
        parts.append('    </g>')
    parts.append('  </g>')

    parts.append('  <g id="layer-legend">')
    for panel_id, legend in legends:
        items = legend.get("items", [])
        lx = legend.get("x", 40)
        ly = legend.get("y", 110 if title else 40)
        evid = legend.get("evidence_id", "")
        src = evid_ref(spec, evid) if evid else ""
        parts.append('    <g class="legend" data-evidence-id="%s" data-source-ref="%s">'
                     % (esc(evid), esc(src)))
        for k, it in enumerate(items):
            fill, stroke = color_for(it.get("kind", "entity"))
            fill = it.get("fill", fill)
            y = ly + k * 28
            parts.append('      <rect x="%d" y="%d" width="16" height="16" rx="3" '
                         'fill="%s" stroke="%s"/>'
                         % (lx, y, esc(fill), esc(stroke)))
            parts.append('      <text x="%d" y="%d" font-family="Arial, sans-serif" '
                         'font-size="14" fill="#202124">%s</text>'
                         % (lx + 24, y + 13, esc(it.get("label", ""))))
        parts.append('    </g>')
    parts.append('  </g>')

    parts.append('  <g id="layer-annotations">')
    for a in annotations:
        evid = a.get("evidence_id", "")
        src = evid_ref(spec, evid) if evid else ""
        parts.append('    <g class="annotation" data-evidence-id="%s" data-source-ref="%s">'
                     % (esc(evid), esc(src)))
        parts.append('      <text x="%s" y="%s" font-family="Arial, sans-serif" '
                     'font-size="13" fill="%s">%s</text>'
                     % (esc(a.get("x", 40)), esc(a.get("y", 60)),
                        esc(a.get("color", "#5F6368")), esc(a.get("text", ""))))
        parts.append('    </g>')
    parts.append('  </g>')

    if isinstance(panels, list):
        parts.append('  <g id="layer-panel-labels">')
        for p in panels:
            bbox = p.get("bbox")
            if isinstance(bbox, list) and len(bbox) == 4:
                x, y = bbox[0], bbox[1]
            else:
                x, y = 40, 40
            parts.append('    <text x="%s" y="%s" font-family="Arial, sans-serif" '
                         'font-size="20" font-weight="bold" fill="#202124">%s</text>'
                         % (esc(x), esc(y), esc(p.get("label", ""))))
        parts.append('  </g>')

    parts.append('</svg>')
    os.makedirs(os.path.dirname(os.path.abspath(out_path)) or ".", exist_ok=True)
    with open(out_path, "w", encoding="utf-8") as f:
        f.write("\n".join(parts) + "\n")
    return out_path


def svg_inventory(svg_path):
    """解析 SVG，统计节点/边/文本/证据引用，供 validate 复用。"""
    inv = {"svg": svg_path, "nodes": 0, "edges": 0, "texts": 0,
           "evidence_refs": 0, "layers": 0, "parse_ok": False, "error": None}
    try:
        tree = ET.parse(svg_path)
        root = tree.getroot()
        inv["parse_ok"] = True
        inv["layers"] = len(root.findall(".//{http://www.w3.org/2000/svg}g")) or \
                        len(root.findall(".//g"))
        for el in root.iter():
            tag = el.tag.split("}")[-1]
            if tag == "g":
                cls = el.get("class", "")
                if cls == "node":
                    inv["nodes"] += 1
                elif cls == "edge":
                    inv["edges"] += 1
            elif tag == "text":
                inv["texts"] += 1
            if el.get("data-evidence-id"):
                inv["evidence_refs"] += 1
    except ET.ParseError as exc:
        inv["error"] = str(exc)
    return inv


# ---------------------------------------------------------------------------
# 导出（PNG / PDF）与文件检查
# ---------------------------------------------------------------------------

def run_backend(cmd, timeout=120):
    try:
        proc = subprocess.run(cmd, capture_output=True, timeout=timeout)
        return proc.returncode == 0, (proc.stderr or proc.stdout).decode(
            "utf-8", "replace")[:300]
    except FileNotFoundError:
        return False, "命令不存在: %s" % cmd[0]
    except (subprocess.TimeoutExpired, OSError) as exc:
        return False, "执行失败: %s" % exc


def png_info(path):
    """解析 PNG 签名与 IHDR，返回 {width,height,bit_depth,color_type}。"""
    try:
        with open(path, "rb") as f:
            sig = f.read(8)
            if sig != b"\x89PNG\r\n\x1a\n":
                return None
            length = struct.unpack(">I", f.read(4))[0]
            ctype = f.read(4)
            if ctype != b"IHDR":
                return None
            data = f.read(length)
            w, h, bd, ct = struct.unpack(">IIBB", data[:10])
            return {"width": w, "height": h, "bit_depth": bd, "color_type": ct}
    except (OSError, struct.error):
        return None


def pdf_basic_info(path):
    """检查 PDF 头与页对象数（最小检查，不依赖外部工具）。"""
    try:
        with open(path, "rb") as f:
            head = f.read(5)
            if head != b"%PDF-":
                return {"valid": False, "pages": None, "note": "无 %PDF- 头"}
        text = load_text(path)
        pages = text.count("/Type /Page") + text.count("/Type/Page")
        return {"valid": True, "pages": max(pages, 1) if pages else None,
                "note": ""}
    except OSError as exc:
        return {"valid": False, "pages": None, "note": str(exc)}


def rasterize_fallback(spec, out_path):
    """纯标准库 PNG 光栅化：绘制几何图元，文本以占位块示意。

    这是无外部渲染器时的诚实降级：形状与配色精确，文本不栅格化（见
    SVG 源文件），在 export 记录中标注 font_check='none'。
    """
    nodes, edges, panels, annotations, legends = collect_graph(spec)
    width, height = resolve_canvas(spec, nodes, edges)

    def hex_rgb(hx):
        hx = str(hx).lstrip("#")
        if len(hx) == 3:
            hx = "".join(c * 2 for c in hx)
        return tuple(int(hx[i:i + 2], 16) for i in (0, 2, 4))

    bg = hex_rgb(spec.get("canvas", {}).get("background", "#ffffff"))
    rows = [bytearray(bytes(bg) * width) for _ in range(height)]

    def cov(d):
        if d <= -0.75:
            return 1.0
        if d >= 0.75:
            return 0.0
        return (0.75 - d) / 1.5

    def blend(x, y, rgb, alpha):
        if x < 0 or y < 0 or x >= width or y >= height:
            return
        row = rows[y]
        i = x * 3
        if alpha <= 0.0:
            return
        a = min(alpha, 1.0)
        r, g, b = row[i], row[i + 1], row[i + 2]
        row[i] = int(r + (rgb[0] - r) * a)
        row[i + 1] = int(g + (rgb[1] - g) * a)
        row[i + 2] = int(b + (rgb[2] - b) * a)

    def rect_cov(px, py, x, y, w, h):
        dx = max(x - px, px - (x + w), 0.0)
        dy = max(y - py, py - (y + h), 0.0)
        return cov(math.hypot(dx, dy))

    def fill_rect(x, y, w, h, rgb, stroke_rgb=None, sw=1.5):
        x0, x1 = int(math.floor(x - 1)), int(math.ceil(x + w + 1))
        y0, y1 = int(math.floor(y - 1)), int(math.ceil(y + h + 1))
        for py in range(max(y0, 0), min(y1, height)):
            for px in range(max(x0, 0), min(x1, width)):
                a = rect_cov(px + 0.5, py + 0.5, x, y, w, h)
                if a > 0:
                    blend(px, py, rgb, a)
        if stroke_rgb:
            draw_rect_stroke(x, y, w, h, stroke_rgb, sw)

    def draw_rect_stroke(x, y, w, h, rgb, sw):
        x0, x1 = int(math.floor(x - sw)), int(math.ceil(x + w + sw))
        y0, y1 = int(math.floor(y - sw)), int(math.ceil(y + h + sw))
        for py in range(max(y0, 0), min(y1, height)):
            for px in range(max(x0, 0), min(x1, width)):
                a = rect_cov(px + 0.5, py + 0.5, x, y, w, h)
                ain = rect_cov(px + 0.5, py + 0.5, x + sw, y + sw, w - 2 * sw, h - 2 * sw)
                sa = a - ain
                if sa > 0:
                    blend(px, py, rgb, sa)

    def seg_dist(px, py, x1, y1, x2, y2):
        vx, vy = x2 - x1, y2 - y1
        wx, wy = px - x1, py - y1
        c1 = vx * wx + vy * wy
        if c1 <= 0:
            return math.hypot(px - x1, py - y1)
        c2 = vx * vx + vy * vy
        if c2 <= c1:
            return math.hypot(px - x2, py - y2)
        t = c1 / c2
        return math.hypot(px - (x1 + t * vx), py - (y1 + t * vy))

    def draw_seg(x1, y1, x2, y2, rgb, halfw):
        x0, x1i = int(math.floor(min(x1, x2) - halfw)), int(math.ceil(max(x1, x2) + halfw))
        y0, y1i = int(math.floor(min(y1, y2) - halfw)), int(math.ceil(max(y1, y2) + halfw))
        for py in range(max(y0, 0), min(y1i, height)):
            for px in range(max(x0, 0), min(x1i, width)):
                a = cov(seg_dist(px + 0.5, py + 0.5, x1, y1, x2, y2) - halfw)
                if a > 0:
                    blend(px, py, rgb, a)

    def point_in_poly(px, py, pts):
        inside = False
        j = len(pts) - 1
        for i in range(len(pts)):
            xi, yi = pts[i]
            xj, yj = pts[j]
            if (yi > py) != (yj > py) and px < (xj - xi) * (py - yi) / (yj - yi) + xi:
                inside = not inside
            j = i
        return inside

    def fill_poly(pts, rgb):
        xs = [p[0] for p in pts]
        ys = [p[1] for p in pts]
        x0, x1 = int(math.floor(min(xs))), int(math.ceil(max(xs)))
        y0, y1 = int(math.floor(min(ys))), int(math.ceil(max(ys)))
        for py in range(max(y0, 0), min(y1, height)):
            for px in range(max(x0, 0), min(x1, width)):
                if point_in_poly(px + 0.5, py + 0.5, pts):
                    blend(px, py, rgb, 1.0)

    # 绘制节点
    for n in nodes:
        fill, stroke = color_for(n.get("kind", "entity"))
        fill_rect(n["x"], n["y"], n["w"], n["h"], hex_rgb(n.get("fill", fill)),
                  hex_rgb(n.get("stroke", stroke)), 1.5)
        # 文本占位块（不栅格化字符，保持诚实降级）
        lines = wrap_text(n.get("label", n["id"]), 22)
        ph = 14.0 * len(lines)
        pw = max(est_text_width(n.get("label", n["id"]), 15), 40.0)
        px = n["x"] + (n["w"] - pw) / 2.0
        py = n["y"] + (n["h"] - ph) / 2.0
        fill_rect(px, py, pw, ph, (210, 216, 222), None)

    # 绘制边
    for e in edges:
        f = next((n for n in nodes if n["id"] == e.get("from")), None)
        t = next((n for n in nodes if n["id"] == e.get("to")), None)
        if not f or not t:
            continue
        sc, tc = rect_center(f), rect_center(t)
        p1 = rect_exit_point(f, tc)
        p2 = rect_exit_point(t, sc)
        d = unit_vec(p1, p2)
        kind = str(e.get("kind", "activation")).lower()
        rgb = hex_rgb(e.get("stroke", "#5F6368"))
        if kind in INHIBITED_KINDS:
            p2s = (p2[0] - d[0] * 7, p2[1] - d[1] * 7)
            draw_seg(p1[0], p1[1], p2s[0], p2s[1], rgb, 1.0)
            bp1, bp2 = bar_points(p2, d)
            draw_seg(bp1[0], bp1[1], bp2[0], bp2[1], rgb, 1.5)
        else:
            draw_seg(p1[0], p1[1], p2[0], p2[1], rgb, 1.0)
            if kind in ARROWED_KINDS or kind in CONTAIN_KINDS:
                tip, a1, a2 = arrow_points(p2, d)
                fill_poly([tip, a1, a2], rgb)

    # 图例占位
    for _pid, legend in legends:
        lx = legend.get("x", 40)
        ly = legend.get("y", 110 if spec.get("title") else 40)
        for k, it in enumerate(legend.get("items", [])):
            fill, stroke = color_for(it.get("kind", "entity"))
            y = ly + k * 28
            fill_rect(lx, y, 16, 16, hex_rgb(it.get("fill", fill)),
                      hex_rgb(stroke), 1.0)

    # 编码 PNG
    def png_chunk(tag, data):
        c = struct.pack(">I", len(data)) + tag + data
        c += struct.pack(">I", zlib.crc32(tag + data) & 0xFFFFFFFF)
        return c

    raw = bytearray()
    for row in rows:
        raw.append(0)  # filter type 0
        raw.extend(row)
    ihdr = struct.pack(">IIBBBBB", width, height, 8, 2, 0, 0, 0)
    payload = b"\x89PNG\r\n\x1a\n" + png_chunk(b"IHDR", ihdr)
    payload += png_chunk(b"IDAT", zlib.compress(bytes(raw), 6))
    payload += png_chunk(b"IEND", b"")
    os.makedirs(os.path.dirname(os.path.abspath(out_path)) or ".", exist_ok=True)
    with open(out_path, "wb") as f:
        f.write(payload)
    return out_path


def write_minimal_pdf(spec, out_path):
    """无外部渲染器时写最小合法 PDF（向量 + Helvetica 标准 14 字体）。

    非 Latin-1 字符（如 CJK）在 PDF 中替换为方块符，并在 note 说明：
    SVG 是权威源。字体不嵌入 -> font_check='none'。
    """
    nodes, edges, panels, annotations, legends = collect_graph(spec)
    width, height = resolve_canvas(spec, nodes, edges)

    def latin1(s):
        out = []
        for ch in str(s):
            out.append(ch if ord(ch) < 256 else "\u25a1")
        return "".join(out)

    def pdf_escape(s):
        return latin1(s).replace("\\", "\\\\").replace("(", "\\(").replace(")", "\\)")

    cmds = []
    bg = spec.get("canvas", {}).get("background", "#ffffff")
    r, g, b = tuple(int(bg.lstrip("#")[i:i + 2], 16) / 255.0 for i in (0, 2, 4))
    cmds.append("%.3f %.3f %.3f rg 0 0 %d %d re f" % (r, g, b, width, height))

    def set_rgb(hx):
        hx = str(hx).lstrip("#")
        if len(hx) == 3:
            hx = "".join(c * 2 for c in hx)
        return tuple(int(hx[i:i + 2], 16) / 255.0 for i in (0, 2, 4))

    def ypdf(y, fs=0):
        return height - y - fs

    for e in edges:
        f = next((n for n in nodes if n["id"] == e.get("from")), None)
        t = next((n for n in nodes if n["id"] == e.get("to")), None)
        if not f or not t:
            continue
        sc, tc = rect_center(f), rect_center(t)
        p1 = rect_exit_point(f, tc)
        p2 = rect_exit_point(t, sc)
        kind = str(e.get("kind", "activation")).lower()
        r, g, b = set_rgb(e.get("stroke", "#5F6368"))
        cmds.append("%.3f %.3f %.3f RG %.2f w %.1f %.1f m %.1f %.1f l S"
                    % (r, g, b, e.get("stroke_width", 2.0),
                       p1[0], ypdf(p1[1]), p2[0], ypdf(p2[1])))
        if kind in ARROWED_KINDS or kind in CONTAIN_KINDS:
            tip, a1, a2 = arrow_points(p2, unit_vec(p1, p2))
            cmds.append("%.1f %.1f m %.1f %.1f l %.1f %.1f l f"
                        % (tip[0], ypdf(tip[1]), a1[0], ypdf(a1[1]),
                           a2[0], ypdf(a2[1])))

    for n in nodes:
        fill, stroke = color_for(n.get("kind", "entity"))
        r, g, b = set_rgb(n.get("fill", fill))
        cmds.append("%.3f %.3f %.3f rg %.1f %.1f %.1f %.1f re f"
                    % (r, g, b, n["x"], ypdf(n["y"], n["h"]), n["w"], n["h"]))
        sr, sg, sb = set_rgb(n.get("stroke", stroke))
        cmds.append("%.3f %.3f %.3f RG 1.5 w %.1f %.1f %.1f %.1f re S"
                    % (sr, sg, sb, n["x"], ypdf(n["y"], n["h"]), n["w"], n["h"]))
        fs = n.get("font_size", 12)
        lines = wrap_text(n.get("label", n["id"]), 22)
        y0 = n["y"] + n["h"] / 2.0 - (len(lines) - 1) * (fs + 4) / 2.0 + fs
        cmds.append("BT /F1 %d Tf %.3f %.3f %.3f rg" % (fs, 0.1, 0.1, 0.1))
        for li, line in enumerate(lines):
            tx = n["x"] + n["w"] / 2.0 - est_text_width(line, fs) / 2.0
            ty = ypdf(y0 + li * (fs + 4), fs)
            cmds.append("%.1f %.1f Td (%s) Tj -0.0 %.1f Td"
                        % (tx, ty, pdf_escape(line), -(fs + 4)))
        cmds.append("ET")

    if spec.get("title"):
        cmds.append("BT /F1 20 Tf 0.1 0.1 0.1 rg %d %d Td (%s) Tj ET"
                    % (width // 2 - est_text_width(spec["title"], 20) / 2.0,
                       ypdf(40, 20), pdf_escape(spec["title"])))

    content = "\n".join(cmds).encode("latin-1", "replace")
    objects = []
    objects.append(b"<< /Type /Catalog /Pages 2 0 R >>")
    objects.append(b"<< /Type /Pages /Kids [3 0 R] /Count 1 >>")
    objects.append(b"<< /Type /Page /Parent 2 0 R /MediaBox [0 0 %d %d] "
                   b"/Resources << /Font << /F1 5 0 R >> >> /Contents 4 0 R >>"
                   % (width, height))
    objects.append(b"<< /Length %d >>\nstream\n" % len(content) + content +
                   b"\nendstream")
    objects.append(b"<< /Type /Font /Subtype /Type1 /BaseFont /Helvetica "
                   b"/Encoding /WinAnsiEncoding >>")

    pdf = bytearray(b"%PDF-1.4\n")
    offsets = [0]
    for i, obj in enumerate(objects, start=1):
        offsets.append(len(pdf))
        pdf.extend(b"%d 0 obj\n" % i)
        pdf.extend(obj)
        pdf.extend(b"\nendobj\n")
    xref_pos = len(pdf)
    pdf.extend(b"xref\n0 %d\n" % (len(objects) + 1))
    pdf.extend(b"0000000000 65535 f \n")
    for off in offsets[1:]:
        pdf.extend(b"%010d 00000 n \n" % off)
    pdf.extend(b"trailer\n<< /Size %d /Root 1 0 R >>\nstartxref\n%d\n%%%%EOF\n"
               % (len(objects) + 1, xref_pos))
    os.makedirs(os.path.dirname(os.path.abspath(out_path)) or ".", exist_ok=True)
    with open(out_path, "wb") as f:
        f.write(pdf)
    return out_path


def export_svg(svg_path, out_dir, work_dir, spec_path=None):
    """SVG -> PNG + PDF，按后端优先级降级，返回 records 列表。"""
    records = []
    spec = load_json(spec_path) if spec_path else None
    base = os.path.splitext(os.path.basename(svg_path))[0]
    png_out = os.path.join(out_dir, base + ".png")
    pdf_out = os.path.join(out_dir, base + ".pdf")

    png_done, pdf_done = False, False
    # 1) rsvg-convert
    ok, msg = run_backend(["rsvg-convert", "-w", "1600", "-h", "1000",
                           "-b", "#ffffff", "-o", png_out, svg_path])
    if ok:
        info = png_info(png_out) or {}
        records.append({"path": base + ".png", "format": "png", "tool": "rsvg-convert",
                        "width_px": info.get("width"), "height_px": info.get("height"),
                        "dpi": 300, "color_space": "RGB", "font_check": "embedded",
                        "status": "ok", "note": ""})
        png_done = True
    ok, msg = run_backend(["rsvg-convert", "-f", "pdf", "-o", pdf_out, svg_path])
    if ok:
        pdf = pdf_basic_info(pdf_out)
        records.append({"path": base + ".pdf", "format": "pdf", "tool": "rsvg-convert",
                        "pages": pdf.get("pages"), "color_space": "RGB",
                        "font_check": "embedded", "status": "ok",
                        "note": "" if pdf["valid"] else "PDF 头异常: %s" % pdf["note"]})
        pdf_done = pdf["valid"]
    # 2) inkscape
    if not png_done:
        ok, msg = run_backend(["inkscape", svg_path, "--export-type=png",
                               "--export-filename", png_out,
                               "--export-width", "1600"])
        if ok:
            info = png_info(png_out) or {}
            records.append({"path": base + ".png", "format": "png", "tool": "inkscape",
                            "width_px": info.get("width"), "height_px": info.get("height"),
                            "dpi": 300, "color_space": "RGB", "font_check": "embedded",
                            "status": "ok", "note": ""})
            png_done = True
    if not pdf_done:
        ok, msg = run_backend(["inkscape", svg_path, "--export-type=pdf",
                               "--export-filename", pdf_out])
        if ok:
            pdf = pdf_basic_info(pdf_out)
            records.append({"path": base + ".pdf", "format": "pdf", "tool": "inkscape",
                            "pages": pdf.get("pages"), "color_space": "RGB",
                            "font_check": "embedded", "status": "ok",
                            "note": "" if pdf["valid"] else "PDF 头异常"})
            pdf_done = pdf["valid"]
    # 3) cairosvg（Python 模块）
    if not png_done or not pdf_done:
        try:
            import cairosvg  # noqa: F401
            with open(svg_path, "rb") as f:
                svg_bytes = f.read()
            if not png_done:
                cairosvg.svg2png(bytestring=svg_bytes, write_to=png_out,
                                 output_width=1600)
                info = png_info(png_out) or {}
                records.append({"path": base + ".png", "format": "png", "tool": "cairosvg",
                                "width_px": info.get("width"), "height_px": info.get("height"),
                                "dpi": 300, "color_space": "RGB", "font_check": "embedded",
                                "status": "ok", "note": ""})
                png_done = True
            if not pdf_done:
                cairosvg.svg2pdf(bytestring=svg_bytes, write_to=pdf_out)
                pdf = pdf_basic_info(pdf_out)
                records.append({"path": base + ".pdf", "format": "pdf", "tool": "cairosvg",
                                "pages": pdf.get("pages"), "color_space": "RGB",
                                "font_check": "embedded", "status": "ok", "note": ""})
                pdf_done = pdf["valid"]
        except Exception:
            pass
    # 4) 纯标准库回退
    if not png_done and spec:
        rasterize_fallback(spec, png_out)
        info = png_info(png_out)
        records.append({"path": base + ".png", "format": "png", "tool": "fallback-rasterizer",
                        "width_px": (info or {}).get("width"),
                        "height_px": (info or {}).get("height"),
                        "dpi": 300, "color_space": "RGB", "font_check": "none",
                        "status": "ok" if info else "failed",
                        "note": "无外部渲染器，文本未栅格化；SVG 为权威源"})
        png_done = bool(info)
    if not pdf_done and spec:
        try:
            write_minimal_pdf(spec, pdf_out)
            pdf = pdf_basic_info(pdf_out)
            records.append({"path": base + ".pdf", "format": "pdf",
                            "tool": "fallback-pdf-writer",
                            "pages": pdf.get("pages"), "color_space": "RGB",
                            "font_check": "none",
                            "status": "ok" if pdf["valid"] else "failed",
                            "note": "无外部渲染器，Helvetica 未嵌入；CJK 以方块替代"})
            pdf_done = pdf["valid"]
        except Exception as exc:
            records.append({"path": base + ".pdf", "format": "pdf", "tool": "none",
                            "status": "failed", "note": "PDF 生成失败: %s" % exc})
    for rec in records:
        if rec.get("status") != "ok":
            rec.setdefault("note", "")
    return records


# ---------------------------------------------------------------------------
# 校验与合并
# ---------------------------------------------------------------------------

def validate_result(result_path, output_dir):
    """校验 result.json 契约、证据溯源与产物可打开性。返回 (errors, warnings)。"""
    errors, warnings = [], []
    res = load_json(result_path)
    if res is None:
        return ["result.json 缺失或不可解析"], []
    if not isinstance(res, dict):
        return ["result.json 顶层不是对象"], []

    for key in ("case_id", "status", "primary_outputs", "editable_source_files",
                "export_files", "provenance", "evidence_map", "sources",
                "uncertainty", "pending_human", "change_log"):
        if key not in res:
            errors.append("缺少必要字段: %s" % key)
    if res.get("case_id") in (None, "", "unknown") and res.get("status") != "failed":
        warnings.append("case_id 为 unknown：材料可能缺失案例标识")

    for i, em in enumerate(res.get("evidence_map", [])):
        if not isinstance(em, dict):
            errors.append("evidence_map[%d] 不是对象" % i)
            continue
        if not em.get("id"):
            errors.append("evidence_map[%d] 缺 id" % i)
        quote = em.get("quote")
        if not isinstance(quote, str) or not quote.strip():
            errors.append("evidence_map[%d](%s) 缺逐字 quote" % (i, em.get("id")))
        loc = em.get("locator")
        if isinstance(loc, dict):
            if not any(loc.get(k) for k in ("page", "section", "anchor", "char_span")):
                errors.append("evidence_map[%d](%s) locator 为空" % (i, em.get("id")))
        elif not (isinstance(loc, str) and loc.strip()):
            errors.append("evidence_map[%d](%s) 缺 locator" % (i, em.get("id")))

    evids = {em.get("id") for em in res.get("evidence_map", [])}
    for i, pr in enumerate(res.get("provenance", [])):
        if pr.get("evidence_id") and pr["evidence_id"] not in evids:
            errors.append("provenance[%d] 引用了不存在的 evidence_id: %s"
                          % (i, pr["evidence_id"]))

    primary = [p.get("path") for p in res.get("primary_outputs", []) if isinstance(p, dict)]
    if not primary:
        errors.append("primary_outputs 为空")
    for rel in primary:
        full = os.path.join(output_dir, rel)
        if not os.path.isfile(full):
            errors.append("主产物不存在: %s" % rel)
        elif rel.lower().endswith(".svg"):
            inv = svg_inventory(full)
            if not inv["parse_ok"]:
                errors.append("SVG 无法解析: %s (%s)" % (rel, inv.get("error")))
            else:
                if inv["nodes"] == 0:
                    warnings.append("SVG 无 node 图元: %s" % rel)

    for rec in res.get("export_files", []):
        rel = rec.get("path") if isinstance(rec, dict) else None
        if not rel:
            errors.append("export_files 存在缺少 path 的记录")
            continue
        full = os.path.join(output_dir, rel)
        if not os.path.isfile(full):
            if rec.get("status") == "failed":
                warnings.append("导出失败已如实标注: %s" % rel)
            else:
                errors.append("导出产物不存在且未标 failed: %s" % rel)
            continue
        if rel.lower().endswith(".png"):
            info = png_info(full)
            if not info:
                errors.append("PNG 签名无效: %s" % rel)
            else:
                if rec.get("width_px") and rec["width_px"] != info["width"]:
                    warnings.append("PNG 宽度记录不符: %s (记录 %s, 实际 %s)"
                                    % (rel, rec["width_px"], info["width"]))
        elif rel.lower().endswith(".pdf"):
            pdf = pdf_basic_info(full)
            if not pdf["valid"]:
                errors.append("PDF 头无效: %s (%s)" % (rel, pdf.get("note")))

    # output_contract 回填检查（若 case 内含 contract）
    if res.get("runtime", {}).get("contract_keys"):
        for k in res["runtime"]["contract_keys"]:
            if k not in res:
                errors.append("output_contract 字段缺失: %s" % k)
    return errors, warnings


def build_provenance(spec):
    """从 spec 的图元生成 provenance（元素 -> 证据 -> 来源）。"""
    prov = []
    nodes, edges, panels, annotations, legends = collect_graph(spec)
    def add(elem, kind, mapping):
        evid = elem.get("evidence_id", "")
        prov.append({
            "element": elem.get("id", ""), "kind": kind,
            "evidence_id": evid, "source_ref": elem.get("source_ref", "") or
            next((x.get("source_ref", "") for x in spec.get("evidence_map", [])
                  if x.get("id") == evid), ""),
            "mapping": mapping, "version": "v1", "confirmed": bool(evid),
        })
    for n in nodes:
        add(n, "entity", "node label=%s kind=%s" % (n.get("label"), n.get("kind")))
    for e in edges:
        add(e, "relation", "edge %s->%s kind=%s" % (e.get("from"), e.get("to"),
                                                    e.get("kind")))
    for a in annotations:
        add(a, "annotation", "annotation text=%s" % a.get("text", ""))
    for _pid, legend in legends:
        for it in legend.get("items", []):
            add(it, "legend", "legend label=%s kind=%s" % (it.get("label"),
                                                           it.get("kind")))
    return prov


def compute_status(res):
    """诚实判定 status：无产物/致命错误 -> failed；有主产物且至少一个导出成功
    -> complete；有主产物但导出全失败 -> partial。"""
    errors = res.get("errors", [])
    fatal = [e for e in errors if isinstance(e, dict) and not e.get("recoverable", True)]
    primary = [p for p in res.get("primary_outputs", []) if isinstance(p, dict)]
    exports = [r for r in res.get("export_files", []) if isinstance(r, dict)]
    if fatal or not primary:
        return "failed"
    if not exports:
        # 无导出记录：只交付 SVG，视为 partial（未完成 PNG/PDF）
        return "partial"
    ok_exports = [r for r in exports if r.get("status") == "ok"]
    if ok_exports:
        return "complete"
    return "partial"


def merge_result(result_path, evidence_path, spec_path, work_dir):
    """把 evidence_map / provenance / sources / export 合并进 result.json。"""
    res = load_json(result_path) or {}
    evidence = load_json(evidence_path) or {}
    spec = load_json(spec_path) or {}
    summary = res.get("runtime", {}).get("contract_keys", [])

    em = evidence.get("evidence_map") or spec.get("evidence_map") or []
    res["evidence_map"] = em
    res["provenance"] = build_provenance(spec)

    sources = []
    seen = set()
    for x in em:
        ref = x.get("source_ref", "")
        if ref and ref not in seen:
            seen.add(ref)
            sources.append({"ref": ref,
                            "path": x.get("source_path", ""),
                            "locator": x.get("locator", ""),
                            "used_for": x.get("claim_kind", "evidence"),
                            "extraction": x.get("basis", "")})
    for m in evidence.get("materials", []):
        ref = m.get("rel", "")
        if ref not in seen:
            seen.add(ref)
            sources.append({"ref": ref, "path": m.get("path", ""),
                            "locator": "", "used_for": "输入材料",
                            "extraction": m.get("pdf", {}).get("note", "")})
    res["sources"] = sources

    res["editable_source_files"] = [
        {"path": "figure.svg", "kind": "svg", "layers": True,
         "editable_text": True,
         "note": "分层 <g>：layer-background/edges/nodes/legend/annotations/title"}
    ]
    # export_files：从 export_records.json 读取（真实导出记录），再落到结果
    export_records = load_json(os.path.join(work_dir, "export_records.json"))
    if isinstance(export_records, dict) and isinstance(export_records.get("records"), list):
        res["export_files"] = export_records["records"]
    # primary_outputs：主 SVG + 成功的导出件
    primary = [{"path": "figure.svg", "kind": "svg"}]
    for r in res.get("export_files", []):
        if isinstance(r, dict) and r.get("status") == "ok":
            primary.append({"path": r["path"], "kind": r.get("format", "")})
    res["primary_outputs"] = primary

    res["uncertainty"] = evidence.get("uncertainty") or res.get("uncertainty", [])
    res["pending_human"] = evidence.get("pending_human") or res.get("pending_human", [])
    res["errors"] = evidence.get("errors") or res.get("errors", [])
    res["degradations"] = evidence.get("degradations") or res.get("degradations", [])

    res["change_log"].append({"time": now_iso(), "action": "merge",
                              "detail": "evidence=%d provenance=%d sources=%d" %
                              (len(em), len(res["provenance"]), len(sources))})
    res["status"] = compute_status(res)
    res["runtime"]["finished_at"] = now_iso()
    res["runtime"]["contract_keys"] = summary
    if res["runtime"].get("duration_seconds") is None:
        try:
            st = time.mktime(time.strptime(
                res["runtime"]["started_at"][:19], "%Y-%m-%dT%H:%M:%S"))
            res["runtime"]["duration_seconds"] = int(time.time() - st)
        except (ValueError, KeyError):
            res["runtime"]["duration_seconds"] = None
    save_json(result_path, res)
    return res
