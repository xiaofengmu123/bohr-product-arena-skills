# -*- coding: utf-8 -*-
"""core_impl.py — 科研图稿局部修改与连续版本保护的确定性实现。

只依赖 Python 标准库。外部渲染器（rsvg-convert / inkscape / magick 等）经
subprocess 探测调用；探测不到时诚实降级，绝不伪造导出件。

主要能力：
  discover  扫描输入目录、读 case.json/task.md，识别 output_contract
  model     把既有 SVG/脚本/位图解析为 figure_model.json（中间表示）
  plan      生成/编辑 plan.json（结构化编辑计划）
  apply     按 plan 做 surgical patch 或确定性重渲染，并做版本快照与回滚支持
  render    把 figure_model.json 重渲染为 SVG
  export    把 SVG 导出 PNG/PDF，测量参数
  validate  校验 result.json 契约与产物可打开性
  merge     把 model/plan/evidence/版本信息合并进 result.json
"""
import base64
import datetime
import hashlib
import io
import json
import os
import re
import shutil
import struct
import subprocess
import sys
import xml.etree.ElementTree as ET

# ---------------------------------------------------------------- 通用工具

MAX_TEXT = 2 * 1024 * 1024  # 单文件文本读取上限 2MB
SVG_NS = "http://www.w3.org/2000/svg"
XLINK_NS = "http://www.w3.org/1999/xlink"

TEXT_EXTS = {".svg", ".xml", ".py", ".m", ".r", ".jl", ".txt", ".md", ".csv",
             ".json", ".yml", ".yaml", ".gnu", ".gnuplot", ".pl", ".gp"}
VECTOR_EXTS = {".svg", ".xml"}


def now_iso():
    return datetime.datetime.now(datetime.timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")


def sha256_bytes(b):
    return hashlib.sha256(b).hexdigest()


def sha256_file(path):
    h = hashlib.sha256()
    with open(path, "rb") as f:
        for chunk in iter(lambda: f.read(65536), b""):
            h.update(chunk)
    return h.hexdigest()


def read_text(path, max_bytes=MAX_TEXT):
    """按 utf-8-sig 容错读取文本；坏编码/超限返回空串并给出警告。"""
    if not os.path.exists(path):
        return ""
    size = os.path.getsize(path)
    if size > max_bytes:
        return ""
    try:
        with open(path, "r", encoding="utf-8-sig", errors="replace") as f:
            return f.read()
    except OSError:
        return ""


def load_json(path):
    """坏 JSON/坏编码不崩溃，返回 None。"""
    if not os.path.exists(path):
        return None
    try:
        with open(path, "r", encoding="utf-8-sig") as f:
            return json.load(f)
    except (ValueError, OSError, TypeError):
        return None


def save_json(path, obj):
    os.makedirs(os.path.dirname(os.path.abspath(path)) or ".", exist_ok=True)
    with open(path, "w", encoding="utf-8") as f:
        json.dump(obj, f, ensure_ascii=False, indent=2)
    return path


# ---------------------------------------------------------------- 输入发现

def discover_inputs(inp):
    case_path = os.path.join(inp, "case.json")
    task_path = os.path.join(inp, "task.md")
    materials, warnings = [], []
    if not os.path.isdir(inp):
        warnings.append("输入目录不存在或不可读: %s" % inp)
        return case_path, task_path, materials, warnings
    try:
        names = sorted(os.listdir(inp))
    except OSError as e:
        warnings.append("无法列举输入目录: %s" % e)
        return case_path, task_path, materials, warnings
    for name in names:
        p = os.path.join(inp, name)
        if not os.path.isfile(p):
            continue
        low = name.lower()
        if low == "case.json":
            case_path = p
        elif low == "task.md":
            task_path = p
        else:
            materials.append(p)
    return case_path, task_path, materials, warnings


_CONTRACT_KEYS = ("output_contract", "outputContract", "output_contracts",
                  "output_schema", "outputSchema", "result_schema", "resultSchema",
                  "expected_outputs", "expectedOutputs")
_INSTRUCTION_KEYS = ("instruction", "task", "request", "prompt", "edit",
                     "modification", "edit_instruction", "editInstruction",
                     "description", "goal", "requirement")


def scan_cases(case_path, task_path):
    summary = {"case_id": "unknown", "case_keys": [], "task": "",
               "output_contract_keys": [], "instruction": ""}
    data = load_json(case_path)
    if isinstance(data, dict):
        for k in ("case_id", "caseId", "id", "challenge_id", "challengeId"):
            v = data.get(k)
            if v:
                summary["case_id"] = str(v)
                break
        summary["case_keys"] = sorted(str(k) for k in data.keys())
        for k in _INSTRUCTION_KEYS:
            v = data.get(k)
            if isinstance(v, str) and v.strip():
                summary["instruction"] = v.strip()
                break
        contract = None
        for k in _CONTRACT_KEYS:
            v = data.get(k)
            if isinstance(v, dict):
                contract = v
                break
            if isinstance(v, list) and v and isinstance(v[0], dict):
                contract = v[0]
                break
        if isinstance(contract, dict):
            summary["output_contract_keys"] = sorted(str(k) for k in contract.keys())
    task_text = read_text(task_path)
    summary["task"] = task_text[:4000]
    if summary["instruction"] == "":
        m = re.search(r"(?:修改|编辑|任务|要求)[：:]\s*(.{0,200})", task_text)
        if m:
            summary["instruction"] = m.group(1).strip()
    if summary["case_id"] == "unknown":
        m = re.search(r"(?:case[_ -]?id|challenge[_ -]?id)\s*[:：=]\s*([A-Za-z0-9_.\-]+)",
                      task_text, re.I)
        if m:
            summary["case_id"] = m.group(1)
    return summary


def make_skeleton(summary, started_at):
    return {
        "case_id": summary.get("case_id", "unknown"),
        "status": "partial",
        "primary_outputs": [],
        "editable_source_files": [],
        "export_files": [],
        "figure_model": {"path": "", "sha256": "", "element_count": 0},
        "edit_plan": {"path": "", "sha256": "", "operation_count": 0},
        "versions": {"manifest": "", "current": "", "count": 0, "rollback_to": ""},
        "provenance": [],
        "evidence_map": [],
        "sources": [],
        "uncertainty": [],
        "pending_human": [],
        "errors": [],
        "degradations": [],
        "change_log": [{"time": started_at, "action": "scaffold",
                        "detail": "写入 partial 结果骨架"}],
        "runtime": {"started_at": started_at, "case_keys": summary.get("case_keys", [])},
    }


def merge_contract(res, case_path):
    """把 case.json 的 output_contract 字段原样并入 result.json（缺值 null/[]）。"""
    data = load_json(case_path)
    contract = None
    if isinstance(data, dict):
        for k in _CONTRACT_KEYS:
            v = data.get(k)
            if isinstance(v, dict):
                contract = v
                break
            if isinstance(v, list) and v and isinstance(v[0], dict):
                contract = v[0]
                break
    if not isinstance(contract, dict):
        return res
    missing = []
    for k in sorted(contract.keys()):
        if k not in res:
            res[k] = _contract_default(contract[k])
            missing.append(k)
    if missing:
        res.setdefault("uncertainty", []).append({
            "item": "output_contract 未知字段",
            "reason": "case.json 声明了 result.json 需包含但本包无内置语义的字段: %s" % ", ".join(missing),
            "impact": "字段已回填 null/[]，需人工或 Agent 补齐",
            "mitigation": "按 case.json output_contract 原样回填具体值",
        })
    res.setdefault("_output_contract_keys", sorted(contract.keys()))
    return res


def _contract_default(spec):
    if isinstance(spec, dict):
        t = str(spec.get("type", spec.get("kind", ""))).lower()
        if "array" in t or "list" in t:
            return []
        if "object" in t or "dict" in t:
            return {}
        return None
    if isinstance(spec, list):
        return []
    if isinstance(spec, (int, float)):
        return None
    if isinstance(spec, bool):
        return None
    if isinstance(spec, str) and "array" in spec.lower():
        return []
    return None


# ---------------------------------------------------------------- SVG 模型

def _split_expanded(name):
    if name.startswith("{"):
        uri, _, local = name[1:].partition("}")
        return uri, local
    return "", name


def _prefix_of(uri, rev_ns):
    if not uri:
        return ""
    prefix = rev_ns.get(uri)
    if prefix is None:
        return ""
    return prefix


def _prefixed_name(uri, local, rev_ns):
    prefix = _prefix_of(uri, rev_ns)
    if prefix:
        return prefix + ":" + local
    return local


def _esc(v):
    return (str(v).replace("&", "&amp;").replace("<", "&lt;")
            .replace(">", "&gt;").replace('"', "&quot;"))


def _capture_nsmap(text):
    nsmap = {"": SVG_NS}
    try:
        for _ev, val in ET.iterparse(io.BytesIO(text.encode("utf-8")),
                                     events=("start-ns",)):
            nsmap[val[0] or ""] = val[1]
    except ET.ParseError:
        pass
    return nsmap


def _guess_role(tag, attrs, text):
    tag = tag.lower()
    if tag in ("text", "tspan", "flowpara", "flowspan"):
        return "label"
    if tag in ("line", "path", "polyline", "polygon"):
        a = {str(k).lower(): str(v) for k, v in attrs}
        if "marker-end" in a or "marker-start" in a or "arrow" in str(a.get("class", "")):
            return "relation"
        if "fill" in a and a.get("fill", "none") not in ("none", "None"):
            return "entity"
        return "relation"
    if tag in ("rect", "circle", "ellipse", "image", "use"):
        return "entity"
    if tag in ("g", "svg", "defs", "clippath", "mask", "marker", "symbol", "style"):
        return "group"
    return "decoration"


def _key_attrs(attrs):
    keys = ("id", "x", "y", "cx", "cy", "r", "rx", "ry", "width", "height",
            "fill", "stroke", "stroke-width", "font-size", "transform", "d",
            "points", "marker-end", "marker-start", "x1", "y1", "x2", "y2",
            "viewBox", "class", "style", "opacity", "clip-path", "href")
    out = {}
    for k, v in attrs:
        _, local = _split_expanded(k)
        if local in keys or k in keys:
            out[local] = v
    return out


def build_svg_model(source_path, text):
    nsmap = _capture_nsmap(text)
    try:
        root = ET.fromstring(text.encode("utf-8"))
    except ET.ParseError as e:
        return {"schema": "figure-model/1", "kind": "svg", "source": source_path,
                "parse_error": str(e), "nsmap": nsmap,
                "root": None, "index": [], "text_map": {}, "relations": []}
    counter = {"n": 0}

    def convert(el):
        uri, local = _split_expanded(el.tag)
        counter["n"] += 1
        attrs = [[k, v] for k, v in el.attrib.items()]
        node = {
            "model_id": "e%03d" % counter["n"],
            "ns": uri,
            "tag": local,
            "source_id": el.get("id"),
            "attrs": attrs,
            "text": el.text,
            "tail": el.tail,
            "children": [],
        }
        node["role"] = _guess_role(local, attrs, el.text)
        node["key_attrs"] = _key_attrs(attrs)
        for ch in el:
            node["children"].append(convert(ch))
        return node

    dom = convert(root)
    index, text_map, relations = [], {}, []
    seen_text = {}

    def walk(node, parent_id):
        mid = node["model_id"]
        item = {"model_id": mid, "tag": node["tag"], "role": node["role"],
                "parent": parent_id, "source_id": node["source_id"]}
        item.update(node.get("key_attrs", {}))
        index.append(item)
        txt = node.get("text")
        if txt and txt.strip():
            seen_text[mid] = txt.strip()
            text_map[mid] = txt.strip()
        marker = node.get("key_attrs", {}).get("marker-end")
        if marker:
            relations.append({"model_id": mid, "kind": "relation",
                              "marker_end": marker, "source_id": node["source_id"]})
        for ch in node.get("children", []):
            walk(ch, mid)

    walk(dom, None)
    canvas = {}
    ra = [[k, v] for k, v in dom["attrs"]]
    for k, v in ra:
        _, local = _split_expanded(k)
        if local in ("width", "height", "viewBox"):
            canvas[local] = v
    return {
        "schema": "figure-model/1",
        "kind": "svg",
        "source": {"path": source_path, "sha256": sha256_bytes(text.encode("utf-8")),
                   "bytes": len(text.encode("utf-8"))},
        "canvas": canvas,
        "nsmap": nsmap,
        "root": dom,
        "index": index,
        "text_map": text_map,
        "relations": relations,
    }


def _png_dims(path):
    try:
        with open(path, "rb") as f:
            data = f.read(26)
        if data[:8] == b"\x89PNG\r\n\x1a\n":
            w, h = struct.unpack(">II", data[16:24])
            return w, h
    except OSError:
        pass
    return None


def _guess_lang(path):
    ext = os.path.splitext(path)[1].lower()
    return {".py": "python", ".m": "matlab", ".r": "r", ".jl": "julia",
            ".gnu": "gnuplot", ".gnuplot": "gnuplot", ".pl": "gnuplot",
            ".gp": "gnuplot"}.get(ext, "unknown")


def build_model(source_path):
    ext = os.path.splitext(source_path)[1].lower()
    if ext in VECTOR_EXTS:
        text = read_text(source_path)
        if not text:
            return {"schema": "figure-model/1", "kind": "svg",
                    "source": {"path": source_path}, "error": "无法读取 SVG 文本"}
        return build_svg_model(source_path, text)
    if ext in (".py", ".m", ".r", ".jl", ".gnu", ".gnuplot", ".pl", ".gp"):
        return {
            "schema": "figure-model/1", "kind": "script",
            "language": _guess_lang(source_path),
            "source": {"path": source_path, "sha256": sha256_file(source_path),
                       "bytes": os.path.getsize(source_path)},
            "note": "脚本类材料：局部修改按 surgical patch 作用于脚本文本；"
                    "渲染产物由 Agent 运行脚本后生成，脚本与产物均入版本库。",
            "index": [], "text_map": {}, "relations": [],
        }
    dims = _png_dims(source_path)
    return {
        "schema": "figure-model/1", "kind": "raster",
        "source": {"path": source_path, "sha256": sha256_file(source_path),
                   "bytes": os.path.getsize(source_path)},
        "canvas": {"width_px": dims[0] if dims else None,
                   "height_px": dims[1] if dims else None},
        "note": "位图无矢量文本层；不硬抠文字，只标注重建区域并交人工确认。",
        "index": [], "text_map": {}, "relations": [],
    }


# ---------------------------------------------------------------- 编辑计划

def empty_plan(case_id, model, intent=""):
    must = []
    if model.get("kind") == "svg":
        must = ["未请求的文字/数值/方向/层级/配色/坐标", "原图版式与画布尺寸"]
    return {
        "schema": "edit-plan/1",
        "case_id": case_id,
        "intent": intent,
        "scope": "local",
        "must_preserve": must,
        "allowed_to_change": [],
        "operations": [],
        "version": {"from": "v1", "to": "v2"},
    }


def apply_op_surgical(source_text, op, model):
    """对 SVG/脚本源文本做受限替换，返回 (new_text, report)。"""
    field = str(op.get("field") or "")
    before = op.get("before")
    after = op.get("after")
    target = op.get("target")
    if before is None or after is None:
        return None, {"ok": False, "error": "缺少 before/after", "op": op.get("id")}
    if not isinstance(before, str):
        before = str(before)
    if not isinstance(after, str):
        after = str(after)

    # 文本类：text / value / label
    if field in ("text", "value", "label", ""):
        count = source_text.count(before)
        if count == 0:
            return None, {"ok": False, "error": "before 未在源中找到", "count": 0,
                          "op": op.get("id")}
        if count == 1:
            return source_text.replace(before, after), {
                "ok": True, "mode": "unique-text-replace", "occurrences": 1,
                "op": op.get("id")}
        # 多出现：用 target 限定到元素内部
        span = _element_span(source_text, target) if target else None
        if span:
            seg = source_text[span[0]:span[1]]
            if before not in seg:
                return None, {"ok": False, "error": "目标元素内未找到 before",
                              "op": op.get("id")}
            new_seg = seg.replace(before, after, 1)
            return source_text[:span[0]] + new_seg + source_text[span[1]:], {
                "ok": True, "mode": "element-scoped-replace", "occurrences": 1,
                "target": target, "op": op.get("id")}
        return None, {"ok": False, "error": "before 出现 %d 次且无有效 target，"
                      "需在 plan.json 中补充唯一 target" % count, "count": count,
                      "op": op.get("id")}

    # 属性：attr.<name> 或直接 <name>
    attr_name = field[5:] if field.startswith("attr.") else field
    if attr_name and not field.startswith("style."):
        span = _element_span(source_text, target) if target else None
        region = source_text[span[0]:span[1]] if span else source_text
        pat = re.compile(r'(\b' + re.escape(attr_name) + r'\s*=\s*["\'])' +
                         re.escape(before) + r'(["\'])')
        m = pat.search(region)
        if not m:
            return None, {"ok": False, "error": "属性 %s=%r 未找到" % (attr_name, before),
                          "op": op.get("id")}
        new_region = region[:m.start()] + m.group(1) + after + m.group(2) + region[m.end():]
        if span:
            return source_text[:span[0]] + new_region + source_text[span[1]:], {
                "ok": True, "mode": "attribute-replace", "attr": attr_name,
                "target": target, "op": op.get("id")}
        return new_region, {"ok": True, "mode": "attribute-replace", "attr": attr_name,
                            "op": op.get("id")}

    # 样式：style.<prop> 作用于 style="prop:value" 内
    if field.startswith("style."):
        prop = field[6:]
        span = _element_span(source_text, target) if target else None
        region = source_text[span[0]:span[1]] if span else source_text
        pat = re.compile(r'(\b' + re.escape(prop) + r'\s*:\s*)' + re.escape(before) +
                         r'(?=\s*[;"])')
        m = pat.search(region)
        if not m:
            return None, {"ok": False, "error": "样式 %s:%s 未找到" % (prop, before),
                          "op": op.get("id")}
        new_region = region[:m.start()] + m.group(1) + after + region[m.end():]
        if span:
            return source_text[:span[0]] + new_region + source_text[span[1]:], {
                "ok": True, "mode": "style-replace", "prop": prop, "target": target,
                "op": op.get("id")}
        return new_region, {"ok": True, "mode": "style-replace", "prop": prop,
                            "op": op.get("id")}
    return None, {"ok": False, "error": "不支持的操作 field: %s" % field,
                  "op": op.get("id")}


def _element_span(source, target):
    """按 id=target 找到元素在源中的字节区间 [start, end)。"""
    if not target:
        return None
    m = re.search(r'<([A-Za-z_][\w:.-]*)\b[^>]*\bid\s*=\s*["\']' +
                  re.escape(str(target)) + r'["\'][^>]*>', source)
    if not m:
        return None
    tag = m.group(1)
    close = re.search(r'</' + re.escape(tag) + r'\s*>', source[m.end():])
    if not close:
        return None
    return m.start(), m.end() + close.end()


# ---------------------------------------------------------------- 确定性重渲染

def render_svg(model, out_path):
    """把 figure_model.json 的 DOM 树确定性重渲染为 SVG（格式化可能变化）。"""
    root = model.get("root")
    if not root:
        raise ValueError("model.root 为空，无法渲染")
    nsmap = model.get("nsmap") or {"": SVG_NS}
    rev_ns = {uri: p for p, uri in nsmap.items()}
    parts = []
    decls = " ".join('xmlns:%s="%s"' % (p, u) if p else 'xmlns="%s"' % u
                     for p, u in sorted(nsmap.items(), key=lambda x: x[0]))
    root_attrs = ""
    for k, v in root.get("attrs", []):
        uri, local = _split_expanded(k)
        root_attrs += ' %s="%s"' % (_prefixed_name(uri, local, rev_ns), _esc(v))
    tag_name = _prefixed_name(root["ns"], root["tag"], rev_ns)
    if decls:
        parts.append('<%s%s %s>' % (tag_name, root_attrs, decls))
    else:
        parts.append('<%s%s>' % (tag_name, root_attrs))

    def emit(node):
        attrs = ""
        for k, v in node.get("attrs", []):
            uri, local = _split_expanded(k)
            attrs += ' %s="%s"' % (_prefixed_name(uri, local, rev_ns), _esc(v))
        tag_name = _prefixed_name(node["ns"], node["tag"], rev_ns)
        text = node.get("text")
        children = node.get("children", [])
        if text is None and not children:
            return "<%s%s/>" % (tag_name, attrs)
        out = "<%s%s>" % (tag_name, attrs)
        if text:
            out += text
        for ch in children:
            out += emit(ch)
            if ch.get("tail"):
                out += ch["tail"]
        out += "</%s>" % tag_name
        return out

    body = ""
    if root.get("text"):
        body += root["text"]
    for ch in root.get("children", []):
        body += emit(ch)
        if ch.get("tail"):
            body += ch["tail"]
    parts.append(body)
    parts.append("</%s>" % tag_name)
    svg = "".join(parts)
    os.makedirs(os.path.dirname(os.path.abspath(out_path)) or ".", exist_ok=True)
    with open(out_path, "w", encoding="utf-8") as f:
        f.write(svg)
    return svg


# ---------------------------------------------------------------- 版本保护

def _version_dir_manifest(versions_dir):
    os.makedirs(versions_dir, exist_ok=True)
    p = os.path.join(versions_dir, "manifest.json")
    m = load_json(p)
    if not isinstance(m, dict):
        m = {"schema": "version-manifest/1", "items": [], "current": ""}
    return p, m


def snapshot_version(versions_dir, version, src_path, role, message, parent=""):
    """把 src_path 快照为 versions/<version>_<role>.<ext>，返回条目。"""
    ext = os.path.splitext(src_path)[1] or ".svg"
    name = "%s_%s%s" % (version, role, ext)
    dst = os.path.join(versions_dir, name)
    shutil.copy2(src_path, dst)
    item = {
        "version": version, "role": role, "path": name,
        "sha256": sha256_file(dst), "bytes": os.path.getsize(dst),
        "parent": parent, "message": message, "created_at": now_iso(),
    }
    return item


def update_manifest(manifest_path, manifest, item, current):
    manifest["items"] = [i for i in manifest.get("items", [])
                         if not (i.get("version") == item["version"]
                                 and i.get("role") == item["role"])]
    manifest["items"].append(item)
    manifest["current"] = current
    save_json(manifest_path, manifest)
    return manifest


# ---------------------------------------------------------------- 导出

def probe_converters():
    found = []
    for name in ("rsvg-convert", "inkscape", "magick"):
        exe = shutil.which(name)
        if exe:
            found.append({"name": name, "exe": exe})
    # Windows 的 convert.exe 是 NTFS 工具而非 ImageMagick，只在非 Windows 平台探测
    if os.name != "nt":
        exe = shutil.which("convert")
        if exe:
            found.append({"name": "convert", "exe": exe})
    return found


def _svg_px_size(svg_path):
    text = read_text(svg_path)
    w = re.search(r'\bwidth\s*=\s*["\']?([0-9.]+)', text)
    h = re.search(r'\bheight\s*=\s*["\']?([0-9.]+)', text)
    vb = re.search(r'\bviewBox\s*=\s*["\']\s*[-0-9.\s]+?\s+([0-9.]+)\s+([0-9.]+)', text)
    try:
        if w and h:
            return float(w.group(1)), float(h.group(1))
    except ValueError:
        pass
    if vb:
        try:
            return float(vb.group(1)), float(vb.group(2))
        except ValueError:
            pass
    return None, None


def export_svg(svg_path, out_dir, work_dir):
    os.makedirs(out_dir, exist_ok=True)
    os.makedirs(work_dir, exist_ok=True)
    records = []
    converters = probe_converters()
    w, h = _svg_px_size(svg_path)
    png_path = os.path.join(out_dir, "figure.png")
    pdf_path = os.path.join(out_dir, "figure.pdf")

    def run(cmd, timeout=120):
        try:
            subprocess.run(cmd, check=True, timeout=timeout,
                           stdout=subprocess.PIPE, stderr=subprocess.PIPE)
            return True, ""
        except FileNotFoundError:
            return False, "工具不存在"
        except subprocess.TimeoutExpired:
            return False, "超时"
        except subprocess.CalledProcessError as e:
            return False, (e.stderr or b"").decode("utf-8", "replace")[:200]

    png_tool = None
    if converters:
        c = converters[0]
        name = c["name"]
        if name == "rsvg-convert":
            ok, err = run([c["exe"], "-w", str(int(w or 1600)), "-o", png_path, svg_path])
        elif name == "inkscape":
            ok, err = run([c["exe"], "--export-type=png",
                           "--export-filename=" + png_path, svg_path])
        else:  # magick / convert
            ok, err = run([c["exe"], "-density", "300", svg_path, png_path])
        if ok:
            png_tool = name
        records.append({"path": "figure.png", "format": "png",
                        "width_px": int(w or 0), "height_px": int(h or 0),
                        "dpi": 300, "color_space": "RGB", "font_check": "rasterized",
                        "tool": png_tool or "none", "ok": ok, "error": err})
    else:
        records.append({"path": "figure.png", "format": "png",
                        "width_px": int(w or 0), "height_px": int(h or 0),
                        "dpi": 300, "color_space": "RGB", "font_check": "rasterized",
                        "tool": "none", "ok": False, "error": "未发现可用渲染器"})
    return records


# ---------------------------------------------------------------- 校验

def validate_svg(path):
    try:
        ET.parse(path)
        return True, ""
    except (ET.ParseError, OSError) as e:
        return False, str(e)


def validate_result(result_path, output_dir):
    issues, warnings = [], []
    res = load_json(result_path)
    if not isinstance(res, dict):
        return ["result.json 缺失或不可解析"], warnings
    for k in ("case_id", "status", "sources", "uncertainty", "change_log"):
        if k not in res:
            issues.append("缺少字段: %s" % k)
    status = res.get("status")
    if status not in ("complete", "partial", "failed", "insufficient_evidence"):
        warnings.append("status 取值为 %r，建议限定为 complete/partial/failed" % status)
    for ev in res.get("evidence_map", []):
        if not ev.get("locator") or not ev.get("quote"):
            issues.append("evidence_map 项 %r 缺 locator 或 quote" % ev.get("id", ev))
    for item in res.get("primary_outputs", []):
        p = item.get("path")
        if p and not os.path.exists(os.path.join(output_dir, p)):
            issues.append("主产物不存在: %s" % p)
    for item in res.get("editable_source_files", []):
        p = item.get("path")
        if p and not os.path.exists(os.path.join(output_dir, p)):
            issues.append("可编辑源文件不存在: %s" % p)
        if p and p.lower().endswith(".svg"):
            ok, err = validate_svg(os.path.join(output_dir, p))
            if not ok:
                issues.append("SVG 不可解析: %s (%s)" % (p, err))
    for item in res.get("export_files", []):
        p = item.get("path")
        if p and not os.path.exists(os.path.join(output_dir, p)) and item.get("ok", True):
            issues.append("导出件缺失且未标记失败: %s" % p)
    return issues, warnings


def merge_result(result_path, evidence_path, model_path, plan_path, work_dir, out_dir=None):
    res = load_json(result_path) or {}
    ev = load_json(evidence_path) or []
    model = load_json(model_path) or {}
    plan = load_json(plan_path) or {}
    if isinstance(ev, dict):
        ev = ev.get("evidence_map", ev.get("items", []))
    if isinstance(ev, list):
        res["evidence_map"] = ev
    if isinstance(model, dict):
        p = model.get("source", {}).get("path", "")
        res["figure_model"] = {
            "path": model_path, "sha256": sha256_file(model_path) if os.path.exists(model_path) else "",
            "element_count": len(model.get("index", [])),
        }
        if p and p not in [s.get("ref") for s in res.get("sources", [])]:
            res.setdefault("sources", []).append(
                {"ref": os.path.basename(p), "path": p, "locator": "",
                 "used_for": "图元模型来源"})
    if isinstance(plan, dict):
        res["edit_plan"] = {
            "path": plan_path, "sha256": sha256_file(plan_path) if os.path.exists(plan_path) else "",
            "operation_count": len(plan.get("operations", [])),
        }
    manifest = load_json(os.path.join(work_dir, "versions", "manifest.json"))
    if not isinstance(manifest, dict) and out_dir:
        manifest = load_json(os.path.join(out_dir, "versions", "manifest.json"))
    if isinstance(manifest, dict):
        res["versions"] = {
            "manifest": manifest.get("_path", "versions/manifest.json"),
            "current": manifest.get("current", ""),
            "count": len(manifest.get("items", [])),
            "rollback_to": (manifest.get("items") or [{}])[0].get("version", ""),
        }
    return res
