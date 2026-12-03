#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""core_impl.py — sci-figure-version-editor 核心实现（仅标准库）。

设计目标：
1. 局部修改：对 SVG 做“按 id/文本/标签匹配的定点 patch”，整图不重画；
   通过 ensure_ids 给无 id 元素补稳定地址，再逐元素 diff 证明改动局部性。
2. 连续版本保护：原始输入不可变（复制为 baseline），每次编辑产出
   figure.vN.svg 并记录 sha256、parent、touched_ids、逐字 diff；根元素写回
   data-version / data-edited-at 实现文件内溯源。
3. 早落盘与降级：scaffold 先写合法 partial 骨架；任何异常落到 errors/
   degradations，不伪造导出件。
"""
import copy
import datetime
import difflib
import hashlib
import json
import os
import re
import struct
import subprocess
import sys
import xml.etree.ElementTree as ET

SVG_NS = "http://www.w3.org/2000/svg"
XLINK_NS = "http://www.w3.org/1999/xlink"
SKILL_NAME = "sci-figure-version-editor"
SKILL_VERSION = "2.0.0"
MAX_INPUT_BYTES = 2 * 1024 * 1024  # 单文件 2MB 上限
NON_STD_STATUS = ("complete", "partial", "failed",
                  "insufficient_evidence", "input_error", "ok")


# --------------------------------------------------------------------------- #
# 基础工具
# --------------------------------------------------------------------------- #
def now_iso():
    return datetime.datetime.now(datetime.timezone.utc).strftime(
        "%Y-%m-%dT%H:%M:%SZ")


def load_json(path):
    """容错读取 JSON：utf-8-sig / utf-8，坏 JSON 返回 None。"""
    try:
        with open(path, "r", encoding="utf-8-sig") as f:
            return json.load(f)
    except Exception:
        try:
            with open(path, "r", encoding="utf-8") as f:
                return json.load(f)
        except Exception:
            return None


def save_json(path, obj):
    os.makedirs(os.path.dirname(os.path.abspath(path)) or ".", exist_ok=True)
    with open(path, "w", encoding="utf-8") as f:
        json.dump(obj, f, ensure_ascii=False, indent=2)
    return path


def read_text(path):
    for enc in ("utf-8-sig", "utf-8", "gbk", "latin-1"):
        try:
            with open(path, "r", encoding=enc) as f:
                return f.read()
        except Exception:
            continue
    return None


def sha256_file(path):
    h = hashlib.sha256()
    with open(path, "rb") as f:
        for chunk in iter(lambda: f.read(65536), b""):
            h.update(chunk)
    return h.hexdigest()


def copy_file(src, dst):
    os.makedirs(os.path.dirname(os.path.abspath(dst)) or ".", exist_ok=True)
    with open(src, "rb") as f_in, open(dst, "wb") as f_out:
        f_out.write(f_in.read())


# --------------------------------------------------------------------------- #
# 输入发现与扫描
# --------------------------------------------------------------------------- #
FIGURE_EXTS = (".svg", ".png", ".jpg", ".jpeg", ".pdf", ".eps")
DATA_EXTS = (".json", ".csv", ".tsv")
NOTE_EXTS = (".md", ".txt")


def discover_inputs(input_dir):
    """扫描 /input，不假设固定文件名/键名。返回 case_path, task_path, materials。"""
    input_dir = input_dir or "/input"
    case_path = os.path.join(input_dir, "case.json")
    task_path = os.path.join(input_dir, "task.md")
    if not os.path.exists(case_path):
        case_path = None
    if not os.path.exists(task_path):
        task_path = None
    materials = []
    if os.path.isdir(input_dir):
        for root, _dirs, files in os.walk(input_dir):
            for fn in sorted(files):
                if fn in ("case.json", "task.md"):
                    continue
                p = os.path.join(root, fn)
                low = fn.lower()
                if low.endswith(FIGURE_EXTS + DATA_EXTS + NOTE_EXTS):
                    materials.append(p)
    return case_path, task_path, materials


def scan_case(case_path, task_path):
    summary = {
        "case_id": "unknown",
        "case_keys": [],
        "output_contract": {},
        "task_head": "",
    }
    if case_path and os.path.exists(case_path):
        data = load_json(case_path)
        if isinstance(data, dict):
            summary["case_keys"] = sorted(data.keys())
            summary["case_id"] = (data.get("case_id") or data.get("id")
                                  or data.get("challenge_id") or "unknown")
            if isinstance(data.get("output_contract"), dict):
                summary["output_contract"] = data["output_contract"]
    if task_path and os.path.exists(task_path):
        txt = read_text(task_path) or ""
        summary["task_head"] = txt[:4000]
    return summary


def make_skeleton(summary, started_at):
    res = {
        "case_id": summary.get("case_id", "unknown"),
        "status": "partial",
        "primary_outputs": [],
        "editable_source_files": [],
        "export_files": [],
        "version_history": [],
        "provenance": [],
        "evidence_map": [],
        "sources": [],
        "uncertainty": [],
        "pending_human": [],
        "errors": [],
        "degradations": [],
        "change_log": [],
        "runtime": {"started_at": started_at,
                    "case_keys": summary.get("case_keys", []),
                    "skill": SKILL_NAME, "skill_version": SKILL_VERSION},
    }
    # 回填 output_contract 中未覆盖的键，缺值留 null，不改名、不删未知键
    for key in (summary.get("output_contract") or {}):
        if key not in res:
            res[key] = None
    return res


# --------------------------------------------------------------------------- #
# SVG 解析 / 库存 / 定点 patch
# --------------------------------------------------------------------------- #
def _split_tag(tag):
    return tag.split("}", 1)[1] if "}" in tag else tag


def _register_ns(root):
    ns = None
    if root.tag.startswith("{"):
        ns = root.tag[1:root.tag.index("}")]
    if ns:
        ET.register_namespace("", ns)
    for prefix, uri in (("xlink", XLINK_NS),
                        ("inkscape", "http://www.inkscape.org/namespaces/inkscape"),
                        ("sodipodi", "http://sodipodi.sourceforge.net/DTD/sodipodi-0.0.dtd")):
        try:
            ET.register_namespace(prefix, uri)
        except Exception:
            pass


def parse_svg(path):
    tree = ET.parse(path)
    root = tree.getroot()
    _register_ns(root)
    return tree, root


def svg_inventory(path):
    """列出带 id / data-evidence-id 的可寻址元素，供 patch 匹配与 diff。"""
    try:
        _tree, root = parse_svg(path)
    except Exception as exc:
        return {"ok": False, "error": str(exc), "elements": []}
    elements = []
    for el in root.iter():
        tag = _split_tag(el.tag)
        if tag in ("defs", "metadata"):
            continue
        eid = el.get("id") or el.get("data-evidence-id")
        if eid:
            elements.append({
                "id": eid,
                "tag": tag,
                "text": "".join(el.itertext()).strip(),
                "attrs": dict(el.attrib),
            })
    return {"ok": True, "root_tag": _split_tag(root.tag),
            "element_count": len(elements), "elements": elements}


def ensure_ids(root):
    """给无 id 的可视元素补稳定地址（e0, e1, ...，确定性、可复现）。"""
    counter = [0]
    mapping = {}
    skip_tags = ("defs", "metadata", "clipPath", "mask", "linearGradient",
                 "radialGradient", "pattern", "filter", "marker", "style",
                 "title", "desc")

    def walk(el, path):
        tag = _split_tag(el.tag)
        if tag in skip_tags:
            return
        if not (el.get("id") or el.get("data-evidence-id")):
            cid = "e%d" % counter[0]
            counter[0] += 1
            el.set("id", cid)
            mapping[cid] = (path + "/" + tag).lstrip("/")
        for i, ch in enumerate(list(el)):
            walk(ch, "%s/%s[%d]" % (path, tag, i))

    walk(root, "")
    return mapping


def _find_elements(root, selector):
    """AND 语义匹配：id / data-evidence-id / tag / 文本包含。"""
    sel_id = selector.get("id")
    sel_evidence = selector.get("evidence_id") or selector.get("data_evidence_id")
    sel_tag = selector.get("tag")
    sel_text = selector.get("text")
    matches = []
    for el in root.iter():
        tag = _split_tag(el.tag)
        if tag in ("defs", "metadata"):
            continue
        if sel_id and el.get("id") != sel_id:
            continue
        if sel_evidence and el.get("data-evidence-id") != sel_evidence:
            continue
        if sel_tag and tag != sel_tag:
            continue
        if sel_text:
            if sel_text not in "".join(el.itertext()):
                continue
        matches.append(el)
    return matches


def _set_text(el, text):
    """替换元素可见文本：清空 tspan/text 子节点后写单个文本节点。"""
    for child in list(el):
        if _split_tag(child.tag) in ("tspan", "text"):
            el.remove(child)
    el.text = text


def _parent(root, child):
    for p in root.iter():
        if child in list(p):
            return p
    return None


def _op_changes(op, el, before_attrs, before_text, after=None, detail=""):
    rec = {"element": el.get("id") or el.get("data-evidence-id") or "unknown",
           "tag": _split_tag(el.tag), "op": op.get("op"), "detail": detail}
    if op.get("op") == "set_text":
        rec["old"] = before_text
        rec["new"] = op.get("text", "")
    elif op.get("op") == "set_attr":
        rec["attr"] = op.get("attr")
        rec["old"] = before_attrs.get(op.get("attr"))
        rec["new"] = op.get("value")
    return rec


def apply_ops(root, ops):
    """执行 patch 操作序列，返回 (changes, warnings)。"""
    changes, warnings = [], []
    for op in ops:
        opname = op.get("op")
        selector = op.get("selector") or {}
        matches = _find_elements(root, selector)
        if not matches:
            warnings.append("未匹配到元素，已跳过 op=%s selector=%s"
                            % (opname, json.dumps(selector, ensure_ascii=False)))
            continue
        if opname == "set_text":
            for el in matches:
                before = "".join(el.itertext()).strip()
                _set_text(el, str(op.get("text", "")))
                changes.append(_op_changes(op, el, dict(el.attrib), before,
                                           detail="文本替换"))
        elif opname == "set_attr":
            attr, value = op.get("attr"), str(op.get("value", ""))
            if not attr:
                warnings.append("set_attr 缺 attr 字段")
                continue
            for el in matches:
                before = dict(el.attrib)
                el.set(attr, value)
                changes.append(_op_changes(op, el, before, None,
                                           detail="属性修改 %s" % attr))
        elif opname == "remove":
            for el in matches:
                before = dict(el.attrib)
                parent = _parent(root, el)
                if parent is None:
                    warnings.append("remove 失败：元素无父节点")
                    continue
                parent.remove(el)
                changes.append(_op_changes(op, el, before, None,
                                           detail="删除元素"))
        elif opname == "add_child":
            raw = op.get("element")
            if not raw:
                warnings.append("add_child 缺 element 字段")
                continue
            try:
                new_el = ET.fromstring(raw)
            except Exception as exc:
                warnings.append("add_child 解析失败: %s" % exc)
                continue
            for el in matches:
                before = dict(el.attrib)
                el.append(copy.deepcopy(new_el))
                changes.append(_op_changes(op, el, before, None,
                                           detail="追加子元素"))
        elif opname == "set_root_attr":
            # 根级元数据（版本戳等）由 apply 直接处理，这里作为兜底
            root_attr = op.get("attr")
            for el in matches:
                el.set(root_attr, str(op.get("value", "")))
        else:
            warnings.append("未知 op: %s" % opname)
    return changes, warnings


def inventory_diff(before, after):
    bmap = {e["id"]: e for e in before.get("elements", [])}
    amap = {e["id"]: e for e in after.get("elements", [])}
    changed = [i for i in bmap if i in amap and (
        bmap[i]["text"] != amap[i]["text"] or bmap[i]["attrs"] != amap[i]["attrs"])]
    added = [i for i in amap if i not in bmap]
    removed = [i for i in bmap if i not in amap]
    untouched = len([i for i in bmap if i in amap and i not in changed])
    return {"changed": changed, "added": added, "removed": removed,
            "untouched_count": untouched}


# --------------------------------------------------------------------------- #
# 版本链
# --------------------------------------------------------------------------- #
def load_version_state(work_dir):
    p = os.path.join(work_dir, "version_state.json")
    state = load_json(p)
    if not isinstance(state, dict):
        state = {}
    state.setdefault("next", 1)
    state.setdefault("versions", [])
    return state


def save_version_state(work_dir, state):
    save_json(os.path.join(work_dir, "version_state.json"), state)


def baseline_dir(work_dir):
    return os.path.join(work_dir, "baseline")


def current_svg_path(work_dir):
    return os.path.join(work_dir, "current.svg")


# --------------------------------------------------------------------------- #
# 栅格输入 → SVG 画布（局部叠加编辑的降级载体）
# --------------------------------------------------------------------------- #
def png_dimensions(path):
    try:
        with open(path, "rb") as f:
            head = f.read(24)
        if head[:8] != b"\x89PNG\r\n\x1a\n":
            return None, None
        return struct.unpack(">II", head[16:24])
    except Exception:
        return None, None


def make_raster_canvas(raster_path, out_svg, work_base):
    """把栅格图包进 SVG <image> 画布，使文本/标注类修改可叠加而非重绘。"""
    w, h = png_dimensions(raster_path) or (1600, 1000)
    base = os.path.basename(raster_path)
    copy_file(raster_path, os.path.join(work_base, base))
    svg = ('<?xml version="1.0" encoding="utf-8"?>\n'
           '<svg xmlns="http://www.w3.org/2000/svg" '
           'xmlns:xlink="http://www.w3.org/1999/xlink" '
           'width="%d" height="%d" viewBox="0 0 %d %d" '
           'data-skill="%s">\n'
           '  <image id="canvas-image" x="0" y="0" width="%d" height="%d" '
           'xlink:href="%s"/>\n</svg>\n'
           % (w, h, w, h, SKILL_NAME, w, h, base))
    with open(out_svg, "w", encoding="utf-8") as f:
        f.write(svg)
    return out_svg


# --------------------------------------------------------------------------- #
# 导出
# --------------------------------------------------------------------------- #
def _run_tool(cmd, timeout=90):
    try:
        proc = subprocess.run(cmd, stdout=subprocess.PIPE,
                              stderr=subprocess.PIPE, timeout=timeout)
        return proc.returncode == 0
    except Exception:
        return False


def export_svg(svg_path, out_dir, work_dir):
    records = []
    stem = os.path.splitext(os.path.basename(svg_path))[0]
    png = os.path.join(out_dir, stem + ".png")
    pdf = os.path.join(out_dir, stem + ".pdf")

    png_ok, png_tool = _export_png(svg_path, png)
    if png_ok:
        w, h = png_dimensions(png)
        records.append({"path": os.path.basename(png), "format": "png",
                        "width_px": w, "height_px": h, "color_space": "RGB",
                        "font_check": "rasterized", "tool": png_tool,
                        "note": "栅格导出成功"})
    else:
        records.append({"path": os.path.basename(png), "format": "png",
                        "width_px": None, "height_px": None,
                        "color_space": "RGB", "font_check": "none",
                        "tool": None, "status": "failed",
                        "note": "未找到可用 SVG 渲染器（rsvg-convert/inkscape）"})

    pdf_ok, pdf_tool = _export_pdf(svg_path, pdf)
    if pdf_ok:
        records.append({"path": os.path.basename(pdf), "format": "pdf",
                        "font_check": "embedded", "tool": pdf_tool,
                        "note": "矢量导出成功"})
    else:
        records.append({"path": os.path.basename(pdf), "format": "pdf",
                        "font_check": "none", "tool": None,
                        "status": "failed",
                        "note": "未找到可用 PDF 渲染器（rsvg-convert/inkscape）"})
    save_json(os.path.join(work_dir, "export_records.json"),
              {"svg": svg_path, "records": records, "time": now_iso()})
    return records


def _export_png(svg_path, png):
    if _run_tool(["rsvg-convert", "-w", "1600", svg_path, "-o", png]):
        return True, "rsvg-convert"
    if _run_tool(["inkscape", svg_path, "--export-type=png",
                  "--export-filename", png, "-w", "1600"]):
        return True, "inkscape"
    return False, None


def _export_pdf(svg_path, pdf):
    if _run_tool(["rsvg-convert", "-f", "pdf", svg_path, "-o", pdf]):
        return True, "rsvg-convert"
    if _run_tool(["inkscape", svg_path, "--export-type=pdf",
                  "--export-filename", pdf]):
        return True, "inkscape"
    return False, None


# --------------------------------------------------------------------------- #
# 校验与合并
# --------------------------------------------------------------------------- #
def validate_result(result_path, output_dir):
    issues, warnings = [], []
    res = load_json(result_path)
    if not isinstance(res, dict):
        return ["result.json 无法解析为 JSON 对象"], []
    for key in ("case_id", "status", "change_log", "sources", "uncertainty"):
        if key not in res:
            issues.append("缺少字段: %s" % key)
    if res.get("status") not in NON_STD_STATUS:
        warnings.append("status 值非标准: %r" % res.get("status"))
    for group in ("editable_source_files", "export_files", "primary_outputs"):
        for item in res.get(group, []) or []:
            if isinstance(item, dict) and item.get("path"):
                p = os.path.join(output_dir, item["path"])
                if not os.path.exists(p):
                    issues.append("产物缺失: %s" % item["path"])
    seen = set()
    for ver in res.get("version_history", []) or []:
        if not isinstance(ver, dict) or "version" not in ver:
            issues.append("version_history 项缺少 version 字段")
            continue
        if ver["version"] in seen:
            issues.append("version_history 重复版本: %s" % ver["version"])
        seen.add(ver["version"])
        if ver.get("path"):
            if not os.path.exists(os.path.join(output_dir, ver["path"])):
                warnings.append("版本文件缺失: %s" % ver["path"])
    return issues, warnings


def merge_result(result_path, patch_report_path, work_dir, status=None):
    res = load_json(result_path)
    if not isinstance(res, dict):
        res = {"case_id": "unknown"}
    report = load_json(patch_report_path) or {}
    versions = report.get("versions", [])

    existing_versions = {v.get("version") for v in res.get("version_history", [])
                         if isinstance(v, dict)}
    res.setdefault("version_history", [])
    res.setdefault("primary_outputs", [])
    res.setdefault("editable_source_files", [])

    # 主产物 / 可编辑源文件 / 版本历史（按 version 去重，重复合并幂等）
    for v in versions:
        p = os.path.basename(v.get("path", ""))
        if not p:
            continue
        if not any(x.get("path") == p for x in res["primary_outputs"]):
            res["primary_outputs"].append({"path": p,
                                           "kind": v.get("kind", "svg")})
        if not any(x.get("path") == p for x in res["editable_source_files"]):
            res["editable_source_files"].append({
                "path": p, "kind": "svg", "layers": True,
                "editable_text": True,
                "version": v.get("version"),
                "note": "局部 patch 产出的版本化源文件"})
        if v.get("version") in existing_versions:
            continue
        existing_versions.add(v.get("version"))
        res["version_history"].append({
            "version": v.get("version"),
            "path": p,
            "sha256": v.get("sha256"),
            "parent": v.get("parent"),
            "role": v.get("role", "edited"),
            "touched_ids": v.get("touched_ids", []),
            "untouched_count": v.get("untouched_count"),
        })

    # 逐元素 provenance（改动可追溯）
    for ch in report.get("changes", []):
        res.setdefault("provenance", [])
        res["provenance"].append({
            "element": ch.get("element"),
            "kind": "patch",
            "op": ch.get("op"),
            "change": ch.get("detail"),
            "old": ch.get("old"),
            "new": ch.get("new"),
            "version": report.get("version"),
            "source_ref": os.path.basename(report.get("svg_in", "")),
            "confirmed": True,
        })

    # 来源
    if report.get("svg_in"):
        src = os.path.basename(report["svg_in"])
        res.setdefault("sources", [])
        if not any(s.get("ref") == src for s in res["sources"]):
            res["sources"].append({"ref": src, "path": report["svg_in"],
                                   "used_for": "局部修改基底（baseline）"})

    # 改动日志（同一 (time, action, version) 不重复写入）
    res.setdefault("change_log", [])
    entry = {
        "time": report.get("time", now_iso()),
        "action": "local_patch",
        "version": report.get("version"),
        "ops": len(report.get("ops", [])),
        "touched_ids": report.get("touched_ids", []),
        "detail": report.get("notes", ""),
    }
    if not any(e.get("time") == entry["time"] and
               e.get("action") == entry["action"] and
               e.get("version") == entry["version"]
               for e in res["change_log"]):
        res["change_log"].append(entry)

    # 导出件：仅成功导出写入 export_files，失败尝试写入 degradations（不冒充产物）
    export_records = load_json(os.path.join(work_dir, "export_records.json"))
    if export_records:
        records = export_records.get("records", []) or []
        res["export_files"] = [r for r in records
                               if r.get("status") != "failed" and r.get("tool")]
        for r in records:
            if r.get("status") == "failed":
                res.setdefault("degradations", [])
                res["degradations"].append({
                    "item": r.get("format"),
                    "reason": r.get("note", "导出失败"),
                    "impact": "缺少 %s 导出件" % r.get("format"),
                    "mitigation": "保留 SVG 源文件，安装 rsvg-convert 或 inkscape 后重跑 export",
                })

    if status:
        res["status"] = status
    elif not report:
        res["status"] = "failed"
    else:
        ok_exports = [r for r in res.get("export_files", [])
                      if r.get("status") != "failed" and r.get("tool")]
        res["status"] = "complete" if ok_exports else "partial"

    save_json(result_path, res)
    return res
