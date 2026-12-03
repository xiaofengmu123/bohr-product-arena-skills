#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""core_impl.py — sci-figure-patch 核心实现（仅 Python 标准库）。

设计取舍（相对"整图重绘"类 Skill）：
  1. 局部修改优先：按 id 定位目标元素，只替换目标跨度，未触及字节保持不变；
  2. 连续版本保护：versions/manifest.json 为 append-only 台账，v0 原图永不覆盖，
     每次修改追加 vN + sha256 + unified diff，可 rollback；
  3. 证据溯源：每条修改都要求 locator + 逐字 quote，图元经 data-evidence-id 互指。

所有函数只做受限 I/O 或为纯函数，便于 selftest 单独验证。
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
VALID_STATUS = ("complete", "partial", "failed")
TEXT_TAGS = ("text", "tspan", "title", "desc")


# --------------------------------------------------------------------------- #
# 基础工具：时间 / 哈希 / 读写（容错、不崩溃）
# --------------------------------------------------------------------------- #
def now_iso():
    return datetime.now(timezone.utc).astimezone().isoformat(timespec="seconds")


def read_text(path, max_bytes=MAX_FILE_BYTES):
    if not os.path.isfile(path):
        return ""
    try:
        if os.path.getsize(path) > max_bytes:
            return ""
    except OSError:
        return ""
    for enc in ("utf-8-sig", "utf-8", "latin-1"):
        try:
            with open(path, "r", encoding=enc) as f:
                return f.read()
        except (UnicodeDecodeError, UnicodeError):
            continue
    try:
        with open(path, "rb") as f:
            return f.read(8192).decode("latin-1", errors="replace")
    except OSError:
        return ""


def load_json(path):
    text = read_text(path)
    if not text:
        return {}
    try:
        obj = json.loads(text)
        return obj if isinstance(obj, (dict, list)) else {}
    except ValueError:
        return {}


def save_json(path, obj):
    d = os.path.dirname(os.path.abspath(path))
    os.makedirs(d, exist_ok=True)
    tmp = path + ".tmp"
    with open(tmp, "w", encoding="utf-8") as f:
        json.dump(obj, f, ensure_ascii=False, indent=2)
    os.replace(tmp, path)
    return path


def file_sha256(path):
    h = hashlib.sha256()
    try:
        with open(path, "rb") as f:
            for chunk in iter(lambda: f.read(65536), b""):
                h.update(chunk)
        return h.hexdigest()
    except OSError:
        return ""


# --------------------------------------------------------------------------- #
# 输入发现与解析
# --------------------------------------------------------------------------- #
def discover_inputs(input_dir):
    case_path = task_path = ""
    materials, warnings = [], []
    if not os.path.isdir(input_dir):
        return "", "", [], ["输入目录不存在: %s" % input_dir]
    for name in sorted(os.listdir(input_dir)):
        p = os.path.join(input_dir, name)
        if not os.path.isfile(p):
            continue
        low = name.lower()
        if low == "case.json":
            case_path = p
        elif low == "task.md":
            task_path = p
        elif name.startswith("."):
            continue
        elif low.endswith((".pdf", ".svg", ".png", ".jpg", ".jpeg",
                           ".txt", ".md", ".csv", ".tsv", ".json")):
            materials.append(p)
        else:
            warnings.append("忽略不支持的文件: %s" % name)
    if not case_path:
        warnings.append("未找到 case.json")
    if not task_path:
        warnings.append("未找到 task.md")
    return case_path, task_path, materials, warnings


def find_contract(data):
    if not isinstance(data, dict):
        return {}
    for key in ("output_contract", "contract", "output_schema"):
        if isinstance(data.get(key), dict):
            return data[key]
    out = data.get("output")
    if isinstance(out, dict):
        for key in ("contract", "schema"):
            if isinstance(out.get(key), dict):
                return out[key]
    return {}


def scan_case(case_path):
    data = load_json(case_path)
    if not isinstance(data, dict):
        data = {}
    request = (data.get("edit_request") or data.get("edits")
               or data.get("modifications") or data.get("instruction")
               or data.get("task") or data.get("description") or "")
    if isinstance(request, (dict, list)):
        request = json.dumps(request, ensure_ascii=False)
    return {
        "case_id": str(data.get("case_id") or data.get("id") or "unknown"),
        "output_contract": find_contract(data),
        "edit_request": str(request),
        "raw_keys": sorted(data.keys()),
        "raw": data,
    }


def scan_task(task_path):
    return {"path": task_path, "head": read_text(task_path)[:8000]}


def default_for_contract(spec):
    if isinstance(spec, str):
        s = spec.strip().lower()
        if s in ("array", "list"):
            return []
        if s in ("object", "dict", "map"):
            return {}
        if s in ("string", "str", "text"):
            return ""
        if s in ("bool", "boolean"):
            return False
        if s in ("number", "float", "int", "integer"):
            return None
        return None
    if isinstance(spec, (list, dict)):
        return [] if isinstance(spec, list) else {}
    return None


def echo_contract(res, contract):
    """原样回填 output_contract 全部键：不改名、不删已有键、缺值按类型给空。"""
    if isinstance(contract, dict):
        for key, spec in contract.items():
            res.setdefault(key, default_for_contract(spec))
    elif isinstance(contract, list):
        for key in contract:
            if isinstance(key, str):
                res.setdefault(key, None)
    return res


def make_skeleton(summary, time_iso):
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
            "detail": "初始 partial 骨架落盘，后续仅做增量改进",
        }],
        "runtime": {
            "started_at": time_iso,
            "case_keys": summary.get("raw_keys", []),
            "output_contract": summary.get("output_contract", {}),
            "budget": {"total_seconds": 900, "max_requests": 64},
        },
    }
    return echo_contract(res, summary.get("output_contract", {}))


# --------------------------------------------------------------------------- #
# PDF 文本抽取（外部工具经 subprocess 调用，缺失时如实标注）
# --------------------------------------------------------------------------- #
def extract_pdf_text(pdf_path, work_dir):
    exe = shutil.which("pdftotext")
    if not exe:
        return {}, "pdftotext 不可用"
    out_txt = os.path.join(work_dir, os.path.basename(pdf_path) + ".txt")
    try:
        r = subprocess.run([exe, "-layout", pdf_path, out_txt],
                           capture_output=True, timeout=300)
    except (OSError, subprocess.TimeoutExpired) as e:
        return {}, "pdftotext 异常: %s" % e
    if r.returncode != 0 or not os.path.isfile(out_txt):
        return {}, "pdftotext 退出码 %d" % r.returncode
    text = read_text(out_txt)
    if not text.strip():
        return {}, "PDF 无文本层（需 OCR，标注后人工复核）"
    pages = {i: p for i, p in enumerate(re.split(r"\f", text), 1) if p.strip()}
    return pages, "pdftotext -layout"


# --------------------------------------------------------------------------- #
# SVG 图元清单与最小局部修改
# --------------------------------------------------------------------------- #
def _local(tag):
    return tag.rsplit("}", 1)[-1] if "}" in tag else tag


def _strip_tags(s):
    return re.sub(r"<[^>]+>", "", s).strip()


def _escape_text(v):
    return str(v).replace("&", "&amp;").replace("<", "&lt;").replace(">", "&gt;")


def _escape_attr(v):
    return str(v).replace("&", "&amp;").replace('"', "&quot;").replace("<", "&lt;")


def _attr(attrs, name):
    m = re.search(r'\b%s\s*=\s*["\']([^"\']*)["\']' % re.escape(name), attrs)
    return m.group(1) if m else None


def svg_inventory(path):
    raw = read_text(path)
    if not raw:
        return {"ok": False, "error": "读取失败或文件为空/超限"}
    try:
        root = ET.fromstring(raw)
    except ET.ParseError as e:
        return {"ok": False, "error": "SVG 无法解析: %s" % e}
    counts, ids, texts = {}, [], []
    for el in root.iter():
        tag = _local(el.tag)
        counts[tag] = counts.get(tag, 0) + 1
        eid = el.get("id")
        if eid:
            ids.append(eid)
        if tag in TEXT_TAGS:
            t = "".join(el.itertext()).strip()
            if t:
                texts.append({"id": eid, "tag": tag, "text": t})
    return {"ok": True, "root_tag": _local(root.tag), "counts": counts,
            "ids": ids, "texts": texts, "bytes": len(raw.encode("utf-8"))}


def _iter_tags(raw):
    """逐标签扫描；yield (match, is_close, local_name, attrs, self_close)。

    说明：正则用 [^>]* 解析属性，属性值内含 '>' 的极端 SVG 不在此列（可读性取舍）。
    """
    for m in re.finditer(r'<(/?)([A-Za-z_][\w:.-]*)([^>]*)>', raw):
        attrs = m.group(3)
        yield m, m.group(1) == "/", _local(m.group(2)), attrs, \
            attrs.rstrip().endswith("/")


def find_element_span(raw, tag, eid):
    """定位 id=eid 的 <tag> 元素，正确处理同名标签嵌套；返回 span dict 或 None。"""
    depth = 0
    start = open_end = None
    for m, is_close, name, attrs, self_close in _iter_tags(raw):
        if is_close:
            if start is not None and name == tag:
                depth -= 1
                if depth == 0:
                    return {"start": start, "open_end": open_end,
                            "content_start": open_end, "content_end": m.start(),
                            "close_end": m.end()}
            continue
        if self_close:
            if start is None and name == tag and _attr(attrs, "id") == eid:
                return {"start": m.start(), "open_end": m.end(),
                        "content_start": m.end(), "content_end": m.end(),
                        "close_end": None}
            continue
        if start is None:
            if name == tag and _attr(attrs, "id") == eid:
                start, open_end = m.start(), m.end()
                depth = 1
        elif name == tag:
            depth += 1
    return None


def find_open_tag_by_id(raw, eid):
    for m, is_close, name, attrs, _self_close in _iter_tags(raw):
        if not is_close and _attr(attrs, "id") == eid:
            return m, name, attrs
    return None, None, None


def find_text_by_match(raw, match_text):
    """按可见文本匹配唯一的叶子 text/tspan 元素；返回 span dict 或 None。"""
    pat = re.compile(
        r'<(?P<tag>text|tspan)\b(?P<attrs>[^>]*)>(?P<body>.*?)</(?P=tag)>',
        re.DOTALL)
    hits = []
    for m in pat.finditer(raw):
        if "<" in m.group("body"):
            continue  # 含子标签的非叶子节点，请用 element_id 精确定位
        if _strip_tags(m.group("body")) == match_text:
            hits.append(m)
    if len(hits) == 1:
        return {"start": hits[0].start(), "open_end": hits[0].end(),
                "content_start": hits[0].start("body"),
                "content_end": hits[0].end("body"),
                "close_end": hits[0].end()}
    return None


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
            return raw, {"ok": False, "op": op, "error": "缺少 new/value"}
        span = None
        if eid:
            m, tag, _ = find_open_tag_by_id(raw, eid)
            if m:
                span = find_element_span(raw, tag, eid)
        if not span and match_text is not None:
            span = find_text_by_match(raw, match_text)
        if not span:
            return raw, {"ok": False, "op": op,
                         "error": "未唯一定位目标文本元素（id=%r match_text=%r）"
                                  % (eid, match_text)}
        content = raw[span["content_start"]:span["content_end"]]
        before = _strip_tags(content)
        if op == "set_text":
            after = str(new)
            new_content = _escape_text(new)
        else:
            if old is None or old not in content:
                return raw, {"ok": False, "op": op,
                             "error": "文本中未找到待替换片段 %r" % old}
            new_content = content.replace(old, str(new))
            after = _strip_tags(new_content)
        return (raw[:span["content_start"]] + new_content + raw[span["content_end"]:],
                {"ok": True, "op": op, "id": eid or match_text,
                 "before": before, "after": after})

    if op == "set_attr":
        if not eid or not attr or new is None:
            return raw, {"ok": False, "op": op,
                         "error": "set_attr 需要 element_id、attr、new"}
        m, tag, attrs = find_open_tag_by_id(raw, eid)
        if not m:
            return raw, {"ok": False, "op": op, "error": "未找到 id=%s 的元素" % eid}
        attr_re = re.compile(r'(\b%s\s*=\s*)(["\'])(.*?)\2' % re.escape(attr),
                             re.DOTALL)
        mm = attr_re.search(attrs)
        before = mm.group(3) if mm else None
        if mm:
            new_attrs = (attrs[:mm.start()] + mm.group(1) + mm.group(2)
                         + _escape_attr(new) + mm.group(2) + attrs[mm.end():])
        else:
            new_attrs = attrs.rstrip() + ' %s="%s"' % (attr, _escape_attr(new))
        new_raw = raw[:m.start()] + "<%s%s>" % (tag, new_attrs) + raw[m.end():]
        return new_raw, {"ok": True, "op": op, "id": eid, "attr": attr,
                         "before": before, "after": str(new)}

    if op == "remove_element":
        if not eid:
            return raw, {"ok": False, "op": op,
                         "error": "remove_element 需要 element_id"}
        m, tag, _ = find_open_tag_by_id(raw, eid)
        if not m:
            return raw, {"ok": False, "op": op, "error": "未找到 id=%s 的元素" % eid}
        span = find_element_span(raw, tag, eid)
        if not span:
            return raw, {"ok": False, "op": op,
                         "error": "无法定位 id=%s 的闭合标签" % eid}
        end = span["close_end"] if span["close_end"] is not None else span["open_end"]
        removed = raw[span["start"]:end]
        return (raw[:span["start"]] + raw[end:],
                {"ok": True, "op": op, "id": eid, "removed": removed[:160]})

    return raw, {"ok": False, "op": op, "error": "未知操作 op=%r" % op}


def apply_edits(raw, edits):
    new_raw, report = raw, {"edits": [], "errors": []}
    for i, edit in enumerate(edits):
        new_raw, rep = apply_edit(new_raw, edit)
        rep["index"] = i
        rep["evidence_id"] = edit.get("evidence_id", "")
        (report["edits"] if rep.get("ok") else report["errors"]).append(rep)
    return new_raw, report


def tag_evidence(raw, edits):
    """把 evidence_id 写入被改图元的 data-evidence-id，实现图元与证据互指。"""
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
            tagged.append({"element": eid, "evidence_id": evid,
                           "tagged": True, "note": "已存在"})
            continue
        new_attrs = attrs.rstrip() + ' data-evidence-id="%s"' % _escape_attr(evid)
        raw = raw[:m.start()] + "<%s%s>" % (tag, new_attrs) + raw[m.end():]
        tagged.append({"element": eid, "evidence_id": evid, "tagged": True})
    return raw, tagged


def diff_svg(before, after, fromfile="before", tofile="after"):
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
# 连续版本保护：append-only manifest，v0 永不覆盖
# --------------------------------------------------------------------------- #
def load_version_manifest(versions_dir):
    m = load_json(os.path.join(versions_dir, "manifest.json"))
    if isinstance(m, dict) and isinstance(m.get("items"), list):
        return m
    return {"schema": "version-manifest/1", "current": None, "items": []}


def _rel(path, base):
    try:
        return os.path.relpath(path, base).replace(os.sep, "/")
    except ValueError:
        return path.replace(os.sep, "/")


def build_version_chain(versions_dir, out_dir, out_name, source_raw, new_raw):
    """首次修改快照 v0+v1；之后追加 vN(parent=vN-1)。返回 (manifest, diff)。"""
    os.makedirs(versions_dir, exist_ok=True)
    manifest = load_version_manifest(versions_dir)
    current = manifest.get("current")
    n = int(str(current).lstrip("v") or "0") + 1 if current else 1
    items = list(manifest.get("items", []))
    parent = current or ("v0" if n == 1 else "v%d" % (n - 1))

    if n == 1:
        v0_dir = os.path.join(versions_dir, "v0_original")
        os.makedirs(v0_dir, exist_ok=True)
        v0_path = os.path.join(v0_dir, out_name)
        with open(v0_path, "w", encoding="utf-8") as f:
            f.write(source_raw)
        items = [{"version_id": "v0", "parent": None, "role": "original",
                  "path": _rel(v0_path, out_dir), "sha256": file_sha256(v0_path)}]
        parent = "v0"

    vid = "v%d" % n
    v_dir = os.path.join(versions_dir, "%s_modified" % vid)
    os.makedirs(v_dir, exist_ok=True)
    v_path = os.path.join(v_dir, out_name)
    with open(v_path, "w", encoding="utf-8") as f:
        f.write(new_raw)
    diff = diff_svg(source_raw, new_raw, fromfile=parent, tofile=vid)
    items.append({"version_id": vid, "parent": parent, "role": "modified",
                  "path": _rel(v_path, out_dir), "sha256": file_sha256(v_path),
                  "diff": {"lines_added": diff["lines_added"],
                           "lines_removed": diff["lines_removed"]}})
    manifest = {"schema": "version-manifest/1", "current": vid, "items": items}
    save_json(os.path.join(versions_dir, "manifest.json"), manifest)
    return manifest, diff


def rollback_to(versions_dir, out_dir, out_name, version_id):
    manifest = load_version_manifest(versions_dir)
    item = next((it for it in manifest.get("items", [])
                 if it.get("version_id") == version_id), None)
    if not item:
        return {"ok": False, "error": "版本 %s 不存在" % version_id}
    src = os.path.join(out_dir, item["path"].replace("/", os.sep))
    if not os.path.isfile(src):
        return {"ok": False, "error": "版本文件缺失: %s" % src}
    dst = os.path.join(out_dir, out_name)
    shutil.copyfile(src, dst)
    manifest["current"] = version_id
    save_json(os.path.join(versions_dir, "manifest.json"), manifest)
    return {"ok": True, "restored": version_id, "from": src, "to": dst}


# --------------------------------------------------------------------------- #
# 导出（外部渲染器经 subprocess 调用，缺失时如实降级）
# --------------------------------------------------------------------------- #
def _run(cmd, timeout=180):
    try:
        return subprocess.run(cmd, capture_output=True, timeout=timeout).returncode == 0
    except (OSError, subprocess.TimeoutExpired):
        return False


def export_svg(svg_path, out_dir):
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
        errors.append("status 非法: %r（应为 complete|partial|failed）"
                      % res.get("status"))
    for p in res.get("primary_outputs", []):
        if isinstance(p, dict) and p.get("path") \
                and not os.path.exists(os.path.join(output_dir, p["path"])):
            errors.append("主产物缺失: %s" % p["path"])
    for f in res.get("editable_source_files", []):
        path = f.get("path") if isinstance(f, dict) else f
        full = os.path.join(output_dir, path) if path else ""
        if not path:
            continue
        if not os.path.exists(full):
            warnings.append("可编辑源文件缺失: %s" % path)
        elif path.lower().endswith(".svg"):
            try:
                ET.parse(full)
            except ET.ParseError as e:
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
    if not res.get("versions"):
        warnings.append("versions 为空（连续版本保护未运行）")
    return errors, warnings


def build_provenance(ev_list, version_id="v1"):
    prov = []
    for ev in ev_list:
        for t in ev.get("maps_to") or []:
            prov.append({"element": t, "kind": ev.get("claim_kind", "edit"),
                         "evidence_id": ev.get("id"),
                         "source_ref": ev.get("source_ref", ""),
                         "mapping": ev.get("edit") or ev.get("claim", ""),
                         "version": version_id,
                         "confirmed": ev.get("status") == "confirmed"})
    return prov


def build_sources(ev_list, source_ref=""):
    refs = {}
    if source_ref:
        refs[source_ref] = {"ref": source_ref, "used_for": ["源图"]}
    for ev in ev_list:
        r = ev.get("source_ref") or "unknown"
        refs.setdefault(r, {"ref": r, "used_for": []})
        kind = ev.get("claim_kind", "edit")
        if kind not in refs[r]["used_for"]:
            refs[r]["used_for"].append(kind)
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
    current = (report.get("manifest", {}) or {}).get("current", "v1") if report else "v1"
    res["provenance"] = build_provenance(ev_list, current)

    if report:
        name = report.get("output_name", "figure.svg")
        res["primary_outputs"] = [{"path": name, "kind": "svg"}]
        res["editable_source_files"] = [{
            "path": name, "kind": "svg", "layers": True, "editable_text": True,
            "sha256": report.get("sha256_after", ""),
            "note": "仅局部修改，其余内容保留自源文件",
        }]
        res["versions"] = (report.get("manifest", {}) or {}).get("items", [])
        if report.get("change_log"):
            res["change_log"].extend(report["change_log"])

    if export and isinstance(export.get("records"), list):
        ok = [r for r in export["records"] if r.get("ok")]
        bad = [r for r in export["records"] if not r.get("ok")]
        res["export_files"] = ok
        for r in bad:
            res["degradations"].append({
                "item": "export", "reason": r.get("reason", "导出失败"),
                "impact": "无 %s 导出件" % r.get("format", "raster"),
                "mitigation": "保留可编辑 SVG，安装渲染器后重跑 export",
            })

    res["sources"] = build_sources(ev_list,
                                   report.get("source_ref", "") if report else "")
    errors = list(res.get("errors") or [])
    if errors:
        res["status"] = "failed"
    elif res.get("primary_outputs"):
        res["status"] = "complete"
    else:
        res["status"] = "partial"
    save_json(result_path, res)
    return res
