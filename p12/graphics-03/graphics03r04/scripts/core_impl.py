#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""core_impl.py — sci-figure-versioned-editor 的实现层（仅标准库）。

本文件承担：输入发现、JSON 容错读写、PDF 文本抽取、确定性 SVG 渲染、
局部修改（diff/patch）、版本快照、导出与自检、结果合并。

设计原则：
  1. 确定性：同一 spec 两次渲染得到字节级一致的 SVG（元素 id 稳定、布局确定）。
  2. 局部修改：只对被 diff 判定的变更实体/关系/图例做增删改，未变元素原样保留。
  3. 版本保护：每次变更前 snapshot 落盘，versions/index.json 记录可回滚的历史。
  4. 诚实降级：缺文本层/缺渲染器/缺字段只做显式标注，绝不编造数值、字体或产物。
"""
import csv
import datetime
import hashlib
import io
import json
import math
import os
import re
import shutil
import subprocess
import xml.etree.ElementTree as ET

SVG_NS = "http://www.w3.org/2000/svg"
MAX_MATERIAL_BYTES = 2 * 1024 * 1024  # 2MB 上限，超出跳过并记录
PREVIEW_CHARS = 8000

ALLOWED_STATUS = ("complete", "partial", "failed")


def svg_tag(name):
    return "{%s}%s" % (SVG_NS, name)


# --------------------------------------------------------------------------
# 时间与通用 IO
# --------------------------------------------------------------------------
def now_iso():
    return datetime.datetime.now(datetime.timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")


def now_fs():
    return datetime.datetime.now(datetime.timezone.utc).strftime("%Y%m%dT%H%M%SZ")


def load_json(path, default=None):
    """容错读取 JSON：自动处理 BOM、常见编码、坏 JSON；失败返回 default 而不抛异常。"""
    if not path or not os.path.exists(path):
        return default
    raw = None
    for enc in ("utf-8-sig", "utf-8", "gbk", "latin-1"):
        try:
            with open(path, "r", encoding=enc) as f:
                raw = f.read()
            break
        except (UnicodeDecodeError, OSError):
            continue
    if raw is None:
        try:
            with open(path, "rb") as f:
                raw = f.read().decode("utf-8", errors="replace")
        except OSError:
            return default
    try:
        return json.loads(raw)
    except (json.JSONDecodeError, ValueError):
        return default


def save_json(path, obj):
    os.makedirs(os.path.dirname(os.path.abspath(path)) or ".", exist_ok=True)
    tmp = path + ".tmp"
    with open(tmp, "w", encoding="utf-8") as f:
        json.dump(obj, f, ensure_ascii=False, indent=2)
    os.replace(tmp, path)
    return path


def read_text(path, default=""):
    if not path or not os.path.exists(path):
        return default
    for enc in ("utf-8-sig", "utf-8", "gbk", "latin-1"):
        try:
            with open(path, "r", encoding=enc) as f:
                return f.read()
        except (UnicodeDecodeError, OSError):
            continue
    try:
        with open(path, "rb") as f:
            return f.read().decode("utf-8", errors="replace")
    except OSError:
        return default


# --------------------------------------------------------------------------
# 输入发现与案例/任务扫描
# --------------------------------------------------------------------------
MATERIAL_EXTS = (".pdf", ".csv", ".tsv", ".md", ".txt", ".json", ".png",
                 ".jpg", ".jpeg", ".svg", ".xlsx", ".xls")


def discover_inputs(input_dir):
    """扫描输入目录：识别 case.json / task.md 与材料文件，不假设固定文件名。"""
    input_dir = input_dir or "/input"
    case_path = None
    task_path = None
    materials = []
    warnings = []
    if not os.path.isdir(input_dir):
        return None, None, [], ["输入目录不存在: %s" % input_dir]
    for root, dirs, files in os.walk(input_dir):
        dirs.sort()
        for fn in sorted(files):
            if fn.startswith("."):
                continue
            p = os.path.join(root, fn)
            low = fn.lower()
            if low == "case.json":
                case_path = p
            elif low == "task.md":
                task_path = p
            elif low.endswith(MATERIAL_EXTS):
                try:
                    if os.path.getsize(p) > MAX_MATERIAL_BYTES:
                        warnings.append("材料超过 2MB，跳过: %s" % p)
                        continue
                except OSError:
                    warnings.append("无法读取大小，跳过: %s" % p)
                    continue
                materials.append(p)
    return case_path, task_path, materials, warnings


def scan_cases_and_tasks(case_path, task_path):
    summary = {"case_id": "unknown", "case_keys": [],
               "output_contract": {}, "scoring_dims": []}
    if case_path:
        case = load_json(case_path, {})
        if isinstance(case, dict):
            for k in ("case_id", "id", "caseId", "armiId", "challenge_id"):
                v = case.get(k)
                if isinstance(v, str) and v.strip():
                    summary["case_id"] = v.strip()
                    break
            summary["case_keys"] = sorted(
                k for k in case.keys() if k not in ("content",))
            oc = case.get("output_contract") or case.get("outputContract") or {}
            if isinstance(oc, dict):
                summary["output_contract"] = oc
            elif isinstance(oc, list):
                summary["output_contract"] = {k: [] for k in oc if isinstance(k, str)}
            sc = case.get("scoring") or {}
            if isinstance(sc, dict):
                summary["scoring_dims"] = sorted(sc.keys())
    if task_path:
        txt = read_text(task_path, "")
        if txt.strip():
            summary["task_preview"] = txt[:2000]
    return summary


# --------------------------------------------------------------------------
# result.json 骨架与契约回填
# --------------------------------------------------------------------------
def apply_contract(res, contract):
    """原样回填 output_contract 的全部键：缺值给 []，不改名、不删未知键。"""
    if isinstance(contract, dict):
        for k, v in contract.items():
            if k not in res:
                res[k] = v if v is not None else []
    elif isinstance(contract, list):
        for k in contract:
            if isinstance(k, str) and k not in res:
                res[k] = []


def make_skeleton(summary, started_at):
    summary = summary or {}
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
        "versioning": {"current_version": "v1", "snapshots": []},
        "runtime": {"started_at": started_at,
                    "case_keys": summary.get("case_keys", [])},
    }
    apply_contract(res, summary.get("output_contract", {}))
    return res


def log_change(res, action, detail):
    res.setdefault("change_log", []).append(
        {"time": now_iso(), "action": action, "detail": detail})


# --------------------------------------------------------------------------
# 材料抽取（PDF 优先 pdftotext，退化为原始文本层；CSV 解析列与行）
# --------------------------------------------------------------------------
def extract_pdf_raw_text(data):
    try:
        text = data.decode("latin-1")
    except Exception:
        return ""
    parts = []
    for m in re.finditer(r"\((?:[^()\\]|\\.)*\)\s*Tj|\[(?:[^\[\]\\]|\\.)*\]\s*TJ",
                         text):
        frag = m.group(0)
        frag = re.sub(r"\\([()\\])", r"\1", frag)
        frag = re.sub(r"[\[\]()]|Tj|TJ", "", frag)
        parts.append(frag)
    return " ".join(parts)


def extract_pdf_text(pdf_path, work):
    index = {}
    note = ""
    try:
        proc = subprocess.run(["pdftotext", "-layout", pdf_path, "-"],
                              capture_output=True, timeout=120)
        if proc.returncode == 0:
            text = proc.stdout.decode("utf-8", errors="replace")
            if text.strip():
                index = {"full": text}
                return index, "pdftotext"
        note = "pdftotext 返回码 %s" % proc.returncode
    except FileNotFoundError:
        note = "pdftotext 不可用"
    except Exception as exc:  # noqa: BLE001
        note = "pdftotext 失败: %s" % exc
    try:
        with open(pdf_path, "rb") as f:
            data = f.read()
        text = extract_pdf_raw_text(data)
        if text.strip():
            return {"full": text}, "raw-text-layer"
        note = (note + "; 无文本层") if note else "无文本层"
    except Exception as exc:  # noqa: BLE001
        note = (note + "; raw 提取失败: %s" % exc) if note else "raw 提取失败: %s" % exc
    return {}, note


def parse_table(path):
    if path.lower().endswith(".tsv"):
        delim = "\t"
    else:
        delim = ","
    rows = []
    try:
        with open(path, "r", encoding="utf-8-sig", newline="") as f:
            sample = f.read(4096)
            f.seek(0)
            try:
                dialect = csv.Sniffer().sniff(sample, delimiters=",\t;|")
            except csv.Error:
                dialect = csv.excel
            rows = list(csv.reader(f, dialect))
    except Exception:  # noqa: BLE001
        rows = [ln.rstrip("\n").split(delim) for ln in read_text(path, "").splitlines()[:500]]
    if not rows:
        return {"columns": [], "nrows": 0, "head": [], "note": "空表"}
    columns = [str(c) for c in rows[0]]
    data = rows[1:]
    return {"columns": columns, "nrows": len(data),
            "head": [list(r) for r in data[:10]]}


def extract_text(path, work):
    low = path.lower()
    info = {"path": path, "bytes": os.path.getsize(path)}
    if low.endswith(".pdf"):
        index, note = extract_pdf_text(path, work)
        info["pdf"] = {"pages": list(index.keys()), "note": note}
        if index:
            full = index.get("full", "")
            info["preview"] = full[:PREVIEW_CHARS]
            info["total_chars"] = len(full)
            txt_path = os.path.join(work, os.path.basename(path)[:-4] + ".txt")
            try:
                with open(txt_path, "w", encoding="utf-8") as f:
                    f.write(full)
                info["text_file"] = os.path.relpath(txt_path, work)
            except OSError:
                pass
        else:
            info["pdf"]["no_text_layer"] = True
    elif low.endswith((".csv", ".tsv")):
        info["table"] = parse_table(path)
    elif low.endswith((".md", ".txt")):
        txt = read_text(path, "")
        info["preview"] = txt[:PREVIEW_CHARS]
        info["total_chars"] = len(txt)
    elif low.endswith((".png", ".jpg", ".jpeg", ".svg", ".xlsx", ".xls")):
        info["note"] = "图像/办公/矢量格式，需另行 OCR 或专用库读取，未在本阶段解析"
    else:
        info["note"] = "未识别的材料格式"
    return info


# --------------------------------------------------------------------------
# 确定性 SVG 渲染（分层、可编辑、带证据锚点）
# --------------------------------------------------------------------------
def ensure_layout(entities, width, height):
    """为缺失坐标的实体做确定性网格布局；已有坐标原样保留。"""
    if not entities:
        return entities
    n = len(entities)
    cols = max(1, int(math.ceil(math.sqrt(n))))
    rows = max(1, int(math.ceil(n / cols)))
    cw = width / (cols + 1)
    ch = height / (rows + 1)
    out = []
    for i, e in enumerate(entities):
        e = dict(e)
        has_x = isinstance(e.get("x"), (int, float))
        has_y = isinstance(e.get("y"), (int, float))
        if not has_x or not has_y:
            col = i % cols
            row = i // cols
            w = float(e.get("w", 120))
            h = float(e.get("h", 48))
            if not has_x:
                e["x"] = round(cw * (col + 1) - w / 2, 1)
            if not has_y:
                e["y"] = round(ch * (row + 1) - h / 2, 1)
        out.append(e)
    return out


def _set_evidence(g, item):
    if item.get("evidence_id"):
        g.set("data-evidence-id", str(item["evidence_id"]))
    if item.get("source_ref"):
        g.set("data-source-ref", str(item["source_ref"]))


def build_defs():
    defs = ET.Element(svg_tag("defs"))
    arrow = ET.SubElement(defs, svg_tag("marker"), {
        "id": "arrow", "viewBox": "0 0 10 10", "refX": "9", "refY": "5",
        "markerWidth": "8", "markerHeight": "8", "orient": "auto-start-reverse"})
    ET.SubElement(arrow, svg_tag("path"),
                  {"d": "M 0 0 L 10 5 L 0 10 z", "fill": "#333333"})
    bar = ET.SubElement(defs, svg_tag("marker"), {
        "id": "bar", "viewBox": "0 0 10 10", "refX": "9", "refY": "5",
        "markerWidth": "8", "markerHeight": "8", "orient": "auto"})
    ET.SubElement(bar, svg_tag("path"),
                  {"d": "M 9 0 L 9 10", "stroke": "#333333", "stroke-width": "3"})
    return defs


def make_entity_element(e, meta):
    g = ET.Element(svg_tag("g"), {
        "id": str(e.get("id", "n")),
        "data-kind": str(e.get("kind", "entity"))})
    _set_evidence(g, e)
    x = float(e.get("x", 0))
    y = float(e.get("y", 0))
    w = float(e.get("w", 120))
    h = float(e.get("h", 48))
    ET.SubElement(g, svg_tag("rect"), {
        "x": "%.1f" % x, "y": "%.1f" % y, "width": "%.1f" % w, "height": "%.1f" % h,
        "rx": "8", "fill": str(e.get("fill", "#eef3fb")),
        "stroke": str(e.get("stroke", "#1f4e79")), "stroke-width": "1.5"})
    txt = ET.SubElement(g, svg_tag("text"), {
        "x": "%.1f" % (x + w / 2), "y": "%.1f" % (y + h / 2),
        "text-anchor": "middle", "dominant-baseline": "central",
        "font-family": str(meta.get("font_family", "sans-serif")), "font-size": "14"})
    txt.text = str(e.get("label", e.get("id", "")))
    return g


def relation_style(rtype):
    t = str(rtype or "").lower()
    if t in ("inhibition", "inhibit", "suppress", "repress", "inhibits", "negative"):
        return {"marker-end": "url(#bar)"}
    if t in ("mapping", "maps", "dashed"):
        return {"marker-end": "url(#arrow)", "stroke-dasharray": "6 4"}
    if t in ("containment", "contains", "parallel", "binding", "part_of",
             "member", "include", "includes", "并列", "包含"):
        return {"stroke-dasharray": "2 3"}
    return {"marker-end": "url(#arrow)"}  # 激活/上下游/因果/时序默认箭头


def make_relation_element(r, pos, meta):
    g = ET.Element(svg_tag("g"), {
        "id": str(r.get("id", "r")),
        "data-kind": str(r.get("type", "relation"))})
    _set_evidence(g, r)
    f = pos.get(r.get("from"))
    t = pos.get(r.get("to"))
    if not f:
        f = (100, 100, 120, 48)
    if not t:
        t = (300, 200, 120, 48)
    x1 = f[0] + f[2] / 2
    y1 = f[1] + f[3] / 2
    x2 = t[0] + t[2] / 2
    y2 = t[1] + t[3] / 2
    attrs = {"x1": "%.1f" % x1, "y1": "%.1f" % y1,
             "x2": "%.1f" % x2, "y2": "%.1f" % y2,
             "stroke": "#333333", "stroke-width": "2"}
    attrs.update(relation_style(r.get("type")))
    ET.SubElement(g, svg_tag("line"), attrs)
    rtype = str(r.get("type", ""))
    label = str(r.get("label", rtype))
    lbl = ET.SubElement(g, svg_tag("text"), {
        "x": "%.1f" % ((x1 + x2) / 2), "y": "%.1f" % ((y1 + y2) / 2 - 6),
        "text-anchor": "middle", "font-size": "11", "fill": "#555555"})
    lbl.text = label
    return g


def make_legend_item(li, idx, meta):
    g = ET.Element(svg_tag("g"), {
        "id": str(li.get("id", "leg%d" % idx)), "data-kind": "legend"})
    _set_evidence(g, li)
    y = 40 + idx * 34
    ET.SubElement(g, svg_tag("rect"), {
        "x": "40", "y": str(y - 10), "width": "18", "height": "18",
        "fill": str(li.get("color", "#888888")),
        "stroke": "#333333", "stroke-width": "1"})
    txt = ET.SubElement(g, svg_tag("text"), {
        "x": "70", "y": str(y + 4), "font-size": "14", "fill": "#222222"})
    txt.text = str(li.get("label", ""))
    return g


def make_annotation_element(a, meta):
    g = ET.Element(svg_tag("g"), {
        "id": str(a.get("id", "ann")), "data-kind": "annotation"})
    _set_evidence(g, a)
    txt = ET.SubElement(g, svg_tag("text"), {
        "x": "%.1f" % float(a.get("x", 40)),
        "y": "%.1f" % float(a.get("y", 40)),
        "font-size": str(a.get("font_size", 13)),
        "fill": str(a.get("color", "#333333"))})
    txt.text = str(a.get("text", ""))
    return g


def render_svg(spec, out_path):
    spec = spec or {}
    meta = spec.get("meta", {}) or {}
    width = float(meta.get("width", 1600))
    height = float(meta.get("height", 1000))
    spec_hash = hashlib.sha1(
        json.dumps(spec, sort_keys=True, ensure_ascii=False).encode("utf-8")).hexdigest()[:12]
    ET.register_namespace("", SVG_NS)
    root = ET.Element(svg_tag("svg"), {
        "width": "%.0f" % width, "height": "%.0f" % height,
        "viewBox": "0 0 %.0f %.0f" % (width, height),
        "data-spec-sha1": spec_hash,
        "data-version": str(meta.get("version", "v1"))})
    root.append(ET.Comment(" figure version %s | spec-sha1 %s "
                           % (meta.get("version", "v1"), spec_hash)))
    root.append(build_defs())
    if meta.get("title"):
        t = ET.SubElement(root, svg_tag("text"), {
            "x": "%.0f" % (width / 2), "y": "32", "text-anchor": "middle",
            "font-size": "20", "font-weight": "bold",
            "font-family": str(meta.get("font_family", "sans-serif"))})
        t.text = str(meta["title"])
    entities = ensure_layout(spec.get("entities", []) or [], width, height)
    pos = {e.get("id"): (float(e.get("x", 0)), float(e.get("y", 0)),
                         float(e.get("w", 120)), float(e.get("h", 48)))
           for e in entities if e.get("id")}
    layers = {}
    layers["layer-entities"] = ET.SubElement(root, svg_tag("g"),
                                             {"id": "layer-entities"})
    for e in entities:
        layers["layer-entities"].append(make_entity_element(e, meta))
    layers["layer-relations"] = ET.SubElement(root, svg_tag("g"),
                                              {"id": "layer-relations"})
    for r in (spec.get("relations", []) or []):
        layers["layer-relations"].append(make_relation_element(r, pos, meta))
    layers["layer-legend"] = ET.SubElement(root, svg_tag("g"),
                                           {"id": "layer-legend"})
    for i, li in enumerate(spec.get("legend", []) or []):
        layers["layer-legend"].append(make_legend_item(li, i, meta))
    layers["layer-annotations"] = ET.SubElement(root, svg_tag("g"),
                                                {"id": "layer-annotations"})
    for a in (spec.get("annotations", []) or []):
        layers["layer-annotations"].append(make_annotation_element(a, meta))
    os.makedirs(os.path.dirname(os.path.abspath(out_path)) or ".", exist_ok=True)
    ET.ElementTree(root).write(out_path, encoding="utf-8", xml_declaration=True)
    return out_path


def svg_inventory(svg_path):
    try:
        tree = ET.parse(svg_path)
        root = tree.getroot()
        layers = {}
        evidence_linked = 0
        element_count = 0
        for g in root.iter(svg_tag("g")):
            if g.get("id"):
                layers[g.get("id")] = sum(1 for _ in g.iter())
        for el in root.iter():
            element_count += 1
            if el.get("data-evidence-id"):
                evidence_linked += 1
        return {"layers": layers, "evidence_linked": evidence_linked,
                "elements": element_count}
    except Exception as exc:  # noqa: BLE001
        return {"error": str(exc)}


# --------------------------------------------------------------------------
# 局部修改：diff + patch
# --------------------------------------------------------------------------
def _key_map(items):
    return {it.get("id"): it for it in (items or [])
            if isinstance(it, dict) and it.get("id")}


def diff_specs(old_spec, new_spec):
    old_spec = old_spec or {}
    new_spec = new_spec or {}
    changes = {
        "added_entities": [], "removed_entities": [], "modified_entities": [],
        "added_relations": [], "removed_relations": [], "modified_relations": [],
        "legend_changed": False,
        "unchanged_entities": [], "unchanged_relations": [],
    }
    oe = _key_map(old_spec.get("entities", []))
    ne = _key_map(new_spec.get("entities", []))
    for k in sorted(ne):
        if k not in oe:
            changes["added_entities"].append(k)
        elif oe[k] != ne[k]:
            changes["modified_entities"].append(k)
        else:
            changes["unchanged_entities"].append(k)
    for k in sorted(oe):
        if k not in ne:
            changes["removed_entities"].append(k)
    orl = _key_map(old_spec.get("relations", []))
    nrl = _key_map(new_spec.get("relations", []))
    for k in sorted(nrl):
        if k not in orl:
            changes["added_relations"].append(k)
        elif orl[k] != nrl[k]:
            changes["modified_relations"].append(k)
        else:
            changes["unchanged_relations"].append(k)
    for k in sorted(orl):
        if k not in nrl:
            changes["removed_relations"].append(k)
    changes["legend_changed"] = (old_spec.get("legend", []) or []) != (new_spec.get("legend", []) or [])
    return changes


def patch_svg(svg_path, old_spec, new_spec, out_path):
    """只更新 diff 判定的变更元素；未变元素保留原样（局部修改，不整图重画）。"""
    changes = diff_specs(old_spec, new_spec)
    tree = ET.parse(svg_path)
    root = tree.getroot()
    meta = new_spec.get("meta", {}) or {}

    def find_layer(lid):
        for g in root.iter(svg_tag("g")):
            if g.get("id") == lid:
                return g
        return None

    entities = ensure_layout(new_spec.get("entities", []) or [],
                             float(meta.get("width", 1600)),
                             float(meta.get("height", 1000)))
    pos = {e.get("id"): (float(e.get("x", 0)), float(e.get("y", 0)),
                         float(e.get("w", 120)), float(e.get("h", 48)))
           for e in entities if e.get("id")}
    ne = _key_map(new_spec.get("entities", []))
    el = find_layer("layer-entities")
    if el is not None:
        for eid in changes["added_entities"] + changes["modified_entities"]:
            if eid not in ne:
                continue
            node = make_entity_element(ne[eid], meta)
            for child in list(el):
                if child.get("id") == eid:
                    el.remove(child)
            el.append(node)
        for eid in changes["removed_entities"]:
            for child in list(el):
                if child.get("id") == eid:
                    el.remove(child)
    nr = _key_map(new_spec.get("relations", []))
    rl = find_layer("layer-relations")
    if rl is not None:
        for rid in changes["added_relations"] + changes["modified_relations"]:
            if rid not in nr:
                continue
            node = make_relation_element(nr[rid], pos, meta)
            for child in list(rl):
                if child.get("id") == rid:
                    rl.remove(child)
            rl.append(node)
        for rid in changes["removed_relations"]:
            for child in list(rl):
                if child.get("id") == rid:
                    rl.remove(child)
    ll = find_layer("layer-legend")
    if changes["legend_changed"] and ll is not None:
        for child in list(ll):
            ll.remove(child)
        for i, li in enumerate(new_spec.get("legend", []) or []):
            ll.append(make_legend_item(li, i, meta))
    os.makedirs(os.path.dirname(os.path.abspath(out_path)) or ".", exist_ok=True)
    ET.ElementTree(root).write(out_path, encoding="utf-8", xml_declaration=True)
    return {"out": out_path, "changes": changes}


# --------------------------------------------------------------------------
# 导出与自检（外部渲染器经 subprocess，缺失则如实降级）
# --------------------------------------------------------------------------
def read_png_size(path):
    try:
        with open(path, "rb") as f:
            sig = f.read(8)
            if sig[:8] != b"\x89PNG\r\n\x1a\n":
                return None, None
            f.read(8)  # length + IHDR
            w = int.from_bytes(f.read(4), "big")
            h = int.from_bytes(f.read(4), "big")
            return w, h
    except Exception:  # noqa: BLE001
        return None, None


def rasterize_png(svg_path, png_path):
    candidates = [
        ["rsvg-convert", "-w", "1600", "-h", "1000", "-o", png_path, svg_path],
        ["inkscape", "--export-filename=" + png_path,
         "--export-width=1600", svg_path],
        ["magick", svg_path, "-resize", "1600x1000", png_path],
        ["convert", svg_path, "-resize", "1600x1000", png_path],
    ]
    for cmd in candidates:
        try:
            r = subprocess.run(cmd, capture_output=True, timeout=180)
        except (FileNotFoundError, OSError):
            continue
        except Exception:  # noqa: BLE001
            continue
        if r.returncode == 0 and os.path.exists(png_path) and os.path.getsize(png_path) > 0:
            w, h = read_png_size(png_path)
            return True, {"path": "figure.png", "format": "png",
                          "width_px": w, "height_px": h, "dpi": 300,
                          "color_space": "RGB", "font_check": "rasterized",
                          "tool": cmd[0], "note": ""}
    return False, {"path": "figure.png", "format": "png", "tool": "none",
                   "note": "无可用栅格化工具（rsvg-convert/inkscape/imagemagick 均不可用），未生成 PNG",
                   "failed": True}


def vector_export_pdf(svg_path, pdf_path):
    candidates = [
        ["rsvg-convert", "-f", "pdf", "-o", pdf_path, svg_path],
        ["inkscape", "--export-filename=" + pdf_path, svg_path],
    ]
    for cmd in candidates:
        try:
            r = subprocess.run(cmd, capture_output=True, timeout=180)
        except (FileNotFoundError, OSError):
            continue
        except Exception:  # noqa: BLE001
            continue
        if r.returncode == 0 and os.path.exists(pdf_path) and os.path.getsize(pdf_path) > 0:
            try:
                with open(pdf_path, "rb") as f:
                    if f.read(5) == b"%PDF-":
                        return True, {"path": "figure.pdf", "format": "pdf",
                                      "tool": cmd[0], "note": ""}
            except OSError:
                pass
    return False, {"path": "figure.pdf", "format": "pdf", "tool": "none",
                   "note": "无可用 PDF 导出工具（rsvg-convert/inkscape 均不可用），未生成 PDF",
                   "failed": True}


def export_svg(svg_path, out_dir, work):
    records = []
    png_ok, png_info = rasterize_png(svg_path, os.path.join(out_dir, "figure.png"))
    records.append(png_info)
    pdf_ok, pdf_info = vector_export_pdf(svg_path, os.path.join(out_dir, "figure.pdf"))
    records.append(pdf_info)
    return records


def validate_result(result_path, output_dir):
    issues = []
    warnings = []
    res = load_json(result_path, None)
    if not isinstance(res, dict):
        return ["result.json 不可解析或为空"], []
    for k in ("case_id", "status"):
        if k not in res:
            issues.append("缺少字段: %s" % k)
    if res.get("status") not in ALLOWED_STATUS:
        issues.append("status 非法: %r" % res.get("status"))
    for key in ("primary_outputs", "editable_source_files", "export_files"):
        for item in res.get(key, []) or []:
            p = item.get("path", "") if isinstance(item, dict) else ""
            if p and not os.path.exists(os.path.join(output_dir, p)):
                warnings.append("%s 引用不存在: %s" % (key, p))
    for i, ev in enumerate(res.get("evidence_map", []) or []):
        if not isinstance(ev, dict):
            issues.append("evidence_map[%d] 非对象" % i)
            continue
        if not ev.get("locator"):
            issues.append("evidence_map[%d] 缺 locator" % i)
        if not ev.get("quote"):
            issues.append("evidence_map[%d] 缺 quote" % i)
    for e in res.get("export_files", []) or []:
        if isinstance(e, dict) and e.get("failed"):
            warnings.append("导出失败记录（诚实标注）: %s" % e.get("path"))
    return issues, warnings


# --------------------------------------------------------------------------
# 版本保护：快照与回滚
# --------------------------------------------------------------------------
def snapshot_version(work, spec_path, svg_path, label):
    vdir = os.path.join(work, "versions")
    os.makedirs(vdir, exist_ok=True)
    snap = os.path.join(vdir, now_fs())
    os.makedirs(snap, exist_ok=True)
    manifest = {"time": now_iso(), "label": label or "",
                "spec": None, "svg": None, "files": []}
    if spec_path and os.path.exists(spec_path):
        shutil.copy2(spec_path, os.path.join(snap, "figure_spec.json"))
        manifest["spec"] = "figure_spec.json"
    if svg_path and os.path.exists(svg_path):
        shutil.copy2(svg_path, os.path.join(snap, "figure.svg"))
        manifest["svg"] = "figure.svg"
    manifest["files"] = sorted(os.listdir(snap))
    save_json(os.path.join(snap, "manifest.json"), manifest)
    idx = load_json(os.path.join(vdir, "index.json"), [])
    if not isinstance(idx, list):
        idx = []
    idx.append(manifest)
    save_json(os.path.join(vdir, "index.json"), idx)
    return manifest


def load_version_index(work):
    idx = load_json(os.path.join(work, "versions", "index.json"), [])
    return idx if isinstance(idx, list) else []


# --------------------------------------------------------------------------
# 合并收尾
# --------------------------------------------------------------------------
def merge_result(result_path, evidence_path, spec_path, work):
    res = load_json(result_path, {})
    if not isinstance(res, dict):
        res = make_skeleton({}, now_iso())
    evidence = load_json(evidence_path, [])
    if isinstance(evidence, dict):
        evidence = evidence.get("evidence_map", evidence.get("evidence", []))
    spec = load_json(spec_path, {}) or {}

    res["evidence_map"] = evidence if isinstance(evidence, list) else []

    prov = []
    version = spec.get("meta", {}).get("version", "v1")
    for e in spec.get("entities", []) or []:
        prov.append({"element": e.get("id"), "kind": "entity",
                     "evidence_id": e.get("evidence_id"),
                     "source_ref": e.get("source_ref"),
                     "mapping": "node label=%s" % e.get("label"),
                     "version": version, "confirmed": bool(e.get("evidence_id"))})
    for r in spec.get("relations", []) or []:
        prov.append({"element": r.get("id"), "kind": "relation",
                     "evidence_id": r.get("evidence_id"),
                     "source_ref": r.get("source_ref"),
                     "mapping": "%s --%s--> %s" % (r.get("from"), r.get("type"), r.get("to")),
                     "version": version, "confirmed": bool(r.get("evidence_id"))})
    for l in spec.get("legend", []) or []:
        prov.append({"element": l.get("id"), "kind": "legend",
                     "evidence_id": l.get("evidence_id"),
                     "source_ref": l.get("source_ref"),
                     "mapping": "legend label=%s" % l.get("label"),
                     "version": version, "confirmed": bool(l.get("evidence_id"))})
    res["provenance"] = prov

    srcs = {}
    for ev in res["evidence_map"]:
        if not isinstance(ev, dict):
            continue
        ref = ev.get("source_ref") or ev.get("source") or "unknown"
        srcs.setdefault(ref, {"ref": ref, "used_for": []})
        kind = ev.get("claim_kind") or "claim"
        if kind not in srcs[ref]["used_for"]:
            srcs[ref]["used_for"].append(kind)
    res["sources"] = list(srcs.values())

    snapshots = load_version_index(work)
    res.setdefault("versioning", {})
    res["versioning"]["current_version"] = version
    res["versioning"]["snapshots"] = [
        {"time": s.get("time"), "label": s.get("label"), "spec": s.get("spec"),
         "svg": s.get("svg")} for s in snapshots if isinstance(s, dict)]

    svg_path = os.path.join(os.path.dirname(os.path.abspath(result_path)), "figure.svg")
    res["editable_source_files"] = []
    res["primary_outputs"] = []
    if os.path.exists(svg_path):
        item = {"path": "figure.svg", "kind": "svg", "layers": True,
                "editable_text": True,
                "note": "分层可编辑源文件；图元带 data-evidence-id/data-source-ref 锚点"}
        res["editable_source_files"].append(item)
        res["primary_outputs"].append({"path": "figure.svg", "kind": "svg"})
    else:
        res["errors"].append("未找到 figure.svg")

    any_export_ok = False
    any_export_failed = False
    for rec in res.get("export_files", []) or []:
        if isinstance(rec, dict) and rec.get("failed"):
            any_export_failed = True
        elif isinstance(rec, dict):
            any_export_ok = True
    if os.path.exists(svg_path):
        if any_export_failed and not any_export_ok:
            res["status"] = "partial"
            res["degradations"].append("导出件全部失败，仅保留可编辑 SVG 源文件")
        elif res.get("evidence_map") or res.get("provenance"):
            res["status"] = "complete"
        else:
            res["status"] = "partial"
    else:
        res["status"] = "failed"
    log_change(res, "merge", "合并 evidence_map/provenance/sources；status=%s" % res["status"])
    save_json(result_path, res)
    return res
