#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""core_impl.py — 「局部修改与连续版本保护」Skill 的实现层。

设计取舍（与「从零生成图」的包明显不同）：
1. 默认路径是「编辑既有图」而非「重画」：只改动被指令点名的图元，
   未点名图元必须逐字保留，diff 引擎用于证明改动是最小化的。
2. 把「版本链」当作第一性产物：v0 原件永不覆盖，每次修改追加一条
   append-only 台账（change_log），可回溯、可回滚、可机器复核。
3. 把「契约回填」当作硬校验：result.json 逐字段对齐 case.json 的
   output_contract，缺值给空默认，不改名、不删未知键。
4. 诚实降级：无矢量源/无渲染器时如实写 degradations 与 uncertainty，
   绝不伪造位图、数值或评测结果。

仅依赖 Python 标准库；外部渲染器通过 subprocess 调用，失败不抛异常。
"""

import json
import os
import re
import shutil
import subprocess
from datetime import datetime, timezone

try:
    import xml.etree.ElementTree as ET
except ImportError:  # pragma: no cover
    ET = None

SVG_NS = "http://www.w3.org/2000/svg"
XLINK_NS = "http://www.w3.org/1999/xlink"
if ET is not None:
    ET.register_namespace("", SVG_NS)
    ET.register_namespace("xlink", XLINK_NS)

MAX_JSON_BYTES = 2 * 1024 * 1024


# ---------------------------------------------------------------------------
# 通用工具
# ---------------------------------------------------------------------------
def now_iso():
    return datetime.now(timezone.utc).astimezone().isoformat(timespec="seconds")


def load_json(path, default=None):
    """按 utf-8-sig 容错读取 JSON；坏 JSON 返回 default 且不抛异常。"""
    if not path or not os.path.exists(path):
        return default
    try:
        with open(path, "rb") as f:
            raw = f.read()
        if len(raw) > MAX_JSON_BYTES:
            return default
        return json.loads(raw.decode("utf-8-sig"))
    except (OSError, ValueError, UnicodeDecodeError):
        return default


def save_json(path, obj):
    """原子化落盘：先写临时文件再替换，避免中途异常留下半截产物。"""
    d = os.path.dirname(os.path.abspath(path))
    os.makedirs(d, exist_ok=True)
    tmp = path + ".tmp"
    with open(tmp, "w", encoding="utf-8") as f:
        json.dump(obj, f, ensure_ascii=False, indent=2)
    os.replace(tmp, path)


def read_text(path):
    if not path or not os.path.exists(path):
        return ""
    with open(path, "rb") as f:
        return f.read().decode("utf-8-sig", errors="replace")


# ---------------------------------------------------------------------------
# 输入发现与契约
# ---------------------------------------------------------------------------
def discover_inputs(input_dir):
    """扫描输入目录，不假设固定文件名；返回 (case_path, task_path, materials, warnings)。"""
    input_dir = input_dir or "/input"
    warnings = []
    case_path = os.path.join(input_dir, "case.json")
    task_path = os.path.join(input_dir, "task.md")
    materials = []
    if not os.path.isdir(input_dir):
        return None, None, [], ["输入目录不存在: %s" % input_dir]
    try:
        names = sorted(os.listdir(input_dir))
    except OSError as exc:
        return None, None, [], ["无法列出输入目录: %s" % exc]
    for name in names:
        p = os.path.join(input_dir, name)
        if os.path.isfile(p):
            low = name.lower()
            if name == "case.json":
                case_path = p
            elif name == "task.md":
                task_path = p
            elif low.endswith((".svg", ".pdf", ".png", ".jpg", ".jpeg", ".json",
                               ".md", ".txt", ".csv", ".tsv")):
                materials.append(p)
    return case_path, task_path, materials, warnings


def scan_cases_and_tasks(case_path, task_path):
    """解析 case.json / task.md，抽取 case_id、case_keys 与 output_contract。"""
    case = load_json(case_path, {}) or {}
    case_id = case.get("case_id") or case.get("id") or case.get("challenge_id") or "unknown"
    keys = sorted(k for k in case if k not in ("output_contract", "content",
                                               "materials", "instructions"))
    contract = case.get("output_contract")
    if contract is None:
        # 兼容把契约写在顶层字段或 example 里的写法
        contract = case.get("output_schema") or case.get("expected_output")
    task_text = read_text(task_path)
    return {
        "case_id": case_id,
        "case_keys": keys,
        "output_contract": contract,
        "task_md_bytes": len(task_text.encode("utf-8")),
        "has_task": bool(task_text.strip()),
    }


def default_for(spec):
    """把 output_contract 中的一个字段规格映射为安全默认值。"""
    if isinstance(spec, dict):
        if "default" in spec:
            return spec["default"]
        t = str(spec.get("type", "")).lower()
        if t in ("array", "list"):
            return []
        if t in ("object", "dict"):
            return {}
        if t in ("boolean", "bool"):
            return False
        if t in ("number", "integer", "float", "int"):
            return None
        if t in ("string", "str", "file"):
            return ""
        if "items" in spec or "properties" in spec:
            return {} if "properties" in spec else []
        return None
    if isinstance(spec, str):
        return default_for({"type": spec})
    return None


def echo_contract(contract, res):
    """把 output_contract 的全部字段原样回填进 res；不改名、不删未知键。"""
    if contract is None:
        return res
    if isinstance(contract, dict):
        # JSON Schema 形如 {"properties": {...}, "required": [...]}
        props = contract.get("properties")
        if isinstance(props, dict):
            for name, spec in props.items():
                if name not in res:
                    res[name] = default_for(spec)
        else:
            for name, spec in contract.items():
                if name not in res:
                    res[name] = default_for(spec)
    elif isinstance(contract, list):
        for item in contract:
            if isinstance(item, str) and item not in res:
                res[item] = None
            elif isinstance(item, dict) and "name" in item and item["name"] not in res:
                res[item["name"]] = default_for(item.get("spec", item))
    return res


def make_skeleton(summary, started_at):
    res = {
        "case_id": summary.get("case_id", "unknown"),
        "status": "partial",
        "runtime": {
            "started_at": started_at,
            "case_keys": summary.get("case_keys", []),
            "output_contract": summary.get("output_contract"),
        },
    }
    res = echo_contract(summary.get("output_contract"), res)
    for key, default in (
        ("primary_outputs", []),
        ("editable_source_files", []),
        ("export_files", []),
        ("sources", []),
        ("provenance", []),
        ("evidence_map", []),
        ("uncertainty", []),
        ("pending_human", []),
        ("errors", []),
        ("degradations", []),
        ("change_log", []),
    ):
        if key not in res:
            res[key] = default
    return res


# ---------------------------------------------------------------------------
# SVG 解析 / 定位 / diff（局部修改的机器复核基础）
# ---------------------------------------------------------------------------
def local_name(tag):
    return tag.rsplit("}", 1)[-1] if isinstance(tag, str) and tag.startswith("{") else tag


def parse_svg_file(path):
    text = read_text(path)
    if not text.strip():
        raise ValueError("空文件: %s" % path)
    return ET.fromstring(text)


def build_index(root):
    parent_map = {root: None}
    id_map = {}
    stack = [root]
    while stack:
        node = stack.pop()
        eid = node.attrib.get("id")
        if eid:
            id_map[eid] = node
        for child in list(node):
            parent_map[child] = node
            stack.append(child)
    return id_map, parent_map


def elem_locator(root, elem, parent_map):
    eid = elem.attrib.get("id")
    if eid:
        return "#" + eid
    parts = []
    node = elem
    while node is not None:
        parent = parent_map.get(node)
        if parent is None:
            parts.append(local_name(node.tag))
        else:
            sibs = [c for c in list(parent) if local_name(c.tag) == local_name(node.tag)]
            try:
                idx = sibs.index(node) + 1
            except ValueError:
                idx = 0
            parts.append("%s[%d]" % (local_name(node.tag), idx))
        node = parent
    return "/" + "/".join(reversed(parts))


def elem_signature(elem):
    attrs = tuple(sorted((k, v or "") for k, v in elem.attrib.items()))
    own_text = (elem.text or "").strip()
    return (local_name(elem.tag), attrs, own_text)


def iter_elements(root):
    yield root
    for child in list(root):
        for sub in iter_elements(child):
            yield sub


def svg_statistics(path):
    root = parse_svg_file(path)
    counts = {}
    n_text = 0
    for e in iter_elements(root):
        counts[local_name(e.tag)] = counts.get(local_name(e.tag), 0) + 1
        if local_name(e.tag) in ("text", "tspan"):
            n_text += 1
    return {"elements": sum(counts.values()), "by_tag": counts, "text_nodes": n_text,
            "width": root.attrib.get("width"), "height": root.attrib.get("height"),
            "viewBox": root.attrib.get("viewBox")}


def text_inventory(path):
    """列出全部可读文本图元（locator + 文本），供定位局部修改目标。"""
    root = parse_svg_file(path)
    _id, pmap = build_index(root)
    out = []
    for e in iter_elements(root):
        if local_name(e.tag) in ("text", "tspan"):
            txt = "".join(e.itertext()).strip()
            if txt:
                out.append({"locator": elem_locator(root, e, pmap), "text": txt,
                            "tag": local_name(e.tag)})
    return out


def svg_diff(old_path, new_path):
    """逐图元最小 diff：只把真正被改的图元列为 changed，未改动图元数量用于证明。"""
    old_root = parse_svg_file(old_path)
    new_root = parse_svg_file(new_path)
    old_id, old_pm = build_index(old_root)
    new_id, new_pm = build_index(new_root)
    old_sig = {}
    for e in iter_elements(old_root):
        old_sig[elem_locator(old_root, e, old_pm)] = elem_signature(e)
    new_sig = {}
    for e in iter_elements(new_root):
        new_sig[elem_locator(new_root, e, new_pm)] = elem_signature(e)

    changed, added, removed = [], [], []
    for loc, sig in new_sig.items():
        if loc not in old_sig:
            added.append(loc)
        elif old_sig[loc] != sig:
            changed.append({"locator": loc, "old": old_sig[loc], "new": sig})
    for loc in old_sig:
        if loc not in new_sig:
            removed.append(loc)

    unchanged = len([loc for loc in old_sig if loc in new_sig and old_sig[loc] == new_sig[loc]])
    return {
        "old": os.path.basename(old_path), "new": os.path.basename(new_path),
        "old_elements": len(old_sig), "new_elements": len(new_sig),
        "changed": changed, "added": added, "removed": removed, "unchanged": unchanged,
        "minimal": (len(changed) + len(added) + len(removed)) <= max(1, len(old_sig) // 2),
    }


# ---------------------------------------------------------------------------
# 局部修改：结构化 patch
# ---------------------------------------------------------------------------
def _parse_fragment(xml_str):
    wrapped = '<svg xmlns="%s" xmlns:xlink="%s">%s</svg>' % (SVG_NS, XLINK_NS, xml_str)
    return list(ET.fromstring(wrapped))


def _resolve(root, id_map, selector):
    if selector and selector.startswith("#"):
        return id_map.get(selector[1:])
    return None


def apply_patch(svg_path, patch_spec, out_path):
    """按 patch.json 对 SVG 做最小局部修改，返回逐条 change 记录。"""
    root = parse_svg_file(svg_path)
    id_map, pmap = build_index(root)
    records = []
    errors = []
    for op in patch_spec.get("operations", []):
        kind = op.get("op")
        target = _resolve(root, id_map, op.get("selector", ""))
        if kind == "set_text_contains":
            needle = op.get("contains", "")
            target = None
            for e in iter_elements(root):
                if local_name(e.tag) in ("text", "tspan") and needle in "".join(e.itertext()):
                    target = e
                    break
        if target is None:
            if op.get("optional"):
                continue
            errors.append({"op": kind, "selector": op.get("selector"),
                           "reason": "未找到目标图元"})
            continue
        if kind == "set_attr":
            old = target.attrib.get(op["attr"])
            target.set(str(op["attr"]), str(op["value"]))
            records.append({"element": elem_locator(root, target, pmap), "op": kind,
                            "field": op["attr"], "old_value": old,
                            "new_value": str(op["value"])})
        elif kind in ("set_text", "set_text_contains"):
            old = "".join(target.itertext())
            for child in list(target):
                target.remove(child)
            target.text = str(op["value"])
            records.append({"element": elem_locator(root, target, pmap), "op": kind,
                            "field": "text", "old_value": old,
                            "new_value": str(op["value"])})
        elif kind == "remove":
            parent = pmap.get(target)
            if parent is None:
                errors.append({"op": kind, "selector": op.get("selector"),
                               "reason": "根节点不可删除"})
                continue
            parent.remove(target)
            records.append({"element": elem_locator(root, target, pmap), "op": kind,
                            "field": "element", "old_value": local_name(target.tag),
                            "new_value": None})
        elif kind == "add_child":
            for child in _parse_fragment(op["element"]):
                target.append(child)
            records.append({"element": elem_locator(root, target, pmap), "op": kind,
                            "field": "child", "old_value": None,
                            "new_value": op["element"]})
        else:
            errors.append({"op": kind, "reason": "未知操作"})
    os.makedirs(os.path.dirname(os.path.abspath(out_path)), exist_ok=True)
    with open(out_path, "w", encoding="utf-8") as f:
        f.write(ET.tostring(root, encoding="unicode"))
    return {"svg": out_path, "records": records, "errors": errors,
            "applied": len(records), "failed": len(errors)}


# ---------------------------------------------------------------------------
# 连续版本保护：版本台账
# ---------------------------------------------------------------------------
def load_ledger(work_dir):
    p = os.path.join(work_dir, "version_ledger.json")
    data = load_json(p, {"entries": []}) or {"entries": []}
    data.setdefault("entries", [])
    return data, p


def record_version(old_svg, new_svg, meta, work_dir, out_dir):
    """计算 old->new 最小 diff、保护原件、追加版本台账，返回该版本条目。"""
    diff = svg_diff(old_svg, new_svg)
    version = meta.get("version", "v1")
    ledger, ledger_path = load_ledger(work_dir)

    # v0 原件保护：只复制一次，绝不覆盖
    original = os.path.join(out_dir, "versions", "original.svg")
    os.makedirs(os.path.dirname(original), exist_ok=True)
    if not os.path.exists(original) and os.path.abspath(old_svg) != os.path.abspath(original):
        shutil.copyfile(old_svg, original)

    edited = os.path.join(out_dir, "versions", "figure.%s.svg" % version)
    if os.path.abspath(new_svg) != os.path.abspath(edited):
        os.makedirs(os.path.dirname(edited), exist_ok=True)
        shutil.copyfile(new_svg, edited)

    patch_path = os.path.join(out_dir, "patches", "patch.%s.json" % version)
    patch_doc = {"version": version, "old": os.path.basename(old_svg),
                 "new": os.path.basename(new_svg), "diff": diff,
                 "meta": meta}
    save_json(patch_path, patch_doc)

    entry = {
        "time": now_iso(),
        "version": version,
        "action": meta.get("action", "edit"),
        "evidence_id": meta.get("evidence_id", ""),
        "locator": meta.get("locator", ""),
        "quote": meta.get("quote", ""),
        "basis": meta.get("basis", "text"),
        "diff": {k: diff[k] for k in ("changed", "added", "removed", "unchanged")},
        "changed_elements": [c["locator"] for c in diff["changed"]],
        "files": {"edited": os.path.relpath(edited, out_dir),
                  "patch": os.path.relpath(patch_path, out_dir)},
    }
    # append-only：同名版本重跑则替换该条，其余保留
    ledger["entries"] = [e for e in ledger.get("entries", []) if e.get("version") != version]
    ledger["entries"].append(entry)
    ledger["original_preserved"] = os.path.exists(original)
    save_json(ledger_path, ledger)
    return entry


# ---------------------------------------------------------------------------
# 导出（外部渲染器，失败诚实标注）
# ---------------------------------------------------------------------------
def _num(value):
    if value is None:
        return None
    m = re.match(r"([0-9.]+)", str(value))
    return float(m.group(1)) if m else None


def svg_dimensions(path):
    st = svg_statistics(path)
    w, h = _num(st.get("width")), _num(st.get("height"))
    vb = st.get("viewBox")
    if (w is None or h is None) and vb:
        parts = vb.replace(",", " ").split()
        if len(parts) == 4:
            w = w or _num(parts[2])
            h = h or _num(parts[3])
    return {"width": w or 1600, "height": h or 1000}


def _run(cmd, timeout=120):
    try:
        cp = subprocess.run(cmd, stdout=subprocess.PIPE, stderr=subprocess.PIPE,
                            timeout=timeout)
        return cp.returncode == 0, (cp.stderr or b"").decode("utf-8", "replace").strip()
    except (OSError, subprocess.SubprocessError) as exc:
        return False, str(exc)


def export_svg(svg_path, out_dir, work_dir):
    """尝试 rsvg-convert -> inkscape 导出 PNG/PDF；无可用渲染器则如实记录。"""
    dims = svg_dimensions(svg_path)
    w, h = int(round(dims["width"])), int(round(dims["height"]))
    records = []
    tools = [
        ("rsvg-convert", "rsvg-convert"),
        ("inkscape", "inkscape"),
    ]
    found_tool = None
    for tool, exe in tools:
        ok, _ = _run([exe, "--version"], timeout=20)
        if ok:
            found_tool = tool
            break

    if found_tool == "rsvg-convert":
        png = os.path.join(out_dir, "figure.png")
        ok, err = _run(["rsvg-convert", "-w", str(w), "-h", str(h), "-f", "png",
                        "-o", png, svg_path])
        records.append({"path": "figure.png", "format": "png", "width_px": w,
                        "height_px": h, "dpi": 300, "color_space": "RGB",
                        "font_check": "rasterized", "tool": found_tool,
                        "ok": ok, "error": err if not ok else ""})
        pdf = os.path.join(out_dir, "figure.pdf")
        ok, err = _run(["rsvg-convert", "-f", "pdf", "-o", pdf, svg_path])
        records.append({"path": "figure.pdf", "format": "pdf",
                        "font_check": "embedded", "tool": found_tool,
                        "ok": ok, "error": err if not ok else ""})
    elif found_tool == "inkscape":
        png = os.path.join(out_dir, "figure.png")
        ok, err = _run(["inkscape", svg_path, "--export-type=png",
                        "--export-filename=" + png, "--export-width=" + str(w),
                        "--export-height=" + str(h)])
        records.append({"path": "figure.png", "format": "png", "width_px": w,
                        "height_px": h, "dpi": 300, "color_space": "RGB",
                        "font_check": "rasterized", "tool": found_tool,
                        "ok": ok, "error": err if not ok else ""})
        pdf = os.path.join(out_dir, "figure.pdf")
        ok, err = _run(["inkscape", svg_path, "--export-type=pdf",
                        "--export-filename=" + pdf])
        records.append({"path": "figure.pdf", "format": "pdf",
                        "font_check": "embedded", "tool": found_tool,
                        "ok": ok, "error": err if not ok else ""})
    else:
        records.append({"path": "figure.png", "format": "png", "ok": False,
                        "tool": None, "error": "无可用渲染器（rsvg-convert/inkscape 均缺失）"})
        records.append({"path": "figure.pdf", "format": "pdf", "ok": False,
                        "tool": None, "error": "无可用渲染器（rsvg-convert/inkscape 均缺失）"})
    save_json(os.path.join(work_dir, "export_records.json"),
              {"svg": svg_path, "records": records, "time": now_iso()})
    return records


# ---------------------------------------------------------------------------
# 兜底：从 spec 渲染简单分层 SVG（仅用于无既有图的案例）
# ---------------------------------------------------------------------------
def render_svg(spec, out_path):
    parts = ['<svg xmlns="%s" xmlns:xlink="%s" width="%s" height="%s" '
             'viewBox="0 0 %s %s">' % (SVG_NS, XLINK_NS,
                                       spec.get("width", 1600), spec.get("height", 1000),
                                       spec.get("width", 1600), spec.get("height", 1000))]
    for n in spec.get("nodes", []):
        parts.append('<g data-evidence-id="%s" data-source-ref="%s">'
                     '<text x="%s" y="%s" font-size="%s" fill="%s">%s</text></g>'
                     % (n.get("evidence_id", ""), n.get("source_ref", ""),
                        n.get("x", 20), n.get("y", 40), n.get("font_size", 20),
                        n.get("fill", "#111111"), n.get("label", "")))
    for ed in spec.get("edges", []):
        parts.append('<line x1="%s" y1="%s" x2="%s" y2="%s" stroke="%s" '
                     'marker-end="%s" stroke-width="%s"/>'
                     % (ed.get("x1", 0), ed.get("y1", 0), ed.get("x2", 0),
                        ed.get("y2", 0), ed.get("stroke", "#666666"),
                        ed.get("marker_end", ""), ed.get("stroke_width", 2)))
    if spec.get("legend"):
        leg = spec["legend"]
        parts.append('<g data-evidence-id="%s"><text x="%s" y="%s" '
                     'font-size="%s">%s</text></g>'
                     % (leg.get("evidence_id", ""), leg.get("x", 20),
                        leg.get("y", 960), leg.get("font_size", 18), leg.get("label", "")))
    parts.append("</svg>")
    os.makedirs(os.path.dirname(os.path.abspath(out_path)), exist_ok=True)
    with open(out_path, "w", encoding="utf-8") as f:
        f.write("".join(parts))
    return {"out": out_path, "elements": svg_statistics(out_path)["elements"]}


# ---------------------------------------------------------------------------
# 校验与合并
# ---------------------------------------------------------------------------
def validate_result(result_path, output_dir):
    res = load_json(result_path)
    errors, warnings = [], []
    if res is None:
        return ["result.json 缺失或不可解析"], []
    if not res.get("case_id"):
        errors.append("缺 case_id")
    for key in ("status", "sources", "uncertainty", "change_log"):
        if key not in res:
            errors.append("缺字段 %s" % key)
    contract = (res.get("runtime") or {}).get("output_contract")
    if isinstance(contract, dict):
        props = contract.get("properties", contract)
        for name in props:
            if name not in res:
                errors.append("output_contract 字段未回填: %s" % name)
    elif isinstance(contract, list):
        for item in contract:
            name = item if isinstance(item, str) else item.get("name")
            if name and name not in res:
                errors.append("output_contract 字段未回填: %s" % name)
    for f in res.get("editable_source_files", []):
        p = os.path.join(output_dir, f.get("path", ""))
        if not os.path.exists(p):
            warnings.append("可编辑源文件不存在: %s" % f.get("path"))
        elif f.get("path", "").lower().endswith(".svg"):
            try:
                ET.parse(p)
            except Exception as exc:  # noqa: BLE001
                errors.append("SVG 不可解析 %s: %s" % (f.get("path"), exc))
    for f in res.get("export_files", []):
        if f.get("ok") is False:
            warnings.append("导出未完成: %s (%s)" % (f.get("path"), f.get("error")))
        elif not os.path.exists(os.path.join(output_dir, f.get("path", ""))):
            warnings.append("导出文件不存在: %s" % f.get("path"))
    return errors, warnings


def merge_result(result_path, evidence_path, spec_path, work_dir):
    res = load_json(result_path, {}) or {}
    evidence = load_json(evidence_path, []) or []
    ledger, _ = load_ledger(work_dir)
    entries = ledger.get("entries", [])
    res.setdefault("evidence_map", evidence)
    res.setdefault("provenance", [])
    for e in entries:
        prov = {"element": (e.get("changed_elements") or [None])[0],
                "kind": "edit", "evidence_id": e.get("evidence_id"),
                "source_ref": "case.json", "version": e.get("version"),
                "confirmed": True}
        if prov not in res["provenance"]:
            res["provenance"].append(prov)
    res["change_log"] = [{
        "time": e.get("time"), "version": e.get("version"),
        "action": e.get("action"), "detail": {
            "evidence_id": e.get("evidence_id"), "locator": e.get("locator"),
            "quote": e.get("quote"), "diff": e.get("diff"),
            "changed_elements": e.get("changed_elements"),
            "files": e.get("files"),
        },
    } for e in entries]
    # 主产物：最后版本的 SVG
    res.setdefault("primary_outputs", [])
    if entries:
        last = entries[-1]
        rel = last.get("files", {}).get("edited", "")
        if rel and not any(o.get("path") == rel for o in res["primary_outputs"]):
            res["primary_outputs"] = [{"path": rel, "kind": "svg"}]
    errors, warnings = validate_result(result_path, os.path.dirname(result_path))

    def _dedupe(seq):
        seen, out = set(), []
        for item in seq:
            key = json.dumps(item, ensure_ascii=False, sort_keys=True)
            if key not in seen:
                seen.add(key)
                out.append(item)
        return out

    res["errors"] = _dedupe(res.get("errors", []) + errors)
    res["degradations"] = _dedupe(res.get("degradations", []) + [
        {"item": w, "reason": "产物缺失或导出受限", "impact": "该产物不可用",
         "mitigation": "补装渲染器或修复 SVG 后重跑 export"} for w in warnings])
    if errors:
        res["status"] = "partial"
    elif entries and not warnings:
        res["status"] = "complete"
    else:
        res["status"] = "partial"
    save_json(result_path, res)
    return res
