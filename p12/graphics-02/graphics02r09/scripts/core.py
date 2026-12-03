#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""core.py — 关系图箭头校正与版面重排（精简实现层，仅标准库）。

职责链：输入发现 → 图解析 → 关系证据抽取 → 箭头校正 → 确定性重排 → SVG 渲染
→ PNG/PDF 导出 → 校验与合并。设计取舍（本版「精简与可读」）：
  1. 一份 references/spec.md 收敛全部规范，脚本不重复写规则；
  2. 函数短小、命名直白、每节一个标题注释；
  3. 校正统一为 change 记录（before/after/evidence），可逐条复核；
  4. 外部工具（pdftotext / rsvg-convert / inkscape / magick / convert）
     经 subprocess 调用；缺失时如实降级，绝不伪造产物或数值。

确定性约定：同一 /input 两次运行，figure.svg / figure_spec.json /
evidence_map.json 字节一致；设置 SKILL_FROZEN_TIME 后 result.json 亦一致。
"""
from __future__ import annotations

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
# 常量与图面语法
# --------------------------------------------------------------------------- #
NODE_W, NODE_H = 150, 56
LAYER_DX, LAYER_DY = 230, 104
MARGIN = 60
DEFAULT_W, DEFAULT_H = 1600, 1000
ARROW_TYPES = ("activation", "inhibition", "binding", "contains", "undefined")
NODE_KINDS = ("entity", "complex", "process", "data")
REL_LABEL = {"activation": "激活", "inhibition": "抑制", "binding": "结合",
             "contains": "包含", "undefined": "未判定"}

COLORS = {
    "node": "#f5f7fa", "node_stroke": "#33414f", "text": "#1a1a1a",
    "legend_fill": "#fbfcfd",
    "activation": "#1f7a63", "inhibition": "#c0392b",
    "binding": "#2f5d94", "contains": "#b0811a", "undefined": "#6b7280",
}

# 关系动词 → 关系类型。中文用子串匹配；英文用带词边界的正则（避免「Repressor」
# 内嵌「repress」这类误命中）。抽取属启发式，证据 basis="text"，需方向复核。
RELATION_ZH = {
    "activation": ["激活", "促进", "诱导", "上调", "增强", "磷酸化", "驱动"],
    "inhibition": ["抑制", "阻断", "下调", "削弱", "拮抗", "失活"],
    "binding": ["结合", "互作", "相互作用", "关联", "招募", "形成复合体"],
    "contains": ["包含", "组成", "包括", "隶属于"],
}
RELATION_EN = {
    "activation": [r"\bactivates?\b", r"\bactivated\b", r"\bactivating\b",
                   r"\binduc(?:e|ed|es|ing)\b", r"\bpromot(?:e|ed|es|ing)\b",
                   r"\bup-?regulat(?:e|ed|es|ing)\b", r"\benhanc(?:e|ed|es|ing)\b",
                   r"\bphosphorylat(?:e|ed|es|ing)\b", r"\bdriv(?:e|es|en|ing)\b",
                   r"\bstimulat(?:e|ed|es|ing)\b"],
    "inhibition": [r"\binhibit(?:s|ed|ing)\b", r"\bsuppress(?:es|ed|ing)\b",
                   r"\bdown-?regulat(?:e|ed|es|ing)\b", r"\bblock(?:s|ed|ing)\b",
                   r"\bantagoniz(?:e|ed|es|ing)\b", r"\brepress(?:es|ed|ing)\b",
                   r"\battenuat(?:e|ed|es|ing)\b"],
    "binding": [r"\bbinds?\b", r"\bbinding\b", r"\bbound\b",
                r"\binteract(?:s|ed|ing)\b", r"\bassociat(?:e|ed|es|ing)\b",
                r"\brecruit(?:s|ed|ing)\b", r"\bcomplex(?:es|ed|ing)?\b"],
    "contains": [r"\bconsist(?:s|ed|ing)\b", r"\bcompris(?:e|ed|es|ing)\b",
                 r"\binclud(?:e|ed|es|ing)\b", r"\bbelong(?:s|ed|ing)\b"],
}
ZH_VERB_SET = {w for words in RELATION_ZH.values() for w in words}
STOP_CHARS = "的并与和及等是在由被将把对于到之，。；：！？,、;:!?()（）[]{}"
LEAD_STOP = "并与和及的是在由被将把对于到之等随后然后"

# --------------------------------------------------------------------------- #
# 时间与通用 IO（容错 + 确定性）
# --------------------------------------------------------------------------- #
def now_iso() -> str:
    frozen = os.environ.get("SKILL_FROZEN_TIME")
    if frozen:
        return frozen
    return time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime())


def read_text(path: str, limit: int = 2 * 1024 * 1024) -> str:
    try:
        with open(path, "r", encoding="utf-8-sig", errors="replace") as f:
            return f.read(limit)
    except OSError:
        return ""


def load_json(path: str):
    try:
        with open(path, "r", encoding="utf-8-sig") as f:
            return json.load(f)
    except (OSError, ValueError):
        return None


def save_json(path: str, obj) -> str:
    os.makedirs(os.path.dirname(os.path.abspath(path)) or ".", exist_ok=True)
    tmp = path + ".tmp"
    with open(tmp, "w", encoding="utf-8") as f:
        json.dump(obj, f, ensure_ascii=False, indent=2, sort_keys=True)
        f.write("\n")
    os.replace(tmp, path)
    return path


# --------------------------------------------------------------------------- #
# 输入发现与案例扫描
# --------------------------------------------------------------------------- #
def discover_inputs(input_dir: str):
    """扫描 /input，返回 (case_path, task_path, materials, warnings)。"""
    warnings = []
    case_path = os.path.join(input_dir, "case.json")
    if not os.path.exists(case_path):
        case_path = _find_case_json(input_dir) or case_path
        if not os.path.exists(case_path):
            warnings.append("未找到 case.json")
    task_path = os.path.join(input_dir, "task.md")
    if not os.path.exists(task_path):
        task_path = _find_file(input_dir, "task.md") or task_path
        if not os.path.exists(task_path):
            warnings.append("未找到 task.md")

    materials = []
    for root, _dirs, files in os.walk(input_dir):
        for fn in sorted(files):
            full = os.path.join(root, fn)
            if os.path.abspath(full) in (os.path.abspath(case_path), os.path.abspath(task_path)):
                continue
            try:
                size = os.path.getsize(full)
            except OSError:
                continue
            if size == 0:
                warnings.append("空文件跳过: %s" % full)
                continue
            if size > 2 * 1024 * 1024:
                warnings.append("超过 2MB 上限跳过: %s" % full)
                continue
            materials.append(full)
    return case_path, task_path, materials, warnings


def _find_case_json(input_dir: str):
    for root, _dirs, files in os.walk(input_dir):
        for fn in sorted(files):
            if fn.lower().endswith(".json"):
                p = os.path.join(root, fn)
                obj = load_json(p)
                if isinstance(obj, dict) and any(k in obj for k in ("case_id", "id", "output_contract")):
                    return p
    return None


def _find_file(input_dir: str, name: str):
    for root, _dirs, files in os.walk(input_dir):
        if name in files:
            return os.path.join(root, name)
    return None


def contract_fields(contract) -> list:
    """从 output_contract 抽取必须回填的字段名（兼容多种写法）。"""
    if isinstance(contract, list):
        return [str(x) for x in contract if x]
    if not isinstance(contract, dict):
        return []
    if isinstance(contract.get("required"), list):
        return [str(x) for x in contract["required"]]
    if isinstance(contract.get("properties"), dict):
        return sorted(contract["properties"].keys())
    if isinstance(contract.get("fields"), list):
        out = []
        for f in contract["fields"]:
            out.append(f.get("name") or f.get("field") or str(f) if isinstance(f, dict) else str(f))
        return [x for x in out if x]
    return [k for k in contract if k not in ("version", "$schema", "title", "description", "type")]


def scan_cases_and_tasks(case_path: str, task_path: str) -> dict:
    case = load_json(case_path) if os.path.exists(case_path) else None
    case = case if isinstance(case, dict) else {}
    case_id = str(case.get("case_id") or case.get("id") or "unknown")
    contract = case.get("output_contract") or case.get("outputContract") or case.get("contract") or {}
    task_text = read_text(task_path) if os.path.exists(task_path) else ""
    return {
        "case_id": case_id,
        "task_text": task_text,
        "case": case,
        "contract_fields": contract_fields(contract),
        "case_keys": sorted(case.keys()),
    }


def make_skeleton(summary: dict, started_at: str) -> dict:
    return {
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
        "change_log": [{"time": started_at, "action": "scaffold",
                        "detail": "落盘 partial 骨架，后续只做增量改进"}],
        "runtime": {"started_at": started_at,
                    "case_keys": summary.get("case_keys", []),
                    "contract_fields": summary.get("contract_fields", [])},
    }


# --------------------------------------------------------------------------- #
# 关系图解析（DOT / Mermaid / GraphML / JSON / SVG 自动识别）
# --------------------------------------------------------------------------- #
def detect_format(path: str, text: str) -> str:
    low = (path or "").lower()
    head = (text or "").lstrip()[:200].lower()
    if low.endswith(".svg") or "<svg" in head:
        return "svg"
    if low.endswith((".dot", ".gv")) or head.startswith(("digraph", "graph")):
        return "dot"
    if low.endswith(".graphml") or "<graphml" in head:
        return "graphml"
    if low.endswith((".mmd", ".mermaid")) or head.startswith(("flowchart", "graph ", "%%{")):
        return "mermaid"
    if low.endswith(".json"):
        return "json"
    return "unknown"


def parse_graph(path: str, text: str = None):
    warnings = []
    text = text if text is not None else read_text(path)
    fmt = detect_format(path, text)
    raw = {"nodes": [], "edges": []}
    try:
        if fmt == "json":
            _parse_json_graph(text, raw)
        elif fmt == "dot":
            _parse_dot(text, raw)
        elif fmt == "mermaid":
            _parse_mermaid(text, raw)
        elif fmt == "graphml":
            _parse_graphml(text, raw)
        elif fmt == "svg":
            _parse_svg(text, raw)
        else:
            warnings.append("无法识别的图格式 %s，返回空图" % (path or "stdin"))
    except Exception as exc:  # 解析失败不崩溃
        warnings.append("图解析失败 %s: %s" % (path or "stdin", exc))
        raw = {"nodes": [], "edges": []}
    return normalize_graph(raw), warnings


def normalize_graph(graph: dict) -> dict:
    """把任意图输入规整为 {nodes:[{id,label,kind,x,y}], edges:[...]}。"""
    nodes, edges = [], []
    seen = set()
    for n in sorted(graph.get("nodes", []),
                    key=lambda x: (str(x.get("label", "")), str(x.get("id", "")))):
        nid = str(n.get("id") or ("n%d" % (len(nodes) + 1)))
        if nid in seen:
            continue
        seen.add(nid)
        kind = n.get("kind") if n.get("kind") in NODE_KINDS else "entity"
        nodes.append({"id": nid, "label": str(n.get("label") or n.get("name") or nid),
                      "kind": kind, "x": n.get("x"), "y": n.get("y")})
    alias = build_alias_map(nodes)

    idx = 0
    for e in graph.get("edges", []):
        s, t = alias.get(_norm_name(e.get("source"))), alias.get(_norm_name(e.get("target")))
        if not s or not t or s == t:
            continue
        etype = e.get("type") if e.get("type") in ARROW_TYPES else "undefined"
        idx += 1
        edges.append({"id": "e%03d" % idx, "source": s, "target": t, "type": etype,
                      "label": str(e.get("label") or ""), "direction": e.get("direction") or "forward"})
    edges.sort(key=lambda x: (x["source"], x["target"], x["type"], x["label"]))
    return {"nodes": nodes, "edges": edges}


def _norm_name(v):
    return re.sub(r"[\s\-_/]+", "", str(v or "")).lower()


def build_alias_map(nodes: list) -> dict:
    m = {}
    for n in nodes:
        for k in (n["id"].lower(), n["label"].lower(), _norm_name(n["label"])):
            m.setdefault(k, n["id"])
    return m


def _parse_json_graph(text, raw):
    obj = json.loads(text)
    raw["nodes"] = list(obj.get("nodes") or obj.get("entities") or obj.get("vertices") or [])
    for e in (obj.get("edges") or obj.get("relations") or obj.get("links") or []):
        raw["edges"].append({
            "source": e.get("source") or e.get("from") or e.get("src"),
            "target": e.get("target") or e.get("to") or e.get("dst"),
            "type": e.get("type") or e.get("relation") or e.get("arrow"),
            "label": e.get("label") or e.get("name"),
        })


def _parse_dot(text, raw):
    for m in re.finditer(r'([A-Za-z_][\w.]*)\s*\[([^\]]*)\]', text):
        nid, attrs = m.group(1), m.group(2)
        lab = re.search(r'label\s*=\s*"([^"]*)"', attrs)
        raw["nodes"].append({"id": nid, "label": lab.group(1) if lab else nid})
    node_ids = {n["id"] for n in raw["nodes"]}
    for m in re.finditer(r'([A-Za-z_][\w.]*)\s*(->|--)\s*([A-Za-z_][\w.]*)\s*(?:\[([^\]]*)\])?', text):
        s, op, t, attrs = m.group(1), m.group(2), m.group(3), m.group(4) or ""
        lab = re.search(r'label\s*=\s*"([^"]*)"', attrs)
        etype = "undefined"
        if "arrowhead=none" in attrs or "dir=none" in attrs:
            etype = "binding"
        elif "tee" in attrs or "odot" in attrs or "diamond" in attrs:
            etype = "inhibition"
        raw["edges"].append({"source": s, "target": t, "type": etype,
                             "label": lab.group(1) if lab else ""})
    for nid in sorted(node_ids):
        if nid not in {n["id"] for n in raw["nodes"]}:
            raw["nodes"].append({"id": nid, "label": nid})


def _parse_mermaid(text, raw):
    for m in re.finditer(r'\b([A-Za-z_][\w]*)\s*\[([^\]]*)\]', text):
        raw["nodes"].append({"id": m.group(1), "label": m.group(2)})
    node_ids = {n["id"] for n in raw["nodes"]}
    edge_re = re.compile(r'([A-Za-z_][\w]*)\s*(-->|-.->|---|==>)\s*(?:\|([^|]*)\|)?\s*([A-Za-z_][\w]*)')
    for m in edge_re.finditer(text):
        s, op, lab, t = m.group(1), m.group(2), m.group(3), m.group(4)
        etype = {"-->": "activation", "==>": "activation",
                 "-.->": "undefined", "---": "binding"}.get(op, "undefined")
        raw["edges"].append({"source": s, "target": t, "type": etype,
                             "label": (lab or "").strip()})
    for m in re.finditer(r'\b([A-Za-z_][\w]*)\b', text):
        i = m.group(1)
        if i not in node_ids and i not in ("graph", "flowchart", "subgraph", "end",
                                           "LR", "TD", "RL", "BT", "TB", "classDef",
                                           "class", "linkStyle", "style"):
            raw["nodes"].append({"id": i, "label": i})
            node_ids.add(i)


def _strip_ns(tag):
    return tag.split("}", 1)[1] if "}" in tag else tag


def _parse_graphml(text, raw):
    root = ET.fromstring(text)
    for el in root.iter():
        if _strip_ns(el.tag) == "node":
            label = None
            for d in el.iter():
                if _strip_ns(d.tag) == "data" and "label" in (d.get("key") or "").lower():
                    label = (d.text or "").strip()
            raw["nodes"].append({"id": el.get("id"), "label": label or el.get("id")})
        elif _strip_ns(el.tag) == "edge":
            raw["edges"].append({"source": el.get("source"), "target": el.get("target"),
                                 "type": "undefined", "label": ""})


def _parse_svg(text, raw):
    """启发式解析 SVG：带 text 的形状视为节点，带 marker 的线/路径视为边。"""
    root = ET.fromstring(text)
    label_of = {}
    for t in root.iter():
        if _strip_ns(t.tag) != "text":
            continue
        lab = "".join(t.itertext()).strip()
        if lab:
            label_of[t] = lab
    for el in root.iter():
        if _strip_ns(el.tag) not in ("g", "rect", "ellipse", "circle", "path", "polygon"):
            continue
        for child in el:
            if child in label_of:
                raw["nodes"].append({"id": el.get("id") or ("n%d" % (len(raw["nodes"]) + 1)),
                                     "label": label_of[child]})
    for el in root.iter():
        if _strip_ns(el.tag) not in ("line", "path", "polyline"):
            continue
        marker = (el.get("marker-end") or el.get("marker-start") or "").lower()
        if not marker:
            continue
        etype = "inhibition" if any(k in marker for k in ("tee", "bar", "inhibit")) else "activation"
        raw["edges"].append({"source": "", "target": "", "type": etype, "label": ""})


# --------------------------------------------------------------------------- #
# 文本关系断言抽取（显式箭头优先，动词启发式兜底）
# --------------------------------------------------------------------------- #
def _split_sentences(text: str):
    return [s.strip() for s in re.split(r"(?<=[。！？.!?])\s*|\n+", text) if s.strip()]


def extract_assertions(text: str, source_ref: str, locator_base: dict = None):
    """抽取 (entityA, relation_type, entityB) 断言，带 locator 与逐字 quote。"""
    out, keys = [], set()
    paras = [p for p in re.split(r"\n\s*\n", text) if p.strip()]
    for pno, para in enumerate(paras, 1):
        for s in _split_sentences(para):
            if len(s) < 4:
                continue
            loc = {"anchor": "para %d" % pno}
            if locator_base:
                loc.update(locator_base)
            for a in _explicit_arrows(s, source_ref, loc) + _verb_assertions(s, source_ref, loc):
                k = (a["relation_type"], _norm_name(a["entity_a"]), _norm_name(a["entity_b"]), a["quote"])
                if k not in keys:
                    keys.add(k)
                    out.append(a)
    return out


def _push_assertion(out, a, b, rtype, quote, source_ref, loc):
    a, b = _trim_entity(a), _trim_entity(b)
    if a and b and _norm_name(a) != _norm_name(b):
        out.append({"entity_a": a, "entity_b": b, "relation_type": rtype,
                    "quote": quote, "locator": dict(loc), "source_ref": source_ref,
                    "basis": "text"})


def _trim_entity(s: str) -> str:
    return re.sub(r"^[\s,，。；;:：()（）\[\]{}、]+|[\s,，。；;:：()（）\[\]{}、]+$", "", s or "")


def _tail_entity(s: str) -> str:
    """取左段最后一个实体片段；去掉停用字，若是关系动词则返回空。"""
    m = re.search(r'([A-Za-z0-9][\w\-/＋+.]{0,23}|[\u4e00-\u9fff][\u4e00-\u9fffA-Za-z0-9\-/＋+.]{0,15})\s*$', s)
    if not m:
        return ""
    tok = m.group(1)
    while tok and tok[-1] in STOP_CHARS:
        tok = tok[:-1]
    tok = _trim_entity(tok)
    return "" if tok in ZH_VERB_SET else tok


def _head_entity(s: str) -> str:
    """取右段第一个实体片段；去掉前导/尾部停用字，若是关系动词则返回空。"""
    m = re.match(r'\s*([A-Za-z0-9][\w\-/＋+.]{0,23}|[\u4e00-\u9fff][\u4e00-\u9fffA-Za-z0-9\-/＋+.]{0,15})', s)
    if not m:
        return ""
    tok = m.group(1).lstrip(LEAD_STOP)
    while tok and tok[-1] in STOP_CHARS:
        tok = tok[:-1]
    tok = _trim_entity(tok)
    return "" if tok in ZH_VERB_SET else tok


def _explicit_arrows(sentence, source_ref, loc):
    """显式箭头：A → B（激活）、A ⊣ B / A -| B（抑制）、A -- B（结合）。"""
    out = []
    for m in re.finditer(r'(.+?)\s*(?:⊣|-o|--?\|)\s*(.+?)(?=[，。；;.!?]|$)', sentence):
        _push_assertion(out, _tail_entity(m.group(1)), _head_entity(m.group(2)),
                        "inhibition", sentence, source_ref, loc)
    for m in re.finditer(r'(.+?)\s*(?:→|⟶|⟹|=>|==>|-->|->)\s*(.+?)(?=[，。；;.!?]|$)', sentence):
        _push_assertion(out, _tail_entity(m.group(1)), _head_entity(m.group(2)),
                        "activation", sentence, source_ref, loc)
    for m in re.finditer(r'(.+?)\s*(?:--|—|···)\s*(.+?)(?=[，。；;.!?]|$)', sentence):
        _push_assertion(out, _tail_entity(m.group(1)), _head_entity(m.group(2)),
                        "binding", sentence, source_ref, loc)
    return out


def _pair_from_left(left: str):
    """从「A 与 B / A and B」形式取最后两个实体，用于结合类断言。"""
    parts = re.split(r'\s+(?:与|和|及|and|with)\s+|(?:、|,|，)', left)
    parts = [_trim_entity(p) for p in parts]
    parts = [p for p in parts if p and p not in ZH_VERB_SET]
    return (parts[-2], parts[-1]) if len(parts) >= 2 else (None, None)


def _verb_assertions(sentence, source_ref, loc):
    out = []
    for rtype in RELATION_ZH:
        for w in RELATION_ZH[rtype]:
            for m in re.finditer(re.escape(w), sentence):
                left, right = sentence[:m.start()], sentence[m.end():]
                if rtype == "binding":
                    a, b = _pair_from_left(left)
                    if a and b:
                        _push_assertion(out, a, b, "binding", sentence, source_ref, loc)
                        continue
                _push_assertion(out, _tail_entity(left), _head_entity(right),
                                rtype, sentence, source_ref, loc)
        for pat in RELATION_EN[rtype]:
            for m in re.finditer(pat, sentence, re.IGNORECASE):
                left, right = sentence[:m.start()], sentence[m.end():]
                if rtype == "binding":
                    a, b = _pair_from_left(left)
                    if a and b:
                        _push_assertion(out, a, b, "binding", sentence, source_ref, loc)
                        continue
                _push_assertion(out, _tail_entity(left), _head_entity(right),
                                rtype, sentence, source_ref, loc)
    return out


# --------------------------------------------------------------------------- #
# 证据映射与箭头校正
# --------------------------------------------------------------------------- #
def build_evidence(assertions, nodes, diagram_source) -> list:
    evidence, idx = [], 0
    for n in nodes:
        idx += 1
        evidence.append({
            "id": "ev%03d" % idx, "claim_kind": "entity",
            "claim": "实体 %s 出现在图中" % n["label"],
            "source_ref": n.get("source_ref") or diagram_source,
            "locator": {"anchor": "diagram"}, "quote": n["label"],
            "status": "confirmed", "basis": "diagram", "maps_to": [n["id"]],
            "notes": "实体来自来源图结构",
        })
        n["evidence_id"] = evidence[-1]["id"]
        n["source_ref"] = n.get("source_ref") or diagram_source
    for a in assertions:
        idx += 1
        evidence.append({
            "id": "ev%03d" % idx, "claim_kind": "relation",
            "claim": "%s --%s--> %s" % (a["entity_a"], a["relation_type"], a["entity_b"]),
            "source_ref": a["source_ref"], "locator": a["locator"],
            "quote": a["quote"], "status": "confirmed", "basis": a.get("basis", "text"),
            "maps_to": [], "notes": "文本关系抽取（启发式，需复核方向）",
        })
    return evidence


def apply_assertions(graph: dict, assertions: list, evidence: list) -> list:
    """按证据断言校正箭头方向/类型，返回 change 清单（每项含 before/after）。"""
    changes = []
    alias = build_alias_map(graph["nodes"])
    ev_by_quote = {e["quote"]: e["id"] for e in evidence if e["claim_kind"] == "relation"}
    index = defaultdict(list)
    for e in graph["edges"]:
        index[(e["source"], e["target"])].append(e)
        index[(e["target"], e["source"])].append(e)

    for a in assertions:
        aid = alias.get(_norm_name(a["entity_a"]))
        bid = alias.get(_norm_name(a["entity_b"]))
        if not aid or not bid:
            changes.append({"kind": "unmapped", "assertion": a,
                            "note": "断言实体未出现在图中，无法定位边"})
            continue
        ev_id = ev_by_quote.get(a["quote"])
        cand = index.get((aid, bid)) or index.get((bid, aid))
        if not cand:
            e = {"id": "", "source": aid, "target": bid, "type": a["relation_type"],
                 "label": REL_LABEL.get(a["relation_type"], ""), "direction": "forward",
                 "evidence_id": ev_id, "source_ref": a["source_ref"],
                 "corrected": True, "original": None,
                 "correction_note": "依据原文补边"}
            graph["edges"].append(e)
            index[(aid, bid)].append(e)
            changes.append({"kind": "added", "edge": "%s→%s" % (aid, bid),
                            "after": a["relation_type"], "evidence_id": ev_id})
            continue
        e = cand[0]
        reversed_dir = (e["source"] == bid and e["target"] == aid)
        wrong_type = e["type"] != a["relation_type"]
        if reversed_dir or wrong_type or e["type"] == "undefined":
            before = {"source": e["source"], "target": e["target"],
                      "type": e["type"], "direction": e["direction"]}
            e["original"] = dict(before)
            if reversed_dir:
                e["source"], e["target"] = aid, bid
            e["type"], e["direction"] = a["relation_type"], "forward"
            e["corrected"] = True
            e["evidence_id"] = ev_id
            e["source_ref"] = a["source_ref"]
            e["correction_note"] = "依据原文校正箭头方向/类型"
            changes.append({"kind": "corrected", "edge": "%s→%s" % (aid, bid),
                            "before": before, "after": a["relation_type"],
                            "reversed": reversed_dir, "evidence_id": ev_id})
    graph["edges"].sort(key=lambda x: (x["source"], x["target"], x["type"], x.get("label", "")))
    for i, e in enumerate(graph["edges"]):
        e["id"] = "e%03d" % (i + 1)
    # 反向回填：让关系证据的 maps_to 指向校正后/新增的边 id（证据互指）
    for e in graph["edges"]:
        if e.get("evidence_id"):
            for ev in evidence:
                if ev.get("id") == e["evidence_id"]:
                    ev["maps_to"] = sorted(set(ev.get("maps_to") or []) | {e["id"]})
    return changes


# --------------------------------------------------------------------------- #
# 确定性版面
# --------------------------------------------------------------------------- #
def layout_graph(graph: dict, mode: str = "layered"):
    nodes, edges = graph["nodes"], graph["edges"]
    if mode == "preserve":
        _layout_preserve(nodes)
    else:
        _layout_layered(nodes, edges)
    n = max(1, len(nodes))
    for i, nd in enumerate(nodes):
        if nd.get("x") is None or nd.get("y") is None:
            nd["x"] = MARGIN + (i % 4) * LAYER_DX
            nd["y"] = MARGIN + (i // 4) * LAYER_DY
    return nodes


def _layout_preserve(nodes):
    placed = []
    for nd in sorted(nodes, key=lambda x: (x.get("y") or 0, x.get("x") or 0, x["label"])):
        x, y = float(nd.get("x") or MARGIN), float(nd.get("y") or MARGIN)
        while any(abs(x - px) < NODE_W and abs(y - py) < NODE_H for px, py in placed):
            x += NODE_W + 16
            if x > DEFAULT_W - NODE_W:
                x, y = MARGIN, y + NODE_H + 24
        nd["x"], nd["y"] = x, y
        placed.append((x, y))


def _layout_layered(nodes, edges):
    """最长路径分层（DAG）；环内节点归零层；层内按标签字典序稳定排序。"""
    ids = [n["id"] for n in nodes]
    indeg = {i: 0 for i in ids}
    adj = defaultdict(list)
    for e in edges:
        adj[e["source"]].append(e["target"])
        indeg[e["target"]] = indeg.get(e["target"], 0) + 1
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
    label = {n["id"]: n["label"] for n in nodes}
    buckets = defaultdict(list)
    for i in ids:
        buckets[layer.get(i, 0)].append(i)
    rank = {}
    for lv in sorted(buckets):
        for r, i in enumerate(sorted(buckets[lv], key=lambda x: label[x])):
            rank[i] = r
    for nd in nodes:
        nd["x"] = MARGIN + layer.get(nd["id"], 0) * LAYER_DX
        nd["y"] = MARGIN + rank[nd["id"]] * LAYER_DY


# --------------------------------------------------------------------------- #
# SVG 渲染（分层、可编辑、data-evidence 溯源）
# --------------------------------------------------------------------------- #
def _esc(s) -> str:
    return (str(s).replace("&", "&amp;").replace("<", "&lt;")
            .replace(">", "&gt;").replace('"', "&quot;"))


def render_svg(spec: dict, out_path: str) -> str:
    graph = spec.get("graph", {})
    nodes, edges = graph.get("nodes", []), graph.get("edges", [])
    layout = spec.get("layout", {})
    w, h = int(layout.get("width") or DEFAULT_W), int(layout.get("height") or DEFAULT_H)
    L = []
    L.append('<?xml version="1.0" encoding="UTF-8"?>')
    L.append('<svg xmlns="http://www.w3.org/2000/svg" width="%d" height="%d" viewBox="0 0 %d %d">'
             % (w, h, w, h))
    L.append('  <title>%s</title>' % _esc(spec.get("title") or spec.get("case_id") or "figure"))
    L.append('  <desc>分层可编辑关系图；图元经 data-evidence-id 指向证据。</desc>')
    L.append('  <defs>')
    L.append(_marker("arr-act", COLORS["activation"], 'M0,0 L10,5 L0,10 z', "fill"))
    L.append(_marker("tee-inh", COLORS["inhibition"], 'M0,1 L0,9', "stroke"))
    L.append(_marker("dia-con", COLORS["contains"], 'M5,0 L10,5 L5,10 L0,5 z', "hollow"))
    L.append('  </defs>')
    L.append('  <g id="layer-edges">')
    for e in edges:
        L.append(_edge_svg(e, nodes))
    L.append('  </g>')
    L.append('  <g id="layer-nodes">')
    for nd in nodes:
        L.append(_node_svg(nd))
    L.append('  </g>')
    L.append('  <g id="layer-labels">')
    for nd in nodes:
        L.append(_node_label_svg(nd))
    L.append('  </g>')
    L.append('  <g id="layer-legend">')
    L.append(_legend_svg(spec.get("legend"), w, h))
    L.append('  </g>')
    L.append('  <g id="layer-meta">')
    L.append('    <metadata>%s</metadata>' % _esc(json.dumps(
        {"case_id": spec.get("case_id", ""), "source_file": spec.get("source_file", ""),
         "deterministic": True}, ensure_ascii=False, sort_keys=True)))
    L.append('  </g>')
    L.append('</svg>')
    with open(out_path, "w", encoding="utf-8") as f:
        f.write("\n".join(L) + "\n")
    return out_path


def _marker(mid, color, d, style):
    if style == "fill":
        body = '<path d="%s" fill="%s"/>' % (d, color)
    elif style == "stroke":
        body = '<path d="%s" stroke="%s" stroke-width="2.5" fill="none"/>' % (d, color)
    else:  # hollow diamond
        body = '<path d="%s" fill="#ffffff" stroke="%s" stroke-width="1.6"/>' % (d, color)
    return ('    <marker id="%s" viewBox="0 0 10 10" refX="8" refY="5" '
            'markerWidth="8" markerHeight="8" orient="auto-start-reverse">%s</marker>'
            % (mid, body))


def _node_center(nd):
    return (float(nd.get("x", MARGIN)) + NODE_W / 2,
            float(nd.get("y", MARGIN)) + NODE_H / 2)


def _edge_svg(e, nodes):
    lookup = {n["id"]: n for n in nodes}
    s, t = lookup.get(e["source"]), lookup.get(e["target"])
    if not s or not t:
        return ""
    x1, y1 = _node_center(s)
    x2, y2 = _node_center(t)
    dx, dy = x2 - x1, y2 - y1
    L = math.hypot(dx, dy) or 1.0
    r = NODE_H / 2 + 6
    sx, sy = x1 + dx / L * r, y1 + dy / L * r
    tx, ty = x2 - dx / L * r, y2 - dy / L * r
    etype = e["type"]
    color = COLORS.get(etype, COLORS["undefined"])
    end = {"activation": "url(#arr-act)", "inhibition": "url(#tee-inh)",
           "binding": "", "contains": "", "undefined": ""}[etype]
    start = "url(#dia-con)" if etype == "contains" else ""
    if e.get("direction") in ("bidirectional", "both"):
        end = {"activation": "url(#arr-act)", "inhibition": "url(#tee-inh)",
               "binding": "", "contains": "", "undefined": ""}[etype]
        start = start or (end if etype == "activation" else "")
    attrs = []
    for key, val in (("data-evidence-id", e.get("evidence_id")),
                     ("data-source-ref", e.get("source_ref"))):
        if val:
            attrs.append('%s="%s"' % (key, _esc(val)))
    if e.get("corrected"):
        attrs.append('data-corrected="true"')
    dash = ' stroke-dasharray="6 5"' if etype == "undefined" else ""
    line = ('    <g class="edge" id="%s" %s><line x1="%.1f" y1="%.1f" x2="%.1f" '
            'y2="%.1f" stroke="%s" stroke-width="1.8"%s marker-end="%s" marker-start="%s"/>'
            % (_esc(e["id"]), " ".join(attrs), sx, sy, tx, ty, color, dash, end, start))
    if e.get("label"):
        line += ('<text x="%.1f" y="%.1f" text-anchor="middle" font-size="11" '
                 'fill="%s">%s</text>' % ((sx + tx) / 2, (sy + ty) / 2 - 8,
                                          COLORS["text"], _esc(e["label"])))
    return line + '</g>'


def _node_svg(nd):
    attrs = []
    for key, val in (("data-evidence-id", nd.get("evidence_id")),
                     ("data-source-ref", nd.get("source_ref"))):
        if val:
            attrs.append('%s="%s"' % (key, _esc(val)))
    return ('    <g class="node" id="%s" %s><rect x="%.1f" y="%.1f" width="%d" '
            'height="%d" rx="8" fill="%s" stroke="%s" stroke-width="1.4"/></g>'
            % (_esc(nd["id"]), " ".join(attrs), float(nd.get("x", MARGIN)),
               float(nd.get("y", MARGIN)), NODE_W, NODE_H, COLORS["node"], COLORS["node_stroke"]))


def _node_label_svg(nd):
    x, y = _node_center(nd)
    return ('    <text x="%.1f" y="%.1f" text-anchor="middle" dominant-baseline="middle" '
            'font-size="13" font-family="sans-serif" fill="%s">%s</text>'
            % (x, y + 2, COLORS["text"], _esc(nd["label"])))


def _legend_svg(items, w, h):
    items = items or [
        {"label": "激活/促进", "type": "activation"},
        {"label": "抑制/阻断", "type": "inhibition"},
        {"label": "结合/互作", "type": "binding"},
        {"label": "包含/组成", "type": "contains"},
    ]
    x0, y0 = w - 200, 24
    rows = ['    <rect x="%d" y="%d" width="176" height="%d" rx="6" fill="%s" '
            'stroke="#d5dbe1" stroke-width="1"/>'
            % (x0 - 12, y0 - 12, 26 * len(items) + 20, COLORS["legend_fill"]),
            '    <text x="%d" y="%d" font-size="12" font-weight="bold" fill="%s">图例</text>'
            % (x0, y0, COLORS["text"])]
    for i, it in enumerate(items):
        yy = y0 + 20 + i * 26
        color = COLORS.get(it.get("type"), COLORS["undefined"])
        end = {"activation": "url(#arr-act)", "inhibition": "url(#tee-inh)",
               "binding": "", "contains": "", "undefined": ""}.get(it.get("type"), "")
        start = "url(#dia-con)" if it.get("type") == "contains" else ""
        rows.append('    <line x1="%d" y1="%.1f" x2="%d" y2="%.1f" stroke="%s" '
                    'stroke-width="1.8" marker-end="%s" marker-start="%s"/>'
                    % (x0, yy, x0 + 34, yy, color, end, start))
        rows.append('    <text x="%d" y="%.1f" font-size="11" fill="%s">%s</text>'
                    % (x0 + 44, yy + 3, COLORS["text"], _esc(it.get("label", ""))))
    return "\n".join(rows)


def svg_inventory(path):
    try:
        root = ET.parse(path).getroot()
    except (ET.ParseError, OSError):
        return {"ok": False, "error": "SVG 无法解析"}
    return {"ok": True, "width": root.get("width"), "height": root.get("height"),
            "nodes": len([e for e in root.iter() if e.get("class") == "node"]),
            "edges": len([e for e in root.iter() if e.get("class") == "edge"]),
            "texts": len([e for e in root.iter() if _strip_ns(e.tag) == "text"]),
            "layers": [e.get("id") for e in root.iter()
                       if _strip_ns(e.tag) == "g" and (e.get("id") or "").startswith("layer-")]}


# --------------------------------------------------------------------------- #
# 导出（外部渲染器，缺失降级）
# --------------------------------------------------------------------------- #
def export_svg(svg_path, out_dir, workdir):
    inv = svg_inventory(svg_path)
    w = _dim(inv.get("width"), DEFAULT_W)
    h = _dim(inv.get("height"), DEFAULT_H)
    return [_try_png(svg_path, os.path.join(out_dir, "figure.png"), w, h),
            _try_pdf(svg_path, os.path.join(out_dir, "figure.pdf"), w, h)]


def _dim(v, default):
    try:
        return int(float(str(v).replace("px", "")))
    except (TypeError, ValueError):
        return default


def _run_tool(out, ok_note, fail_note, candidates):
    for args, tool in candidates:
        if shutil.which(args[0]) is None:
            continue
        try:
            proc = subprocess.run(args, stdout=subprocess.PIPE, stderr=subprocess.PIPE, timeout=180)
            if proc.returncode == 0 and os.path.exists(out) and os.path.getsize(out) > 0:
                return {"status": "ok", "tool": tool, "note": ok_note}
        except (OSError, subprocess.TimeoutExpired):
            continue
    return {"status": "failed", "tool": "none", "note": fail_note}


def _try_png(svg, out, w, h):
    base = {"path": os.path.basename(out), "format": "png", "width_px": w,
            "height_px": h, "dpi": 300, "color_space": "RGB", "font_check": "rasterized"}
    r = _run_tool(out, "", "缺少 rsvg-convert/inkscape/magick，PNG 未导出（保留 SVG 源）", [
        (["rsvg-convert", "-w", str(w), "-h", str(h), "-f", "png", svg, "-o", out], "rsvg-convert"),
        (["inkscape", svg, "--export-type=png", "--export-filename=" + out,
          "--export-width=%d" % w, "--export-height=%d" % h], "inkscape"),
        (["magick", "-density", "300", svg, "-resize", "%dx%d" % (w, h), out], "magick"),
        (["convert", "-density", "300", svg, "-resize", "%dx%d" % (w, h), out], "convert"),
    ])
    base.update(r)
    return base


def _try_pdf(svg, out, w, h):
    base = {"path": os.path.basename(out), "format": "pdf", "width_px": w,
            "height_px": h, "dpi": 300, "color_space": "RGB", "font_check": "vector"}
    r = _run_tool(out, "", "缺少 rsvg-convert/inkscape/magick，PDF 未导出（保留 SVG 源）", [
        (["rsvg-convert", "-f", "pdf", svg, "-o", out], "rsvg-convert"),
        (["inkscape", svg, "--export-type=pdf", "--export-filename=" + out], "inkscape"),
        (["magick", svg, out], "magick"),
        (["convert", svg, out], "convert"),
    ])
    base.update(r)
    return base


# --------------------------------------------------------------------------- #
# 校验与合并收尾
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
    for key in ("primary_outputs", "editable_source_files", "export_files", "provenance",
                "evidence_map", "sources", "uncertainty", "pending_human",
                "errors", "degradations", "change_log", "runtime"):
        if key not in res:
            errors.append("缺少字段: %s" % key)
    for f in res.get("runtime", {}).get("contract_fields", []):
        if f not in res:
            errors.append("output_contract 必需字段缺失: %s" % f)
    for src in res.get("editable_source_files", []):
        if not os.path.exists(os.path.join(output_dir, src.get("path", ""))):
            errors.append("可编辑源文件缺失: %s" % src.get("path"))
    for exp in res.get("export_files", []):
        if exp.get("status") == "ok" and not os.path.exists(os.path.join(output_dir, exp.get("path", ""))):
            errors.append("导出文件缺失: %s" % exp.get("path"))
        elif exp.get("status") == "failed":
            warnings.append("导出失败已如实记录: %s (%s)" % (exp.get("path"), exp.get("note", "")))
    for i, ev in enumerate(res.get("evidence_map", [])):
        if not ev.get("locator") or not ev.get("quote"):
            errors.append("evidence_map[%d] 缺少 locator 或 quote" % i)
    for p in res.get("provenance", []):
        if p.get("confirmed") and not p.get("evidence_id"):
            warnings.append("provenance 元素缺 evidence_id: %s" % p.get("element"))
    return errors, warnings


def merge_result(result_path, evidence_path, spec_path, input_dir):
    res = load_json(result_path) or {}
    evidence = load_json(evidence_path) or []
    spec = load_json(spec_path) or {}
    case_path, task_path, _m, _w = discover_inputs(input_dir)
    summary = scan_cases_and_tasks(case_path, task_path)
    res["case_id"] = res.get("case_id") or summary.get("case_id") or "unknown"

    provenance = []
    for n in spec.get("graph", {}).get("nodes", []):
        provenance.append({"element": n["id"], "kind": "entity",
                           "evidence_id": n.get("evidence_id"), "source_ref": n.get("source_ref"),
                           "mapping": "node label=%s" % n.get("label"),
                           "version": "v1", "confirmed": bool(n.get("evidence_id"))})
    for e in spec.get("graph", {}).get("edges", []):
        provenance.append({"element": e["id"], "kind": "relation",
                           "evidence_id": e.get("evidence_id"), "source_ref": e.get("source_ref"),
                           "mapping": "%s --%s--> %s" % (e["source"], e["type"], e["target"]),
                           "version": "v1", "confirmed": bool(e.get("evidence_id"))})
    res["provenance"] = provenance
    res["evidence_map"] = evidence
    res["sources"] = build_sources(input_dir, spec, evidence)
    res["uncertainty"] = merge_uncertainty(res.get("uncertainty", []), spec.get("uncertainty", []))
    for f in summary.get("contract_fields", []):
        res.setdefault(f, None)
    res["runtime"] = {"started_at": res.get("runtime", {}).get("started_at") or now_iso(),
                      "case_keys": summary.get("case_keys", []),
                      "contract_fields": summary.get("contract_fields", [])}

    svg_path = os.path.join(os.path.dirname(os.path.abspath(result_path)), "figure.svg")
    if os.path.exists(svg_path):
        res["editable_source_files"] = [{"path": "figure.svg", "kind": "svg",
                                         "layers": True, "editable_text": True,
                                         "note": "分层可编辑；箭头/标签可直接改文本"}]
        if not any(p.get("path") == "figure.svg" for p in res.get("primary_outputs", [])):
            res.setdefault("primary_outputs", []).insert(0, {"path": "figure.svg", "kind": "svg"})

    has_nodes = bool(spec.get("graph", {}).get("nodes"))
    export_failed = any(e.get("status") == "failed" for e in res.get("export_files", []))
    if res["status"] != "failed":
        if has_nodes and not export_failed:
            res["status"] = "complete"
        elif has_nodes:
            res["status"] = "partial"
            res["degradations"] = res.get("degradations", []) + ["PNG/PDF 导出未成功，已保留 SVG 源文件并如实记录"]
        else:
            res["status"] = "failed"
            res["errors"] = res.get("errors", []) + ["未解析出任何实体，无法成图"]
    res["change_log"] = (res.get("change_log") or []) + [{
        "time": now_iso(), "action": "merge",
        "detail": "合并 evidence_map/provenance/sources，回填 output_contract 字段"}]
    save_json(result_path, res)
    return res


def build_sources(input_dir, spec, evidence):
    refs = {}
    for ev in evidence:
        r = ev.get("source_ref") or "unknown"
        refs.setdefault(r, {"ref": r, "used_for": set()})
        refs[r]["used_for"].add(ev.get("claim_kind", "relation"))
    if spec.get("source_file"):
        refs.setdefault(spec["source_file"], {"ref": spec["source_file"], "used_for": set()})
        refs[spec["source_file"]]["used_for"].add("diagram-structure")
    out = []
    for r in sorted(refs):
        out.append({"ref": r, "path": _locate_file(input_dir, r) or r,
                    "locator": "", "used_for": sorted(refs[r]["used_for"])})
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
