# -*- coding: utf-8 -*-
"""core.py — figure-style-unifier 的确定性实现。

职责：
  - 输入发现与容错解析（空目录、坏 JSON、坏编码均不崩溃）
  - output_contract 键抽取与回填
  - 材料分类与清单
  - visual_contract / asset_mapping 模板
  - figure_spec -> 可编辑 SVG 的确定性渲染
  - result.json 契约校验
  - evidence / asset_mapping / visual_contract / spec 合并收尾

只依赖 Python 标准库，不访问网络。
"""
import json
import math
import os
import re
import sys
from datetime import datetime, timezone
from xml.etree import ElementTree as ET

CONTRACT_SCHEMA = "visual-contract/v1"
ASSET_SCHEMA = "asset-mapping/v1"
MAX_MATERIAL_BYTES = 2 * 1024 * 1024
ALLOWED_STATUS = {
    "complete", "partial", "failed", "insufficient_evidence", "ok", "input_error",
}

# 若 output_contract 用了不同命名的“样式”字段，收尾时把统一字段镜像过去。
# 注意：不镜像 “assets” 这类更可能是列表的字段，避免类型被误改成 dict。
STYLE_KEY_ALIASES = ("style_config", "style", "design_tokens", "visual_style")
ASSET_KEY_ALIASES = ("asset_map", "materials_map")


# --------------------------------------------------------------------------- #
# 时间与 JSON 读写（容错）
# --------------------------------------------------------------------------- #
def now_iso():
    return datetime.now(timezone.utc).astimezone().isoformat(timespec="seconds")


def read_json(path, default=None):
    try:
        if os.path.getsize(path) > MAX_MATERIAL_BYTES:
            return default
    except OSError:
        return default
    for enc in ("utf-8-sig", "utf-8", "gb18030", "latin-1"):
        try:
            with open(path, "r", encoding=enc) as fh:
                return json.load(fh)
        except (UnicodeDecodeError, OSError):
            continue
        except (json.JSONDecodeError, ValueError):
            return default
    return default


def write_json(path, obj):
    os.makedirs(os.path.dirname(os.path.abspath(path)), exist_ok=True)
    tmp = path + ".tmp"
    with open(tmp, "w", encoding="utf-8") as fh:
        json.dump(obj, fh, ensure_ascii=False, indent=2)
    os.replace(tmp, path)


def read_text(path, max_bytes=MAX_MATERIAL_BYTES):
    try:
        if os.path.getsize(path) > max_bytes:
            return None
    except OSError:
        return None
    for enc in ("utf-8-sig", "utf-8", "gb18030", "latin-1"):
        try:
            with open(path, "r", encoding=enc) as fh:
                return fh.read()
        except (UnicodeDecodeError, OSError):
            continue
    return None


def safe_str(value):
    if value is None:
        return ""
    if isinstance(value, str):
        return value
    try:
        return json.dumps(value, ensure_ascii=False)
    except Exception:
        return str(value)


# --------------------------------------------------------------------------- #
# 输入发现
# --------------------------------------------------------------------------- #
def _find_case_file(input_dir):
    for name in ("case.json", "input.json"):
        p = os.path.join(input_dir, name)
        if os.path.isfile(p):
            return p
    for root, _dirs, files in os.walk(input_dir):
        for f in sorted(files):
            if f.lower().endswith(".json"):
                p = os.path.join(root, f)
                obj = read_json(p)
                if isinstance(obj, dict) and (
                    "output_contract" in obj or "case_id" in obj
                    or "caseId" in obj or "id" in obj
                ):
                    return p
    return ""


def _find_named(input_dir, name):
    for root, _dirs, files in os.walk(input_dir):
        for f in files:
            if f == name:
                return os.path.join(root, f)
    return ""


def discover_inputs(input_dir):
    input_dir = os.path.abspath(input_dir or "/input")
    warnings = []
    if not os.path.isdir(input_dir):
        warnings.append("输入目录不存在：%s" % input_dir)
        return "", "", [], warnings
    case_path = _find_case_file(input_dir)
    task_path = os.path.join(input_dir, "task.md")
    if not os.path.isfile(task_path):
        task_path = _find_named(input_dir, "task.md") or ""
    materials = []
    for root, dirs, files in os.walk(input_dir):
        dirs[:] = [d for d in dirs if not d.startswith(".")]
        for f in sorted(files):
            if f.startswith("."):
                continue
            p = os.path.join(root, f)
            if p in (case_path, task_path):
                continue
            materials.append(p)
    return case_path, task_path, materials, warnings


# --------------------------------------------------------------------------- #
# case 扫描与契约
# --------------------------------------------------------------------------- #
def extract_contract_keys(output_contract):
    if output_contract is None:
        return []
    keys = []
    if isinstance(output_contract, dict):
        required = output_contract.get("required")
        if isinstance(required, list):
            keys.extend(str(k) for k in required)
        else:
            keys.extend(str(k) for k in output_contract.keys())
        props = output_contract.get("properties")
        if isinstance(props, dict):
            for k in props:
                if str(k) not in keys:
                    keys.append(str(k))
    elif isinstance(output_contract, list):
        for item in output_contract:
            if isinstance(item, str):
                keys.append(item)
            elif isinstance(item, dict):
                k = item.get("name") or item.get("key")
                if k:
                    keys.append(str(k))
    elif isinstance(output_contract, str):
        keys.append(output_contract)
    # 去重保序
    seen, out = set(), []
    for k in keys:
        if k not in seen:
            seen.add(k)
            out.append(k)
    return out


def scan_case(case_path):
    summary = {
        "case_id": None, "title": "", "has_case": False,
        "output_contract": None, "contract_keys": [],
    }
    warnings = []
    if not case_path or not os.path.isfile(case_path):
        warnings.append("未找到 case.json（路径：%s）" % (case_path or "<空>"))
        return summary, warnings
    obj = read_json(case_path)
    if obj is None:
        warnings.append("case.json 无法解析为 JSON：%s" % case_path)
        return summary, warnings
    if not isinstance(obj, dict):
        warnings.append("case.json 顶层不是对象：%s" % case_path)
        return summary, warnings
    summary["has_case"] = True
    summary["case_id"] = obj.get("case_id") or obj.get("id") or obj.get("caseId")
    summary["title"] = obj.get("title") or obj.get("name") or ""
    oc = obj.get("output_contract")
    summary["output_contract"] = oc
    summary["contract_keys"] = extract_contract_keys(oc)
    return summary, warnings


def _default_for_contract_value(value):
    if isinstance(value, list):
        return []
    if isinstance(value, dict):
        return {}
    return None


def make_skeleton(summary, started_at=None):
    started_at = started_at or now_iso()
    has_case = bool(summary.get("has_case"))
    status = "insufficient_evidence" if not has_case else "partial"
    res = {
        "case_id": summary.get("case_id") or "unknown",
        "status": status,
        "primary_outputs": [],
        "figures": [],
        "visual_contract": {
            "path": "visual_contract.json", "schema": CONTRACT_SCHEMA,
            "object_classes": {}, "palette": {}, "typography": {},
        },
        "asset_mapping": {
            "path": "asset_mapping.json", "schema": ASSET_SCHEMA,
            "assets": [], "stage_mapping": [],
        },
        "fidelity_matrix": [],
        "evidence_map": [],
        "sources": [],
        "uncertainty": [],
        "pending_human": [],
        "errors": [],
        "degradations": [],
        "change_log": [{
            "time": started_at, "action": "scaffold",
            "detail": "初始结果骨架（partial），后续仅做增量改进",
        }],
        "runtime": {"started_at": started_at,
                    "case_keys": summary.get("contract_keys", [])},
        "_contract_keys": summary.get("contract_keys", []),
    }
    oc = summary.get("output_contract")
    for k in summary.get("contract_keys", []):
        if k in res:
            continue
        value = None
        if isinstance(oc, dict) and k in oc:
            value = _default_for_contract_value(oc[k])
        res[k] = value
    return res


# --------------------------------------------------------------------------- #
# 材料分类
# --------------------------------------------------------------------------- #
def classify_material(path):
    ext = os.path.splitext(path)[1].lower()
    if ext in (".png", ".jpg", ".jpeg", ".gif", ".webp", ".bmp", ".tif", ".tiff"):
        return "image"
    if ext == ".svg":
        return "vector"
    if ext == ".pdf":
        return "pdf"
    if ext in (".md", ".txt", ".json", ".csv", ".tsv", ".yaml", ".yml"):
        return "text"
    return "unknown"


# --------------------------------------------------------------------------- #
# 模板
# --------------------------------------------------------------------------- #
def default_style():
    return {
        "schema": CONTRACT_SCHEMA,
        "contract_id": "default",
        "palette": {
            "background": "#ffffff",
            "node_fill": "#eaf1fb",
            "node_stroke": "#1f3a5f",
            "edge": "#4a4a4a",
            "text": "#141414",
            "accent": "#c0392b",
        },
        "typography": {
            "family": "sans-serif",
            "size_base": 12,
            "title_size": 16,
            "weight": "normal",
        },
        "stroke": {"node_width": 1.5, "edge_width": 1.2},
        "arrow": {"style": "vee", "head_size": 8.0},
        "object_classes": {
            "node": {
                "shape": "circle", "radius": 24,
                "fill": "#eaf1fb", "stroke": "#1f3a5f", "icon": "none",
            },
        },
    }


def default_asset_mapping():
    return {
        "schema": ASSET_SCHEMA,
        "assets": [],
        "stage_mapping": [],
        "_note": "assets 登记给定素材；stage_mapping 记录图稿 -> 使用素材 id",
    }


# --------------------------------------------------------------------------- #
# 图稿规格
# --------------------------------------------------------------------------- #
def load_specs(spec_path):
    if not spec_path:
        return []
    paths = []
    if os.path.isdir(spec_path):
        for f in sorted(os.listdir(spec_path)):
            if f.lower().endswith(".json") and not f.startswith("."):
                paths.append(os.path.join(spec_path, f))
    elif os.path.isfile(spec_path):
        paths.append(spec_path)
    else:
        return []
    specs = []
    for p in paths:
        obj = read_json(p)
        if obj is None:
            continue
        if isinstance(obj, list):
            specs.extend(x for x in obj if isinstance(x, dict))
        elif isinstance(obj, dict):
            if isinstance(obj.get("figures"), list):
                specs.extend(x for x in obj["figures"] if isinstance(x, dict))
            elif "nodes" in obj or "figure_id" in obj or "title" in obj:
                specs.append(obj)
    return specs


# --------------------------------------------------------------------------- #
# SVG 渲染（确定性）
# --------------------------------------------------------------------------- #
def sanitize(value):
    s = re.sub(r"[^0-9A-Za-z_.\-\u4e00-\u9fff]+", "_", str(value or ""))
    s = s.strip("._")
    return s or "figure"


def escape_xml(value):
    return (str(value).replace("&", "&amp;").replace("<", "&lt;")
            .replace(">", "&gt;").replace('"', "&quot;").replace("'", "&apos;"))


def _fnum(value):
    try:
        f = float(value)
        if f == int(f):
            return "%d" % int(f)
        return "%.1f" % f
    except (TypeError, ValueError):
        return "12"


def _compute_layout(nodes, w, h):
    n = len(nodes)
    if n == 0:
        return []
    if all(("x" in node and "y" in node) for node in nodes):
        return [(float(node.get("x") or 0), float(node.get("y") or 0))
                for node in nodes]
    cols = max(1, int(math.ceil(math.sqrt(n))))
    rows = max(1, int(math.ceil(n / cols)))
    mx, my = w * 0.15, h * 0.25
    dx = (w - 2 * mx) / (cols - 1) if cols > 1 else 0
    dy = (h - 2 * my) / (rows - 1) if rows > 1 else 0
    pos = []
    for i in range(n):
        r, c = divmod(i, cols)
        pos.append((mx + c * dx, my + r * dy))
    return pos


def _arrow_line(x1, y1, x2, y2, color, width, head_size, data=""):
    dx, dy = x2 - x1, y2 - y1
    length = math.hypot(dx, dy)
    if length < 1e-6:
        return ('<line x1="%.1f" y1="%.1f" x2="%.1f" y2="%.1f" '
                'stroke="%s" stroke-width="%.1f" %s/>'
                % (x1, y1, x2, y2, color, width, data))
    ux, uy = dx / length, dy / length
    bx, by = x2 - ux * head_size, y2 - uy * head_size
    px, py = -uy, ux
    hw = head_size * 0.5
    p1x, p1y = bx + px * hw, by + py * hw
    p2x, p2y = bx - px * hw, by - py * hw
    seg = ('<line x1="%.1f" y1="%.1f" x2="%.1f" y2="%.1f" '
           'stroke="%s" stroke-width="%.1f" %s/>'
           % (x1, y1, bx, by, color, width, data))
    tip = ('<polygon points="%.1f,%.1f %.1f,%.1f %.1f,%.1f" fill="%s"/>'
           % (x2, y2, p1x, p1y, p2x, p2y, color))
    return seg + tip


def build_svg(spec, style):
    style = style if isinstance(style, dict) else {}
    w = float(spec.get("width") or 640)
    h = float(spec.get("height") or 400)
    title = safe_str(spec.get("title") or spec.get("figure_id") or "figure")
    nodes = [n for n in (spec.get("nodes") or []) if isinstance(n, dict)]
    edges = [e for e in (spec.get("edges") or []) if isinstance(e, dict)]
    oc = style.get("object_classes") or {}
    palette = style.get("palette") or {}
    typo = style.get("typography") or {}
    stroke_cfg = style.get("stroke") or {}
    arrow_cfg = style.get("arrow") or {}

    font_family = str(typo.get("family") or "sans-serif")
    base_size = float(typo.get("size_base") or 12)
    title_size = float(typo.get("title_size") or base_size + 4)
    bg = str(palette.get("background") or "#ffffff")
    default_fill = str(palette.get("node_fill") or "#eaf1fb")
    default_stroke = str(palette.get("node_stroke") or "#1f3a5f")
    edge_color = str(palette.get("edge") or "#4a4a4a")
    text_color = str(palette.get("text") or "#141414")
    node_w = float(stroke_cfg.get("node_width") or 1.5)
    edge_w = float(stroke_cfg.get("edge_width") or 1.2)
    head_size = float(arrow_cfg.get("head_size") or 8.0)

    parts = []
    parts.append('<?xml version="1.0" encoding="UTF-8"?>')
    parts.append('<svg xmlns="http://www.w3.org/2000/svg" width="%d" '
                 'height="%d" viewBox="0 0 %d %d">'
                 % (int(w), int(h), int(w), int(h)))
    parts.append('  <title>%s</title>' % escape_xml(title))
    parts.append('  <rect x="0" y="0" width="%d" height="%d" fill="%s"/>'
                 % (int(w), int(h), bg))
    parts.append('  <text x="%d" y="26" font-family="%s" font-size="%s" '
                 'fill="%s" text-anchor="middle" font-weight="bold">%s</text>'
                 % (int(w / 2), font_family, _fnum(title_size), text_color,
                    escape_xml(title)))

    positions = _compute_layout(nodes, w, h)
    node_index = {}
    for i, node in enumerate(nodes):
        nid = safe_str(node.get("id") or ("n%d" % (i + 1)))
        node_index[nid] = i
        x, y = positions[i]
        cls = safe_str(node.get("object_class") or "node")
        cdef = oc.get(cls) if isinstance(oc.get(cls), dict) else {}
        shape = safe_str(cdef.get("shape") or "circle")
        fill = safe_str(cdef.get("fill") or default_fill)
        stroke = safe_str(cdef.get("stroke") or default_stroke)
        radius = float(cdef.get("radius") or 24)
        data = ('data-object-id="%s" data-object-class="%s"'
                % (escape_xml(nid), escape_xml(cls)))
        evid = node.get("evidence_id")
        if evid:
            data += ' data-evidence-id="%s"' % escape_xml(safe_str(evid))
        if shape in ("rect", "rectangle", "box"):
            ww = float(cdef.get("width") or radius * 2.4)
            hh = float(cdef.get("height") or radius * 1.6)
            parts.append('  <rect x="%.1f" y="%.1f" width="%.1f" height="%.1f" '
                         'rx="4" fill="%s" stroke="%s" stroke-width="%.1f" %s/>'
                         % (x - ww / 2, y - hh / 2, ww, hh, fill, stroke,
                            node_w, data))
        else:
            parts.append('  <circle cx="%.1f" cy="%.1f" r="%.1f" fill="%s" '
                         'stroke="%s" stroke-width="%.1f" %s/>'
                         % (x, y, radius, fill, stroke, node_w, data))
        label = safe_str(node.get("label") or nid)
        parts.append('  <text x="%.1f" y="%.1f" font-family="%s" font-size="%s" '
                     'fill="%s" text-anchor="middle" dominant-baseline="middle">%s</text>'
                     % (x, y, font_family, _fnum(base_size), text_color,
                        escape_xml(label)))
        count = node.get("count")
        try:
            count = int(count)
        except (TypeError, ValueError):
            count = None
        if count is not None and count > 1:
            parts.append('  <text x="%.1f" y="%.1f" font-family="%s" '
                         'font-size="%s" fill="%s" text-anchor="middle" '
                         'dominant-baseline="middle">×%d</text>'
                         % (x + radius * 0.72, y - radius * 0.72, font_family,
                            _fnum(base_size * 0.8), text_color, count))

    for edge in edges:
        frm = safe_str(edge.get("from") or "")
        to = safe_str(edge.get("to") or "")
        if frm not in node_index or to not in node_index:
            continue
        x1, y1 = positions[node_index[frm]]
        x2, y2 = positions[node_index[to]]
        directed = bool(edge.get("directed", True))
        data = ('data-edge-from="%s" data-edge-to="%s"'
                % (escape_xml(frm), escape_xml(to)))
        evid = edge.get("evidence_id")
        if evid:
            data += ' data-evidence-id="%s"' % escape_xml(safe_str(evid))
        if directed:
            parts.append('  ' + _arrow_line(x1, y1, x2, y2, edge_color,
                                            edge_w, head_size, data))
        else:
            parts.append('  <line x1="%.1f" y1="%.1f" x2="%.1f" y2="%.1f" '
                         'stroke="%s" stroke-width="%.1f" %s/>'
                         % (x1, y1, x2, y2, edge_color, edge_w, data))
        label = edge.get("label")
        if label:
            mx, my = (x1 + x2) / 2, (y1 + y2) / 2
            parts.append('  <text x="%.1f" y="%.1f" font-family="%s" '
                         'font-size="%s" fill="%s" text-anchor="middle" '
                         'dominant-baseline="middle">%s</text>'
                         % (mx, my - 6, font_family, _fnum(base_size * 0.85),
                            text_color, escape_xml(safe_str(label))))
    parts.append('</svg>')
    return "\n".join(parts) + "\n"


def render_svgs(spec_path, style_path, out_dir):
    specs = load_specs(spec_path)
    if not specs:
        return [], "未找到可渲染的图稿规格（figure_spec）"
    style = {}
    if style_path and os.path.isfile(style_path):
        style = read_json(style_path) or {}
    if not isinstance(style, dict):
        style = {}
    os.makedirs(out_dir, exist_ok=True)
    produced, seen = [], set()
    for i, spec in enumerate(specs):
        base = safe_str(spec.get("figure_id")
                        or sanitize(spec.get("title") or "figure%d" % (i + 1)))
        fid = base
        k = 1
        while fid in seen:
            k += 1
            fid = "%s_%d" % (base, k)
        seen.add(fid)
        svg = build_svg(spec, style)
        fname = fid + ".svg"
        path = os.path.join(out_dir, fname)
        with open(path, "w", encoding="utf-8") as fh:
            fh.write(svg)
        produced.append({"figure_id": fid, "path": fname, "kind": "svg",
                         "bytes": os.path.getsize(path)})
    return produced, None


# --------------------------------------------------------------------------- #
# 校验
# --------------------------------------------------------------------------- #
def _resolve_path(path, out_dir):
    if os.path.isabs(path):
        return path
    return os.path.join(out_dir, path)


def validate_obj(obj, output_dir, contract_keys):
    errors, warnings = [], []
    if not isinstance(obj, dict):
        return ["result.json 顶层不是对象"], warnings
    for key in (contract_keys or []):
        if key not in obj:
            errors.append("缺少 output_contract 字段：%s" % key)
    if not obj.get("case_id"):
        errors.append("缺少 case_id（允许占位值 unknown）")
    status = obj.get("status")
    if status not in ALLOWED_STATUS:
        errors.append("status 非法：%r" % (status,))
    for ev in obj.get("evidence_map") or []:
        if not isinstance(ev, dict):
            errors.append("evidence_map 含非对象元素")
            continue
        if not ev.get("locator"):
            errors.append("evidence_map 条目缺 locator：%s"
                          % safe_str(ev.get("id") or "?"))
        if not ev.get("quote"):
            errors.append("evidence_map 条目缺 quote：%s"
                          % safe_str(ev.get("id") or "?"))
    if status == "complete" and not obj.get("primary_outputs"):
        errors.append("status=complete 但没有 primary_outputs")
    out_dir = os.path.abspath(output_dir or ".")
    for po in obj.get("primary_outputs") or []:
        path = po.get("path") if isinstance(po, dict) else po
        if not path:
            errors.append("primary_outputs 元素缺 path")
            continue
        path = safe_str(path)
        full = _resolve_path(path, out_dir)
        if not os.path.isfile(full):
            errors.append("产物不存在：%s" % path)
            continue
        low = path.lower()
        if low.endswith(".svg"):
            try:
                ET.parse(full)
            except Exception as exc:
                errors.append("SVG 解析失败：%s（%s）" % (path, exc))
        elif low.endswith(".png"):
            try:
                with open(full, "rb") as fh:
                    if fh.read(8) != b"\x89PNG\r\n\x1a\n":
                        errors.append("PNG 魔数错误：%s" % path)
            except OSError as exc:
                errors.append("PNG 读取失败：%s（%s）" % (path, exc))
    return errors, warnings


def validate_result(result_path, output_dir, contract_keys):
    if not os.path.isfile(result_path):
        return ["result.json 不存在：%s" % result_path], []
    obj = read_json(result_path)
    if obj is None:
        return ["result.json 无法解析"], []
    return validate_obj(obj, output_dir, contract_keys)


# --------------------------------------------------------------------------- #
# 合并收尾
# --------------------------------------------------------------------------- #
def finalize_result(result_path, evidence_path, assets_path, style_path,
                    spec_path, out_dir, contract_keys=None):
    result = read_json(result_path)
    if not isinstance(result, dict):
        return {}, "result.json 无法解析"
    out_dir = os.path.abspath(out_dir or os.path.dirname(os.path.abspath(result_path)))

    if style_path and os.path.isfile(style_path):
        style = read_json(style_path)
        if isinstance(style, dict):
            style.setdefault("schema", CONTRACT_SCHEMA)
            style["path"] = "visual_contract.json"
            result["visual_contract"] = style
    else:
        style = result.get("visual_contract")

    if assets_path and os.path.isfile(assets_path):
        am = read_json(assets_path)
        if isinstance(am, dict):
            am.setdefault("schema", ASSET_SCHEMA)
            am["path"] = "asset_mapping.json"
            result["asset_mapping"] = am
    else:
        am = result.get("asset_mapping")

    if evidence_path and os.path.isfile(evidence_path):
        ev = read_json(evidence_path)
        if isinstance(ev, list):
            result["evidence_map"] = ev
        elif isinstance(ev, dict):
            result["evidence_map"] = ev.get("evidence_map") or ev.get("items") or []

    # 把统一字段镜像到 output_contract 中可能不同命名的样式/素材字段
    if isinstance(style, dict):
        for key in STYLE_KEY_ALIASES:
            if key in result and key != "visual_contract" and result.get(key) in (None, {}, []):
                result[key] = style
    if isinstance(am, dict):
        for key in ASSET_KEY_ALIASES:
            if key in result and key != "asset_mapping" and result.get(key) in (None, {}, []):
                result[key] = am

    specs = load_specs(spec_path) if spec_path else []
    figs = [f for f in (result.get("figures") or []) if isinstance(f, dict)]
    known = {safe_str(f.get("figure_id")) for f in figs if f.get("figure_id")}
    for i, sp in enumerate(specs):
        fid = safe_str(sp.get("figure_id")
                       or sanitize(sp.get("title") or "figure%d" % (i + 1)))
        if fid in known:
            continue
        known.add(fid)
        figs.append({
            "figure_id": fid,
            "source_ref": sp.get("source_ref") or "",
            "output": {"svg": fid + ".svg", "png": sp.get("png")},
            "preserve": sp.get("preserve") or {},
        })
    if figs:
        result["figures"] = figs

    if not result.get("primary_outputs"):
        pos = []
        for f in figs:
            out = f.get("output") if isinstance(f.get("output"), dict) else {}
            if out.get("svg"):
                pos.append({"path": safe_str(out["svg"]), "kind": "svg"})
            if out.get("png"):
                pos.append({"path": safe_str(out["png"]), "kind": "png"})
        result["primary_outputs"] = pos

    rt = result.get("runtime") if isinstance(result.get("runtime"), dict) else {}
    finished = now_iso()
    rt.setdefault("started_at", finished)
    rt["finished_at"] = finished
    rt["case_keys"] = contract_keys or rt.get("case_keys") or []
    result["runtime"] = rt
    result["_contract_keys"] = (contract_keys
                                if contract_keys is not None
                                else result.get("_contract_keys", []))

    errors, warnings = validate_obj(
        result, out_dir, contract_keys or result.get("_contract_keys") or [])
    result["_validation"] = {"errors": errors, "warnings": warnings}
    if errors:
        if result.get("status") not in ("failed", "partial",
                                        "insufficient_evidence", "input_error"):
            result["status"] = "partial"
        result.setdefault("errors", [])
        for e in errors:
            if e not in result["errors"]:
                result["errors"].append(e)
    elif result.get("primary_outputs") and result.get("status") in (
            None, "partial", "insufficient_evidence"):
        result["status"] = "complete"

    write_json(result_path, result)
    return result, None
