#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""core.py — figure-series-unifier 的核心实现（仅 Python 标准库）。

职责边界：本模块只做确定性的文件发现、契约回填、SVG 渲染、产物校验与
结果合并；「读图抽取科学内容、决定风格令牌、撰写生图提示词、调用生图模型」
属于 Agent 的智能步骤，由 SKILL.md 编排，不在本模块实现。

所有函数尽量保持确定性：固定键顺序、固定网格布局、无随机数依赖，
同一输入重复运行应产出等价的 result.json 与 SVG。
"""
import json
import math
import os
import xml.etree.ElementTree as ET

TEXT_LIMIT = 2 * 1024 * 1024          # 单个文本文件大小上限
VALID_STATUS = ("complete", "partial", "failed", "insufficient_evidence", "ok")


def now_iso():
    from datetime import datetime, timezone
    return datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")


def read_text(path, limit=TEXT_LIMIT):
    """容错读取文本：utf-8-sig，坏编码降级 latin-1，超限返回 None。"""
    if not os.path.exists(path):
        return None, "missing"
    try:
        if os.path.getsize(path) > limit:
            return None, "too_large"
    except OSError as e:
        return None, "stat_error: %s" % e
    try:
        with open(path, "r", encoding="utf-8-sig") as f:
            return f.read(), None
    except UnicodeDecodeError:
        try:
            with open(path, "r", encoding="latin-1") as f:
                return f.read(), None
        except Exception as e:
            return None, "decode_error: %s" % e
    except Exception as e:
        return None, "read_error: %s" % e


def read_json(path, limit=TEXT_LIMIT):
    if not os.path.exists(path):
        return None, "missing"
    try:
        if os.path.getsize(path) > limit:
            return None, "too_large"
    except OSError as e:
        return None, "stat_error: %s" % e
    try:
        with open(path, "r", encoding="utf-8-sig") as f:
            return json.load(f), None
    except Exception as e:
        return None, "parse_error: %s" % e


def write_json(path, obj):
    os.makedirs(os.path.dirname(os.path.abspath(path)) or ".", exist_ok=True)
    with open(path, "w", encoding="utf-8") as f:
        json.dump(obj, f, ensure_ascii=False, indent=2)
        f.write("\n")


def discover_inputs(input_dir):
    """扫描 /input：返回 (case_path, task_path, materials, warnings)。

    不假设固定文件名之外的键名；只把 case.json / task.md 单列，
    其余非隐藏文件都视为候选材料（图稿、素材、参考图、说明文档）。
    """
    case_path, task_path, materials, warnings = None, None, [], []
    if not os.path.isdir(input_dir):
        return None, None, [], ["input dir missing: %s" % input_dir]
    for root, dirs, files in os.walk(input_dir):
        dirs.sort()
        for name in sorted(files):
            if name.startswith("."):
                continue
            full = os.path.join(root, name)
            base = name.lower()
            if base == "case.json":
                case_path = full
            elif base == "task.md":
                task_path = full
            elif base in ("resources.yaml", "environment.yaml"):
                continue  # 环境资源不当作材料
            else:
                materials.append(full)
    return case_path, task_path, materials, warnings


def classify_material(path):
    base = os.path.basename(path).lower()
    ext = os.path.splitext(base)[1]
    kind = "data"
    if ext in (".png", ".jpg", ".jpeg", ".webp", ".gif", ".tif", ".tiff", ".bmp"):
        kind = "image"
    elif ext in (".svg",):
        kind = "vector"
    elif ext in (".json", ".yaml", ".yml", ".toml", ".csv", ".tsv", ".md", ".txt"):
        kind = "text"
    elif ext in (".pdf",):
        kind = "pdf"
    return kind


def contract_keys(contract):
    """从 case.json 的 output_contract 提取必须回填的字段名。

    兼容三种形态：dict（键即字段）、list[str]、list[dict(name/key/field)]。
    """
    keys = []
    if isinstance(contract, dict):
        keys = sorted(contract.keys())
    elif isinstance(contract, list):
        for item in contract:
            if isinstance(item, str):
                keys.append(item)
            elif isinstance(item, dict):
                k = item.get("name") or item.get("key") or item.get("field")
                if k:
                    keys.append(str(k))
    return keys


def default_for_contract(contract, key):
    """按 output_contract 的类型提示给默认值，避免一律 null。"""
    if isinstance(contract, dict):
        v = contract.get(key)
        if isinstance(v, str):
            low = v.lower()
            if any(t in low for t in ("list", "array", "[]", "序列", "组")):
                return []
            if any(t in low for t in ("object", "dict", "{}", "映射", "对象")):
                return {}
        elif isinstance(v, dict):
            t = str(v.get("type", "")).lower()
            if "array" in t or "list" in t:
                return []
            if "object" in t or "dict" in t:
                return {}
            if "number" in t or "integer" in t or "float" in t:
                return 0
            if "boolean" in t or "bool" in t:
                return False
    return None


def scan_case(case_path):
    summary = {"case_id": "unknown", "contract_keys": [], "contract": None,
               "case_keys": []}
    warnings = []
    if not case_path:
        return summary, ["未找到 /input/case.json"]
    data, err = read_json(case_path)
    if err:
        summary["case_id"] = "unknown"
        return summary, ["case.json 解析失败: %s" % err]
    summary["case_id"] = str(data.get("case_id") or data.get("id") or "unknown")
    summary["case_keys"] = sorted(data.keys())
    summary["contract"] = data.get("output_contract")
    summary["contract_keys"] = contract_keys(summary["contract"])
    return summary, warnings


def make_skeleton(summary, started_at):
    """先落盘合法 partial/insufficient 骨架，再增量填充。"""
    contract = summary.get("contract")
    res = {
        "case_id": summary.get("case_id", "unknown"),
        "status": "partial",
        "primary_outputs": [],
        "figures": [],
        "asset_mapping": {"path": "", "schema": "asset-mapping/v1",
                          "assets": [], "stage_mapping": []},
        "style_config": {"path": ""},
        "evidence_map": [],
        "sources": [],
        "uncertainty": [],
        "pending_human": [],
        "errors": [],
        "degradations": [],
        "change_log": [{
            "time": started_at, "action": "scaffold",
            "detail": "先落盘 partial 骨架，output_contract 字段以默认值占位，随后增量改进",
        }],
        "runtime": {"started_at": started_at,
                    "case_keys": summary.get("case_keys", [])},
        "_contract_keys": summary.get("contract_keys", []),
    }
    for key in summary.get("contract_keys", []):
        if key not in res:
            res[key] = default_for_contract(contract, key)
    if res["case_id"] == "unknown":
        res["status"] = "insufficient_evidence"
        res["uncertainty"].append({
            "item": "case.json",
            "reason": "未找到 /input/case.json 或缺少 case_id/id 字段",
            "impact": "无法确定案例标识与 output_contract，无法继续抽取",
            "mitigation": "补足输入后重跑 scaffold",
        })
    return res


# ---------------------------------------------------------------------------
# 确定性 SVG 渲染（可编辑源文件）：节点-关系图 + 风格令牌 + 溯源 data-* 属性
# ---------------------------------------------------------------------------

def esc(s):
    return (str(s).replace("&", "&amp;").replace("<", "&lt;")
            .replace(">", "&gt;").replace('"', "&quot;"))


def sanitize_filename(s):
    s = str(s).strip()
    s = "".join(ch for ch in s if ch.isalnum() or ch in "-_ .")
    s = s.strip(" .") or "figure"
    return s


def wrap_label(label, limit=18):
    label = str(label)
    if len(label) <= limit:
        return [label]
    words = label.split()
    if len(words) > 1:
        lines, cur = [], ""
        for w in words:
            trial = w if not cur else cur + " " + w
            if len(trial) <= limit:
                cur = trial
            else:
                if cur:
                    lines.append(cur)
                cur = w
        if cur:
            lines.append(cur)
        return lines
    return [label[i:i + limit] for i in range(0, len(label), limit)]


def default_style():
    return {
        "schema": "style-config/v1",
        "palette": {
            "background": "#FFFFFF", "node": "#EAF1FA",
            "node_border": "#2C5F8A", "text": "#1A1A1A",
            "edge": "#444444", "title": "#111111",
            "categorical": ["#4C78A8", "#F58518", "#54A24B",
                            "#E45756", "#72B7B2", "#B279A2",
                            "#FF9DA7", "#9D755D"],
        },
        "typography": {"family": "Arial, Helvetica, sans-serif",
                       "sizes": {"title": 22, "label": 13, "caption": 12},
                       "weight": "normal"},
        "stroke": {"line_width": 2.0, "node_width": 1.4,
                   "arrow_style": "filled"},
        "object_render_rules": {},
        "consistency_constraints": [
            "同一 object class 使用同一图标/填充/描边",
            "同一关系类型使用同一箭头或端点样式",
            "同一级标题/标签/图注使用同一字号与字体",
        ],
    }


def color_for(obj, style):
    pal = style.get("palette") or {}
    rules = style.get("object_render_rules") or {}
    cls = str(obj.get("class") or "node")
    rule = rules.get(cls) or {}
    cat = pal.get("categorical") or []
    fill = rule.get("fill") or pal.get("node") or "#EAF1FA"
    stroke = rule.get("stroke") or pal.get("node_border") or "#2C5F8A"
    if cls not in rules and cat:
        # 稳定散列，保证同类同色、跨次运行一致
        fill = cat[sum(ord(c) for c in cls) % len(cat)]
    return fill, stroke


def text_block(x, y, label, size, color, family, anchor="middle"):
    lines = wrap_label(label)
    n = len(lines)
    out = []
    for i, ln in enumerate(lines):
        yy = y + (i - (n - 1) / 2.0) * (size + 2.0)
        out.append(
            '<text x="%.1f" y="%.1f" text-anchor="%s" font-family="%s" '
            'font-size="%s" fill="%s">%s</text>'
            % (x, yy, anchor, esc(family), size, esc(color), esc(ln)))
    return "\n".join(out)


def _shorten(p1, p2, amt):
    dx, dy = p2[0] - p1[0], p2[1] - p1[1]
    d = math.hypot(dx, dy) or 1.0
    ux, uy = dx / d, dy / d
    return (p1[0] + ux * amt, p1[1] + uy * amt), (p2[0] - ux * amt, p2[1] - uy * amt)


def build_svg(fig, style, spec):
    fig_id = str(fig.get("figure_id") or "figure")
    W = int(fig.get("width") or spec.get("width") or 1000)
    H = int(fig.get("height") or spec.get("height") or 700)
    title = fig.get("title") or fig.get("caption") or fig_id
    objects = fig.get("objects") or []
    edges = fig.get("relationships") or fig.get("edges") or []

    pal = style.get("palette") or {}
    typo = style.get("typography") or {}
    stroke = style.get("stroke") or {}
    sizes = typo.get("sizes") or {}
    family = typo.get("family") or "Arial, Helvetica, sans-serif"
    bg = pal.get("background") or "#FFFFFF"
    text_color = pal.get("text") or "#1A1A1A"
    edge_color = pal.get("edge") or "#444444"
    title_color = pal.get("title") or "#111111"
    lw = float(stroke.get("line_width") or 2.0)
    nw = float(stroke.get("node_width") or 1.4)
    title_size = sizes.get("title") or 22
    label_size = sizes.get("label") or 13
    cap_size = sizes.get("caption") or 12

    node_w, node_h = 132.0, 52.0
    n = len(objects)
    cols = max(1, int(math.ceil(math.sqrt(n)))) if n else 1
    rows = int(math.ceil(n / cols)) if n else 0

    positions = {}
    for i, obj in enumerate(objects):
        oid = str(obj.get("id") or ("n%d" % (i + 1)))
        col = i % cols
        row = i // cols
        cx = W / 2.0 + (col - (cols - 1) / 2.0) * (node_w + 70.0)
        cy = H / 2.0 + (row - (rows - 1) / 2.0) * (node_h + 70.0)
        positions[oid] = (cx, cy, obj)

    parts = []
    parts.append('<?xml version="1.0" encoding="UTF-8"?>')
    parts.append(
        '<svg xmlns="http://www.w3.org/2000/svg" width="%d" height="%d" '
        'viewBox="0 0 %d %d" data-schema="figure-svg/v1" '
        'data-figure-id="%s">' % (W, H, W, H, esc(fig_id)))
    parts.append('  <defs>')
    parts.append('    <marker id="m_arrow" viewBox="0 0 10 10" refX="8" '
                 'refY="5" markerWidth="7" markerHeight="7" '
                 'orient="auto-start-reverse">')
    parts.append('      <path d="M0,0 L10,5 L0,10 z" fill="%s"/>' % esc(edge_color))
    parts.append('    </marker>')
    parts.append('  </defs>')
    parts.append('  <rect x="0" y="0" width="%d" height="%d" fill="%s"/>'
                 % (W, H, esc(bg)))
    parts.append('  <text x="%.1f" y="34" text-anchor="middle" '
                 'font-family="%s" font-size="%s" fill="%s" '
                 'font-weight="bold">%s</text>'
                 % (W / 2.0, esc(family), title_size, esc(title_color), esc(title)))

    # 节点
    for oid, (cx, cy, obj) in positions.items():
        fill, border = color_for(obj, style)
        x, y = cx - node_w / 2.0, cy - node_h / 2.0
        evid = obj.get("evidence_id") or ""
        cls = str(obj.get("class") or "node")
        label = obj.get("label") or obj.get("name") or oid
        parts.append(
            '  <g class="node" data-object-id="%s" data-class="%s" '
            'data-evidence-id="%s">'
            % (esc(oid), esc(cls), esc(evid)))
        parts.append('    <rect x="%.1f" y="%.1f" width="%.1f" height="%.1f" '
                     'rx="8" fill="%s" stroke="%s" stroke-width="%s"/>'
                     % (x, y, node_w, node_h, esc(fill), esc(border), nw))
        parts.append(text_block(cx, cy, label, label_size, text_color, family))
        parts.append('  </g>')

    # 关系
    arrow = "marker-end:url(#m_arrow)"
    for e in edges:
        frm = str(e.get("from") or e.get("source"))
        to = str(e.get("to") or e.get("target"))
        kind = str(e.get("kind") or e.get("type") or "relates").lower()
        if frm not in positions or to not in positions:
            continue
        x1, y1, _ = positions[frm]
        x2, y2, _ = positions[to]
        evid = e.get("evidence_id") or ""
        p1, p2 = _shorten((x1, y1), (x2, y2), node_w / 2.0 + 6.0)
        attrs = 'data-from="%s" data-to="%s" data-kind="%s" ' \
                'data-evidence-id="%s"' % (esc(frm), esc(to), esc(kind), esc(evid))
        if kind in ("inhibits", "inhibition", "suppresses", "downregulates",
                    "inhibit", "inhibitory"):
            parts.append('  <g class="edge" %s>' % attrs)
            parts.append('    <line x1="%.1f" y1="%.1f" x2="%.1f" y2="%.1f" '
                         'stroke="%s" stroke-width="%s"/>'
                         % (p1[0], p1[1], p2[0], p2[1], esc(edge_color), lw))
            dx, dy = p2[0] - p1[0], p2[1] - p1[1]
            d = math.hypot(dx, dy) or 1.0
            ux, uy = dx / d, dy / d
            px, py = -uy, ux
            s = 8.0
            parts.append('    <line x1="%.1f" y1="%.1f" x2="%.1f" y2="%.1f" '
                         'stroke="%s" stroke-width="%s"/>'
                         % (p2[0] - px * s, p2[1] - py * s,
                            p2[0] + px * s, p2[1] + py * s,
                            esc(edge_color), lw))
            parts.append('  </g>')
        elif kind in ("contains", "part_of", "includes", "contained",
                      "nested", "component"):
            parts.append('  <g class="edge" %s>' % attrs)
            parts.append('    <line x1="%.1f" y1="%.1f" x2="%.1f" y2="%.1f" '
                         'stroke="%s" stroke-width="%s" '
                         'stroke-dasharray="6,5"/>'
                         % (p1[0], p1[1], p2[0], p2[1], esc(edge_color), lw))
            parts.append('  </g>')
        elif kind in ("activates", "activation", "promotes", "upregulates",
                      "causal", "upstream", "induce", "stimulate"):
            parts.append('  <g class="edge" %s>' % attrs)
            parts.append('    <line x1="%.1f" y1="%.1f" x2="%.1f" y2="%.1f" '
                         'stroke="%s" stroke-width="%s" style="%s"/>'
                         % (p1[0], p1[1], p2[0], p2[1], esc(edge_color), lw, arrow))
            parts.append('  </g>')
        else:
            parts.append('  <g class="edge" %s>' % attrs)
            parts.append('    <line x1="%.1f" y1="%.1f" x2="%.1f" y2="%.1f" '
                         'stroke="%s" stroke-width="%s"/>'
                         % (p1[0], p1[1], p2[0], p2[1], esc(edge_color), lw))
            parts.append('  </g>')

    caption = fig.get("caption")
    if caption and caption != title:
        parts.append('  <text x="%.1f" y="%d" text-anchor="middle" '
                     'font-family="%s" font-size="%s" fill="%s">%s</text>'
                     % (W / 2.0, H - 18, esc(family), cap_size,
                        esc(text_color), esc(caption)))
    parts.append('</svg>')
    return "\n".join(parts) + "\n"


def render_svgs(spec_path, style_path, out_dir):
    """figure_spec.json + style_config.json → 分层可编辑 SVG。"""
    spec, err = read_json(spec_path)
    if err:
        return None, "spec 读取失败: %s" % err
    style, _ = read_json(style_path)
    if style is None or not isinstance(style, dict):
        style = default_style()
    figures = spec.get("figures") if isinstance(spec, dict) else spec
    if not isinstance(figures, list):
        return None, "figure_spec 缺少 figures 数组"
    ctx = spec if isinstance(spec, dict) else {}
    os.makedirs(out_dir, exist_ok=True)
    produced = []
    for fig in figures:
        if not isinstance(fig, dict):
            continue
        name = sanitize_filename(fig.get("figure_id") or "figure") + ".svg"
        path = os.path.join(out_dir, name)
        with open(path, "w", encoding="utf-8") as f:
            f.write(build_svg(fig, style, ctx))
        produced.append({"figure_id": fig.get("figure_id"), "path": name})
    return produced, None


def svg_inventory(svg_path):
    try:
        tree = ET.parse(svg_path)
        root = tree.getroot()
        nodes = len(root.findall(".//{http://www.w3.org/2000/svg}g[@class='node']"))
        edges = len(root.findall(".//{http://www.w3.org/2000/svg}g[@class='edge']"))
        return {"nodes": nodes, "edges": edges}
    except Exception:
        return None


def is_png(path):
    try:
        with open(path, "rb") as f:
            return f.read(8) == b"\x89PNG\r\n\x1a\n"
    except Exception:
        return False


def is_pdf(path):
    try:
        with open(path, "rb") as f:
            return f.read(5) == b"%PDF-"
    except Exception:
        return False


def validate_result(result_path, output_dir, contract_keys=None):
    errors, warnings = [], []
    res, err = read_json(result_path)
    if err:
        return ["result.json 不可解析: %s" % err], []
    if not res.get("case_id"):
        errors.append("result.json 缺少 case_id")
    if res.get("status") not in VALID_STATUS:
        warnings.append("status 非规范枚举: %s" % res.get("status"))
    keys = contract_keys or res.get("_contract_keys") or []
    for k in keys:
        if k not in res:
            errors.append("缺 output_contract 字段: %s" % k)
    for po in res.get("primary_outputs") or []:
        p = po.get("path") if isinstance(po, dict) else po
        if not p:
            continue
        full = os.path.join(output_dir, p)
        if not os.path.exists(full):
            errors.append("主产物缺失: %s" % p)
        elif p.lower().endswith(".svg") and svg_inventory(full) is None:
            errors.append("SVG 不可解析: %s" % p)
        elif p.lower().endswith(".png") and not is_png(full):
            errors.append("PNG 签名不符: %s" % p)
        elif p.lower().endswith(".pdf") and not is_pdf(full):
            errors.append("PDF 签名不符: %s" % p)
    for ev in res.get("evidence_map") or []:
        if not isinstance(ev, dict):
            continue
        if not ev.get("locator") or not ev.get("quote"):
            errors.append("evidence_map 条目缺 locator/quote: %s" % ev.get("id"))
    for key in ("asset_mapping", "style_config"):
        v = res.get(key)
        if isinstance(v, dict) and v.get("path"):
            fp = os.path.join(output_dir, v["path"])
            if not os.path.exists(fp):
                errors.append("%s 引用文件缺失: %s" % (key, v["path"]))
    return errors, warnings


def finalize_result(result_path, evidence_path, assets_path, style_path,
                    spec_path, out_dir):
    res, err = read_json(result_path)
    if err:
        return None, "result.json 不可解析: %s" % err
    if evidence_path and os.path.exists(evidence_path):
        ev, e = read_json(evidence_path)
        if e is None:
            res["evidence_map"] = ev if isinstance(ev, list) \
                else ev.get("evidence", [])
    if assets_path and os.path.exists(assets_path):
        am, e = read_json(assets_path)
        if e is None and isinstance(am, dict):
            am.setdefault("path", os.path.basename(assets_path))
            res["asset_mapping"] = am
    if style_path and os.path.exists(style_path):
        sc, e = read_json(style_path)
        if e is None and isinstance(sc, dict):
            res["style_config"] = {
                "path": os.path.basename(style_path),
                "schema": sc.get("schema"),
                "palette": sc.get("palette"),
                "typography": sc.get("typography"),
                "object_render_rules": sc.get("object_render_rules"),
            }
    if spec_path and os.path.exists(spec_path):
        sp, e = read_json(spec_path)
        if e is None:
            figs = sp.get("figures") if isinstance(sp, dict) else sp
            if isinstance(figs, list):
                res["figures"] = [
                    {"figure_id": f.get("figure_id"),
                     "source_ref": f.get("source_ref")}
                    for f in figs if isinstance(f, dict)]
    res.setdefault("status", "partial")
    errors, warnings = validate_result(
        result_path, out_dir, res.get("_contract_keys", []))
    res["_validation"] = {"errors": errors, "warnings": warnings}
    if not errors and res.get("status") in ("partial", "ok"):
        res["status"] = "complete"
    res["change_log"] = (res.get("change_log") or []) + [{
        "time": now_iso(), "action": "finalize",
        "detail": "合并 evidence/asset_mapping/style_config/spec，校验产物与契约",
    }]
    write_json(result_path, res)
    return res, None
