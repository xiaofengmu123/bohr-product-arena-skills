#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""core.py — 系列科研图「素材与风格统一」Skill 的确定性实现。

设计取向（中间表示与可复核）：
  内容与样式严格分离为三份结构化中间产物，彼此可被程序化交叉校验：
    figure_model.json   —— 纯内容模型（对象/数量/关系/标签/版式方向 + 溯源 id）
    style_config.json   —— 纯风格令牌（调色板/字体/线宽/每类对象的唯一画法）
    plan.json           —— 生成计划（逐字相同的风格块 + 随图变化的内容块 + 素材引用）
  render 只消费 figure_model + style_config，因此改内容重跑即可重绘；
  validate 做机器化校验：模型↔证据数量一致、计划↔素材引用闭合、风格块逐字相同。
仅依赖 Python 标准库，布局与输出确定性（固定排序），重复运行结果一致。
"""
import datetime
import hashlib
import json
import os
import xml.etree.ElementTree as ET

VERSION = "3.0.0"
SCHEMA_MODEL = "figure-model/v1"
SCHEMA_STYLE = "style-config/v1"
SCHEMA_PLAN = "generation-plan/v1"
SCHEMA_ASSET = "asset-mapping/v1"
SCHEMA_RESULT = "result/v1"

MAX_MATERIAL_BYTES = 2 * 1024 * 1024  # 单文件 2MB 上限，超限跳过并记录
TEXT_EXTS = {".md", ".txt", ".json", ".csv", ".tsv", ".yaml", ".yml"}
IMAGE_EXTS = {".png", ".jpg", ".jpeg", ".gif", ".webp", ".bmp", ".tif", ".tiff"}
VECTOR_EXTS = {".svg", ".svgz"}
PDF_EXTS = {".pdf"}
DOC_EXTS = {".docx", ".pptx", ".xlsx", ".doc", ".ppt", ".xls"}


# --------------------------------------------------------------------------- #
# 基础工具
# --------------------------------------------------------------------------- #
def now_iso():
    return datetime.datetime.now(datetime.timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")


def read_text_loose(path, max_bytes=MAX_MATERIAL_BYTES):
    """按 utf-8-sig 读取文本；坏编码/坏 JSON 降级返回空串并记录。"""
    try:
        if os.path.getsize(path) > max_bytes:
            return "", "oversize:%s>%d bytes" % (os.path.basename(path), max_bytes)
        with open(path, "r", encoding="utf-8-sig", errors="replace") as fh:
            return fh.read(), None
    except OSError as exc:
        return "", "read_error:%s" % exc


def load_json(path, default=None):
    if default is None:
        default = {}
    txt, err = read_text_loose(path)
    if err:
        return default, [err]
    if not txt.strip():
        return default, ["empty_file:%s" % path]
    try:
        return json.loads(txt), []
    except (ValueError, TypeError) as exc:
        return default, ["bad_json:%s" % exc]


def write_json(path, obj):
    d = os.path.dirname(path)
    if d:
        os.makedirs(d, exist_ok=True)
    tmp = path + ".tmp"
    with open(tmp, "w", encoding="utf-8") as fh:
        json.dump(obj, fh, ensure_ascii=False, indent=2, sort_keys=False)
        fh.flush()
        os.fsync(fh.fileno())
    os.replace(tmp, path)


def stable_path(p):
    """统一为可读的相对/绝对展示路径。"""
    return p.replace("\\", "/")


def classify_material(path):
    ext = os.path.splitext(path)[1].lower()
    if ext in IMAGE_EXTS:
        return "image"
    if ext in VECTOR_EXTS:
        return "vector"
    if ext in PDF_EXTS:
        return "pdf"
    if ext in DOC_EXTS:
        return "office"
    if ext in TEXT_EXTS:
        return "text"
    return "other"


def sha256_file(path, limit=MAX_MATERIAL_BYTES):
    try:
        if os.path.getsize(path) > limit:
            return ""
        h = hashlib.sha256()
        with open(path, "rb") as fh:
            for chunk in iter(lambda: fh.read(65536), b""):
                h.update(chunk)
        return h.hexdigest()
    except OSError:
        return ""


# --------------------------------------------------------------------------- #
# 输入发现与案例扫描
# --------------------------------------------------------------------------- #
def discover_inputs(input_dir):
    """不假设固定文件名：扫描目录，识别 case.json / task.md / 材料。"""
    warnings = []
    case_path = os.path.join(input_dir, "case.json")
    task_path = os.path.join(input_dir, "task.md")
    materials = []
    if os.path.isdir(input_dir):
        names = sorted(os.listdir(input_dir))
        for name in names:
            full = os.path.join(input_dir, name)
            if os.path.isfile(full):
                if name.lower() == "case.json" and os.path.exists(case_path):
                    case_path = full
                elif name.lower() == "task.md" and os.path.exists(task_path):
                    task_path = full
                else:
                    materials.append(full)
    else:
        warnings.append("input_dir_missing:%s" % input_dir)
    materials.sort()
    return case_path, task_path, materials, warnings


def scan_case(case_path):
    """读取 case.json，提取 case_id 与 output_contract 键；失败给空摘要。"""
    summary = {"case_id": "unknown", "contract_keys": [], "title": "",
               "has_case": os.path.exists(case_path)}
    warnings = []
    data, errs = load_json(case_path, None)
    if errs:
        warnings.extend(errs)
        return summary, warnings
    if not isinstance(data, dict):
        warnings.append("case_not_object")
        return summary, warnings
    summary["case_id"] = str(data.get("case_id") or data.get("id") or "unknown")
    summary["title"] = str(data.get("title") or data.get("task_title") or "")
    contract = data.get("output_contract")
    if isinstance(contract, dict):
        # 稳定排序键，原样登记（未知键不删、不改名）
        summary["contract_keys"] = sorted(contract.keys())
        summary["_contract"] = contract
    else:
        summary["contract_keys"] = []
        summary["_contract"] = None
    return summary, warnings


def resolve_contract_value(contract, key):
    """回填 output_contract 字段：缺值给 null，列表键给 []。"""
    if not isinstance(contract, dict) or key not in contract:
        return None
    val = contract[key]
    if isinstance(val, list):
        return list(val)
    if isinstance(val, dict):
        return dict(val)
    return val


# --------------------------------------------------------------------------- #
# result.json 骨架
# --------------------------------------------------------------------------- #
def make_skeleton(summary, started_at):
    case_id = summary.get("case_id") or "unknown"
    contract = summary.get("_contract") or {}
    body = {
        "schema": SCHEMA_RESULT,
        "case_id": case_id,
        "status": "partial",
        "primary_outputs": [],
        "figures": [],
        "asset_mapping": {"path": "asset_mapping.json",
                          "schema": SCHEMA_ASSET, "assets": [], "stage_mapping": []},
        "style_config": {"path": "style_config.json", "schema": SCHEMA_STYLE},
        "plan": {"path": "plan.json", "schema": SCHEMA_PLAN},
        "figure_model": {"path": "figure_model.json", "schema": SCHEMA_MODEL},
        "evidence_map": [],
        "sources": [],
        "uncertainty": [],
        "pending_human": [],
        "errors": [],
        "degradations": [],
        "change_log": [{"time": started_at, "action": "scaffold",
                        "detail": "先落盘 partial 骨架；后续仅增量改进"}],
        "runtime": {"started_at": started_at, "case_keys": list(summary.get("contract_keys") or []),
                    "version": VERSION},
    }
    # 原样回填 output_contract 全部字段到顶层，未知键保留
    for key in summary.get("contract_keys") or []:
        body[key] = resolve_contract_value(contract, key)
    body["_contract_keys"] = list(summary.get("contract_keys") or [])
    return body


# --------------------------------------------------------------------------- #
# 模板：风格令牌 / 素材映射 / 图模型 / 计划
# --------------------------------------------------------------------------- #
def default_style():
    return {
        "schema": SCHEMA_STYLE,
        "palette": {
            "background": "#FFFFFF", "text": "#0F172A",
            "primary": "#2563EB", "secondary": "#F59E0B",
            "accent": "#10B981", "neutral": "#94A3B8",
            "stroke": "#334155",
        },
        "font": {"family": "sans-serif", "title_size": 20,
                 "label_size": 12, "legend_size": 10},
        "stroke": {"line_width": 1.6, "arrow_len": 14, "arrow_head": 7},
        "object_classes": {},
        "_note": ("每个 object class 只允许一套 {fill,stroke,shape,icon}；"
                  "系列图共享本文件，如需单图差异写 change_log"),
    }


def default_asset_mapping():
    return {
        "schema": SCHEMA_ASSET,
        "assets": [],
        "stage_mapping": [],
        "_note": "assets 登记给定素材；stage_mapping 登记图稿→素材 id 的覆盖关系",
    }


def default_figure_model():
    return {
        "schema": SCHEMA_MODEL,
        "figures": [],
        "_note": ("纯内容模型：对象/数量/关系/标签/版式方向 + evidence_ids；"
                  "不含任何视觉样式"),
    }


def default_plan():
    return {
        "schema": SCHEMA_PLAN,
        "style_block": "",
        "style_tokens": {"palette": [], "font": [], "stroke": []},
        "figures": [],
        "_note": ("生成计划：style_block 逐字相同，content_block 随图变化；"
                  "素材一律引用 asset_id"),
    }


# --------------------------------------------------------------------------- #
# SVG 渲染（确定性，纯内容模型 + 风格令牌）
# --------------------------------------------------------------------------- #
def _esc(s):
    return (str(s).replace("&", "&amp;").replace("<", "&lt;")
            .replace(">", "&gt;").replace('"', "&quot;"))


def _class_style(style, cls):
    oc = (style.get("object_classes") or {}).get(cls) or {}
    fill = oc.get("fill") or style.get("palette", {}).get("primary") or "#2563EB"
    stroke = oc.get("stroke") or style.get("palette", {}).get("stroke") or "#334155"
    shape = oc.get("shape") or "rect"
    return fill, stroke, shape


def _layout_positions(model, style):
    """水平/垂直排布对象组，返回每个 figure 的 (x,y,orientation)。"""
    out = []
    figures = model.get("figures") or []
    for fig in figures:
        objs = fig.get("objects") or []
        orient = (fig.get("preserve") or {}).get("orientation") or "horizontal"
        n = len(objs)
        positions = []
        gap = 150
        if n == 0:
            out.append({"figure_id": fig.get("figure_id", "?"), "orient": orient,
                        "positions": [], "size": (320, 220)})
            continue
        if orient == "vertical":
            width = 320
            height = max(220, n * gap)
            for i in range(n):
                positions.append((width / 2, 70 + i * gap))
        else:
            width = max(360, n * gap)
            height = 220
            for i in range(n):
                positions.append((70 + i * gap, height / 2))
        out.append({"figure_id": fig.get("figure_id", "?"), "orient": orient,
                    "positions": positions, "size": (width, height)})
    return out


def _render_figure(fig, layout, style, out_dir):
    fid = str(fig.get("figure_id") or "fig")
    width, height = layout["size"]
    palette = style.get("palette", {})
    font = style.get("font", {})
    bg = palette.get("background") or "#FFFFFF"
    text_color = palette.get("text") or "#0F172A"
    font_family = font.get("family") or "sans-serif"
    label_size = font.get("label_size") or 12
    title_size = font.get("title_size") or 20

    parts = ['<svg xmlns="http://www.w3.org/2000/svg" '
             'width="%d" height="%d" viewBox="0 0 %d %d">' % (width, height, width, height),
             '  <rect x="0" y="0" width="%d" height="%d" fill="%s"/>'
             % (width, height, _esc(bg))]
    title = fig.get("title") or fig.get("label") or fid
    parts.append('  <text x="16" y="%d" font-family="%s" font-size="%d" fill="%s" '
                 'data-object-id="title">%s</text>'
                 % (title_size + 8, _esc(font_family), title_size, _esc(text_color),
                    _esc(title)))

    objs = fig.get("objects") or []
    for idx, obj in enumerate(objs):
        x, y = layout["positions"][idx]
        cls = obj.get("class") or "node"
        label = obj.get("label") or obj.get("id") or ("obj%d" % idx)
        count = obj.get("count")
        fill, stroke, shape = _class_style(style, cls)
        ev = ",".join(obj.get("evidence_ids") or [])
        oid = obj.get("id") or ("n%d" % (idx + 1))
        parts.append('  <g data-object-id="%s" data-evidence-id="%s">'
                     % (_esc(oid), _esc(ev)))
        if shape == "circle":
            parts.append('    <circle cx="%d" cy="%d" r="26" fill="%s" stroke="%s" '
                         'stroke-width="%s"/>'
                         % (x, y, _esc(fill), _esc(stroke),
                            _esc(style.get("stroke", {}).get("line_width", 1.6))))
        else:
            parts.append('    <rect x="%d" y="%d" width="86" height="52" rx="8" '
                         'fill="%s" stroke="%s" stroke-width="%s"/>'
                         % (x - 43, y - 26, _esc(fill), _esc(stroke),
                            _esc(style.get("stroke", {}).get("line_width", 1.6))))
        parts.append('    <text x="%d" y="%d" text-anchor="middle" dominant-baseline="central" '
                     'font-family="%s" font-size="%d" fill="%s">%s</text>'
                     % (x, y, _esc(font_family), label_size, _esc(text_color), _esc(label)))
        if count is not None:
            parts.append('    <text x="%d" y="%d" text-anchor="middle" '
                         'font-family="%s" font-size="%d" fill="%s">×%s</text>'
                         % (x, y + label_size + 4, _esc(font_family), label_size - 2,
                            _esc(text_color), _esc(count)))
        parts.append('  </g>')

    # 关系箭头（from→to 指向对象组中心）
    rels = fig.get("relations") or []
    oid_index = {str(o.get("id")): i for i, o in enumerate(objs)}
    for rel in rels:
        a = oid_index.get(str(rel.get("from")))
        b = oid_index.get(str(rel.get("to")))
        if a is None or b is None or a >= len(layout["positions"]) or b >= len(layout["positions"]):
            continue
        x1, y1 = layout["positions"][a]
        x2, y2 = layout["positions"][b]
        lw = style.get("stroke", {}).get("line_width", 1.6)
        arrow_len = style.get("stroke", {}).get("arrow_len", 14)
        arrow_head = style.get("stroke", {}).get("arrow_head", 7)
        # 只画水平箭头（简单、确定性）
        if layout["orient"] == "horizontal":
            x1 += 43
            x2 -= 43
            if x2 <= x1:
                x1, x2 = x2, x1
            mid = (x1 + x2) / 2
            parts.append('  <line x1="%d" y1="%d" x2="%d" y2="%d" stroke="%s" '
                         'stroke-width="%s" data-relation="%s"/>'
                         % (x1, y1, x2 - arrow_head, y1, _esc(stroke), lw,
                            _esc(rel.get("type", "->"))))
            parts.append('  <polygon points="%d,%d %d,%d %d,%d" fill="%s"/>'
                         % (x2, y1, x2 - arrow_len, y1 - arrow_head / 2,
                            x2 - arrow_len, y1 + arrow_head / 2, _esc(stroke)))
            rlabel = rel.get("label")
            if rlabel:
                parts.append('  <text x="%d" y="%d" text-anchor="middle" font-family="%s" '
                             'font-size="%d" fill="%s">%s</text>'
                             % (mid, y1 - 12, _esc(font_family), label_size - 2,
                                _esc(text_color), _esc(rlabel)))
    parts.append('</svg>')
    svg = "\n".join(parts) + "\n"
    path = os.path.join(out_dir, "%s.svg" % fid)
    with open(path, "w", encoding="utf-8") as fh:
        fh.write(svg)
    return path


def render_svgs(model_path, style_path, out_dir):
    """figure_model + style_config → 分层可编辑 SVG（确定性）。"""
    os.makedirs(out_dir, exist_ok=True)
    model, errs = load_json(model_path, default_figure_model())
    if errs:
        return [], "; ".join(errs)
    style, errs2 = load_json(style_path, default_style())
    if errs2:
        return [], "; ".join(errs2)
    if not isinstance(model, dict) or not isinstance(style, dict):
        return [], "model_or_style_not_object"
    layouts = _layout_positions(model, style)
    produced = []
    for fig, layout in zip((model.get("figures") or []), layouts):
        path = _render_figure(fig, layout, style, out_dir)
        produced.append({"path": os.path.basename(path), "kind": "svg",
                         "figure_id": fig.get("figure_id", "?")})
    return produced, None


# --------------------------------------------------------------------------- #
# 机器化校验
# --------------------------------------------------------------------------- #
def _svg_wellformed(path):
    try:
        ET.parse(path)
        return True
    except (ET.ParseError, OSError):
        return False


def validate_model_vs_evidence(model, evidence):
    """校验 figure_model 的对象数量与 evidence_map 声明数量一致。"""
    errors = []
    warnings = []
    ev_by_id = {}
    for e in evidence:
        ev_by_id[str(e.get("id"))] = e
    for fig in (model.get("figures") or []):
        fid = fig.get("figure_id", "?")
        for obj in (fig.get("objects") or []):
            evids = obj.get("evidence_ids") or []
            for eid in evids:
                if str(eid) not in ev_by_id:
                    errors.append("model.%s obj %s refs missing evidence %s"
                                  % (fid, obj.get("id"), eid))
            want = obj.get("count")
            total = 0
            for eid in evids:
                ev = ev_by_id.get(str(eid), {})
                cnt = ev.get("count")
                if isinstance(cnt, (int, float)):
                    total += cnt
            if want is not None and total and want != total:
                warnings.append("model.%s obj %s count=%s != evidence total=%s"
                                % (fid, obj.get("id"), want, total))
    return errors, warnings


def validate_plan_references(plan, assets):
    """校验 plan 引用的 asset_id 均已登记。"""
    errors = []
    known = {str(a.get("asset_id")) for a in (assets.get("assets") or [])}
    for fig in (plan.get("figures") or []):
        for aid in (fig.get("asset_ids") or []):
            if str(aid) not in known:
                errors.append("plan.%s refs unknown asset %s"
                              % (fig.get("figure_id"), aid))
    return errors


def validate_style_block_identity(plan):
    """校验所有图的风格块逐字相同。"""
    style_blocks = set()
    for fig in (plan.get("figures") or []):
        sb = fig.get("style_block")
        if sb:
            style_blocks.add(sb)
    if len(style_blocks) > 1:
        return ["style_block not identical across figures (%d variants)"
                % len(style_blocks)]
    return []


def validate_result_dict(res, output_dir, contract_keys):
    """对内存中的 result 字典做契约与产物校验；返回 (errors, warnings)。"""
    errors, warnings = [], []
    if not isinstance(res, dict):
        return ["result_not_object"], []
    for key in ("case_id", "status"):
        if not res.get(key):
            errors.append("missing_%s" % key)
    for key in (contract_keys or []):
        if key not in res:
            errors.append("missing_contract_key:%s" % key)
    statuses = {"complete", "partial", "failed", "insufficient_evidence", "ok"}
    if res.get("status") not in statuses:
        warnings.append("unusual_status:%s" % res.get("status"))
    for po in (res.get("primary_outputs") or []):
        p = po.get("path") if isinstance(po, dict) else po
        if not p:
            continue
        full = os.path.join(output_dir, os.path.basename(p))
        if os.path.exists(full):
            if str(p).endswith(".svg") and not _svg_wellformed(full):
                errors.append("svg_not_parseable:%s" % p)
        else:
            errors.append("output_missing:%s" % p)
    for e in (res.get("evidence_map") or []):
        if not e.get("locator") or not e.get("quote"):
            errors.append("evidence_missing_locator_or_quote:%s" % e.get("id", "?"))
    return errors, warnings


def validate_result(result_path, output_dir, contract_keys):
    """从磁盘读 result.json 后校验；返回 (errors, warnings)。"""
    res, errs = load_json(result_path, None)
    if errs:
        return ["result_json:%s" % "; ".join(errs)], []
    return validate_result_dict(res, output_dir, contract_keys)


# --------------------------------------------------------------------------- #
# 合并收尾
# --------------------------------------------------------------------------- #
def _read_if(path):
    if path and os.path.exists(path):
        obj, errs = load_json(path, None)
        return obj if isinstance(obj, dict) else {}, errs
    return {}, []


def finalize_result(result_path, evidence_path, assets_path, style_path,
                    model_path, plan_path, out_dir):
    res, errs = load_json(result_path, None)
    if errs:
        return None, "; ".join(errs)
    if not isinstance(res, dict):
        return None, "result_not_object"

    evidence, e_errs = _read_if(evidence_path)
    assets, a_errs = _read_if(assets_path)
    style, s_errs = _read_if(style_path)
    model, m_errs = _read_if(model_path)
    plan, p_errs = _read_if(plan_path)

    res["evidence_map"] = evidence.get("evidence_map") or evidence.get("items") or []
    res["asset_mapping"] = {"path": "asset_mapping.json", "schema": SCHEMA_ASSET,
                            "assets": assets.get("assets") or [],
                            "stage_mapping": assets.get("stage_mapping") or []}
    res["style_config"] = {"path": "style_config.json", "schema": SCHEMA_STYLE}
    res["figure_model"] = {"path": "figure_model.json", "schema": SCHEMA_MODEL}
    res["plan"] = {"path": "plan.json", "schema": SCHEMA_PLAN}
    res.setdefault("sources", [])
    res.setdefault("uncertainty", [])
    res.setdefault("pending_human", [])
    res.setdefault("errors", [])
    res.setdefault("degradations", [])
    res.setdefault("change_log", [])

    # 从 model 推导 figures 列表
    figures = []
    for fig in (model.get("figures") or []):
        figures.append({"figure_id": fig.get("figure_id", "?"),
                        "source_ref": fig.get("source_ref")})
    if figures:
        res["figures"] = figures

    # 机器化校验模型↔证据、计划↔素材、风格块同一性
    v_errors = []
    me, mw = validate_model_vs_evidence(model, evidence.get("evidence_map") or [])
    v_errors.extend(me)
    pe = validate_plan_references(plan, assets)
    v_errors.extend(pe)
    sb = validate_style_block_identity(plan)
    v_errors.extend(sb)

    # 校验产物（直接校验内存中已合并的字典，而非磁盘旧文件）
    ckeys = res.get("_contract_keys") or []
    ve, vw = validate_result_dict(res, out_dir, ckeys)
    v_errors.extend(ve)
    res["_validation"] = {"errors": v_errors,
                          "warnings": vw + mw + e_errs + a_errs + s_errs + m_errs + p_errs}

    # 状态判定：产物齐全且校验通过才 complete
    if v_errors:
        res["status"] = "partial"
    else:
        res["status"] = "complete" if (res.get("primary_outputs") and figures) else "partial"
    res["change_log"].append({"time": now_iso(), "action": "finalize",
                              "detail": "validation_errors=%d" % len(v_errors)})
    write_json(result_path, res)
    return res, None
