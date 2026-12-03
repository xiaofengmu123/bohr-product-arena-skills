#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""core.py — 关系图箭头校正与版面重排（G02）的核心实现（仅 Python 标准库）。

本模块只做确定性、可复核的步骤：
  1) 发现输入、容错读取、契约字段原样回填；
  2) 解析 SVG 图结构（nodes / edges）；
  3) 从 case.json 抽取权威关系说明（ground truth）；
  4) 逐边 diff：方向倒置、激活/抑制等箭头类型错误、增删边；
  5) 确定性重排（分层 + 重心排序，含重叠/交叉度量）；
  6) 渲染自包含、分层可编辑的 SVG（data-* 溯源属性）；
  7) 导出（外部渲染器链，失败如实降级）、校验、合并。

「读图像抽取科学内容、OCR/视觉识读、需要语义判断的模糊箭头」属于 Agent 智能
步骤，由 SKILL.md 编排；本模块对无法判定的项一律标记 uncertainty/pending_human，
绝不静默猜测。所有函数固定键序、固定网格、无随机数，同一输入重复运行等价。
"""
import json
import math
import os
import subprocess
import sys
import xml.etree.ElementTree as ET

TEXT_LIMIT = 2 * 1024 * 1024            # 单文本文件上限，超限跳过并记录
VALID_STATUS = ("complete", "partial", "failed", "insufficient_evidence", "ok")

# ---------------------------------------------------------------------------
# 基础 IO
# ---------------------------------------------------------------------------

def now_iso():
    from datetime import datetime, timezone
    return datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")


def read_text(path, limit=TEXT_LIMIT):
    if not os.path.exists(path):
        return None, "missing"
    try:
        if os.path.getsize(path) > limit:
            return None, "too_large"
    except OSError as e:
        return None, "stat_error: %s" % e
    try:
        with open(path, "r", encoding="utf-8-sig") as f:
            return f.read(), None
    except UnicodeDecodeError:
        try:
            with open(path, "r", encoding="latin-1") as f:
                return f.read(), None
        except Exception as e:
            return None, "decode_error: %s" % e
    except Exception as e:
        return None, "read_error: %s" % e


def read_json(path, limit=TEXT_LIMIT):
    if not os.path.exists(path):
        return None, "missing"
    try:
        if os.path.getsize(path) > limit:
            return None, "too_large"
    except OSError as e:
        return None, "stat_error: %s" % e
    try:
        with open(path, "r", encoding="utf-8-sig") as f:
            return json.load(f), None
    except Exception as e:
        return None, "parse_error: %s" % e


def write_json(path, obj):
    os.makedirs(os.path.dirname(os.path.abspath(path)) or ".", exist_ok=True)
    with open(path, "w", encoding="utf-8") as f:
        json.dump(obj, f, ensure_ascii=False, indent=2)
        f.write("\n")


def write_text(path, text):
    os.makedirs(os.path.dirname(os.path.abspath(path)) or ".", exist_ok=True)
    with open(path, "w", encoding="utf-8") as f:
        f.write(text)


# ---------------------------------------------------------------------------
# 输入发现与 case.json 扫描
# ---------------------------------------------------------------------------

def discover_inputs(input_dir):
    """扫描 /input：返回 (case_path, task_path, materials, warnings)。

    case.json / task.md 单列；resources.yaml/environment.yaml 跳过；其余非隐藏
    文件都视为候选材料（关系图 SVG/PNG/PDF、说明文档、数据表）。
    """
    case_path, task_path, materials, warnings = None, None, [], []
    if not os.path.isdir(input_dir):
        return None, None, [], ["输入目录不存在: %s" % input_dir]
    for root, dirs, files in os.walk(input_dir):
        dirs.sort()
        for name in sorted(files):
            if name.startswith("."):
                continue
            full = os.path.join(root, name)
            base = name.lower()
            if base == "case.json":
                case_path = full
            elif base == "task.md":
                task_path = full
            elif base in ("resources.yaml", "environment.yaml"):
                continue
            else:
                materials.append(full)
    return case_path, task_path, materials, warnings


def classify_material(path):
    base = os.path.basename(path).lower()
    ext = os.path.splitext(base)[1]
    if ext in (".png", ".jpg", ".jpeg", ".webp", ".gif", ".tif", ".tiff", ".bmp"):
        return "image"
    if ext == ".svg":
        return "vector"
    if ext == ".pdf":
        return "pdf"
    if ext in (".json", ".yaml", ".yml", ".toml", ".csv", ".tsv", ".md", ".txt"):
        return "text"
    return "data"


def contract_keys(contract):
    """从 output_contract 提取必须回填的字段名。

    兼容 dict（键即字段）、list[str]、list[dict(name/key/field)]。
    """
    keys = []
    if isinstance(contract, dict):
        keys = sorted(contract.keys())
    elif isinstance(contract, list):
        for item in contract:
            if isinstance(item, str):
                keys.append(item)
            elif isinstance(item, dict):
                k = item.get("name") or item.get("key") or item.get("field")
                if k:
                    keys.append(str(k))
    return keys


def default_for_contract(contract, key):
    """按 output_contract 的类型提示给默认值，避免一律 null。"""
    if isinstance(contract, dict):
        v = contract.get(key)
        if isinstance(v, str):
            low = v.lower()
            if any(t in low for t in ("list", "array", "[]", "序列", "组")):
                return []
            if any(t in low for t in ("object", "dict", "{}", "映射", "对象")):
                return {}
        elif isinstance(v, dict):
            t = str(v.get("type", "")).lower()
            if "array" in t or "list" in t:
                return []
            if "object" in t or "dict" in t:
                return {}
            if "number" in t or "integer" in t or "float" in t:
                return 0
            if "boolean" in t or "bool" in t:
                return False
    return None


def scan_case(case_path):
    summary = {"case_id": "unknown", "contract_keys": [], "contract": None,
               "case_keys": [], "ground_truth": None}
    warnings = []
    if not case_path:
        return summary, ["未找到 /input/case.json"]
    data, err = read_json(case_path)
    if err:
        return summary, ["case.json 解析失败: %s" % err]
    summary["case_id"] = str(data.get("case_id") or data.get("id") or "unknown")
    summary["case_keys"] = sorted(data.keys())
    summary["contract"] = data.get("output_contract")
    summary["contract_keys"] = contract_keys(summary["contract"])
    summary["ground_truth"] = extract_ground_truth(data)
    summary["_layout_opts"] = extract_layout_opts(data)
    return summary, warnings


def extract_layout_opts(case_data):
    """从 case.json 读取可选的版面约束（direction/node_gap/padding）。"""
    if not isinstance(case_data, dict):
        return {}
    opts = {}
    for k in ("layout", "layout_opts", "canvas"):
        v = case_data.get(k)
        if isinstance(v, dict):
            opts.update(v)
    if "direction" in case_data:
        opts.setdefault("direction", case_data["direction"])
    if "width" in case_data:
        opts.setdefault("width", case_data["width"])
    if "height" in case_data:
        opts.setdefault("height", case_data["height"])
    return opts


def make_skeleton(summary, started_at):
    """先落盘合法 partial 骨架，再增量填充；缺 case_id 给 insufficient_evidence。"""
    contract = summary.get("contract")
    res = {
        "case_id": summary.get("case_id", "unknown"),
        "status": "partial",
        "primary_outputs": [],
        "figure_files": [],
        "corrections": [],
        "layout_report": {},
        "evidence_map": [],
        "sources": [],
        "uncertainty": [],
        "pending_human": [],
        "errors": [],
        "degradations": [],
        "change_log": [{
            "time": started_at, "action": "scaffold",
            "detail": "先落盘 partial 骨架，output_contract 字段以默认值占位，随后增量改进",
        }],
        "runtime": {"started_at": started_at,
                    "case_keys": summary.get("case_keys", [])},
        "_contract_keys": summary.get("contract_keys", []),
        "_contract": contract,
    }
    for key in summary.get("contract_keys", []):
        if key not in res:
            res[key] = default_for_contract(contract, key)
    if res["case_id"] == "unknown":
        res["status"] = "insufficient_evidence"
        res["uncertainty"].append({
            "item": "case.json",
            "reason": "未找到 /input/case.json 或缺少 case_id/id 字段",
            "impact": "无法确定案例标识与 output_contract，无法继续校正",
            "mitigation": "补足输入后重跑 scaffold",
        })
    return res


# ---------------------------------------------------------------------------
# 箭头类型语义（校正规则的事实来源）
# ---------------------------------------------------------------------------

ACTIVATION = {"activates", "activation", "promotes", "upregulates", "up-regulates",
              "induces", "stimulates", "activate", "promote", "induce", "stimulate",
              "促进", "激活", "上调", "诱导"}
INHIBITION = {"inhibits", "inhibition", "suppresses", "downregulates",
              "down-regulates", "blocks", "represses", "inhibit", "suppress",
              "block", "repress", "抑制", "下调", "阻断"}
BIDIRECTIONAL = {"binds", "binding", "interacts", "interaction", "associates",
                 "bidirectional", "double", "interact", "结合", "相互作用",
                 "双向", "互作"}
CONTAINS = {"contains", "contained", "part_of", "partof", "includes", "composed",
            "nested", "component", "包含", "组成", "属于"}
FLOW = {"flow", "flows", "leads", "produces", "converts", "output", "input",
        "proceeds", "流程", "流向", "产生", "转化", "输出"}


def normalize_kind(kind):
    k = str(kind or "").strip().lower()
    if k in ACTIVATION:
        return "activation"
    if k in INHIBITION:
        return "inhibition"
    if k in BIDIRECTIONAL:
        return "bidirectional"
    if k in CONTAINS:
        return "contains"
    if k in FLOW:
        return "flow"
    return "unknown"


def is_directed(kind):
    return normalize_kind(kind) not in ("unknown", "bidirectional")


# ---------------------------------------------------------------------------
# SVG 图结构解析（容忍 + 诚实标注）
# ---------------------------------------------------------------------------

def _local(tag):
    return tag.split("}")[-1] if "}" in tag else tag


def _text_in(g):
    texts = []
    for el in g.iter():
        if _local(el.tag) == "text" and el.text:
            texts.append(el.text.strip())
    return " ".join(t for t in texts if t)


def parse_svg_graph(svg_path):
    """解析 SVG 中的节点与边。

    返回 (graph, warnings)。graph: {"nodes": [...], "edges": [...],
    "parse_mode": "canonical"|"generic", "title": str, "size": [w,h]}。
    无法判定端点/类型的边不脑补，标记 endpoint=unknown 由上层写 uncertainty。
    """
    if not os.path.exists(svg_path):
        return None, ["SVG 不存在: %s" % svg_path]
    try:
        tree = ET.parse(svg_path)
    except Exception as e:
        return None, ["SVG 解析失败: %s" % e]
    root = tree.getroot()
    warnings = []
    nodes, node_order = {}, []
    edges = []
    title = ""
    size = None
    w = root.get("width")
    h = root.get("height")
    if w and h:
        try:
            size = [int(float(w)), int(float(h))]
        except Exception:
            size = None

    for el in root.iter():
        tag = _local(el.tag)
        cls = (el.get("class") or "").lower()
        oid = el.get("data-object-id") or el.get("data-id")
        frm = el.get("data-from") or el.get("source")
        to = el.get("data-to") or el.get("target")

        if tag == "g" and ("node" in cls or oid):
            oid = oid or el.get("id") or ("n%d" % (len(nodes) + 1))
            label = el.get("data-label") or el.get("label") or _text_in(el)
            oid = str(oid)
            if oid not in nodes:
                nodes[oid] = {"id": oid, "label": (label or oid),
                              "evidence_ref": el.get("data-evidence-id") or ""}
                node_order.append(oid)
        elif tag == "g" and ("edge" in cls or frm):
            if frm and to:
                edges.append({
                    "id": el.get("data-edge-id") or el.get("id") or "",
                    "from": str(frm), "to": str(to),
                    "kind": el.get("data-kind") or el.get("type") or "unknown",
                    "evidence_ref": el.get("data-evidence-id") or "",
                })
            else:
                warnings.append("SVG 边 %s 缺少 data-from/data-to，无法判定方向"
                                % (el.get("id") or el.get("data-edge-id") or "?"))
    if not nodes and not edges:
        # 通用回退：<text> 当作节点；<line>/<path>/<polyline> 当作边但端点未知
        for el in root.iter():
            tag = _local(el.tag)
            if tag == "text" and el.text and el.text.strip():
                oid = "t%d" % (len(nodes) + 1)
                nodes[oid] = {"id": oid, "label": el.text.strip()}
                node_order.append(oid)
            elif tag in ("line", "path", "polyline"):
                edges.append({"id": "", "from": "unknown", "to": "unknown",
                              "kind": "unknown"})
        if not nodes and not edges:
            warnings.append("SVG 未识别到节点或边，可能为纯位图或复杂路径")
    # 标题
    for el in root.iter():
        if _local(el.tag) == "text" and (el.get("class") or "").lower() == "title":
            title = el.text or ""
            break
    graph = {
        "nodes": [nodes[i] for i in node_order],
        "edges": edges,
        "parse_mode": "canonical" if (nodes or edges) else "generic",
        "title": title,
        "size": size,
        "warnings": warnings,
    }
    return graph, warnings


# ---------------------------------------------------------------------------
# 从 case.json 抽取权威关系说明（ground truth）
# ---------------------------------------------------------------------------

def _edge_items(container):
    """从容器中取边列表；边为 dict 且含 from/source 与 to/target。"""
    if isinstance(container, dict):
        for k in ("edges", "relationships", "relations", "links", "arrows"):
            v = container.get(k)
            if isinstance(v, list):
                return v, container.get("nodes") or container.get("entities") or []
        return [], container.get("nodes") or container.get("entities") or []
    if isinstance(container, list):
        edges = [e for e in container if isinstance(e, dict)
                 and (e.get("from") or e.get("source")) and (e.get("to") or e.get("target"))]
        nodes = [n for n in container if isinstance(n, dict)
                 and (n.get("id") or n.get("key") or n.get("name"))
                 and not (n.get("from") or n.get("source"))]
        return edges, nodes
    return [], []


def extract_ground_truth(case_data):
    """从 case.json 抽取权威图结构（nodes/edges）。找不到返回 None。"""
    if not isinstance(case_data, dict):
        return None
    # 顶层直接放 nodes+edges（或 entities+relationships）
    top_nodes = case_data.get("nodes") or case_data.get("entities")
    top_edges = (case_data.get("edges") or case_data.get("relationships")
                 or case_data.get("relations"))
    if top_nodes is not None or top_edges is not None:
        edges, nodes = _edge_items(case_data)
        if edges or nodes:
            return _normalize_gt(edges, nodes)
    for key in ("ground_truth", "correct_graph", "expected_graph", "expected",
                "graph"):
        v = case_data.get(key)
        if isinstance(v, (dict, list)):
            edges, nodes = _edge_items(v)
            if edges or nodes:
                return _normalize_gt(edges, nodes)
    return None


def _normalize_gt(edges, nodes):
    norm_edges = []
    for i, e in enumerate(edges):
        if not isinstance(e, dict):
            continue
        f = str(e.get("from") or e.get("source") or e.get("start") or "")
        t = str(e.get("to") or e.get("target") or e.get("end") or "")
        if not f or not t:
            continue
        norm_edges.append({
            "id": str(e.get("id") or e.get("edge_id") or ("ge%d" % i)),
            "from": f, "to": t,
            "kind": e.get("kind") or e.get("type") or e.get("relation")
                    or e.get("label") or "unknown",
            "label": e.get("label") or "",
        })
    norm_nodes = []
    for n in nodes:
        if not isinstance(n, dict):
            continue
        nid = n.get("id") or n.get("key") or n.get("name")
        if not nid:
            continue
        norm_nodes.append({
            "id": str(nid),
            "label": str(n.get("label") or n.get("name") or n.get("text") or nid),
        })
    if not norm_edges and not norm_nodes:
        return None
    return {"nodes": norm_nodes, "edges": norm_edges}


# ---------------------------------------------------------------------------
# 箭头校正 diff
# ---------------------------------------------------------------------------

def _match_edge(gt_edge, graph_edges, used):
    """优先按 id 匹配，其次按 (from,to) 或倒置 (from,to) 匹配。"""
    gid = str(gt_edge.get("id") or "")
    if gid:
        for idx, ge in enumerate(graph_edges):
            if idx in used:
                continue
            if str(ge.get("id") or "") == gid:
                return idx
    f, t = str(gt_edge["from"]), str(gt_edge["to"])
    for idx, ge in enumerate(graph_edges):
        if idx in used:
            continue
        gf, gt_ = str(ge.get("from")), str(ge.get("to"))
        if (gf, gt_) == (f, t) or (gf, gt_) == (t, f):
            return idx
    return None


def diff_graph(graph, ground_truth):
    """逐边 diff 出校正记录（方向倒置、类型错误、增边、删边）。

    返回 corrections：每条含 before/after/evidence_id/status/action。
    status=confirmed 才自动应用；inferred 应用但标注；pending_human 不应用。
    """
    corrections = []
    graph_edges = list(graph.get("edges") or [])
    used = set()
    gt_edges = ground_truth.get("edges") or []
    for ge in gt_edges:
        idx = _match_edge(ge, graph_edges, used)
        if idx is None:
            corrections.append({
                "id": "cor_%03d" % (len(corrections) + 1),
                "action": "add_edge",
                "from": ge["from"], "to": ge["to"],
                "kind": normalize_kind(ge["kind"]),
                "before": None,
                "after": {"from": ge["from"], "to": ge["to"],
                          "kind": normalize_kind(ge["kind"])},
                "evidence_id": "",
                "status": "confirmed",
                "reason": "权威关系在图中缺失，按 ground truth 补边",
            })
            continue
        used.add(idx)
        gr = graph_edges[idx]
        before = {"from": gr.get("from"), "to": gr.get("to"),
                  "kind": normalize_kind(gr.get("kind"))}
        after = {"from": ge["from"], "to": ge["to"],
                 "kind": normalize_kind(ge["kind"])}
        actions = []
        flipped = False
        if before["from"] == after["to"] and before["to"] == after["from"] \
                and is_directed(after["kind"]) and is_directed(before["kind"]):
            flipped = True
            actions.append("flip_direction")
        elif before["from"] != after["from"] or before["to"] != after["to"]:
            actions.append("rewire")
        if before["kind"] != after["kind"]:
            if before["kind"] == "unknown":
                actions.append("set_kind")
            else:
                actions.append("change_kind")
        if actions:
            status = "confirmed"
            reason = "与 ground truth 不一致"
            if before["kind"] == "unknown":
                status = "inferred"
                if "flip_direction" in actions:
                    reason = "原图边类型缺失且方向倒置，据 ground truth 补类型并倒置方向（原图未标注，标 inferred）"
                else:
                    reason = "原图边类型缺失，据 ground truth 补类型（原图未标注，标 inferred）"
            corrections.append({
                "id": "cor_%03d" % (len(corrections) + 1),
                "action": "+".join(actions),
                "from": ge["from"], "to": ge["to"],
                "kind": after["kind"],
                "before": before, "after": after,
                "evidence_id": "",
                "status": status,
                "reason": reason,
            })
    # 图中多余的边（ground truth 没有）
    for idx, gr in enumerate(graph_edges):
        if idx in used:
            continue
        if gr.get("from") == "unknown" or gr.get("to") == "unknown":
            continue
        corrections.append({
            "id": "cor_%03d" % (len(corrections) + 1),
            "action": "remove_edge",
            "from": gr.get("from"), "to": gr.get("to"),
            "kind": normalize_kind(gr.get("kind")),
            "before": {"from": gr.get("from"), "to": gr.get("to"),
                       "kind": normalize_kind(gr.get("kind"))},
            "after": None,
            "evidence_id": "",
            "status": "pending_human",
            "reason": "图中存在 ground truth 未记载的边，保留并交人工确认（不擅自删除）",
        })
    return corrections


def apply_corrections(graph, ground_truth, corrections):
    """把 confirmed/inferred 校正应用到图结构，返回校正后 nodes/edges。"""
    edges = []
    removed = {c["id"] for c in corrections if c["action"] == "remove_edge"}
    # 先落 ground truth 边（已校正方向/类型）
    seen_pairs = set()
    for c in corrections:
        if c["action"] == "remove_edge":
            continue
        if c["status"] == "pending_human":
            continue
        edges.append({"id": c["id"], "from": c["from"], "to": c["to"],
                      "kind": c["kind"], "evidence_id": c.get("evidence_id", "")})
        seen_pairs.add((c["from"], c["to"]))
    # 保留图中未被校正、未删除的边（含 pending_human 的待人工项）
    for gr in graph.get("edges") or []:
        if gr.get("from") == "unknown" or gr.get("to") == "unknown":
            continue
        pair = (str(gr.get("from")), str(gr.get("to")))
        rev = (pair[1], pair[0])
        if pair in seen_pairs or rev in seen_pairs:
            continue
        edges.append({"id": gr.get("id") or ("ge_%03d" % len(edges)),
                      "from": pair[0], "to": pair[1],
                      "kind": normalize_kind(gr.get("kind")),
                      "evidence_id": gr.get("evidence_ref", "")})
        seen_pairs.add(pair)
    # 节点并集（先 ground truth，再图中节点，去重）
    nodes, seen = [], set()
    for n in ground_truth.get("nodes") or []:
        if n["id"] in seen:
            continue
        seen.add(n["id"])
        nodes.append(dict(n))
    for n in graph.get("nodes") or []:
        if n["id"] in seen:
            continue
        seen.add(n["id"])
        nodes.append(dict(n))
    # 边端点指向的节点若不在节点表，补占位节点（不脑补标签）
    for e in edges:
        for end in (e["from"], e["to"]):
            if end not in seen and end != "unknown":
                seen.add(end)
                nodes.append({"id": end, "label": end})
    return nodes, edges


# ---------------------------------------------------------------------------
# 确定性重排：分层 + 重心排序 + 重叠/交叉度量
# ---------------------------------------------------------------------------

def _seg_intersect(p1, p2, p3, p4):
    def ccw(a, b, c):
        return (b[0] - a[0]) * (c[1] - a[1]) - (b[1] - a[1]) * (c[0] - a[0])
    d1, d2 = ccw(p3, p4, p1), ccw(p3, p4, p2)
    d3, d4 = ccw(p1, p2, p3), ccw(p1, p2, p4)
    if ((d1 > 0) != (d2 > 0)) and ((d3 > 0) != (d4 > 0)):
        return True
    # 共线情形粗略按端点判断
    return False


def layout_metrics(nodes, positions, edges, node_w=150.0, node_h=56.0, pad=16.0):
    overlaps, crossings = 0, 0
    rects = {}
    for n in nodes:
        nid = str(n.get("id"))
        if nid not in positions:
            continue
        x, y = positions[nid]
        rects[nid] = (x - node_w / 2 - pad, y - node_h / 2 - pad,
                      x + node_w / 2 + pad, y + node_h / 2 + pad)
    ids = list(rects.keys())
    for i in range(len(ids)):
        for j in range(i + 1, len(ids)):
            a, b = rects[ids[i]], rects[ids[j]]
            if not (a[2] <= b[0] or b[2] <= a[0] or a[3] <= b[1] or b[3] <= a[1]):
                overlaps += 1
    segs = []
    for e in edges:
        f, t = str(e.get("from")), str(e.get("to"))
        if f in positions and t in positions and f != t:
            segs.append((positions[f], positions[t]))
    for i in range(len(segs)):
        for j in range(i + 1, len(segs)):
            a, b, c, d = segs[i][0], segs[i][1], segs[j][0], segs[j][1]
            if len({a, b, c, d}) < 4:
                continue
            if _seg_intersect(a, b, c, d):
                crossings += 1
    return {"node_overlaps": overlaps, "edge_crossings": crossings,
            "nodes": len(rects), "edges": len(segs)}


def layout_graph(nodes, edges, opts=None):
    """返回 {id: (x, y)}。默认 LR 分层 + 重心排序；无向/无分层时网格回退。"""
    opts = opts or {}
    direction = str(opts.get("direction") or "LR").upper()
    gap_x = float(opts.get("node_gap_x") or 240.0)
    gap_y = float(opts.get("node_gap_y") or 120.0)
    pad = float(opts.get("padding") or 80.0)
    ids = [str(n.get("id")) for n in nodes]
    if not ids:
        return {}, []
    id_index = {i: k for k, i in enumerate(ids)}
    adj = {i: [] for i in ids}
    norm_edges = []
    for e in edges:
        f, t = str(e.get("from")), str(e.get("to"))
        if f in adj and t in adj and f != t:
            adj[f].append(t)
            norm_edges.append((f, t))
    # 反馈边（回边）单列，不参与分层
    back = _find_back_edges(ids, adj)
    # 拓扑序与最长路径分层
    order = []
    color = {i: 0 for i in ids}
    def dfs(u):
        color[u] = 1
        for v in adj[u]:
            if color[v] == 0:
                dfs(v)
        color[u] = 2
        order.append(u)
    for i in ids:
        if color[i] == 0:
            dfs(i)
    topo = list(reversed(order))
    layer = {i: 0 for i in ids}
    for u in topo:
        for v in adj[u]:
            if (u, v) in back:
                continue
            if layer[v] < layer[u] + 1:
                layer[v] = layer[u] + 1
    layers = {}
    for i, L in layer.items():
        layers.setdefault(L, []).append(i)
    for L in layers:
        layers[L].sort(key=lambda i: id_index[i])

    # 重心排序（downward + upward 交替），降低交叉
    positions = {i: 0 for i in ids}
    for _ in range(4):
        _bary_pass(layers, adj, layer, positions, ids, downward=True)
        _bary_pass(layers, adj, layer, positions, ids, downward=False)

    # 定位（LR：layer=x，rank=y；TB：layer=y，rank=x）
    coords = {}
    max_rank = max((len(v) for v in layers.values()), default=0)
    for L in sorted(layers):
        for rank, i in enumerate(layers[L]):
            if direction == "TB":
                coords[i] = (pad + rank * gap_x, pad + L * gap_y)
            else:
                coords[i] = (pad + L * gap_x, pad + rank * gap_y)
    # 网格回退（无层结构时按 sqrt 网格稳定排序）
    if not layers or max_rank == 0:
        n = len(ids)
        cols = max(1, int(math.ceil(math.sqrt(n))))
        for i, oid in enumerate(ids):
            r, c = divmod(i, cols)
            coords[oid] = (pad + c * gap_x, pad + r * gap_y)
    return coords, back


def _find_back_edges(ids, adj):
    back = set()
    color = {i: 0 for i in ids}
    def dfs(u):
        color[u] = 1
        for v in adj[u]:
            if color[v] == 0:
                dfs(v)
            elif color[v] == 1:
                back.add((u, v))
        color[u] = 2
    for i in ids:
        if color[i] == 0:
            dfs(i)
    return back


def _bary_pass(layers, adj, layer_of, positions, ids, downward=True):
    for L in sorted(layers):
        order = layers[L]
        bary = {}
        for i in order:
            refs = []
            if downward:
                for k in ids:
                    if i in adj.get(k, []) and layer_of.get(k) == L - 1:
                        refs.append(float(positions.get(k, 0.0)))
            else:
                for j in adj.get(i, []):
                    if layer_of.get(j) == L + 1:
                        refs.append(float(positions.get(j, 0.0)))
            bary[i] = (sum(refs) / len(refs)) if refs else float(positions.get(i, 0.0))
        order.sort(key=lambda i: (bary[i], ids.index(i)))
        for rank, i in enumerate(order):
            positions[i] = float(rank)


# ---------------------------------------------------------------------------
# SVG 渲染（自包含箭头，data-* 溯源属性）
# ---------------------------------------------------------------------------

def esc(s):
    return (str(s).replace("&", "&amp;").replace("<", "&lt;")
            .replace(">", "&gt;").replace('"', "&quot;"))


def _wrap(label, limit=22):
    label = str(label)
    if len(label) <= limit:
        return [label]
    words = label.split()
    if len(words) > 1:
        lines, cur = [], ""
        for w in words:
            trial = w if not cur else cur + " " + w
            if len(trial) <= limit:
                cur = trial
            else:
                if cur:
                    lines.append(cur)
                cur = w
        if cur:
            lines.append(cur)
        return lines
    return [label[i:i + limit] for i in range(0, len(label), limit)]


def _shorten(p1, p2, amt):
    dx, dy = p2[0] - p1[0], p2[1] - p1[1]
    d = math.hypot(dx, dy) or 1.0
    ux, uy = dx / d, dy / d
    return (p1[0] + ux * amt, p1[1] + uy * amt), (p2[0] - ux * amt, p2[1] - uy * amt)


def _arrow_poly(tip, tail, size, filled=True):
    dx, dy = tip[0] - tail[0], tip[1] - tail[1]
    d = math.hypot(dx, dy) or 1.0
    ux, uy = dx / d, dy / d
    px, py = -uy, ux
    base = (tip[0] - ux * size * 1.6, tip[1] - uy * size * 1.6)
    if filled:
        pts = [(tip[0], tip[1]),
               (base[0] + px * size * 0.8, base[1] + py * size * 0.8),
               (base[0] - px * size * 0.8, base[1] - py * size * 0.8)]
        return "M%.1f,%.1f L%.1f,%.1f L%.1f,%.1f Z" % (
            pts[0][0], pts[0][1], pts[1][0], pts[1][1], pts[2][0], pts[2][1])
    return "M%.1f,%.1f L%.1f,%.1f M%.1f,%.1f L%.1f,%.1f" % (
        base[0] + px * size * 0.8, base[1] + py * size * 0.8, tip[0], tip[1],
        tip[0], tip[1], base[0] - px * size * 0.8, base[1] - py * size * 0.8)


def _bar_lines(tip, tail, size):
    dx, dy = tip[0] - tail[0], tip[1] - tail[1]
    d = math.hypot(dx, dy) or 1.0
    ux, uy = dx / d, dy / d
    px, py = -uy, ux
    bx, by = tip[0] - ux * size * 0.5, tip[1] - uy * size * 0.5
    return (bx + px * size, by + py * size, bx - px * size, by - py * size)


def _edge_visual(kind, p1, p2, color, lw):
    """返回 (line_attrs, extras) 的 SVG 片段列表。"""
    out = []
    x1, y1 = p1
    x2, y2 = p2
    size = 9.0
    line = ('    <line x1="%.1f" y1="%.1f" x2="%.1f" y2="%.1f" '
            'stroke="%s" stroke-width="%.1f"%s/>'
            % (x1, y1, x2, y2, esc(color), lw,
               ' stroke-dasharray="6,5"' if kind in ("contains", "unknown") else ""))
    out.append(line)
    if kind == "activation" or kind == "flow":
        out.append('    <path d="%s" fill="%s"/>' % (_arrow_poly(p2, p1, size), esc(color)))
    elif kind == "inhibition":
        bx1, by1, bx2, by2 = _bar_lines(p2, p1, size)
        out.append('    <line x1="%.1f" y1="%.1f" x2="%.1f" y2="%.1f" stroke="%s" '
                   'stroke-width="%.1f"/>' % (bx1, by1, bx2, by2, esc(color), lw))
    elif kind == "bidirectional":
        out.append('    <path d="%s" fill="%s"/>' % (_arrow_poly(p2, p1, size), esc(color)))
        out.append('    <path d="%s" fill="%s"/>' % (_arrow_poly(p1, p2, size), esc(color)))
    elif kind == "contains":
        out.append('    <path d="%s" fill="none" stroke="%s" stroke-width="%.1f"/>'
                   % (_arrow_poly(p2, p1, size, filled=False), esc(color), lw))
    # unknown：不画箭头，仅虚线，交人工确认
    return out


def build_svg(spec, style=None):
    style = style or {}
    pal = style.get("palette") or {}
    typo = style.get("typography") or {}
    sizes = typo.get("sizes") or {}
    family = typo.get("family") or "Arial, Helvetica, sans-serif"
    bg = pal.get("background") or "#FFFFFF"
    text_c = pal.get("text") or "#1A1A1A"
    edge_c = pal.get("edge") or "#444444"
    node_c = pal.get("node") or "#EAF1FA"
    border_c = pal.get("node_border") or "#2C5F8A"
    corrected_c = pal.get("corrected") or "#0B6E4F"
    lw = float(style.get("stroke", {}).get("line_width") or 2.0)
    nw = float(style.get("stroke", {}).get("node_width") or 1.4)
    title_size = sizes.get("title") or 22
    label_size = sizes.get("label") or 13
    cap_size = sizes.get("caption") or 12

    fig_id = str(spec.get("figure_id") or "corrected")
    W = int(spec.get("width") or 1200)
    H = int(spec.get("height") or 800)
    title = spec.get("title") or "关系图（箭头校正与重排后）"
    caption = spec.get("caption") or ""
    nodes = spec.get("nodes") or []
    edges = spec.get("edges") or []
    positions = spec.get("positions") or {}
    corrected_ids = {c.get("id") for c in (spec.get("corrections") or [])}
    node_w, node_h = 150.0, 56.0

    parts = []
    parts.append('<?xml version="1.0" encoding="UTF-8"?>')
    parts.append('<svg xmlns="http://www.w3.org/2000/svg" width="%d" height="%d" '
                 'viewBox="0 0 %d %d" data-schema="relgraph-svg/v1" '
                 'data-figure-id="%s">' % (W, H, W, H, esc(fig_id)))
    parts.append('  <rect x="0" y="0" width="%d" height="%d" fill="%s" '
                 'class="background"/>' % (W, H, esc(bg)))
    parts.append('  <text x="%.1f" y="38" text-anchor="middle" class="title" '
                 'font-family="%s" font-size="%s" fill="%s" font-weight="bold">%s</text>'
                 % (W / 2.0, esc(family), title_size, esc("#111111"), esc(title)))

    # 节点（按 positions 或网格）
    if not positions:
        n = len(nodes)
        cols = max(1, int(math.ceil(math.sqrt(n)))) if n else 1
        positions = {}
        for i, nd in enumerate(nodes):
            r, c = divmod(i, cols)
            positions[str(nd.get("id"))] = (100.0 + c * 260.0, 90.0 + r * 140.0)
    for nd in nodes:
        oid = str(nd.get("id"))
        cx, cy = positions.get(oid, (W / 2.0, H / 2.0))
        x, y = cx - node_w / 2.0, cy - node_h / 2.0
        label = nd.get("label") or oid
        evid = nd.get("evidence_id") or ""
        parts.append('  <g class="node" data-object-id="%s" data-evidence-id="%s">'
                     % (esc(oid), esc(evid)))
        parts.append('    <rect x="%.1f" y="%.1f" width="%.1f" height="%.1f" rx="8" '
                     'fill="%s" stroke="%s" stroke-width="%.1f"/>'
                     % (x, y, node_w, node_h, esc(node_c), esc(border_c), nw))
        lines = _wrap(label)
        for i, ln in enumerate(lines):
            yy = cy + (i - (len(lines) - 1) / 2.0) * (label_size + 2.0)
            parts.append('    <text x="%.1f" y="%.1f" text-anchor="middle" '
                         'font-family="%s" font-size="%s" fill="%s">%s</text>'
                         % (cx, yy, esc(family), label_size, esc(text_c), esc(ln)))
        parts.append('  </g>')

    # 边
    for e in edges:
        f, t = str(e.get("from")), str(e.get("to"))
        if f not in positions or t not in positions or f == t:
            continue
        p1, p2 = positions[f], positions[t]
        kind = normalize_kind(e.get("kind"))
        evid = e.get("evidence_id") or ""
        eid = e.get("id") or ""
        corr = "true" if (eid in corrected_ids) else "false"
        p1s, p2s = _shorten(p1, p2, node_w / 2.0 + 6.0)
        parts.append('  <g class="edge" data-edge-id="%s" data-from="%s" '
                     'data-to="%s" data-kind="%s" data-evidence-id="%s" '
                     'data-corrected="%s">'
                     % (esc(eid), esc(f), esc(t), esc(kind), esc(evid), corr))
        for frag in _edge_visual(kind, p1s, p2s, edge_c if kind != "unknown" else "#999999", lw):
            parts.append(frag)
        parts.append('  </g>')

    if caption and caption != title:
        parts.append('  <text x="%.1f" y="%d" text-anchor="middle" class="caption" '
                     'font-family="%s" font-size="%s" fill="%s">%s</text>'
                     % (W / 2.0, H - 18, esc(family), cap_size, esc(text_c), esc(caption)))
    parts.append('</svg>')
    return "\n".join(parts) + "\n"


def default_style():
    return {
        "schema": "relgraph-style/v1",
        "palette": {
            "background": "#FFFFFF", "node": "#EAF1FA", "node_border": "#2C5F8A",
            "text": "#1A1A1A", "edge": "#444444", "title": "#111111",
            "corrected": "#0B6E4F",
        },
        "typography": {"family": "Arial, Helvetica, sans-serif",
                       "sizes": {"title": 22, "label": 13, "caption": 12}},
        "stroke": {"line_width": 2.0, "node_width": 1.4},
        "kind_style": {
            "activation": "实线 + 实心箭头 →",
            "inhibition": "实线 + 端点横杠 ⊣",
            "bidirectional": "实线 + 两端箭头 ↔",
            "contains": "虚线 + 空心箭头",
            "flow": "实线 + 实心箭头 →",
            "unknown": "灰虚线 + 无箭头（交人工确认）",
        },
    }


# ---------------------------------------------------------------------------
# 导出（外部渲染器链，失败如实降级）
# ---------------------------------------------------------------------------

def _run(cmd, timeout=60):
    try:
        r = subprocess.run(cmd, capture_output=True, text=True,
                           encoding="utf-8", errors="replace", timeout=timeout)
        return r.returncode == 0, (r.stderr or r.stdout or "").strip()
    except FileNotFoundError:
        return False, "tool_not_found"
    except Exception as e:
        return False, "%s: %s" % (type(e).__name__, e)


def export_svg(svg_path, out_dir, work_dir):
    """SVG → PNG/PDF。按可用渲染器链尝试；全部失败则不伪造，记录 failed。"""
    os.makedirs(out_dir, exist_ok=True)
    os.makedirs(work_dir, exist_ok=True)
    base = os.path.splitext(os.path.basename(svg_path))[0]
    records = []
    attempts = []
    # PNG 链
    png_path = os.path.join(out_dir, base + ".png")
    png_ok = False
    for name, cmd in [
        ("rsvg-convert", ["rsvg-convert", "-w", "1600", svg_path, "-o", png_path]),
        ("inkscape", ["inkscape", svg_path, "--export-type=png", "--export-filename", png_path, "-w", "1600"]),
        ("cairosvg", [sys.executable, "-m", "cairosvg", svg_path, "-o", png_path, "--output-width", "1600"]),
        ("magick", ["magick", svg_path, "-resize", "1600x", png_path]),
        ("convert", ["convert", svg_path, "-resize", "1600x", png_path]),
    ]:
        ok, msg = _run(cmd)
        attempts.append({"format": "png", "tool": name, "ok": ok, "detail": msg[:300]})
        if ok and os.path.exists(png_path):
            png_ok = True
            records.append({"path": os.path.basename(png_path), "format": "png",
                            "width_px": 1600, "tool": name, "status": "ok"})
            break
    if not png_ok:
        records.append({"path": base + ".png", "format": "png", "status": "failed",
                        "reason": "无可用 SVG→PNG 渲染器（rsvg-convert/inkscape/cairosvg/magick/convert 均缺失）",
                        "attempts": attempts})
    # PDF 链
    pdf_path = os.path.join(out_dir, base + ".pdf")
    pdf_ok = False
    attempts2 = []
    for name, cmd in [
        ("rsvg-convert", ["rsvg-convert", "-f", "pdf", svg_path, "-o", pdf_path]),
        ("inkscape", ["inkscape", svg_path, "--export-type=pdf", "--export-filename", pdf_path]),
        ("cairosvg", [sys.executable, "-m", "cairosvg", svg_path, "-o", pdf_path]),
    ]:
        ok, msg = _run(cmd)
        attempts2.append({"format": "pdf", "tool": name, "ok": ok, "detail": msg[:300]})
        if ok and os.path.exists(pdf_path):
            pdf_ok = True
            records.append({"path": os.path.basename(pdf_path), "format": "pdf",
                            "tool": name, "status": "ok"})
            break
    if not pdf_ok:
        records.append({"path": base + ".pdf", "format": "pdf", "status": "failed",
                        "reason": "无可用 SVG→PDF 渲染器",
                        "attempts": attempts2})
    return records


# ---------------------------------------------------------------------------
# 校验与合并
# ---------------------------------------------------------------------------

def svg_inventory(svg_path):
    try:
        tree = ET.parse(svg_path)
        root = tree.getroot()
        nodes = len(root.findall(".//{http://www.w3.org/2000/svg}g[@class='node']"))
        edges = len(root.findall(".//{http://www.w3.org/2000/svg}g[@class='edge']"))
        return {"nodes": nodes, "edges": edges}
    except Exception:
        return None


def is_png(path):
    try:
        with open(path, "rb") as f:
            return f.read(8) == b"\x89PNG\r\n\x1a\n"
    except Exception:
        return False


def is_pdf(path):
    try:
        with open(path, "rb") as f:
            return f.read(5) == b"%PDF-"
    except Exception:
        return False


def validate_result(result_path, output_dir, contract_keys=None):
    errors, warnings = [], []
    res, err = read_json(result_path)
    if err:
        return ["result.json 不可解析: %s" % err], []
    if not res.get("case_id"):
        errors.append("result.json 缺少 case_id")
    if res.get("status") not in VALID_STATUS:
        warnings.append("status 非规范枚举: %s" % res.get("status"))
    keys = contract_keys or res.get("_contract_keys") or []
    for k in keys:
        if k not in res:
            errors.append("缺 output_contract 字段: %s" % k)
    for po in res.get("primary_outputs") or []:
        p = po.get("path") if isinstance(po, dict) else po
        if not p:
            continue
        full = os.path.join(output_dir, p)
        if not os.path.exists(full):
            errors.append("主产物缺失: %s" % p)
        elif p.lower().endswith(".svg") and svg_inventory(full) is None:
            errors.append("SVG 不可解析: %s" % p)
        elif p.lower().endswith(".png") and not is_png(full):
            errors.append("PNG 签名不符: %s" % p)
        elif p.lower().endswith(".pdf") and not is_pdf(full):
            errors.append("PDF 签名不符: %s" % p)
    for ev in res.get("evidence_map") or []:
        if not isinstance(ev, dict):
            continue
        if not ev.get("locator") or not ev.get("quote"):
            errors.append("evidence_map 条目缺 locator/quote: %s" % ev.get("id"))
    return errors, warnings


def fill_contract_values(res, contract):
    """对仍为默认占位的契约字段，用真实产物做轻量回填。"""
    if not isinstance(contract, dict):
        return res
    outs = res.get("primary_outputs") or []
    file_objs = [{"path": o.get("path"), "format": o.get("format") or o.get("kind")}
                 for o in outs if isinstance(o, dict)]
    for key, hint in contract.items():
        if res.get(key) not in ([], None, {}):
            continue
        low = str(key).lower() + " " + str(hint).lower()
        if any(t in low for t in ("file", "figure", "svg", "png", "output", "image", "artifact", "产物")):
            res[key] = file_objs
        elif any(t in low for t in ("correction", "change", "edit", "校正", "修改")):
            res[key] = res.get("corrections") or []
        elif any(t in low for t in ("report", "layout", "metric", "版", "报告")):
            res[key] = res.get("layout_report") or {}
    return res


def finalize_result(result_path, evidence_path, spec_path, corrections_path,
                    out_dir):
    res, err = read_json(result_path)
    if err:
        return None, "result.json 不可解析: %s" % err
    if evidence_path and os.path.exists(evidence_path):
        ev, e = read_json(evidence_path)
        if e is None:
            res["evidence_map"] = ev if isinstance(ev, list) \
                else ev.get("evidence", [])
    if corrections_path and os.path.exists(corrections_path):
        cor, e = read_json(corrections_path)
        if e is None:
            res["corrections"] = cor if isinstance(cor, list) else cor.get("corrections", [])
    if spec_path and os.path.exists(spec_path):
        sp, e = read_json(spec_path)
        if e is None and isinstance(sp, dict):
            res["layout_report"] = sp.get("layout_report") or {}
            res["figure_files"] = sp.get("figure_files") or []
            if not res.get("primary_outputs"):
                for f in sp.get("figure_files") or []:
                    res["primary_outputs"].append(
                        {"path": f.get("path"), "kind": f.get("kind", "svg")})
    res.setdefault("status", "partial")
    if isinstance(res.get("_contract"), dict):
        fill_contract_values(res, res["_contract"])
    errors, warnings = validate_result(result_path, out_dir,
                                       res.get("_contract_keys", []))
    res["_validation"] = {"errors": errors, "warnings": warnings}
    # 诚实状态：校验通过才 complete；有失败导出则 partial；有 pending_human 则 partial
    pending = any(c.get("status") == "pending_human" for c in res.get("corrections", []))
    if not errors and not pending and res.get("status") in ("partial", "ok"):
        res["status"] = "complete"
    elif errors:
        res["status"] = "failed" if res.get("status") == "failed" else "partial"
    res["change_log"] = (res.get("change_log") or []) + [{
        "time": now_iso(), "action": "finalize",
        "detail": "合并 evidence/corrections/spec，校验产物与契约；pending=%s" % pending,
    }]
    write_json(result_path, res)
    return res, None
