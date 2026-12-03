#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""core.py — 关系图箭头校正与版面重排的实现层（仅用 Python 标准库）。

设计要点
--------
1. 输入先发现、后假设：不假设固定文件名/键名，坏 JSON/坏编码一律降级不崩溃。
2. 图模型统一为 nodes + edges；SVG/DOT/GraphML/GML/边表(CSV·TSV·JSON) 都能解析。
3. 箭头语义化：箭头形状 → 关系类型（激活/抑制/转运/催化/结合/磷酸化/通用），
   与文字证据逐条交叉核对，产出 before/after 的 arrow_audit。
4. 版面重排：DAG 用分层布局，非 DAG 用确定性力导向；再做重叠消除与交叉计数。
5. 导出：优先外部渲染器；缺失时用纯标准库光栅化兜底（几何保真、文字降级），
   绝不伪造结果，字体/分辨率如实标注。
"""

import base64
import datetime
import hashlib
import json
import math
import os
import re
import struct
import subprocess
import sys
import xml.etree.ElementTree as ET
import zlib

# --------------------------------------------------------------------------
# 基础工具
# --------------------------------------------------------------------------

MAX_INPUT_BYTES = 2 * 1024 * 1024  # 单文件 2MB 上限

CANVAS_W = 1200
CANVAS_H = 900
NODE_MIN_W = 96
NODE_H = 44
NODE_PAD_X = 22
NODE_PAD_Y = 14
RANK_GAP = 130
COL_GAP = 56
MARGIN = 48


def now_iso():
    return datetime.datetime.now(datetime.timezone.utc).strftime(
        "%Y-%m-%dT%H:%M:%SZ")


def save_json(path, obj):
    d = os.path.dirname(os.path.abspath(path))
    os.makedirs(d, exist_ok=True)
    with open(path, "w", encoding="utf-8") as f:
        json.dump(obj, f, ensure_ascii=False, indent=2)


def load_json(path):
    try:
        with open(path, "r", encoding="utf-8-sig") as f:
            return json.load(f)
    except Exception:
        return None


def read_text_safe(path, max_bytes=MAX_INPUT_BYTES):
    """按 utf-8-sig 读文本并容错；返回 None 表示不可读。"""
    try:
        if os.path.getsize(path) > max_bytes:
            return None
        with open(path, "r", encoding="utf-8-sig", errors="replace") as f:
            return f.read()
    except Exception:
        return None


def discover_inputs(input_dir):
    """扫描输入目录：返回 (case_path, task_path, materials, warnings)。"""
    warnings = []
    case_path, task_path = None, None
    materials = []
    if not os.path.isdir(input_dir):
        return None, None, [], ["输入目录不存在: %s" % input_dir]
    try:
        names = sorted(os.listdir(input_dir))
    except OSError as e:
        return None, None, [], ["无法列出输入目录: %s" % e]
    for n in names:
        p = os.path.join(input_dir, n)
        if os.path.isdir(p):
            continue
        low = n.lower()
        if low == "case.json":
            case_path = p
        elif low == "task.md":
            task_path = p
        else:
            materials.append(p)
    return case_path, task_path, materials, warnings


def scan_case(case_path, task_path):
    summary = {"case_id": "unknown", "task_title": "", "output_contract": {},
               "description": "", "case_keys": []}
    if case_path and os.path.exists(case_path):
        case = load_json(case_path)
        if isinstance(case, dict):
            summary["case_id"] = str(case.get("case_id")
                                     or case.get("id")
                                     or case.get("challenge_id")
                                     or "unknown")
            summary["output_contract"] = case.get("output_contract") \
                if isinstance(case.get("output_contract"), dict) else {}
            summary["description"] = str(case.get("task")
                                         or case.get("description")
                                         or case.get("content") or "")[:2000]
            summary["case_keys"] = sorted(k for k in case.keys())
    if task_path and os.path.exists(task_path):
        text = read_text_safe(task_path)
        if text:
            summary["task_title"] = (text.strip().splitlines()[0]
                                     if text.strip() else "")[:200]
    return summary


def make_skeleton(summary, started):
    res = {
        "case_id": summary.get("case_id", "unknown"),
        "status": "partial",
        "primary_outputs": [],
        "editable_source_files": [],
        "export_files": [],
        "graph": {"nodes": [], "edges": []},
        "arrow_audit": [],
        "layout_audit": {},
        "provenance": [],
        "evidence_map": [],
        "sources": [],
        "uncertainty": [],
        "pending_human": [],
        "errors": [],
        "degradations": [],
        "change_log": [{
            "time": started, "action": "scaffold",
            "detail": "初始 partial 骨架（尚未完成抽取与成图）"}],
        "runtime": {"started_at": started,
                    "case_keys": summary.get("case_keys", [])},
        "contract_fields": sorted(summary.get("output_contract", {}).keys()),
    }
    # 原样回填题目 output_contract 的全部字段，缺值不删键
    for k, v in summary.get("output_contract", {}).items():
        if k not in res:
            res[k] = v if v is not None else None
    return res


# --------------------------------------------------------------------------
# 图模型与解析
# --------------------------------------------------------------------------

RELATION_TYPES = [
    "activation", "inhibition", "transition", "catalysis", "binding",
    "phosphorylation", "generic", "unknown", "undirected",
]

# DOT arrowhead 属性 → 关系类型
DOT_ARROW = {
    "normal": "activation", "vee": "activation", "crow": "activation",
    "tee": "inhibition", "diamond": "binding", "odiamond": "binding",
    "empty": "transition", "oempty": "transition",
    "dot": "catalysis", "odot": "catalysis",
    "none": "undirected", "curve": "generic", "icurve": "generic",
    "box": "generic", "obox": "generic",
}

# 关系类型 → 中文标签
RELATION_ZH = {
    "activation": "激活/促进", "inhibition": "抑制/阻断",
    "transition": "转化/转运", "catalysis": "催化",
    "binding": "结合/组装", "phosphorylation": "磷酸化",
    "generic": "一般关系", "unknown": "未知方向", "undirected": "无向关联",
}

# 动词 → (关系类型, 方向约定 source→target)
_TOKC = r"[^\s，。；、:：()（）\[\]\n]"
VERB_PATTERNS = [
    (re.compile(r"(?P<s>" + _TOKC + r"+?)\s*(?:激活|促进|上调|增强|诱导|刺激|正调控)\s*"
                r"(?P<t>" + _TOKC + r"+)"), "activation"),
    (re.compile(r"(?P<s>" + _TOKC + r"+?)\s*(?:抑制|下调|阻断|拮抗|负调控|削弱)\s*"
                r"(?P<t>" + _TOKC + r"+)"), "inhibition"),
    (re.compile(r"(?P<s>" + _TOKC + r"+?)\s*(?:磷酸化)\s*(?P<t>" + _TOKC + r"+)"),
     "phosphorylation"),
    (re.compile(r"(?P<s>" + _TOKC + r"+?)\s*(?:结合|装配|组装|互作)\s*"
                r"(?P<t>" + _TOKC + r"+)"), "binding"),
    (re.compile(r"(?P<s>" + _TOKC + r"+?)\s*(?:生成|产生|转化|转变为|转运|运输|迁移)\s*"
                r"(?P<t>" + _TOKC + r"+)"), "transition"),
    (re.compile(r"(?P<s>" + _TOKC + r"+?)\s+(?:activates|promotes|stimulates|induces|"
                r"upregulates|enhances)\s+(?P<t>" + _TOKC + r"+)", re.I), "activation"),
    (re.compile(r"(?P<s>" + _TOKC + r"+?)\s+(?:inhibits|represses|suppresses|"
                r"downregulates|blocks)\s+(?P<t>" + _TOKC + r"+)", re.I), "inhibition"),
    (re.compile(r"(?P<s>" + _TOKC + r"+?)\s+(?:phosphorylates)\s+(?P<t>" + _TOKC + r"+)",
                re.I), "phosphorylation"),
    (re.compile(r"(?P<s>" + _TOKC + r"+?)\s+(?:binds|interacts with|associates with)\s+"
                r"(?P<t>" + _TOKC + r"+)", re.I), "binding"),
    (re.compile(r"(?P<s>" + _TOKC + r"+?)\s+(?:converts to|produces|generates|"
                r"translocates to)\s+(?P<t>" + _TOKC + r"+)", re.I), "transition"),
]


def norm_label(s):
    return re.sub(r"\s+", "", str(s)).lower()


def new_node(nid, label, kind="entity", x=0.0, y=0.0, w=NODE_MIN_W, h=NODE_H):
    return {"id": nid, "label": str(label), "kind": kind,
            "x": float(x), "y": float(y), "w": float(w), "h": float(h)}


def new_edge(eid, src, tgt, relation="unknown", label="", directed=True):
    return {"id": eid, "source": src, "target": tgt,
            "relation": relation, "label": str(label), "directed": bool(directed)}


# ---- 结构化图解析 ---------------------------------------------------------

def parse_dot(text):
    """解析 Graphviz DOT：节点声明（含 label）+ 边（方向与箭头形状）。"""
    nodes, edges = {}, []
    id_re = r'("(?:[^"\\]|\\.)*"|[A-Za-z_][\w.]*)'
    # 第一遍：节点声明 [label=...]，排除边两端的属性
    for m in re.finditer(r'\b' + id_re + r'\s*\[([^\]]*)\]', text):
        nid = unquote(m.group(1))
        rest = text[m.end():].lstrip()
        if rest.startswith("->") or rest.startswith("--"):
            continue
        attrs = parse_attr_list(m.group(2))
        if nid not in nodes:
            nodes[nid] = new_node(nid, attrs.get("label", nid))
        elif attrs.get("label"):
            nodes[nid]["label"] = attrs.get("label")
    # 第二遍：边声明
    for m in re.finditer(id_re + r'\s*(\[[^\]]*\])?\s*(->|--)\s*'
                         + id_re + r'\s*(\[[^\]]*\])?', text):
        a, ab, op, b, bb = m.groups()
        a = unquote(a); b = unquote(b)
        for node_id in (a, b):
            if node_id not in nodes:
                nodes[node_id] = new_node(node_id, node_id)
        attrs = parse_attr_list((ab or "") + (bb or ""))
        rel = "unknown"
        if op == "--":
            rel = "undirected"
        else:
            head = attrs.get("arrowhead", "normal")
            rel = DOT_ARROW.get(head.split(",")[0], "unknown")
        label = attrs.get("label", "")
        eid = "e%d" % len(edges)
        edges.append(new_edge(eid, a, b, rel, label, op == "->"))
    return {"nodes": list(nodes.values()), "edges": edges,
            "format": "dot", "warnings": []}


def parse_attr_list(s):
    out = {}
    for m in re.finditer(r'(\w+)\s*=\s*("(?:[^"\\]|\\.)*"|[\w.]+)', s):
        out[m.group(1)] = unquote(m.group(2))
    return out


def unquote(s):
    s = str(s).strip()
    if len(s) >= 2 and s[0] == '"' and s[-1] == '"':
        return s[1:-1]
    return s


def parse_gml(text):
    """解析 GML（简化递归括号解析）。"""
    nodes, edges = [], []
    def take_block(i):
        assert text[i] == '['
        i += 1; kv = {}
        while i < len(text) and text[i] != ']':
            while i < len(text) and text[i] in ' \t\r\n':
                i += 1
            if text[i] == ']':
                break
            j = i
            while j < len(text) and text[j] not in ' \t\r\n[]':
                j += 1
            key = text[i:j]
            while j < len(text) and text[j] in ' \t\r\n':
                j += 1
            if j < len(text) and text[j] == '[':
                val, j = take_block(j)
            else:
                k = j
                while k < len(text) and text[k] not in ' \t\r\n[]':
                    k += 1
                val = text[j:k]; j = k
            kv[key] = val; i = j
        return kv, i + 1
    # 顶层按行找 node/edge 关键字
    for m in re.finditer(r'\b(node|edge)\s*\[', text):
        kv, _ = take_block(text.index('[', m.start()))
        if m.group(1) == 'node':
            nodes.append(new_node(str(kv.get('id', len(nodes))),
                                  kv.get('label', kv.get('id', len(nodes)))))
        else:
            edges.append(new_edge("e%d" % len(edges),
                                  str(kv.get('source', '')), str(kv.get('target', '')),
                                  'generic', kv.get('label', '')))
    return {"nodes": nodes, "edges": edges, "format": "gml", "warnings": []}


def parse_graphml(text):
    """解析 GraphML：node/edge + key/data 属性。"""
    try:
        root = ET.fromstring(text)
    except ET.ParseError:
        return {"nodes": [], "edges": [], "format": "graphml",
                "warnings": ["GraphML XML 解析失败"]}
    ns = ""
    if root.tag.startswith("{"):
        ns = root.tag.split("}")[0] + "}"
    keys = {}
    for k in root.iter(ns + "key"):
        keys[k.get("id")] = k.get("attr.name") or k.get("id")
    nodes, edges = [], []
    for nd in root.iter(ns + "node"):
        label = nd.get("id")
        for d in nd.iter(ns + "data"):
            if keys.get(d.get("key")) in ("label", "name", "description"):
                label = d.text or label
        nodes.append(new_node(str(nd.get("id")), label))
    for ed in root.iter(ns + "edge"):
        rel = "generic"
        for d in ed.iter(ns + "data"):
            if keys.get(d.get("key")) in ("relation", "type", "arrowhead"):
                rel = DOT_ARROW.get(str(d.text or "").split(",")[0],
                                    str(d.text or "generic").lower())
        edges.append(new_edge("e%d" % len(edges), str(ed.get("source")),
                              str(ed.get("target")), rel))
    return {"nodes": nodes, "edges": edges, "format": "graphml", "warnings": []}


def parse_edgelist(text):
    """解析边表：自动识别 CSV / TSV / JSON。列序 source,target[,relation[,label]]。"""
    text = text.strip()
    if not text:
        return {"nodes": [], "edges": [], "format": "edgelist",
                "warnings": ["边表为空"]}
    if text.startswith("{"):
        obj = None
        try:
            obj = json.loads(text)
        except Exception:
            return {"nodes": [], "edges": [], "format": "edgelist",
                    "warnings": ["边表 JSON 解析失败"]}
        return parse_edgelist_json(obj)
    delim = "\t" if "\t" in text.splitlines()[0] else ","
    nodes, edges = {}, []
    for i, line in enumerate(text.splitlines()):
        line = line.strip()
        if not line or line.startswith("#") or line.lower().startswith("source"):
            continue
        parts = [p.strip() for p in line.split(delim)]
        if len(parts) < 2:
            continue
        s, t = parts[0], parts[1]
        rel = parts[2].strip().lower() if len(parts) > 2 else "generic"
        if rel not in RELATION_TYPES:
            rel = "generic"
        label = parts[3] if len(parts) > 3 else ""
        for node_id in (s, t):
            if node_id not in nodes:
                nodes[node_id] = new_node(node_id, node_id)
        edges.append(new_edge("e%d" % i, s, t, rel, label))
    return {"nodes": list(nodes.values()), "edges": edges,
            "format": "edgelist", "warnings": []}


def parse_edgelist_json(obj):
    nodes, edges = [], []
    node_map = {}
    for nd in obj.get("nodes", []):
        if isinstance(nd, dict):
            node_map[str(nd.get("id"))] = new_node(str(nd.get("id")),
                                                   nd.get("label", nd.get("id")))
        else:
            node_map[str(nd)] = new_node(str(nd), str(nd))
    for i, ed in enumerate(obj.get("edges", [])):
        if isinstance(ed, dict):
            edges.append(new_edge("e%d" % i, str(ed.get("source", ed.get("src"))),
                                  str(ed.get("target", ed.get("tgt", ed.get("dst")))),
                                  str(ed.get("relation", ed.get("type", "generic"))).lower(),
                                  ed.get("label", "")))
        elif isinstance(ed, (list, tuple)) and len(ed) >= 2:
            edges.append(new_edge("e%d" % i, str(ed[0]), str(ed[1]), "generic"))
    nodes = list(node_map.values())
    return {"nodes": nodes, "edges": edges, "format": "edgelist-json", "warnings": []}


# ---- SVG 启发式解析 -------------------------------------------------------

def parse_svg(text):
    """启发式解析 SVG：节点取含文本的 <g>/<rect>/<ellipse>，边取带 marker 的 path/line。"""
    try:
        root = ET.fromstring(text)
    except ET.ParseError:
        return {"nodes": [], "edges": [], "format": "svg",
                "warnings": ["SVG XML 解析失败"]}
    ns = ""
    if root.tag.startswith("{"):
        ns = root.tag.split("}")[0] + "}"

    def num(v, default=0.0):
        try:
            return float(re.sub(r"[a-zA-Z]", "", str(v)))
        except Exception:
            return default

    def has_text(el):
        return any(c.tag == ns + "text" and (c.text or "").strip()
                   for c in el.iter())

    nodes = []
    for g in root.iter(ns + "g"):
        label = "".join((c.text or "").strip() for c in g.iter(ns + "text"))
        if label and label not in {n["label"] for n in nodes}:
            x = y = 0.0
            r = g.find(ns + "rect") or g.find(ns + "ellipse")
            if r is not None:
                x = num(r.get("x"), 0); y = num(r.get("y"), 0)
                w = num(r.get("width"), NODE_MIN_W); h = num(r.get("height"), NODE_H)
                if r.tag == ns + "ellipse":
                    w = 2 * num(r.get("rx"), NODE_MIN_W / 2)
                    h = 2 * num(r.get("ry"), NODE_H / 2)
            nodes.append(new_node("n%d" % len(nodes), label,
                                  "svg-node", x, y, w, h))
    edges = []
    for el in root.iter():
        tag = el.tag.split("}")[-1]
        if tag not in ("path", "line", "polyline"):
            continue
        me = el.get("marker-end") or ""
        ms = el.get("marker-start") or ""
        if not (me or ms):
            continue
        d = el.get("d") or ""
        pts = []
        if tag == "line":
            pts = [(num(el.get("x1")), num(el.get("y1"))),
                   (num(el.get("x2")), num(el.get("y2")))]
        elif tag == "polyline":
            pts = [tuple(float(x) for x in p.split(","))
                   for p in (el.get("points") or "").split() if "," in p]
        else:
            coords = [num(x) for x in re.findall(r"[-+]?\d*\.?\d+", d)]
            if len(coords) >= 4:
                pts = [(coords[0], coords[1]), (coords[-2], coords[-1])]
        if len(pts) < 2:
            continue
        rel = marker_to_relation(me or ms)
        src = nearest_node(nodes, pts[0]); tgt = nearest_node(nodes, pts[-1])
        edges.append(new_edge("e%d" % len(edges), src, tgt, rel, "", bool(me)))
    return {"nodes": nodes, "edges": edges, "format": "svg",
            "warnings": ["SVG 解析为启发式，需与文字证据交叉核对"]}


def marker_to_relation(marker_ref):
    m = re.search(r"#([\w-]+)", marker_ref or "")
    name = (m.group(1) if m else "").lower()
    if "inh" in name or "tee" in name or "bar" in name:
        return "inhibition"
    if "cat" in name or "circle" in name or "dot" in name:
        return "catalysis"
    if "tran" in name or "open" in name or "empty" in name:
        return "transition"
    if "bind" in name or "diamond" in name:
        return "binding"
    if "phos" in name:
        return "phosphorylation"
    return "activation"


def nearest_node(nodes, point):
    best, best_d = "", float("inf")
    for n in nodes:
        cx, cy = n["x"] + n["w"] / 2, n["y"] + n["h"] / 2
        d = (cx - point[0]) ** 2 + (cy - point[1]) ** 2
        if d < best_d:
            best, best_d = n["id"], d
    return best


# ---- 文本证据抽取 ---------------------------------------------------------

def extract_evidence_text(text, source_ref, base_locator):
    """从文本抽取实体关系证据，返回 evidence_map 条目列表。"""
    out = []
    seen = set()
    for pat, rel in VERB_PATTERNS:
        for m in pat.finditer(text):
            s = m.group("s").strip(" ，。;；:：,、()（）[]【】\"'")
            t = m.group("t").strip(" ，。;；:：,、()（）[]【】\"'")
            s = s[:40]; t = t[:40]
            if not s or not t or len(s) > 40 or len(t) > 40:
                continue
            key = (norm_label(s), norm_label(t), rel)
            if key in seen:
                continue
            seen.add(key)
            quote = text[max(0, m.start() - 40): m.end() + 40]
            out.append({
                "id": "ev_r%03d" % len(out),
                "claim_kind": "relation",
                "claim": "%s %s %s" % (s, RELATION_ZH[rel], t),
                "source_ref": source_ref,
                "locator": {"source": source_ref, "anchor": base_locator},
                "quote": quote.strip(),
                "status": "confirmed", "basis": "text",
                "relation": rel, "subject": s, "object": t,
                "maps_to": [],
            })
    return out


def extract_entity_evidence(text, labels, source_ref, base_locator=""):
    """为图中每个实体在文本中定位一条逐字证据（找不到则不编造）。"""
    out = []
    for lab in labels:
        if not lab:
            continue
        low = text.lower().find(str(lab).lower())
        if low < 0:
            continue
        quote = text[max(0, low - 30): low + max(1, len(str(lab))) + 30]
        out.append({"id": "ev_e%03d" % len(out), "claim_kind": "entity",
                    "claim": str(lab), "source_ref": source_ref,
                    "locator": {"source": source_ref, "anchor": base_locator},
                    "quote": quote.strip(), "status": "confirmed",
                    "basis": "text", "maps_to": []})
    return out


def extract_pdf_text(path, work_dir):
    """pdftotext 抽取；无文本层则记录 OCR 需要。"""
    note = ""
    try:
        out = os.path.join(work_dir, os.path.basename(path) + ".txt")
        subprocess.run(["pdftotext", "-enc", "UTF-8", path, out],
                       check=False, capture_output=True, timeout=60)
        if os.path.exists(out) and os.path.getsize(out) > 0:
            with open(out, "r", encoding="utf-8", errors="replace") as f:
                return f.read(), "pdftotext"
        return "", "no_text_layer"
    except Exception as e:
        note = "pdftotext 失败: %s" % e
        return "", note


# --------------------------------------------------------------------------
# 箭头审计（箭头校正）
# --------------------------------------------------------------------------

def label_match(node_label, text_label):
    a, b = norm_label(node_label), norm_label(text_label)
    if not a or not b:
        return False
    if a == b:
        return True
    return (a in b or b in a) and len(min(a, b, key=len)) >= 2


def audit_arrows(graph, evidence_list, text_blob=""):
    """交叉核对图边与文字证据，产出 arrow_audit（before/after）。"""
    nodes = {n["id"]: n for n in graph.get("nodes", [])}
    edges = list(graph.get("edges", []))
    audit = []
    # 文字证据索引：subject->[(object, relation, ev)]
    ev_index = {}
    for ev in evidence_list:
        ev_index.setdefault(norm_label(ev.get("subject", "")), []).append(
            (norm_label(ev.get("object", "")), ev.get("relation"), ev))

    for ed in edges:
        src_l = norm_label(nodes.get(ed["source"], {}).get("label", ""))
        tgt_l = norm_label(nodes.get(ed["target"], {}).get("label", ""))
        drawn = "%s -> %s (%s)" % (ed["source"], ed["target"],
                                   ed.get("relation", "unknown"))
        # 1) 结构性：自环 / 悬空
        if ed["source"] == ed["target"]:
            audit.append({"edge_id": ed["id"], "kind": "structure",
                          "drawn": drawn, "corrected": drawn,
                          "action": "flag_self_loop", "status": "pending_human",
                          "evidence_id": "", "rationale": "自环无法判方向，留人工"})
            continue
        if ed["source"] not in nodes or ed["target"] not in nodes:
            audit.append({"edge_id": ed["id"], "kind": "structure",
                          "drawn": drawn, "corrected": drawn,
                          "action": "flag_dangling", "status": "pending_human",
                          "evidence_id": "", "rationale": "端点悬空"})
            continue
        # 2) 文字交叉核对（正向 + 反向）
        hit = None
        for (obj_n, rel, ev) in ev_index.get(src_l, []):
            if obj_n == tgt_l or label_match(nodes[ed["target"]]["label"], ev.get("object", "")):
                hit = ("forward", rel, ev)
                break
        if hit is None:
            for (obj_n, rel, ev) in ev_index.get(tgt_l, []):
                if obj_n == src_l or label_match(nodes[ed["source"]]["label"], ev.get("object", "")):
                    hit = ("reverse", rel, ev)
                    break
        if hit is None:
            # 无直接文字证据 → 保留绘制方向，但标注依据
            audit.append({"edge_id": ed["id"], "kind": "no_text_evidence",
                          "drawn": drawn, "corrected": drawn,
                          "action": "keep", "status": "inferred",
                          "evidence_id": "",
                          "rationale": "无直接文字证据，保留原始方向"})
            continue
        direction, rel, ev = hit
        ev_id = ev.get("id", "")
        corrected_rel = rel if rel in RELATION_TYPES and rel not in ("unknown", "undirected") \
            else ed.get("relation", "generic")
        ed["evidence_id"] = ev_id
        ed["source_ref"] = ev.get("source_ref", "")
        if direction == "forward":
            corrected = "%s -> %s (%s)" % (ed["source"], ed["target"], corrected_rel)
            action = "type_corrected" if corrected_rel != ed.get("relation") else "confirmed"
            if action == "confirmed":
                # 方向与类型都一致
                audit.append({"edge_id": ed["id"], "kind": "text_match",
                              "drawn": drawn, "corrected": drawn,
                              "action": "confirmed", "status": "confirmed",
                              "evidence_id": ev_id,
                              "rationale": "文字证据支持该方向与类型"})
            else:
                ed["relation"] = corrected_rel
                audit.append({"edge_id": ed["id"], "kind": "type",
                              "drawn": drawn, "corrected": corrected,
                              "action": action, "status": "corrected",
                              "evidence_id": ev_id,
                              "rationale": "文字证据支持类型修正"})
        else:
            # 反向：文字为 tgt -> src，而图绘制为 src -> tgt，需要翻转
            old = ed["target"]
            ed["target"] = ed["source"]
            ed["source"] = old
            ed["relation"] = corrected_rel
            corrected = "%s -> %s (%s)" % (ed["source"], ed["target"], corrected_rel)
            audit.append({"edge_id": ed["id"], "kind": "reverse",
                          "drawn": drawn, "corrected": corrected,
                          "action": "reversed", "status": "corrected",
                          "evidence_id": ev_id,
                          "rationale": "文字证据与绘制方向相反，已翻转"})
    return edges, audit


# --------------------------------------------------------------------------
# 版面重排
# --------------------------------------------------------------------------

def node_sizes(nodes):
    for n in nodes:
        n["w"] = max(NODE_MIN_W, NODE_PAD_X * 2 + 7 * max(2, len(str(n["label"]))))
        n["h"] = NODE_H
    return nodes


def detect_overlaps(nodes):
    out = []
    for i in range(len(nodes)):
        for j in range(i + 1, len(nodes)):
            a, b = nodes[i], nodes[j]
            if bbox_overlap(a, b):
                out.append([a["id"], b["id"]])
    return out


def bbox_overlap(a, b):
    ax1, ay1 = a["x"], a["y"]
    ax2, ay2 = a["x"] + a["w"], a["y"] + a["h"]
    bx1, by1 = b["x"], b["y"]
    bx2, by2 = b["x"] + b["w"], b["y"] + b["h"]
    return ax1 < bx2 and bx1 < ax2 and ay1 < by2 and by1 < ay2


def seg_cross(p1, p2, p3, p4):
    def ccw(a, b, c):
        return (c[1] - a[1]) * (b[0] - a[0]) - (b[1] - a[1]) * (c[0] - a[0])
    def on(a, b, c):
        return min(a[0], b[0]) <= c[0] <= max(a[0], b[0]) and \
               min(a[1], b[1]) <= c[1] <= max(a[1], b[1])
    d1, d2 = ccw(p3, p4, p1), ccw(p3, p4, p2)
    d3, d4 = ccw(p1, p2, p3), ccw(p1, p2, p4)
    if ((d1 > 0 and d2 < 0) or (d1 < 0 and d2 > 0)) and \
       ((d3 > 0 and d4 < 0) or (d3 < 0 and d4 > 0)):
        return True
    return (d1 == 0 and on(p3, p4, p1)) or (d2 == 0 and on(p3, p4, p2)) or \
           (d3 == 0 and on(p1, p2, p3)) or (d4 == 0 and on(p1, p2, p4))


def count_crossings(nodes, edges):
    pos = {n["id"]: (n["x"] + n["w"] / 2, n["y"] + n["h"] / 2) for n in nodes}
    cnt = 0
    for i in range(len(edges)):
        for j in range(i + 1, len(edges)):
            e1, e2 = edges[i], edges[j]
            s1, t1 = pos.get(e1["source"]), pos.get(e1["target"])
            s2, t2 = pos.get(e2["source"]), pos.get(e2["target"])
            if not all([s1, t1, s2, t2]):
                continue
            if e1["source"] in (e2["source"], e2["target"]) or \
               e1["target"] in (e2["source"], e2["target"]):
                continue
            if seg_cross(s1, t1, s2, t2):
                cnt += 1
    return cnt


def is_dag(edges):
    adj = {}
    for e in edges:
        adj.setdefault(e["source"], []).append(e["target"])
    indeg = {}
    for e in edges:
        indeg[e["target"]] = indeg.get(e["target"], 0) + 1
        indeg.setdefault(e["source"], 0)
    queue = [n for n, d in indeg.items() if d == 0]
    seen = 0
    while queue:
        u = queue.pop(0); seen += 1
        for v in adj.get(u, []):
            indeg[v] -= 1
            if indeg[v] == 0:
                queue.append(v)
    return seen == len(indeg) and len(indeg) > 0


def hierarchical_layout(nodes, edges):
    adj = {}
    for e in edges:
        adj.setdefault(e["source"], []).append(e["target"])
    rank = {n["id"]: 0 for n in nodes}
    indeg = {n["id"]: 0 for n in nodes}
    for e in edges:
        indeg[e["target"]] = indeg.get(e["target"], 0) + 1
    order = []
    queue = sorted([n for n, d in indeg.items() if d == 0],
                   key=lambda x: norm_label(nodes_by_id(nodes)[x]["label"]))
    while queue:
        u = queue.pop(0); order.append(u)
        for v in sorted(adj.get(u, []), key=lambda x: norm_label(nodes_by_id(nodes)[x]["label"])):
            if rank[v] < rank[u] + 1:
                rank[v] = rank[u] + 1
            indeg[v] -= 1
            if indeg[v] == 0:
                queue.append(v)
    for nid, d in indeg.items():
        if d > 0:
            rank[nid] = 0  # 环上节点兜底
    by_rank = {}
    for n in nodes:
        by_rank.setdefault(rank[n["id"]], []).append(n)
    for r in by_rank:
        by_rank[r].sort(key=lambda n: norm_label(n["label"]))
    for r, group in sorted(by_rank.items()):
        total_w = sum(n["w"] for n in group) + COL_GAP * (len(group) - 1)
        x = max(MARGIN, (CANVAS_W - total_w) / 2)
        y = MARGIN + r * RANK_GAP
        for n in group:
            n["x"], n["y"] = x, y
            x += n["w"] + COL_GAP
    return "hierarchical"


def nodes_by_id(nodes):
    return {n["id"]: n for n in nodes}


def force_layout(nodes, edges, seed=1234):
    """确定性 Fruchterman–Reingold（纯标准库）。"""
    byid = nodes_by_id(nodes)
    ids = [n["id"] for n in nodes]
    rng = _seeded_rng(seed)
    n = len(ids)
    pos = {}
    for i, nid in enumerate(ids):
        ang = 2 * math.pi * i / max(1, n)
        pos[nid] = [CANVAS_W / 2 + 180 * math.cos(ang),
                    CANVAS_H / 2 + 180 * math.sin(ang)]
    area = CANVAS_W * CANVAS_H
    k = math.sqrt(area / max(1, n))
    temp = CANVAS_W / 10.0
    for _ in range(120):
        disp = {nid: [0.0, 0.0] for nid in ids}
        for i in range(n):
            for j in range(i + 1, n):
                a, b = ids[i], ids[j]
                dx, dy = pos[a][0] - pos[b][0], pos[a][1] - pos[b][1]
                d = math.hypot(dx, dy) or 0.01
                f = k * k / d
                fx, fy = f * dx / d, f * dy / d
                disp[a][0] += fx; disp[a][1] += fy
                disp[b][0] -= fx; disp[b][1] -= fy
        for e in edges:
            a, b = e["source"], e["target"]
            if a not in pos or b not in pos:
                continue
            dx, dy = pos[a][0] - pos[b][0], pos[a][1] - pos[b][1]
            d = math.hypot(dx, dy) or 0.01
            f = d * d / k
            fx, fy = f * dx / d, f * dy / d
            disp[a][0] -= fx; disp[a][1] -= fy
            disp[b][0] += fx; disp[b][1] += fy
        for nid in ids:
            d = math.hypot(*disp[nid]) or 0.01
            pos[nid][0] += disp[nid][0] / d * min(d, temp)
            pos[nid][1] += disp[nid][1] / d * min(d, temp)
            pos[nid][0] = min(CANVAS_W - MARGIN, max(MARGIN, pos[nid][0]))
            pos[nid][1] = min(CANVAS_H - MARGIN, max(MARGIN, pos[nid][1]))
        temp *= 0.9
    for nid in ids:
        byid[nid]["x"], byid[nid]["y"] = pos[nid][0] - byid[nid]["w"] / 2, \
                                         pos[nid][1] - byid[nid]["h"] / 2
    return "force"


def _seeded_rng(seed):
    """确定性伪随机（线性同余），避免依赖平台 hash 种子。"""
    state = seed & 0xffffffff
    def rand():
        nonlocal state
        state = (1103515245 * state + 12345) & 0x7fffffff
        return state / 0x7fffffff
    return rand


def resolve_overlaps(nodes, iters=60):
    moved = False
    for _ in range(iters):
        changed = False
        for i in range(len(nodes)):
            for j in range(i + 1, len(nodes)):
                a, b = nodes[i], nodes[j]
                if not bbox_overlap(a, b):
                    continue
                ax, ay = a["x"] + a["w"] / 2, a["y"] + a["h"] / 2
                bx, by = b["x"] + b["w"] / 2, b["y"] + b["h"] / 2
                dx, dy = ax - bx, ay - by
                d = math.hypot(dx, dy) or 0.01
                # 需要的分离量
                ox = (a["w"] + b["w"]) / 2 - abs(dx)
                oy = (a["h"] + b["h"]) / 2 - abs(dy)
                if ox < oy:
                    shx = ox * (1 if dx >= 0 else -1)
                    a["x"] += shx / 2 + 1; b["x"] -= shx / 2 + 1
                else:
                    shy = oy * (1 if dy >= 0 else -1)
                    a["y"] += shy / 2 + 1; b["y"] -= shy / 2 + 1
                changed = True
                moved = True
        if not changed:
            break
    # 夹回画布
    for n in nodes:
        n["x"] = min(CANVAS_W - n["w"] - 8, max(8, n["x"]))
        n["y"] = min(CANVAS_H - n["h"] - 8, max(8, n["y"]))
    return moved


def relayout(graph):
    nodes = node_sizes(graph.get("nodes", []))
    edges = graph.get("edges", [])
    before = {"overlaps": len(detect_overlaps(nodes)),
              "crossings": count_crossings(nodes, edges)}
    method = hierarchical_layout(nodes, edges) if is_dag(edges) \
        else force_layout(nodes, edges)
    resolve_overlaps(nodes)
    after = {"overlaps": len(detect_overlaps(nodes)),
             "crossings": count_crossings(nodes, edges)}
    return {"method": method, "before": before, "after": after,
            "nodes": nodes, "edges": edges}


# --------------------------------------------------------------------------
# SVG 渲染（分层、可编辑、证据互指）
# --------------------------------------------------------------------------

COLORS = ["#3B6EA5", "#C05C3B", "#5E8C5A", "#8A6FAE", "#B8860B",
          "#2E8B8B", "#A0522D", "#556B2F", "#6A5ACD", "#B22222"]

RELATION_COLOR = {
    "activation": "#C0392B",
    "inhibition": "#1F618D",
    "transition": "#1E8449",
    "catalysis": "#8E44AD",
    "binding": "#7F8C8D",
    "phosphorylation": "#B7950B",
    "generic": "#555555",
    "unknown": "#888888",
    "undirected": "#555555",
}

SVG_HEAD = ('<svg xmlns="http://www.w3.org/2000/svg" width="{w}" height="{h}" '
            'viewBox="0 0 {w} {h}" font-family="sans-serif">')


def _esc(s):
    return (str(s).replace("&", "&amp;").replace("<", "&lt;")
            .replace(">", "&gt;").replace('"', "&quot;"))


def point_at_rect(cx, cy, hw, hh, dx, dy):
    """从中心沿方向 (dx,dy) 到矩形边界的交点。"""
    if abs(dx) < 1e-9 and abs(dy) < 1e-9:
        return cx, cy
    tx = (hw / abs(dx)) if abs(dx) > 1e-9 else float("inf")
    ty = (hh / abs(dy)) if abs(dy) > 1e-9 else float("inf")
    t = min(tx, ty)
    return cx + dx * t, cy + dy * t


def edge_geometry(nodes_by_id, ed, arrow_len=12.0, gap=2.0):
    s = nodes_by_id[ed["source"]]; t = nodes_by_id[ed["target"]]
    sx, sy = s["x"] + s["w"] / 2, s["y"] + s["h"] / 2
    tx, ty = t["x"] + t["w"] / 2, t["y"] + t["h"] / 2
    dx, dy = tx - sx, ty - sy
    d = math.hypot(dx, dy) or 1.0
    ux, uy = dx / d, dy / d
    # 起点与终点（终点留出箭头长度）
    p1 = point_at_rect(sx, sy, s["w"] / 2 + gap, s["h"] / 2 + gap, ux, uy)
    p2 = point_at_rect(tx, ty, t["w"] / 2 + gap, t["h"] / 2 + gap, -ux, -uy)
    # 终点再沿反方向退 arrow_len
    ex, ey = p2[0] + ux * arrow_len, p2[1] + uy * arrow_len
    return (p1, (ex, ey), (ux, uy), (tx, ty))


def arrow_polygon(tip, ux, uy, relation, size=11.0):
    px, py = tip
    nx, ny = -uy, ux  # 垂直方向
    base_x, base_y = px - ux * size, py - uy * size
    half = size * 0.55
    if relation == "inhibition":
        return [(base_x + nx * size * 0.9, base_y + ny * size * 0.9),
                (base_x - nx * size * 0.9, base_y - ny * size * 0.9)]
    if relation == "binding":
        return [(px, py), (base_x + nx * half, base_y + ny * half),
                (px - ux * size * 2, py - uy * size * 2),
                (base_x - nx * half, base_y - ny * half)]
    if relation == "catalysis":
        return None  # 用小圆表示，调用方画圆
    if relation == "transition":
        return [(px, py), (base_x + nx * half, base_y + ny * half),
                (base_x - nx * half, base_y - ny * half)]  # 空心三角（轮廓）
    if relation == "phosphorylation":
        return [(px, py), (base_x + nx * half, base_y + ny * half),
                (base_x - nx * half, base_y - ny * half),
                (px - ux * size * 0.5, py - uy * size * 0.5)]
    # activation / generic / unknown：实心三角
    return [(px, py), (base_x + nx * half, base_y + ny * half),
            (base_x - nx * half, base_y - ny * half)]


def render_svg(spec, out_path):
    w = spec.get("width", CANVAS_W); h = spec.get("height", CANVAS_H)
    nodes = spec.get("nodes", []); edges = spec.get("edges", [])
    byid = {n["id"]: n for n in nodes}
    lines = [SVG_HEAD.format(w=int(w), h=int(h)),
             '  <desc>关系图（箭头校正与版面重排后）</desc>',
             '  <g id="layer-background">',
             '    <rect x="0" y="0" width="%d" height="%d" fill="#FFFFFF"/>'
             % (int(w), int(h)),
             '  </g>',
             '  <g id="layer-edges">']
    color_i = {}
    for ed in edges:
        if ed["source"] not in byid or ed["target"] not in byid:
            continue
        rel = ed.get("relation", "generic")
        col = RELATION_COLOR.get(rel, "#555555")
        ev = ed.get("evidence_id", "")
        attrs = 'data-edge-id="%s" data-relation="%s"' % (_esc(ed["id"]), rel)
        if ev:
            attrs += ' data-evidence-id="%s"' % _esc(ev)
        if ed.get("source_ref"):
            attrs += ' data-source-ref="%s"' % _esc(ed["source_ref"])
        p1, p2, u, tip = edge_geometry(byid, ed)
        lw = 2.2 if rel in ("activation", "inhibition", "phosphorylation") else 1.8
        dash = ' stroke-dasharray="5 4"' if rel == "binding" else ""
        lines.append('    <line x1="%.1f" y1="%.1f" x2="%.1f" y2="%.1f" '
                     'stroke="%s" stroke-width="%.1f"%s %s/>'
                     % (p1[0], p1[1], p2[0], p2[1], col, lw, dash, attrs))
        poly = arrow_polygon(tip, u[0], u[1], rel)
        if rel == "catalysis":
            lines.append('    <circle cx="%.1f" cy="%.1f" r="5" fill="none" '
                         'stroke="%s" stroke-width="1.6" %s/>'
                         % (tip[0], tip[1], col, attrs))
        elif poly:
            pts = " ".join("%.1f,%.1f" % (x, y) for x, y in poly)
            fill = "#FFFFFF" if rel in ("transition", "binding") else col
            stroke = col
            lines.append('    <polygon points="%s" fill="%s" stroke="%s" '
                         'stroke-width="1.2"%s %s/>'
                         % (pts, fill, stroke,
                            ' data-arrow="true"' if rel == "transition" else "",
                            attrs))
        # 无向边不画箭头
    lines.append('  </g>')
    lines.append('  <g id="layer-nodes">')
    for i, n in enumerate(nodes):
        fill = COLORS[i % len(COLORS)]
        ev = n.get("evidence_id", "")
        attrs = 'data-node-id="%s" data-kind="%s"' % (_esc(n["id"]), _esc(n.get("kind", "entity")))
        if ev:
            attrs += ' data-evidence-id="%s"' % _esc(ev)
        if n.get("source_ref"):
            attrs += ' data-source-ref="%s"' % _esc(n["source_ref"])
        lines.append('    <g %s>' % attrs)
        lines.append('      <rect x="%.1f" y="%.1f" width="%.1f" height="%.1f" '
                     'rx="7" fill="%s" stroke="#1F2937" stroke-width="1.3"/>'
                     % (n["x"], n["y"], n["w"], n["h"], fill))
        lines.append('      <text x="%.1f" y="%.1f" text-anchor="middle" '
                     'dominant-baseline="middle" font-size="14" fill="#FFFFFF" '
                     'font-weight="bold">%s</text>'
                     % (n["x"] + n["w"] / 2, n["y"] + n["h"] / 2 + 1,
                        _esc(n["label"])))
        lines.append('    </g>')
    lines.append('  </g>')
    # 图例
    legend_items = []
    seen_rel = set()
    for ed in edges:
        rel = ed.get("relation", "generic")
        if rel not in seen_rel and rel in RELATION_ZH:
            seen_rel.add(rel)
            legend_items.append((rel, RELATION_ZH[rel]))
    if legend_items:
        lines.append('  <g id="layer-legend">')
        lx, ly = MARGIN, int(h) - 60
        lines.append('    <rect x="%d" y="%d" width="%d" height="%d" rx="6" '
                     'fill="#F8F9FA" stroke="#D0D3D9"/>'
                     % (lx - 12, ly - 26, 150 + 110 * len(legend_items), 48))
        lines.append('    <text x="%d" y="%d" font-size="13" fill="#374151" '
                     'font-weight="bold">图例</text>' % (lx, ly - 8))
        for i, (rel, zh) in enumerate(legend_items):
            cx = lx + 24 + i * 120
            col = RELATION_COLOR.get(rel, "#555555")
            # 小箭头示意
            lines.append('      <line x1="%.1f" y1="%.1f" x2="%.1f" y2="%.1f" '
                         'stroke="%s" stroke-width="1.8"/>'
                         % (cx - 8, ly + 4, cx + 8, ly + 4, col))
            lines.append('      <polygon points="%.1f,%.1f %.1f,%.1f %.1f,%.1f" '
                         'fill="%s" stroke="%s" stroke-width="0.8"/>'
                         % (cx + 8, ly + 4, cx + 1, ly - 1, cx + 1, ly + 9, col, col))
            lines.append('      <text x="%d" y="%d" font-size="12" fill="#1F2937">%s</text>'
                         % (cx + 16, ly + 7, _esc(zh)))
        lines.append('  </g>')
    lines.append('</svg>')
    with open(out_path, "w", encoding="utf-8") as f:
        f.write("\n".join(lines))
    return out_path


def svg_inventory(path):
    text = read_text_safe(path)
    if not text:
        return {"nodes": 0, "edges": 0, "layers": 0, "valid": False}
    try:
        ET.fromstring(text)
        valid = True
    except Exception:
        valid = False
    return {
        "nodes": text.count('data-node-id='),
        "edges": text.count('data-edge-id='),
        "layers": text.count('<g id="layer-'),
        "valid": valid,
    }


# --------------------------------------------------------------------------
# 纯标准库光栅化 + PNG / PDF 兜底导出
# --------------------------------------------------------------------------

def hex_color(c):
    c = str(c).lstrip("#")
    if len(c) != 6:
        return (128, 128, 128)
    return tuple(int(c[i:i + 2], 16) for i in (0, 2, 4))


# 5x7 点阵字体（预览用；仅 ASCII，非 ASCII 画占位框）
FONT5X7 = {
    'A': ["###..", "#..#.", "#..#.", "#####", "#..#.", "#..#.", "#..#."],
    'B': ["####.", "#..#.", "#..#.", "####.", "#..#.", "#..#.", "####."],
    'C': [".###.", "#..#.", "#....", "#....", "#....", "#..#.", ".###."],
    'D': ["####.", "#..#.", "#..#.", "#..#.", "#..#.", "#..#.", "####."],
    'E': ["#####", "#....", "#....", "####.", "#....", "#....", "#####"],
    'F': ["#####", "#....", "#....", "####.", "#....", "#....", "#...."],
    'G': [".###.", "#..#.", "#....", "#.###", "#..#.", "#..#.", ".####"],
    'H': ["#..#.", "#..#.", "#..#.", "#####", "#..#.", "#..#.", "#..#."],
    'I': [".###.", "..#..", "..#..", "..#..", "..#..", "..#..", ".###."],
    'J': ["..###", "...#.", "...#.", "...#.", "...#.", "#..#.", ".##.."],
    'K': ["#..#.", "#.#..", "##...", "#.#..", "#.#..", "#..#.", "#..#."],
    'L': ["#....", "#....", "#....", "#....", "#....", "#....", "#####"],
    'M': ["#...#", "##.##", "#.#.#", "#.#.#", "#...#", "#...#", "#...#"],
    'N': ["#...#", "##..#", "#.#.#", "#..##", "#...#", "#...#", "#...#"],
    'O': [".###.", "#...#", "#...#", "#...#", "#...#", "#...#", ".###."],
    'P': ["####.", "#...#", "#...#", "####.", "#....", "#....", "#...."],
    'Q': [".###.", "#...#", "#...#", "#...#", "#.#.#", "#..#.", ".##.#"],
    'R': ["####.", "#..#.", "#..#.", "####.", "#.#..", "#..#.", "#..#."],
    'S': [".####", "#....", "#....", ".###.", "....#", "....#", "####."],
    'T': ["#####", "..#..", "..#..", "..#..", "..#..", "..#..", "..#.."],
    'U': ["#..#.", "#..#.", "#..#.", "#..#.", "#..#.", "#..#.", ".###."],
    'V': ["#..#.", "#..#.", "#..#.", "#..#.", "#..#.", ".#.#.", "..#.."],
    'W': ["#...#", "#...#", "#...#", "#.#.#", "#.#.#", "##.##", "#...#"],
    'X': ["#..#.", "#..#.", ".#.#.", "..#..", ".#.#.", "#..#.", "#..#."],
    'Y': ["#..#.", "#..#.", ".#.#.", "..#..", "..#..", "..#..", "..#.."],
    'Z': ["#####", "....#", "...#.", "..#..", ".#...", "#....", "#####"],
    '0': [".###.", "#..#.", "#..##", "#.#.#", "##..#", "#..#.", ".###."],
    '1': ["..#..", ".##..", "..#..", "..#..", "..#..", "..#..", ".###."],
    '2': [".###.", "#..#.", "....#", "...#.", "..#..", ".#...", "#####"],
    '3': ["#####", "...#.", "..#..", "...#.", "....#", "#..#.", ".###."],
    '4': ["...#.", "..##.", ".#.#.", "#..#.", "#####", "...#.", "...#."],
    '5': ["#####", "#....", "####.", "....#", "....#", "#..#.", ".###."],
    '6': ["..##.", ".#...", "#....", "####.", "#..#.", "#..#.", ".###."],
    '7': ["#####", "....#", "...#.", "..#..", ".#...", ".#...", ".#..."],
    '8': [".###.", "#..#.", "#..#.", ".###.", "#..#.", "#..#.", ".###."],
    '9': [".###.", "#..#.", "#..#.", ".####", "....#", "...#.", ".###."],
    ' ': [".....", ".....", ".....", ".....", ".....", ".....", "....."],
    '.': [".....", ".....", ".....", ".....", ".....", ".##..", ".##.."],
    ',': [".....", ".....", ".....", ".....", ".....", ".##..", ".#..."],
    '-': [".....", ".....", ".....", ".###.", ".....", ".....", "....."],
    '_': [".....", ".....", ".....", ".....", ".....", ".....", "#####"],
    '+': [".....", "..#..", "..#..", "#####", "..#..", "..#..", "....."],
    '(': ["...#.", "..#..", ".#...", ".#...", ".#...", "..#..", "...#."],
    ')': [".#...", "..#..", "...#.", "...#.", "...#.", "..#..", ".#..."],
    '/': ["....#", "...#.", "..#..", ".#...", "#....", ".....", "....."],
    ':': [".....", ".##..", ".##..", ".....", ".##..", ".##..", "....."],
    ';': [".....", ".##..", ".##..", ".....", ".##..", ".#...", "....."],
    '=': [".....", ".....", "#####", ".....", "#####", ".....", "....."],
    '!': ["..#..", "..#..", "..#..", "..#..", "..#..", ".....", "..#.."],
    '?': [".###.", "#..#.", "....#", "...#.", "..#..", ".....", "..#.."],
    '<': ["...#.", "..#..", ".#...", "#....", ".#...", "..#..", "...#."],
    '>': [".#...", "..#..", "...#.", "....#", "...#.", "..#..", ".#..."],
    '[': [".###.", ".#...", ".#...", ".#...", ".#...", ".#...", ".###."],
    ']': [".###.", "...#.", "...#.", "...#.", "...#.", "...#.", ".###."],
    '"': [".#.#.", ".#.#.", ".....", ".....", ".....", ".....", "....."],
    "'": ["..#..", "..#..", ".....", ".....", ".....", ".....", "....."],
    '&': [".##..", "#..#.", "#.#..", ".#...", "#.#.#", "#..#.", ".##.#"],
    '%': ["##..#", "##.#.", "...#.", "..#..", ".#...", "#.##.", "#..##"],
    '*': [".....", "#.#.#", ".###.", "#####", ".###.", "#.#.#", "....."],
    '#': [".#.#.", ".#.#.", "#####", ".#.#.", "#####", ".#.#.", ".#.#."],
}


class Raster:
    def __init__(self, w, h):
        self.w, self.h = w, h
        self.buf = bytearray([255, 255, 255]) * (w * h)

    def setpx(self, x, y, c):
        x, y = int(x), int(y)
        if 0 <= x < self.w and 0 <= y < self.h:
            i = (y * self.w + x) * 3
            self.buf[i], self.buf[i + 1], self.buf[i + 2] = c

    def fill_rect(self, x0, y0, x1, y1, c):
        for y in range(max(0, int(y0)), min(self.h, int(y1) + 1)):
            for x in range(max(0, int(x0)), min(self.w, int(x1) + 1)):
                self.setpx(x, y, c)

    def stroke_line(self, x0, y0, x1, y1, c, width=2):
        dx, dy = abs(x1 - x0), abs(y1 - y0)
        steps = max(dx, dy, 1)
        for i in range(int(steps) + 1):
            t = i / steps
            x = x0 + (x1 - x0) * t
            y = y0 + (y1 - y0) * t
            r = max(1, int(width / 2))
            for ox in range(-r, r + 1):
                for oy in range(-r, r + 1):
                    if ox * ox + oy * oy <= r * r + 1:
                        self.setpx(x + ox, y + oy, c)

    def fill_poly(self, pts, c):
        pts = [(p[0], p[1]) for p in pts]
        if len(pts) < 3:
            return
        miny = max(0, int(min(p[1] for p in pts)))
        maxy = min(self.h - 1, int(max(p[1] for p in pts)))
        for y in range(miny, maxy + 1):
            xs = []
            for i in range(len(pts)):
                x1, y1 = pts[i]; x2, y2 = pts[(i + 1) % len(pts)]
                if (y1 <= y < y2) or (y2 <= y < y1):
                    if y2 != y1:
                        xs.append(x1 + (y - y1) * (x2 - x1) / (y2 - y1))
            xs.sort()
            for k in range(0, len(xs) - 1, 2):
                self.fill_rect(xs[k], y, xs[k + 1], y, c)

    def stroke_poly(self, pts, c, width=1):
        for i in range(len(pts)):
            self.stroke_line(pts[i][0], pts[i][1],
                             pts[(i + 1) % len(pts)][0],
                             pts[(i + 1) % len(pts)][1], c, width)

    def fill_circle(self, cx, cy, r, c):
        for y in range(int(cy - r), int(cy + r) + 1):
            for x in range(int(cx - r), int(cx + r) + 1):
                if (x - cx) ** 2 + (y - cy) ** 2 <= r * r:
                    self.setpx(x, y, c)

    def text(self, x, y, s, c, scale=2):
        cx = x
        for ch in str(s):
            up = ch.upper()
            glyph = FONT5X7.get(up) or FONT5X7.get(ch)
            if glyph is None:
                # 非 ASCII：画浅色占位框（斜纹）
                self._placeholder(cx, y, 7 * scale, 7 * scale, c)
                cx += 7 * scale + scale
                continue
            for gy, row in enumerate(glyph):
                for gx, bit in enumerate(row):
                    if bit == "#":
                        self.fill_rect(cx + gx * scale, y + gy * scale,
                                       cx + gx * scale + scale - 1,
                                       y + gy * scale + scale - 1, c)
            cx += 5 * scale + scale

    def _placeholder(self, x, y, w, h, c):
        for yy in range(int(y), int(y + h)):
            for xx in range(int(x), int(x + w)):
                if (xx + yy) % 3 == 0:
                    self.setpx(xx, yy, c)


def rasterize_spec(spec, scale=2):
    w = int(spec.get("width", CANVAS_W) * scale)
    h = int(spec.get("height", CANVAS_H) * scale)
    r = Raster(w, h)
    byid = {n["id"]: n for n in spec.get("nodes", [])}
    for ed in spec.get("edges", []):
        if ed["source"] not in byid or ed["target"] not in byid:
            continue
        rel = ed.get("relation", "generic")
        col = hex_color(RELATION_COLOR.get(rel, "#555555"))
        p1, p2, u, tip = edge_geometry(byid, ed)
        lw = 2.2 if rel in ("activation", "inhibition", "phosphorylation") else 1.8
        r.stroke_line(p1[0] * scale, p1[1] * scale, p2[0] * scale, p2[1] * scale,
                      col, max(1, int(lw * scale * 0.6)))
        poly = arrow_polygon(tip, u[0], u[1], rel)
        if rel == "catalysis":
            r.fill_circle(tip[0] * scale, tip[1] * scale, 5 * scale, col)
        elif poly:
            pts = [(x * scale, y * scale) for x, y in poly]
            if rel in ("transition", "binding"):
                r.stroke_poly(pts, col, max(1, int(1.2 * scale)))
            else:
                r.fill_poly(pts, col)
    for i, n in enumerate(spec.get("nodes", [])):
        fill = hex_color(COLORS[i % len(COLORS)])
        r.fill_rect(n["x"] * scale, n["y"] * scale,
                    (n["x"] + n["w"]) * scale, (n["y"] + n["h"]) * scale, fill)
        # 节点描边
        r.stroke_poly([(n["x"] * scale, n["y"] * scale),
                       ((n["x"] + n["w"]) * scale, n["y"] * scale),
                       ((n["x"] + n["w"]) * scale, (n["y"] + n["h"]) * scale),
                       (n["x"] * scale, (n["y"] + n["h"]) * scale)],
                      (31, 41, 55), max(1, int(1.3 * scale)))
        label = str(n["label"])
        tw = (len(label) * 6) * scale
        tx = n["x"] * scale + n["w"] * scale / 2 - tw / 2
        ty = n["y"] * scale + n["h"] * scale / 2 - 7 * scale / 2
        r.text(tx, ty, label, (255, 255, 255), scale)
    return r


def write_png(path, raster):
    w, h = raster.w, raster.h
    raw = b"".join(b"\x00" + bytes(raster.buf[y * w * 3:(y + 1) * w * 3])
                   for y in range(h))
    comp = zlib.compress(raw, 9)

    def chunk(tag, data):
        c = struct.pack(">I", len(data)) + tag + data
        return c + struct.pack(">I", zlib.crc32(tag + data) & 0xffffffff)
    ihdr = struct.pack(">IIBBBBB", w, h, 8, 2, 0, 0, 0)
    png = b"\x89PNG\r\n\x1a\n" + chunk(b"IHDR", ihdr) + \
          chunk(b"IDAT", comp) + chunk(b"IEND", b"")
    with open(path, "wb") as f:
        f.write(png)


def write_pdf_raster(path, raster):
    w, h = raster.w, raster.h
    W, H = 612, 792
    scale = min(W / w, H / h)
    pw, ph = w * scale, h * scale
    x0, y0 = (W - pw) / 2, (H - ph) / 2
    stream = zlib.compress(bytes(raster.buf))
    objs = {
        1: b"<< /Type /Catalog /Pages 2 0 R >>",
        2: b"<< /Type /Pages /Kids [3 0 R] /Count 1 >>",
        3: (b"<< /Type /Page /Parent 2 0 R /MediaBox [0 0 %d %d] "
            b"/Contents 4 0 R /Resources << /XObject << /Im0 5 0 R >> >> >>"
            % (W, H)),
        5: (b"<< /Type /XObject /Subtype /Image /Width %d /Height %d "
            b"/ColorSpace /DeviceRGB /BitsPerComponent 8 /Filter /FlateDecode "
            b"/Length %d >>\nstream\n" % (w, h, len(stream)) + stream +
            b"\nendstream"),
    }
    content = b"q %.3f 0 0 %.3f %.3f %.3f cm /Im0 Do Q" % (pw, ph, x0, y0)
    objs[4] = b"<< /Length %d >>\nstream\n" % len(content) + content + \
              b"\nendstream"
    out = bytearray(b"%PDF-1.4\n")
    offsets = {}
    for i in range(1, 6):
        offsets[i] = len(out)
        out += b"%d 0 obj\n%s\nendobj\n" % (i, objs[i])
    xref = len(out)
    out += b"xref\n0 6\n0000000000 65535 f \n"
    for i in range(1, 6):
        out += b"%010d 00000 n \n" % offsets[i]
    out += b"trailer\n<< /Size 6 /Root 1 0 R >>\nstartxref\n%d\n%%%%EOF\n" % xref
    with open(path, "wb") as f:
        f.write(bytes(out))


def find_renderer():
    candidates = ["rsvg-convert", "inkscape", "resvg", "chromium",
                  "chromium-browser", "google-chrome", "chrome"]
    for c in candidates:
        try:
            subprocess.run([c, "--version"], capture_output=True, timeout=10)
            return c
        except Exception:
            continue
    return None


def export_svg(svg_path, out_dir, work_dir):
    """导出 PNG/PDF：优先外部渲染器，缺失时纯标准库光栅兜底。"""
    os.makedirs(out_dir, exist_ok=True)
    records = []
    spec_path = os.path.join(work_dir, "figure_spec.json")
    spec = load_json(spec_path) or {"nodes": [], "edges": [],
                                    "width": CANVAS_W, "height": CANVAS_H}
    renderer = find_renderer()
    png_path = os.path.join(out_dir, "figure.png")
    pdf_path = os.path.join(out_dir, "figure.pdf")
    if renderer:
        # 用外部渲染器得到矢量保真导出
        png_ok = _run_renderer(renderer, svg_path, png_path, "png")
        pdf_ok = _run_renderer(renderer, svg_path, pdf_path, "pdf")
        records.append({"path": "figure.png", "format": "png",
                        "tool": renderer, "status": "ok" if png_ok else "failed"})
        records.append({"path": "figure.pdf", "format": "pdf",
                        "tool": renderer, "status": "ok" if pdf_ok else "failed"})
    else:
        # 纯标准库光栅化兜底（几何保真，文字用 5x7 预览字体/占位框）
        raster = rasterize_spec(spec)
        write_png(png_path, raster)
        write_pdf_raster(pdf_path, raster)
        records.append({"path": "figure.png", "format": "png",
                        "width_px": raster.w, "height_px": raster.h,
                        "tool": "stdlib-raster", "status": "ok",
                        "font_check": "greeked-preview",
                        "note": "外部渲染器缺失，用纯标准库光栅化；非 ASCII 文字为占位，"
                                "权威可编辑文本见 figure.svg"})
        records.append({"path": "figure.pdf", "format": "pdf",
                        "tool": "stdlib-pdf", "status": "ok",
                        "note": "内嵌 raster 预览的 PDF"})
    return records


def _run_renderer(renderer, svg_path, out_path, fmt):
    try:
        if renderer == "rsvg-convert":
            cmd = [renderer, "-w", "1600", "-f", fmt, "-o", out_path, svg_path]
        elif renderer == "inkscape":
            cmd = [renderer, svg_path, "--export-type", fmt,
                   "--export-filename", out_path]
        elif renderer in ("chromium", "chromium-browser", "google-chrome", "chrome"):
            cmd = [renderer, "--headless", "--disable-gpu", "--no-sandbox",
                   "--screenshot=" + out_path, "--window-size=1600,1200",
                   "file://" + os.path.abspath(svg_path)]
            if fmt == "pdf":
                cmd = [renderer, "--headless", "--disable-gpu", "--no-sandbox",
                       "--print-to-pdf=" + out_path,
                       "file://" + os.path.abspath(svg_path)]
        else:  # resvg
            cmd = [renderer, svg_path, out_path]
        subprocess.run(cmd, capture_output=True, timeout=120, check=False)
        return os.path.exists(out_path) and os.path.getsize(out_path) > 0
    except Exception:
        return False


# --------------------------------------------------------------------------
# 校验与合并
# --------------------------------------------------------------------------

def validate_result_from_dict(res, output_dir):
    issues, warnings = [], []
    if not isinstance(res, dict):
        return ["result.json 不可解析"], []
    for key in ("case_id", "status", "sources", "uncertainty", "change_log"):
        if key not in res:
            issues.append("缺少字段: %s" % key)
    for f in res.get("editable_source_files", []):
        p = os.path.join(output_dir, f.get("path", ""))
        if not os.path.exists(p):
            issues.append("可编辑源文件不存在: %s" % f.get("path"))
    for f in res.get("export_files", []):
        if f.get("status") == "failed":
            warnings.append("导出失败(已如实标注): %s" % f.get("path"))
            continue
        p = os.path.join(output_dir, f.get("path", ""))
        if not os.path.exists(p):
            issues.append("导出件不存在: %s" % f.get("path"))
        else:
            with open(p, "rb") as fh:
                head = fh.read(8)
            if f.get("format") == "pdf" and not head.startswith(b"%PDF-"):
                issues.append("PDF 头不合法: %s" % f.get("path"))
            if f.get("format") == "png" and not head.startswith(b"\x89PNG"):
                issues.append("PNG 头不合法: %s" % f.get("path"))
    for ev in res.get("evidence_map", []):
        if not ev.get("locator") or not ev.get("quote"):
            warnings.append("证据 %s 缺 locator/quote" % ev.get("id"))
    if res.get("status") == "complete" and (issues or
            not res.get("editable_source_files")):
        issues.append("status=complete 但存在未决问题或缺少源文件")
    return issues, warnings


def validate_result(result_path, output_dir):
    res = load_json(result_path)
    if not isinstance(res, dict):
        return ["result.json 不可解析"], []
    return validate_result_from_dict(res, output_dir)


def merge_result(result_path, evidence_path, spec_path, work_dir, export_records):
    res = load_json(result_path) or {}
    evidence = load_json(evidence_path) if os.path.exists(evidence_path) else []
    spec = load_json(spec_path) if os.path.exists(spec_path) else {}
    if isinstance(evidence, list):
        res["evidence_map"] = evidence
    res["graph"] = {"nodes": spec.get("nodes", []),
                    "edges": spec.get("edges", [])}
    if os.path.exists(os.path.join(work_dir, "arrow_audit.json")):
        res["arrow_audit"] = load_json(os.path.join(work_dir, "arrow_audit.json")) or []
    if os.path.exists(os.path.join(work_dir, "layout_audit.json")):
        res["layout_audit"] = load_json(os.path.join(work_dir, "layout_audit.json")) or {}
    # provenance：节点 + 边 + 修正
    prov = []
    for n in spec.get("nodes", []):
        prov.append({"element": n["id"], "kind": "entity",
                     "evidence_id": n.get("evidence_id", ""),
                     "source_ref": n.get("source_ref", ""),
                     "mapping": "node label=%s" % n.get("label"),
                     "version": "v1", "confirmed": bool(n.get("evidence_id"))})
    for e in spec.get("edges", []):
        prov.append({"element": e["id"], "kind": "relation",
                     "evidence_id": e.get("evidence_id", ""),
                     "source_ref": e.get("source_ref", ""),
                     "mapping": "%s -> %s (%s)" % (e["source"], e["target"],
                                                    e.get("relation")),
                     "version": "v1", "confirmed": bool(e.get("evidence_id"))})
    res["provenance"] = prov
    res["editable_source_files"] = [{
        "path": "figure.svg", "kind": "svg", "layers": True,
        "editable_text": True,
        "note": "分层 SVG：layer-background/layer-edges/layer-nodes/layer-legend"}]
    res["export_files"] = export_records
    res["primary_outputs"] = [{"path": "figure.svg", "kind": "svg"}]
    # 证据 -> 图元 双向互指（evidence.map_to 回填）
    if isinstance(res.get("evidence_map"), list):
        by_ev = {}
        for n in spec.get("nodes", []):
            by_ev.setdefault(n.get("evidence_id", ""), []).append(n["id"])
        for e in spec.get("edges", []):
            by_ev.setdefault(e.get("evidence_id", ""), []).append(e["id"])
        for ev in res["evidence_map"]:
            ev["maps_to"] = sorted(set(by_ev.get(ev.get("id", ""), [])))
    res["change_log"] = (res.get("change_log") or []) + [{
        "time": now_iso(), "action": "merge",
        "detail": "合并 evidence_map/provenance/arrow_audit/layout_audit/export_files"}]
    return res
