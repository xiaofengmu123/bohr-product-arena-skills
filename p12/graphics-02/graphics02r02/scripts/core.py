#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""core.py — relation-arrow-fixer 核心实现（纯 Python 标准库，无第三方依赖）。

职责划分：脚本只做「确定性工程」，语义判断由调用本 Skill 的 Agent 完成。
  1. 输入发现与 output_contract 原样回填（scaffold / extract）
  2. SVG 图元解析：节点 / 边 / 箭头类型 / 坐标 / viewBox（extract）
  3. 关系真值抽取与箭头校正计划（extract）
  4. 箭头方向反转、箭头类型改写、版面层次重排（render）
  5. SVG → PNG / PDF 导出（export，外部渲染器经 subprocess 调用）
  6. 契约与产物自检（validate）
  7. 证据 / provenance 合并进 result.json（merge）

所有写盘均为「临时文件 + os.replace」原子写；同一输入重复运行结果一致（确定性布局）。
"""
import csv
import io
import json
import os
import re
import subprocess
import sys
import tempfile
import xml.etree.ElementTree as ET
from collections import deque
from datetime import datetime, timezone
from xml.sax.saxutils import escape as xml_escape

SVG_NS = "http://www.w3.org/2000/svg"

MATERIAL_EXTS = (".svg", ".png", ".jpg", ".jpeg", ".pdf", ".csv", ".tsv",
                 ".txt", ".json", ".md", ".graphml", ".dot", ".gv")

# 箭头类型别名归一化：抑制关系不能画成激活箭头，方向不能倒置。
ARROW_ALIASES = {
    "activation": "activation", "act": "activation", "activates": "activation",
    "arrow": "activation", "promote": "activation", "促进": "activation",
    "激活": "activation", "上调": "activation", "up": "activation",
    "->": "activation", "→": "activation",
    "inhibition": "inhibition", "inhibit": "inhibition", "inhibits": "inhibition",
    "bar": "inhibition", "block": "inhibition", "blockade": "inhibition",
    "suppress": "inhibition", "抑制": "inhibition", "下调": "inhibition",
    "down": "inhibition", "-|": "inhibition", "⊣": "inhibition", "tbar": "inhibition",
    "plain": "plain", "binding": "plain", "line": "plain", "link": "plain",
    "结合": "plain", "无箭头": "plain", "none": "plain",
}


# --------------------------------------------------------------------------
# 基础工具
# --------------------------------------------------------------------------
def now_iso():
    return datetime.now(timezone.utc).isoformat().replace("+00:00", "Z")


def load_json(path, default=None):
    """读取 JSON，容错 BOM / 坏编码 / 坏 JSON。"""
    try:
        with open(path, "rb") as f:
            raw = f.read()
    except OSError:
        return default
    if not raw:
        return default
    for enc in ("utf-8-sig", "utf-8", "gb18030", "latin-1"):
        try:
            text = raw.decode(enc)
            break
        except UnicodeDecodeError:
            continue
    else:
        return default
    for candidate in (text, text.lstrip("\ufeff").rstrip()):
        try:
            return json.loads(candidate)
        except (json.JSONDecodeError, ValueError):
            continue
    return default


def read_text(path, default=""):
    try:
        with open(path, "rb") as f:
            raw = f.read()
    except OSError:
        return default
    for enc in ("utf-8-sig", "utf-8", "gb18030", "latin-1"):
        try:
            return raw.decode(enc)
        except UnicodeDecodeError:
            continue
    return default


def save_json(path, obj):
    """原子写 JSON：中途崩溃不会留下半截文件。"""
    d = os.path.dirname(os.path.abspath(path))
    os.makedirs(d, exist_ok=True)
    fd, tmp = tempfile.mkstemp(prefix=".tmp-", suffix=".json", dir=d)
    try:
        with os.fdopen(fd, "w", encoding="utf-8") as f:
            json.dump(obj, f, ensure_ascii=False, indent=2)
            f.write("\n")
        os.replace(tmp, path)
    except BaseException:
        try:
            os.unlink(tmp)
        except OSError:
            pass
        raise


def record_stage(work_dir, stage, detail=""):
    """向 /app/work/state.json 追加阶段时间戳（早落盘/可续跑的可审计凭证）。"""
    path = os.path.join(work_dir, "state.json")
    st = load_json(path, {})
    st.setdefault("stages", {})
    st["stages"][stage] = {"time": now_iso(), "detail": detail}
    st["updated_at"] = now_iso()
    save_json(path, st)
    return st


def _tag(el):
    return el.tag.rsplit("}", 1)[-1] if "}" in el.tag else el.tag


def _num(s):
    try:
        return float(s)
    except (TypeError, ValueError):
        return 0.0


def _norm(s):
    return re.sub(r"[\s\-_()（）·,，:：]", "", str(s or "")).lower()


def _clean_text(t):
    return re.sub(r"\s+", " ", t or "").strip()


# --------------------------------------------------------------------------
# 输入发现与 case 扫描
# --------------------------------------------------------------------------
def discover_inputs(input_dir):
    case_path = task_path = None
    materials = []
    warnings = []
    if not os.path.isdir(input_dir):
        warnings.append("输入目录不存在: %s" % input_dir)
        return case_path, task_path, materials, warnings
    try:
        names = sorted(os.listdir(input_dir))
    except OSError as e:
        warnings.append("无法列出输入目录: %s" % e)
        return case_path, task_path, materials, warnings
    for name in names:
        p = os.path.join(input_dir, name)
        if os.path.isdir(p):
            continue
        low = name.lower()
        if low == "case.json":
            case_path = p
        elif low == "task.md":
            task_path = p
        elif low.startswith((".", "_")) or low.startswith("result"):
            continue
        elif low.endswith(MATERIAL_EXTS):
            materials.append(p)
    if case_path is None:
        warnings.append("未找到 /input/case.json")
    if task_path is None:
        warnings.append("未找到 /input/task.md")
    return case_path, task_path, materials, warnings


def _find_contract(data):
    """在 case.json 中定位 output_contract（键名可能有差异）。"""
    if not isinstance(data, dict):
        return {}
    for key in ("output_contract", "outputs", "output", "contract", "expected_outputs"):
        v = data.get(key)
        if isinstance(v, dict) and v:
            return v
    for key in ("task", "spec", "config", "params"):
        v = data.get(key)
        if isinstance(v, dict):
            c = _find_contract(v)
            if c:
                return c
    return {}


def scan_case(case_path, task_path):
    summary = {"case_id": "unknown", "output_contract": {}, "case_data": {},
               "task_text": "", "case_keys": []}
    if case_path and os.path.exists(case_path):
        data = load_json(case_path, {})
        summary["case_data"] = data if isinstance(data, dict) else {}
        d = summary["case_data"]
        summary["case_id"] = (d.get("case_id") or d.get("id")
                              or d.get("challenge_id") or "unknown")
        summary["output_contract"] = _find_contract(d)
        summary["case_keys"] = sorted(d.keys())
    if task_path and os.path.exists(task_path):
        summary["task_text"] = read_text(task_path, "")
    return summary


def _contract_default(v):
    if isinstance(v, list):
        return []
    if isinstance(v, dict):
        return {}
    if isinstance(v, bool):
        return False
    if isinstance(v, (int, float)):
        return v
    return ""


def make_skeleton(summary, started_at=None):
    started_at = started_at or now_iso()
    contract = summary.get("output_contract") or {}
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
        "change_log": [{
            "time": started_at, "action": "scaffold",
            "detail": "已写入 partial 骨架；output_contract 字段原样回填占位，待抽取/渲染阶段增量填充",
        }],
        "runtime": {"started_at": started_at, "stages": {},
                    "case_keys": sorted(contract.keys())},
    }
    for k, v in contract.items():
        if k not in res:
            res[k] = _contract_default(v)
    return res


# --------------------------------------------------------------------------
# SVG 解析
# --------------------------------------------------------------------------
def shape_anchor(el):
    t = _tag(el)
    if t == "rect":
        return _num(el.get("x")) + _num(el.get("width")) / 2.0, \
               _num(el.get("y")) + _num(el.get("height")) / 2.0
    if t == "circle":
        return _num(el.get("cx")), _num(el.get("cy"))
    if t == "ellipse":
        return _num(el.get("cx")), _num(el.get("cy"))
    if t == "polygon":
        pts = re.findall(r"[-+]?\d*\.?\d+(?:[eE][-+]?\d+)?", el.get("points") or "")
        if len(pts) >= 4:
            xs = [float(x) for x in pts[0::2]]
            ys = [float(y) for y in pts[1::2]]
            return sum(xs) / len(xs), sum(ys) / len(ys)
        return 0.0, 0.0
    if t == "path":
        d = el.get("d", "")
        pts = _path_endpoints(d)
        return pts[0] if pts else (0.0, 0.0)
    return _num(el.get("x")), _num(el.get("y"))


def _path_tokens(d):
    return re.findall(r"[MmZzLlHhVvCcSsQqTtAa]|[-+]?\d*\.?\d+(?:[eE][-+]?\d+)?", d or "")


def _path_endpoints(d):
    """返回路径的 (起点, 终点)。支持 M/L/H/V/C/Q/Z 的常见组合。"""
    tokens = _path_tokens(d)
    if not tokens:
        return None
    start = end = None
    sub_start = (0.0, 0.0)
    cur = [0.0, 0.0]
    i, n = 0, len(tokens)
    while i < n:
        tok = tokens[i]
        if not re.fullmatch(r"[MmZzLlHhVvCcSsQqTtAa]", tok):
            i += 1
            continue
        cmd, i = tok, i + 1
        nums = []
        while i < n and not re.fullmatch(r"[MmZzLlHhVvCcSsQqTtAa]", tokens[i]):
            nums.append(float(tokens[i]))
            i += 1
        if cmd == "M":
            if len(nums) >= 2:
                cur = [nums[0], nums[1]]
                start = end = tuple(cur)
                sub_start = tuple(cur)
                for j in range(2, len(nums) - 1, 2):
                    end = (nums[j], nums[j + 1])
        elif cmd == "m":
            if len(nums) >= 2:
                cur = [cur[0] + nums[0], cur[1] + nums[1]]
                start = end = tuple(cur)
                sub_start = tuple(cur)
                for j in range(2, len(nums) - 1, 2):
                    end = (cur[0] + nums[j], cur[1] + nums[j + 1])
        elif cmd == "L":
            for j in range(0, len(nums) - 1, 2):
                end = (nums[j], nums[j + 1])
        elif cmd == "l":
            for j in range(0, len(nums) - 1, 2):
                end = (cur[0] + nums[j], cur[1] + nums[j + 1])
        elif cmd == "H":
            for x in nums:
                end = (x, cur[1])
        elif cmd == "h":
            for x in nums:
                end = (cur[0] + x, cur[1])
        elif cmd == "V":
            for y in nums:
                end = (cur[0], y)
        elif cmd == "v":
            for y in nums:
                end = (cur[0], cur[1] + y)
        elif cmd == "C":
            for j in range(0, len(nums) - 5, 6):
                end = (nums[j + 4], nums[j + 5])
        elif cmd == "c":
            for j in range(0, len(nums) - 5, 6):
                end = (cur[0] + nums[j + 4], cur[1] + nums[j + 5])
        elif cmd == "Q":
            for j in range(0, len(nums) - 3, 4):
                end = (nums[j + 2], nums[j + 3])
        elif cmd == "q":
            for j in range(0, len(nums) - 3, 4):
                end = (cur[0] + nums[j + 2], cur[1] + nums[j + 3])
        elif cmd in ("Z", "z"):
            end = sub_start
    if start is None:
        return None
    return (tuple(start), tuple(end))


def _classify_marker(marker_ref, markers):
    if not marker_ref:
        return "plain"
    mid = (marker_ref or "").strip().replace("url(", "").replace(")", "").lstrip("#")
    name = (mid or "").lower()
    if any(k in name for k in ("arrow", "tri", "end", "act", "point")):
        return "activation"
    if any(k in name for k in ("bar", "inh", "block", "flat", "tbar", "neg")):
        return "inhibition"
    if any(k in name for k in ("dot", "circle", "round", "bind")):
        return "plain"
    m = markers.get(mid)
    if m is not None:
        inner = "".join(ET.tostring(c, encoding="unicode") for c in m.iter()).lower()
        if "z" in inner and "fill" in inner:
            return "activation"
        if "rect" in inner or ("line" in inner and "path" not in inner):
            return "inhibition"
    return "activation"


def _nearest_node_id(p, nodes):
    best, best_id = None, None
    for nd in nodes:
        dd = (nd["x"] - p[0]) ** 2 + (nd["y"] - p[1]) ** 2
        if best is None or dd < best:
            best, best_id = dd, nd["id"]
    return best_id


def parse_svg_graph(svg_path):
    """把 SVG 解析成图模型 {nodes, edges, markers, viewbox, ok, warnings}。

    edges 中每个元素保留 `el`（ElementTree 引用），供 render 直接改写。
    """
    out = {"nodes": [], "edges": [], "markers": {}, "viewbox": None,
           "ok": False, "warnings": []}
    try:
        tree = ET.parse(svg_path)
        root = tree.getroot()
    except Exception as e:
        out["warnings"].append("SVG 解析失败: %s" % e)
        return out
    out["tree"] = tree
    out["ok"] = True
    out["viewbox"] = root.get("viewBox") or root.get("viewbox")

    markers = {}
    for el in root.iter():
        if _tag(el) == "marker":
            mid = el.get("id")
            if mid:
                markers[mid] = el
    out["markers"] = markers

    # 跳过 <defs>/<marker> 内部的元素（标记定义不是图元）
    skip = set()
    for el in root.iter():
        if _tag(el) in ("defs", "marker"):
            for d in el.iter():
                skip.add(id(d))

    shapes = []
    for el in root.iter():
        t = _tag(el)
        if id(el) in skip:
            continue
        if t in ("rect", "circle", "ellipse", "polygon", "path") and el.get("id"):
            x, y = shape_anchor(el)
            shapes.append({"el": el, "kind": t, "x": x, "y": y})

    texts = []
    for el in root.iter():
        if id(el) in skip:
            continue
        if _tag(el) == "text":
            txt = _clean_text("".join(el.itertext()))
            if txt:
                texts.append({"el": el, "text": txt, "x": _num(el.get("x")),
                              "y": _num(el.get("y"))})

    nodes = []
    used_labels = set()
    for si, sh in enumerate(shapes):
        nid = sh["el"].get("id")
        label = ""
        best = None
        best_el = None
        for t in texts:
            dd = abs(t["x"] - sh["x"]) + abs(t["y"] - sh["y"])
            if best is None or dd < best:
                best, label, best_el = dd, t["text"], t["el"]
        if not label:
            label = nid
        if label in used_labels:
            label = "%s_%d" % (label, si)
        used_labels.add(label)
        nodes.append({"id": nid, "label": label, "kind": sh["kind"],
                      "x": sh["x"], "y": sh["y"], "el": sh["el"], "text_el": best_el})
    # 无形状只有文字的图：文字自身视为节点
    if not nodes:
        for t in texts:
            nodes.append({"id": "node_%d" % len(nodes), "label": t["text"],
                          "kind": "text", "x": t["x"], "y": t["y"],
                          "el": None, "text_el": t["el"]})
    out["nodes"] = nodes

    edges = []
    ecount = 0
    for el in root.iter():
        if id(el) in skip:
            continue
        t = _tag(el)
        if t == "line":
            p1 = (_num(el.get("x1")), _num(el.get("y1")))
            p2 = (_num(el.get("x2")), _num(el.get("y2")))
            marker = el.get("marker-end") or el.get("markerEnd")
            edges.append({"el": el, "kind": "line", "p1": p1, "p2": p2,
                          "arrow": _classify_marker(marker, markers),
                          "marker_ref": marker,
                          "id": el.get("id") or "edge_%d" % ecount})
            ecount += 1
        elif t == "path":
            d = el.get("d", "")
            pts = _path_endpoints(d)
            if pts:
                marker = el.get("marker-end") or el.get("markerEnd")
                edges.append({"el": el, "kind": "path", "p1": pts[0], "p2": pts[1],
                              "d": d, "arrow": _classify_marker(marker, markers),
                              "marker_ref": marker,
                              "id": el.get("id") or "edge_%d" % ecount})
                ecount += 1
    for e in edges:
        e["source"] = _nearest_node_id(e["p1"], nodes)
        e["target"] = _nearest_node_id(e["p2"], nodes)
    out["edges"] = edges
    return out


def sanitize_graph(graph):
    """去除 ElementTree 引用等不可 JSON 序列化的字段（render 会重新解析源 SVG）。"""
    out = {k: v for k, v in graph.items() if k not in ("markers", "tree")}
    out["nodes"] = [{k: v for k, v in n.items() if k not in ("el", "text_el")}
                    for n in graph.get("nodes", [])]
    out["edges"] = [{k: v for k, v in e.items() if k != "el"}
                    for e in graph.get("edges", [])]
    return out


def node_label(graph, node_id):
    for n in graph.get("nodes", []):
        if n["id"] == node_id:
            return n.get("label", node_id)
    return node_id


def normalize_arrow_type(t):
    return ARROW_ALIASES.get(_norm(t), "activation")


# --------------------------------------------------------------------------
# 关系真值抽取与箭头校正计划
# --------------------------------------------------------------------------
def _rows_to_edges(rows):
    """CSV/TSV 行 → 边列表（列名 source/from/target/to/type/arrow/relation）。"""
    edges = []
    if not rows:
        return edges
    header = [_norm(c) for c in rows[0]]
    for row in rows[1:]:
        if len(row) < 2:
            continue
        rec = dict(zip(header, [c.strip() for c in row]))
        src = rec.get("source") or rec.get("from") or rec.get("src")
        tgt = rec.get("target") or rec.get("to") or rec.get("dst")
        if not src or not tgt:
            # 无表头：默认 源,目标,类型
            src, tgt = row[0], row[1]
            typ = row[2] if len(row) > 2 else "activation"
        else:
            typ = rec.get("type") or rec.get("arrow") or rec.get("relation") or "activation"
        edges.append({"source": src, "target": tgt, "type": typ})
    return edges


def extract_ground_truth(summary, materials):
    truth = {"edges": [], "rules": "", "source": "", "warnings": []}
    d = summary.get("case_data") or {}
    for key in ("relations", "edges", "ground_truth", "truth", "correct_edges", "graph"):
        v = d.get(key)
        items = None
        if isinstance(v, list):
            items = v
        elif isinstance(v, dict):
            items = v.get("edges") or v.get("relations")
        if items:
            truth["source"] = "case.json#%s" % key
            for item in items:
                if isinstance(item, dict):
                    truth["edges"].append({
                        "source": item.get("source") or item.get("from"),
                        "target": item.get("target") or item.get("to"),
                        "type": item.get("type") or item.get("arrow") or item.get("relation"),
                    })
            break
    if not truth["edges"]:
        for m in materials:
            low = m.lower()
            if low.endswith((".csv", ".tsv")):
                rows = list(csv.reader(io.StringIO(read_text(m))))
                ee = _rows_to_edges(rows)
                if ee:
                    truth["edges"] = ee
                    truth["source"] = os.path.basename(m)
                    break
            elif low.endswith(".json") and os.path.basename(m).lower() != "case.json":
                j = load_json(m, {})
                if isinstance(j, list):
                    for item in j:
                        if isinstance(item, dict) and ("source" in item or "from" in item):
                            truth["edges"].append({
                                "source": item.get("source") or item.get("from"),
                                "target": item.get("target") or item.get("to"),
                                "type": item.get("type") or item.get("arrow") or item.get("relation"),
                            })
                elif isinstance(j, dict):
                    ee = j.get("edges") or j.get("relations") or j.get("ground_truth")
                    if isinstance(ee, list):
                        for item in ee:
                            if isinstance(item, dict):
                                truth["edges"].append({
                                    "source": item.get("source") or item.get("from"),
                                    "target": item.get("target") or item.get("to"),
                                    "type": item.get("type") or item.get("arrow") or item.get("relation"),
                                })
                    if truth["edges"]:
                        truth["source"] = os.path.basename(m)
                        break
    truth["rules"] = d.get("rules") or d.get("description") or ""
    if not truth["rules"]:
        truth["rules"] = summary.get("task_text", "")
    return truth


def build_correction_plan(graph, truth):
    """把图中现有边与真值边逐条对照，产出 correction / evidence / uncertainty。"""
    plan = {"corrections": [], "evidence": [], "uncertainty": []}
    if not truth.get("edges"):
        plan["uncertainty"].append(
            "未发现关系真值（relations/edges/ground_truth 或 CSV/JSON 材料），"
            "箭头方向无法自动校正；请 Agent 从题面补全 /app/work/graph.json 的 edges")
        return plan
    edges = graph.get("edges", [])
    for i, te in enumerate(truth["edges"]):
        src = _norm(te.get("source"))
        tgt = _norm(te.get("target"))
        typ = normalize_arrow_type(te.get("type"))
        found, direction_ok = None, False
        for e in edges:
            s = _norm(node_label(graph, e.get("source")))
            t = _norm(node_label(graph, e.get("target")))
            if s == src and t == tgt:
                found, direction_ok = e, True
                break
            if s == tgt and t == src:
                found, direction_ok = e, False
                break
        locator = "%s#edge[%d]" % (truth.get("source") or "truth", i)
        quote = json.dumps(te, ensure_ascii=False)
        evidence = {
            "id": "ev_%03d" % (i + 1), "claim_kind": "edge",
            "claim": "%s --%s--> %s" % (te.get("source"), typ, te.get("target")),
            "source_ref": truth.get("source") or "truth",
            "locator": locator, "quote": quote,
            "status": "confirmed", "basis": "text", "maps_to": [],
        }
        plan["evidence"].append(evidence)
        if found is None:
            plan["corrections"].append({
                "action": "add_edge", "source": te.get("source"),
                "target": te.get("target"), "type": typ,
                "reason": "图中缺少该关系", "evidence_id": evidence["id"],
            })
            continue
        evidence["maps_to"].append(found.get("id"))
        actions = []
        if not direction_ok:
            actions.append("reverse_direction")
        if normalize_arrow_type(found.get("arrow")) != typ:
            actions.append("set_arrow_type")
        if actions:
            plan["corrections"].append({
                "action": "+".join(actions), "edge_id": found.get("id"),
                "source": te.get("source"), "target": te.get("target"),
                "type": typ, "reason": "方向或箭头类型与真值不符",
                "evidence_id": evidence["id"],
            })
    return plan


# --------------------------------------------------------------------------
# 版面重排（层次布局，确定性）
# --------------------------------------------------------------------------
def _node_w(label):
    return max(64, 20 + 9 * len(str(label)))


def hierarchical_layout(nodes, edges, rules=None):
    rules = rules or {}
    direction = (rules.get("direction") or "LR").upper()
    col_gap = float(rules.get("col_gap", 210) or 210)
    row_gap = float(rules.get("row_gap", 96) or 96)
    margin = float(rules.get("margin", 60) or 60)
    ids = [n["id"] for n in nodes]
    adj = {i: [] for i in ids}
    indeg = {i: 0 for i in ids}
    for e in edges:
        s, t = e.get("source"), e.get("target")
        if s in adj and t in adj and s != t:
            adj[s].append(t)
            indeg[t] += 1
    q = deque([i for i in ids if indeg.get(i, 0) == 0])
    layer = {i: 0 for i in ids}
    order = []
    while q:
        u = q.popleft()
        order.append(u)
        lu = layer.get(u, 0)
        for v in adj[u]:
            layer[v] = max(layer.get(v, 0), lu + 1)
            indeg[v] -= 1
            if indeg[v] == 0:
                q.append(v)
    # 环内或未排序节点
    leftover = [i for i in ids if i not in layer]
    base = max(layer.values(), default=-1) + 1
    for i in leftover:
        layer[i] = base
    layers = {}
    for i in ids:
        layers.setdefault(layer.get(i, 0), []).append(i)
    pos = {}
    for lv in sorted(layers):
        members = layers[lv]
        for j, nid in enumerate(members):
            if direction == "TB":
                pos[nid] = (margin + j * col_gap, margin + lv * row_gap)
            else:
                pos[nid] = (margin + lv * col_gap, margin + j * row_gap)
    return pos


# --------------------------------------------------------------------------
# 路径反转（箭头方向校正）
# --------------------------------------------------------------------------
def _reverse_path(d):
    """反转路径方向。支持 M/L/H/V/C/Q + Z 的常见组合；不支持则返回 (None, False)。"""
    tokens = _path_tokens(d)
    segs = []
    i, n = 0, len(tokens)
    while i < n:
        tok = tokens[i]
        if re.fullmatch(r"[MmZzLlHhVvCcSsQqTtAa]", tok):
            cmd, i = tok, i + 1
            nums = []
            while i < n and not re.fullmatch(r"[MmZzLlHhVvCcSsQqTtAa]", tokens[i]):
                nums.append(float(tokens[i]))
                i += 1
            segs.append((cmd, nums))
        else:
            i += 1
    if not segs:
        return None, False
    if any(c in "SsTtAa" for c, _ in segs):
        return None, False
    # 拆子路径
    subpaths = []
    cur = []
    for cmd, nums in segs:
        if cmd in "Mm" and cur:
            subpaths.append(cur)
            cur = [(cmd, nums)]
        else:
            cur.append((cmd, nums))
    if cur:
        subpaths.append(cur)

    out = []
    for sub in subpaths:
        rev = _reverse_subpath(sub)
        if rev is None:
            return None, False
        out.append(rev)
    return " ".join(out), True


def _reverse_subpath(sub):
    if not sub or sub[0][0] not in "Mm":
        return None
    cur = [0.0, 0.0]
    pts = []
    segs = []  # (kind, ctrl) 其中 kind in L/C/Q/Z
    mcmd, mnums = sub[0]
    if mcmd == "M":
        if len(mnums) < 2:
            return None
        cur = [mnums[0], mnums[1]]
    else:
        if len(mnums) < 2:
            return None
        cur = [cur[0] + mnums[0], cur[1] + mnums[1]]
    first = tuple(cur)
    pts.append(tuple(cur))
    for cmd, nums in sub[1:]:
        if cmd == "L":
            for j in range(0, len(nums) - 1, 2):
                pts.append((nums[j], nums[j + 1]))
                segs.append(("L", None))
        elif cmd == "l":
            for j in range(0, len(nums) - 1, 2):
                pts.append((cur[0] + nums[j], cur[1] + nums[j + 1]))
                segs.append(("L", None))
        elif cmd == "H":
            for x in nums:
                pts.append((x, cur[1]))
                segs.append(("L", None))
        elif cmd == "h":
            for x in nums:
                pts.append((cur[0] + x, cur[1]))
                segs.append(("L", None))
        elif cmd == "V":
            for y in nums:
                pts.append((cur[0], y))
                segs.append(("L", None))
        elif cmd == "v":
            for y in nums:
                pts.append((cur[0], cur[1] + y))
                segs.append(("L", None))
        elif cmd == "C":
            for j in range(0, len(nums) - 5, 6):
                pts.append((nums[j + 4], nums[j + 5]))
                segs.append(("C", ((nums[j], nums[j + 1]), (nums[j + 2], nums[j + 3]))))
        elif cmd == "c":
            for j in range(0, len(nums) - 5, 6):
                pts.append((cur[0] + nums[j + 4], cur[1] + nums[j + 5]))
                segs.append(("C", ((cur[0] + nums[j], cur[1] + nums[j + 1]),
                                   (cur[0] + nums[j + 2], cur[1] + nums[j + 3]))))
        elif cmd == "Q":
            for j in range(0, len(nums) - 3, 4):
                pts.append((nums[j + 2], nums[j + 3]))
                segs.append(("Q", (nums[j], nums[j + 1])))
        elif cmd == "q":
            for j in range(0, len(nums) - 3, 4):
                pts.append((cur[0] + nums[j + 2], cur[1] + nums[j + 3]))
                segs.append(("Q", (cur[0] + nums[j], cur[1] + nums[j + 1])))
        elif cmd in ("Z", "z"):
            pts.append(first)
            segs.append(("Z", None))
        else:
            return None
    # 反转：新起点 = 最后一个点（Z 时取 Z 前的点）
    if segs and segs[-1][0] == "Z":
        start = pts[-2]
        body = pts[:-1]
        body_segs = segs[:-1]
        closed = True
    else:
        start = pts[-1]
        body = pts
        body_segs = segs
        closed = False
    pieces = ["M %.6g %.6g" % start]
    # 逆序遍历体段
    for k in range(len(body_segs) - 1, -1, -1):
        kind, ctrl = body_segs[k]
        # 段 [body[k] -> body[k+1]]
        p0 = body[k + 1]  # 反转后的起点
        p1 = body[k]
        if kind == "L":
            pieces.append("L %.6g %.6g" % (p1[0], p1[1]))
        elif kind == "C" and ctrl:
            c1, c2 = ctrl
            pieces.append("C %.6g %.6g %.6g %.6g %.6g %.6g"
                          % (c2[0], c2[1], c1[0], c1[1], p1[0], p1[1]))
        elif kind == "Q" and ctrl is not None:
            pieces.append("Q %.6g %.6g %.6g %.6g" % (ctrl[0], ctrl[1], p1[0], p1[1]))
        else:
            return None
    if closed:
        pieces.append("Z")
    return " ".join(pieces)


def _reverse_edge_element(el, kind):
    if kind == "line":
        x1, x2 = el.get("x1"), el.get("x2")
        y1, y2 = el.get("y1"), el.get("y2")
        el.set("x1", x2 if x2 is not None else x1)
        el.set("x2", x1 if x1 is not None else x2)
        el.set("y1", y2 if y2 is not None else y1)
        el.set("y2", y1 if y1 is not None else y2)
        return True
    if kind == "path":
        d = el.get("d", "")
        nd, ok = _reverse_path(d)
        if ok:
            el.set("d", nd)
            return True
        return False
    return False


# --------------------------------------------------------------------------
# SVG 渲染：编辑模式（改源 SVG）与重建模式（全新 SVG）
# --------------------------------------------------------------------------
def _marker_id_for(arrow_type, markers):
    """在已有 markers 里找对应箭头类型的 marker id；缺则新建占位 id。"""
    if arrow_type == "inhibition":
        for mid, m in markers.items():
            inner = "".join(ET.tostring(c, encoding="unicode") for c in m.iter()).lower()
            name = (mid or "").lower()
            if "bar" in name or "inh" in name or "block" in name or "flat" in name \
                    or ("rect" in inner and "path" not in inner):
                return mid
        return "__bar"
    if arrow_type == "plain":
        return None
    for mid, m in markers.items():
        inner = "".join(ET.tostring(c, encoding="unicode") for c in m.iter()).lower()
        name = (mid or "").lower()
        if "z" in inner and "fill" in inner:
            return mid
        if any(k in name for k in ("arrow", "tri", "end", "act")):
            return mid
    return "__arrow"


def _ensure_marker_defs(root, markers):
    """确保 defs 中存在激活箭头与抑制杠标记。"""
    defs = None
    for el in root.iter():
        if _tag(el) == "defs":
            defs = el
            break
    if defs is None:
        defs = ET.SubElement(root, "defs")
        root.insert(0, defs)
    have = {m.get("id") for m in defs.iter() if _tag(m) == "marker"}
    if "__arrow" not in have and "__arrow" not in markers:
        m = ET.SubElement(defs, "marker")
        m.set("id", "__arrow")
        m.set("viewBox", "0 0 10 10")
        m.set("refX", "9"); m.set("refY", "5")
        m.set("markerWidth", "8"); m.set("markerHeight", "8")
        m.set("orient", "auto-start-reverse")
        p = ET.SubElement(m, "path")
        p.set("d", "M 0 0 L 10 5 L 0 10 z")
        p.set("fill", "black")
    if "__bar" not in have and "__bar" not in markers:
        m = ET.SubElement(defs, "marker")
        m.set("id", "__bar")
        m.set("viewBox", "0 0 10 10")
        m.set("refX", "9"); m.set("refY", "5")
        m.set("markerWidth", "8"); m.set("markerHeight", "8")
        m.set("orient", "auto-start-reverse")
        ln = ET.SubElement(m, "line")
        ln.set("x1", "1"); ln.set("y1", "0")
        ln.set("x2", "1"); ln.set("y2", "10")
        ln.set("stroke", "black"); ln.set("stroke-width", "3")


def _set_arrow(el, arrow_type, markers):
    mid = _marker_id_for(arrow_type, markers)
    if mid is None:
        if "marker-end" in el.attrib:
            del el.attrib["marker-end"]
        el.attrib.pop("markerEnd", None)
    else:
        el.set("marker-end", "url(#%s)" % mid)
        el.attrib.pop("markerEnd", None)


def _match_edge(graph, corr):
    src = _norm(corr.get("source"))
    tgt = _norm(corr.get("target"))
    for e in graph.get("edges", []):
        s = _norm(node_label(graph, e.get("source")))
        t = _norm(node_label(graph, e.get("target")))
        if (s == src and t == tgt) or (s == tgt and t == src):
            return e
    return None


def _relayout_edit(root, graph, rules):
    """把节点/文字/边端点按层次布局重排（改原位坐标）。"""
    pos = hierarchical_layout(graph["nodes"], graph["edges"], rules)
    for n in graph["nodes"]:
        if n["id"] in pos and n.get("el") is not None:
            x, y = pos[n["id"]]
            el = n["el"]
            t = _tag(el)
            if t == "rect":
                w = _num(el.get("width")) or 80
                h = _num(el.get("height")) or 40
                el.set("x", "%.3g" % (x - w / 2))
                el.set("y", "%.3g" % (y - h / 2))
            elif t in ("circle", "ellipse"):
                el.set("cx", "%.3g" % x)
                el.set("cy", "%.3g" % y)
            elif t == "polygon":
                pass  # 复杂多边形不重排，记录降级
            if n.get("text_el") is not None:
                te = n["text_el"]
                te.set("x", "%.3g" % x)
                te.set("y", "%.3g" % (y + 4))
    # 边端点重算
    for e in graph["edges"]:
        s = next((n for n in graph["nodes"] if n["id"] == e.get("source")), None)
        t = next((n for n in graph["nodes"] if n["id"] == e.get("target")), None)
        if s is None or t is None:
            continue
        p1 = (s["x"], s["y"]) if s["id"] not in pos else pos[s["id"]]
        p2 = (t["x"], t["y"]) if t["id"] not in pos else pos[t["id"]]
        if e["kind"] == "line":
            e["el"].set("x1", "%.3g" % p1[0])
            e["el"].set("y1", "%.3g" % p1[1])
            e["el"].set("x2", "%.3g" % p2[0])
            e["el"].set("y2", "%.3g" % p2[1])
        elif e["kind"] == "path" and e.get("d"):
            nd, ok = _reverse_path("M %.3g %.3g L %.3g %.3g" % (p1[0], p1[1], p2[0], p2[1]))
            if ok:
                # 仅当原路径为单段直线时替换，避免破坏贝塞尔曲线
                if re.fullmatch(r"\s*M\s+\S+\s+L\s+\S+\s*", e.get("d", "")):
                    e["el"].set("d", "M %.3g %.3g L %.3g %.3g" % (p1[0], p1[1], p2[0], p2[1]))


def render_edit(src, spec, out_svg):
    graph = parse_svg_graph(src)
    tree = graph["tree"]
    root = tree.getroot()
    markers = graph["markers"]
    _ensure_marker_defs(root, markers)
    degrade = []
    for corr in spec.get("corrections", []):
        action = corr.get("action", "")
        e = None
        for g in graph["edges"]:
            if g.get("id") == corr.get("edge_id"):
                e = g
                break
        if e is None:
            e = _match_edge(graph, corr)
        if e is None:
            if action == "add_edge":
                continue
            degrade.append("未找到可校正的边: %s" % corr.get("edge_id"))
            continue
        el = e["el"]
        if "reverse" in action:
            if not _reverse_edge_element(el, e["kind"]):
                degrade.append("边 %s 路径复杂，未能反转 d，仅改写箭头标记" % e.get("id"))
        if "arrow" in action or "reverse" in action:
            _set_arrow(el, corr.get("type") or e.get("arrow"), markers)
        if "reverse" in action:
            e["source"], e["target"] = e["target"], e["source"]
            # 同步交换 p1/p2 供重排使用
            e["p1"], e["p2"] = e["p2"], e["p1"]
        if corr.get("evidence_id"):
            el.set("data-evidence-id", str(corr["evidence_id"]))
        if spec.get("source_ref"):
            el.set("data-source-ref", str(spec["source_ref"]))
    # add_edge 校正
    for corr in spec.get("corrections", []):
        if corr.get("action") != "add_edge":
            continue
        src_label = corr.get("source")
        tgt_label = corr.get("target")
        s = next((n for n in graph["nodes"] if _norm(n["label"]) == _norm(src_label)), None)
        t = next((n for n in graph["nodes"] if _norm(n["label"]) == _norm(tgt_label)), None)
        if s is None or t is None:
            degrade.append("add_edge 缺节点: %s->%s" % (src_label, tgt_label))
            continue
        line = ET.Element("line")
        line.set("x1", "%.3g" % s["x"]); line.set("y1", "%.3g" % s["y"])
        line.set("x2", "%.3g" % t["x"]); line.set("y2", "%.3g" % t["y"])
        line.set("stroke", "#333"); line.set("stroke-width", "2")
        _set_arrow(line, corr.get("type") or "activation", markers)
        if corr.get("evidence_id"):
            line.set("data-evidence-id", str(corr["evidence_id"]))
        if spec.get("source_ref"):
            line.set("data-source-ref", str(spec["source_ref"]))
        root.append(line)
    if spec.get("relayout", True):
        _relayout_edit(root, graph, spec.get("rules") or {})
    tree.write(out_svg, encoding="utf-8", xml_declaration=False)
    return degrade


def _build_svg(spec):
    nodes = spec.get("nodes", [])
    edges = spec.get("edges", [])
    rules = spec.get("rules", {}) or {}
    pos = hierarchical_layout(nodes, edges, rules)
    # 尺寸计算
    maxx = maxy = 0.0
    for n in nodes:
        x, y = pos.get(n["id"], (n.get("x", 0), n.get("y", 0)))
        maxx = max(maxx, x + _node_w(n.get("label", "")) / 2)
        maxy = max(maxy, y + 24)
    width = int(maxx + 60)
    height = int(maxy + 60)
    parts = [
        '<svg xmlns="http://www.w3.org/2000/svg" width="%d" height="%d" '
        'viewBox="0 0 %d %d">' % (width, height, width, height),
        "  <defs>",
        '    <marker id="arrow" viewBox="0 0 10 10" refX="9" refY="5" '
        'markerWidth="8" markerHeight="8" orient="auto-start-reverse">'
        '<path d="M 0 0 L 10 5 L 0 10 z" fill="#333"/></marker>',
        '    <marker id="bar" viewBox="0 0 10 10" refX="9" refY="5" '
        'markerWidth="8" markerHeight="8" orient="auto-start-reverse">'
        '<line x1="1" y1="0" x2="1" y2="10" stroke="#333" stroke-width="3"/></marker>',
        "  </defs>",
    ]
    for e in edges:
        s = pos.get(e.get("source"), (0, 0))
        t = pos.get(e.get("target"), (0, 0))
        typ = normalize_arrow_type(e.get("type"))
        marker = ' marker-end="url(#%s)"' % ("bar" if typ == "inhibition" else "arrow")
        if typ == "plain":
            marker = ""
        ev = ' data-evidence-id="%s"' % e["evidence_id"] if e.get("evidence_id") else ""
        src_attr = (' data-source-ref="%s"' % xml_escape(str(spec.get("source_ref")))
                    if spec.get("source_ref") else "")
        parts.append(
            '  <line x1="%.3g" y1="%.3g" x2="%.3g" y2="%.3g" '
            'stroke="#333" stroke-width="2"%s%s%s/>'
            % (s[0], s[1], t[0], t[1], marker, ev, src_attr))
    for n in nodes:
        x, y = pos.get(n["id"], (n.get("x", 0), n.get("y", 0)))
        w = _node_w(n.get("label", ""))
        h = 40
        label = xml_escape(str(n.get("label", n.get("id", ""))))
        parts.append(
            '  <rect x="%.3g" y="%.3g" width="%.3g" height="%.3g" rx="8" '
            'fill="#eef4fb" stroke="#2a6f97" stroke-width="1.5"/>'
            % (x - w / 2, y - h / 2, w, h))
        parts.append(
            '  <text x="%.3g" y="%.3g" text-anchor="middle" '
            'dominant-baseline="middle" font-family="Arial, sans-serif" '
            'font-size="14" fill="#111">%s</text>' % (x, y, label))
    parts.append("</svg>")
    return "\n".join(parts)


def render_svg(spec_path, out_svg):
    spec = load_json(spec_path, {})
    if not spec:
        return {"ok": False, "error": "spec 缺失或不可解析: %s" % spec_path}
    os.makedirs(os.path.dirname(os.path.abspath(out_svg)) or ".", exist_ok=True)
    degrade = []
    mode = spec.get("mode", "rebuild")
    src = spec.get("source_svg")
    if mode == "edit" and src and os.path.exists(src):
        try:
            degrade = render_edit(src, spec, out_svg)
        except Exception as e:
            spec2 = dict(spec)
            spec2["mode"] = "rebuild"
            spec2["_edit_failed"] = str(e)
            degrade = ["编辑模式失败，降级为重建: %s" % e]
            with open(out_svg, "w", encoding="utf-8") as f:
                f.write(_build_svg(spec2))
    else:
        with open(out_svg, "w", encoding="utf-8") as f:
            f.write(_build_svg(spec))
    return {"ok": True, "out": out_svg, "degradations": degrade,
            "nodes": len(spec.get("nodes", [])), "edges": len(spec.get("edges", []))}


# --------------------------------------------------------------------------
# 导出（外部渲染器经 subprocess 调用）
# --------------------------------------------------------------------------
def _svg_size(svg_path):
    try:
        tree = ET.parse(svg_path)
        root = tree.getroot()
        vb = root.get("viewBox") or root.get("viewbox")
        if vb:
            parts = [float(x) for x in re.split(r"[,\s]+", vb.strip()) if x]
            if len(parts) == 4 and parts[2] > 0 and parts[3] > 0:
                return parts[2], parts[3]
        w = _num(root.get("width"))
        h = _num(root.get("height"))
        if w > 0 and h > 0:
            return w, h
    except Exception:
        pass
    return 1600.0, 1000.0


def _try_png(svg_path, out_path, work_dir):
    vw, vh = _svg_size(svg_path)
    w = 1600
    h = max(1, int(round(1600 * vh / vw)))
    candidates = [
        ["rsvg-convert", "-o", out_path, "-w", str(w), "-h", str(h), svg_path],
        ["inkscape", svg_path, "--export-filename", out_path, "--export-width", str(w)],
        [sys.executable, "-m", "cairosvg", svg_path, "-o", out_path,
         "--output-width", str(w)],
        ["magick", "-density", "300", svg_path, "-resize", "%dx%d" % (w, h), out_path],
    ]
    for cmd in candidates:
        try:
            r = subprocess.run(cmd, stdout=subprocess.PIPE, stderr=subprocess.PIPE,
                               timeout=120)
            if r.returncode == 0 and os.path.exists(out_path) and os.path.getsize(out_path) > 0:
                return {"path": os.path.basename(out_path), "format": "png",
                        "width_px": w, "height_px": h, "dpi": 300,
                        "color_space": "RGB", "font_check": "rasterized",
                        "tool": cmd[0], "status": "ok"}
        except (OSError, subprocess.TimeoutExpired):
            continue
    return {"path": os.path.basename(out_path), "format": "png",
            "width_px": w, "height_px": h, "dpi": 300, "color_space": "RGB",
            "font_check": "none", "tool": None, "status": "failed",
            "reason": "未找到可用的 SVG→PNG 渲染器（rsvg-convert/inkscape/cairosvg）"}


def _try_pdf(svg_path, out_path, work_dir):
    candidates = [
        ["rsvg-convert", "-f", "pdf", "-o", out_path, svg_path],
        ["inkscape", svg_path, "--export-type=pdf", "--export-filename", out_path],
    ]
    for cmd in candidates:
        try:
            r = subprocess.run(cmd, stdout=subprocess.PIPE, stderr=subprocess.PIPE,
                               timeout=120)
            if r.returncode == 0 and os.path.exists(out_path) and os.path.getsize(out_path) > 0:
                return {"path": os.path.basename(out_path), "format": "pdf",
                        "tool": cmd[0], "status": "ok", "font_check": "embedded"}
        except (OSError, subprocess.TimeoutExpired):
            continue
    return {"path": os.path.basename(out_path), "format": "pdf", "tool": None,
            "status": "failed", "reason": "未找到可用的 SVG→PDF 渲染器"}


def export_svg(svg_path, out_dir, work_dir):
    os.makedirs(out_dir, exist_ok=True)
    base = os.path.splitext(os.path.basename(svg_path))[0]
    records = []
    png = _try_png(svg_path, os.path.join(out_dir, base + ".png"), work_dir)
    records.append(png)
    pdf = _try_pdf(svg_path, os.path.join(out_dir, base + ".pdf"), work_dir)
    records.append(pdf)
    return records


# --------------------------------------------------------------------------
# 校验
# --------------------------------------------------------------------------
def _is_pdf(p):
    with open(p, "rb") as f:
        return f.read(5) == b"%PDF-"


def _is_png(p):
    with open(p, "rb") as f:
        return f.read(8) == b"\x89PNG\r\n\x1a\n"


def validate_result(result_path, output_dir):
    errors, warnings = [], []
    res = load_json(result_path, None)
    if not isinstance(res, dict):
        errors.append("result.json 不可解析或顶层不是对象")
        return errors, warnings
    for k in ("case_id", "status", "sources", "uncertainty", "pending_human", "change_log"):
        if k not in res:
            errors.append("result.json 缺少字段: %s" % k)
    if res.get("status") not in ("complete", "partial", "failed",
                                 "insufficient_evidence", "input_error", "ok"):
        warnings.append("status 取值为非常规值: %s" % res.get("status"))
    for item in res.get("primary_outputs", []):
        p = item.get("path")
        if p and not os.path.exists(os.path.join(output_dir, p)):
            errors.append("主产物不存在: %s" % p)
    for item in res.get("editable_source_files", []):
        p = item.get("path")
        full = os.path.join(output_dir, p) if p else ""
        if p and p.lower().endswith(".svg") and os.path.exists(full):
            try:
                ET.parse(full)
            except Exception as e:
                errors.append("SVG 不可解析: %s (%s)" % (p, e))
    for item in res.get("export_files", []):
        p = item.get("path")
        if not p or item.get("status") == "failed":
            continue
        full = os.path.join(output_dir, p)
        if not os.path.exists(full):
            errors.append("导出件不存在: %s" % p)
            continue
        if p.lower().endswith(".pdf") and not _is_pdf(full):
            errors.append("PDF 头部异常: %s" % p)
        if p.lower().endswith(".png") and not _is_png(full):
            errors.append("PNG 头部异常: %s" % p)
    for ev in res.get("evidence_map", []):
        if not ev.get("locator"):
            errors.append("evidence_map 条目缺 locator: %s" % ev.get("id", "?"))
        if not ev.get("quote"):
            errors.append("evidence_map 条目缺 quote: %s" % ev.get("id", "?"))
    return errors, warnings


# --------------------------------------------------------------------------
# 合并
# --------------------------------------------------------------------------
def merge_result(result_path, graph_path, plan_path, work_dir):
    res = load_json(result_path, {})
    graph = load_json(graph_path, {}) if graph_path and os.path.exists(graph_path) else {}
    plan = load_json(plan_path, {}) if plan_path and os.path.exists(plan_path) else {}
    ts = now_iso()
    ev = list(plan.get("evidence", []) or []) + list(graph.get("evidence", []) or [])
    res["evidence_map"] = ev
    prov = []
    for n in graph.get("nodes", []):
        prov.append({"element": n.get("id"), "kind": "node",
                     "source_ref": graph.get("source_ref", ""),
                     "mapping": "label=%s" % n.get("label"), "version": "v1",
                     "confirmed": True})
    for e in graph.get("edges", []):
        prov.append({"element": e.get("id"), "kind": "edge",
                     "source_ref": graph.get("source_ref", ""),
                     "mapping": "%s --%s--> %s" % (e.get("source"), e.get("type", ""),
                                                   e.get("target")),
                     "version": "v1", "confirmed": True})
    res["provenance"] = prov
    if graph.get("sources"):
        res["sources"] = graph.get("sources")
    res["uncertainty"] = list(res.get("uncertainty", []) or []) + list(plan.get("uncertainty", []) or [])
    res["change_log"] = list(res.get("change_log", []) or [])
    res["change_log"].append({"time": ts, "action": "merge",
                              "detail": "合并 evidence_map(%d) / provenance(%d)"
                              % (len(ev), len(prov))})
    if res.get("errors"):
        res["status"] = "partial"
    elif res.get("primary_outputs") and any(x.get("status") == "ok"
                                            for x in res.get("export_files", [])):
        res["status"] = "complete"
    else:
        res["status"] = "partial"
    save_json(result_path, res)
    return res
