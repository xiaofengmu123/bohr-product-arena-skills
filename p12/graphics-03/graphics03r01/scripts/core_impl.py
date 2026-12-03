#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""core_impl.py — sci-figure-patch 核心实现（仅 Python 标准库）。

职责边界：
  发现输入 -> 解析 case.json/task.md -> 抽取材料文本与 SVG 图元清单
  -> 依据 edit_spec 做最小局部修改 -> 生成版本链与 diff -> 导出 -> 自检 -> 合并结果。

设计取舍（相对"整图重绘"类 Skill）：
  1. 局部修改优先于重绘：只改目标图元，其余字节保留，使 diff 最小、可回退。
  2. 连续版本保护：v0 原图永不覆盖，v1 修改件落盘，version 链记录 parent/sha256/diff。
  3. 证据溯源强化：每条修改都有 locator + 逐字 quote，evidence_map 记录 edit 的
     操作、元素 id、before/after，图元经 data-evidence-id 与证据互指。
"""

import difflib
import hashlib
import json
import os
import re
import shutil
import subprocess
import xml.etree.ElementTree as ET
from datetime import datetime, timezone

MAX_FILE_BYTES = 2 * 1024 * 1024          # 单文件上限，超限跳过并记录
VALID_STATUS = {"complete", "partial", "failed"}
TEXT_ELEMENT_RE = re.compile(
    r'<(?P<tag>text|tspan)\b(?P<attrs>[^>]*)>(?P<body>.*?)</(?P=tag)>', re.DOTALL)
OPEN_TAG_RE = re.compile(r'<(?P<tag>[A-Za-z_:][\w:.-]*)(?P<attrs>[^>]*)>')


# --------------------------------------------------------------------------- #
# 基础工具：时间 / 哈希 / 读写
# --------------------------------------------------------------------------- #
def now_iso():
    return datetime.now(timezone.utc).astimezone().isoformat(timespec="seconds")


def file_sha256(path):
    h = hashlib.sha256()
    try:
        with open(path, "rb") as f:
            for chunk in iter(lambda: f.read(65536), b""):
                h.update(chunk)
        return h.hexdigest()
    except OSError:
        return ""


def read_text(path, max_bytes=MAX_FILE_BYTES):
    if not os.path.exists(path):
        return ""
    try:
        if os.path.getsize(path) > max_bytes:
            return "[跳过：文件超过 %d 字节，实际 %d 字节] %s" % (
                max_bytes, os.path.getsize(path), path)
    except OSError:
        return ""
    try:
        with open(path, "r", encoding="utf-8-sig", errors="replace") as f:
            return f.read()
    except Exception:
        try:
            with open(path, "r", encoding="latin-1", errors="replace") as f:
                return f.read()
        except Exception as e:
            return "[读取失败: %s] %s" % (e, path)


def load_json(path):
    try:
        text = read_text(path)
        if not text or text.startswith("["):
            return {}
        return json.loads(text)
    except Exception:
        return {}


def save_json(path, obj):
    d = os.path.dirname(os.path.abspath(path))
    os.makedirs(d, exist_ok=True)
    tmp = path + ".tmp"
    with open(tmp, "w", encoding="utf-8") as f:
        json.dump(obj, f, ensure_ascii=False, indent=2)
    os.replace(tmp, path)
    return path


# --------------------------------------------------------------------------- #
# 输入发现与解析
# --------------------------------------------------------------------------- #
def discover_inputs(input_dir):
    case_path = os.path.join(input_dir, "case.json")
    task_path = os.path.join(input_dir, "task.md")
    warnings = []
    if not os.path.exists(case_path):
        case_path = ""
        warnings.append("未找到 /input/case.json")
    if not os.path.exists(task_path):
        task_path = ""
        warnings.append("未找到 /input/task.md")
    materials = []
    if os.path.isdir(input_dir):
        for name in sorted(os.listdir(input_dir)):
            p = os.path.join(input_dir, name)
            if not os.path.isfile(p) or name in ("case.json", "task.md"):
                continue
            low = name.lower()
            if low.endswith((".pdf", ".svg", ".png", ".jpg", ".jpeg", ".txt",
                             ".md", ".csv", ".tsv", ".json", ".xlsx", ".docx")):
                materials.append(p)
            else:
                warnings.append("忽略不支持的材料文件: %s" % name)
    return case_path, task_path, materials, warnings


def scan_case(case_path):
    data = load_json(case_path) if case_path else {}
    if not isinstance(data, dict):
        data = {}
    case_id = data.get("case_id") or data.get("id") or data.get("caseId") or "unknown"
    contract = data.get("output_contract") or {}
    if not isinstance(contract, dict):
        contract = {}
    edit_req = (data.get("edit_request") or data.get("edits")
                or data.get("modifications") or data.get("instruction")
                or data.get("task") or data.get("description") or {})
    return {
        "case_id": case_id,
        "output_contract": contract,
        "edit_request": edit_req,
        "raw_keys": sorted(data.keys()),
        "raw": data,
    }


def scan_task(task_path):
    text = read_text(task_path) if task_path else ""
    if len(text) > 8000:
        text = text[:8000] + "\n...[截断]"
    return {"path": task_path, "head": text}


def _default_for_contract(spec):
    if isinstance(spec, dict):
        return {}
    if isinstance(spec, list):
        return []
    if isinstance(spec, str):
        s = spec.strip().lower()
        if s in ("array", "list"):
            return []
        if s in ("object", "dict", "map"):
            return {}
        if s in ("string", "str", "text"):
            return ""
        if s in ("number", "float", "int", "integer"):
            return None
        if s in ("bool", "boolean"):
            return False
        return None
    return None


def echo_contract(res, contract):
    if isinstance(contract, dict):
        for key, spec in contract.items():
            res.setdefault(key, _default_for_contract(spec))
    elif isinstance(contract, list):
        for key in contract:
            if isinstance(key, str):
                res.setdefault(key, None)
    return res


def make_skeleton(summary, time_iso):
    contract = summary.get("output_contract") or {}
    res = {
        "case_id": summary.get("case_id", "unknown"),
        "status": "partial",
        "primary_outputs": [],
        "editable_source_files": [],
        "export_files": [],
        "versions": [],
        "provenance": [],
        "evidence_map": [],
        "sources": [],
        "uncertainty": [],
        "pending_human": [],
        "errors": [],
        "degradations": [],
        "change_log": [{
            "time": time_iso, "action": "scaffold",
            "detail": "初始骨架落盘（status=partial），后续仅做增量改进",
        }],
        "runtime": {
            "started_at": time_iso,
            "case_keys": summary.get("raw_keys", []),
            "budget": {"total_seconds": 900, "max_requests": 64},
        },
    }
    return echo_contract(res, contract)


# --------------------------------------------------------------------------- #
# 材料文本抽取
# --------------------------------------------------------------------------- #
def extract_pdf_text(pdf_path, work_dir):
    exe = shutil.which("pdftotext")
    if not exe:
        return {}, "pdftotext 不可用，无法提取 PDF 文本"
    out_txt = os.path.join(work_dir, os.path.basename(pdf_path) + ".txt")
    try:
        r = subprocess.run([exe, "-layout", pdf_path, out_txt],
                           capture_output=True, timeout=300)
        if r.returncode != 0 or not os.path.exists(out_txt):
            return {}, "pdftotext 退出码 %d" % r.returncode
        text = read_text(out_txt)
        if not text.strip():
            return {}, "PDF 无文本层（需 OCR，用 pdftoppm 后人工/OCR 复核）"
        pages = {}
        for i, part in enumerate(re.split(r"\f", text), 1):
            if part.strip():
                pages[i] = part
        return pages, ""
    except Exception as e:
        return {}, "pdftotext 异常: %s" % e


# --------------------------------------------------------------------------- #
# SVG 图元清单与最小局部修改
# --------------------------------------------------------------------------- #
def _local(tag):
    return tag.rsplit("}", 1)[-1] if "}" in tag else tag


def _strip_tags(s):
    return re.sub(r"<[^>]+>", "", s).strip()


def _escape_attr(v):
    return (str(v).replace("&", "&amp;").replace('"', "&quot;")
            .replace("<", "&lt;"))


def _escape_text(v):
    return (str(v).replace("&", "&amp;").replace("<", "&lt;")
            .replace(">", "&gt;"))


def svg_inventory(path):
    """返回 SVG 图元清单：标签计数、id 列表、文本内容。"""
    try:
        tree = ET.parse(path)
    except Exception as e:
        return {"ok": False, "error": "SVG 无法解析: %s" % e}
    root = tree.getroot()
    counts, ids, texts = {}, [], []
    for el in root.iter():
        tag = _local(el.tag)
        counts[tag] = counts.get(tag, 0) + 1
        eid = el.get("id")
        if eid:
            ids.append(eid)
        if tag in ("text", "tspan", "title", "desc"):
            t = "".join(el.itertext()).strip()
            if t:
                texts.append({"id": eid, "tag": tag, "text": t})
    return {"ok": True, "root_tag": _local(root.tag), "counts": counts,
            "ids": ids, "texts": texts}


def _match_attr(attrs, name):
    m = re.search(r'\b%s\s*=\s*["\']([^"\']*)["\']' % re.escape(name), attrs)
    return m.group(1) if m else None


def find_text_elements(raw):
    out = []
    for m in TEXT_ELEMENT_RE.finditer(raw):
        attrs = m.group("attrs")
        body = m.group("body")
        out.append({
            "tag": m.group("tag"),
            "id": _match_attr(attrs, "id"),
            "attrs": attrs,
            "body": body,
            "plain": _strip_tags(body),
            "start": m.start(),
            "end": m.end(),
        })
    return out


def find_open_tag_by_id(raw, eid):
    for m in OPEN_TAG_RE.finditer(raw):
        if _match_attr(m.group("attrs"), "id") == eid:
            return m, m.group("tag"), m.group("attrs")
    return None, None, None


def _select_text_elements(raw, edit):
    eid = edit.get("element_id") or edit.get("id")
    match_text = edit.get("match_text")
    elements = find_text_elements(raw)
    matches = []
    if eid:
        matches = [el for el in elements if el["id"] == eid]
    if not matches and match_text is not None:
        leaf = [el for el in elements if "<" not in el["body"]]
        matches = [el for el in leaf if el["plain"] == match_text]
    if not matches and match_text is not None:
        matches = [el for el in elements if el["plain"] == match_text]
    return matches


def apply_edit(raw, edit):
    """对 SVG 文本执行单个最小修改，返回 (new_raw, report)。"""
    op = edit.get("op") or ""
    eid = edit.get("element_id") or edit.get("id")
    match_text = edit.get("match_text")
    new = edit.get("new")
    if new is None:
        new = edit.get("value")
    old = edit.get("old")
    if old is None:
        old = edit.get("before")
    attr = edit.get("attr") or edit.get("attribute") or ""

    if op in ("set_text", "replace_text"):
        if new is None:
            return raw, {"ok": False, "op": op,
                         "error": "缺少 new/value"}
        matches = _select_text_elements(raw, edit)
        if len(matches) != 1:
            return raw, {"ok": False, "op": op,
                         "error": "匹配到 %d 个图元（期望 1 个），id=%s match_text=%r"
                                  % (len(matches), eid, match_text)}
        el = matches[0]
        before = el["plain"]
        if op == "set_text":
            new_body = _escape_text(new)
            after = new
        else:
            if old is not None and old not in el["body"]:
                return raw, {"ok": False, "op": op,
                             "error": "图元文本中未找到待替换片段 %r" % old}
            new_body = el["body"].replace(old if old is not None else "", str(new))
            after = _strip_tags(new_body)
        new_span = "<%s%s>%s</%s>" % (el["tag"], el["attrs"], new_body, el["tag"])
        raw = raw[:el["start"]] + new_span + raw[el["end"]:]
        return raw, {"ok": True, "op": op, "id": el["id"],
                     "before": before, "after": after}

    if op == "set_attr":
        if not eid or attr == "" or new is None:
            return raw, {"ok": False, "op": op,
                         "error": "set_attr 需要 element_id、attr、new"}
        m, tag, attrs = find_open_tag_by_id(raw, eid)
        if not m:
            return raw, {"ok": False, "op": op, "error": "未找到 id=%s 的元素" % eid}
        attr_re = re.compile(r'(\b%s\s*=\s*)(["\'])(.*?)\2' % re.escape(attr), re.DOTALL)
        mm = attr_re.search(attrs)
        before = mm.group(3) if mm else None
        if mm:
            new_attrs = (attrs[:mm.start()] + mm.group(1) + mm.group(2)
                         + _escape_attr(new) + mm.group(2) + attrs[mm.end():])
        else:
            new_attrs = attrs.rstrip() + ' %s="%s"' % (attr, _escape_attr(new))
        new_tag = "<%s%s>" % (tag, new_attrs)
        raw = raw[:m.start()] + new_tag + raw[m.end():]
        return raw, {"ok": True, "op": op, "id": eid, "attr": attr,
                     "before": before, "after": str(new)}

    if op == "remove_element":
        if not eid:
            return raw, {"ok": False, "op": op, "error": "remove_element 需要 element_id"}
        m, tag, _attrs = find_open_tag_by_id(raw, eid)
        if not m:
            return raw, {"ok": False, "op": op, "error": "未找到 id=%s 的元素" % eid}
        close = re.search(r'</%s>' % re.escape(tag), raw[m.end():])
        if not close:
            return raw, {"ok": False, "op": op,
                         "error": "未找到元素 id=%s 的闭合标签" % eid}
        end = m.end() + close.end()
        removed = raw[m.start():end]
        raw = raw[:m.start()] + raw[end:]
        return raw, {"ok": True, "op": op, "id": eid,
                     "removed": removed[:160]}

    return raw, {"ok": False, "op": op, "error": "未知操作 op=%r" % op}


def apply_edits(raw, edits):
    new_raw, report = raw, {"edits": [], "errors": []}
    for i, edit in enumerate(edits):
        new_raw, rep = apply_edit(new_raw, edit)
        rep["index"] = i
        rep["evidence_id"] = edit.get("evidence_id") or ""
        (report["edits"] if rep.get("ok") else report["errors"]).append(rep)
    return new_raw, report


def tag_evidence(raw, edits):
    """把 evidence_id 写入被修改图元的 data-evidence-id，实现图元与证据互指。"""
    tagged = []
    for edit in edits:
        eid = edit.get("element_id") or edit.get("id")
        evid = edit.get("evidence_id") or ""
        if not eid or not evid:
            continue
        m, tag, attrs = find_open_tag_by_id(raw, eid)
        if not m:
            tagged.append({"element": eid, "evidence_id": evid, "tagged": False})
            continue
        if re.search(r'\bdata-evidence-id\s*=', attrs):
            tagged.append({"element": eid, "evidence_id": evid, "tagged": True,
                           "note": "已存在 data-evidence-id"})
            continue
        new_attrs = attrs.rstrip() + ' data-evidence-id="%s"' % _escape_attr(evid)
        raw = raw[:m.start()] + "<%s%s>" % (tag, new_attrs) + raw[m.end():]
        tagged.append({"element": eid, "evidence_id": evid, "tagged": True})
    return raw, tagged


def diff_svg(before, after, fromfile="v0_original", tofile="v1_modified"):
    ud = list(difflib.unified_diff(
        before.splitlines(keepends=True), after.splitlines(keepends=True),
        fromfile=fromfile, tofile=tofile))
    added = sum(1 for l in ud if l.startswith("+") and not l.startswith("+++"))
    removed = sum(1 for l in ud if l.startswith("-") and not l.startswith("---"))
    return {"unified_diff": "".join(ud), "lines_added": added,
            "lines_removed": removed,
            "bytes_before": len(before.encode("utf-8")),
            "bytes_after": len(after.encode("utf-8"))}


# --------------------------------------------------------------------------- #
# 导出（外部渲染器经 subprocess 调用，缺失时如实降级）
# --------------------------------------------------------------------------- #
def _run(cmd, timeout=180):
    try:
        r = subprocess.run(cmd, capture_output=True, timeout=timeout)
        return r.returncode == 0
    except Exception:
        return False


def export_svg(svg_path, out_dir, work_dir):
    base = os.path.splitext(os.path.basename(svg_path))[0]
    png = os.path.join(out_dir, base + ".png")
    pdf = os.path.join(out_dir, base + ".pdf")
    records = []

    rsvg = shutil.which("rsvg-convert")
    if rsvg:
        if _run([rsvg, "-w", "1600", "-h", "1000", "-o", png, svg_path]):
            records.append({"path": base + ".png", "format": "png",
                            "width_px": 1600, "height_px": 1000, "dpi": 300,
                            "color_space": "RGB", "tool": "rsvg-convert", "ok": True})
        if _run([rsvg, "-f", "pdf", "-o", pdf, svg_path]):
            records.append({"path": base + ".pdf", "format": "pdf",
                            "tool": "rsvg-convert", "ok": True})
        if records:
            return records

    ink = shutil.which("inkscape")
    if ink:
        if _run([ink, "--export-type=png", "--export-filename", png,
                 "--export-width", "1600", svg_path]):
            records.append({"path": base + ".png", "format": "png",
                            "width_px": 1600, "height_px": 1000, "dpi": 300,
                            "color_space": "RGB", "tool": "inkscape", "ok": True})
        if _run([ink, "--export-type=pdf", "--export-filename", pdf, svg_path]):
            records.append({"path": base + ".pdf", "format": "pdf",
                            "tool": "inkscape", "ok": True})
        if records:
            return records

    magick = shutil.which("magick")
    if magick and _run([magick, "-density", "300", svg_path, png]):
        records.append({"path": base + ".png", "format": "png", "dpi": 300,
                        "tool": "magick", "ok": True})
        return records

    records.append({"path": base + ".png", "format": "png", "tool": "none",
                    "ok": False,
                    "reason": "无可用栅格化工具（rsvg-convert/inkscape/magick 均缺失）"})
    return records


# --------------------------------------------------------------------------- #
# 自检与合并
# --------------------------------------------------------------------------- #
def validate_result(result_path, output_dir):
    errors, warnings = [], []
    if not os.path.exists(result_path):
        return ["result.json 不存在"], []
    res = load_json(result_path)
    if not isinstance(res, dict):
        return ["result.json 不是 JSON 对象"], []
    if not res.get("case_id"):
        errors.append("缺少 case_id")
    if res.get("status") not in VALID_STATUS:
        errors.append("status 非法: %r（应为 complete|partial|failed）" % res.get("status"))
    for p in res.get("primary_outputs", []):
        if isinstance(p, dict) and p.get("path"):
            if not os.path.exists(os.path.join(output_dir, p["path"])):
                errors.append("主产物缺失: %s" % p["path"])
    for f in res.get("editable_source_files", []):
        path = f.get("path") if isinstance(f, dict) else f
        if not path:
            continue
        full = os.path.join(output_dir, path)
        if not os.path.exists(full):
            warnings.append("可编辑源文件缺失: %s" % path)
        elif path.lower().endswith(".svg"):
            try:
                ET.parse(full)
            except Exception as e:
                errors.append("SVG 无法解析 %s: %s" % (path, e))
    for i, ev in enumerate(res.get("evidence_map", [])):
        if not ev.get("id"):
            errors.append("evidence_map[%d] 缺 id" % i)
        if not ev.get("quote"):
            errors.append("evidence_map[%d] 缺 quote（逐字原文）" % i)
        if not ev.get("locator"):
            errors.append("evidence_map[%d] 缺 locator" % i)
    if not res.get("change_log"):
        warnings.append("change_log 为空")
    return errors, warnings


def build_provenance(ev_list):
    prov = []
    for ev in ev_list:
        for t in ev.get("maps_to") or []:
            prov.append({
                "element": t,
                "kind": ev.get("claim_kind", "edit"),
                "evidence_id": ev.get("id"),
                "source_ref": ev.get("source_ref", ""),
                "mapping": ev.get("edit") or ev.get("claim", ""),
                "version": "v1",
                "confirmed": ev.get("status") == "confirmed",
            })
    return prov


def build_sources(ev_list, report):
    refs = {}
    for ev in ev_list:
        r = ev.get("source_ref") or "unknown"
        refs.setdefault(r, {"ref": r, "used_for": []})
        refs[r]["used_for"].append(ev.get("claim_kind", "edit"))
    if report and report.get("source_ref"):
        refs.setdefault(report["source_ref"], {"ref": report["source_ref"],
                                               "used_for": ["源图"]})
    return list(refs.values())


def merge_result(result_path, evidence_path, spec_path, work_path):
    res = load_json(result_path)
    if not isinstance(res, dict):
        res = make_skeleton({"case_id": "unknown", "output_contract": {},
                             "raw_keys": []}, now_iso())
    evidence = load_json(evidence_path) if evidence_path else {}
    spec = load_json(spec_path) if spec_path else {}
    report = load_json(os.path.join(work_path, "edit_report.json"))
    export = load_json(os.path.join(work_path, "export_records.json"))

    ev_list = evidence.get("evidence_map") or spec.get("evidence_map") or []
    if isinstance(ev_list, dict):
        ev_list = [ev_list]
    res["evidence_map"] = ev_list
    res["provenance"] = build_provenance(ev_list)

    if report:
        name = report.get("output_name", "figure.svg")
        res["primary_outputs"] = [{"path": name, "kind": "svg"}]
        res["editable_source_files"] = [{
            "path": name, "kind": "svg", "layers": True, "editable_text": True,
            "sha256": report.get("sha256_after", ""),
            "note": "仅局部修改，其余内容保留自源文件",
        }]
        res["versions"] = report.get("versions", [])
        if report.get("change_log"):
            res["change_log"].extend(report["change_log"])

    if export and export.get("records"):
        ok = [r for r in export["records"] if r.get("ok")]
        bad = [r for r in export["records"] if not r.get("ok")]
        res["export_files"] = ok
        for r in bad:
            res["degradations"].append({
                "item": "export", "reason": r.get("reason", "导出失败"),
                "impact": "无 %s 导出件" % r.get("format", "raster"),
                "mitigation": "保留可编辑 SVG，换环境或安装渲染器后重跑 export",
            })

    res["sources"] = build_sources(ev_list, report)
    errors = list(res.get("errors") or [])
    has_output = bool(res.get("primary_outputs"))
    if errors:
        res["status"] = "failed"
    elif has_output:
        res["status"] = "complete"
    else:
        res["status"] = "partial"
    save_json(result_path, res)
    return res
