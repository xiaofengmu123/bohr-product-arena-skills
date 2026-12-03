#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""core_impl.py — 关系图箭头校正与版面重排的实现层。

仅依赖 Python 标准库。外部工具（pdftotext、rsvg-convert、inkscape、magick）
一律通过 subprocess 调用；工具缺失时降级并把原因写入 uncertainty/degradations，
绝不伪造 PNG/PDF 或编造数值。

设计目标
--------
1. 确定性：同一份 /input 两次运行，图稿（figure.svg）、figure_spec.json 与
   evidence_map.json 字节一致。实现手段：固定随机种子、按稳定键排序、计数器式
   ID、json.dumps(sort_keys=True)、SVG 内不嵌时间戳。result.json 在设置
   SKILL_FROZEN_TIME 后同样字节一致（仅 change_log/runtime 的时间字段不同，
   属运行元数据，与科学内容隔离）。
2. 证据溯源：每个实体、关系、箭头校正都带 locator 与逐字 quote，写入 evidence_map；
   图元通过 data-evidence-id / data-source-ref 指回证据。
3. 诚实降级：材料不足、工具缺失、矛盾信息都以 uncertainty/degradations 显式记录。
"""

import json
import math
import os
import re
import shutil
import subprocess
import sys
import time
import xml.etree.ElementTree as ET
from collections import defaultdict, deque

# --------------------------------------------------------------------------- #
# 常量
# --------------------------------------------------------------------------- #
SVG_NS = "http://www.w3.org/2000/svg"

NODE_W = 150
NODE_H = 56
LAYER_DX = 230
LAYER_DY = 104
MARGIN = 60
DEFAULT_W = 1600
DEFAULT_H = 1000

COLORS = {
    "node_fill": "#f5f7fa",
    "node_stroke": "#33414f",
    "entity": "#f5f7fa",
    "activation": "#1f7a63",
    "inhibition": "#c0392b",
    "binding": "#2f5d94",
    "contains": "#b0811a",
    "undefined": "#6b7280",
    "text": "#1a1a1a",
    "legend_fill": "#fbfcfd",
}

ARROW_TYPES = {"activation", "inhibition", "binding", "contains", "undefined"}

# 中文/英文关系动词 -> 关系类型（用于文本抽取，属启发式，需要显式标注 basis）
RELATION_PATTERNS = {
    "activation": [
        r"激活", r"促进", r"诱导", r"上调", r"增强", r"磷酸化", r"驱动",
        r"activate", r"induce", r"promote", r"up-?regulate", r"enhance",
        r"phosphorylat", r"drive", r"stimulat",
    ],
    "inhibition": [
        r"抑制", r"阻断", r"下调", r"削弱", r"拮抗", r"失活",
        r"inhibit", r"suppress", r"down-?regulate", r"block", r"antagoniz",
        r"repress", r"attenuat",
    ],
    "binding": [
        r"结合", r"互作", r"相互作用", r"关联", r"招募", r"形成复合体",
        r"bind", r"interact", r"associat", r"recruit", r"complex",
    ],
    "contains": [
        r"包含", r"由.{0,6}组成", r"包括", r"隶属于", r"consist of",
        r"comprise", r"include", r"belong",
    ],
}

# --------------------------------------------------------------------------- #
# 时间与确定性
# --------------------------------------------------------------------------- #
def now_iso():
    """返回 ISO8601 时间；SKILL_FROZEN_TIME 存在时返回冻结值以保证字节级复现。"""
    frozen = os.environ.get("SKILL_FROZEN_TIME")
    if frozen:
        return frozen
    return time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime())


# --------------------------------------------------------------------------- #
# 通用 IO（容错）
# --------------------------------------------------------------------------- #
def read_text(path, limit=2 * 1024 * 1024):
    """按 utf-8-sig 读文本并容错 BOM/坏编码；超限返回前缀。"""
    try:
        with open(path, "r", encoding="utf-8-sig", errors="replace") as f:
            data = f.read(limit)
        return data
    except OSError as e:
        return ""


def load_json(path):
    try:
        with open(path, "r", encoding="utf-8-sig") as f:
            return json.load(f)
    except (OSError, ValueError):
        return None


def save_json(path, obj):
    os.makedirs(os.path.dirname(os.path.abspath(path)), exist_ok=True)
    tmp = path + ".tmp"
    with open(tmp, "w", encoding="utf-8") as f:
        json.dump(obj, f, ensure_ascii=False, indent=2, sort_keys=True)
        f.write("\n")
    os.replace(tmp, path)
    return path


def stable_id(prefix, idx):
    return "%s%03d" % (prefix, idx)


# --------------------------------------------------------------------------- #
# 输入发现与案例扫描
# --------------------------------------------------------------------------- #
def discover_inputs(input_dir):
    """扫描 /input，返回 (case_path, task_path, materials, warnings)。不假设固定文件名。"""
    warnings = []
    case_path = os.path.join(input_dir, "case.json")
    task_path = os.path.join(input_dir, "task.md")
    if not os.path.exists(case_path):
        alt = _find_case_json(input_dir)
        if alt:
            case_path = alt
        else:
            warnings.append("未找到 case.json")
    if not os.path.exists(task_path):
        alt = _find_file(input_dir, "task.md")
        if alt:
            task_path = alt
        else:
            warnings.append("未找到 task.md")

    materials = []
    for root, _dirs, files in os.walk(input_dir):
        for fn in sorted(files):
            full = os.path.join(root, fn)
            if full in (case_path, task_path):
                continue
            if fn in ("case.json", "task.md") and root == input_dir:
                continue
            try:
                size = os.path.getsize(full)
            except OSError:
                continue
            if size == 0:
                warnings.append("空文件跳过: %s" % full)
                continue
            if size > 2 * 1024 * 1024:
                warnings.append("超过 2MB 上限，跳过: %s" % full)
                continue
            materials.append(full)
    return case_path, task_path, materials, warnings


def _find_case_json(input_dir):
    for root, _dirs, files in os.walk(input_dir):
        for fn in sorted(files):
            if fn.endswith(".json"):
                p = os.path.join(root, fn)
                obj = load_json(p)
                if isinstance(obj, dict) and ("case_id" in obj or "id" in obj or
                                              "output_contract" in obj):
                    return p
    return None


def _find_file(input_dir, name):
    for root, _dirs, files in os.walk(input_dir):
        if name in files:
            return os.path.join(root, name)
    return None


def mandatory_fields(contract):
    """从 output_contract 中抽取必须回填的字段名列表（兼容多种写法）。"""
    if not isinstance(contract, dict):
        return []
    if isinstance(contract.get("properties"), dict):
        props = contract["properties"]
        req = contract.get("required")
        return req if isinstance(req, list) else sorted(props.keys())
    if isinstance(contract.get("required"), list):
        return [str(x) for x in contract["required"]]
    if isinstance(contract.get("fields"), list):
        out = []
        for f in contract["fields"]:
            if isinstance(f, dict):
                out.append(f.get("name") or f.get("field") or "")
            else:
                out.append(str(f))
        return [x for x in out if x]
    return [k for k in contract.keys()
            if k not in ("version", "$schema", "title", "description", "type")]


def scan_cases_and_tasks(case_path, task_path):
    case_raw = load_json(case_path) if os.path.exists(case_path) else {}
    case = case_raw if isinstance(case_raw, dict) else {}
    case_id = None
    if case:
        case_id = case.get("case_id") or case.get("id")
    if not case_id:
        # 坏 JSON / 空对象一律归为 unknown，不使用文件名冒充案例标识
        case_id = "unknown"
    contract = (case.get("output_contract") or case.get("outputContract") or
                case.get("contract") or {})
    if not isinstance(contract, dict):
        contract = {}
    task_text = read_text(task_path) if os.path.exists(task_path) else ""
    return {
        "case_id": str(case_id),
        "task_text": task_text,
        "case": case,
        "contract_fields": mandatory_fields(contract),
        "case_keys": sorted(case.keys()),
    }


def make_skeleton(summary, started_at):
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
        "change_log": [{
            "time": started_at,
            "action": "scaffold",
            "detail": "落盘 partial 结果骨架，后续只做增量改进",
        }],
        "runtime": {
            "started_at": started_at,
            "case_keys": summary.get("case_keys", []),
            "contract_fields": summary.get("contract_fields", []),
        },
    }
    return res


# --------------------------------------------------------------------------- #
# 关系图解析（SVG / DOT / Mermaid / GraphML / JSON 自动识别）
# --------------------------------------------------------------------------- #
def _strip_ns(tag):
    if "}" in tag:
        return tag.split("}", 1)[1]
    return tag


def detect_format(path, text):
    low = (path or "").lower()
    head = (text or "").strip()[:200].lower()
    if low.endswith(".svg") or "<svg" in head:
        return "svg"
    if low.endswith(".dot") or low.endswith(".gv") or head.startswith(("digraph", "graph")):
        return "dot"
    if low.endswith(".graphml") or "<graphml" in head:
        return "graphml"
    if low.endswith((".mmd", ".mermaid")) or head.startswith(("graph ", "flowchart", "%%{")):
        return "mermaid"
    if low.endswith(".json"):
        return "json"
    return "unknown"


def parse_graph(path, text=None):
    """把来源图解析为规范化图模型。返回 (graph, warnings)。"""
    warnings = []
    if text is None:
        text = read_text(path)
    fmt = detect_format(path, text)
    graph = {"nodes": [], "edges": []}
    try:
        if fmt == "json":
            obj = json.loads(text)
            _parse_json_graph(obj, graph)
        elif fmt == "dot":
            _parse_dot(text, graph)
        elif fmt == "mermaid":
            _parse_mermaid(text, graph)
        elif fmt == "graphml":
            _parse_graphml(text, graph)
        elif fmt == "svg":
            _parse_svg(text, graph)
        else:
            warnings.append("无法识别的图格式: %s，返回空图" % (path or "stdin"))
    except Exception as e:  # 解析失败不崩溃
        warnings.append("图解析失败 %s: %s" % (path or "stdin", e))
        graph = {"nodes": [], "edges": []}
    return _normalize_graph(graph), warnings


def _normalize_graph(graph):
    nodes, edges = graph.get("nodes", []), graph.get("edges", [])
    out_nodes, out_edges = [], []
    seen = set()
    idx = 0
    for n in sorted(nodes, key=lambda x: (str(x.get("label", "")), str(x.get("id", "")))):
        nid = n.get("id") or ("n%d" % (idx + 1))
        idx += 1
        if nid in seen:
            continue
        seen.add(nid)
        kind = n.get("kind") or "entity"
        out_nodes.append({
            "id": nid, "label": str(n.get("label") or n.get("name") or nid),
            "kind": kind if kind in ("entity", "complex", "process", "data") else "entity",
            "x": n.get("x"), "y": n.get("y"),
        })
    label2id = {}
    for n in out_nodes:
        label2id.setdefault(n["label"].lower(), n["id"])
        label2id.setdefault(n["id"].lower(), n["id"])

    def resolve(ref):
        if ref is None:
            return None
        r = str(ref).strip()
        if r in seen:
            return r
        return label2id.get(r.lower())

    idx = 0
    for e in edges:
        s, t = resolve(e.get("source")), resolve(e.get("target"))
        if s is None or t is None or s == t:
            continue
        etype = e.get("type")
        if etype not in ARROW_TYPES:
            etype = "undefined"
        out_edges.append({
            "id": "e%d" % (idx + 1), "source": s, "target": t,
            "type": etype, "label": str(e.get("label") or ""),
            "direction": e.get("direction") or "forward",
        })
        idx += 1
    out_edges.sort(key=lambda x: (x["source"], x["target"], x["type"], x["label"]))
    for i, e in enumerate(out_edges):
        e["id"] = "e%03d" % (i + 1)
    return {"nodes": out_nodes, "edges": out_edges}


def _parse_json_graph(obj, graph):
    nodes = obj.get("nodes") or obj.get("entities") or obj.get("vertices") or []
    edges = obj.get("edges") or obj.get("relations") or obj.get("links") or []
    graph["nodes"] = list(nodes)
    for e in edges:
        graph["edges"].append({
            "source": e.get("source") or e.get("from") or e.get("src"),
            "target": e.get("target") or e.get("to") or e.get("dst"),
            "type": e.get("type") or e.get("relation") or e.get("arrow"),
            "label": e.get("label") or e.get("name"),
            "direction": e.get("direction"),
        })


def _parse_dot(text, graph):
    # 逐条匹配 node [..] 与 A -> B / A -- B
    for m in re.finditer(r'([A-Za-z_][\w.]*)\s*\[([^\]]*)\]', text):
        nid, attrs = m.group(1), m.group(2)
        label = re.search(r'label\s*=\s*"([^"]*)"', attrs)
        graph["nodes"].append({"id": nid, "label": label.group(1) if label else nid})
    node_ids = {n["id"] for n in graph["nodes"]}
    edge_re = re.compile(r'([A-Za-z_][\w.]*)\s*(-[->]+|->)\s*([A-Za-z_][\w.]*)\s*(?:\[([^\]]*)\])?')
    for m in edge_re.finditer(text):
        s, op, t, attrs = m.group(1), m.group(2), m.group(3), m.group(4) or ""
        label = re.search(r'label\s*=\s*"([^"]*)"', attrs)
        etype = "undefined"
        if "arrowhead=none" in attrs or "dir=none" in attrs:
            etype = "binding"
        if "tee" in attrs or "odot" in attrs:
            etype = "inhibition"
        graph["edges"].append({
            "source": s, "target": t, "type": etype,
            "label": label.group(1) if label else "", "direction": "forward",
        })
    for n in node_ids:
        if not any(x["id"] == n for x in graph["nodes"]):
            graph["nodes"].append({"id": n, "label": n})


def _parse_mermaid(text, graph):
    # flowchart LR; A --> B |label| ; A -.-> B ; A --- B
    node_re = re.compile(r'\b([A-Za-z_][\w]*)\s*\[([^\]]*)\]')
    for m in node_re.finditer(text):
        graph["nodes"].append({"id": m.group(1), "label": m.group(2)})
    edge_re = re.compile(
        r'([A-Za-z_][\w]*)\s*(-->|-.->|---|==>)\s*(?:\|([^|]*)\|)?\s*([A-Za-z_][\w]*)')
    for m in edge_re.finditer(text):
        s, op, label, t = m.group(1), m.group(2), m.group(3), m.group(4)
        etype = {"-->": "activation", "==>": "activation",
                 "-.->": "undefined", "---": "binding"}.get(op, "undefined")
        graph["edges"].append({"source": s, "target": t, "type": etype,
                               "label": (label or "").strip()})
    ids = set()
    for m in re.finditer(r'\b([A-Za-z_][\w]*)\b', text):
        ids.add(m.group(1))
    # 只把出现过的 id 当节点（避免关键字误判）
    node_ids = {n["id"] for n in graph["nodes"]}
    for i in ids:
        if i not in node_ids and i not in ("graph", "flowchart", "subgraph", "end",
                                           "LR", "TD", "RL", "BT", "TB", "classDef",
                                           "class", "linkStyle", "style"):
            graph["nodes"].append({"id": i, "label": i})


def _parse_graphml(text, graph):
    root = ET.fromstring(text)
    for el in root.iter():
        if _strip_ns(el.tag) == "node":
            nid = el.get("id")
            label = None
            for d in el.iter():
                if _strip_ns(d.tag) == "data" and (d.get("key", "").lower() == "label"
                                                   or "label" in d.get("key", "").lower()):
                    label = (d.text or "").strip()
            graph["nodes"].append({"id": nid, "label": label or nid})
        elif _strip_ns(el.tag) == "edge":
            graph["edges"].append({
                "source": el.get("source"), "target": el.get("target"),
                "type": "undefined", "label": "",
            })


def _parse_svg(text, graph):
    """尽力解析 SVG：形状/文本元素作为节点，连线元素作为边。启发式，需标注 basis。"""
    try:
        root = ET.fromstring(text)
    except ET.ParseError:
        return
    texts = {}
    # 收集 <text> 内容与其中心
    for t in root.iter():
        if _strip_ns(t.tag) != "text":
            continue
        label = "".join(t.itertext()).strip()
        if not label:
            continue
        x = _num(t.get("x")); y = _num(t.get("y"))
        texts[t] = (label, x, y)
    # 节点：有 text 子元素或 title 的形状元素
    for el in root.iter():
        tag = _strip_ns(el.tag)
        if tag not in ("g", "rect", "ellipse", "circle", "path", "polygon"):
            continue
        label_here = None
        for child in el:
            if child in texts:
                label_here = texts[child][0]
        if label_here:
            nid = el.get("id") or ("n%d" % (len(graph["nodes"]) + 1))
            graph["nodes"].append({"id": nid, "label": label_here})
    # 边：line/path/polyline 且带 marker 或箭头
    for el in root.iter():
        tag = _strip_ns(el.tag)
        if tag not in ("line", "path", "polyline"):
            continue
        marker = (el.get("marker-end") or el.get("marker-start") or "")
        if not marker:
            continue
        etype = "undefined"
        if "tee" in marker or "bar" in marker or "inhibit" in marker:
            etype = "inhibition"
        elif "arrow" in marker or "tri" in marker:
            etype = "activation"
        graph["edges"].append({
            "source": "", "target": "", "type": etype, "label": "",
        })


def _num(v):
    try:
        return float(str(v).strip().replace("px", ""))
    except (TypeError, ValueError):
        return 0.0


# --------------------------------------------------------------------------- #
# 材料文本与关系证据抽取
# --------------------------------------------------------------------------- #
def extract_pdf_text(path, workdir):
    """调用 pdftotext 抽取 PDF 文本；失败返回 (pages, note)。"""
    pages = {}
    note = ""
    for tool in ("pdftotext",):
        if shutil.which(tool) is None:
            note = "缺少 %s，无法抽取 PDF 文本" % tool
            return pages, note
        try:
            proc = subprocess.run(
                [tool, "-layout", path, "-"],
                stdout=subprocess.PIPE, stderr=subprocess.PIPE,
                timeout=120, check=False)
            out = proc.stdout.decode("utf-8", "replace")
            if out.strip():
                # 用换页符切页
                parts = re.split(r"\f", out)
                for i, p in enumerate(parts, 1):
                    if p.strip():
                        pages[i] = p.strip()
                note = "pdftotext 文本层抽取成功"
                return pages, note
            note = "pdftotext 返回空文本，可能无文本层"
        except (OSError, subprocess.TimeoutExpired) as e:
            note = "pdftotext 失败: %s" % e
    return pages, note


def read_material_text(path):
    """读非 PDF 材料文本。"""
    low = path.lower()
    if low.endswith(".pdf"):
        return ""
    return read_text(path)


def _split_sentences(text):
    return [s.strip() for s in re.split(r'(?<=[。！？.!?])\s*|\n+', text) if s.strip()]


def extract_relations_from_text(text, source_ref, locator_base=None):
    """从文本中启发式抽取 (实体A, 关系, 实体B)。返回断言列表，带逐字 quote。"""
    assertions = []
    seen = set()
    for para_no, para in enumerate(re.split(r"\n\s*\n", text), 1):
        for s in _split_sentences(para):
            if len(s) < 4:
                continue
            for rtype, pats in RELATION_PATTERNS.items():
                for pat in pats:
                    mm = list(re.finditer(pat, s, re.IGNORECASE))
                    if not mm:
                        continue
                    # 取关系动词前后的候选实体（长度 1-24 的词段）
                    for m in mm:
                        left = s[:m.start()].strip()
                        right = s[m.end():].strip()
                        a = _tail_entity(left)
                        b = _head_entity(right)
                        if not a or not b or a == b:
                            continue
                        key = (rtype, a.lower(), b.lower(), s)
                        if key in seen:
                            continue
                        seen.add(key)
                        loc = {"anchor": "para %d" % para_no}
                        if locator_base:
                            loc["source"] = locator_base
                        assertions.append({
                            "entity_a": a, "entity_b": b, "relation_type": rtype,
                            "quote": s,
                            "locator": loc,
                            "source_ref": source_ref,
                            "basis": "text",
                        })
    # 稳定去重（保持出现顺序）
    out, ids = [], set()
    for a in assertions:
        k = (a["entity_a"].lower(), a["entity_b"].lower(), a["relation_type"], a["quote"])
        if k not in ids:
            ids.add(k)
            out.append(a)
    return out


def _tail_entity(s):
    m = re.search(r'([A-Za-z0-9][\w\-/＋+]{0,23}|[\u4e00-\u9fffA-Za-z0-9][\w\u4e00-\u9fff\-/＋+]{0,11})$', s)
    if m:
        return m.group(1).strip("，。；：,;:()（） ")
    return ""


def _head_entity(s):
    m = re.match(r'\s*([A-Za-z0-9][\w\-/＋+]{0,23}|[\u4e00-\u9fffA-Za-z0-9][\w\u4e00-\u9fff\-/＋+]{0,11})', s)
    if m:
        return m.group(1).strip("，。；：,;:()（） ")
    return ""


# --------------------------------------------------------------------------- #
# 箭头校正
# --------------------------------------------------------------------------- #
def build_evidence(assertions, nodes):
    """给断言与实体分配确定性 evidence id，建立证据映射。"""
    evidence = []
    label2id = {}
    for n in nodes:
        label2id.setdefault(n["label"].lower(), n["id"])
    idx = 0
    for n in nodes:
        idx += 1
        ev = {
            "id": stable_id("ev", idx), "claim_kind": "entity",
            "claim": "实体 %s 出现在图中" % n["label"],
            "source_ref": n.get("source_ref") or "figure-source",
            "locator": {"anchor": "diagram"}, "quote": n["label"],
            "status": "confirmed", "basis": "diagram", "maps_to": [n["id"]],
            "notes": "实体来自来源图结构",
        }
        n["evidence_id"] = ev["id"]
        evidence.append(ev)
    for a in assertions:
        idx += 1
        aid = label2id.get(a["entity_a"].lower())
        bid = label2id.get(a["entity_b"].lower())
        maps = [x for x in (aid, bid) if x]
        evidence.append({
            "id": stable_id("ev", idx), "claim_kind": "relation",
            "claim": "%s --%s--> %s" % (a["entity_a"], a["relation_type"], a["entity_b"]),
            "source_ref": a["source_ref"], "locator": a["locator"],
            "quote": a["quote"], "status": "confirmed",
            "basis": a.get("basis", "text"), "maps_to": maps,
            "notes": "文本关系抽取（启发式，需复核方向）",
        })
    return evidence


def apply_assertions(graph, assertions, evidence):
    """按证据断言校正箭头方向/类型；返回变更清单。"""
    changes = []
    label2id = {}
    for n in graph["nodes"]:
        label2id.setdefault(n["label"].lower(), n["id"])
    ev_by_claim = {}
    for ev in evidence:
        if ev["claim_kind"] == "relation":
            ev_by_claim[(ev["claim"],)] = ev["id"]

    edges = graph["edges"]
    # 建立索引：source->target 与 reverse
    index = {}
    for e in edges:
        index.setdefault((e["source"], e["target"]), []).append(e)
        index.setdefault((e["target"], e["source"]), []).append(e)

    def find_edge(a, b):
        return index.get((a, b), []) or index.get((b, a), [])

    for a in assertions:
        aid = label2id.get(a["entity_a"].lower())
        bid = label2id.get(a["entity_b"].lower())
        if aid is None or bid is None:
            changes.append({"kind": "unmapped", "assertion": a,
                            "note": "断言实体未出现在图中，无法定位边"})
            continue
        cand = find_edge(aid, bid)
        ev_id = None
        for ev in evidence:
            if ev.get("claim_kind") == "relation" and ev.get("quote") == a["quote"]:
                ev_id = ev["id"]
                break
        if not cand:
            # 图中缺边：按断言补边，并标记 added
            e = {"id": "", "source": aid, "target": bid, "type": a["relation_type"],
                 "label": a["relation_type"], "direction": "forward",
                 "evidence_id": ev_id, "source_ref": a["source_ref"],
                 "corrected": True, "correction_note": "依据原文补边",
                 "original": None}
            edges.append(e)
            index.setdefault((aid, bid), []).append(e)
            changes.append({"kind": "added", "edge": (aid, bid),
                            "relation": a["relation_type"], "evidence_id": ev_id})
            continue
        e = cand[0]
        # 方向判断：断言是 a->b；若边是 b->a 则方向反了
        reversed_dir = (e["source"] == bid and e["target"] == aid)
        wrong_type = e["type"] != a["relation_type"]
        if reversed_dir or wrong_type or e["type"] == "undefined":
            e["original"] = {"source": e["source"], "target": e["target"],
                             "type": e["type"], "direction": e["direction"]}
            if reversed_dir:
                e["source"], e["target"] = aid, bid
            e["type"] = a["relation_type"]
            e["direction"] = "forward"
            e["corrected"] = True
            e["evidence_id"] = ev_id
            e["source_ref"] = a["source_ref"]
            e["correction_note"] = "依据原文校正箭头方向/类型"
            changes.append({"kind": "corrected", "edge": (aid, bid),
                            "was": e["original"], "now": a["relation_type"],
                            "reversed": reversed_dir, "evidence_id": ev_id})
    # 重新排序并分配确定 id
    edges.sort(key=lambda x: (x["source"], x["target"], x["type"], x.get("label", "")))
    for i, e in enumerate(edges):
        if not e.get("id"):
            e["id"] = "e%03d" % (i + 1)
    return changes


# --------------------------------------------------------------------------- #
# 确定性版面
# --------------------------------------------------------------------------- #
def layout_graph(graph, mode="layered", canvas_w=DEFAULT_W, canvas_h=DEFAULT_H):
    nodes = graph["nodes"]
    edges = graph["edges"]
    n = len(nodes)
    if mode == "preserve":
        _layout_preserve(nodes, canvas_w, canvas_h)
    elif mode == "grid":
        cols = max(1, math.ceil(math.sqrt(n)))
        for i, nd in enumerate(nodes):
            nd["x"] = MARGIN + (i % cols) * LAYER_DX
            nd["y"] = MARGIN + (i // cols) * LAYER_DY
    else:  # layered（默认）：最长路径分层 + 层内稳定排序
        _layout_layered(nodes, edges)
    # 若节点没有坐标（如 SVG 解析失败），退化为网格
    for i, nd in enumerate(nodes):
        if nd.get("x") is None or nd.get("y") is None:
            cols = max(1, math.ceil(math.sqrt(n)))
            nd["x"] = MARGIN + (i % cols) * LAYER_DX
            nd["y"] = MARGIN + (i // cols) * LAYER_DY
    return nodes


def _layout_preserve(nodes, canvas_w, canvas_h):
    """保留原坐标，仅做确定性去重叠（右移/下移）。"""
    placed = []
    for nd in sorted(nodes, key=lambda x: (x.get("y") or 0, x.get("x") or 0, x["label"])):
        x = float(nd.get("x") or MARGIN)
        y = float(nd.get("y") or MARGIN)
        while any(_overlap(x, y, p[0], p[1]) for p in placed):
            x += NODE_W + 16
            if x > canvas_w - NODE_W:
                x = MARGIN
                y += NODE_H + 24
        nd["x"], nd["y"] = x, y
        placed.append((x, y))


def _overlap(x1, y1, x2, y2):
    return abs(x1 - x2) < NODE_W and abs(y1 - y2) < NODE_H


def _layout_layered(nodes, edges):
    ids = [n["id"] for n in nodes]
    indeg = {i: 0 for i in ids}
    adj = defaultdict(list)
    for e in edges:
        adj[e["source"]].append(e["target"])
        indeg[e["target"]] = indeg.get(e["target"], 0) + 1
    # 分层：最长路径（对 DAG），环内节点归零层
    layer = {}
    q = deque([i for i in ids if indeg.get(i, 0) == 0])
    for i in q:
        layer.setdefault(i, 0)
    while q:
        u = q.popleft()
        for v in adj.get(u, []):
            layer[v] = max(layer.get(v, 0), layer.get(u, 0) + 1)
            indeg[v] -= 1
            if indeg[v] == 0:
                q.append(v)
    for i in ids:
        layer.setdefault(i, 0)
    buckets = defaultdict(list)
    for i in ids:
        buckets[layer[i]].append(i)
    y_offset = {}
    for lv in sorted(buckets):
        for rank, nid in enumerate(sorted(buckets[lv], key=lambda i: nodes[ids.index(i)]["label"])):
            y_offset[nid] = rank
    for nd in nodes:
        lv = layer[nd["id"]]
        nd["x"] = MARGIN + lv * LAYER_DX
        nd["y"] = MARGIN + y_offset[nd["id"]] * LAYER_DY


# --------------------------------------------------------------------------- #
# SVG 渲染（分层、可编辑、带 data-evidence 溯源）
# --------------------------------------------------------------------------- #
def render_svg(spec, out_path):
    graph = spec.get("graph", {})
    nodes = graph.get("nodes", [])
    edges = graph.get("edges", [])
    layout = spec.get("layout", {})
    w = int(layout.get("width") or DEFAULT_W)
    h = int(layout.get("height") or DEFAULT_H)
    parts = []
    parts.append('<?xml version="1.0" encoding="UTF-8"?>')
    parts.append('<svg xmlns="http://www.w3.org/2000/svg" width="%d" height="%d" '
                 'viewBox="0 0 %d %d">' % (w, h, w, h))
    parts.append('  <title>%s</title>' % _esc(spec.get("title") or spec.get("case_id", "figure")))
    parts.append('  <desc>分层可编辑关系图；图元经 data-evidence-id 指向证据。</desc>')
    parts.append('  <defs>')
    parts.append(_marker("arrow-act", COLORS["activation"], "M 0 0 L 10 5 L 0 10 z"))
    parts.append(_marker("arrow-inh", COLORS["inhibition"], "M 0 0 L 10 5 L 0 10 z"))
    parts.append(_marker_tee("tee-inh", COLORS["inhibition"]))
    parts.append(_marker("diamond", COLORS["contains"], "M 5 0 L 10 5 L 5 10 L 0 5 z"))
    parts.append('  </defs>')

    # layer 顺序：边在下，节点在上，标注与图例最上
    parts.append('  <g id="layer-edges">')
    for e in edges:
        parts.append(_edge_svg(e, nodes))
    parts.append('  </g>')
    parts.append('  <g id="layer-nodes">')
    for nd in nodes:
        parts.append(_node_svg(nd))
    parts.append('  </g>')
    parts.append('  <g id="layer-labels">')
    for nd in nodes:
        parts.append(_node_label_svg(nd))
    parts.append('  </g>')
    parts.append('  <g id="layer-legend">')
    parts.append(_legend_svg(spec.get("legend"), w, h))
    parts.append('  </g>')
    parts.append('  <g id="layer-meta">')
    parts.append('    <metadata>%s</metadata>' % _esc(json.dumps(
        {"case_id": spec.get("case_id", ""), "source_file": spec.get("source_file", ""),
         "deterministic": True}, ensure_ascii=False, sort_keys=True)))
    parts.append('  </g>')
    parts.append('</svg>')
    with open(out_path, "w", encoding="utf-8") as f:
        f.write("\n".join(parts) + "\n")
    return out_path


def _esc(s):
    return (str(s).replace("&", "&amp;").replace("<", "&lt;")
            .replace(">", "&gt;").replace('"', "&quot;"))


def _marker(mid, color, d):
    return ('    <marker id="%s" viewBox="0 0 10 10" refX="9" refY="5" '
            'markerWidth="8" markerHeight="8" orient="auto-start-reverse">'
            '<path d="%s" fill="%s"/></marker>' % (mid, d, color))


def _marker_tee(mid, color):
    return ('    <marker id="%s" viewBox="0 0 10 10" refX="8" refY="5" '
            'markerWidth="8" markerHeight="8" orient="auto">'
            '<line x1="0" y1="0" x2="0" y2="10" stroke="%s" stroke-width="2"/>'
            '</marker>' % (mid, color))


def _node_center(nd):
    x = float(nd.get("x", MARGIN)) + NODE_W / 2
    y = float(nd.get("y", MARGIN)) + NODE_H / 2
    return x, y


def _edge_svg(e, nodes):
    lookup = {n["id"]: n for n in nodes}
    s, t = lookup.get(e["source"]), lookup.get(e["target"])
    if s is None or t is None:
        return ""
    x1, y1 = _node_center(s)
    x2, y2 = _node_center(t)
    dx, dy = x2 - x1, y2 - y1
    L = math.hypot(dx, dy) or 1.0
    ux, uy = dx / L, dy / L
    r = NODE_H / 2 + 6
    sx, sy = x1 + ux * r, y1 + uy * r
    tx, ty = x2 - ux * r, y2 - uy * r
    color = COLORS.get(e["type"], COLORS["undefined"])
    marker_end = {"activation": "url(#arrow-act)", "inhibition": "url(#arrow-inh)",
                  "binding": "", "contains": "", "undefined": ""}.get(e["type"], "")
    marker_start = ""
    if e.get("direction") in ("bidirectional", "both"):
        marker_start = {"activation": "url(#arrow-act)", "inhibition": "url(#arrow-inh)",
                        "binding": "", "contains": "url(#diamond)"}.get(e["type"], "")
    if e["type"] == "contains":
        marker_start = "url(#diamond)"
    attrs = []
    if e.get("evidence_id"):
        attrs.append('data-evidence-id="%s"' % _esc(e["evidence_id"]))
    if e.get("source_ref"):
        attrs.append('data-source-ref="%s"' % _esc(e["source_ref"]))
    if e.get("corrected"):
        attrs.append('data-corrected="true"')
    label = e.get("label") or ""
    mid_x, mid_y = (sx + tx) / 2, (sy + ty) / 2
    dash = ' stroke-dasharray="6 5"' if e["type"] == "undefined" else ""
    line = ('    <g class="edge" id="%s" %s>'
            '<line x1="%.1f" y1="%.1f" x2="%.1f" y2="%.1f" stroke="%s" '
            'stroke-width="1.8"%s marker-end="%s" marker-start="%s"/>'
            % (_esc(e["id"]), " ".join(attrs), sx, sy, tx, ty, color, dash,
               marker_end, marker_start))
    if label:
        line += ('<text x="%.1f" y="%.1f" text-anchor="middle" font-size="11" '
                 'fill="%s">%s</text>' % (mid_x, mid_y - 8, COLORS["text"], _esc(label)))
    line += '</g>'
    return line


def _node_svg(nd):
    x, y = float(nd.get("x", MARGIN)), float(nd.get("y", MARGIN))
    attrs = []
    if nd.get("evidence_id"):
        attrs.append('data-evidence-id="%s"' % _esc(nd["evidence_id"]))
    if nd.get("source_ref"):
        attrs.append('data-source-ref="%s"' % _esc(nd["source_ref"]))
    fill = COLORS.get(nd.get("kind"), COLORS["entity"])
    return ('    <g class="node" id="%s" %s>'
            '<rect x="%.1f" y="%.1f" width="%d" height="%d" rx="8" '
            'fill="%s" stroke="%s" stroke-width="1.4"/></g>'
            % (_esc(nd["id"]), " ".join(attrs), x, y, NODE_W, NODE_H,
               fill, COLORS["node_stroke"]))


def _node_label_svg(nd):
    x, y = _node_center(nd)
    return ('    <text x="%.1f" y="%.1f" text-anchor="middle" '
            'dominant-baseline="middle" font-size="13" font-family="sans-serif" '
            'fill="%s">%s</text>' % (x, y + 2, COLORS["text"], _esc(nd["label"])))


def _legend_svg(legend_items, w, h):
    items = legend_items or [
        {"label": "激活/促进", "type": "activation"},
        {"label": "抑制/阻断", "type": "inhibition"},
        {"label": "结合/互作", "type": "binding"},
        {"label": "包含/组成", "type": "contains"},
    ]
    x0 = w - 200
    y0 = 24
    rows = []
    rows.append('    <rect x="%d" y="%d" width="176" height="%d" rx="6" '
                'fill="%s" stroke="#d5dbe1" stroke-width="1"/>'
                % (x0 - 12, y0 - 12, 26 * len(items) + 20, COLORS["legend_fill"]))
    rows.append('    <text x="%d" y="%d" font-size="12" font-weight="bold" '
                'fill="%s">图例</text>' % (x0, y0, COLORS["text"]))
    for i, it in enumerate(items):
        yy = y0 + 20 + i * 26
        color = COLORS.get(it.get("type"), COLORS["undefined"])
        marker_end = {"activation": "url(#arrow-act)", "inhibition": "url(#arrow-inh)",
                      "binding": "", "contains": "url(#diamond)"}.get(it.get("type"), "")
        rows.append('    <line x1="%d" y1="%.1f" x2="%d" y2="%.1f" stroke="%s" '
                    'stroke-width="1.8" marker-end="%s"/>'
                    % (x0, yy, x0 + 34, yy, color, marker_end))
        rows.append('    <text x="%d" y="%.1f" font-size="11" fill="%s">%s</text>'
                    % (x0 + 44, yy + 3, COLORS["text"], _esc(it.get("label", ""))))
    return "\n".join(rows)


def svg_inventory(path):
    try:
        root = ET.parse(path).getroot()
    except (ET.ParseError, OSError):
        return {"ok": False, "error": "SVG 无法解析"}
    w = root.get("width"); h = root.get("height")
    nodes = [e for e in root.iter() if e.get("class") == "node"]
    edges = [e for e in root.iter() if e.get("class") == "edge"]
    texts = [e for e in root.iter() if _strip_ns(e.tag) == "text"]
    layers = [e.get("id") for e in root.iter() if _strip_ns(e.tag) == "g"
              and (e.get("id") or "").startswith("layer-")]
    return {"ok": True, "width": w, "height": h, "nodes": len(nodes),
            "edges": len(edges), "texts": len(texts), "layers": layers}


# --------------------------------------------------------------------------- #
# 导出（外部渲染器经 subprocess，缺失降级）
# --------------------------------------------------------------------------- #
def export_svg(svg_path, out_dir, workdir):
    records = []
    inv = svg_inventory(svg_path)
    w = _parse_dim(inv.get("width"), DEFAULT_W)
    h = _parse_dim(inv.get("height"), DEFAULT_H)
    png = os.path.join(out_dir, "figure.png")
    pdf = os.path.join(out_dir, "figure.pdf")
    records.append(_try_png(svg_path, png, w, h))
    records.append(_try_pdf(svg_path, pdf, w, h))
    return records


def _parse_dim(v, default):
    try:
        return int(float(str(v).replace("px", "")))
    except (TypeError, ValueError):
        return default


def _try_png(svg, out, w, h):
    base = {"path": os.path.basename(out), "format": "png", "width_px": w,
            "height_px": h, "dpi": 300, "color_space": "RGB",
            "font_check": "rasterized"}
    tools = [
        (["rsvg-convert", "-w", str(w), "-h", str(h), "-f", "png", svg, "-o", out],
         "rsvg-convert"),
        (["inkscape", svg, "--export-type=png", "--export-filename=" + out,
          "--export-width=%d" % w, "--export-height=%d" % h], "inkscape"),
        (["magick", "-density", "300", svg, "-resize", "%dx%d" % (w, h), out], "magick"),
    ]
    for args, tool in tools:
        if shutil.which(args[0]) is None:
            continue
        try:
            proc = subprocess.run(args, stdout=subprocess.PIPE,
                                  stderr=subprocess.PIPE, timeout=180)
            if proc.returncode == 0 and os.path.exists(out) and os.path.getsize(out) > 0:
                base.update({"status": "ok", "tool": tool, "note": ""})
                return base
        except (OSError, subprocess.TimeoutExpired):
            pass
    base.update({"status": "failed", "tool": "none",
                 "note": "缺少 rsvg-convert/inkscape/magick，PNG 未导出（已保留 SVG 源文件）"})
    return base


def _try_pdf(svg, out, w, h):
    base = {"path": os.path.basename(out), "format": "pdf", "width_px": w,
            "height_px": h, "dpi": 300, "color_space": "RGB",
            "font_check": "vector"}
    tools = [
        (["rsvg-convert", "-f", "pdf", svg, "-o", out], "rsvg-convert"),
        (["inkscape", svg, "--export-type=pdf", "--export-filename=" + out], "inkscape"),
        (["magick", svg, out], "magick"),
    ]
    for args, tool in tools:
        if shutil.which(args[0]) is None:
            continue
        try:
            proc = subprocess.run(args, stdout=subprocess.PIPE,
                                  stderr=subprocess.PIPE, timeout=180)
            if proc.returncode == 0 and os.path.exists(out) and os.path.getsize(out) > 0:
                base.update({"status": "ok", "tool": tool, "note": ""})
                return base
        except (OSError, subprocess.TimeoutExpired):
            pass
    base.update({"status": "failed", "tool": "none",
                 "note": "缺少 rsvg-convert/inkscape/magick，PDF 未导出（已保留 SVG 源文件）"})
    return base


# --------------------------------------------------------------------------- #
# 校验
# --------------------------------------------------------------------------- #
def validate_result(result_path, output_dir):
    errors, warnings = [], []
    res = load_json(result_path)
    if res is None:
        return ["result.json 缺失或不可解析"], []
    if not isinstance(res, dict):
        return ["result.json 不是对象"], []
    if not res.get("case_id"):
        errors.append("缺少 case_id")
    if res.get("status") not in ("complete", "partial", "failed"):
        errors.append("status 取值非法: %r" % res.get("status"))
    for key in ("editable_source_files", "export_files", "provenance",
                "evidence_map", "sources", "uncertainty", "pending_human",
                "change_log"):
        if key not in res:
            errors.append("缺少字段: %s" % key)
    # 输出契约字段
    for f in res.get("runtime", {}).get("contract_fields", []):
        if f not in res:
            errors.append("output_contract 必需字段缺失: %s" % f)
    # 产物存在性
    for src in res.get("editable_source_files", []):
        p = src.get("path", "")
        full = os.path.join(output_dir, p)
        if not os.path.exists(full):
            errors.append("可编辑源文件缺失: %s" % p)
    for exp in res.get("export_files", []):
        if exp.get("status") == "ok":
            full = os.path.join(output_dir, exp.get("path", ""))
            if not os.path.exists(full):
                errors.append("导出文件缺失: %s" % exp.get("path"))
        elif exp.get("status") == "failed":
            warnings.append("导出失败已如实记录: %s (%s)" % (exp.get("path"),
                                                            exp.get("note", "")))
    # 证据完整性
    for i, ev in enumerate(res.get("evidence_map", [])):
        if not ev.get("locator") or not ev.get("quote"):
            errors.append("evidence_map[%d] 缺少 locator 或 quote" % i)
    # 溯源完整性
    for p in res.get("provenance", []):
        if not p.get("evidence_id") and p.get("confirmed"):
            warnings.append("provenance 元素缺 evidence_id: %s" % p.get("element"))
    return errors, warnings


# --------------------------------------------------------------------------- #
# 合并收尾
# --------------------------------------------------------------------------- #
def merge_result(result_path, evidence_path, spec_path, input_dir, workdir):
    res = load_json(result_path) or {}
    evidence = load_json(evidence_path) or []
    spec = load_json(spec_path) or {}
    case_path, task_path, _m, _w = discover_inputs(input_dir)
    summary = scan_cases_and_tasks(case_path, task_path)
    res["case_id"] = res.get("case_id") or summary.get("case_id") or "unknown"

    provenance = []
    for n in spec.get("graph", {}).get("nodes", []):
        provenance.append({
            "element": n["id"], "kind": "entity",
            "evidence_id": n.get("evidence_id"), "source_ref": n.get("source_ref"),
            "mapping": "node label=%s" % n.get("label"),
            "version": "v1", "confirmed": bool(n.get("evidence_id")),
        })
    for e in spec.get("graph", {}).get("edges", []):
        provenance.append({
            "element": e["id"], "kind": "relation",
            "evidence_id": e.get("evidence_id"), "source_ref": e.get("source_ref"),
            "mapping": "%s --%s--> %s" % (e["source"], e["type"], e["target"]),
            "version": "v1", "confirmed": bool(e.get("evidence_id")),
        })
    res["provenance"] = provenance
    res["evidence_map"] = evidence
    res["sources"] = build_sources(input_dir, spec, evidence)
    res["uncertainty"] = merge_uncertainty(res.get("uncertainty", []),
                                           spec.get("uncertainty", []))
    # 输出契约字段兜底
    for f in summary.get("contract_fields", []):
        res.setdefault(f, None)
    res["runtime"] = {
        "started_at": res.get("runtime", {}).get("started_at") or now_iso(),
        "case_keys": summary.get("case_keys", []),
        "contract_fields": summary.get("contract_fields", []),
    }
    # 主产物
    if os.path.exists(os.path.join(os.path.dirname(result_path), "figure.svg")):
        res["editable_source_files"] = res.get("editable_source_files") or [{
            "path": "figure.svg", "kind": "svg", "layers": True,
            "editable_text": True, "note": "分层可编辑；箭头/标签可直接改文本",
        }]
    res.setdefault("primary_outputs", [])
    if not any(p.get("path") == "figure.svg" for p in res["primary_outputs"]):
        res["primary_outputs"].insert(0, {"path": "figure.svg", "kind": "svg"})
    # 状态：有图元且导出无失败为 complete；导出失败降 partial；无图元为 failed
    if res["status"] != "failed":
        has_nodes = bool(spec.get("graph", {}).get("nodes"))
        export_failed = any(e.get("status") == "failed"
                            for e in res.get("export_files", []))
        if has_nodes and not export_failed:
            res["status"] = "complete"
        elif has_nodes:
            res["status"] = "partial"
            res["degradations"] = res.get("degradations", []) + [
                "PNG/PDF 导出未成功，已保留 SVG 源文件并如实记录"]
        elif res.get("errors"):
            res["status"] = "failed"
    res["change_log"] = (res.get("change_log") or []) + [{
        "time": now_iso(), "action": "merge",
        "detail": "合并 evidence_map/provenance/sources，回填 output_contract 字段",
    }]
    save_json(result_path, res)
    return res


def build_sources(input_dir, spec, evidence):
    refs = {}
    for ev in evidence:
        r = ev.get("source_ref") or "unknown"
        refs.setdefault(r, {"ref": r, "used_for": set(), "locator": ""})
        refs[r]["used_for"].add(ev.get("claim_kind", "relation"))
    if spec.get("source_file"):
        src = spec["source_file"]
        refs.setdefault(src, {"ref": src, "used_for": set(), "locator": ""})
        refs[src]["used_for"].add("diagram-structure")
    out = []
    for r in sorted(refs):
        u = refs[r]
        path = _locate_file(input_dir, r)
        out.append({"ref": r, "path": path or r,
                    "locator": u["locator"],
                    "used_for": sorted(u["used_for"])})
    return out


def _locate_file(input_dir, name):
    for root, _dirs, files in os.walk(input_dir):
        if name in files:
            return os.path.join(root, name)
    return None


def merge_uncertainty(base, extra):
    seen = {(u.get("item"), u.get("reason")) for u in base}
    out = list(base)
    for u in extra or []:
        if (u.get("item"), u.get("reason")) not in seen:
            out.append(u)
    return out
