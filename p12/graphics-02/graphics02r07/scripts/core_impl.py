#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""core_impl.py — 关系图箭头校正与版面重排的实现层（鲁棒性变体）。

设计目标（变体 #鲁棒性）
------------------------
1. 故障隔离：每个 IO / 解析 / 渲染 / 导出边界都返回结果而不是抛异常；顶层
   main.py 再兜底，保证「空输入、坏 JSON、缺参数、超大文件」都不崩溃。
2. 资源上限：文本 / JSON / SVG / 二进制分档限流，超大文件跳过并记录，绝不把
   整个大文件读进内存。
3. 原子写盘：先写 .tmp 再 os.replace，失败回退到直接写，绝不留下半截 JSON。
4. 诚实降级：错误分 errors[]（阻塞主产物）与 degradations[]（已恢复），缺
   工具 / 缺数据 / 矛盾信息都显式记录，不伪造 PNG/PDF、不编造数值。
5. 确定性：固定种子、排序键、计数器 ID、json.dumps(sort_keys=True)、SVG 不嵌
   时间戳，使同一输入两次运行的科学产物字节一致（鲁棒性之上的稳定性）。

仅依赖 Python 标准库；外部工具（pdftotext、rsvg-convert、inkscape、cairosvg、
magick）一律通过 subprocess 调用，缺失时降级。
"""

import json
import math
import os
import re
import shutil
import subprocess
import time
import xml.etree.ElementTree as ET
from collections import defaultdict, deque

# --------------------------------------------------------------------------- #
# 常量与资源上限
# --------------------------------------------------------------------------- #
MAX_TEXT_BYTES = 2 * 1024 * 1024      # 普通文本/JSON 读取上限
MAX_SVG_BYTES = 8 * 1024 * 1024       # SVG/GraphML 上限
MAX_BINARY_BYTES = 16 * 1024 * 1024   # PDF/位图 上限
MAX_MATERIALS = 200                   # 材料文件数量上限
MAX_NODES = 600                       # 图节点上限
MAX_EDGES = 3000                      # 图边上限
MAX_PDF_PAGES = 200                   # PDF 抽取页数上限
SUBPROC_TIMEOUT = 180                 # 外部工具超时（秒）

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
    "complex": "#eef3f8",
    "process": "#f6f1ea",
    "activation": "#1f7a63",
    "inhibition": "#c0392b",
    "binding": "#2f5d94",
    "contains": "#b0811a",
    "undefined": "#6b7280",
    "text": "#1a1a1a",
    "legend_fill": "#fbfcfd",
}

ARROW_TYPES = {"activation", "inhibition", "binding", "contains", "undefined"}
NODE_KINDS = {"entity", "complex", "process", "data"}

# 关系动词 -> 关系类型（启发式抽取，产物中显式标注 basis="text"）
RELATION_PATTERNS = {
    "activation": [
        r"激活", r"促进", r"诱导", r"上调", r"增强", r"磷酸化", r"驱动", r"刺激",
        r"activate", r"induc", r"promot", r"up-?regulat", r"enhanc",
        r"phosphorylat", r"driv", r"stimulat",
    ],
    "inhibition": [
        r"抑制", r"阻断", r"下调", r"削弱", r"拮抗", r"失活", r"遏制",
        r"inhibit", r"suppress", r"down-?regulat", r"block", r"antagoniz",
        r"repress", r"attenuat",
    ],
    "binding": [
        r"结合", r"互作", r"相互作用", r"关联", r"招募", r"形成复合体", r"组成复合物",
        r"bind", r"interact", r"associat", r"recruit", r"form.{0,12}complex",
    ],
    "contains": [
        r"包含", r"由.{0,8}组成", r"包括", r"隶属于", r"由.{0,8}构成",
        r"consist of", r"compris", r"includ", r"belong",
    ],
}


# --------------------------------------------------------------------------- #
# 时间（SKILL_FROZEN_TIME 可冻结，用于字节级复现）
# --------------------------------------------------------------------------- #
def now_iso():
    frozen = os.environ.get("SKILL_FROZEN_TIME")
    if frozen:
        return frozen
    return time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime())


# --------------------------------------------------------------------------- #
# 安全 IO
# --------------------------------------------------------------------------- #
def _safe_size(path):
    try:
        return os.path.getsize(path)
    except OSError:
        return -1


def classify_material(path):
    low = (path or "").lower()
    if low.endswith(".pdf"):
        return "pdf"
    if low.endswith((".png", ".jpg", ".jpeg", ".gif", ".webp", ".bmp")):
        return "raster"
    if low.endswith(".svg"):
        return "svg"
    if low.endswith((".dot", ".gv")):
        return "dot"
    if low.endswith((".mmd", ".mermaid")):
        return "mermaid"
    if low.endswith(".graphml"):
        return "graphml"
    if low.endswith(".json"):
        return "json"
    if low.endswith((".md", ".txt", ".csv", ".tsv", ".yaml", ".yml")):
        return "text"
    return "unknown"


def _size_limit_for(path):
    if classify_material(path) in ("pdf", "raster"):
        return MAX_BINARY_BYTES
    if classify_material(path) in ("svg", "graphml"):
        return MAX_SVG_BYTES
    return MAX_TEXT_BYTES


def read_text(path, limit=MAX_TEXT_BYTES):
    """按 utf-8-sig 读文本并容错 BOM/坏编码/超限。返回 dict，绝不抛异常。"""
    size = _safe_size(path)
    if size < 0:
        return {"text": "", "truncated": False, "error": "无法读取文件大小", "bytes": 0}
    truncated = size > limit
    try:
        with open(path, "r", encoding="utf-8-sig", errors="replace") as f:
            data = f.read(limit)
    except OSError as e:
        return {"text": "", "truncated": truncated, "error": str(e), "bytes": size}
    return {"text": data, "truncated": truncated, "error": None, "bytes": size}


def load_json(path, limit=MAX_TEXT_BYTES):
    """解析 JSON；缺失/超限/坏 JSON 一律返回 None，不抛异常。"""
    if not path or not os.path.isfile(path):
        return None
    info = read_text(path, limit=limit)
    if info["error"] is not None or info["truncated"]:
        return None
    try:
        return json.loads(info["text"])
    except (ValueError, TypeError):
        return None


def save_json(path, obj):
    """原子写盘：.tmp + os.replace，失败回退直接写。返回 None=成功，否则错误串。"""
    if not path:
        return "save_json: 空路径"
    directory = os.path.dirname(os.path.abspath(path))
    try:
        if directory:
            os.makedirs(directory, exist_ok=True)
    except OSError as e:
        return "创建目录失败: %s" % e
    payload = json.dumps(obj, ensure_ascii=False, indent=2, sort_keys=True) + "\n"
    tmp = path + ".tmp"
    try:
        with open(tmp, "w", encoding="utf-8") as f:
            f.write(payload)
        os.replace(tmp, path)
        return None
    except (OSError, TypeError, ValueError) as e1:
        try:
            with open(path, "w", encoding="utf-8") as f:
                f.write(payload)
            return "原子写失败，已回退直接写: %s" % e1
        except (OSError, TypeError, ValueError) as e2:
            return "写盘失败: %s; %s" % (e1, e2)


def attempt(fn, *args, **kwargs):
    """故障隔离包装：返回 (ok, value)。任何异常都被吸收并转成错误串。"""
    try:
        return True, fn(*args, **kwargs)
    except Exception as e:  # noqa: BLE001 —— 边界必须吸收一切异常
        return False, "%s: %s" % (type(e).__name__, e)


def _as_list(value):
    """把 None/list/dict/标量防御性规整为 list。"""
    if value is None:
        return []
    if isinstance(value, list):
        return value
    if isinstance(value, dict):
        return [value]
    return []


def _as_dict(value):
    return value if isinstance(value, dict) else {}


# --------------------------------------------------------------------------- #
# 输入发现与案例扫描
# --------------------------------------------------------------------------- #
def discover_inputs(input_dir):
    """扫描 /input，返回 rich dict（含 skipped）。不假设固定文件名/键名。"""
    warnings = []
    skipped = []
    all_files = []

    def _onerror(err):
        warnings.append("目录遍历错误: %s" % err)

    try:
        for root, dirs, files in os.walk(input_dir, onerror=_onerror):
            dirs.sort()
            for fn in sorted(files):
                all_files.append(os.path.join(root, fn))
    except OSError as e:
        warnings.append("输入目录不可遍历: %s" % e)

    case_path = os.path.join(input_dir, "case.json")
    if not os.path.isfile(case_path):
        alt = _find_case_json(all_files)
        if alt:
            case_path = alt
        else:
            warnings.append("未找到 case.json")
    task_path = os.path.join(input_dir, "task.md")
    if not os.path.isfile(task_path):
        alt = _find_by_name(all_files, "task.md")
        if alt:
            task_path = alt
        else:
            warnings.append("未找到 task.md")

    excluded = {os.path.abspath(case_path), os.path.abspath(task_path)}
    materials = []
    count = 0
    for full in all_files:
        if os.path.abspath(full) in excluded:
            continue
        if count >= MAX_MATERIALS:
            skipped.append({"path": full, "reason": "材料数量超过上限 %d" % MAX_MATERIALS})
            continue
        size = _safe_size(full)
        if size < 0:
            skipped.append({"path": full, "reason": "无法读取文件大小"})
            continue
        if size == 0:
            warnings.append("空文件跳过: %s" % full)
            continue
        limit = _size_limit_for(full)
        if size > limit:
            skipped.append({"path": full,
                            "reason": "超过 %d 字节上限" % limit})
            warnings.append("超大文件跳过: %s (%d bytes)" % (full, size))
            continue
        materials.append({"path": full, "rel": os.path.relpath(full, input_dir),
                          "bytes": size, "kind": classify_material(full)})
        count += 1
    return {"case_path": case_path, "task_path": task_path,
            "materials": materials, "skipped": skipped, "warnings": warnings}


def _find_case_json(all_files):
    for p in all_files:
        if not p.lower().endswith(".json"):
            continue
        obj = load_json(p)
        if isinstance(obj, dict) and ("case_id" in obj or "id" in obj
                                      or "output_contract" in obj
                                      or "outputContract" in obj):
            return p
    return None


def _find_by_name(all_files, name):
    for p in all_files:
        if os.path.basename(p) == name:
            return p
    return None


def mandatory_fields(contract):
    """从 output_contract 抽取必须回填的字段名（兼容 properties/required/fields）。"""
    if not isinstance(contract, dict):
        return []
    props = contract.get("properties")
    if isinstance(props, dict):
        req = contract.get("required")
        if isinstance(req, list):
            return [str(x) for x in req]
        return sorted(props.keys())
    req = contract.get("required")
    if isinstance(req, list):
        return [str(x) for x in req]
    fields = contract.get("fields")
    if isinstance(fields, list):
        out = []
        for f in fields:
            if isinstance(f, dict):
                out.append(str(f.get("name") or f.get("field") or ""))
            else:
                out.append(str(f))
        return [x for x in out if x]
    return [k for k in contract.keys()
            if k not in ("version", "$schema", "title", "description", "type")]


def scan_cases_and_tasks(case_path, task_path):
    """读 case.json / task.md，坏 JSON 或缺失时降级为 unknown，不崩溃。"""
    case = {}
    case_error = None
    if case_path and os.path.isfile(case_path):
        size = _safe_size(case_path)
        if size > MAX_TEXT_BYTES:
            case_error = "case.json 超过大小上限，跳过解析"
        else:
            info = read_text(case_path)
            if info["error"] is not None:
                case_error = "case.json 读取失败: %s" % info["error"]
            else:
                try:
                    raw = json.loads(info["text"])
                except (ValueError, TypeError) as e:
                    raw = None
                    case_error = "case.json 解析失败: %s" % e
                if isinstance(raw, dict):
                    case = raw
                else:
                    case = {}
                    if case_error is None:
                        case_error = "case.json 顶层不是对象"
    case_id = str(case.get("case_id") or case.get("id") or "").strip() or "unknown"
    contract = (case.get("output_contract") or case.get("outputContract")
                or case.get("contract") or {})
    if not isinstance(contract, dict):
        contract = {}
    task_text = ""
    if task_path and os.path.isfile(task_path):
        task_text = read_text(task_path).get("text", "")
    return {
        "case_id": case_id,
        "task_text": task_text,
        "case": case,
        "case_error": case_error,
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
    if summary.get("case_error"):
        res["errors"].append("case.json 不可解析: %s" % summary["case_error"])
        res["uncertainty"].append({
            "item": "case.json", "reason": summary["case_error"],
            "impact": "case_id 与 output_contract 可能缺失",
            "mitigation": "修复 case.json 后重跑",
        })
    return res


def append_error(res, text):
    res.setdefault("errors", []).append(text)
    return res


def append_degradation(res, text):
    res.setdefault("degradations", []).append(text)
    return res


# --------------------------------------------------------------------------- #
# 关系图解析（DOT / Mermaid / GraphML / JSON / SVG 自动识别）
# --------------------------------------------------------------------------- #
def _strip_ns(tag):
    if "}" in tag:
        return tag.split("}", 1)[1]
    return tag


def detect_format(path, text):
    low = (path or "").lower()
    head = (text or "").strip()[:200].lower()
    if low.endswith(".svg") or "<svg" in head or head.startswith("<?xml"):
        return "svg"
    if low.endswith(".graphml") or "<graphml" in head:
        return "graphml"
    if low.endswith((".dot", ".gv")) or head.startswith(("digraph", "graph")):
        return "dot"
    if low.endswith((".mmd", ".mermaid")) or head.startswith(("graph ", "flowchart", "%%{")):
        return "mermaid"
    if low.endswith(".json"):
        return "json"
    return "unknown"


def parse_graph(path, text=None):
    """把来源图解析为规范化图模型。绝不抛异常；返回 (graph, warnings)。"""
    warnings = []
    if text is None:
        info = read_text(path)
        text = info["text"] if info["error"] is None else ""
    fmt = detect_format(path, text)
    graph = {"nodes": [], "edges": []}
    if not text.strip():
        warnings.append("来源图文本为空: %s" % (path or "stdin"))
        return graph, warnings
    parser = {
        "json": _parse_json_graph,
        "dot": _parse_dot,
        "mermaid": _parse_mermaid,
        "graphml": _parse_graphml,
        "svg": _parse_svg,
    }.get(fmt)
    if parser is None:
        warnings.append("无法识别的图格式: %s" % (path or "stdin"))
        return graph, warnings
    ok, err = attempt(parser, text, graph)
    if not ok:
        warnings.append("图解析失败(%s): %s" % (fmt, err))
        return {"nodes": [], "edges": []}, warnings
    return _normalize_graph(graph), warnings


def _normalize_graph(graph):
    nodes = _as_list(graph.get("nodes"))[:MAX_NODES]
    edges = _as_list(graph.get("edges"))[:MAX_EDGES]
    out_nodes, out_edges = [], []
    seen = set()
    idx = 0
    for n in nodes:
        n = _as_dict(n)
        nid = n.get("id") or ("n%d" % (idx + 1))
        nid = str(nid).strip() or ("n%d" % (idx + 1))
        idx += 1
        if nid in seen:
            continue
        seen.add(nid)
        label = str(n.get("label") or n.get("name") or nid).strip()
        kind = n.get("kind") or "entity"
        if kind not in NODE_KINDS:
            kind = "entity"
        out_nodes.append({
            "id": nid, "label": label, "kind": kind,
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
        if not r:
            return None
        if r in seen:
            return r
        return label2id.get(r.lower())

    idx = 0
    for e in edges:
        e = _as_dict(e)
        s, t = resolve(e.get("source") or e.get("from")), \
            resolve(e.get("target") or e.get("to"))
        if s is None or t is None or s == t:
            continue
        etype = e.get("type") or e.get("relation") or e.get("arrow") or "undefined"
        if etype not in ARROW_TYPES:
            etype = "undefined"
        idx += 1
        out_edges.append({
            "id": "e%03d" % idx, "source": s, "target": t,
            "type": etype, "label": str(e.get("label") or "").strip(),
            "direction": e.get("direction") or "forward",
        })
    out_edges.sort(key=lambda x: (x["source"], x["target"], x["type"], x["label"]))
    for i, e in enumerate(out_edges):
        e["id"] = "e%03d" % (i + 1)
    return {"nodes": out_nodes, "edges": out_edges}


def _parse_json_graph(text, graph):
    obj = json.loads(text)
    if not isinstance(obj, dict):
        return
    graph["nodes"] = _as_list(obj.get("nodes") or obj.get("entities")
                               or obj.get("vertices"))
    raw_edges = _as_list(obj.get("edges") or obj.get("relations")
                         or obj.get("links"))
    out = []
    for e in raw_edges:
        e = _as_dict(e)
        out.append({
            "source": e.get("source") or e.get("from") or e.get("src"),
            "target": e.get("target") or e.get("to") or e.get("dst"),
            "type": e.get("type") or e.get("relation") or e.get("arrow"),
            "label": e.get("label") or e.get("name"),
            "direction": e.get("direction"),
        })
    graph["edges"] = out


def _parse_dot(text, graph):
    for m in re.finditer(r'([A-Za-z_][\w.]*)\s*\[([^\]]*)\]', text):
        nid, attrs = m.group(1), m.group(2)
        label = re.search(r'label\s*=\s*"([^"]*)"', attrs)
        graph["nodes"].append({"id": nid, "label": label.group(1) if label else nid})
    node_ids = {n["id"] for n in graph["nodes"]}
    edge_re = re.compile(
        r'([A-Za-z_][\w.]*)\s*(-[->]+|->)\s*([A-Za-z_][\w.]*)\s*(?:\[([^\]]*)\])?')
    for m in edge_re.finditer(text):
        s, op, t, attrs = m.group(1), m.group(2), m.group(3), m.group(4) or ""
        label = re.search(r'label\s*=\s*"([^"]*)"', attrs)
        etype = "undefined"
        if "arrowhead=none" in attrs or "dir=none" in attrs:
            etype = "binding"
        if "tee" in attrs or "odot" in attrs or "arrowhead=tee" in attrs:
            etype = "inhibition"
        if "diamond" in attrs or "arrowhead=diamond" in attrs:
            etype = "contains"
        graph["edges"].append({
            "source": s, "target": t, "type": etype,
            "label": label.group(1) if label else "",
            "direction": "forward",
        })
    for n in node_ids:
        if not any(x.get("id") == n for x in graph["nodes"]):
            graph["nodes"].append({"id": n, "label": n})


def _parse_mermaid(text, graph):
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
    node_ids = {n["id"] for n in graph["nodes"]}
    kw = {"graph", "flowchart", "subgraph", "end", "LR", "TD", "RL", "BT",
          "TB", "classDef", "class", "linkStyle", "style", "direction"}
    for m in re.finditer(r'\b([A-Za-z_][\w]*)\b', text):
        tok = m.group(1)
        if tok not in node_ids and tok not in kw:
            graph["nodes"].append({"id": tok, "label": tok})
            node_ids.add(tok)


def _parse_graphml(text, graph):
    root = ET.fromstring(text)
    for el in root.iter():
        tag = _strip_ns(el.tag)
        if tag == "node":
            nid = el.get("id")
            label = None
            for d in el.iter():
                if _strip_ns(d.tag) == "data":
                    key = (d.get("key") or "").lower()
                    if key == "label" or "label" in key:
                        label = (d.text or "").strip()
            graph["nodes"].append({"id": nid, "label": label or nid})
        elif tag == "edge":
            graph["edges"].append({
                "source": el.get("source"), "target": el.get("target"),
                "type": "undefined", "label": "",
            })


def _parse_svg(text, graph):
    """尽力解析 SVG：优先结构化 data-* 属性，回退到文本/连线启发式。"""
    try:
        root = ET.fromstring(text)
    except ET.ParseError:
        return
    structured = False
    for el in root.iter():
        tag = _strip_ns(el.tag)
        src = el.get("data-source") or el.get("data-from")
        dst = el.get("data-target") or el.get("data-to")
        if src is not None or dst is not None:
            structured = True
            break
    if structured:
        for el in root.iter():
            tag = _strip_ns(el.tag)
            src = el.get("data-source") or el.get("data-from")
            dst = el.get("data-target") or el.get("data-to")
            if src is None and dst is None:
                continue
            kind = el.get("data-kind") or el.get("data-type") or "undefined"
            label = el.get("data-label") or (el.get("id") or "")
            graph["edges"].append({
                "source": src, "target": dst, "type": kind, "label": label,
            })
        # 结构化节点：data-node-id + data-label
        for el in root.iter():
            nid = el.get("data-node-id")
            if nid:
                graph["nodes"].append({
                    "id": nid, "label": el.get("data-label") or nid,
                })
        return

    texts = {}
    for t in root.iter():
        if _strip_ns(t.tag) != "text":
            continue
        label = "".join(t.itertext()).strip()
        if label:
            texts[t] = label
    seen_ids = set()
    for el in root.iter():
        tag = _strip_ns(el.tag)
        if tag not in ("g", "rect", "ellipse", "circle", "path", "polygon"):
            continue
        label = None
        for child in list(el):
            if child in texts:
                label = texts[child]
        if label:
            nid = el.get("id") or ("n%d" % (len(graph["nodes"]) + 1))
            if nid in seen_ids:
                continue
            seen_ids.add(nid)
            graph["nodes"].append({"id": nid, "label": label})
    for el in root.iter():
        tag = _strip_ns(el.tag)
        if tag not in ("line", "path", "polyline"):
            continue
        marker = (el.get("marker-end") or el.get("marker-start") or "")
        if not marker:
            continue
        etype = "undefined"
        if any(k in marker for k in ("tee", "bar", "inhibit", "block")):
            etype = "inhibition"
        elif any(k in marker for k in ("arrow", "tri")):
            etype = "activation"
        graph["edges"].append({
            "source": "", "target": "", "type": etype, "label": "",
        })


# --------------------------------------------------------------------------- #
# 材料文本与关系证据抽取
# --------------------------------------------------------------------------- #
def extract_pdf_text(path, workdir):
    """调用 pdftotext 抽取 PDF 文本；缺失/超时/空文本都降级，返回 (pages, note)。"""
    pages = {}
    note = ""
    if shutil.which("pdftotext") is None:
        return pages, "缺少 pdftotext，无法抽取 PDF 文本"
    try:
        proc = subprocess.run(
            ["pdftotext", "-layout", path, "-"],
            stdout=subprocess.PIPE, stderr=subprocess.PIPE,
            timeout=SUBPROC_TIMEOUT, check=False)
    except (OSError, subprocess.TimeoutExpired) as e:
        return pages, "pdftotext 调用失败: %s" % e
    out = proc.stdout.decode("utf-8", "replace")
    if not out.strip():
        return pages, "pdftotext 返回空文本，可能无文本层"
    parts = re.split(r"\f", out)
    for i, p in enumerate(parts, 1):
        if i > MAX_PDF_PAGES:
            note = "PDF 超过 %d 页，仅抽取前 %d 页" % (MAX_PDF_PAGES, MAX_PDF_PAGES)
            break
        if p.strip():
            pages[i] = p.strip()
    return pages, note or "pdftotext 文本层抽取成功"


def _split_sentences(text):
    return [s.strip() for s in re.split(r'(?<=[。！？.!?])\s*|\n+', text) if s.strip()]


def extract_relations_from_text(text, source_ref, locator_base=None):
    """从文本启发式抽取 (实体A, 关系, 实体B)。返回带逐字 quote 的断言列表。"""
    if not text:
        return []
    assertions = []
    seen = set()
    for para_no, para in enumerate(re.split(r"\n\s*\n", text), 1):
        for s in _split_sentences(para):
            if len(s) < 4:
                continue
            for rtype, pats in RELATION_PATTERNS.items():
                for pat in pats:
                    for m in re.finditer(pat, s, re.IGNORECASE):
                        left = s[:m.start()].strip()
                        right = s[m.end():].strip()
                        a = _tail_entity(left)
                        b = _head_entity(right)
                        if not a or not b or a.lower() == b.lower():
                            continue
                        key = (rtype, a.lower(), b.lower(), s)
                        if key in seen:
                            continue
                        seen.add(key)
                        loc = {"anchor": "para %d" % para_no}
                        if locator_base:
                            loc.update(locator_base)
                        assertions.append({
                            "entity_a": a, "entity_b": b, "relation_type": rtype,
                            "quote": s, "locator": loc,
                            "source_ref": source_ref, "basis": "text",
                        })
    return assertions


def _tail_entity(s):
    m = re.search(
        r'([A-Za-z0-9][\w\-/＋+]{0,23}|[\u4e00-\u9fffA-Za-z0-9][\w\u4e00-\u9fff\-/＋+]{0,11})$',
        s)
    if m:
        return m.group(1).strip("，。；：,;:()（） ")
    return ""


def _head_entity(s):
    m = re.match(
        r'\s*([A-Za-z0-9][\w\-/＋+]{0,23}|[\u4e00-\u9fffA-Za-z0-9][\w\u4e00-\u9fff\-/＋+]{0,11})',
        s)
    if m:
        return m.group(1).strip("，。；：,;:()（） ")
    return ""


# --------------------------------------------------------------------------- #
# 证据映射与箭头校正
# --------------------------------------------------------------------------- #
def stable_id(prefix, idx):
    return "%s%03d" % (prefix, idx)


def build_evidence(assertions, nodes):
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
    edges = graph["edges"]
    index = {}
    for e in edges:
        index.setdefault((e["source"], e["target"]), []).append(e)
        index.setdefault((e["target"], e["source"]), []).append(e)

    def _ev_for_quote(q):
        for ev in evidence:
            if ev.get("claim_kind") == "relation" and ev.get("quote") == q:
                return ev["id"]
        return None

    for a in assertions:
        aid = label2id.get(a["entity_a"].lower())
        bid = label2id.get(a["entity_b"].lower())
        if aid is None or bid is None:
            changes.append({"kind": "unmapped", "assertion": a,
                            "note": "断言实体未出现在图中，无法定位边"})
            continue
        cand = index.get((aid, bid)) or index.get((bid, aid)) or []
        ev_id = _ev_for_quote(a["quote"])
        if not cand:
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
        reversed_dir = (e["source"] == bid and e["target"] == aid)
        wrong_type = e["type"] != a["relation_type"]
        if reversed_dir or wrong_type or e["type"] == "undefined":
            e["original"] = {"source": e["source"], "target": e["target"],
                             "type": e["type"], "direction": e.get("direction")}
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
    edges.sort(key=lambda x: (x["source"], x["target"], x["type"], x.get("label", "")))
    for i, e in enumerate(edges):
        if not e.get("id"):
            e["id"] = "e%03d" % (i + 1)
    return changes


# --------------------------------------------------------------------------- #
# 确定性版面（分层，环安全回退）
# --------------------------------------------------------------------------- #
def layout_graph(graph, mode="layered", canvas_w=DEFAULT_W, canvas_h=DEFAULT_H):
    nodes = graph["nodes"]
    edges = graph["edges"]
    n = len(nodes)
    if n == 0:
        return nodes
    if mode == "preserve":
        _layout_preserve(nodes, canvas_w, canvas_h)
    elif mode == "grid":
        cols = max(1, math.ceil(math.sqrt(n)))
        for i, nd in enumerate(nodes):
            nd["x"] = MARGIN + (i % cols) * LAYER_DX
            nd["y"] = MARGIN + (i // cols) * LAYER_DY
    else:
        _layout_layered(nodes, edges)
    for i, nd in enumerate(nodes):
        if nd.get("x") is None or nd.get("y") is None:
            cols = max(1, math.ceil(math.sqrt(n)))
            nd["x"] = MARGIN + (i % cols) * LAYER_DX
            nd["y"] = MARGIN + (i // cols) * LAYER_DY
    return nodes


def _layout_preserve(nodes, canvas_w, canvas_h):
    placed = []
    for nd in sorted(nodes, key=lambda x: (x.get("y") or 0, x.get("x") or 0, x["label"])):
        x = float(nd.get("x") or MARGIN)
        y = float(nd.get("y") or MARGIN)
        guard = 0
        while any(_overlap(x, y, px, py) for px, py in placed) and guard < 10000:
            x += NODE_W + 16
            if x > canvas_w - NODE_W:
                x = MARGIN
                y += NODE_H + 24
            guard += 1
        nd["x"], nd["y"] = x, y
        placed.append((x, y))


def _overlap(x1, y1, x2, y2):
    return abs(x1 - x2) < NODE_W and abs(y1 - y2) < NODE_H


def _layout_layered(nodes, edges):
    ids = [n["id"] for n in nodes]
    id_index = {n["id"]: i for i, n in enumerate(nodes)}
    indeg = {i: 0 for i in ids}
    adj = defaultdict(list)
    for e in edges:
        s, t = e.get("source"), e.get("target")
        if s in indeg and t in indeg and s != t:
            adj[s].append(t)
            indeg[t] += 1
    layer = {}
    q = deque([i for i in ids if indeg.get(i, 0) == 0])
    for i in q:
        layer[i] = 0
    while q:
        u = q.popleft()
        for v in adj.get(u, []):
            layer[v] = max(layer.get(v, 0), layer.get(u, 0) + 1)
            indeg[v] -= 1
            if indeg[v] == 0:
                q.append(v)
    remaining = [i for i in ids if i not in layer]
    if remaining:
        next_layer = (max(layer.values()) + 1) if layer else 0
        for i in sorted(remaining):
            layer[i] = next_layer
    buckets = defaultdict(list)
    for i in ids:
        buckets[layer.get(i, 0)].append(i)
    for lv in sorted(buckets):
        for rank, nid in enumerate(sorted(buckets[lv],
                                          key=lambda i: nodes[id_index[i]]["label"])):
            nd = nodes[id_index[nid]]
            nd["x"] = MARGIN + lv * LAYER_DX
            nd["y"] = MARGIN + rank * LAYER_DY


# --------------------------------------------------------------------------- #
# SVG 渲染（分层、可编辑、带 data-evidence 溯源）
# --------------------------------------------------------------------------- #
def _esc(s):
    return (str(s).replace("&", "&amp;").replace("<", "&lt;")
            .replace(">", "&gt;").replace('"', "&quot;"))


def _marker(mid, color, d):
    return ('<marker id="%s" viewBox="0 0 10 10" refX="9" refY="5" '
            'markerWidth="8" markerHeight="8" orient="auto-start-reverse">'
            '<path d="%s" fill="%s"/></marker>' % (mid, d, color))


def _marker_tee(mid, color):
    return ('<marker id="%s" viewBox="0 0 10 10" refX="8" refY="5" '
            'markerWidth="8" markerHeight="8" orient="auto">'
            '<line x1="0" y1="0" x2="0" y2="10" stroke="%s" stroke-width="2"/>'
            '</marker>' % (mid, color))


def _node_center(nd):
    x = float(nd.get("x", MARGIN)) + NODE_W / 2
    y = float(nd.get("y", MARGIN)) + NODE_H / 2
    return x, y


def render_svg(spec, out_path):
    """渲染 SVG。即使图为空也写一份合法（可打开）的 SVG，标注数据不足。"""
    graph = spec.get("graph", {}) if isinstance(spec, dict) else {}
    nodes = _as_list(graph.get("nodes"))
    edges = _as_list(graph.get("edges"))
    layout = spec.get("layout", {}) if isinstance(spec.get("layout"), dict) else {}
    try:
        w = int(layout.get("width") or DEFAULT_W)
        h = int(layout.get("height") or DEFAULT_H)
    except (TypeError, ValueError):
        w, h = DEFAULT_W, DEFAULT_H
    title = _esc(spec.get("title") or spec.get("case_id") or "figure")
    parts = []
    parts.append('<?xml version="1.0" encoding="UTF-8"?>')
    parts.append('<svg xmlns="http://www.w3.org/2000/svg" width="%d" height="%d" '
                 'viewBox="0 0 %d %d">' % (w, h, w, h))
    parts.append('  <title>%s</title>' % title)
    parts.append('  <desc>分层可编辑关系图；图元经 data-evidence-id 指向证据。</desc>')
    parts.append('  <defs>')
    parts.append(_marker("arrow-act", COLORS["activation"], "M 0 0 L 10 5 L 0 10 z"))
    parts.append(_marker("arrow-inh", COLORS["inhibition"], "M 0 0 L 10 5 L 0 10 z"))
    parts.append(_marker_tee("tee-inh", COLORS["inhibition"]))
    parts.append(_marker("diamond", COLORS["contains"], "M 5 0 L 10 5 L 5 10 L 0 5 z"))
    parts.append('  </defs>')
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
    meta = {"case_id": spec.get("case_id", ""),
            "source_file": spec.get("source_file", ""),
            "source_format": spec.get("format", ""),
            "nodes": len(nodes), "edges": len(edges),
            "insufficient": len(nodes) == 0}
    parts.append('    <metadata>%s</metadata>' % _esc(
        json.dumps(meta, ensure_ascii=False, sort_keys=True)))
    parts.append('  </g>')
    if not nodes:
        parts.append('  <text x="%d" y="%d" font-size="16" fill="%s" '
                     'text-anchor="middle">材料不足：未解析出实体与关系，已如实标注</text>'
                     % (w // 2, h // 2, COLORS["undefined"]))
    parts.append('</svg>')
    ok, err = attempt(_write_text, out_path, "\n".join(parts) + "\n")
    if not ok:
        return {"ok": False, "error": err, "path": out_path}
    return {"ok": True, "path": out_path}


def _write_text(path, content):
    directory = os.path.dirname(os.path.abspath(path))
    if directory:
        os.makedirs(directory, exist_ok=True)
    with open(path, "w", encoding="utf-8") as f:
        f.write(content)
    return path


def _edge_svg(e, nodes):
    lookup = {n["id"]: n for n in nodes}
    s, t = lookup.get(e.get("source")), lookup.get(e.get("target"))
    if s is None or t is None:
        return ""
    x1, y1 = _node_center(s)
    x2, y2 = _node_center(t)
    dx, dy = x2 - x1, y2 - y1
    length = math.hypot(dx, dy) or 1.0
    ux, uy = dx / length, dy / length
    r = NODE_H / 2 + 6
    sx, sy = x1 + ux * r, y1 + uy * r
    tx, ty = x2 - ux * r, y2 - uy * r
    etype = e.get("type", "undefined")
    color = COLORS.get(etype, COLORS["undefined"])
    marker_end = {"activation": "url(#arrow-act)", "inhibition": "url(#arrow-inh)",
                  "binding": "", "contains": "", "undefined": ""}.get(etype, "")
    marker_start = ""
    if e.get("direction") in ("bidirectional", "both"):
        marker_start = {"activation": "url(#arrow-act)",
                        "inhibition": "url(#arrow-inh)", "binding": "",
                        "contains": "url(#diamond)"}.get(etype, "")
    if etype == "contains":
        marker_start = "url(#diamond)"
    attrs = []
    if e.get("evidence_id"):
        attrs.append('data-evidence-id="%s"' % _esc(e["evidence_id"]))
    if e.get("source_ref"):
        attrs.append('data-source-ref="%s"' % _esc(e["source_ref"]))
    if e.get("corrected"):
        attrs.append('data-corrected="true"')
    if e.get("source_format"):
        attrs.append('data-source-format="%s"' % _esc(e["source_format"]))
    label = e.get("label") or ""
    mid_x, mid_y = (sx + tx) / 2, (sy + ty) / 2
    dash = ' stroke-dasharray="6 5"' if etype == "undefined" else ""
    line = ('    <g class="edge" id="%s" %s>'
            '<line x1="%.1f" y1="%.1f" x2="%.1f" y2="%.1f" stroke="%s" '
            'stroke-width="1.8"%s marker-end="%s" marker-start="%s"/>'
            % (_esc(e.get("id", "")), " ".join(attrs), sx, sy, tx, ty, color, dash,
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
            % (_esc(nd.get("id", "")), " ".join(attrs), x, y, NODE_W, NODE_H,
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
    items = [i for i in _as_list(items) if isinstance(i, dict)]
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
        itype = it.get("type", "undefined")
        color = COLORS.get(itype, COLORS["undefined"])
        marker_end = {"activation": "url(#arrow-act)", "inhibition": "url(#arrow-inh)",
                      "binding": "", "contains": "url(#diamond)"}.get(itype, "")
        rows.append('    <line x1="%d" y1="%.1f" x2="%d" y2="%.1f" stroke="%s" '
                    'stroke-width="1.8" marker-end="%s"/>'
                    % (x0, yy, x0 + 34, yy, color, marker_end))
        rows.append('    <text x="%d" y="%.1f" font-size="11" fill="%s">%s</text>'
                    % (x0 + 44, yy + 3, COLORS["text"], _esc(it.get("label", ""))))
    return "\n".join(rows)


def svg_inventory(path):
    if not os.path.isfile(path):
        return {"ok": False, "error": "SVG 不存在"}
    try:
        root = ET.parse(path).getroot()
    except (ET.ParseError, OSError) as e:
        return {"ok": False, "error": "SVG 无法解析: %s" % e}
    w = root.get("width")
    h = root.get("height")
    nodes = [e for e in root.iter() if e.get("class") == "node"]
    edges = [e for e in root.iter() if e.get("class") == "edge"]
    texts = [e for e in root.iter() if _strip_ns(e.tag) == "text"]
    layers = [e.get("id") for e in root.iter() if _strip_ns(e.tag) == "g"
              and (e.get("id") or "").startswith("layer-")]
    return {"ok": True, "width": w, "height": h, "nodes": len(nodes),
            "edges": len(edges), "texts": len(texts), "layers": layers}


# --------------------------------------------------------------------------- #
# 导出（渲染器链，缺失/失败逐级降级）
# --------------------------------------------------------------------------- #
def _parse_dim(v, default):
    try:
        return int(float(str(v).replace("px", "")))
    except (TypeError, ValueError):
        return default


def export_svg(svg_path, out_dir, workdir):
    inv = svg_inventory(svg_path)
    w = _parse_dim(inv.get("width"), DEFAULT_W)
    h = _parse_dim(inv.get("height"), DEFAULT_H)
    records = []
    records.append(_try_png(svg_path, os.path.join(out_dir, "figure.png"), w, h))
    records.append(_try_pdf(svg_path, os.path.join(out_dir, "figure.pdf"), w, h))
    return records


def _run_tool(args, tool, out):
    if shutil.which(args[0]) is None:
        return False, None, "缺少工具 %s" % tool
    try:
        proc = subprocess.run(args, stdout=subprocess.PIPE, stderr=subprocess.PIPE,
                              timeout=SUBPROC_TIMEOUT)
    except (OSError, subprocess.TimeoutExpired) as e:
        return False, None, "%s 调用失败: %s" % (tool, e)
    if proc.returncode != 0:
        return False, None, "%s 退出码 %d: %s" % (tool, proc.returncode,
                                                  proc.stderr.decode("utf-8", "replace")[:200])
    if not os.path.exists(out) or _safe_size(out) <= 0:
        return False, None, "%s 未产出非空文件" % tool
    return True, tool, ""


def _try_png(svg, out, w, h):
    base = {"path": os.path.basename(out), "format": "png", "width_px": w,
            "height_px": h, "dpi": 300, "color_space": "RGB",
            "font_check": "rasterized"}
    chain = [
        (["rsvg-convert", "-w", str(w), "-h", str(h), "-f", "png", svg, "-o", out],
         "rsvg-convert"),
        (["inkscape", svg, "--export-type=png", "--export-filename=" + out,
          "--export-width=%d" % w, "--export-height=%d" % h], "inkscape"),
        (["cairosvg", svg, "-o", out, "-W", str(w), "-H", str(h)], "cairosvg"),
        (["magick", "-density", "300", svg, "-resize", "%dx%d" % (w, h), out],
         "magick"),
    ]
    for args, tool in chain:
        ok, used, note = _run_tool(args, tool, out)
        if ok:
            base.update({"status": "ok", "tool": used, "note": ""})
            return base
    base.update({"status": "failed", "tool": "none",
                 "note": "缺少 rsvg-convert/inkscape/cairosvg/magick，PNG 未导出（已保留 SVG 源文件）"})
    return base


def _try_pdf(svg, out, w, h):
    base = {"path": os.path.basename(out), "format": "pdf", "width_px": w,
            "height_px": h, "dpi": 300, "color_space": "RGB",
            "font_check": "vector"}
    chain = [
        (["rsvg-convert", "-f", "pdf", svg, "-o", out], "rsvg-convert"),
        (["inkscape", svg, "--export-type=pdf", "--export-filename=" + out],
         "inkscape"),
        (["cairosvg", svg, "-o", out], "cairosvg"),
        (["magick", svg, out], "magick"),
    ]
    for args, tool in chain:
        ok, used, note = _run_tool(args, tool, out)
        if ok:
            base.update({"status": "ok", "tool": used, "note": ""})
            return base
    base.update({"status": "failed", "tool": "none",
                 "note": "缺少 rsvg-convert/inkscape/cairosvg/magick，PDF 未导出（已保留 SVG 源文件）"})
    return base


# --------------------------------------------------------------------------- #
# 校验（本身也绝不崩溃）
# --------------------------------------------------------------------------- #
def validate_result(result_path, output_dir):
    errors, warnings = [], []
    res = load_json(result_path)
    if res is None:
        return ["result.json 缺失或不可解析"], []
    if not isinstance(res, dict):
        return ["result.json 顶层不是对象"], []
    if not res.get("case_id"):
        errors.append("缺少 case_id")
    if res.get("status") not in ("complete", "partial", "failed",
                                 "insufficient_evidence", "ok"):
        errors.append("status 取值非法: %r" % res.get("status"))
    for key in ("editable_source_files", "export_files", "provenance",
                "evidence_map", "sources", "uncertainty", "pending_human",
                "change_log", "errors", "degradations"):
        if key not in res:
            errors.append("缺少字段: %s" % key)
    runtime = res.get("runtime")
    if not isinstance(runtime, dict):
        runtime = {}
    for f in runtime.get("contract_fields", []):
        if f not in res:
            errors.append("output_contract 必需字段缺失: %s" % f)
    for src in _as_list(res.get("editable_source_files")):
        src = _as_dict(src)
        p = src.get("path", "")
        if p and not os.path.exists(os.path.join(output_dir, p)):
            errors.append("可编辑源文件缺失: %s" % p)
    for exp in _as_list(res.get("export_files")):
        exp = _as_dict(exp)
        if exp.get("status") == "ok":
            p = exp.get("path", "")
            if p and not os.path.exists(os.path.join(output_dir, p)):
                errors.append("导出文件缺失: %s" % p)
        elif exp.get("status") == "failed":
            warnings.append("导出失败已如实记录: %s (%s)" % (exp.get("path"),
                                                            exp.get("note", "")))
    for i, ev in enumerate(_as_list(res.get("evidence_map"))):
        ev = _as_dict(ev)
        if not ev.get("locator") or not ev.get("quote"):
            errors.append("evidence_map[%d] 缺少 locator 或 quote" % i)
    for p in _as_list(res.get("provenance")):
        p = _as_dict(p)
        if not p.get("evidence_id") and p.get("confirmed"):
            warnings.append("provenance 元素缺 evidence_id: %s" % p.get("element"))
    return errors, warnings


# --------------------------------------------------------------------------- #
# 合并收尾
# --------------------------------------------------------------------------- #
def build_sources(input_dir, spec, evidence):
    refs = {}
    for ev in _as_list(evidence):
        ev = _as_dict(ev)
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
        out.append({"ref": r, "path": _locate_file(input_dir, r) or r,
                    "locator": u["locator"],
                    "used_for": sorted(u["used_for"])})
    return out


def _locate_file(input_dir, name):
    for root, _dirs, files in os.walk(input_dir):
        if name in files:
            return os.path.join(root, name)
    return None


def merge_uncertainty(base, extra):
    seen = {(u.get("item"), u.get("reason")) for u in _as_list(base)
            if isinstance(u, dict)}
    out = [u for u in _as_list(base) if isinstance(u, dict)]
    for u in _as_list(extra):
        u = _as_dict(u)
        if (u.get("item"), u.get("reason")) not in seen:
            out.append(u)
    return out


def merge_result(result_path, evidence_path, spec_path, input_dir, workdir):
    res = load_json(result_path)
    if not isinstance(res, dict):
        res = {}
    evidence = load_json(evidence_path)
    if not isinstance(evidence, list):
        evidence = []
    spec = load_json(spec_path)
    if not isinstance(spec, dict):
        spec = {}
    found = discover_inputs(input_dir)
    summary = scan_cases_and_tasks(found["case_path"], found["task_path"])
    res["case_id"] = res.get("case_id") or summary.get("case_id") or "unknown"

    graph = spec.get("graph", {}) if isinstance(spec.get("graph"), dict) else {}
    provenance = []
    for n in _as_list(graph.get("nodes")):
        n = _as_dict(n)
        provenance.append({
            "element": n.get("id"), "kind": "entity",
            "evidence_id": n.get("evidence_id"), "source_ref": n.get("source_ref"),
            "mapping": "node label=%s" % n.get("label"),
            "version": "v1", "confirmed": bool(n.get("evidence_id")),
        })
    for e in _as_list(graph.get("edges")):
        e = _as_dict(e)
        provenance.append({
            "element": e.get("id"), "kind": "relation",
            "evidence_id": e.get("evidence_id"), "source_ref": e.get("source_ref"),
            "mapping": "%s --%s--> %s" % (e.get("source"), e.get("type"),
                                          e.get("target")),
            "version": "v1", "confirmed": bool(e.get("evidence_id")),
        })
    res["provenance"] = provenance
    res["evidence_map"] = evidence
    res["sources"] = build_sources(input_dir, spec, evidence)
    res["uncertainty"] = merge_uncertainty(res.get("uncertainty", []),
                                           spec.get("uncertainty", []))
    for f in summary.get("contract_fields", []):
        res.setdefault(f, None)
    old_runtime = res.get("runtime")
    if not isinstance(old_runtime, dict):
        old_runtime = {}
    res["runtime"] = {
        "started_at": old_runtime.get("started_at") or now_iso(),
        "case_keys": summary.get("case_keys", []),
        "contract_fields": summary.get("contract_fields", []),
    }
    out_dir = os.path.dirname(result_path)
    if os.path.exists(os.path.join(out_dir, "figure.svg")):
        res["editable_source_files"] = res.get("editable_source_files") or [{
            "path": "figure.svg", "kind": "svg", "layers": True,
            "editable_text": True, "note": "分层可编辑；箭头/标签可直接改文本",
        }]
    res.setdefault("primary_outputs", [])
    if not any(p.get("path") == "figure.svg" for p in _as_list(res["primary_outputs"])):
        res["primary_outputs"].insert(0, {"path": "figure.svg", "kind": "svg"})
    # 状态判定：有图元且导出无失败 -> complete；有图元但导出失败 -> partial；
    # 无图元 -> insufficient_evidence（材料不足，诚实标注）。
    if res.get("status") not in ("failed",):
        has_nodes = bool(_as_list(graph.get("nodes")))
        export_failed = any(e.get("status") == "failed"
                            for e in _as_list(res.get("export_files")))
        if has_nodes and not export_failed:
            res["status"] = "complete"
        elif has_nodes:
            res["status"] = "partial"
            res.setdefault("degradations", [])
            if "PNG/PDF 导出未成功，已保留 SVG 源文件并如实记录" not in res["degradations"]:
                res["degradations"].append("PNG/PDF 导出未成功，已保留 SVG 源文件并如实记录")
        elif res.get("errors"):
            res["status"] = "failed"
        else:
            res["status"] = "insufficient_evidence"
            res.setdefault("uncertainty", [])
            res["uncertainty"].append({
                "item": "图结构", "reason": "未解析出任何实体/关系",
                "impact": "无法生成关系图", "mitigation": "提供 DOT/Mermaid/GraphML/JSON/SVG 来源图",
            })
    res["change_log"] = _as_list(res.get("change_log")) + [{
        "time": now_iso(), "action": "merge",
        "detail": "合并 evidence_map/provenance/sources，回填 output_contract 字段",
    }]
    err = save_json(result_path, res)
    if err:
        append_degradation(res, "result.json 写盘: %s" % err)
    return res
