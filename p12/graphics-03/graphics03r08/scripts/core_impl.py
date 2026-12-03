#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""core_impl.py — sci-figure-local-edit 实现层（纯 Python 标准库）。

设计取向：局部修改 + 连续版本保护 + 证据溯源。
  1. 局部修改：在 base SVG 上按 patch（定向操作）只改局部，未触碰字节逐字保留；
     无 base 时按 figure_spec 确定性生成分层可编辑 SVG。
  2. 版本保护：每次 merge 把当前产物快照进 version_history/，version 递增，
     change_log 追加 before/after 哈希与 diff 摘要，可追溯、可回滚。
  3. 证据溯源：evidence_map 每条必含 locator + 逐字 quote；图元写 data-evidence-id
     与证据互指，validate 强制核验。
"""
import difflib
import hashlib
import json
import math
import os
import re
import shutil
import struct
import subprocess
import sys
import time
from datetime import datetime, timezone

# --------------------------------------------------------------------------- #
# 基础工具
# --------------------------------------------------------------------------- #
MAX_TEXT_BYTES = 2 * 1024 * 1024
MATERIAL_EXT = {".pdf", ".png", ".jpg", ".jpeg", ".svg", ".txt", ".md",
                ".csv", ".tsv", ".json", ".yaml", ".yml", ".docx", ".pptx",
                ".xlsx"}
STATUS_OK = {"complete", "partial", "failed", "ok", "insufficient_evidence",
             "input_error"}
sentinel = object()


def now_iso():
    return datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")


def read_text(path):
    """按 utf-8-sig → utf-8 → latin-1 顺序容错读取文本。"""
    with open(path, "rb") as f:
        raw = f.read()
    for enc in ("utf-8-sig", "utf-8", "latin-1"):
        try:
            return raw.decode(enc), enc
        except UnicodeDecodeError:
            continue
    return raw.decode("utf-8", "replace"), "utf-8-replace"


def save_text(path, text):
    d = os.path.dirname(os.path.abspath(path))
    os.makedirs(d, exist_ok=True)
    with open(path, "w", encoding="utf-8") as f:
        f.write(text)


def load_json(path, default=None):
    try:
        txt, _ = read_text(path)
        return json.loads(txt)
    except Exception:
        return default


def save_json(path, obj):
    d = os.path.dirname(os.path.abspath(path))
    os.makedirs(d, exist_ok=True)
    tmp = path + ".tmp"
    with open(tmp, "w", encoding="utf-8") as f:
        json.dump(obj, f, ensure_ascii=False, indent=2)
        f.write("\n")
    os.replace(tmp, path)


def sha256_file(path):
    h = hashlib.sha256()
    with open(path, "rb") as f:
        for chunk in iter(lambda: f.read(65536), b""):
            h.update(chunk)
    return h.hexdigest()


def sha256_bytes(b):
    return hashlib.sha256(b).hexdigest()


def xml_escape(s):
    return (str(s).replace("&", "&amp;").replace("<", "&lt;")
            .replace(">", "&gt;").replace('"', "&quot;").replace("'", "&apos;"))


def resolve_path(p, spec_path, input_dir, work_dir):
    if os.path.isabs(p):
        return p
    cands = [os.path.join(os.path.dirname(os.path.abspath(spec_path)), p),
             os.path.join(input_dir, p),
             os.path.join(work_dir, p), p]
    for c in cands:
        if os.path.exists(c):
            return c
    return cands[0]


# --------------------------------------------------------------------------- #
# 输入发现与契约
# --------------------------------------------------------------------------- #
def discover_inputs(input_dir):
    case_path = task_path = None
    materials, warnings = [], []
    if not os.path.isdir(input_dir):
        warnings.append("输入目录不存在: %s" % input_dir)
        return case_path, task_path, materials, warnings
    for root, dirs, files in os.walk(input_dir):
        dirs[:] = [d for d in dirs if not d.startswith(".")]
        for fn in sorted(files):
            p = os.path.join(root, fn)
            low = fn.lower()
            if low == "case.json":
                case_path = p
            elif low == "task.md":
                task_path = p
            else:
                ext = os.path.splitext(low)[1]
                if ext in MATERIAL_EXT:
                    try:
                        size = os.path.getsize(p)
                    except OSError:
                        continue
                    if ext in (".png", ".jpg", ".jpeg", ".pdf") or size <= MAX_TEXT_BYTES:
                        materials.append(p)
                    else:
                        warnings.append("超大文本文件已跳过: %s" % p)
    return case_path, task_path, materials, warnings


def extract_contract_keys(data):
    keys = []
    c = data.get("output_contract") or data.get("outputContract") or {}
    if isinstance(c, dict):
        for k in ("fields", "required", "keys", "outputs", "contract"):
            v = c.get(k)
            if isinstance(v, list):
                keys.extend([str(x) for x in v])
        if not keys:
            keys = [str(k) for k in c.keys()
                    if k not in ("description", "type", "note", "_comment", "help")]
    elif isinstance(c, list):
        keys = [str(x) for x in c]
    return keys


def read_case(case_path):
    info = {"case_id": "unknown", "contract_keys": [], "materials": [],
            "extra": {}}
    if not case_path or not os.path.exists(case_path):
        return info
    data = load_json(case_path, {}) or {}
    info["case_id"] = str(data.get("case_id") or data.get("id")
                          or data.get("challenge_id") or "unknown")
    info["contract_keys"] = extract_contract_keys(data)
    info["extra"] = data
    mats = data.get("materials") or data.get("input_files") or data.get("inputs") or []
    if isinstance(mats, dict):
        mats = list(mats.values())
    if isinstance(mats, list):
        info["materials"] = [str(x) for x in mats]
    return info


def scan_cases_and_tasks(case_path, task_path):
    ci = read_case(case_path)
    task_keys = []
    if task_path and os.path.exists(task_path):
        try:
            txt, _ = read_text(task_path)
            task_keys = sorted(set(re.findall(r"challenge[-_]?[\w-]+", txt)))
        except Exception:
            task_keys = []
    return {"case_id": ci["case_id"], "case_keys": ci["contract_keys"],
            "task_keys": task_keys, "contract_keys": ci["contract_keys"],
            "materials_declared": ci["materials"]}


def make_skeleton(case_id, contract_keys, started_at):
    res = {
        "case_id": case_id or "unknown",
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
        "runtime": {"started_at": started_at, "case_keys": list(contract_keys),
                    "version": 0},
        "versions": [],
    }
    for k in contract_keys:
        res.setdefault(k, None)
    res["change_log"].append({
        "time": started_at, "version": 0, "action": "scaffold",
        "detail": "partial 结果骨架先落盘；后续阶段只做增量改进"})
    return res


# --------------------------------------------------------------------------- #
# PDF / 材料抽取
# --------------------------------------------------------------------------- #
def which_tool(names):
    for n in names:
        p = shutil.which(n)
        if p:
            return p
    return None


def extract_pdf_text(path, work_dir):
    pages, note = {}, ""
    exe = which_tool(["pdftotext"])
    if exe:
        out = os.path.join(work_dir, os.path.basename(path) + ".txt")
        try:
            r = subprocess.run([exe, "-layout", path, out],
                               stdout=subprocess.DEVNULL,
                               stderr=subprocess.DEVNULL, timeout=90)
            if r.returncode == 0 and os.path.exists(out):
                txt, _ = read_text(out)
                pages = split_pdf_pages(txt)
                note = "pdftotext -layout"
        except Exception as e:
            note = "pdftotext 失败: %s" % e
    if not pages:
        note += "；无文本层，需 pdftoppm/OCR 并标注识别来源"
    return pages, note.strip("；")


def split_pdf_pages(txt):
    pages = {}
    cur, buf = 1, []
    for line in txt.splitlines():
        if line.startswith("\f"):
            pages[cur] = "\n".join(buf)
            cur += 1
            buf = []
        else:
            buf.append(line)
    if buf or cur == 1:
        pages[cur] = "\n".join(buf)
    return {k: v for k, v in pages.items() if v.strip()}


# --------------------------------------------------------------------------- #
# SVG 生成（无 base 时）与局部 patch
# --------------------------------------------------------------------------- #
KIND_COLOR = {
    "entity": ("#eef3fb", "#2b5ea7"),
    "gene": ("#eaf2fb", "#2456a6"),
    "protein": ("#e8f4f1", "#1f7a68"),
    "process": ("#eaf6ee", "#2e7d4f"),
    "data": ("#fff6e5", "#a86a12"),
    "outcome": ("#f6eefb", "#7a3ba8"),
    "default": ("#f2f2f2", "#555555"),
}


def kind_color(kind):
    for k in (kind, "default"):
        if k in KIND_COLOR:
            return KIND_COLOR[k]
    return KIND_COLOR["default"]


def topo_layers(entities, relations):
    ids = [e["id"] for e in entities]
    adj = {i: [] for i in ids}
    indeg = {i: 0 for i in ids}
    for r in relations:
        f, t = r.get("from"), r.get("to")
        if f in adj and t in adj:
            adj[f].append(t)
            indeg[t] += 1
    layer, lvl = {}, 0
    frontier = [i for i in ids if indeg[i] == 0]
    while frontier:
        for i in frontier:
            layer[i] = lvl
        nxt = []
        for i in frontier:
            for j in adj[i]:
                indeg[j] -= 1
                if indeg[j] == 0:
                    nxt.append(j)
        frontier, lvl = nxt, lvl + 1
    for i in ids:
        if i not in layer:
            layer[i] = lvl
    return layer


def assign_positions(entities, relations, W, H):
    pos = {}
    for e in entities:
        if isinstance(e.get("x"), (int, float)) and isinstance(e.get("y"), (int, float)):
            pos[e["id"]] = (float(e["x"]), float(e["y"]))
    layers = topo_layers(entities, relations)
    cols = max(layers.values()) + 1 if layers else 1
    counts, used = {}, {}
    for e in entities:
        if e["id"] in pos:
            continue
        l = layers.get(e["id"], 0)
        counts[l] = counts.get(l, 0) + 1
    margin, top, bottom = 150.0, 150.0, float(H) - 220.0
    colw = (W - 2 * margin) / max(1, cols)
    for e in entities:
        if e["id"] in pos:
            continue
        l = layers.get(e["id"], 0)
        n = counts.get(l, 1)
        idx = used.get(l, 0)
        used[l] = idx + 1
        x = margin + l * colw + colw / 2.0
        avail = max(60.0, bottom - top)
        y = top + avail * (idx + 0.5) / n if n > 1 else (top + bottom) / 2.0
        pos[e["id"]] = (x, y)
    return pos


def _node_svg(eid, label, x, y, kind, evid, src):
    w = max(96, min(380, len(str(label)) * 16 + 46))
    h = 48.0
    rx, ry = x - w / 2.0, y - h / 2.0
    fill, stroke = kind_color(kind)
    ev = (' data-evidence-id="%s" data-source-ref="%s"' % (evid, src)) if evid else ""
    return ("<g id=\"node-%s\" class=\"entity\" data-kind=\"%s\"%s>\n"
            "  <rect x=\"%.1f\" y=\"%.1f\" width=\"%.1f\" height=\"%.1f\" rx=\"8\" "
            "fill=\"%s\" stroke=\"%s\" stroke-width=\"1.5\"/>\n"
            "  <text id=\"node-%s-label\" x=\"%.1f\" y=\"%.1f\" text-anchor=\"middle\" "
            "dominant-baseline=\"middle\" font-family=\"Arial, sans-serif\" "
            "font-size=\"15\" fill=\"#111111\">%s</text>\n</g>"
            % (eid, kind, ev, rx, ry, w, h, fill, stroke, eid, x, y,
               xml_escape(label))), w, h


def _rel_svg(r, pos):
    f, t = pos[r["from"]], pos[r["to"]]
    typ = (r.get("type") or "links").lower()
    if r["from"] == r["to"]:
        x, y = f
        return ("<g id=\"rel-%s\" class=\"relation\" data-type=\"%s\"%s>\n"
                "  <path d=\"M %.1f %.1f C %.1f %.1f, %.1f %.1f, %.1f %.1f\" "
                "fill=\"none\" stroke=\"#555555\" stroke-width=\"1.5\"/>\n</g>"
                % (r.get("id", r["from"]), typ,
                   (" data-evidence-id=\"%s\"" % r["evidence_id"]) if r.get("evidence_id") else "",
                   x, y - 24, x + 40, y - 60, x, y - 24))
    dx, dy = t[0] - f[0], t[1] - f[1]
    L = math.hypot(dx, dy) or 1.0
    ux, uy = dx / L, dy / L
    x1, y1 = f[0] + ux * 34, f[1] + uy * 30
    x2, y2 = t[0] - ux * 38, t[1] - uy * 34
    if typ in ("activates", "activation", "upregulates", "promotes"):
        stroke, marker, dash = "#2e7d4f", "arrow-act", ""
    elif typ in ("inhibits", "inhibition", "suppresses", "downregulates"):
        stroke, marker, dash = "#c0392b", "bar", " stroke-dasharray=\"6,4\""
    else:
        stroke, marker, dash = "#555555", "arrow", ""
    ev = (" data-evidence-id=\"%s\"" % r["evidence_id"]) if r.get("evidence_id") else ""
    label = r.get("label") or ""
    s = ("<g id=\"rel-%s\" class=\"relation\" data-type=\"%s\"%s>\n"
         "  <path d=\"M %.1f %.1f L %.1f %.1f\" fill=\"none\" stroke=\"%s\" "
         "stroke-width=\"1.8\"%s marker-end=\"url(#%s)\"/>\n"
         % (r.get("id", "%s-%s" % (r["from"], r["to"])), typ, ev,
            x1, y1, x2, y2, stroke, dash, marker))
    if label:
        mx, my = (f[0] + t[0]) / 2.0 + uy * 16, (f[1] + t[1]) / 2.0 - ux * 16
        s += ("  <text x=\"%.1f\" y=\"%.1f\" text-anchor=\"middle\" font-family=\"Arial\" "
              "font-size=\"13\" fill=\"#333333\">%s</text>\n"
              % (mx, my, xml_escape(label)))
    s += "</g>"
    return s


def _legend_svg(items, W, H):
    x = 150.0
    y = float(H) - 120.0
    out = ["<g id=\"layer-legend\" class=\"legend\">",
           "  <text x=\"150\" y=\"%.1f\" font-family=\"Arial\" font-size=\"15\" "
           "font-weight=\"bold\" fill=\"#111111\">Legend</text>" % (y - 8)]
    for it in items:
        fill = it.get("color") or "#888888"
        label = it.get("label") or ""
        mapping = it.get("mapping") or ""
        ev = (" data-evidence-id=\"%s\"" % it["evidence_id"]) if it.get("evidence_id") else ""
        out.append("  <g class=\"legend-item\"%s>" % ev)
        out.append("    <rect x=\"%.1f\" y=\"%.1f\" width=\"16\" height=\"16\" "
                   "rx=\"2\" fill=\"%s\" stroke=\"#555555\"/>" % (x, y - 12, fill))
        out.append("    <text x=\"%.1f\" y=\"%.1f\" font-family=\"Arial\" "
                   "font-size=\"13\" fill=\"#222222\">%s</text>"
                   % (x + 22, y, xml_escape("%s  %s" % (label, mapping))))
        out.append("  </g>")
        x += 60 + max(60, len(str(label)) * 13 + 60)
        if x > W - 160:
            x = 150.0
            y += 28.0
    out.append("</g>")
    return "\n".join(out)


def generate_svg(spec):
    W = int(spec.get("layout", {}).get("width", 1600))
    H = int(spec.get("layout", {}).get("height", 1000))
    title = spec.get("layout", {}).get("title", "")
    entities = spec.get("entities", [])
    relations = spec.get("relations", [])
    legend = spec.get("legend", [])
    annotations = spec.get("annotations", [])
    meta = spec.get("meta", {})
    pos = assign_positions(entities, relations, W, H)
    parts = [
        '<?xml version="1.0" encoding="UTF-8"?>',
        '<!-- version: v%s | created: %s | source: generated-from-figure_spec -->'
        % (meta.get("version", 1), now_iso()),
        '<svg xmlns="http://www.w3.org/2000/svg" width="%d" height="%d" '
        'viewBox="0 0 %d %d" font-family="Arial, sans-serif">' % (W, H, W, H),
        "  <rect x=\"0\" y=\"0\" width=\"%d\" height=\"%d\" fill=\"#ffffff\"/>" % (W, H),
        "  <defs>",
        "    <marker id=\"arrow\" markerWidth=\"10\" markerHeight=\"8\" refX=\"9\" refY=\"4\" "
        "orient=\"auto\" markerUnits=\"userSpaceOnUse\"><path d=\"M0,0 L10,4 L0,8 z\" "
        "fill=\"#555555\"/></marker>",
        "    <marker id=\"arrow-act\" markerWidth=\"10\" markerHeight=\"8\" refX=\"9\" refY=\"4\" "
        "orient=\"auto\" markerUnits=\"userSpaceOnUse\"><path d=\"M0,0 L10,4 L0,8 z\" "
        "fill=\"#2e7d4f\"/></marker>",
        "    <marker id=\"bar\" markerWidth=\"12\" markerHeight=\"12\" refX=\"6\" refY=\"6\" "
        "orient=\"auto\" markerUnits=\"userSpaceOnUse\"><path d=\"M2,0 L2,12\" "
        "stroke=\"#c0392b\" stroke-width=\"4\"/></marker>",
        "  </defs>",
    ]
    if title:
        parts.append("  <text x=\"%d\" y=\"56\" text-anchor=\"middle\" "
                     "font-family=\"Arial\" font-size=\"22\" font-weight=\"bold\" "
                     "fill=\"#111111\">%s</text>" % (W / 2.0, xml_escape(title)))
    parts.append("  <g id=\"layer-entities\">")
    for e in entities:
        x, y = pos[e["id"]]
        n, _w, _h = _node_svg(e["id"], e.get("label", e["id"]), x, y,
                              e.get("kind", "entity"), e.get("evidence_id"),
                              e.get("source_ref"))
        parts.append("  " + n.replace("\n", "\n  "))
    parts.append("  </g>")
    parts.append("  <g id=\"layer-relations\">")
    for r in relations:
        if r.get("from") in pos and r.get("to") in pos:
            parts.append("  " + _rel_svg(r, pos).replace("\n", "\n  "))
    parts.append("  </g>")
    if legend:
        parts.append("  " + _legend_svg(legend, W, H).replace("\n", "\n  "))
    if annotations:
        parts.append("  <g id=\"layer-annotations\">")
        ay = 120.0
        for i, a in enumerate(annotations):
            ax = a.get("x", 150.0)
            yy = a.get("y", ay + i * 24)
            ev = (" data-evidence-id=\"%s\"" % a["evidence_id"]) if a.get("evidence_id") else ""
            parts.append("    <text x=\"%.1f\" y=\"%.1f\" font-family=\"Arial\" "
                         "font-size=\"13\" fill=\"#555555\"%s>%s</text>"
                         % (ax, yy, ev, xml_escape(a.get("text", ""))))
        parts.append("  </g>")
    parts.append("</svg>")
    return "\n".join(parts) + "\n"


# --- 局部 patch（在 base SVG 原文上定向修改，其余字节不变） --- #
def _find_open_by_id(svg, sel, tag):
    if tag:
        pat = re.compile(r'(<[A-Za-z][^>]*\bid=["\']' + re.escape(sel) +
                         r'["\'][^>]*>)')
    else:
        pat = re.compile(r'(<[A-Za-z][^>]*\bid=["\']' + re.escape(sel) +
                         r'["\'][^>]*>)')
    return pat.search(svg)


def _set_text(svg, sel, text, tag="text"):
    if str(sel).startswith("text="):
        old = str(sel)[5:]
        pat = re.compile(r'(<' + re.escape(tag) + r'[^>]*>)(\s*)' +
                         re.escape(old) + r'(\s*)(</' + re.escape(tag) + r'\s*>)')
        m = pat.search(svg)
        if not m:
            return svg, False
        return (svg[:m.start()] + m.group(1) + m.group(2) + xml_escape(text) +
                m.group(3) + m.group(4) + svg[m.end():], True)
    pat = re.compile(r'(<' + re.escape(tag) + r'[^>]*\bid=["\']' +
                     re.escape(sel) + r'["\'][^>]*>)(.*?)(</' +
                     re.escape(tag) + r'\s*>)', re.S)
    m = pat.search(svg)
    if not m:
        return svg, False
    return (svg[:m.start()] + m.group(1) + xml_escape(text) + m.group(3) +
            svg[m.end():], True)


def _set_attr(svg, sel, attr, value, tag=None):
    m = _find_open_by_id(svg, sel, tag)
    if not m:
        return svg, False
    opentag = m.group(1)
    aval = '%s="%s"' % (attr, xml_escape(value))
    apat = re.compile(r'\b' + re.escape(attr) + r'\s*=\s*"[^"]*"')
    if apat.search(opentag):
        newopen = apat.sub(lambda _: aval, opentag)
    else:
        newopen = opentag[:-1] + " " + aval + ">"
    return svg[:m.start()] + newopen + svg[m.end():], True


def _delete_element(svg, sel, tag=None):
    if tag:
        pat = re.compile(r'(<' + re.escape(tag) + r'[^>]*\bid=["\']' +
                         re.escape(sel) + r'["\'][^>]*/>|<' + re.escape(tag) +
                         r'[^>]*\bid=["\']' + re.escape(sel) + r'["\'][^>]*>.*?</' +
                         re.escape(tag) + r'\s*>)', re.S)
    else:
        pat = re.compile(r'(<[A-Za-z][^>]*\bid=["\']' + re.escape(sel) +
                         r'["\'][^>]*/>|<[A-Za-z][^>]*\bid=["\']' + re.escape(sel) +
                         r'["\'][^>]*>.*?</[A-Za-z][^>]*>)', re.S)
    m = pat.search(svg)
    if not m:
        return svg, False
    return svg[:m.start()] + svg[m.end():], True


def _matching_close(svg, start, tag):
    open_re = re.compile(r'<' + re.escape(tag) + r'\b[^>]*>')
    close_re = re.compile(r'</' + re.escape(tag) + r'\s*>')
    depth, i = 1, start
    while i < len(svg) and depth > 0:
        om, cm = open_re.search(svg, i), close_re.search(svg, i)
        if cm is None:
            return None
        if om and om.start() < cm.start():
            depth += 1
            i = om.end()
        else:
            depth -= 1
            if depth == 0:
                return cm
            i = cm.end()
    return None


def _append_into(svg, sel, snippet, tag="g"):
    m = re.search(r'<' + re.escape(tag) + r'[^>]*\bid=["\']' + re.escape(sel) +
                  r'["\'][^>]*>', svg)
    if not m:
        return svg, False
    cm = _matching_close(svg, m.end(), tag)
    if not cm:
        return svg, False
    return svg[:cm.start()] + snippet + svg[cm.start():], True


def _insert_after(svg, sel, snippet, tag=None):
    if not tag:
        return svg, False
    m = re.search(r'<' + re.escape(tag) + r'[^>]*\bid=["\']' + re.escape(sel) +
                  r'["\'][^>]*>', svg)
    if not m:
        return svg, False
    cm = _matching_close(svg, m.end(), tag)
    if not cm:
        return svg, False
    return svg[:cm.end()] + snippet + svg[cm.end():], True


def apply_patches(svg, patches):
    failed = []
    for p in patches or []:
        op = p.get("op", "set-text")
        sel = p.get("selector", "")
        tag = p.get("tag")
        ok = False
        if op == "set-text":
            svg, ok = _set_text(svg, sel, str(p.get("text", "")),
                                tag or "text")
        elif op == "set-attr":
            svg, ok = _set_attr(svg, sel, str(p.get("name", "")),
                                str(p.get("value", "")), tag)
        elif op in ("set-fill", "set-stroke"):
            svg, ok = _set_attr(svg, sel, "fill" if op == "set-fill" else "stroke",
                                str(p.get("value", "")), tag)
        elif op == "delete":
            svg, ok = _delete_element(svg, sel, tag)
        elif op == "append":
            svg, ok = _append_into(svg, sel, str(p.get("svg", "")), tag or "g")
        elif op == "insert-after":
            svg, ok = _insert_after(svg, sel, str(p.get("svg", "")), tag)
        else:
            failed.append({"selector": sel, "op": op, "reason": "未知操作"})
            continue
        if not ok:
            failed.append({"selector": sel, "op": op, "reason": "选择器未命中"})
    return svg, failed


def render_svg(spec, out_path, base_path=None):
    warnings = []
    if base_path and os.path.exists(base_path):
        base_txt, _ = read_text(base_path)
        svg, failed = apply_patches(base_txt, spec.get("patches", []))
        if failed:
            warnings.append("部分 patch 未命中: %s" % json.dumps(failed,
                                                               ensure_ascii=False))
        if "<svg" not in svg.lower():
            warnings.append("base 文件不是有效 SVG，退回按 spec 重绘")
            svg = generate_svg(spec)
    else:
        if base_path:
            warnings.append("base 图不可读 %s，按 spec 重绘" % base_path)
        svg = generate_svg(spec)
    save_text(out_path, svg)
    return warnings


def svg_inventory(path):
    txt, _ = read_text(path)
    return {
        "bytes": os.path.getsize(path),
        "svg_ok": "<svg" in txt.lower(),
        "elements": len(re.findall(r"<\w+", txt)),
        "text_nodes": len(re.findall(r"<text\b", txt)),
        "groups": len(re.findall(r"<g\b", txt)),
        "ids": len(set(re.findall(r'\bid="([^"]+)"', txt))),
        "evidence_attrs": len(re.findall(r"data-evidence-id=", txt)),
    }


def svg_size(path):
    txt, _ = read_text(path)
    m = re.search(r'\bwidth="([\d.]+)', txt) or re.search(r"\bwidth='([\d.]+)", txt)
    w = float(m.group(1)) if m else 1600.0
    m = re.search(r'\bheight="([\d.]+)', txt) or re.search(r"\bheight='([\d.]+)", txt)
    h = float(m.group(1)) if m else 1000.0
    return int(w), int(h)


# --------------------------------------------------------------------------- #
# 导出（外部渲染器经 subprocess，仅标准库；缺工具则诚实降级）
# --------------------------------------------------------------------------- #
PNG_CANDIDATES = [
    ("rsvg-convert", ["rsvg-convert", "-w", "{w}", "-h", "{h}", "-o", "{png}", "{svg}"]),
    ("inkscape", ["inkscape", "--export-type=png", "--export-filename={png}",
                  "--export-width={w}", "--export-height={h}", "{svg}"]),
    ("magick", ["magick", "-density", "150", "{svg}", "-resize", "{w}x{h}!", "{png}"]),
    ("convert", ["convert", "-density", "150", "{svg}", "-resize", "{w}x{h}!", "{png}"]),
    ("chromium", ["chromium", "--headless", "--disable-gpu", "--screenshot={png}",
                  "--window-size={w},{h}", "{svg}"]),
    ("chrome", ["chrome", "--headless", "--disable-gpu", "--screenshot={png}",
                "--window-size={w},{h}", "{svg}"]),
]
PDF_CANDIDATES = [
    ("rsvg-convert", ["rsvg-convert", "-f", "pdf", "-o", "{pdf}", "{svg}"]),
    ("inkscape", ["inkscape", "--export-type=pdf", "--export-filename={pdf}", "{svg}"]),
    ("chromium", ["chromium", "--headless", "--disable-gpu", "--print-to-pdf={pdf}",
                  "--no-pdf-header-footer", "{svg}"]),
    ("chrome", ["chrome", "--headless", "--disable-gpu", "--print-to-pdf={pdf}",
                "--no-pdf-header-footer", "{svg}"]),
]


def _run_tool(cmd, timeout=90):
    exe = which_tool([cmd[0]])
    if not exe:
        return False, "未找到 %s" % cmd[0]
    full = [exe] + cmd[1:]
    try:
        r = subprocess.run(full, stdout=subprocess.DEVNULL,
                           stderr=subprocess.DEVNULL, timeout=timeout)
        return r.returncode == 0, ("exit=%d" % r.returncode if r.returncode else "ok")
    except Exception as e:
        return False, str(e)


def png_size(path):
    try:
        with open(path, "rb") as f:
            if f.read(8) != b"\x89PNG\r\n\x1a\n":
                return None
            ln = struct.unpack(">I", f.read(4))[0]
            ctype = f.read(4)
            if ctype == b"IHDR" and ln >= 8:
                w, h = struct.unpack(">II", f.read(8))
                return int(w), int(h)
    except Exception:
        pass
    return None


def pdf_ok(path):
    try:
        with open(path, "rb") as f:
            return f.read(5) == b"%PDF-"
    except Exception:
        return False


def export_svg(svg, out_dir, work_dir):
    os.makedirs(out_dir, exist_ok=True)
    base = os.path.splitext(os.path.basename(svg))[0]
    w, h = svg_size(svg)
    records = []
    png = os.path.join(out_dir, base + ".png")
    pdf = os.path.join(out_dir, base + ".pdf")
    for tool, tpl in PNG_CANDIDATES:
        cmd = [tpl[i].replace("{w}", str(w)).replace("{h}", str(h))
               .replace("{png}", png).replace("{svg}", svg) for i in range(len(tpl))]
        ok, note = _run_tool(cmd)
        if ok and os.path.exists(png) and png_size(png):
            pw, ph = png_size(png)
            records.append({"path": base + ".png", "format": "png",
                            "width_px": pw, "height_px": ph, "dpi": 150,
                            "color_space": "RGB", "font_check": "rasterized",
                            "tool": tool, "note": ""})
            break
        elif os.path.exists(png):
            try:
                os.remove(png)
            except OSError:
                pass
    else:
        records.append({"path": base + ".png", "format": "png", "status": "failed",
                        "reason": "无可用 SVG→PNG 渲染器（rsvg-convert/inkscape/magick/chromium）",
                        "font_check": "none"})
    for tool, tpl in PDF_CANDIDATES:
        cmd = [tpl[i].replace("{pdf}", pdf).replace("{svg}", svg)
               for i in range(len(tpl))]
        ok, note = _run_tool(cmd)
        if ok and os.path.exists(pdf) and pdf_ok(pdf):
            records.append({"path": base + ".pdf", "format": "pdf",
                            "width_px": w, "height_px": h, "dpi": None,
                            "color_space": None, "font_check": "vector-unknown",
                            "tool": tool, "note": ""})
            break
    else:
        records.append({"path": base + ".pdf", "format": "pdf", "status": "failed",
                        "reason": "无可用 SVG→PDF 渲染器", "font_check": "none"})
    return records


# --------------------------------------------------------------------------- #
# 校验
# --------------------------------------------------------------------------- #
def _is_openable(path):
    low = path.lower()
    try:
        if low.endswith(".svg"):
            txt, _ = read_text(path)
            return "<svg" in txt.lower()
        if low.endswith(".png"):
            return png_size(path) is not None
        if low.endswith(".pdf"):
            return pdf_ok(path)
        if low.endswith(".json"):
            return load_json(path, sentinel) is not sentinel
        return os.path.getsize(path) > 0
    except Exception:
        return False


def validate_result(result_path, output_dir, input_dir="/input"):
    errors, warnings = [], []
    if not os.path.exists(result_path):
        return ["result.json 不存在: %s" % result_path], []
    res = load_json(result_path)
    if res is None:
        return ["result.json 不是合法 JSON"], []
    if not isinstance(res, dict):
        return ["result.json 顶层必须是对象"], []
    if not str(res.get("case_id") or "").strip():
        errors.append("result.json 缺少 case_id")
    if res.get("status") not in STATUS_OK:
        errors.append("status 非法: %r" % res.get("status"))
    case_path, _task, _m, _w = discover_inputs(input_dir)
    ci = read_case(case_path)
    for k in ci["contract_keys"]:
        if k not in res:
            errors.append("output_contract 字段缺失: %s" % k)
    for req in ("editable_source_files", "export_files", "sources",
                "uncertainty", "change_log", "evidence_map", "provenance"):
        if req not in res:
            errors.append("核心字段缺失: %s" % req)
    # 产物可打开性
    for group in ("primary_outputs", "editable_source_files"):
        for it in res.get(group, []) or []:
            p = it.get("path") if isinstance(it, dict) else it
            if not p:
                continue
            full = p if os.path.isabs(p) else os.path.join(output_dir, p)
            if not os.path.exists(full):
                errors.append("%s 产物不存在: %s" % (group, p))
            elif not _is_openable(full):
                errors.append("%s 产物不可打开: %s" % (group, p))
    for it in res.get("export_files", []) or []:
        if not isinstance(it, dict):
            continue
        if it.get("status") == "failed":
            continue
        p = it.get("path", "")
        full = p if os.path.isabs(p) else os.path.join(output_dir, p)
        if not os.path.exists(full):
            errors.append("export 产物不存在: %s" % p)
        elif not _is_openable(full):
            errors.append("export 产物不可打开: %s" % p)
    # 证据溯源硬要求
    ev_ids = set()
    for ev in res.get("evidence_map", []) or []:
        if not isinstance(ev, dict):
            errors.append("evidence_map 条目必须为对象")
            continue
        ev_ids.add(ev.get("id"))
        if not ev.get("locator"):
            errors.append("证据 %s 缺 locator" % ev.get("id", "?"))
        if "quote" not in ev:
            errors.append("证据 %s 缺逐字 quote" % ev.get("id", "?"))
    for pr in res.get("provenance", []) or []:
        if not isinstance(pr, dict):
            continue
        if not pr.get("element"):
            warnings.append("provenance 条目缺 element")
        ev = pr.get("evidence_id")
        if ev and ev not in ev_ids:
            warnings.append("provenance 引用未登记证据: %s" % ev)
    return errors, warnings


# --------------------------------------------------------------------------- #
# 合并 / 版本保护
# --------------------------------------------------------------------------- #
def derive_provenance(spec):
    prov = []
    v = spec.get("meta", {}).get("version", 1)
    for e in spec.get("entities", []):
        prov.append({"element": e["id"], "kind": e.get("kind", "entity"),
                     "evidence_id": e.get("evidence_id"),
                     "source_ref": e.get("source_ref"),
                     "mapping": "node label=%s" % e.get("label", ""),
                     "version": "v%s" % v, "confirmed": bool(e.get("evidence_id"))})
    for r in spec.get("relations", []):
        prov.append({"element": r.get("id", "%s-%s" % (r.get("from"), r.get("to"))),
                     "kind": "relation", "evidence_id": r.get("evidence_id"),
                     "source_ref": r.get("source_ref"),
                     "mapping": "%s --%s--> %s" % (r.get("from"), r.get("type"), r.get("to")),
                     "version": "v%s" % v, "confirmed": bool(r.get("evidence_id"))})
    for lg in spec.get("legend", []):
        prov.append({"element": lg.get("id", lg.get("label", "legend-item")),
                     "kind": "legend", "evidence_id": lg.get("evidence_id"),
                     "source_ref": lg.get("source_ref"),
                     "mapping": "legend label=%s color=%s" % (lg.get("label", ""),
                                                             lg.get("color", "")),
                     "version": "v%s" % v, "confirmed": bool(lg.get("evidence_id"))})
    return prov


def snapshot_version(output_dir, work_dir, version, res):
    ver_dir = os.path.join(output_dir, "version_history", "v%04d" % version)
    os.makedirs(ver_dir, exist_ok=True)
    manifest = {"version": version, "created_at": now_iso(), "files": {}}
    for name, src in (("result.json", os.path.join(output_dir, "result.json")),
                      ("figure.svg", os.path.join(output_dir, "figure.svg")),
                      ("figure_spec.json", os.path.join(work_dir, "figure_spec.json")),
                      ("evidence_map.json", os.path.join(work_dir, "evidence_map.json"))):
        if os.path.exists(src):
            dst = os.path.join(ver_dir, name)
            shutil.copy2(src, dst)
            manifest["files"][name] = {"sha256": sha256_file(dst),
                                       "bytes": os.path.getsize(dst)}
    save_json(os.path.join(ver_dir, "manifest.json"), manifest)
    return ver_dir


def diff_summary(old_svg, new_svg):
    if not (old_svg and os.path.exists(old_svg) and os.path.exists(new_svg)):
        return "无前版可比对"
    a, _ = read_text(old_svg)
    b, _ = read_text(new_svg)
    lines = list(difflib.unified_diff(a.splitlines(), b.splitlines(), lineterm=""))
    plus = sum(1 for l in lines if l.startswith("+") and not l.startswith("+++"))
    minus = sum(1 for l in lines if l.startswith("-") and not l.startswith("---"))
    return "diff 行: +%d -%d" % (plus, minus)


def merge_result(result_path, evidence_path, spec_path, work_dir, output_dir):
    res = load_json(result_path)
    if res is None:
        res = make_skeleton("unknown", [], now_iso())
    evidence = load_json(evidence_path, {}) or {}
    if isinstance(evidence, dict):
        ev_list = evidence.get("evidence_map", evidence.get("items", []))
    elif isinstance(evidence, list):
        ev_list = evidence
    else:
        ev_list = []
    spec = load_json(spec_path, {}) or {}
    # 前版信息
    old_version = int(res.get("runtime", {}).get("version", 0) or 0)
    new_version = old_version + 1
    old_svg = None
    old_ver_dir = os.path.join(output_dir, "version_history", "v%04d" % old_version)
    if old_version > 0 and os.path.exists(os.path.join(old_ver_dir, "figure.svg")):
        old_svg = os.path.join(old_ver_dir, "figure.svg")
    # 合并证据与溯源
    res["evidence_map"] = ev_list
    res["provenance"] = derive_provenance(spec)
    res["primary_outputs"] = [{"path": "figure.svg", "kind": "svg",
                               "layers": True, "editable_text": True}]
    res["editable_source_files"] = [
        {"path": "figure.svg", "kind": "svg", "layers": True,
         "editable_text": True, "note": "base+patch 局部修改或 spec 生成"}]
    # sources 归一
    seen = set()
    srcs = list(res.get("sources", []) or [])
    for ev in ev_list:
        ref = ev.get("source_ref")
        if ref and ref not in seen:
            seen.add(ref)
            srcs.append({"ref": ref, "locator": ev.get("locator"),
                         "used_for": ev.get("claim_kind", "")})
    res["sources"] = srcs
    # 回填导出记录（export 阶段写入 work/export_records.json）
    exp_rec = load_json(os.path.join(work_dir, "export_records.json"), {}) or {}
    if isinstance(exp_rec.get("records"), list):
        res["export_files"] = exp_rec["records"]
    elif not res.get("export_files"):
        res["export_files"] = []
    # 版本信息
    res["runtime"]["version"] = new_version
    res["runtime"]["case_keys"] = list(res["runtime"].get("case_keys", []))
    res["versions"] = list(res.get("versions", []) or [])
    svg_path = os.path.join(output_dir, "figure.svg")
    fig_sha = sha256_file(svg_path) if os.path.exists(svg_path) else ""
    res["versions"].append({"version": new_version, "figure_sha256": fig_sha,
                            "diff": diff_summary(old_svg, svg_path)})
    # 状态判定
    pending = any(str(ev.get("status")) in ("pending_human", "conflict")
                  for ev in ev_list)
    has_artifact = os.path.exists(svg_path)
    if not has_artifact:
        res["status"] = "failed"
    elif pending:
        res["status"] = "partial"
    else:
        res["status"] = "complete"
    # change_log 先追加，再落盘，最后快照（保证快照即终版）
    res["change_log"].append({
        "time": now_iso(), "version": new_version, "action": "merge",
        "detail": "证据 %d 条 / provenance %d 条 / %s"
                  % (len(ev_list), len(res["provenance"]),
                     diff_summary(old_svg, svg_path))})
    save_json(result_path, res)
    ver_dir = snapshot_version(output_dir, work_dir, new_version, res)
    res["change_log"][-1]["detail"] += " / 快照 %s" % os.path.relpath(ver_dir, output_dir)
    save_json(result_path, res)
    return res


# --------------------------------------------------------------------------- #
# 自检辅助
# --------------------------------------------------------------------------- #
def selfcheck_core():
    """对核心纯函数做不依赖输入目录的快速断言。"""
    ok = True
    svg = ('<svg><text id="t1" fill="#000">ATP</text>'
           '<g id="g1"><rect id="r1" width="10"/></g></svg>')
    s2, failed = apply_patches(svg, [
        {"op": "set-text", "selector": "t1", "text": "AMP"},
        {"op": "set-fill", "selector": "t1", "value": "#ff0000"},
        {"op": "set-attr", "selector": "r1", "name": "width", "value": "20"},
    ])
    if "AMP" not in s2 or 'fill="#ff0000"' not in s2 or 'width="20"' not in s2:
        ok = False
    if failed:
        ok = False
    s3, _ = apply_patches(svg, [{"op": "delete", "selector": "t1", "tag": "text"}])
    if "ATP" in s3:
        ok = False
    return ok
