#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""core_impl.py — sci-figure-patcher 的实现层（薄 CLI 的支撑库）。

本包三条硬性设计原则：

1. 确定性（determinism）
   同一输入 + 同一脚本 + 同一环境 => 产物逐字节一致。
   - 全程不导入 random；如需“伪随机”一律用内容哈希派生。
   - JSON 固定 json.dumps(sort_keys=True, indent=2, ensure_ascii=False)，
     文本统一 UTF-8、LF 行尾、末尾换行。
   - 元素 ID 与布局位置由“排序 + 内容哈希”决定，与进程/时刻无关。
   - result.json 不写墙钟时间；change_log 用 step/version 序号代替 time 字段，
     这是为换取逐字节可复现而做的显式取舍（见 SKILL.md §7）。

2. 局部修改（local patch）
   对既有 SVG 做“定点补丁”：只替换命中片段的文本/属性/样式，其余字节尽量
   原样保留；每个补丁记录 old/new 与命中元素 ID，可独立复核。补丁后重新
   XML 解析确认良构，失败不改写源文件。

3. 连续版本保护（versioning）
   原文件只读、从不覆盖；每次修改产出新的版本文件（figure.svg -> figure.v2.svg
   -> figure.v3.svg），version_history 记录父子关系，change_log 逐条记录动作。

仅用 Python 标准库；PNG/PDF 导出经 subprocess 调用外部渲染器
（rsvg-convert / inkscape / ImageMagick），缺渲染器时如实降级、不伪造产物。
"""

import hashlib
import json
import math
import os
import re
import shutil
import subprocess
import sys
import xml.etree.ElementTree as ET

HERE = os.path.dirname(os.path.abspath(__file__))

STATUS_OK = "complete"
STATUS_PARTIAL = "partial"
STATUS_FAILED = "failed"
STATUS_INSUFFICIENT = "insufficient_evidence"
STATUS_INPUT_ERROR = "input_error"

# 固定配色：图例 swatch 与实体 fill 同源，保证“图例=数据”一致。
PALETTE = {
    "protein": "#4C72B0",
    "gene": "#55A868",
    "small_molecule": "#C44E52",
    "complex": "#8172B2",
    "pathway": "#CCB974",
    "cell": "#64B5CD",
    "disease": "#D97777",
    "process": "#8C8C8C",
    "default": "#7F7F7F",
}

# 关系 -> (颜色, 箭头, 线型)。箭头语义区分激活/抑制/绑定等，避免倒置混淆。
EDGE_STYLES = {
    "activation": ("#2CA02C", "arrow", "none"),
    "inhibition": ("#D62728", "bar", "none"),
    "binding": ("#8C564B", "none", "4,4"),
    "phosphorylation": ("#E377C2", "arrow", "2,3"),
    "causal": ("#17BECF", "arrow", "none"),
    "default": ("#7F7F7F", "none", "none"),
}


# --------------------------------------------------------------------------- #
# 确定性原语
# --------------------------------------------------------------------------- #
def sha1_hex(text):
    """稳定哈希：元素 ID、颜色等派生都走这里，替代随机。"""
    return hashlib.sha1(str(text).encode("utf-8")).hexdigest()


def stable_id(prefix, text):
    """从内容派生 8 位短 ID，同一内容永远同一 ID。"""
    return "%s-%s" % (prefix, sha1_hex(text)[:8])


def now_iso():
    """占位：本包不把墙钟时间写入 result.json；保留函数仅为兼容旧调用。"""
    return None


def read_text_safe(path, cap=8 * 1024 * 1024):
    """按多编码容错读取文本；超 cap 时截断读取并返回 None 标记。"""
    if not path or not os.path.exists(path):
        return ""
    size = os.path.getsize(path)
    if size > cap:
        with open(path, "rb") as f:
            head = f.read(cap)
        for enc in ("utf-8-sig", "utf-8", "gb18030", "latin-1"):
            try:
                return head.decode(enc) + "\n<!-- 文件过大，仅读取前 %d 字节 -->" % cap
            except Exception:
                continue
        return head.decode("utf-8", errors="replace")
    data = open(path, "rb").read()
    for enc in ("utf-8-sig", "utf-8", "gb18030", "latin-1"):
        try:
            return data.decode(enc)
        except Exception:
            continue
    return data.decode("utf-8", errors="replace")


def load_json(path, default=None):
    """容错 JSON 读取；坏 JSON 返回 default，不抛异常。"""
    if not path or not os.path.exists(path):
        return default
    raw = read_text_safe(path)
    try:
        return json.loads(raw)
    except Exception:
        # 尝试剥离 BOM / 常见坏尾字符后重试一次
        for fixed in (raw.lstrip("\ufeff"), raw.strip().rstrip(",\x00")):
            try:
                return json.loads(fixed)
            except Exception:
                continue
        return default


def save_json(path, obj):
    """确定性落盘：排序键 + 2 空格缩进 + LF + 末尾换行。"""
    d = os.path.dirname(os.path.abspath(path))
    if d:
        os.makedirs(d, exist_ok=True)
    text = json.dumps(obj, ensure_ascii=False, sort_keys=True, indent=2)
    with open(path, "w", encoding="utf-8", newline="\n") as f:
        f.write(text + "\n")


def xml_escape(s):
    """文本节点转义。"""
    return (str(s).replace("&", "&amp;")
            .replace("<", "&lt;")
            .replace(">", "&gt;"))


def xml_attr(s):
    """属性值转义。"""
    return (str(s).replace("&", "&amp;")
            .replace("<", "&lt;")
            .replace(">", "&gt;")
            .replace('"', "&quot;")
            .replace("'", "&#39;"))


def sort_key(value):
    """跨类型稳定排序键，避免 dict/list 混合排序报错。"""
    if value is None:
        return (0, "")
    if isinstance(value, bool):
        return (1, str(value))
    if isinstance(value, (int, float)):
        return (2, "%020f" % value)
    return (3, str(value))


# --------------------------------------------------------------------------- #
# 输入发现与案例扫描
# --------------------------------------------------------------------------- #
def discover_inputs(input_dir):
    """扫描 /input：定位 case.json/task.md，收集其余材料文件。"""
    input_dir = os.path.abspath(input_dir or "/input")
    case_path = os.path.join(input_dir, "case.json")
    task_path = os.path.join(input_dir, "task.md")
    warnings = []
    materials = []
    if not os.path.isdir(input_dir):
        warnings.append("输入目录不存在: %s" % input_dir)
        return case_path, task_path, materials, warnings
    for root, dirs, files in os.walk(input_dir):
        dirs.sort()
        files.sort()
        for fn in files:
            p = os.path.join(root, fn)
            if fn in ("case.json", "task.md"):
                continue
            if os.path.getsize(p) == 0:
                warnings.append("空文件跳过: %s" % p)
                continue
            materials.append(p)
    return case_path, task_path, materials, warnings


def _first_key(obj, candidates):
    if not isinstance(obj, dict):
        return None
    for k in candidates:
        v = obj.get(k)
        if v not in (None, ""):
            return v
    return None


def scan_case_and_task(case_path, task_path):
    """抽取 case_id、output_contract、材料路径、指令/补丁线索。"""
    summary = {
        "case_id": "unknown",
        "case_keys": [],
        "task_keys": [],
        "output_contract": {},
        "instructions": [],
        "materials_hint": [],
    }
    case_obj = load_json(case_path)
    if isinstance(case_obj, dict):
        cid = _first_key(case_obj, ("case_id", "id", "challenge_id", "caseId", "armiId"))
        summary["case_id"] = str(cid) if cid not in (None, "") else "unknown"
        summary["case_keys"] = sorted(k for k in case_obj if isinstance(k, str))
        oc = case_obj.get("output_contract")
        if isinstance(oc, dict):
            summary["output_contract"] = oc
        for key in ("materials", "inputs", "files", "figures", "assets"):
            v = case_obj.get(key)
            if isinstance(v, list):
                summary["materials_hint"].extend(str(x) for x in v)
            elif isinstance(v, str) and v:
                summary["materials_hint"].append(v)
        for key in ("instructions", "edits", "modifications", "patches", "changes",
                    "patch", "edit", "task", "notes"):
            v = case_obj.get(key)
            if isinstance(v, (list, dict)):
                summary["instructions"].append({"key": key, "value": v})
            elif isinstance(v, str) and v.strip():
                summary["instructions"].append({"key": key, "value": v.strip()})
    task_text = read_text_safe(task_path) if os.path.exists(task_path) else ""
    if task_text.strip():
        summary["task_keys"] = ["task.md"]
    return summary


def extract_contract(case_obj):
    """读取 output_contract，缺失时返回空 dict（后续用默认字段补齐）。"""
    if not isinstance(case_obj, dict):
        return {}
    oc = case_obj.get("output_contract")
    return oc if isinstance(oc, dict) else {}


# --------------------------------------------------------------------------- #
# 结果骨架与版本
# --------------------------------------------------------------------------- #
def make_skeleton(summary):
    """构造合法 partial 结果，先把所有必需字段占位，后续只做增量。"""
    summary = summary or {}
    contract = summary.get("output_contract") or {}
    res = {
        "case_id": summary.get("case_id", "unknown"),
        "status": STATUS_PARTIAL,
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
        "version_history": [],
        "runtime": {
            "case_keys": summary.get("case_keys", []),
            "task_keys": summary.get("task_keys", []),
            "deterministic": True,
        },
    }
    # output_contract 里的未知键原样保留，值缺失用 null
    for k, v in contract.items():
        if k not in res:
            res[k] = v if v is not None else None
    res["change_log"].append({
        "step": 1, "action": "scaffold", "detail": "落盘 partial 结果骨架",
        "version": "v1",
    })
    return res


def infer_next_version_path(base_path):
    """由文件名纯函数推导下一版本路径（不依赖可变状态）。"""
    base = os.path.abspath(base_path)
    stem, ext = os.path.splitext(base)
    m = re.search(r"\.v(\d+)$", stem)
    if m:
        n = int(m.group(1)) + 1
        stem = stem[:m.start()]
    else:
        n = 2
    return "%s.v%d%s" % (stem, n, ext)


# --------------------------------------------------------------------------- #
# SVG 解析与清单
# --------------------------------------------------------------------------- #
def parse_svg_text(text):
    """解析 SVG 文本为 ElementTree 根；失败抛 ET.ParseError。"""
    cleaned = text
    # ElementTree 不解析外部实体/DOCTYPE，先安全移除 doctype
    cleaned = re.sub(r"<!DOCTYPE[^>]*>", "", cleaned, flags=re.IGNORECASE)
    return ET.fromstring(cleaned)


def svg_inventory(svg_path):
    """返回 SVG 的可编辑清单：元素计数、id 列表、逐元素摘要。"""
    if not svg_path or not os.path.exists(svg_path):
        return {"path": svg_path, "ok": False, "error": "文件不存在"}
    text = read_text_safe(svg_path)
    try:
        root = parse_svg_text(text)
    except ET.ParseError as e:
        return {"path": svg_path, "ok": False, "error": "XML 解析失败: %s" % e}
    ids = []
    counts = {}
    elements = []
    for el in root.iter():
        tag = (el.tag or "").split("}")[-1]
        counts[tag] = counts.get(tag, 0) + 1
        eid = el.get("id")
        if eid:
            ids.append(eid)
            inner = "".join(el.itertext()).strip()
            elements.append({
                "id": eid, "tag": tag, "text": inner[:120],
                "evidence_id": el.get("data-evidence-id", ""),
                "source_ref": el.get("data-source-ref", ""),
                "attrs": {k: v for k, v in (el.attrib or {}).items()},
            })
    return {"path": svg_path, "ok": True, "ids": ids, "counts": counts,
            "elements": elements, "bytes": len(text.encode("utf-8"))}


def read_svg_size(svg_path):
    """读取 SVG width/height/viewBox，供导出设定像素尺寸。"""
    text = read_text_safe(svg_path)
    try:
        root = parse_svg_text(text)
    except ET.ParseError:
        root = None
    w = h = None
    if root is not None:
        w = root.get("width"); h = root.get("height")
    if w is None or h is None:
        m = re.search(r'viewBox\s*=\s*["\']\s*[\d.\-]+\s+[\d.\-]+\s+([\d.]+)\s+([\d.]+)', text)
        if m:
            w, h = float(m.group(1)), float(m.group(2))
    try:
        w = int(round(float(str(w).replace("px", ""))))
        h = int(round(float(str(h).replace("px", ""))))
    except Exception:
        w, h = 1600, 1000
    return max(1, w), max(1, h)


# --------------------------------------------------------------------------- #
# 局部补丁（文本级定点修改）
# --------------------------------------------------------------------------- #
def find_open_tag(text, eid):
    """定位含 id="eid" 的开标签（支持单/双引号）。"""
    esc = re.escape(str(eid))
    pat = re.compile(
        r'<(?P<tag>[A-Za-z][\w:.\-]*)'
        r'(?P<attrs>[^<>]*\bid\s*=\s*["\']' + esc + r'["\'][^<>]*)>'
    )
    return pat.search(text)


def _find_close_tag(text, tag, start):
    """从 start 起平衡匹配闭合标签，返回 match。"""
    open_pat = re.compile(r'<\s*' + re.escape(tag) + r'(?:\s[^<>]*)?>')
    close_pat = re.compile(r'</\s*' + re.escape(tag) + r'\s*>')
    depth = 1
    pos = start
    cm = None
    while depth > 0:
        om = open_pat.search(text, pos)
        c2 = close_pat.search(text, pos)
        if c2 is None:
            return None
        if om is not None and om.start() < c2.start():
            depth += 1
            pos = om.end()
        else:
            depth -= 1
            cm = c2
            pos = c2.end()
    return cm


def _apply_text_patch(svg_text, m, new_text, raw=False):
    tag = m.group("tag")
    start = m.end()
    cm = _find_close_tag(svg_text, tag, start)
    if cm is None:
        return None, None, "未找到闭合标签 </%s>" % tag
    inner = svg_text[start:cm.start()]
    old = inner.strip()
    new_inner = new_text if raw else xml_escape(new_text)
    replaced = svg_text[:start] + new_inner + svg_text[cm.start():]
    return replaced, old, None


def _apply_attr_patch(svg_text, m, name, value):
    open_tag = m.group(0)
    attr_pat = re.compile(r'\b' + re.escape(name) + r'\s*=\s*(["\'])(.*?)\1')
    am = attr_pat.search(open_tag)
    old = am.group(2) if am else None
    if am:
        new_open = attr_pat.sub(
            lambda mm: name + '="' + xml_attr(value) + '"', open_tag, count=1)
    else:
        new_open = open_tag[:-1] + " " + name + '="' + xml_attr(value) + '"' + ">"
    replaced = svg_text[:m.start()] + new_open + svg_text[m.end():]
    return replaced, old, None


def _apply_style_patch(svg_text, m, prop, value):
    open_tag = m.group(0)
    style_pat = re.compile(r'\bstyle\s*=\s*(["\'])(.*?)\1')
    sm = style_pat.search(open_tag)
    if not sm:
        # 无 style 属性则新增
        return _apply_attr_patch(svg_text, m, "style", "%s:%s" % (prop, value))
    style_content = sm.group(2)
    prop_pat = re.compile(r'(^|;)\s*' + re.escape(prop) + r'\s*:[^;]*')
    old = None
    pm = prop_pat.search(style_content)
    if pm:
        old = style_content[pm.start():pm.end()].split(":", 1)[1].strip()
        new_style = prop_pat.sub(
            lambda mm: mm.group(1) + prop + ":" + str(value), style_content, count=1)
    else:
        sep = "" if (not style_content or style_content.endswith(";")) else ";"
        new_style = style_content + sep + "%s:%s" % (prop, value)
    new_open = open_tag.replace(style_content, new_style, 1)
    replaced = svg_text[:m.start()] + new_open + svg_text[m.end():]
    return replaced, old, None


def apply_one_patch(svg_text, patch):
    """应用单个补丁；返回 (new_text, record)。record.ok 表示是否命中。"""
    eid = patch.get("id")
    if not eid:
        return svg_text, {"id": eid, "ok": False, "error": "补丁缺 id", "patch": patch}
    kind = patch.get("kind", "text")
    m = find_open_tag(svg_text, eid)
    if not m:
        return svg_text, {"id": eid, "ok": False, "error": "未找到 id=%s" % eid,
                          "patch": patch}
    old_expected = patch.get("old")
    try:
        if kind == "text":
            new_text = patch.get("new", "")
            replaced, old, err = _apply_text_patch(svg_text, m, new_text,
                                                   bool(patch.get("raw")))
        elif kind == "attr":
            replaced, old, err = _apply_attr_patch(svg_text, m,
                                                   patch.get("attr"), patch.get("value"))
        elif kind == "style":
            replaced, old, err = _apply_style_patch(svg_text, m,
                                                    patch.get("prop"), patch.get("value"))
        else:
            return svg_text, {"id": eid, "ok": False, "error": "未知 kind=%s" % kind,
                              "patch": patch}
    except Exception as e:  # noqa: BLE001
        return svg_text, {"id": eid, "ok": False, "error": "应用异常: %s" % e,
                          "patch": patch}
    if err or replaced is None:
        return svg_text, {"id": eid, "ok": False, "error": err or "补丁失败",
                          "patch": patch}
    mismatch = None
    if old_expected is not None and str(old_expected) != str(old):
        mismatch = "期望 old=%r，实测 old=%r，仍按新值应用" % (old_expected, old)
    return replaced, {
        "id": eid, "ok": True, "kind": kind, "old": old,
        "new": patch.get("new", patch.get("value", "")),
        "mismatch": mismatch, "evidence_id": patch.get("evidence_id", ""),
        "source_ref": patch.get("source_ref", ""), "note": patch.get("note", ""),
    }


def apply_patches(svg_text, patches):
    """顺序应用一组补丁，逐个记录；任一步后 XML 仍须良构。"""
    current = svg_text
    records = []
    for p in patches:
        before = current
        current, rec = apply_one_patch(current, p)
        if rec.get("ok"):
            try:
                parse_svg_text(current)
            except ET.ParseError as e:
                current = before
                rec["ok"] = False
                rec["error"] = "补丁后 XML 良构性校验失败: %s" % e
        records.append(rec)
    return current, records


# --------------------------------------------------------------------------- #
# 确定性渲染（spec -> SVG）
# --------------------------------------------------------------------------- #
def _grid_positions(n, width, height, margin=140, gap=180):
    if n <= 0:
        return []
    cols = max(1, int(math.ceil(math.sqrt(n))))
    rows = int(math.ceil(n / cols))
    total_w = (cols - 1) * gap
    total_h = (rows - 1) * gap
    x0 = (width - total_w) / 2
    y0 = (height - total_h) / 2
    out = []
    for i in range(n):
        r, c = divmod(i, cols)
        out.append((x0 + c * gap, y0 + r * gap))
    return out


def _text_color(fill_hex):
    """按亮度选黑/白文字，保证对比度，纯函数。"""
    h = (fill_hex or "#7F7F7F").lstrip("#")
    if len(h) == 3:
        h = "".join(ch * 2 for ch in h)
    try:
        r, g, b = (int(h[i:i + 2], 16) for i in (0, 2, 4))
    except Exception:
        return "#000000"
    luminance = 0.299 * r + 0.587 * g + 0.114 * b
    return "#000000" if luminance > 150 else "#ffffff"


def _marker_defs(relations):
    seen = {}
    for rel in relations:
        style = EDGE_STYLES.get(rel.get("kind", "default"), EDGE_STYLES["default"])
        color, arrow, _dash = style
        if arrow in ("arrow", "bar") and color not in seen:
            seen[color] = arrow
    lines = []
    for color, arrow in sorted(seen.items(), key=lambda kv: kv[0]):
        cid = "m-%s" % sha1_hex(color)[:6]
        if arrow == "bar":
            lines.append(
                '<marker id="%s" viewBox="0 0 10 10" refX="9" refY="5" '
                'markerWidth="7" markerHeight="7" orient="auto-start-reverse">'
                '<path d="M 1 1 L 9 5 L 1 9 z" fill="%s"/></marker>' % (cid, color))
        else:
            lines.append(
                '<marker id="%s" viewBox="0 0 10 10" refX="9" refY="5" '
                'markerWidth="8" markerHeight="8" orient="auto-start-reverse">'
                '<path d="M 0 0 L 10 5 L 0 10 z" fill="%s"/></marker>' % (cid, color))
    return "\n".join(lines)


def _marker_id_for(rel):
    style = EDGE_STYLES.get(rel.get("kind", "default"), EDGE_STYLES["default"])
    return "m-%s" % sha1_hex(style[0])[:6]


def render_svg(spec, out_path):
    """把 figure_spec.json 渲染为分层、可编辑、确定性的 SVG。"""
    spec = spec or {}
    meta = spec.get("meta", {}) or {}
    width = int(meta.get("width", 1600) or 1600)
    height = int(meta.get("height", 1000) or 1000)
    bg = meta.get("background", "#ffffff")
    title = meta.get("title", "")
    skill_version = meta.get("skill_version", "2.1.0")

    entities = sorted(spec.get("entities", []), key=lambda e: str(e.get("id", "")))
    relations = sorted(spec.get("relations", []), key=lambda r: str(r.get("id", "")))
    legend_items = sorted(spec.get("legend", {}).get("items", []),
                          key=lambda x: str(x.get("id", "")))
    annotations = sorted(spec.get("annotations", []),
                         key=lambda x: str(x.get("id", "")))

    positions = _grid_positions(len(entities), width, height)
    pos_by_id = {}
    for ent, pos in zip(entities, positions):
        pos_by_id[str(ent.get("id"))] = pos

    L = []
    L.append('<?xml version="1.0" encoding="UTF-8"?>')
    L.append('<svg xmlns="http://www.w3.org/2000/svg" width="%d" height="%d" '
             'viewBox="0 0 %d %d" data-skill="sci-figure-patcher" '
             'data-version="%s" data-deterministic="true">'
             % (width, height, width, height, skill_version))
    L.append("<defs>")
    if relations:
        L.append(_marker_defs(relations))
    L.append("</defs>")

    L.append('<g id="layer-background" data-layer="background">')
    L.append('  <rect id="bg" x="0" y="0" width="%d" height="%d" fill="%s"/>'
             % (width, height, xml_attr(bg)))
    L.append("</g>")

    if relations:
        L.append('<g id="layer-edges" data-layer="edges">')
        for rel in relations:
            src = pos_by_id.get(str(rel.get("source")))
            tgt = pos_by_id.get(str(rel.get("target")))
            if src is None or tgt is None:
                continue
            style = EDGE_STYLES.get(rel.get("kind", "default"), EDGE_STYLES["default"])
            color, _arrow, dash = style
            eid = rel.get("id", "e-%d" % relations.index(rel))
            mid = ((src[0] + tgt[0]) / 2, (src[1] + tgt[1]) / 2)
            L.append('<g id="%s" class="edge" data-kind="%s" data-evidence-id="%s" '
                     'data-source-ref="%s">'
                     % (xml_attr(eid), xml_attr(rel.get("kind", "default")),
                        xml_attr(rel.get("evidence_id", "")),
                        xml_attr(rel.get("source_ref", ""))))
            L.append('  <path id="%s-path" d="M %.1f %.1f L %.1f %.1f" fill="none" '
                     'stroke="%s" stroke-width="2" marker-end="url(#%s)" '
                     'stroke-dasharray="%s"/>'
                     % (xml_attr(eid), src[0], src[1], tgt[0], tgt[1],
                        color, _marker_id_for(rel), dash))
            if rel.get("label"):
                L.append('  <text id="%s-label" x="%.1f" y="%.1f" text-anchor="middle" '
                         'font-family="sans-serif" font-size="15" fill="#333333">%s</text>'
                         % (xml_attr(eid), mid[0], mid[1] - 8,
                            xml_escape(str(rel["label"]))))
            L.append("</g>")
        L.append("</g>")

    if entities:
        L.append('<g id="layer-nodes" data-layer="nodes">')
        for ent in entities:
            eid = ent.get("id", "n-%d" % entities.index(ent))
            x, y = pos_by_id[str(eid)]
            label = str(ent.get("label", eid))
            kind = str(ent.get("kind", "default"))
            fill = ent.get("fill") or PALETTE.get(kind, PALETTE["default"])
            stroke = ent.get("stroke", "#333333")
            node_w = max(120, min(320, 16 * len(label) + 48))
            node_h = int(ent.get("height", 48))
            tcolor = _text_color(fill)
            L.append('<g id="%s" class="node" data-kind="%s" data-evidence-id="%s" '
                     'data-source-ref="%s">'
                     % (xml_attr(eid), xml_attr(kind),
                        xml_attr(ent.get("evidence_id", "")),
                        xml_attr(ent.get("source_ref", ""))))
            L.append('  <rect id="%s-box" x="%.1f" y="%.1f" width="%.1f" height="%.1f" '
                     'rx="8" fill="%s" stroke="%s" stroke-width="2"/>'
                     % (xml_attr(eid), x - node_w / 2, y - node_h / 2, node_w, node_h,
                        xml_attr(fill), xml_attr(stroke)))
            L.append('  <text id="%s-label" x="%.1f" y="%.1f" text-anchor="middle" '
                     'dominant-baseline="middle" font-family="sans-serif" font-size="18" '
                     'fill="%s">%s</text>'
                     % (xml_attr(eid), x, y + 1, tcolor, xml_escape(label)))
            L.append("</g>")
        L.append("</g>")

    if legend_items:
        L.append('<g id="layer-legend" data-layer="legend">')
        lx = 40
        ly = height - 40 - 32 * len(legend_items)
        L.append('  <rect id="legend-box" x="%d" y="%d" width="280" height="%d" '
                 'fill="#fafafa" stroke="#cccccc" stroke-width="1" rx="6"/>'
                 % (lx - 12, ly - 40, 34 * len(legend_items) + 24))
        for i, item in enumerate(legend_items):
            iy = ly + i * 34
            swatch = item.get("swatch") or PALETTE.get(item.get("kind", "default"),
                                                       PALETTE["default"])
            L.append('  <g id="%s" class="legend-item" data-evidence-id="%s" '
                     'data-source-ref="%s">'
                     % (xml_attr(item.get("id", "lg-%d" % (i + 1))),
                        xml_attr(item.get("evidence_id", "")),
                        xml_attr(item.get("source_ref", ""))))
            L.append('    <rect id="%s-swatch" x="%d" y="%d" width="20" height="14" '
                     'fill="%s" stroke="#999999" stroke-width="1"/>'
                     % (xml_attr(item.get("id", "lg-%d" % (i + 1))),
                        lx, iy - 10, xml_attr(swatch)))
            L.append('    <text id="%s-label" x="%d" y="%d" font-family="sans-serif" '
                     'font-size="15" fill="#222222">%s</text>'
                     % (xml_attr(item.get("id", "lg-%d" % (i + 1))),
                        lx + 30, iy + 1, xml_escape(str(item.get("label", "")))))
            L.append("  </g>")
        L.append("</g>")

    if annotations:
        L.append('<g id="layer-annotations" data-layer="annotations">')
        for i, ann in enumerate(annotations):
            ax = float(ann.get("x", 40))
            ay = float(ann.get("y", 60 + 28 * i))
            L.append('  <g id="%s" class="annotation" data-evidence-id="%s" '
                     'data-source-ref="%s">'
                     % (xml_attr(ann.get("id", "an-%d" % (i + 1))),
                        xml_attr(ann.get("evidence_id", "")),
                        xml_attr(ann.get("source_ref", ""))))
            L.append('    <text id="%s-label" x="%.1f" y="%.1f" font-family="sans-serif" '
                     'font-size="14" fill="#555555">%s</text>'
                     % (xml_attr(ann.get("id", "an-%d" % (i + 1))), ax, ay,
                        xml_escape(str(ann.get("label", "")))))
            L.append("  </g>")
        L.append("</g>")

    if title:
        L.append('<g id="layer-title" data-layer="title">')
        L.append('  <text id="title" x="%d" y="44" text-anchor="middle" '
                 'font-family="sans-serif" font-size="24" font-weight="bold" '
                 'fill="#111111">%s</text>'
                 % (width // 2, xml_escape(str(title))))
        L.append("</g>")

    L.append("</svg>")
    text = "\n".join(L) + "\n"
    d = os.path.dirname(os.path.abspath(out_path))
    if d:
        os.makedirs(d, exist_ok=True)
    with open(out_path, "w", encoding="utf-8", newline="\n") as f:
        f.write(text)
    return text


# --------------------------------------------------------------------------- #
# 导出（PNG/PDF，经外部渲染器）
# --------------------------------------------------------------------------- #
def _which(name):
    try:
        return shutil.which(name)
    except Exception:
        return None


def _is_imagemagick(convert_path):
    """Windows 的 convert.exe 是文件系统工具，须验证确为 ImageMagick。"""
    try:
        r = subprocess.run([convert_path, "-version"], capture_output=True,
                           text=True, timeout=10)
        return "ImageMagick" in (r.stdout or "") + (r.stderr or "")
    except Exception:
        return False


def find_renderer():
    """返回 (名称, 路径)；找不到返回 (None, None)。"""
    for name in ("rsvg-convert", "inkscape", "magick"):
        p = _which(name)
        if p:
            return name, p
    p = _which("convert")
    if p and _is_imagemagick(p):
        return "convert", p
    return None, None


def _run(cmd, timeout=120):
    try:
        r = subprocess.run(cmd, capture_output=True, text=True, timeout=timeout)
        return r.returncode == 0, (r.stderr or r.stdout or "").strip()[:400]
    except FileNotFoundError:
        return False, "渲染器不可用"
    except subprocess.TimeoutExpired:
        return False, "渲染超时"


def _export_png(renderer, path, svg, out_png, w, h):
    if renderer == "rsvg-convert":
        return _run([path, "-a", "-w", str(w), "-h", str(h), "-o", out_png, svg])
    if renderer == "inkscape":
        return _run([path, "--without-gui", "--export-type=png",
                     "--export-filename=" + out_png, "--export-width=" + str(w),
                     "--export-height=" + str(h), svg])
    if renderer in ("magick", "convert"):
        density = 300
        return _run([path, "-density", str(density), svg,
                     "-resize", "%dx%d" % (w, h), out_png])
    return False, "未知渲染器: %s" % renderer


def _export_pdf(renderer, path, svg, out_pdf):
    if renderer == "rsvg-convert":
        return _run([path, "-f", "pdf", "-o", out_pdf, svg])
    if renderer == "inkscape":
        return _run([path, "--without-gui", "--export-type=pdf",
                     "--export-filename=" + out_pdf, svg])
    if renderer in ("magick", "convert"):
        return _run([path, svg, out_pdf])
    return False, "未知渲染器: %s" % renderer


def export_svg(svg_path, out_dir, work_dir):
    """SVG -> PNG/PDF。缺渲染器或失败时诚实记录，不伪造文件。"""
    if not os.path.exists(svg_path):
        return [{"format": "png", "status": "failed", "reason": "SVG 不存在"},
                {"format": "pdf", "status": "failed", "reason": "SVG 不存在"}]
    w, h = read_svg_size(svg_path)
    stem = os.path.splitext(os.path.basename(svg_path))[0]
    png_path = os.path.join(out_dir, stem + ".png")
    pdf_path = os.path.join(out_dir, stem + ".pdf")
    renderer, path = find_renderer()
    records = []
    if not renderer:
        reason = "未找到可用渲染器（rsvg-convert/inkscape/ImageMagick），仅保留可编辑 SVG"
        records.append({"path": os.path.basename(png_path), "format": "png",
                        "status": "failed", "reason": reason, "tool": None,
                        "width_px": w, "height_px": h, "dpi": 300})
        records.append({"path": os.path.basename(pdf_path), "format": "pdf",
                        "status": "failed", "reason": reason, "tool": None})
        return records
    ok, msg = _export_png(renderer, path, svg_path, png_path, w, h)
    records.append({
        "path": os.path.basename(png_path), "format": "png", "status": "ok" if ok else "failed",
        "tool": renderer, "width_px": w, "height_px": h, "dpi": 300,
        "color_space": "RGB", "font_check": "rasterized",
        "note": "" if ok else msg,
    })
    ok, msg = _export_pdf(renderer, path, svg_path, pdf_path)
    records.append({
        "path": os.path.basename(pdf_path), "format": "pdf", "status": "ok" if ok else "failed",
        "tool": renderer, "vector": True,
        "note": "" if ok else msg,
    })
    return records


# --------------------------------------------------------------------------- #
# 校验
# --------------------------------------------------------------------------- #
REQUIRED_FIELDS = ("case_id", "status", "editable_source_files", "export_files",
                   "provenance", "sources", "uncertainty", "change_log")


def validate_result(result_path, output_dir):
    """校验 result.json 契约与产物可打开性；返回 (errors, warnings)。"""
    errors = []
    warnings = []
    if not result_path or not os.path.exists(result_path):
        return ["result.json 不存在"], []
    res = load_json(result_path)
    if not isinstance(res, dict):
        return ["result.json 不是 JSON 对象"], []
    for k in REQUIRED_FIELDS:
        if k not in res:
            errors.append("缺必需字段: %s" % k)
    if res.get("status") == STATUS_OK and res.get("case_id") in (None, "", "unknown"):
        warnings.append("status=complete 但 case_id 为 unknown")

    for i, ev in enumerate(res.get("evidence_map", []) or []):
        if not isinstance(ev, dict):
            errors.append("evidence_map[%d] 非对象" % i)
            continue
        if not ev.get("locator"):
            errors.append("evidence_map[%d] 缺 locator" % i)
        if not ev.get("quote"):
            errors.append("evidence_map[%d] 缺 quote" % i)

    out_dir = output_dir or os.path.dirname(result_path)
    for f in res.get("editable_source_files", []) or []:
        if not isinstance(f, dict) or not f.get("path"):
            continue
        full = os.path.join(out_dir, f["path"])
        if not os.path.exists(full):
            errors.append("editable_source_files 产物缺失: %s" % f["path"])
        elif str(f["path"]).lower().endswith(".svg"):
            inv = svg_inventory(full)
            if not inv.get("ok"):
                errors.append("SVG 不可解析: %s (%s)" % (f["path"], inv.get("error")))

    for f in res.get("export_files", []) or []:
        if not isinstance(f, dict):
            continue
        p, status = f.get("path"), f.get("status")
        if p and status != "failed":
            full = os.path.join(out_dir, p)
            if not os.path.exists(full):
                errors.append("export_files 产物缺失: %s" % p)

    if res.get("runtime", {}).get("deterministic") is not True:
        warnings.append("runtime.deterministic 未置 True，可能破坏复现性")
    return errors, warnings


# --------------------------------------------------------------------------- #
# 合并收尾
# --------------------------------------------------------------------------- #
def _normalize_items(obj):
    if isinstance(obj, dict):
        if "items" in obj:
            return list(obj["items"])
        if "evidence_map" in obj:
            return list(obj["evidence_map"])
        return []
    if isinstance(obj, list):
        return list(obj)
    return []


def _build_sources(evidence, used_paths):
    seen = {}
    for ev in evidence:
        if not isinstance(ev, dict):
            continue
        ref = ev.get("source_ref") or "unknown"
        if ref not in seen:
            seen[ref] = {"ref": ref, "path": ev.get("source_path", ""),
                         "locator": str(ev.get("locator", "")),
                         "used_for": ev.get("claim_kind", "")}
    out = []
    for key in sorted(seen, key=lambda k: str(k)):
        src = seen[key]
        out.append({"ref": src["ref"], "path": src["path"], "locator": src["locator"],
                    "used_for": src["used_for"]})
    return out


def _provenance_from_spec(spec):
    out = []
    for ent in sorted(spec.get("entities", []), key=lambda e: str(e.get("id", ""))):
        if ent.get("evidence_id") or ent.get("label") is not None:
            out.append({
                "element": ent.get("id", ""), "kind": "entity",
                "evidence_id": ent.get("evidence_id", ""),
                "source_ref": ent.get("source_ref", ""),
                "mapping": "node label=%s" % ent.get("label", ""),
                "version": "v1", "confirmed": bool(ent.get("evidence_id")),
            })
    for rel in sorted(spec.get("relations", []), key=lambda r: str(r.get("id", ""))):
        out.append({
            "element": rel.get("id", ""), "kind": "relation",
            "evidence_id": rel.get("evidence_id", ""),
            "source_ref": rel.get("source_ref", ""),
            "mapping": "%s -> %s [%s]" % (rel.get("source", ""), rel.get("target", ""),
                                          rel.get("kind", "")),
            "version": "v1", "confirmed": bool(rel.get("evidence_id")),
        })
    return out


def _basename_or_empty(p):
    return os.path.basename(str(p)) if p else ""


def _populate_files(res, out_dir, work_dir):
    """从产物目录/导出记录回填 editable_source_files 与 export_files。

    路径一律存相对 out_dir 的 basename，避免绝对路径进入 result.json，
    从而保证同一输入在任意目录重跑仍逐字节一致。
    """
    if os.path.isdir(out_dir):
        existing = {f.get("path") for f in res.get("editable_source_files", [])
                    if isinstance(f, dict)}
        for fn in sorted(os.listdir(out_dir)):
            if not fn.lower().endswith(".svg"):
                continue
            if fn in existing:
                continue
            inv = svg_inventory(os.path.join(out_dir, fn))
            res.setdefault("editable_source_files", []).append({
                "path": fn, "kind": "svg", "layers": True, "editable_text": True,
                "note": "" if inv.get("ok") else (inv.get("error") or ""),
            })

    rec_path = os.path.join(work_dir, "export_records.json") if work_dir else ""
    export_doc = load_json(rec_path)
    records = export_doc.get("records", []) if isinstance(export_doc, dict) else []
    existing = {f.get("path") for f in res.get("export_files", [])
                if isinstance(f, dict)}
    for rec in records:
        if not isinstance(rec, dict):
            continue
        p = rec.get("path")
        if not p:
            continue
        if p not in existing:
            rec = dict(rec)
            rec["path"] = _basename_or_empty(p)
            res.setdefault("export_files", []).append(rec)
    # 导出记录缺失但产物已存在时补一条诚实记录
    if os.path.isdir(out_dir) and not res.get("export_files"):
        for fn in sorted(os.listdir(out_dir)):
            low = fn.lower()
            if low.endswith(".png") or low.endswith(".pdf"):
                res.setdefault("export_files", []).append({
                    "path": fn, "format": low.rsplit(".", 1)[1],
                    "status": "ok", "note": "由产物目录发现",
                })
    return res


def merge_result(result_path, evidence_path, spec_path, patches_path, work_dir):
    """把 evidence/spec/patch 报告合并进 result.json，置 status 与版本史。"""
    res = load_json(result_path) or make_skeleton({})
    if not os.path.exists(result_path):
        save_json(result_path, res)

    out_dir = os.path.dirname(os.path.abspath(result_path)) or "."
    evidence = _normalize_items(load_json(evidence_path))
    spec = load_json(spec_path) or {}
    patch_report = load_json(patches_path) or {}
    if not isinstance(patch_report, dict):
        patch_report = {}
    applied = patch_report.get("applied", [])
    if not isinstance(applied, list):
        applied = []
    # 兼容两种输入：patch_report.json（含 applied）或 patches.json（含 patches）
    if not applied and isinstance(patch_report.get("patches"), list):
        patch_doc = patch_report
    else:
        patch_doc = patch_report.get("patch_doc", {})
        if not isinstance(patch_doc, dict):
            patch_doc = {}

    res["evidence_map"] = sorted(evidence, key=lambda e: str(e.get("id", "")))

    # sources：evidence 同源去重
    used = set()
    res["sources"] = _build_sources(evidence, used)

    # provenance：spec 实体/关系 + 补丁修改记录
    prov = _provenance_from_spec(spec)
    for rec in applied:
        if not isinstance(rec, dict) or not rec.get("ok"):
            continue
        prov.append({
            "element": rec.get("id", ""), "kind": "patch",
            "evidence_id": rec.get("evidence_id", ""),
            "source_ref": rec.get("source_ref", ""),
            "mapping": "%s: %s -> %s" % (rec.get("kind", "text"),
                                         rec.get("old"), rec.get("new")),
            "version": "v2", "confirmed": bool(rec.get("evidence_id")),
        })
    res["provenance"] = prov

    # 回填可编辑源文件与导出件（相对路径，保证确定性）
    res = _populate_files(res, out_dir, work_dir)

    # version_history：base=v1 -> patched=v2（路径只存 basename，纯函数）
    base_name = _basename_or_empty(patch_report.get("base"))
    out_name = _basename_or_empty(patch_report.get("output"))
    vh = [{"version": "v1", "input": None, "output": base_name,
           "action": "base", "parent": None}]
    if applied:
        vh.append({"version": "v2", "input": base_name,
                   "output": out_name, "action": "patch", "parent": "v1"})
    res["version_history"] = vh

    # change_log：以序号记录，不写墙钟时间
    step = 1
    log = [{"step": step, "action": "scaffold", "detail": "落盘 partial 结果骨架",
            "version": "v1"}]
    if evidence:
        step += 1
        log.append({"step": step, "action": "extract", "version": "v1",
                    "detail": "抽取证据 %d 条" % len(evidence)})
    if patch_report.get("applied") or patch_report.get("failed"):
        step += 1
        ok_n = sum(1 for r in patch_report.get("applied", []) if r.get("ok"))
        fail_n = sum(1 for r in patch_report.get("failed", []) if not r.get("ok"))
        log.append({"step": step, "action": "patch", "version": "v2",
                    "detail": "应用补丁 %d 成功 / %d 失败" % (ok_n, fail_n)})
    step += 1
    log.append({"step": step, "action": "merge", "version": "v2",
                "detail": "合并 evidence/spec/patch 报告，置 status"})
    res["change_log"] = log

    # 主产物：优先可编辑 SVG，其次导出件
    primary = []
    for f in res.get("editable_source_files", []) or []:
        primary.append({"path": f.get("path", ""), "kind": "svg"})
    if not primary:
        for f in res.get("export_files", []) or []:
            if f.get("status") != "failed" and f.get("path"):
                primary.append({"path": f["path"], "kind": f.get("format", "")})
    res["primary_outputs"] = primary

    # status 判定：补丁全成功且有可编辑源 -> complete；缺证据仍可 complete 但降级提示
    failed_patches = [r for r in applied if not r.get("ok")]
    if res.get("errors") or failed_patches:
        res["status"] = STATUS_PARTIAL
    elif res.get("editable_source_files"):
        res["status"] = STATUS_OK
    else:
        res["status"] = STATUS_PARTIAL

    # 缺证据/缺补丁时如实写入 uncertainty（按 item 去重，保证重跑不累积）
    unc = res.setdefault("uncertainty", [])
    unc_items = {u.get("item") for u in unc if isinstance(u, dict)}

    def _add_unc(item, reason, impact, mitigation):
        if item not in unc_items:
            unc.append({"item": item, "reason": reason, "impact": impact,
                        "mitigation": mitigation})
            unc_items.add(item)

    if not evidence:
        _add_unc("evidence", "未提供 evidence_map.json",
                 "provenance 无法逐条溯源", "补足证据后重跑 merge")
    if not applied and not patch_doc:
        _add_unc("patches", "未提供补丁文档或补丁报告",
                 "版本历史仅含 base v1", "补足 patches.json 后重跑 merge")
    save_json(result_path, res)
    return res
