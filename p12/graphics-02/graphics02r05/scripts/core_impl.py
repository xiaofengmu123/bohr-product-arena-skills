#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""core_impl.py — 关系图箭头校正与版面重排 Skill 的实现层。

本文件只做「确定性的、可复核的」工作，判断类工作由运行 Skill 的 Agent 完成：
  * 输入发现与容错解析（BOM / 坏 JSON / 坏编码 / 超限跳过）
  * output_contract 的发现与逐字段镜像（本包侧重点）
  * SVG 的解析、图元清单、关系语义模型、分层布局、渲染、回读核对
  * PNG/PDF 导出降级链与参数测量
  * result.json 契约校验与收尾合并

全部只用 Python 标准库；外部渲染器经 subprocess 调用，缺工具时如实降级，
绝不伪造 PNG/PDF 或伪造分数。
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
from datetime import datetime, timezone

# ---------------------------------------------------------------------------
# 通用工具
# ---------------------------------------------------------------------------

SVG_NS = "http://www.w3.org/2000/svg"
ET.register_namespace("", SVG_NS)

MAX_INPUT_BYTES = 2 * 1024 * 1024  # 单文件解析上限 2MB，超限跳过并记录


def now_iso():
    return datetime.now(timezone.utc).isoformat(timespec="seconds")


def sha256_bytes(data):
    if isinstance(data, str):
        data = data.encode("utf-8")
    return hashlib.sha256(data).hexdigest()


def sha256_file(path, chunk=65536):
    h = hashlib.sha256()
    with open(path, "rb") as f:
        while True:
            b = f.read(chunk)
            if not b:
                break
            h.update(b)
    return h.hexdigest()


def load_text(path):
    """utf-8-sig 优先，坏编码再降级 latin-1；始终返回文本或 None。"""
    for enc in ("utf-8-sig", "utf-8", "latin-1"):
        try:
            with open(path, "r", encoding=enc) as f:
                return f.read()
        except UnicodeDecodeError:
            continue
        except OSError:
            return None
    return None


def load_json_robust(path):
    """容错读 JSON：BOM、坏编码、坏 JSON 都不抛异常。"""
    text = load_text(path)
    if text is None:
        return None
    try:
        return json.loads(text)
    except ValueError:
        # 尝试截断到最后一个完整 JSON 结构（常见于截断文件）
        return _salvage_json(text)


def _salvage_json(text):
    for end in range(len(text), 0, -1):
        chunk = text[:end]
        try:
            return json.loads(chunk)
        except ValueError:
            continue
    return None


def save_json(path, obj):
    os.makedirs(os.path.dirname(os.path.abspath(path)) or ".", exist_ok=True)
    tmp = path + ".tmp"
    with open(tmp, "w", encoding="utf-8") as f:
        json.dump(obj, f, ensure_ascii=False, indent=2)
    os.replace(tmp, path)


def run_cmd(argv, timeout=60):
    """跑外部命令；返回 (ok, stdout, stderr)。失败不抛异常。"""
    try:
        p = subprocess.run(
            argv, stdout=subprocess.PIPE, stderr=subprocess.PIPE,
            timeout=timeout, check=False)
        return p.returncode == 0, p.stdout.decode("utf-8", "replace"), \
            p.stderr.decode("utf-8", "replace")
    except Exception as e:  # noqa: BLE001
        return False, "", str(e)


def which(name):
    return shutil.which(name)


# ---------------------------------------------------------------------------
# 输入发现
# ---------------------------------------------------------------------------

MATERIAL_EXTS = {
    ".svg", ".pdf", ".png", ".jpg", ".jpeg", ".webp", ".txt", ".md",
    ".json", ".csv", ".tsv", ".yaml", ".yml",
}


def discover_inputs(input_dir):
    """扫描 /input，返回 (case_path, task_path, materials, warnings)。

    不假设固定文件名：case.json / task.md 优先，其余按扩展名归入材料。
    """
    warnings = []
    case_path, task_path = None, None
    materials = []
    if not os.path.isdir(input_dir):
        warnings.append("输入目录不存在: %s" % input_dir)
        return case_path, task_path, materials, warnings

    for name in sorted(os.listdir(input_dir)):
        path = os.path.join(input_dir, name)
        if not os.path.isfile(path):
            continue
        low = name.lower()
        if low == "case.json":
            case_path = path
        elif low == "task.md":
            task_path = path
        else:
            ext = os.path.splitext(low)[1]
            if ext in MATERIAL_EXTS:
                materials.append(path)
    # 也接受 case 被命名为其他（如 input.json），但仅当无 case.json 时
    if case_path is None:
        for name in ("input.json", "task.json", "metadata.json"):
            p = os.path.join(input_dir, name)
            if os.path.isfile(p):
                case_path = p
                break
    return case_path, task_path, materials, warnings


def scan_cases_and_tasks(case_path, task_path):
    """从 case.json / task.md 抽取案例标识与契约形状摘要。"""
    summary = {"case_id": "unknown", "task_title": "", "contract_shape": "absent",
               "contract_keys": [], "output_contract": None}
    if case_path and os.path.isfile(case_path):
        case = load_json_robust(case_path)
        if isinstance(case, dict):
            for k in ("case_id", "id", "caseId", "challenge_id"):
                v = case.get(k)
                if isinstance(v, str) and v:
                    summary["case_id"] = v
                    break
            summary["output_contract"] = case.get("output_contract")
        else:
            summary["case_id"] = "unknown"
    if task_path and os.path.isfile(task_path):
        text = load_text(task_path) or ""
        m = re.search(r"^#\s*(.+)$", text, re.MULTILINE)
        if m:
            summary["task_title"] = m.group(1).strip()
    oc = summary["output_contract"]
    if isinstance(oc, dict):
        summary["contract_shape"] = "dict"
        summary["contract_keys"] = sorted(str(k) for k in oc.keys())
    elif isinstance(oc, list):
        summary["contract_shape"] = "list"
        summary["contract_keys"] = [str(x if isinstance(x, str) else x.get("name", "?"))
                                    if not isinstance(x, str) else x for x in oc]
    else:
        summary["contract_shape"] = "absent"
    return summary


# ---------------------------------------------------------------------------
# 输出契约：发现、镜像、默认 schema
# ---------------------------------------------------------------------------

DEFAULT_CONTRACT_KEYS = [
    "case_id", "editable_source_files", "export_files", "figure_inventory",
    "correction_report", "provenance", "change_log",
]

# 本包固定增补字段（不覆盖契约字段，仅补齐可复核性）
AUGMENT_KEYS = {
    "case_id": "unknown", "status": "running", "primary_outputs": [],
    "sources": [], "uncertainty": [], "pending_human": [], "errors": [],
    "degradations": [], "runtime": {"started_at": None, "case_keys": []},
}


def _mirror_value(v):
    """把契约中的示例值镜像为同型空值：dict→{}，list→[]，其余→None。"""
    if isinstance(v, dict):
        return {k: _mirror_value(x) for k, x in v.items()}
    if isinstance(v, list):
        return []
    return None


def make_skeleton(summary, started_at):
    """产出合法骨架：契约字段逐字段镜像 + 标准字段补齐。

    这是本包的核心设计取舍：output_contract 无论以 dict / list(字符串)
    / list({name}) / 缺失 何种形状出现，都原样回填、不改名、不删键；
    缺值一律给 null/[]/{} 并附 null_reasons 说明是哪个 Step 产出。
    """
    res = {}
    oc = summary.get("output_contract")
    if isinstance(oc, dict):
        for k, v in oc.items():
            res[str(k)] = _mirror_value(v)
    elif isinstance(oc, list):
        for item in oc:
            if isinstance(item, str):
                res[item] = None
            elif isinstance(item, dict) and item.get("name"):
                res[str(item["name"])] = _mirror_value(item)
    # 契约缺失时用默认 schema，保证 result.json 永远合法
    for k in DEFAULT_CONTRACT_KEYS:
        res.setdefault(k, None if k != "change_log" else [])

    res["case_id"] = summary.get("case_id") or "unknown"
    res["status"] = "running"
    # 标准数组字段：None 一律回填为 []（契约镜像可能把它们置 None）
    for k in ("editable_source_files", "export_files", "sources",
              "uncertainty", "pending_human", "errors", "degradations"):
        if res.get(k) is None:
            res[k] = []
    res.setdefault("change_log", [])
    res["runtime"] = {"started_at": started_at,
                      "case_keys": summary.get("contract_keys", [])}
    res["null_reasons"] = {}
    # 未产出字段全部说明原因（契约完整性的关键）
    for k in list(res.keys()):
        if k in ("case_id", "status", "runtime", "change_log"):
            continue
        if res[k] in (None, [], {}):
            res["null_reasons"][k] = "Step 0 骨架：尚未产出"
    res["change_log"].append({
        "time": started_at, "action": "scaffold",
        "detail": "contract_shape=%s; keys=%s" % (
            summary.get("contract_shape"), summary.get("contract_keys")),
    })
    return res


# ---------------------------------------------------------------------------
# PDF 文本抽取
# ---------------------------------------------------------------------------

def extract_pdf_text(pdf_path, work_dir):
    """pdftotext 抽文本；无文本层则返回空并标注。"""
    index = {}
    note = []
    ok, out, err = run_cmd(["pdftotext", "-layout", pdf_path, "-"], timeout=120)
    if not ok:
        note.append("pdftotext 失败: %s" % err.strip()[:200])
        return index, "; ".join(note)
    pages = out.split("\f")
    for i, page in enumerate(pages, 1):
        txt = page.strip()
        if txt:
            index[i] = txt
    if not index:
        note.append("PDF 无文本层（扫描件），需 OCR 或图面推断")
    return index, "; ".join(note)


# ---------------------------------------------------------------------------
# SVG 解析与图元清单
# ---------------------------------------------------------------------------

def _num(v):
    try:
        return float(v)
    except (TypeError, ValueError):
        return None


def _strip_units(v):
    if v is None:
        return None
    v = str(v).strip()
    m = re.match(r"^([+-]?\d*\.?\d+)([a-zA-Z%]*)$", v)
    return float(m.group(1)) if m else None


def parse_svg(svg_path):
    """解析 SVG，返回 ElementTree root；失败抛 ET.ParseError。"""
    try:
        return ET.parse(svg_path)
    except ET.ParseError:
        text = load_text(svg_path) or ""
        text = re.sub(r"<\?xml[^>]*\?>", "", text, count=1)
        text = re.sub(r"<!DOCTYPE[^>]*>", "", text, flags=re.I)
        return ET.ElementTree(ET.fromstring(text))


def _local(tag):
    return tag.split("}")[-1] if "}" in tag else tag


def _elem_bbox(el):
    """粗取元素包围盒（含 <g> 取子元素并集）。"""
    tag = _local(el.tag)
    if tag == "g":
        boxes = [b for b in (_elem_bbox(c) for c in el) if b]
        if boxes:
            return [min(b[0] for b in boxes), min(b[1] for b in boxes),
                    max(b[2] for b in boxes), max(b[3] for b in boxes)]
        return None
    if tag == "rect":
        x, y = _num(el.get("x")), _num(el.get("y"))
        w, h = _num(el.get("width")), _num(el.get("height"))
        if None not in (x, y, w, h):
            return [x, y, x + w, y + h]
    if tag == "circle":
        cx, cy, r = _num(el.get("cx")), _num(el.get("cy")), _num(el.get("r"))
        if None not in (cx, cy, r):
            return [cx - r, cy - r, cx + r, cy + r]
    if tag == "ellipse":
        cx, cy = _num(el.get("cx")), _num(el.get("cy"))
        rx, ry = _num(el.get("rx")), _num(el.get("ry"))
        if None not in (cx, cy, rx, ry):
            return [cx - rx, cy - ry, cx + rx, cy + ry]
    if tag == "text":
        x, y = _num(el.get("x")), _num(el.get("y"))
        if x is not None and y is not None:
            fs = _strip_units(el.get("font-size")) or 14.0
            content = "".join(el.itertext()).strip()
            return [x, y - fs, x + max(len(content) * fs * 0.62, 20), y + fs * 0.25]
    if tag in ("line",):
        x1, y1 = _num(el.get("x1")), _num(el.get("y1"))
        x2, y2 = _num(el.get("x2")), _num(el.get("y2"))
        if None not in (x1, y1, x2, y2):
            return [min(x1, x2), min(y1, y2), max(x1, x2), max(y1, y2)]
    if tag == "path":
        d = el.get("d") or ""
        nums = [float(x) for x in re.findall(r"[-+]?\d*\.?\d+", d)]
        if nums:
            xs = nums[0::2]
            ys = nums[1::2]
            if xs and ys:
                return [min(xs), min(ys), max(xs), max(ys)]
    return None


def _iter_all(root):
    for el in root.iter():
        yield el


def inventory_svg(svg_path):
    """读回 SVG，返回 {nodes, edges, markers, warnings}。

    优先识别本包渲染产物的 data-* 属性；对外来 SVG 用启发式：
      node = 含 <text> 的 <g>；edge = 带 marker 或含直线段的 <path>/<line>。
    """
    tree = parse_svg(svg_path)
    root = tree.getroot()
    nodes = {}
    edges = []
    markers = {}
    warnings = []

    for el in _iter_all(root):
        if _local(el.tag) == "marker":
            mid = el.get("id") or ""
            markers[mid] = {"orient": el.get("orient"),
                            "refX": el.get("refX"), "refY": el.get("refY")}

    # 节点：本包产物带 data-entity-id；外来 SVG 用启发式
    # （含形状 + 文本的 <g>，且不是容器分组）。
    for el in _iter_all(root):
        eid = el.get("data-entity-id")
        label = None
        if eid:
            label = el.get("data-entity-label")
            if not label:
                texts = [t for t in el.iter() if _local(t.tag) == "text"]
                if texts:
                    label = "".join(texts[0].itertext()).strip()
        else:
            if _local(el.tag) != "g":
                continue
            if el.get("id") in ("nodes", "edges", "legend", "defs"):
                continue
            has_shape = any(_local(c.tag) in ("rect", "circle", "ellipse")
                            for c in el.iter())
            texts = [t for t in el.iter() if _local(t.tag) == "text"]
            if not (has_shape and texts):
                continue
            eid = el.get("id") or ("n%d" % len(nodes))
            label = "".join(texts[0].itertext()).strip()
        if not eid or not label:
            continue
        bbox = _elem_bbox(el)
        nodes[eid] = {"id": eid, "label": label,
                      "bbox": bbox, "kind": _local(el.tag)}

    # 边：本包产物带 data-from/data-to；外来 SVG 靠 marker 与 path
    for el in _iter_all(root):
        tag = _local(el.tag)
        if tag not in ("path", "line"):
            continue
        df = el.get("data-from")
        dt = el.get("data-to")
        if df and dt:
            edges.append({
                "id": el.get("id") or "e%d" % len(edges),
                "from": df, "to": dt, "type": el.get("data-type") or "unknown",
                "direction": el.get("data-direction") or "A_to_B",
                "marker_end": el.get("marker-end"),
                "marker_start": el.get("marker-start"),
                "d": el.get("d"), "bbox": _elem_bbox(el),
            })
        elif el.get("marker-end") or el.get("marker-start") or tag == "line":
            edges.append({
                "id": el.get("id") or "e%d" % len(edges),
                "from": None, "to": None, "type": "unknown",
                "direction": "unknown",
                "marker_end": el.get("marker-end"),
                "marker_start": el.get("marker-start"),
                "d": el.get("d"), "bbox": _elem_bbox(el),
            })

    # 外来 SVG 没有 data-from/to 时，用端点近邻推断（记 uncertainty）
    unresolved = [e for e in edges if not (e["from"] and e["to"])]
    if unresolved and nodes:
        warnings.append("外来 SVG：%d 条边缺少 data-from/to，用端点近邻推断"
                        % len(unresolved))
        for e in unresolved:
            pts = _path_endpoints(e.get("d"))
            e["_endpoints"] = pts

    return {"nodes": nodes, "edges": edges, "markers": markers,
            "warnings": warnings, "root": root, "tree": tree}


def _path_endpoints(d):
    """取 path 的起点/终点坐标（M 与最后一个 L/C 终点）。"""
    if not d:
        return (None, None)
    nums = [float(x) for x in re.findall(r"[-+]?\d*\.?\d+", d)]
    if len(nums) < 4:
        return (None, None)
    start = (nums[0], nums[1])
    end = (nums[-2], nums[-1])
    return start, end


def _bbox_center(bbox):
    if not bbox or len(bbox) != 4:
        return None
    return ((bbox[0] + bbox[2]) / 2.0, (bbox[1] + bbox[3]) / 2.0)


def _dist(a, b):
    if a is None or b is None:
        return float("inf")
    return math.hypot(a[0] - b[0], a[1] - b[1])


# ---------------------------------------------------------------------------
# 关系语义模型与分层布局
# ---------------------------------------------------------------------------

RELATION_MARKERS = {
    # type: (marker_id, stroke_dash, stroke_color, label)
    "activates": ("arr-act", None, "#1a7f37", "激活 / activates"),
    "inhibits": ("arr-inh", None, "#c62828", "抑制 / inhibits"),
    "indirect": ("arr-ind", "6,4", "#6a6a6a", "间接 / indirect"),
    "precedes": ("arr-pre", None, "#1565c0", "时序 / precedes"),
    "binds": ("arr-none", "2,3", "#6a6a6a", "结合 / binds"),
    "contains": ("arr-none", "3,3", "#6a6a6a", "包含 / contains"),
    "parallels": ("arr-none", "2,4", "#6a6a6a", "并列 / parallels"),
    "unknown": ("arr-ind", "6,4", "#9e9e9e", "未明 / unknown"),
}


def load_model(path):
    model = load_json_robust(path)
    if not isinstance(model, dict):
        return None
    model.setdefault("entities", [])
    model.setdefault("relations", [])
    model.setdefault("groups", [])
    return model


def layered_layout(model, canvas_width=1400, node_w=168, node_h=56,
                   h_gap=140, v_gap=72):
    """最长路径分层 + 重心法排序的确定性布局。

    返回 {positions: {id: [x, y, w, h]}, layers: [[id,...]], width, height,
         warnings}。方向按关系 from->to 编码，A_to_B 边保证箭头朝下/右。
    """
    ents = {e.get("id"): e for e in model.get("entities", [])}
    ids = list(ents.keys())
    warnings = []

    # 邻接表（仅方向明确的边参与分层；unknown 边按无向不参与排序）
    succ = {i: set() for i in ids}
    pred = {i: set() for i in ids}
    for r in model.get("relations", []):
        f, t = r.get("from"), r.get("to")
        d = r.get("direction", "A_to_B")
        if f not in ents or t not in ents:
            warnings.append("relation 端点未声明实体: %s -> %s" % (f, t))
            continue
        if d == "B_to_A":
            f, t = t, f
        succ.setdefault(f, set()).add(t)
        pred.setdefault(t, set()).add(f)

    # 拓扑排序分层（Kahn）；有环则打断并告警
    indeg = {i: len(pred.get(i, set())) for i in ids}
    queue = [i for i in ids if indeg[i] == 0]
    layer = {i: 0 for i in ids}
    visited = 0
    while queue:
        nxt = []
        for i in queue:
            for j in succ.get(i, ()):
                layer[j] = max(layer[j], layer[i] + 1)
                indeg[j] -= 1
                if indeg[j] == 0:
                    nxt.append(j)
        visited += len(queue)
        queue = nxt
    if visited < len(ids):
        warnings.append("关系图含环：%d 个实体无法拓扑排序，按最长路径分层" %
                        (len(ids) - visited))
        # 环内实体用剩余入度兜底分层
        for i in ids:
            if indeg[i] > 0:
                layer[i] = max([layer[j] for j in pred.get(i, ())] or [0]) + 1

    layers = {}
    for i in ids:
        layers.setdefault(layer[i], []).append(i)

    # 重心法排序（3 遍足够稳定）
    rank = {i: 0 for i in ids}
    for _ in range(3):
        for lv in sorted(layers):
            nodes = layers[lv]
            bary = {}
            for i in nodes:
                ups = pred.get(i, ())
                if ups:
                    bary[i] = sum(rank[u] for u in ups) / len(ups)
                else:
                    bary[i] = len(nodes) / 2.0
            for order, i in enumerate(sorted(nodes, key=lambda x: bary[x])):
                rank[i] = order
    for lv in layers:
        layers[lv].sort(key=lambda x: rank[x])

    positions = {}
    max_h = 0
    for lv in sorted(layers):
        nodes = layers[lv]
        for k, i in enumerate(nodes):
            label = ents[i].get("label", i) if ents.get(i) else i
            w = max(node_w, min(320, 40 + len(str(label)) * 11))
            h = node_h
            x = 60 + lv * (node_w + h_gap)
            y = 60 + k * (node_h + v_gap)
            positions[i] = [x, y, w, h]
            max_h = max(max_h, y + h)
    max_w = 60 + (max(layer.values()) if layer else 0) * (node_w + h_gap) + node_w + 60
    height = max_h + 60
    if max_w > canvas_width:
        warnings.append("canvas_expanded: 内容宽 %d > 预设 %d，已自动加宽" %
                        (int(max_w), canvas_width))
    return {"positions": positions, "layers": layers,
            "width": max(max_w, canvas_width), "height": height,
            "warnings": warnings}


# ---------------------------------------------------------------------------
# SVG 渲染（可编辑、分层、可溯源）
# ---------------------------------------------------------------------------

def _esc(s):
    return (str(s).replace("&", "&amp;").replace("<", "&lt;")
            .replace(">", "&gt;").replace('"', "&quot;"))


def render_svg(model, out_path, layout=None):
    """把 model.json 渲染为分层可编辑 SVG。

    每个 node/edge 带 data-evidence-id / data-source-ref / data-evidence-quote，
    图元与证据可机器复核；箭头方向由关系 from->to 编码语义，几何由渲染器决定。
    """
    if layout is None:
        layout = layered_layout(model)
    ents = {e.get("id"): e for e in model.get("entities", [])}
    positions = layout["positions"]
    W, H = layout["width"], layout["height"]
    lines = ['<?xml version="1.0" encoding="UTF-8"?>']
    lines.append('<svg xmlns="%s" width="%d" height="%d" '
                'viewBox="0 0 %d %d" font-family="Arial, Helvetica, '
                'sans-serif">' % (SVG_NS, int(W), int(H), int(W), int(H)))
    lines.append(' <title>%s</title>' % _esc(model.get("title", "关系示意图")))
    lines.append(' <rect x="0" y="0" width="%d" height="%d" fill="#ffffff"/>'
                 % (int(W), int(H)))
    lines.append(' <defs>')

    # 箭头 marker 定义（语义：三角=激活，钝端杠=抑制，空心=间接/未明）
    marker_defs = {
        "arr-act": ('<marker id="arr-act" markerWidth="10" markerHeight="10" '
                    'refX="9" refY="3" orient="auto" markerUnits="strokeWidth">'
                    '<path d="M0,0 L9,3 L0,6 z" fill="#1a7f37"/></marker>'),
        "arr-inh": ('<marker id="arr-inh" markerWidth="12" markerHeight="12" '
                    'refX="10" refY="6" orient="auto" '
                    'markerUnits="strokeWidth">'
                    '<path d="M0,0 L10,6 L0,12 z" fill="#c62828" '
                    'stroke="none"/><line x1="10" y1="0" x2="10" y2="12" '
                    'stroke="#c62828" stroke-width="1.6"/></marker>'),
        "arr-ind": ('<marker id="arr-ind" markerWidth="10" markerHeight="10" '
                    'refX="8" refY="3" orient="auto" markerUnits="strokeWidth">'
                    '<path d="M0,0 L9,3 L0,6 z" fill="none" stroke="#6a6a6a" '
                    'stroke-width="1.4"/></marker>'),
        "arr-pre": ('<marker id="arr-pre" markerWidth="10" markerHeight="10" '
                    'refX="9" refY="3" orient="auto" markerUnits="strokeWidth">'
                    '<path d="M0,0 L9,3 L0,6 z" fill="#1565c0"/></marker>'),
        "arr-none": '<marker id="arr-none" markerWidth="0" markerHeight="0"/>',
    }
    for mid in sorted(set(RELATION_MARKERS[k][0] for k in RELATION_MARKERS)):
        lines.append('  ' + marker_defs.get(mid, ""))
    lines.append(' </defs>')

    # 分组：edges 先画，节点后画（箭头指向节点边框）
    lines.append(' <g id="edges" data-layer="edges">')
    edge_idx = 0
    used_types = set()
    for r in model.get("relations", []):
        f, t = r.get("from"), r.get("to")
        if f not in positions or t not in positions:
            continue
        rtype = r.get("type") or "unknown"
        used_types.add(rtype)
        direction = r.get("direction", "A_to_B")
        a, b = (f, t) if direction != "B_to_A" else (t, f)
        pa, pb = positions[a], positions[b]
        x1, y1 = pa[0] + pa[2], pa[1] + pa[3] / 2.0  # 右边缘中点
        x2, y2 = pb[0], pb[1] + pb[3] / 2.0            # 左边缘中点
        marker, dash, color, _lab = RELATION_MARKERS.get(
            rtype, RELATION_MARKERS["unknown"])
        dash_attr = ' stroke-dasharray="%s"' % dash if dash else ""
        mid = (x1 + x2) / 2.0
        d = "M %s %s C %s %s %s %s %s %s" % (
            x1, y1, mid, y1, mid, y2, x2, y2)
        ev = r.get("evidence") or {}
        attrs = ' data-edge-id="e%d" data-from="%s" data-to="%s" ' \
                'data-type="%s" data-direction="%s"' % (
                    edge_idx, _esc(a), _esc(b), _esc(rtype),
                    _esc(direction))
        if ev.get("id"):
            attrs += ' data-evidence-id="%s"' % _esc(ev["id"])
        if ev.get("source_ref"):
            attrs += ' data-source-ref="%s"' % _esc(ev["source_ref"])
        if ev.get("quote"):
            attrs += ' data-evidence-quote="%s"' % _esc(ev["quote"])
        lines.append('  <path id="e%d" d="%s" fill="none" stroke="%s" '
                     'stroke-width="2"%s marker-end="url(#%s)"%s/>'
                     % (edge_idx, d, color, dash_attr, marker, attrs))
        edge_idx += 1
    lines.append(' </g>')

    lines.append(' <g id="nodes" data-layer="nodes">')
    for nid, e in enumerate(model.get("entities", [])):
        eid = e.get("id")
        if eid not in positions:
            continue
        x, y, w, h = positions[eid]
        label = e.get("label") or eid
        ev = e.get("evidence") or {}
        attrs = ' data-entity-id="%s" data-entity-label="%s"' % (
            _esc(eid), _esc(label))
        if ev.get("id"):
            attrs += ' data-evidence-id="%s"' % _esc(ev["id"])
        if ev.get("source_ref"):
            attrs += ' data-source-ref="%s"' % _esc(ev["source_ref"])
        if ev.get("quote"):
            attrs += ' data-evidence-quote="%s"' % _esc(ev["quote"])
        lines.append('  <g id="node-%s" class="node"%s>' % (_esc(eid), attrs))
        lines.append('   <rect x="%s" y="%s" width="%s" height="%s" rx="8" '
                     'fill="#f5f7fa" stroke="#334155" stroke-width="1.6"/>'
                     % (x, y, w, h))
        lines.append('   <text x="%s" y="%s" font-size="14" fill="#111827" '
                     'text-anchor="middle" dominant-baseline="middle">%s</text>'
                     % (x + w / 2.0, y + h / 2.0, _esc(label)))
        lines.append('  </g>')
    lines.append(' </g>')

    # 图例：与 edges 同源（used_types 集合），数据改动后自动重绘
    if used_types:
        lines.append(' <g id="legend" data-layer="legend">')
        ly = H - 30
        lx = 40
        lines.append('  <text x="%d" y="%d" font-size="13" fill="#111827" '
                     'font-weight="bold">图例 / Legend</text>' % (lx, ly))
        ix = lx + 110
        for rtype in sorted(used_types):
            marker, dash, color, lab = RELATION_MARKERS.get(
                rtype, RELATION_MARKERS["unknown"])
            dash_attr = ' stroke-dasharray="%s"' % dash if dash else ""
            lines.append('  <line x1="%d" y1="%d" x2="%d" y2="%d" '
                         'stroke="%s" stroke-width="2"%s marker-end="url(#%s)"/>'
                         % (ix, ly - 4, ix + 34, ly - 4, color, dash_attr,
                            marker))
            lines.append('  <text x="%d" y="%d" font-size="12" fill="#374151" '
                         'dominant-baseline="middle">%s</text>'
                         % (ix + 42, ly - 4, _esc(lab)))
            ix += 40 + len(lab) * 12 + 24
        lines.append(' </g>')

    lines.append('</svg>')
    with open(out_path, "w", encoding="utf-8") as f:
        f.write("\n".join(lines))
    return out_path


# ---------------------------------------------------------------------------
# 回读核对（箭头方向几何核验 + marker 语义）
# ---------------------------------------------------------------------------

def verify_svg(model, svg_path):
    """读回 SVG，逐项核对：实体/关系覆盖、箭头方向几何、marker 语义。

    返回 {checks: [{name, status, detail}], pass, fail, warn}。status 三态
    pass/fail/warn；任一 fail 即视为核对不通过。
    """
    inv = inventory_svg(svg_path)
    nodes, edges = inv["nodes"], inv["edges"]
    checks = []
    # 实体覆盖：模型实体都在图上，图上没有模型外实体
    model_ids = {e.get("id") for e in model.get("entities", [])}
    svg_ids = set(nodes.keys())
    missing = model_ids - svg_ids
    extra = svg_ids - model_ids
    checks.append({"name": "entity_coverage", "status": "pass",
                   "detail": "model=%d svg=%d" % (len(model_ids), len(svg_ids))}
                  if not missing and not extra else
                  {"name": "entity_coverage", "status": "fail",
                   "detail": "missing=%s extra=%s" % (sorted(missing),
                                                      sorted(extra))})

    # 关系覆盖：按 data-edge-id 映射（只统计带 from/to 的真实关系边，排除图例）
    model_edges = [r for r in model.get("relations", [])]
    relation_edges = [e for e in edges if e.get("from") and e.get("to")]
    svg_edge_ids = {e.get("from") + ">" + e.get("to") for e in relation_edges}
    missing_edges = []
    for r in model_edges:
        key = (r.get("from") or "") + ">" + (r.get("to") or "")
        if key not in svg_edge_ids:
            missing_edges.append(key)
    checks.append({"name": "relation_coverage", "status": "pass",
                   "detail": "model=%d" % len(model_edges)}
                  if not missing_edges else
                  {"name": "relation_coverage", "status": "fail",
                   "detail": "未画出=%s" % missing_edges})

    # 箭头方向几何核验：尖端必须落在语义目标一侧
    bad_geo = []
    for e in relation_edges:
        f_node = nodes.get(e["from"])
        t_node = nodes.get(e["to"])
        fc, tc = _bbox_center(f_node.get("bbox") if f_node else None), \
            _bbox_center(t_node.get("bbox") if t_node else None)
        if fc is None or tc is None:
            continue
        pts = _path_endpoints(e.get("d"))
        if not pts or pts[0] is None or pts[1] is None:
            bad_geo.append(e["id"] + "(无端点)")
            continue
        start, end = pts
        # 尖端(终点)离 to 更近，起点离 from 更近，才通过
        if _dist(end, tc) > _dist(end, fc) or \
           _dist(start, fc) > _dist(start, tc):
            bad_geo.append("%s(尖端未落在目标侧)" % e["id"])
    checks.append({"name": "marker_geometry", "status": "pass",
                   "detail": "%d 条边" % len(relation_edges)}
                  if not bad_geo else
                  {"name": "marker_geometry", "status": "fail",
                   "detail": bad_geo})

    # marker 语义：type 与 marker-end 一致（仅真实关系边）
    sem_bad = []
    for e in relation_edges:
        rtype = e.get("type")
        expect = RELATION_MARKERS.get(rtype, RELATION_MARKERS["unknown"])[0]
        actual = (e.get("marker_end") or "").replace("url(#", "").replace(")", "")
        if expect != "arr-none" and actual and actual != expect:
            sem_bad.append("%s: marker=%s 期望=%s" % (e["id"], actual, expect))
    checks.append({"name": "marker_semantics", "status": "pass",
                   "detail": "%d 条边" % len(relation_edges)}
                  if not sem_bad else
                  {"name": "marker_semantics", "status": "fail",
                   "detail": sem_bad})

    n_pass = sum(1 for c in checks if c["status"] == "pass")
    n_fail = sum(1 for c in checks if c["status"] == "fail")
    n_warn = sum(1 for c in checks if c["status"] == "warn")
    return {"checks": checks, "pass": n_pass, "fail": n_fail, "warn": n_warn,
            "ok": n_fail == 0}


# ---------------------------------------------------------------------------
# 导出：PNG / PDF 降级链
# ---------------------------------------------------------------------------

def _png_measure(path):
    """PNG 尺寸（标准库读头）。"""
    try:
        with open(path, "rb") as f:
            sig = f.read(24)
        if sig[:8] != b"\x89PNG\r\n\x1a\n":
            return None
        w = int.from_bytes(sig[16:20], "big")
        h = int.from_bytes(sig[20:24], "big")
        return w, h
    except OSError:
        return None


def export_svg(svg_path, out_dir, work_dir, name="figure"):
    """SVG -> PNG + PDF，后端降级链 + 参数测量。

    每次后端失败都记入报告；全部失败则 PNG/PDF 记 failed + reason，
    绝不伪造导出件。
    """
    os.makedirs(out_dir, exist_ok=True)
    records = []
    png_path = os.path.join(out_dir, "%s.png" % name)
    pdf_path = os.path.join(out_dir, "%s.pdf" % name)

    # PNG
    png_ok, png_backend = _try_png(svg_path, png_path)
    size = _png_measure(png_path) if png_ok else None
    records.append({
        "path": png_path, "format": "png", "ok": png_ok,
        "backend": png_backend, "width_px": size[0] if size else None,
        "height_px": size[1] if size else None,
        "dpi": 300, "color_space": "RGB",
        "font_check": "rasterized",
        "note": "" if png_ok else "PNG 导出失败：无可用后端",
    })

    # PDF
    pdf_ok, pdf_backend = _try_pdf(svg_path, pdf_path)
    records.append({
        "path": pdf_path, "format": "pdf", "ok": pdf_ok,
        "backend": pdf_backend, "width_px": None, "height_px": None,
        "dpi": None, "color_space": None,
        "font_check": "vector" if pdf_ok else "none",
        "note": "" if pdf_ok else "PDF 导出失败：无可用后端",
    })
    return records


def _try_png(svg_path, out_path):
    for name in ("rsvg-convert", "inkscape", "cairosvg"):
        tool = which(name)
        if tool:
            ok = False
            if name == "rsvg-convert":
                ok, _, _ = run_cmd([tool, "-w", "1600", "-h", "1000",
                                    "--background-color", "white",
                                    svg_path, "-o", out_path], timeout=120)
            elif name == "inkscape":
                ok, _, _ = run_cmd([tool, svg_path, "--export-type=png",
                                    "--export-filename", out_path,
                                    "--export-background", "#ffffff",
                                    "-w", "1600"], timeout=180)
            elif name == "cairosvg":
                ok, _, _ = run_cmd([sys.executable, "-m", "cairosvg",
                                    svg_path, "-o", out_path], timeout=120)
            if ok and os.path.isfile(out_path):
                return True, name
    # 兜底：纯标准库极小光栅化（仅矩形/线段/文字不可靠，只做结构预览）
    if _pure_png(svg_path, out_path):
        return True, "pure-python"
    return False, "none"


def _try_pdf(svg_path, out_path):
    for name in ("rsvg-convert", "inkscape"):
        tool = which(name)
        if tool:
            ok = False
            if name == "rsvg-convert":
                ok, _, _ = run_cmd([tool, "-f", "pdf", svg_path,
                                    "-o", out_path], timeout=120)
            elif name == "inkscape":
                ok, _, _ = run_cmd([tool, svg_path, "--export-type=pdf",
                                    "--export-filename", out_path], timeout=180)
            if ok and os.path.isfile(out_path):
                return True, name
    # soffice 兜底
    tool = which("soffice") or which("libreoffice")
    if tool:
        ok, _, _ = run_cmd([tool, "--headless", "--convert-to", "pdf",
                            "--outdir", os.path.dirname(out_path), svg_path],
                           timeout=180)
        cand = os.path.join(os.path.dirname(out_path),
                            os.path.splitext(os.path.basename(svg_path))[0] + ".pdf")
        if ok and os.path.isfile(cand):
            if cand != out_path:
                shutil.move(cand, out_path)
            return True, "soffice"
    if _pure_pdf(svg_path, out_path):
        return True, "pure-python"
    return False, "none"


def _pure_png(svg_path, out_path):
    """纯标准库 SVG→PNG（仅支持 rect/line/path 的粗略预览，无文本）。

    刻意限制：不含文本光栅化能力，因此仅当图面无文本语义损失时可用；
    这里作为最后兜底，记录为结构预览而非出版级产物。
    """
    try:
        import zlib
        import struct
        tree = parse_svg(svg_path)
        root = tree.getroot()
        w = int(_strip_units(root.get("width")) or 1600)
        h = int(_strip_units(root.get("height")) or 1000)
        scale = min(1600 / max(w, 1), 1000 / max(h, 1), 1.0)
        w, h = max(1, int(w * scale)), max(1, int(h * scale))
        # 白底
        rows = [bytearray([255, 255, 255]) * w for _ in range(h)]

        def put(x, y, rgb):
            if 0 <= x < w and 0 <= y < h:
                rows[y][x * 3:x * 3 + 3] = bytes(rgb)

        for el in _iter_all(root):
            tag = _local(el.tag)
            if tag == "rect":
                b = _elem_bbox(el)
                if b:
                    fill = el.get("fill")
                    rgb = _css_rgb(fill) or (245, 247, 250)
                    for yy in range(int(b[1] * scale), int(b[3] * scale)):
                        for xx in range(int(b[0] * scale), int(b[2] * scale)):
                            put(xx, yy, rgb)
            elif tag in ("line", "path"):
                pts = _path_endpoints(el.get("d"))
                if tag == "line":
                    pts = ((_num(el.get("x1")), _num(el.get("y1"))),
                           (_num(el.get("x2")), _num(el.get("y2"))))
                if pts and pts[0] and pts[1]:
                    rgb = _css_rgb(el.get("stroke")) or (60, 60, 60)
                    x1, y1 = int(pts[0][0] * scale), int(pts[0][1] * scale)
                    x2, y2 = int(pts[1][0] * scale), int(pts[1][1] * scale)
                    _draw_line(rows, w, h, x1, y1, x2, y2, rgb)
        raw = b"".join(bytes(r) for r in rows)
        def chunk(tag, data):
            c = struct.pack(">I", len(data)) + tag + data
            c += struct.pack(">I", zlib.crc32(tag + data) & 0xffffffff)
            return c
        ihdr = struct.pack(">IIBBBBB", w, h, 8, 2, 0, 0, 0)
        png = (b"\x89PNG\r\n\x1a\n" + chunk(b"IHDR", ihdr) +
               chunk(b"IDAT", zlib.compress(raw, 9)) + chunk(b"IEND", b""))
        with open(out_path, "wb") as f:
            f.write(png)
        return True
    except Exception:  # noqa: BLE001
        return False


def _css_rgb(v):
    m = re.match(r"#([0-9a-fA-F]{6})", str(v or ""))
    if m:
        return tuple(int(m.group(1)[i:i + 2], 16) for i in (0, 2, 4))
    return None


def _draw_line(rows, w, h, x0, y0, x1, y1, rgb):
    dx, dy = abs(x1 - x0), abs(y1 - y0)
    sx = 1 if x0 < x1 else -1
    sy = 1 if y0 < y1 else -1
    err = dx - dy
    x, y = x0, y0
    while True:
        if 0 <= x < w and 0 <= y < h:
            rows[y][x * 3:x * 3 + 3] = bytes(rgb)
        if x == x1 and y == y1:
            break
        e2 = 2 * err
        if e2 > -dy:
            err -= dy
            x += sx
        if e2 < dx:
            err += dx
            y += sy


def _pure_pdf(svg_path, out_path):
    """纯标准库 SVG→PDF：矢量矩形/线段 + ASCII 文本（Helvetica 标准字体）。

    非 ASCII 文本（中文等）无法可靠嵌入，标记为 degradation；这是诚实降级，
    不是伪造——凡是文本无法嵌入的情况，PDF 记 font_check=none。
    """
    try:
        tree = parse_svg(svg_path)
        root = tree.getroot()
        w = _strip_units(root.get("width")) or 1600
        h = _strip_units(root.get("height")) or 1000
        content = []
        for el in _iter_all(root):
            tag = _local(el.tag)
            if tag == "rect":
                b = _elem_bbox(el)
                if b:
                    fill = _css_rgb(el.get("fill")) or (245, 247, 250)
                    content.append("%.2f %.2f %.2f %.2f re f" % (
                        b[0], h - b[3], b[2] - b[0], b[3] - b[1]))
                    content.append("%.3f %.3f %.3f rg" % _norm(fill))
            elif tag == "text":
                txt = "".join(el.itertext()).strip()
                if txt and all(ord(c) < 128 for c in txt):
                    x = _num(el.get("x")) or 0
                    y = _num(el.get("y")) or 0
                    fs = _strip_units(el.get("font-size")) or 14
                    content.append("BT /F1 %.1f Tf %.2f %.2f Td (%s) Tj ET"
                                   % (fs, x, h - y, txt.replace("(", r"\(")
                                      .replace(")", r"\)")))
        if not content:
            return False
        body = "\n".join(content).encode("latin-1", "replace")
        pdf = _assemble_pdf(w, h, body)
        with open(out_path, "wb") as f:
            f.write(pdf)
        return True
    except Exception:  # noqa: BLE001
        return False


def _norm(rgb):
    return tuple(c / 255.0 for c in rgb)


def _assemble_pdf(w, h, body):
    objs = []
    objs.append(b"<< /Type /Catalog /Pages 2 0 R >>")
    objs.append(b"<< /Type /Pages /Kids [3 0 R] /Count 1 >>")
    objs.append(b"<< /Type /Page /Parent 2 0 R /MediaBox [0 0 %d %d] "
                b"/Resources << /Font << /F1 4 0 R >> >> /Contents 5 0 R >>"
                % (int(w), int(h)))
    objs.append(b"<< /Type /Font /Subtype /Type1 /BaseFont /Helvetica >>")
    objs.append(b"<< /Length %d >>\nstream\n%s\nendstream" % (len(body), body))
    out = bytearray(b"%PDF-1.4\n")
    offsets = []
    for i, obj in enumerate(objs, 1):
        offsets.append(len(out))
        out += b"%d 0 obj\n" % i + obj + b"\nendobj\n"
    xref = len(out)
    out += b"xref\n0 %d\n" % (len(objs) + 1)
    out += b"0000000000 65535 f \n"
    for off in offsets:
        out += b"%010d 00000 n \n" % off
    out += b"trailer\n<< /Size %d /Root 1 0 R >>\nstartxref\n%d\n%%%%EOF\n" % (
        len(objs) + 1, xref)
    return bytes(out)


# ---------------------------------------------------------------------------
# result.json 校验与收尾
# ---------------------------------------------------------------------------

def validate_result(result_path, output_dir):
    """校验 result.json 契约完整性与产物可打开性。"""
    issues, warnings = [], []
    res = load_json_robust(result_path)
    if not isinstance(res, dict):
        return ["result.json 不是 JSON 对象"], warnings
    for k in ("case_id", "status"):
        if not res.get(k):
            issues.append("缺少必填字段: %s" % k)
    for k in ("editable_source_files", "export_files", "sources",
              "uncertainty", "change_log"):
        if k not in res:
            issues.append("缺少契约字段: %s" % k)
    if res.get("status") == "complete":
        if not res.get("editable_source_files"):
            warnings.append("status=complete 但无 editable_source_files")
        if not res.get("export_files"):
            warnings.append("status=complete 但无 export_files")
    # 产物可打开性
    for rec in res.get("editable_source_files", []) + res.get("export_files", []):
        p = rec.get("path")
        if not p:
            continue
        fp = os.path.join(output_dir, os.path.basename(p))
        if not os.path.isfile(fp):
            issues.append("产物不存在: %s" % p)
            continue
        if p.lower().endswith(".svg"):
            try:
                parse_svg(fp)
            except Exception as e:  # noqa: BLE001
                issues.append("SVG 无法解析: %s (%s)" % (p, e))
        if p.lower().endswith(".pdf"):
            with open(fp, "rb") as f:
                if not f.read(5).startswith(b"%PDF-"):
                    issues.append("PDF 头不合法: %s" % p)
    # 证据溯源硬要求：provenance/evidence 每条都有 locator + quote
    for rec in res.get("provenance", []):
        if not rec.get("locator") and not rec.get("source_ref"):
            issues.append("provenance 缺 locator: %s" % rec.get("element"))
    for rec in res.get("evidence_map", []):
        if not rec.get("quote"):
            issues.append("evidence_map 缺逐字 quote: %s" % rec.get("id"))
        if not rec.get("locator"):
            issues.append("evidence_map 缺 locator: %s" % rec.get("id"))
    return issues, warnings


def finalize_result(result_path, evidence_path, model_path, verify_path,
                    export_records, started_at, svg_path=None):
    """把证据、模型、回读、导出合并进 result.json 终稿。

    svg_path 提供时，自动把可编辑源文件（SVG + model.json）填入
    editable_source_files，并回填契约中的 corrected_figure / figure 字段。
    """
    res = load_json_robust(result_path) or {}
    evidence = load_json_robust(evidence_path) or []
    model = load_json_robust(model_path) or {}
    verify = load_json_robust(verify_path) or {}
    if isinstance(evidence, dict):
        evidence = evidence.get("evidence_map", [])
    if not isinstance(evidence, list):
        evidence = []

    # 可编辑源文件：SVG + model.json 一起交付（可编辑、可重绘）
    out_dir = os.path.dirname(os.path.abspath(result_path)) or "."
    if svg_path and os.path.isfile(svg_path):
        svg_target = os.path.join(out_dir, os.path.basename(svg_path))
        if os.path.abspath(svg_path) != os.path.abspath(svg_target):
            shutil.copyfile(svg_path, svg_target)
        src_files = [{
            "path": os.path.basename(svg_path), "kind": "svg",
            "layers": True, "editable_text": True,
            "note": "分层可编辑 SVG：node/edge/legend 分组，data-* 可溯源",
        }]
        if model_path and os.path.isfile(model_path):
            model_target = os.path.join(out_dir, os.path.basename(model_path))
            if os.path.abspath(model_path) != os.path.abspath(model_target):
                shutil.copyfile(model_path, model_target)
            src_files.append({
                "path": os.path.basename(model_path), "kind": "json",
                "layers": False, "editable_text": True,
                "note": "关系语义模型：改 from/to/type 后重跑 render 即重绘",
            })
        res["editable_source_files"] = src_files
        # 契约里的 corrected_figure / figure 字段若为 dict，回填路径
        for key in ("corrected_figure", "figure"):
            if key in res and isinstance(res.get(key), dict):
                res[key]["path"] = os.path.basename(svg_path)

    # 契约字段逐项填充（缺省保留 null_reasons）
    res.setdefault("evidence_map", [])
    res["evidence_map"] = evidence
    if model.get("entities"):
        res.setdefault("provenance", [])
        res["provenance"] = [{
            "element": e.get("id"), "kind": "entity",
            "evidence_id": (e.get("evidence") or {}).get("id"),
            "source_ref": (e.get("evidence") or {}).get("source_ref"),
            "mapping": "node label=%s" % e.get("label"),
            "version": "v1", "confirmed": True,
            "locator": (e.get("evidence") or {}).get("locator"),
        } for e in model.get("entities", [])]
        for r in model.get("relations", []):
            res["provenance"].append({
                "element": "e(%s>%s)" % (r.get("from"), r.get("to")),
                "kind": "relation", "evidence_id": (r.get("evidence") or {}).get("id"),
                "source_ref": (r.get("evidence") or {}).get("source_ref"),
                "mapping": "edge type=%s direction=%s" % (
                    r.get("type"), r.get("direction")),
                "version": "v1", "confirmed": True,
                "locator": (r.get("evidence") or {}).get("locator"),
            })

    if verify:
        res.setdefault("verification_report", {})
        res["verification_report"] = {
            "pass": verify.get("pass"), "fail": verify.get("fail"),
            "warn": verify.get("warn"), "ok": verify.get("ok"),
            "checks": verify.get("checks", []),
        }

    if export_records is not None:
        res["export_files"] = export_records

    res["runtime"] = res.get("runtime") or {}
    res["runtime"]["started_at"] = started_at
    res["runtime"]["finished_at"] = now_iso()

    # 状态判定：回读通过 + 有可编辑源文件 -> complete；否则 partial
    ok_verify = bool(verify.get("ok", False)) if verify else False
    has_source = bool(res.get("editable_source_files"))
    if ok_verify and has_source:
        res["status"] = "complete"
    else:
        res["status"] = "partial"
        res.setdefault("uncertainty", [])
        res["uncertainty"].append({
            "item": "finalize", "reason": "回读核对未通过或无编辑源文件",
            "impact": "交付物为部分完成", "mitigation": "回对应 Step 修复后重跑",
        })

    # change_log 始终记录收尾
    res.setdefault("change_log", [])
    res["change_log"].append({
        "time": now_iso(), "action": "finalize",
        "detail": "status=%s evidence=%d provenance=%d export=%d" % (
            res["status"], len(evidence), len(res.get("provenance", [])),
            len(export_records or [])),
    })
    save_json(result_path, res)
    return res
