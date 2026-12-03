#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""core.py — sci-figure-patch 的实现层（仅标准库）。

设计目标：局部修改 + 连续版本保护 + 鲁棒降级。
- 所有文本读取均按 utf-8-sig -> gbk -> latin-1 依次容错，坏编码不崩溃。
- 单文件默认上限 2 MB，超限跳过并记 warning，不阻塞其余材料。
- SVG 编辑采用"定位 + 文本级最小替换"，未涉及区域字节级保持不变。
- 每次编辑前自动把上一版快照进 versions/，原输入文件永不覆盖。
"""

import hashlib
import json
import os
import re
import shutil
import subprocess
import sys
import xml.etree.ElementTree as ET
from datetime import datetime, timezone

MAX_TEXT_BYTES = 2 * 1024 * 1024  # 2 MB 单文本文件上限
ALLOWED_STATUS = {
    "complete", "partial", "failed", "ok",
    "insufficient_evidence", "input_error",
}
SVG_TAGS = {
    "svg", "g", "rect", "circle", "ellipse", "line", "polyline",
    "polygon", "path", "text", "tspan", "image", "use", "defs",
    "marker", "pattern", "clipPath", "linearGradient", "radialGradient",
}


# --------------------------------------------------------------------------- #
# 时间与安全 IO
# --------------------------------------------------------------------------- #
def now_iso():
    return datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%S.") \
        + "%03dZ" % (datetime.now(timezone.utc).microsecond // 1000)


def read_text(path, max_bytes=MAX_TEXT_BYTES):
    """返回 (text, encoding, warning)。任何解码失败都降级，不抛异常。"""
    if not os.path.exists(path):
        return None, None, "missing"
    try:
        size = os.path.getsize(path)
    except OSError as exc:
        return None, None, "stat_error: %s" % exc
    if size > max_bytes:
        return None, None, "oversized(%d>%d)" % (size, max_bytes)
    raw = None
    try:
        with open(path, "rb") as fh:
            raw = fh.read()
    except OSError as exc:
        return None, None, "read_error: %s" % exc
    for enc in ("utf-8-sig", "gbk", "latin-1"):
        try:
            return raw.decode(enc), enc, ""
        except (UnicodeDecodeError, ValueError):
            continue
    # 理论不可达：latin-1 能解码任意字节
    return raw.decode("latin-1", errors="replace"), "latin-1", "replaced"


def read_json(path, max_bytes=MAX_TEXT_BYTES):
    """坏 JSON 返回 (None, error)，不抛异常。"""
    text, enc, warn = read_text(path, max_bytes)
    if text is None:
        return None, warn
    try:
        obj = json.loads(text)
        return obj, (warn if warn else enc)
    except (json.JSONDecodeError, ValueError) as exc:
        return None, "bad_json: %s" % exc


def save_json(path, obj):
    os.makedirs(os.path.dirname(os.path.abspath(path)) or ".", exist_ok=True)
    with open(path, "w", encoding="utf-8", newline="\n") as fh:
        json.dump(obj, fh, ensure_ascii=False, indent=2)
        fh.write("\n")
    return path


def sha256_file(path):
    h = hashlib.sha256()
    with open(path, "rb") as fh:
        for chunk in iter(lambda: fh.read(1 << 16), b""):
            h.update(chunk)
    return h.hexdigest()


# --------------------------------------------------------------------------- #
# 输入发现（先发现，再假设）
# --------------------------------------------------------------------------- #
def discover_inputs(input_dir):
    """扫描输入目录，返回 (case_path, task_path, materials, warnings)。"""
    warnings = []
    case_path, task_path = None, None
    materials = []
    if not os.path.isdir(input_dir):
        return case_path, task_path, materials, ["input_dir_missing: %s" % input_dir]
    for name in sorted(os.listdir(input_dir)):
        full = os.path.join(input_dir, name)
        if not os.path.isfile(full):
            continue
        low = name.lower()
        if low == "case.json" and case_path is None:
            case_path = full
        elif low == "task.md" and task_path is None:
            task_path = full
        elif low.endswith((".svg", ".pdf", ".png", ".jpg", ".jpeg", ".eps",
                           ".csv", ".tsv", ".txt", ".md", ".json", ".xlsx")):
            materials.append(full)
    # 常见子目录材料
    for sub in ("materials", "figures", "assets", "input"):
        subdir = os.path.join(input_dir, sub)
        if os.path.isdir(subdir):
            for root, _dirs, files in os.walk(subdir):
                for name in sorted(files):
                    full = os.path.join(root, name)
                    if full.lower().endswith((".svg", ".pdf", ".png", ".jpg",
                                              ".jpeg", ".eps", ".csv", ".tsv",
                                              ".txt", ".md")):
                        materials.append(full)
    # 去重、保持顺序
    seen, uniq = set(), []
    for m in materials:
        if m not in seen:
            seen.add(m)
            uniq.append(m)
    return case_path, task_path, uniq, warnings


def scan_case(case_path, task_path):
    """读 case.json / task.md，返回摘要；坏输入也能返回合法摘要。"""
    summary = {
        "case_id": "unknown",
        "task_title": "",
        "output_contract": None,
        "case_keys": [],
        "input_files": [],
        "warnings": [],
    }
    if task_path:
        text, _enc, warn = read_text(task_path, 512 * 1024)
        if text is None:
            summary["warnings"].append("task.md: %s" % warn)
        else:
            m = re.search(r"#\s*([^\n#]+)", text)
            summary["task_title"] = m.group(1).strip() if m else ""
            summary["input_files"].append("task.md")
    if case_path:
        summary["input_files"].append("case.json")
        obj, err = read_json(case_path)
        if obj is None:
            summary["warnings"].append("case.json: %s" % err)
            summary["case_id"] = "unknown"
        else:
            if isinstance(obj, dict):
                summary["case_keys"] = sorted(obj.keys())
                summary["case_id"] = obj.get("case_id") or obj.get("id") \
                    or obj.get("challenge_id") or "unknown"
                if "output_contract" in obj:
                    summary["output_contract"] = obj["output_contract"]
            else:
                summary["warnings"].append("case.json 顶层不是对象")
    return summary


# --------------------------------------------------------------------------- #
# 输出契约回填
# --------------------------------------------------------------------------- #
def contract_field_names(contract):
    """从 output_contract 提取必填字段名（兼容 dict / list-of-str / list-of-dict）。"""
    names = []
    if isinstance(contract, dict):
        names = list(contract.keys())
    elif isinstance(contract, list):
        for item in contract:
            if isinstance(item, str):
                names.append(item)
            elif isinstance(item, dict):
                names.append(item.get("name") or item.get("key") or "")
    return [n for n in names if isinstance(n, str) and n]


def default_value_for(field):
    field_l = field.lower()
    if field_l in ("status",):
        return "partial"
    if field_l in ("case_id", "case", "id", "challenge_id"):
        return "unknown"
    if any(k in field_l for k in ("files", "sources", "uncertainty", "errors",
                                  "logs", "list", "items", "map", "change_log",
                                  "pending", "degradations", "provenance",
                                  "evidence", "warnings", "labels", "steps")):
        return []
    if any(k in field_l for k in ("count", "num", "size", "width", "height",
                                  "dpi", "pages", "version")):
        return 0
    return ""


def make_skeleton(summary, started_at=None):
    started_at = started_at or now_iso()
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
        "runtime": {
            "started_at": started_at,
            "case_keys": summary.get("case_keys", []),
            "input_files": summary.get("input_files", []),
        },
        "_output_contract": summary.get("output_contract"),
    }
    if summary.get("output_contract") is not None:
        for name in contract_field_names(summary["output_contract"]):
            if name not in res:
                res[name] = default_value_for(name)
    for w in summary.get("warnings", []):
        res["degradations"].append({"item": "input", "reason": w})
    res["change_log"].append({
        "time": started_at, "action": "scaffold",
        "detail": "partial 结果骨架落盘，后续仅增量改进",
    })
    return res


def ensure_standard_fields(res):
    std = {
        "primary_outputs": [], "editable_source_files": [], "export_files": [],
        "provenance": [], "evidence_map": [], "sources": [],
        "uncertainty": [], "pending_human": [], "errors": [],
        "degradations": [], "change_log": [],
    }
    for key, default in std.items():
        res.setdefault(key, default)
    res.setdefault("case_id", "unknown")
    res.setdefault("status", "partial")
    res.setdefault("runtime", {})
    return res


# --------------------------------------------------------------------------- #
# 差异统计（最小替换的量化证明）
# --------------------------------------------------------------------------- #
def diff_stats(a, b):
    """返回两个文本的逐行差异统计（不输出完整 diff）。"""
    import difflib
    sm = difflib.SequenceMatcher(None, a.splitlines(), b.splitlines(),
                                 autojunk=False)
    added = removed = 0
    for tag, i1, i2, j1, j2 in sm.get_opcodes():
        if tag == "insert":
            added += (j2 - j1)
        elif tag == "delete":
            removed += (i2 - i1)
        elif tag == "replace":
            removed += (i2 - i1)
            added += (j2 - j1)
    return {"lines_added": added, "lines_removed": removed,
            "ratio": round(sm.ratio(), 6),
            "bytes_a": len(a.encode("utf-8")), "bytes_b": len(b.encode("utf-8"))}


def xml_escape_text(value):
    return (str(value).replace("&", "&amp;").replace("<", "&lt;")
            .replace(">", "&gt;"))


def xml_escape_attr(value):
    return (xml_escape_text(value).replace('"', "&quot;")
            .replace("'", "&apos;"))


def strip_tags(inner):
    return re.sub(r"<[^>]*>", "", inner or "")


# --------------------------------------------------------------------------- #
# SVG 定位：用 ElementTree 建 id / 文本索引，再回到原文做最小替换
# --------------------------------------------------------------------------- #
def svg_index(source):
    """返回 {ids: {eid: local_tag}, texts: {label: [eids]}}。解析失败返回 None。"""
    try:
        root = ET.fromstring(source)
    except ET.ParseError:
        return None
    ids, texts = {}, {}
    for elem in root.iter():
        tag = elem.tag.split("}")[-1] if "}" in elem.tag else elem.tag
        eid = elem.attrib.get("id") or elem.attrib.get("xml:id") \
            or elem.attrib.get("data-id")
        if eid:
            ids.setdefault(eid, tag)
        if tag in ("text", "tspan"):
            label = (elem.text or "").strip()
            for child in elem:
                label += (child.text or "").strip() + (child.tail or "").strip()
            label = label.strip()
            if label:
                texts.setdefault(label, []).append(eid or "")
    return {"ids": ids, "texts": texts}


def resolve_target(source, target):
    """把 {'id'|'label'|'attr': ...} 解析为具体元素 id。返回 (eid, tag, note)。"""
    idx = svg_index(source)
    if not isinstance(target, dict):
        return None, None, "target_not_dict"
    if "id" in target and target["id"]:
        eid = str(target["id"])
        tag = idx["ids"].get(eid) if idx else ""
        if not tag:
            tag = ""
        return eid, tag, ""
    if "label" in target and target["label"] is not None:
        label = str(target["label"])
        if not idx:
            return None, None, "svg_unparseable"
        cands = idx["texts"].get(label, [])
        if not cands:
            return None, None, "label_not_found"
        eid = cands[0]
        if not eid:
            return None, None, "label_has_no_id"
        return eid, idx["ids"].get(eid, "text"), "resolved_by_label"
    if "attr" in target and isinstance(target["attr"], dict):
        for k, v in target["attr"].items():
            pat = re.compile(
                r'(<[A-Za-z][\w:.-]*\b[^>]*\b' + re.escape(k) +
                r'\s*=\s*["\']' + re.escape(str(v)) + r'["\'][^>]*>)', re.I)
            m = pat.search(source)
            if m:
                eidm = re.search(r'\bid\s*=\s*["\']([^"\']+)["\']', m.group(1))
                eid = eidm.group(1) if eidm else "attr:%s=%s" % (k, v)
                tagm = re.match(r'<([A-Za-z][\w:.-]*)', m.group(1))
                return eid, tagm.group(1) if tagm else "", "resolved_by_attr"
        return None, None, "attr_not_found"
    return None, None, "no_selector"


def _open_tag_pattern(eid, tag=None):
    tag_cls = re.escape(tag) if tag else r"[A-Za-z][\w:.-]*"
    return re.compile(
        r'(<' + tag_cls + r'\b[^>]*\bid\s*=\s*["\']' +
        re.escape(eid) + r'["\'][^>]*>)', re.I)


def edit_text(source, eid, value, tag="text", force=False):
    pat = _open_tag_pattern(eid, tag)
    m = pat.search(source)
    if not m:
        return source, "target_not_found", {}
    open_start, open_end = m.start(), m.end()
    close = source.find("</%s>" % tag, open_end)
    if close < 0:
        return source, "unclosed_element", {}
    middle = source[open_end:close]
    if "<" in middle and not force:
        return source, "nested_content_protected", {}
    new_mid = xml_escape_text(value)
    return source[:open_end] + new_mid + source[close:], "ok", {}


def edit_attr(source, eid, attr_name, value, tag=None):
    pat = _open_tag_pattern(eid, tag)
    m = pat.search(source)
    if not m:
        return source, "target_not_found", {}
    open_start, open_end = m.start(), m.end()
    tag_str = m.group(1)
    apat = re.compile(
        r'\b' + re.escape(attr_name) + r'\s*=\s*(".*?"|\'.*?\')', re.I)
    am = apat.search(tag_str)
    new_val = xml_escape_attr(value)
    if am:
        new_tag = tag_str[:am.start()] + '%s="%s"' % (attr_name, new_val) \
            + tag_str[am.end():]
    else:
        insert = ' %s="%s"' % (attr_name, new_val)
        if tag_str.rstrip().endswith("/>"):
            new_tag = tag_str.rstrip()[:-2] + insert + "/>"
        else:
            new_tag = tag_str.rstrip()[:-1] + insert + ">"
    return source[:open_start] + new_tag + source[open_end:], "ok", {}


def edit_style(source, eid, prop, value, tag=None):
    # 先读当前 style 属性，逐项替换后写回
    pat = _open_tag_pattern(eid, tag)
    m = pat.search(source)
    if not m:
        return source, "target_not_found", {}
    tag_str = m.group(1)
    spat = re.compile(r'\bstyle\s*=\s*"([^"]*)"', re.I)
    sm = spat.search(tag_str)
    if not sm:
        new_style = "%s:%s" % (prop, value)
        source, code, note = edit_attr(source, eid, "style", new_style, tag)
        return source, code, {"inserted_style": True}
    styles = sm.group(1)
    parts = [p.strip() for p in styles.split(";") if p.strip()]
    found = False
    out = []
    for p in parts:
        if ":" in p:
            k, _, v = p.partition(":")
            if k.strip().lower() == prop.lower():
                out.append("%s:%s" % (k.strip(), value))
                found = True
            else:
                out.append(p)
    if not found:
        out.append("%s:%s" % (prop, value))
    new_style = ";".join(out)
    new_tag = tag_str[:sm.start(1)] + new_style + tag_str[sm.end(1):]
    return source[:m.start()] + new_tag + source[m.end():], "ok", {}


def edit_remove(source, eid, tag=None):
    pat = _open_tag_pattern(eid, tag)
    m = pat.search(source)
    if not m:
        return source, "target_not_found", {}
    open_start, open_end = m.start(), m.end()
    if m.group(1).rstrip().endswith("/>"):
        return source[:open_start] + source[open_end:], "ok", {}
    if tag is None:
        tagm = re.match(r"<([A-Za-z][\w:.-]*)", m.group(1))
        tag = tagm.group(1) if tagm else None
    if not tag:
        return source, "unclosed_element", {}
    close = source.find("</%s>" % tag, open_end)
    if close < 0:
        return source, "unclosed_element", {}
    return source[:open_start] + source[close + len("</%s>" % tag):], "ok", {}


def edit_append(source, tag, attrs, text="", before=None):
    if before:
        pos = source.find(before)
        if pos < 0:
            return source, "anchor_not_found", {}
    else:
        pos = source.rfind("</svg>")
        if pos < 0:
            return source, "svg_close_not_found", {}
    attr_str = "".join(' %s="%s"' % (k, xml_escape_attr(v))
                       for k, v in (attrs or {}).items())
    node = "<%s%s>%s</%s>" % (tag, attr_str, xml_escape_text(text), tag)
    return source[:pos] + node + source[pos:], "ok", {}


def apply_edit(source, edit):
    """应用单个编辑操作，返回 (new_source, code, note)。不修改原对象。"""
    op = edit.get("op") or edit.get("type")
    target = edit.get("target") or {}
    value = edit.get("value")
    tag = edit.get("tag")
    eid = edit.get("id")
    if eid is None and target:
        eid, tag_resolved, note = resolve_target(source, target)
        if eid is None:
            return source, note or "resolve_failed", {}
        if tag_resolved and not tag:
            tag = tag_resolved
    if not eid:
        return source, "no_target_id", {}
    if op in ("set_text", "replace_text", "text"):
        return edit_text(source, eid, value, tag or "text",
                         force=bool(edit.get("force")))
    if op in ("set_attr", "attr"):
        return edit_attr(source, eid, edit.get("attr") or edit.get("name"),
                         value, tag)
    if op in ("set_style", "style"):
        return edit_style(source, eid, edit.get("style") or edit.get("prop"),
                          value, tag)
    if op in ("remove", "delete"):
        return edit_remove(source, eid, tag)
    if op in ("append", "insert"):
        return edit_append(source, tag or "text", edit.get("attrs") or {},
                           value or edit.get("text") or "",
                           before=edit.get("before"))
    return source, "unknown_op:%s" % op, {}


# --------------------------------------------------------------------------- #
# 版本保护
# --------------------------------------------------------------------------- #
def read_manifest(work):
    path = os.path.join(work, "versions.json")
    obj, err = read_json(path)
    if obj is None or not isinstance(obj, dict):
        return {"versions": [], "path": path, "error": err}
    obj.setdefault("versions", [])
    return obj


def write_manifest(work, manifest):
    save_json(os.path.join(work, "versions.json"), manifest)


def snapshot_version(src_file, out_dir, work, changes=None, label=None):
    """把 src_file 复制进 versions/vN/ 并更新 manifest。返回 (version, manifest)。"""
    manifest = read_manifest(work)
    version = len(manifest["versions"])
    vdir = os.path.join(out_dir, "versions", "v%d" % version)
    os.makedirs(vdir, exist_ok=True)
    base = os.path.basename(src_file)
    dst = os.path.join(vdir, base)
    if os.path.exists(src_file):
        shutil.copyfile(src_file, dst)
    rec = {
        "version": version,
        "time": now_iso(),
        "label": label or "v%d" % version,
        "files": [{"path": os.path.relpath(dst, out_dir), "sha256": sha256_file(dst)}],
        "changes": changes or [],
        "parent": version - 1 if version > 0 else None,
    }
    manifest["versions"].append(rec)
    write_manifest(work, manifest)
    return version, manifest


# --------------------------------------------------------------------------- #
# 导出（先探测工具，诚实降级）
# --------------------------------------------------------------------------- #
def _first_tool(names):
    for n in names:
        p = shutil.which(n)
        if p:
            return p
    return None


def svg_size(svg_path):
    text, _enc, _w = read_text(svg_path, 4 * 1024 * 1024)
    if text is None:
        return None, None
    wm = re.search(r'\bwidth\s*=\s*["\']?([\d.]+)', text)
    hm = re.search(r'\bheight\s*=\s*["\']?([\d.]+)', text)
    vb = re.search(r'\bviewBox\s*=\s*["\']([-\d.\s]+)["\']', text)
    w = float(wm.group(1)) if wm else None
    h = float(hm.group(1)) if hm else None
    if (w is None or h is None) and vb:
        parts = vb.group(1).split()
        if len(parts) >= 4:
            w = w or float(parts[2])
            h = h or float(parts[3])
    return (w or 1600.0), (h or 1000.0)


def export_svg(svg_path, out_dir, work):
    """尝试 rsvg-convert -> inkscape -> magick -> chromium。全部失败则诚实失败。"""
    records = []
    base = os.path.splitext(os.path.basename(svg_path))[0] or "figure"
    png_out = os.path.join(out_dir, base + ".png")
    pdf_out = os.path.join(out_dir, base + ".pdf")
    w, h = svg_size(svg_path)
    w, h = int(round(w)), int(round(h))

    rsvg = _first_tool(["rsvg-convert"])
    if rsvg:
        try:
            subprocess.run([rsvg, "-w", str(w), "-h", str(h), "-f", "png",
                            "-o", png_out, svg_path], check=True,
                           capture_output=True, timeout=120)
            records.append({"path": os.path.relpath(png_out, out_dir),
                            "format": "png", "width_px": w, "height_px": h,
                            "tool": "rsvg-convert", "status": "ok"})
        except (subprocess.SubprocessError, OSError) as exc:
            records.append({"path": "figure.png", "format": "png",
                            "tool": "rsvg-convert", "status": "failed",
                            "reason": str(exc)})
        try:
            subprocess.run([rsvg, "-f", "pdf", "-o", pdf_out, svg_path],
                           check=True, capture_output=True, timeout=120)
            records.append({"path": os.path.relpath(pdf_out, out_dir),
                            "format": "pdf", "tool": "rsvg-convert",
                            "status": "ok"})
        except (subprocess.SubprocessError, OSError) as exc:
            records.append({"path": "figure.pdf", "format": "pdf",
                            "tool": "rsvg-convert", "status": "failed",
                            "reason": str(exc)})
    else:
        ink = _first_tool(["inkscape"])
        if ink:
            try:
                subprocess.run([ink, svg_path, "--export-type=png",
                                "--export-filename=" + png_out,
                                "--export-width=%d" % w], check=True,
                               capture_output=True, timeout=180)
                records.append({"path": os.path.relpath(png_out, out_dir),
                                "format": "png", "width_px": w, "height_px": h,
                                "tool": "inkscape", "status": "ok"})
            except (subprocess.SubprocessError, OSError) as exc:
                records.append({"path": "figure.png", "format": "png",
                                "tool": "inkscape", "status": "failed",
                                "reason": str(exc)})
            try:
                subprocess.run([ink, svg_path, "--export-type=pdf",
                                "--export-filename=" + pdf_out], check=True,
                               capture_output=True, timeout=180)
                records.append({"path": os.path.relpath(pdf_out, out_dir),
                                "format": "pdf", "tool": "inkscape",
                                "status": "ok"})
            except (subprocess.SubprocessError, OSError) as exc:
                records.append({"path": "figure.pdf", "format": "pdf",
                                "tool": "inkscape", "status": "failed",
                                "reason": str(exc)})
        else:
            mg = _first_tool(["magick", "convert"])
            if mg:
                try:
                    subprocess.run([mg, svg_path, "-resize",
                                    "%dx%d" % (w, h), png_out], check=True,
                                   capture_output=True, timeout=180)
                    records.append({"path": os.path.relpath(png_out, out_dir),
                                    "format": "png", "width_px": w,
                                    "height_px": h, "tool": mg,
                                    "status": "ok"})
                except (subprocess.SubprocessError, OSError) as exc:
                    records.append({"path": "figure.png", "format": "png",
                                    "tool": mg, "status": "failed",
                                    "reason": str(exc)})
            else:
                chrome = _first_tool(["chromium", "google-chrome", "chrome",
                                      "chrome.exe", "msedge"])
                if chrome:
                    try:
                        subprocess.run([chrome, "--headless", "--disable-gpu",
                                        "--screenshot=" + png_out,
                                        "--window-size=%d,%d" % (w, h),
                                        "file://" + os.path.abspath(svg_path)],
                                       check=True, capture_output=True,
                                       timeout=180)
                        records.append({"path": os.path.relpath(png_out, out_dir),
                                        "format": "png", "width_px": w,
                                        "height_px": h, "tool": "chromium",
                                        "status": "ok"})
                    except (subprocess.SubprocessError, OSError) as exc:
                        records.append({"path": "figure.png", "format": "png",
                                        "tool": "chromium", "status": "failed",
                                        "reason": str(exc)})
                else:
                    records.append({"path": "figure.png", "format": "png",
                                    "tool": "none", "status": "failed",
                                    "reason": "no exporter found (rsvg-convert/inkscape/magick/chromium)"})
                    records.append({"path": "figure.pdf", "format": "pdf",
                                    "tool": "none", "status": "failed",
                                    "reason": "no exporter found"})
    save_json(os.path.join(work, "export_records.json"),
              {"svg": svg_path, "records": records, "time": now_iso()})
    return records


# --------------------------------------------------------------------------- #
# 校验
# --------------------------------------------------------------------------- #
def _png_ok(path):
    try:
        with open(path, "rb") as fh:
            return fh.read(8) == b"\x89PNG\r\n\x1a\n"
    except OSError:
        return False


def _pdf_ok(path):
    try:
        with open(path, "rb") as fh:
            return fh.read(5) == b"%PDF-"
    except OSError:
        return False


def _svg_ok(path):
    text, _enc, _w = read_text(path)
    if text is None:
        return False
    try:
        ET.fromstring(text)
        return True
    except ET.ParseError:
        return False


def validate_result(result_path, output_dir):
    issues, warnings = [], []
    if not os.path.exists(result_path):
        return ["result.json missing"], []
    obj, err = read_json(result_path)
    if obj is None:
        return ["result.json 不可解析: %s" % err], []
    if not isinstance(obj, dict):
        return ["result.json 顶层不是对象"], []
    case_id = obj.get("case_id")
    if not case_id or not str(case_id).strip():
        issues.append("case_id 缺失或为空")
    if obj.get("status") not in ALLOWED_STATUS:
        warnings.append("status 非标准值: %r" % obj.get("status"))
    contract = obj.get("_output_contract")
    if contract is not None:
        for name in contract_field_names(contract):
            if name not in obj:
                issues.append("output_contract 字段缺失: %s" % name)
    for key in ("editable_source_files", "export_files"):
        for item in obj.get(key, []) or []:
            if not isinstance(item, dict):
                issues.append("%s 含非对象项" % key)
                continue
            path = item.get("path")
            if not path:
                warnings.append("%s 项缺 path" % key)
                continue
            full = os.path.join(output_dir, path)
            if not os.path.exists(full):
                issues.append("产物不存在: %s" % path)
                continue
            if path.lower().endswith(".svg") and not _svg_ok(full):
                issues.append("SVG 不可解析: %s" % path)
            if path.lower().endswith(".png") and not _png_ok(full):
                issues.append("PNG 头无效: %s" % path)
            if path.lower().endswith(".pdf") and not _pdf_ok(full):
                issues.append("PDF 头无效: %s" % path)
    return issues, warnings
