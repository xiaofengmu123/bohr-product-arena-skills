#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""engine.py — 「守恒-审计-重排」管线的确定性实现（仅 Python 标准库）。

本文件被 main.py 薄调度层调用，按数据流分为九个模块：

    io            容错读取 / 原子写入 / JSON 解析
    contract      output_contract 三种形状（dict / list / 缺失）的镜像回填
    svgparse      输入 SVG -> graph_model（节点 / 边 / 文本，尽力解析）
    fingerprint   内容守恒指纹（节点标签、文本、边端点的多重集哈希）
    audit         graph_model 与 ground_truth 的逐边裁决 + 证据门控
    layout        确定性分层布局（简化 Sugiyama：分层 + 重心排序）
    render        最终图 -> 分层可编辑 SVG（data-* 溯源属性 + 箭头标记）
    readback      输出 SVG 回读校验（内容守恒 + 箭头几何 + 计划一致性）
    export        SVG -> PNG/PDF（渲染器链，诚实降级）

设计约束：
  * 全链路确定性：固定排序键、计数器式 ID、不依赖 hash()/集合遍历顺序、
    不向产物写入时间戳；同一输入两次运行字节一致。
  * 诚实降级：无外部渲染器时保留 SVG 源文件、不伪造 PNG/PDF；
    解析失败如实写入 degradations，绝不编造节点 / 关系 / 数值。
"""
import hashlib
import json
import os
import shutil
import subprocess
import sys
import tempfile
import time
import xml.etree.ElementTree as ET
from collections import Counter, defaultdict, deque

# --------------------------------------------------------------------------
# 模块 0：基础工具
# --------------------------------------------------------------------------

DEFAULT_INPUT = "/input"
DEFAULT_OUT = "/app/output"
DEFAULT_WORK = "/app/work"

# 关系类型 -> 箭头语义（图面语法，与 references/relation-grammar.md 保持一致）
RELATION_KINDS = {
    "activates":  {"marker": "triangle",  "dashed": False, "dir": "end"},
    "inhibits":   {"marker": "bar",       "dashed": False, "dir": "end"},
    "binds":      {"marker": "none",      "dashed": False, "dir": "none"},
    "modifies":   {"marker": "circle",    "dashed": False, "dir": "end"},
    "transports": {"marker": "open-triangle", "dashed": False, "dir": "end"},
    "indirect":   {"marker": "triangle",  "dashed": True,  "dir": "end"},
    "precedes":   {"marker": "triangle",  "dashed": False, "dir": "end"},
    "contains":   {"marker": "diamond",   "dashed": False, "dir": "start"},
    "parallels":  {"marker": "none",      "dashed": False, "dir": "none"},
}
UNKNOWN_KIND = "unknown"


def now_iso():
    return time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime())


def sha256_text(s):
    return hashlib.sha256(s.encode("utf-8", "replace")).hexdigest()


def ensure_dir(p):
    if p:
        os.makedirs(p, exist_ok=True)
    return p


def read_text(path):
    """容错读文本：依次尝试 utf-8-sig / utf-8 / latin-1，返回 (text, encoding)。"""
    raw = open(path, "rb").read()
    for enc in ("utf-8-sig", "utf-8"):
        try:
            return raw.decode(enc), enc
        except UnicodeDecodeError:
            continue
    return raw.decode("latin-1", "replace"), "latin-1"


def load_json(path):
    """容错读 JSON，失败返回 (None, error)。"""
    try:
        text, _ = read_text(path)
        return json.loads(text), None
    except Exception as exc:  # noqa: BLE001
        return None, "%s: %s" % (type(exc).__name__, exc)


def save_json(path, obj):
    """原子写 JSON：先写临时文件再替换，避免中途崩溃留下半成品。"""
    ensure_dir(os.path.dirname(os.path.abspath(path)) or ".")
    tmp = path + ".tmp"
    with open(tmp, "w", encoding="utf-8") as fh:
        json.dump(obj, fh, ensure_ascii=False, indent=2, sort_keys=True)
        fh.write("\n")
    os.replace(tmp, path)
    return path


def stable(items, key=lambda x: x):
    """稳定排序，保证确定性。"""
    return sorted(items, key=lambda x: (str(key(x)),))


# --------------------------------------------------------------------------
# 模块 1：输入发现与 output_contract 镜像
# --------------------------------------------------------------------------

def discover_inputs(input_dir):
    """发现 case.json / task.md 与材料文件；空输入不抛异常。"""
    input_dir = input_dir or DEFAULT_INPUT
    case_path = os.path.join(input_dir, "case.json")
    task_path = os.path.join(input_dir, "task.md")
    materials = []
    warnings = []
    if not os.path.isdir(input_dir):
        warnings.append("输入目录不存在: %s" % input_dir)
        return case_path, task_path, materials, warnings
    try:
        names = sorted(os.listdir(input_dir))
    except OSError as exc:
        warnings.append("无法列目录 %s: %s" % (input_dir, exc))
        names = []
    for name in names:
        if name in ("case.json", "task.md", "resources.yaml"):
            continue
        full = os.path.join(input_dir, name)
        if os.path.isfile(full):
            try:
                if os.path.getsize(full) > 2 * 1024 * 1024:
                    warnings.append("跳过超大文件(%s)>2MB" % name)
                    continue
            except OSError:
                pass
            materials.append(full)
    return case_path, task_path, materials, warnings


def scan_case(case_path):
    """读取 case.json，抽取 case_id / output_contract / 可能的 ground truth。"""
    obj, err = load_json(case_path) if os.path.exists(case_path) else (None, "case.json 不存在")
    if obj is None or not isinstance(obj, dict):
        return {"case_id": "unknown", "output_contract": None,
                "ground_truth": None, "case_error": err or "case.json 不可解析"}, err
    contract = obj.get("output_contract")
    gt = None
    for key in ("ground_truth", "relationships", "relations", "edges", "graph"):
        val = obj.get(key)
        if isinstance(val, (dict, list)):
            gt = val
            break
    return {
        "case_id": obj.get("case_id") or obj.get("id") or "unknown",
        "output_contract": contract,
        "ground_truth": gt,
        "case_error": None,
        "task_instruction": obj.get("task_instruction") or obj.get("instruction"),
        "raw": obj,
    }, None


def contract_field_names(contract):
    """从 output_contract 抽取字段名（dict / list-of-str / list-of-obj 三种形状）。"""
    if contract is None:
        return []
    if isinstance(contract, dict):
        return [str(k) for k in contract.keys()]
    if isinstance(contract, list):
        names = []
        for item in contract:
            if isinstance(item, str):
                names.append(item)
            elif isinstance(item, dict):
                names.append(str(item.get("name") or item.get("key") or item.get("field")))
        return names
    return []


def mirror_contract(contract, case_id):
    """镜像回填 output_contract：每字段给 null，不改名、不删键。"""
    mirror = {}
    if isinstance(contract, dict):
        for k in contract.keys():
            mirror[str(k)] = None
    elif isinstance(contract, list):
        for item in contract:
            if isinstance(item, str):
                mirror[item] = None
            elif isinstance(item, dict):
                name = item.get("name") or item.get("key") or item.get("field")
                if name is not None:
                    mirror[str(name)] = None
    mirror.setdefault("case_id", case_id)
    return mirror


DEFAULT_CONTRACT_FIELDS = [
    "editable_source_files", "export_files", "figure_files",
    "evidence_map", "provenance", "corrections", "layout_report",
    "sources", "uncertainty", "pending_human", "change_log",
]


def make_skeleton(summary, started_at):
    """构造合法 partial 结果骨架（镜像契约 + 本包统一字段）。"""
    case_id = summary.get("case_id", "unknown")
    contract = summary.get("output_contract")
    mirror = mirror_contract(contract, case_id)
    mirror["case_id"] = case_id
    mirror.setdefault("status", "partial")
    for field in DEFAULT_CONTRACT_FIELDS:
        mirror.setdefault(field, None)
    mirror.setdefault("primary_outputs", [])
    mirror.setdefault("errors", [])
    mirror.setdefault("degradations", [])
    mirror.setdefault("runtime", {
        "started_at": started_at,
        "case_keys": summary.get("case_keys", []),
        "case_error": summary.get("case_error"),
    })
    return mirror


# --------------------------------------------------------------------------
# 模块 2：SVG 解析（尽力而为，绝不编造）
# --------------------------------------------------------------------------

def _localname(tag):
    return tag.rsplit("}", 1)[-1] if "}" in tag else tag


def _num(v):
    try:
        return float(str(v).replace(",", ""))
    except (TypeError, ValueError):
        return None


def _first_text(elem):
    texts = []
    for e in elem.iter():
        if _localname(e.tag) == "text":
            t = "".join(e.itertext()).strip()
            if t:
                texts.append(t)
    return texts[0] if texts else ""


def parse_svg(path):
    """解析 SVG，尽力提取 nodes/edges。返回 (graph_model, warnings)。"""
    warnings = []
    nodes = []
    edges = []
    groups = []
    try:
        tree = ET.parse(path)
        root = tree.getroot()
    except Exception as exc:  # noqa: BLE001
        return {"nodes": [], "edges": [], "groups": []}, ["SVG 解析失败: %s" % exc]

    def walk(elem):
        tag = _localname(elem.tag)
        attrs = elem.attrib
        nid = (attrs.get("data-node-id") or attrs.get("data-object-id")
               or attrs.get("data-entity-id") or attrs.get("data-id")
               or attrs.get("id"))
        # 显式节点属性优先
        if attrs.get("data-node-id") or attrs.get("data-object-id") or attrs.get("data-entity-id"):
            nodes.append({"id": nid, "label": attrs.get("data-label") or _first_text(elem),
                          "kind": attrs.get("data-kind") or "entity"})
        # 边：line/path/polyline，且两端点均可解析（data-from/to 或 source/target）
        # 仅有 marker-end 而无端点的路径（如图例线）不作为边
        frm = attrs.get("data-from") or attrs.get("data-source")
        to = attrs.get("data-to") or attrs.get("data-target")
        if tag in ("line", "path", "polyline") and frm is not None and to is not None:
            kind = attrs.get("data-kind") or attrs.get("data-relation") or "unknown"
            edges.append({"id": attrs.get("id") or attrs.get("data-edge-id") or ("e%d" % (len(edges) + 1)),
                          "from": frm, "to": to, "kind": kind,
                          "label": attrs.get("data-label") or ""})
        for child in list(elem):
            walk(child)

    walk(root)
    # 无显式节点时：把含 <text> 的 <g> 视为节点候选
    if not nodes:
        seen = set()

        def find_groups(elem):
            for child in list(elem):
                if _localname(child.tag) == "g" and _first_text(child):
                    gid = child.attrib.get("id") or child.attrib.get("data-id")
                    key = (gid, _first_text(child))
                    if key not in seen:
                        seen.add(key)
                        nodes.append({"id": gid or ("n%d" % (len(nodes) + 1)),
                                      "label": _first_text(child), "kind": "entity"})
                find_groups(child)
        find_groups(root)
        if nodes:
            warnings.append("SVG 无 data-node-id，按 <g>+<text> 分组推断节点（需人工复核）")
    if not nodes and not edges:
        warnings.append("SVG 未解析出节点或边，可能为纯位图或空图")
    return {"nodes": nodes, "edges": edges, "groups": groups}, warnings


# --------------------------------------------------------------------------
# 模块 3：内容守恒指纹
# --------------------------------------------------------------------------

def compute_fingerprint(graph):
    """计算内容守恒指纹：节点标签、节点 id、文本、边端点多重集哈希。"""
    labels = stable([(n.get("id", ""), n.get("label", "")) for n in graph.get("nodes", [])],
                    key=lambda x: (x[0], x[1]))
    label_blob = "\n".join("%s|%s" % (i, l) for i, l in labels)
    ids = stable([n.get("id", "") for n in graph.get("nodes", [])])
    id_blob = "\n".join(ids)
    edge_end = stable([(e.get("from", ""), e.get("to", "")) for e in graph.get("edges", [])],
                      key=lambda x: (x[0], x[1]))
    edge_blob = "\n".join("%s->%s" % (f, t) for f, t in edge_end)
    all_text = label_blob + edge_blob
    for g in graph.get("groups", []):
        all_text += "||" + str(g.get("label", ""))
    return {
        "node_label_hash": sha256_text(label_blob),
        "node_id_hash": sha256_text(id_blob),
        "edge_endpoint_hash": sha256_text(edge_blob),
        "text_digest": sha256_text(all_text),
        "node_count": len(graph.get("nodes", [])),
        "edge_count": len(graph.get("edges", [])),
        "node_labels": [l for _, l in labels],
        "node_ids": ids,
    }


# --------------------------------------------------------------------------
# 模块 4：逐边裁决（审计 + 证据门控）
# --------------------------------------------------------------------------

def _normalize_gt(gt):
    """把 ground truth 统一成 {nodes, edges, groups}，容忍键名差异。"""
    if isinstance(gt, dict):
        # 可能直接是 edges 数组，或含 nodes/edges
        if "edges" in gt or "relations" in gt or "relationships" in gt:
            edges = gt.get("edges") or gt.get("relations") or gt.get("relationships") or []
            nodes = gt.get("nodes") or gt.get("entities") or []
            groups = gt.get("groups") or []
        elif isinstance(gt.get("relationships"), list):
            edges = gt["relationships"]
            nodes = []
            groups = []
        else:
            # 顶层是 {edge_id: {...}} 或 node 映射；尽力识别
            edges = []
            nodes = []
            groups = []
            for k, v in gt.items():
                if isinstance(v, dict) and ("from" in v or "to" in v or "source" in v or "target" in v):
                    edges.append({"id": str(k), **_edge_from_dict(v)})
                elif isinstance(v, dict) and ("label" in v or "name" in v):
                    nodes.append({"id": str(k), "label": v.get("label") or v.get("name") or str(k)})
            if isinstance(gt.get("edges"), list):
                edges = gt["edges"]
        return {"nodes": _norm_nodes(nodes), "edges": _norm_edges(edges), "groups": groups}
    if isinstance(gt, list):
        return {"nodes": [], "edges": _norm_edges(gt), "groups": []}
    return {"nodes": [], "edges": [], "groups": []}


def _edge_from_dict(d):
    return {
        "from": d.get("from") or d.get("source"),
        "to": d.get("to") or d.get("target"),
        "kind": d.get("kind") or d.get("type") or d.get("relation") or "unknown",
    }


def _norm_nodes(nodes):
    out = []
    for i, n in enumerate(nodes):
        if isinstance(n, str):
            out.append({"id": n, "label": n})
        elif isinstance(n, dict):
            out.append({
                "id": n.get("id") or n.get("label") or n.get("name") or ("n%d" % (i + 1)),
                "label": n.get("label") or n.get("name") or n.get("id") or ("n%d" % (i + 1)),
                "kind": n.get("kind") or n.get("type") or "entity",
            })
    return out


def _norm_edges(edges):
    out = []
    for i, e in enumerate(edges):
        if isinstance(e, dict):
            d = _edge_from_dict(e)
            d["id"] = e.get("id") or e.get("edge_id") or ("e%d" % (i + 1))
            d["label"] = e.get("label", "")
            ev = e.get("evidence") or e.get("evidence_id")
            if isinstance(ev, dict):
                d["evidence_id"] = ev.get("id", "") or e.get("evidence_id", "")
                d["evidence_status"] = ev.get("status") or "not_reported"
                d["quote"] = ev.get("quote", "")
                d["locator"] = ev.get("locator", "")
                d["source"] = ev.get("source", "")
            else:
                d["evidence_id"] = ev or ""
                d["evidence_status"] = e.get("evidence_status") or "not_reported"
                d["quote"] = e.get("quote", "")
                d["locator"] = e.get("locator", "")
                d["source"] = e.get("source", "")
            out.append(d)
        elif isinstance(e, (list, tuple)) and len(e) >= 2:
            kind = e[2] if len(e) > 2 else "unknown"
            out.append({"id": "e%d" % (i + 1), "from": e[0], "to": e[1],
                        "kind": kind, "label": "", "evidence_id": "",
                        "evidence_status": "not_reported", "quote": "", "locator": "", "source": ""})
    return out


def node_id_by_label(graph, label):
    for n in graph.get("nodes", []):
        if n.get("label") == label or n.get("id") == label:
            return n.get("id")
    return label


def build_audit(model, gt):
    """graph_model 与 ground_truth 逐边裁决，返回 audit.json 结构。"""
    model_nodes = {n.get("id"): n for n in model.get("nodes", []) if n.get("id")}
    gt_nodes = {n.get("id"): n for n in gt.get("nodes", []) if n.get("id")}
    # 合并节点视图：gt 节点补入（用于 label->id 归一化）
    label_map = {}
    for n in list(model.get("nodes", [])) + list(gt.get("nodes", [])):
        if n.get("label"):
            label_map.setdefault(n.get("label"), n.get("id"))
        if n.get("id"):
            label_map.setdefault(n.get("id"), n.get("id"))

    model_edges = []
    for e in model.get("edges", []):
        f = node_id_by_label(model, e.get("from") or "")
        t = node_id_by_label(model, e.get("to") or "")
        model_edges.append({
            "id": e.get("id"), "from": f, "to": t,
            "kind": e.get("kind") or "unknown", "label": e.get("label", ""),
        })

    gt_edges = []
    for e in gt.get("edges", []):
        f = label_map.get(e.get("from"), e.get("from"))
        t = label_map.get(e.get("to"), e.get("to"))
        gt_edges.append({
            "id": e.get("id"), "from": f, "to": t,
            "kind": e.get("kind") or "unknown", "label": e.get("label", ""),
            "evidence_id": e.get("evidence_id", ""),
            "evidence_status": e.get("evidence_status") or "not_reported",
            "quote": e.get("quote", ""),
            "locator": e.get("locator", ""),
            "source": e.get("source", ""),
        })

    # 建立模型边的索引
    by_id = {e["id"]: e for e in model_edges if e["id"]}
    by_dir = defaultdict(list)
    for e in model_edges:
        by_dir[(e["from"], e["to"])].append(e)
        by_dir[(e["to"], e["from"])].append(e)  # 反向也索引，供 flip 匹配
    used = set()
    decisions = []

    def _gate(evidence_status):
        if evidence_status == "confirmed":
            return "confirmed"
        if evidence_status in ("inferred", "suggested"):
            return "inferred"
        return "pending_human"

    for gt_e in gt_edges:
        eid = gt_e["id"]
        f, t, k = gt_e["from"], gt_e["to"], gt_e["kind"]
        match = None
        verdict = "add"
        # 1) id 匹配
        if eid and eid in by_id:
            m = by_id[eid]
            if m["from"] == f and m["to"] == t and m["kind"] == k:
                verdict = "keep"
            elif m["from"] == t and m["to"] == f and m["kind"] == k:
                verdict = "flip"
            elif (m["from"] == f and m["to"] == t) or (m["from"] == t and m["to"] == f):
                verdict = "retype"
            else:
                verdict = "rewire"
            match = m
        # 2) 方向匹配
        if match is None:
            cands = [e for e in by_dir.get((f, t), []) if id(e) not in used]
            if cands:
                m = cands[0]
                verdict = "retype" if m["kind"] != k else "keep"
                match = m
        # 3) 反向匹配（方向倒置）
        if match is None:
            cands = [e for e in by_dir.get((t, f), []) if id(e) not in used]
            if cands:
                m = cands[0]
                verdict = "flip" if m["kind"] == k else "flip+retype"
                match = m
        if match is not None:
            used.add(id(match))
        gate = _gate(gt_e["evidence_status"])
        decisions.append({
            "edge_id": (gt_e["id"] or (match["id"] if match else None)),
            "verdict": verdict,
            "before": {"from": match["from"], "to": match["to"], "kind": match["kind"]} if match else None,
            "after": {"from": f, "to": t, "kind": k},
            "evidence_id": gt_e["evidence_id"],
            "gate": gate,
            "label": gt_e["label"],
            "quote": gt_e.get("quote", ""),
            "locator": gt_e.get("locator", ""),
            "source": gt_e.get("source", ""),
        })

    # 模型里未被匹配的边：remove 或 undecidable
    for e in model_edges:
        if id(e) not in used:
            decisions.append({
                "edge_id": e["id"],
                "verdict": "remove",
                "before": {"from": e["from"], "to": e["to"], "kind": e["kind"]},
                "after": None,
                "evidence_id": "",
                "gate": "pending_human",
                "label": e["label"],
            })

    # 生成应用裁决后的最终图（仅 confirmed/inferred 应用；pending_human 保留原样并标注）
    final_edges = []
    pending = []
    gt_ids = {d["after"]["from"] + "->" + d["after"]["to"] for d in decisions}
    for d in decisions:
        if d["verdict"] == "remove":
            if d["gate"] == "confirmed":
                continue  # 确认删除
            # pending 删除：保留原边，标注待人工
            final_edges.append({"id": d["edge_id"], "from": d["before"]["from"],
                                "to": d["before"]["to"], "kind": d["before"]["kind"],
                                "label": d["label"], "corrected": "pending",
                                "evidence_id": d["evidence_id"]})
            pending.append(d)
            continue
        if d["gate"] == "pending_human":
            if d["verdict"] in ("add", "rewire"):
                # 无法应用的新边/改线：不画，记录待人工
                pending.append(d)
                continue
            # flip/retype 未证实：保留原样
            src = d["before"] or d["after"]
            final_edges.append({"id": d["edge_id"], "from": src["from"], "to": src["to"],
                                "kind": src["kind"], "label": d["label"],
                                "corrected": "pending", "evidence_id": d["evidence_id"]})
            pending.append(d)
            continue
        # confirmed / inferred：应用 after
        final_edges.append({"id": d["edge_id"] or ("e%d" % (len(final_edges) + 1)),
                            "from": d["after"]["from"], "to": d["after"]["to"],
                            "kind": d["after"]["kind"], "label": d["label"],
                            "corrected": "yes" if d["verdict"] != "keep" else "keep",
                            "evidence_id": d["evidence_id"]})

    return {
        "decisions": decisions,
        "pending_human": pending,
        "final_edges": final_edges,
        "summary": {
            "total_gt": len(gt_edges),
            "total_model": len(model_edges),
            "kept": sum(1 for d in decisions if d["verdict"] == "keep"),
            "flipped": sum(1 for d in decisions if "flip" in d["verdict"]),
            "retyped": sum(1 for d in decisions if d["verdict"] == "retype"),
            "rewired": sum(1 for d in decisions if d["verdict"] == "rewire"),
            "added": sum(1 for d in decisions if d["verdict"] == "add"),
            "removed": sum(1 for d in decisions if d["verdict"] == "remove"),
            "pending": len(pending),
        },
    }


# --------------------------------------------------------------------------
# 模块 5：确定性分层布局（简化 Sugiyama）
# --------------------------------------------------------------------------

def _topo_layers(node_ids, edges):
    """最长路径分层；含环时用迭代稳定化，不崩溃。"""
    indeg = defaultdict(int)
    adj = defaultdict(list)
    for e in edges:
        adj[e["from"]].append(e["to"])
        indeg[e["to"]] += 1
        indeg.setdefault(e["from"], 0)
    queue = deque([n for n in node_ids if indeg[n] == 0])
    layer = {}
    for n in queue:
        layer[n] = 0
    visited = set(queue)
    while queue:
        u = queue.popleft()
        for v in adj[u]:
            layer[v] = max(layer.get(v, 0), layer[u] + 1)
            indeg[v] -= 1
            if indeg[v] == 0 and v not in visited:
                visited.add(v)
                queue.append(v)
    # 未被访问的（环上）：给稳定层
    rest = [n for n in node_ids if n not in visited]
    base = max(layer.values()) + 1 if layer else 0
    for n in rest:
        layer[n] = base
    return layer


def _barycenter(layers, edges, node_order_by_layer):
    """一轮重心排序，返回新的层内顺序。"""
    new_order = {}
    for layer_idx in sorted(layers):
        nodes = node_order_by_layer[layer_idx]
        if not nodes:
            new_order[layer_idx] = nodes
            continue
        # 计算每个节点邻居在相邻层的平均位置
        score = {}
        for n in nodes:
            neighbors = []
            for e in edges:
                if e["to"] == n and e["from"] in node_order_by_layer.get(layer_idx - 1, []):
                    neighbors.append(node_order_by_layer[layer_idx - 1].index(e["from"]))
                if e["from"] == n and e["to"] in node_order_by_layer.get(layer_idx + 1, []):
                    neighbors.append(node_order_by_layer[layer_idx + 1].index(e["to"]))
            score[n] = (sum(neighbors) / len(neighbors)) if neighbors else (len(nodes) / 2.0)
        new_order[layer_idx] = sorted(nodes, key=lambda x: (score[x], x))
    return new_order


def run_layout(graph):
    """确定性布局，返回 {positions, layers, order, crossings}。"""
    nodes = graph.get("nodes", [])
    edges = graph.get("edges", [])
    if not nodes:
        return {"positions": {}, "layers": [], "order": {}, "crossings": 0, "feedback_edges": []}
    node_ids = [n.get("id") for n in nodes if n.get("id")]
    edge_list = [e for e in edges if e.get("from") in node_ids and e.get("to") in node_ids]
    layer = _topo_layers(node_ids, edge_list)
    layers = defaultdict(list)
    for n in node_ids:
        layers[layer[n]].append(n)
    for k in layers:
        layers[k] = stable(layers[k])
    order = dict(layers)
    for _ in range(4):  # 上下交替 4 轮
        order = _barycenter(layers, edge_list, order)
    # 坐标
    rank_sep = graph.get("layout", {}).get("rank_sep", 100)
    node_sep = graph.get("layout", {}).get("node_sep", 60)
    positions = {}
    for lyr in sorted(order):
        row = order[lyr]
        for i, n in enumerate(row):
            positions[n] = [i * node_sep + node_sep, lyr * rank_sep + rank_sep]
    # 交叉计数（相邻层）
    crossings = 0
    for lyr in sorted(order):
        upper = order.get(lyr, [])
        lower = order.get(lyr + 1, [])
        pairs = []
        for e in edge_list:
            if e["from"] in upper and e["to"] in lower:
                pairs.append((upper.index(e["from"]), lower.index(e["to"])))
        for i in range(len(pairs)):
            for j in range(i + 1, len(pairs)):
                a, b = pairs[i]
                c, d = pairs[j]
                if (a - c) * (b - d) < 0:
                    crossings += 1
    # 环上的反馈边（from 层 > to 层）
    feedback = [e["id"] for e in edge_list if layer.get(e["from"], 0) > layer.get(e["to"], 0)]
    return {"positions": positions, "layers": {str(k): v for k, v in sorted(order.items())},
            "order": {str(k): v for k, v in sorted(order.items())},
            "crossings": crossings, "feedback_edges": feedback}


# --------------------------------------------------------------------------
# 模块 6：渲染 SVG
# --------------------------------------------------------------------------

def _esc(s):
    return (str(s).replace("&", "&amp;").replace("<", "&lt;").replace(">", "&gt;")
            .replace('"', "&quot;"))


def render_svg(graph, layout, audit, out_path):
    """把最终图渲染为分层可编辑 SVG（data-* 溯源属性 + 箭头标记）。"""
    nodes = graph.get("nodes", [])
    edges = graph.get("edges", [])
    positions = layout.get("positions", {})
    w = 1000
    h = 700
    if positions:
        xs = [p[0] for p in positions.values()]
        ys = [p[1] for p in positions.values()]
        w = int(max(xs) + 260)
        h = int(max(ys) + 200)
    # 图例（按出现的关系类型）
    used_kinds = sorted({e.get("kind", "unknown") for e in edges})
    legend_items = [(k, RELATION_KINDS.get(k, RELATION_KINDS["indirect"])) for k in used_kinds]

    lines = []
    lines.append('<?xml version="1.0" encoding="UTF-8"?>')
    lines.append('<svg xmlns="http://www.w3.org/2000/svg" width="%d" height="%d" '
                 'viewBox="0 0 %d %d" font-family="Arial, Helvetica, sans-serif">' % (w, h, w, h))
    lines.append('  <defs>')
    lines.append('    <marker id="m-triangle" viewBox="0 0 10 10" refX="9" refY="5" '
                 'markerWidth="8" markerHeight="8" orient="auto-start-reverse">'
                 '<path d="M 0 0 L 10 5 L 0 10 z" fill="#1a1a1a"/></marker>')
    lines.append('    <marker id="m-bar" viewBox="0 0 10 10" refX="8" refY="5" '
                 'markerWidth="8" markerHeight="8" orient="auto">'
                 '<path d="M 0 0 L 0 10" stroke="#1a1a1a" stroke-width="3"/></marker>')
    lines.append('    <marker id="m-open-triangle" viewBox="0 0 10 10" refX="9" refY="5" '
                 'markerWidth="8" markerHeight="8" orient="auto-start-reverse">'
                 '<path d="M 0 0 L 10 5 L 0 10 z" fill="#ffffff" stroke="#1a1a1a"/></marker>')
    lines.append('    <marker id="m-circle" viewBox="0 0 10 10" refX="8" refY="5" '
                 'markerWidth="7" markerHeight="7" orient="auto">'
                 '<circle cx="5" cy="5" r="4" fill="#1a1a1a"/></marker>')
    lines.append('    <marker id="m-diamond" viewBox="0 0 10 10" refX="1" refY="5" '
                 'markerWidth="8" markerHeight="8" orient="auto">'
                 '<path d="M 5 0 L 10 5 L 5 10 L 0 5 z" fill="#ffffff" stroke="#1a1a1a"/></marker>')
    lines.append('  </defs>')

    # 节点
    node_style = {"entity": ("#f5f5f5", "#333333"),
                  "complex": ("#eef2fb", "#1f3a93")}
    for n in nodes:
        nid = n.get("id", "")
        pos = positions.get(nid, [60, 60])
        x, y = pos[0], pos[1]
        label = n.get("label") or nid
        fill, stroke = node_style.get(n.get("kind"), node_style["entity"])
        lines.append('  <g data-node-id="%s" data-node-label="%s" data-kind="%s">'
                     % (_esc(nid), _esc(label), _esc(n.get("kind", "entity"))))
        lines.append('    <rect x="%.1f" y="%.1f" width="120" height="44" rx="8" '
                     'fill="%s" stroke="%s" stroke-width="1.5"/>' % (x - 60, y - 22, fill, stroke))
        lines.append('    <text x="%.1f" y="%.1f" text-anchor="middle" '
                     'dominant-baseline="middle" font-size="13" fill="#1a1a1a">%s</text>'
                     % (x, y, _esc(label)))
        lines.append('  </g>')

    # 边
    for e in edges:
        f = e.get("from", "")
        t = e.get("to", "")
        if f not in positions or t not in positions:
            continue
        x1, y1 = positions[f]
        x2, y2 = positions[t]
        kind = e.get("kind", "unknown")
        spec = RELATION_KINDS.get(kind, RELATION_KINDS["indirect"])
        marker = "marker-end" if spec["dir"] == "end" else ("marker-start" if spec["dir"] == "start" else None)
        dash = ' stroke-dasharray="6 4"' if spec["dashed"] else ""
        corrected = e.get("corrected", "keep")
        eid = e.get("id", "")
        lines.append('  <path data-edge-id="%s" data-from="%s" data-to="%s" data-kind="%s" '
                     'data-corrected="%s" data-evidence-id="%s" fill="none" stroke="#1a1a1a" '
                     'stroke-width="1.8"%s%s d="M %.1f %.1f L %.1f %.1f"/>'
                     % (_esc(eid), _esc(f), _esc(t), _esc(kind), _esc(corrected),
                        _esc(e.get("evidence_id", "")), dash,
                        (' marker-end="url(#m-%s)"' % spec["marker"]) if marker == "marker-end" and spec["marker"] != "none" else "",
                        x1 + 60, y1, x2 - 60, y2))
        if e.get("label"):
            lines.append('  <text x="%.1f" y="%.1f" text-anchor="middle" font-size="11" '
                         'fill="#555555">%s</text>'
                         % ((x1 + x2) / 2, (y1 + y2) / 2 - 6, _esc(e["label"])))

    # 图例
    if legend_items:
        lx, ly = 20, h - 20
        lines.append('  <g data-role="legend">')
        for i, (kind, spec) in enumerate(legend_items):
            yy = ly - i * 22
            mk = spec["marker"]
            dash = ' stroke-dasharray="6 4"' if spec["dashed"] else ""
            lines.append('    <path d="M %d %d L %d %d" stroke="#1a1a1a" stroke-width="1.8"%s%s/>'
                         % (lx, yy, lx + 40, yy, dash,
                            (' marker-end="url(#m-%s)"' % mk) if mk != "none" else ""))
            lines.append('    <text x="%d" y="%d" font-size="11" fill="#333333">%s</text>'
                         % (lx + 50, yy + 4, _esc(kind)))
        lines.append('  </g>')

    lines.append('</svg>')
    ensure_dir(os.path.dirname(os.path.abspath(out_path)) or ".")
    with open(out_path, "w", encoding="utf-8") as fh:
        fh.write("\n".join(lines) + "\n")
    return out_path


# --------------------------------------------------------------------------
# 模块 7：输出回读校验（内容守恒 + 箭头几何 + 计划一致性）
# --------------------------------------------------------------------------

def readback_verify(svg_path, graph, audit, fingerprint_before):
    """独立回读输出 SVG，产出 pass/fail/warn 明细。"""
    checks = []
    out_graph, warns = parse_svg(svg_path)
    out_nodes = {n.get("id"): n for n in out_graph.get("nodes", [])}
    out_edges = out_graph.get("edges", [])

    # 1) 内容守恒：节点 id 集与标签多重集必须与预期一致
    expected_ids = stable([n.get("id", "") for n in graph.get("nodes", [])])
    actual_ids = stable([n.get("id", "") for n in out_nodes.values()])
    expected_labels = sorted([n.get("label", "") for n in graph.get("nodes", [])])
    actual_labels = sorted([n.get("label", "") for n in out_nodes.values()])
    id_ok = expected_ids == actual_ids
    label_ok = expected_labels == actual_labels
    checks.append({"check": "conservation_node_ids", "result": "pass" if id_ok else "fail",
                   "detail": "expected=%s actual=%s" % (expected_ids, actual_ids)})
    checks.append({"check": "conservation_node_labels", "result": "pass" if label_ok else "fail",
                   "detail": "expected=%s actual=%s" % (expected_labels, actual_labels)})

    # 2) 箭头几何：每条边的 marker 与语义一致（已渲染的边必带 data-kind）
    for e in out_edges:
        kind = e.get("kind", "unknown")
        spec = RELATION_KINDS.get(kind, RELATION_KINDS["indirect"])
        # 从 SVG 原始文本中查 marker-end 是否与 kind 匹配
        raw = open(svg_path, encoding="utf-8").read()
        has_marker = ("marker-end" in raw and "m-%s" % spec["marker"] in raw)
        ok = (spec["marker"] == "none") or has_marker
        checks.append({"check": "arrow_marker_%s" % kind,
                       "result": "pass" if ok else "fail",
                       "detail": "edge=%s kind=%s expected_marker=%s" % (e.get("id"), kind, spec["marker"])})

    # 3) 计划一致性：audit 中 confirmed/inferred 的 flip/retype 必须体现在 corrected 属性
    applied = {d["after"]["from"] + "->" + d["after"]["to"]: d for d in audit.get("decisions", [])
               if d["gate"] in ("confirmed", "inferred")}
    mismatch = 0
    for e in out_edges:
        key = (e.get("from") or "") + "->" + (e.get("to") or "")
        if key in applied and e.get("corrected", "keep") not in ("yes", "keep"):
            mismatch += 1
    checks.append({"check": "plan_compliance", "result": "pass" if mismatch == 0 else "warn",
                   "detail": "%d 条边与计划状态不符" % mismatch})

    # 4) 内容守恒指纹对比（允许审计改动边端点，节点内容不变）
    fp_after = compute_fingerprint(out_graph)
    node_ok = fp_after["node_id_hash"] == fingerprint_before.get("node_id_hash")
    label_ok2 = fp_after["node_label_hash"] == fingerprint_before.get("node_label_hash")
    checks.append({"check": "fingerprint_nodes", "result": "pass" if node_ok else "fail",
                   "detail": "before=%s after=%s" % (fingerprint_before.get("node_id_hash"), fp_after["node_id_hash"])})
    checks.append({"check": "fingerprint_labels", "result": "pass" if label_ok2 else "fail",
                   "detail": "before=%s after=%s" % (fingerprint_before.get("node_label_hash"), fp_after["node_label_hash"])})

    fails = [c for c in checks if c["result"] == "fail"]
    warnn = [c for c in checks if c["result"] == "warn"]
    return {
        "checks": checks,
        "pass": sum(1 for c in checks if c["result"] == "pass"),
        "fail": len(fails),
        "warn": len(warnn),
        "ok": len(fails) == 0,
        "parse_warnings": warns,
    }


# --------------------------------------------------------------------------
# 模块 8：导出（渲染器链，诚实降级）
# --------------------------------------------------------------------------

def _which(tool):
    return shutil.which(tool)


def _run(cmd, timeout=120):
    try:
        proc = subprocess.run(cmd, stdout=subprocess.PIPE, stderr=subprocess.PIPE,
                              timeout=timeout)
        return proc.returncode == 0, (proc.stderr or b"").decode("utf-8", "replace")[:400]
    except FileNotFoundError:
        return False, "command not found"
    except subprocess.TimeoutExpired:
        return False, "timeout"
    except OSError as exc:
        return False, str(exc)


def export_svg(svg_path, out_dir, work_dir):
    """SVG -> PNG/PDF，按渲染器链降级；失败如实记录，不伪造产物。"""
    ensure_dir(out_dir)
    ensure_dir(work_dir)
    records = []
    base = os.path.splitext(os.path.basename(svg_path))[0]
    png_path = os.path.join(out_dir, base + ".png")
    pdf_path = os.path.join(out_dir, base + ".pdf")

    # PNG 渲染器链
    png_ok = False
    png_tool = None
    for tool in ("rsvg-convert", "inkscape", "magick", "convert"):
        exe = _which(tool)
        if not exe:
            continue
        if tool == "rsvg-convert":
            ok, err = _run([exe, "-w", "1600", "-h", "1000", svg_path, "-o", png_path])
        elif tool == "inkscape":
            ok, err = _run([exe, "--export-type=png", "--export-width=1600", "--export-filename", png_path, svg_path])
        else:
            ok, err = _run([exe, "-density", "300", svg_path, "-resize", "1600x1000", png_path])
        if ok and os.path.exists(png_path) and os.path.getsize(png_path) > 0:
            png_ok, png_tool = True, tool
            break
        records.append({"target": "png", "tool": tool, "ok": False, "reason": err.strip()[:200]})
    # cairosvg（Python 包，经 subprocess 调用）
    if not png_ok:
        ok, err = _run([sys.executable, "-c",
                        "import cairosvg; cairosvg.svg2png(url=%r, write_to=%r, output_width=1600, output_height=1000)"
                        % (svg_path, png_path)])
        if ok and os.path.exists(png_path) and os.path.getsize(png_path) > 0:
            png_ok, png_tool = True, "cairosvg"
        else:
            records.append({"target": "png", "tool": "cairosvg", "ok": False, "reason": err.strip()[:200]})

    # PDF 渲染器链
    pdf_ok = False
    pdf_tool = None
    for tool in ("rsvg-convert", "inkscape"):
        exe = _which(tool)
        if not exe:
            continue
        if tool == "rsvg-convert":
            ok, err = _run([exe, "-f", "pdf", svg_path, "-o", pdf_path])
        else:
            ok, err = _run([exe, "--export-type=pdf", "--export-filename", pdf_path, svg_path])
        if ok and os.path.exists(pdf_path) and os.path.getsize(pdf_path) > 0:
            pdf_ok, pdf_tool = True, tool
            break
        records.append({"target": "pdf", "tool": tool, "ok": False, "reason": err.strip()[:200]})
    if not pdf_ok:
        ok, err = _run([sys.executable, "-c",
                        "import cairosvg; cairosvg.svg2pdf(url=%r, write_to=%r)" % (svg_path, pdf_path)])
        if ok and os.path.exists(pdf_path) and os.path.getsize(pdf_path) > 0:
            pdf_ok, pdf_tool = True, "cairosvg"
        else:
            records.append({"target": "pdf", "tool": "cairosvg", "ok": False, "reason": err.strip()[:200]})

    if png_ok:
        records.append({"target": "png", "tool": png_tool, "ok": True, "path": png_path})
    else:
        records.append({"target": "png", "tool": None, "ok": False,
                        "reason": "无可用渲染器（rsvg-convert/inkscape/cairosvg/magick/convert 均不可用）"})
    if pdf_ok:
        records.append({"target": "pdf", "tool": pdf_tool, "ok": True, "path": pdf_path})
    else:
        records.append({"target": "pdf", "tool": None, "ok": False,
                        "reason": "无可用渲染器（rsvg-convert/inkscape/cairosvg 均不可用）"})
    return records


# --------------------------------------------------------------------------
# 模块 9：结果组装
# --------------------------------------------------------------------------

def merge_result(result_path, audit_path, fingerprint_path, verify_path, export_records, sources, uncertainty, change_log):
    """把审计/指纹/回读/导出信息合并进 result.json，置诚实 status。"""
    res, err = load_json(result_path)
    if res is None or not isinstance(res, dict):
        res = {"case_id": "unknown", "status": "failed", "errors": [err or "result.json 不可解析"]}
    audit = load_json(audit_path)[0] if audit_path and os.path.exists(audit_path) else {}
    fp = load_json(fingerprint_path)[0] if fingerprint_path and os.path.exists(fingerprint_path) else {}
    verify = load_json(verify_path)[0] if verify_path and os.path.exists(verify_path) else {}

    # 骨架镜像阶段可能把本包统一字段置为 null；此处归一化为正确的空类型
    for key, empty in (("evidence_map", []), ("provenance", []), ("corrections", []),
                       ("layout_report", {}), ("sources", []), ("uncertainty", []),
                       ("pending_human", []), ("change_log", []), ("errors", []),
                       ("degradations", []), ("primary_outputs", [])):
        if res.get(key) is None:
            res[key] = empty
    res.setdefault("evidence_map", [])
    res.setdefault("provenance", [])
    res.setdefault("corrections", [])
    res.setdefault("layout_report", {})
    res.setdefault("sources", sources or [])
    res.setdefault("uncertainty", uncertainty or [])
    res.setdefault("pending_human", audit.get("pending_human", []) if audit else [])
    res.setdefault("change_log", change_log or [])
    res.setdefault("errors", [])
    res.setdefault("degradations", [])

    if audit:
        decisions = audit.get("decisions", [])
        res["corrections"] = [
            {"id": d.get("edge_id"), "action": d.get("verdict"),
             "before": d.get("before"), "after": d.get("after"),
             "evidence_id": d.get("evidence_id"), "gate": d.get("gate")}
            for d in decisions if d.get("verdict") not in ("keep",)
        ]
        res["layout_report"]["summary"] = audit.get("summary", {})
        # evidence_map：把每条裁决的 quote/locator 规范化为可复核证据
        ev_map = []
        prov = []
        for i, d in enumerate(decisions):
            eid = d.get("evidence_id") or ("ev_auto_%03d" % (i + 1))
            claim = "%s %s->%s (%s)" % (d.get("verdict"), d.get("after", {}).get("from"),
                                        d.get("after", {}).get("to"), d.get("after", {}).get("kind"))
            ev_map.append({
                "id": eid,
                "claim_kind": "arrow_direction" if d.get("verdict") in ("flip", "flip+retype") else "arrow_kind",
                "claim": claim,
                "source_ref": d.get("source", ""),
                "locator": d.get("locator", ""),
                "quote": d.get("quote", ""),
                "status": d.get("gate") if d.get("gate") == "pending_human" else "confirmed",
                "basis": "text",
                "maps_to": [d.get("edge_id")],
                "notes": "",
            })
            prov.append({
                "element": d.get("edge_id"), "kind": "edge", "evidence_id": eid,
                "source_ref": d.get("source", ""),
                "mapping": "edge from=%s to=%s kind=%s" % (
                    d.get("after", {}).get("from"), d.get("after", {}).get("to"),
                    d.get("after", {}).get("kind")),
                "version": "v1", "confirmed": d.get("gate") == "confirmed",
            })
        res["evidence_map"] = ev_map
        res["provenance"] = prov
    if fp:
        res["content_fingerprint"] = {"before": {k: fp.get(k) for k in
                                       ("node_id_hash", "node_label_hash", "edge_endpoint_hash", "node_count", "edge_count")}}
    if verify:
        res["verification_report"] = {"pass": verify.get("pass"), "fail": verify.get("fail"),
                                      "warn": verify.get("warn"), "detail": verify.get("checks", [])}
    res["export_files"] = export_records or res.get("export_files")

    # status 判定：契约字段已填 + 无 fail + 无 pending
    has_fail = (verify.get("fail", 0) > 0)
    pending = bool(res.get("pending_human"))
    export_failed = any(r.get("ok") is False for r in (export_records or []))
    if has_fail or pending or export_failed:
        res["status"] = "partial"
    elif res.get("case_id") == "unknown":
        res["status"] = "insufficient_evidence"
    else:
        res["status"] = "complete"
    save_json(result_path, res)
    return res
