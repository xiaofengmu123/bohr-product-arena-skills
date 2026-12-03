#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""core_impl.py — series-figure-unifier 的核心实现。

纯 Python 标准库。职责：
  1) 输入发现与容错解析（utf-8-sig、坏 JSON、超限跳过）
  2) output_contract 原样回填与结果骨架
  3) 抽取摘要（case.json/task.md/材料/图像清单）
  4) style_spec -> 生图提示词组装
  5) result.json 契约与产物校验
  6) evidence_map / asset_mapping / style_config 合并
"""
import json
import os
import time

# 材料文件大小上限（字节），超限跳过并记录
MAX_MATERIAL_BYTES = 2 * 1024 * 1024

IMAGE_EXTS = {".png", ".jpg", ".jpeg", ".webp", ".gif", ".svg"}
TEXT_EXTS = {".json", ".md", ".txt", ".csv", ".yaml", ".yml"}
PDF_EXTS = {".pdf"}

EVIDENCE_KINDS = {
    "object", "asset_mapping", "style_rule", "content_preserve",
    "composition", "constraint",
}
EVIDENCE_STATUSES = {
    "confirmed", "inferred", "pending_human", "conflict", "not_reported",
}


def now_iso():
    ts = time.time()
    lt = time.localtime(ts)
    offset = -time.altzone if lt.tm_isdst else -time.timezone
    sign = "+" if offset >= 0 else "-"
    offset = abs(offset)
    hh, rem = divmod(offset, 3600)
    mm = rem // 60
    return "%s%s%02d:%02d" % (time.strftime("%Y-%m-%dT%H:%M:%S", lt), sign, hh, mm)


def save_json(path, obj):
    tmp = path + ".tmp"
    with open(tmp, "w", encoding="utf-8") as f:
        json.dump(obj, f, ensure_ascii=False, indent=2)
    os.replace(tmp, path)
    return path


def load_json(path):
    """返回解析后的对象；失败返回 None（不抛异常）。"""
    if not os.path.isfile(path):
        return None
    try:
        with open(path, "r", encoding="utf-8-sig") as f:
            return json.load(f)
    except Exception:
        try:
            with open(path, "r", encoding="utf-8", errors="replace") as f:
                return json.load(f)
        except Exception:
            return None


def read_text(path, limit_chars=200000):
    """按 utf-8-sig 优先、errors=replace 兜底读取文本。"""
    try:
        with open(path, "r", encoding="utf-8-sig") as f:
            return f.read(limit_chars)
    except Exception:
        with open(path, "r", encoding="utf-8", errors="replace") as f:
            return f.read(limit_chars)


def _rel(path, base):
    try:
        return os.path.relpath(path, base)
    except Exception:
        return path


def discover_inputs(input_dir):
    """扫描输入目录，返回 (case_path, task_path, materials, warnings)。"""
    warnings = []
    case_path = os.path.join(input_dir, "case.json")
    task_path = os.path.join(input_dir, "task.md")
    if not os.path.isfile(case_path):
        case_path = None
        warnings.append("未找到 /input/case.json")
    if not os.path.isfile(task_path):
        task_path = None
        warnings.append("未找到 /input/task.md")
    materials = []
    if os.path.isdir(input_dir):
        for root, _dirs, files in os.walk(input_dir):
            for name in sorted(files):
                p = os.path.join(root, name)
                if p in (case_path, task_path):
                    continue
                if name.startswith("."):
                    continue
                try:
                    size = os.path.getsize(p)
                except OSError:
                    warnings.append("无法读取大小: %s" % p)
                    continue
                if size > MAX_MATERIAL_BYTES:
                    warnings.append("超限跳过(>2MB): %s" % name)
                    continue
                materials.append(p)
    return case_path, task_path, materials, warnings


def _find_output_contract(obj, _depth=0):
    """在 case.json 中寻找 output_contract，返回其值（dict/list/其他）或 None。"""
    if _depth > 4 or obj is None:
        return None
    if isinstance(obj, dict):
        for k, v in obj.items():
            if k == "output_contract":
                return v
            found = _find_output_contract(v, _depth + 1)
            if found is not None:
                return found
    elif isinstance(obj, list):
        for item in obj:
            found = _find_output_contract(item, _depth + 1)
            if found is not None:
                return found
    return None


def _contract_keys(contract):
    """从 output_contract 推导必需字段名列表。"""
    keys = []
    if isinstance(contract, dict):
        for k in contract.keys():
            keys.append(str(k))
    elif isinstance(contract, list):
        for item in contract:
            if isinstance(item, str):
                keys.append(item)
            elif isinstance(item, dict) and "name" in item:
                keys.append(str(item["name"]))
            elif isinstance(item, dict) and "key" in item:
                keys.append(str(item["key"]))
    return keys


def scan_cases_and_tasks(case_path, task_path):
    """解析 case.json 与 task.md，返回摘要字典。"""
    summary = {"case_id": "unknown", "case_keys": [], "output_contract": {},
               "task_lines": 0, "warnings": []}
    case_obj = load_json(case_path) if case_path else None
    if isinstance(case_obj, dict):
        summary["case_keys"] = sorted(case_obj.keys())
        for key in ("case_id", "caseId", "id"):
            if isinstance(case_obj.get(key), str) and case_obj.get(key):
                summary["case_id"] = case_obj[key]
                break
        contract = _find_output_contract(case_obj)
        if contract is not None:
            summary["output_contract"] = contract
            summary["contract_keys"] = _contract_keys(contract)
    else:
        summary["warnings"].append("case.json 缺失或不可解析")
    if task_path and os.path.isfile(task_path):
        try:
            text = read_text(task_path)
            summary["task_lines"] = len(text.splitlines())
        except Exception:
            summary["warnings"].append("task.md 读取失败")
    return summary


def make_skeleton(summary, started_at):
    """构造合法 partial 结果，回填 output_contract 字段与标准字段。"""
    res = {
        "case_id": summary.get("case_id", "unknown"),
        "status": "partial",
        "figures": [],
        "asset_mapping": [],
        "style_config": {},
        "primary_outputs": [],
        "provenance": [],
        "evidence_map": [],
        "sources": [],
        "uncertainty": [],
        "pending_human": [],
        "errors": [],
        "degradations": [],
        "change_log": [{
            "time": started_at, "action": "scaffold",
            "detail": "已落盘 partial 结果骨架",
        }],
        "runtime": {"started_at": started_at, "case_keys": summary.get("case_keys", [])},
    }
    # 原样回填 output_contract 要求的字段（未知键不改名不删除）
    for key in summary.get("contract_keys", []):
        res.setdefault(key, None)
    return res


def list_material_meta(materials, input_dir):
    out = []
    for m in materials:
        meta = {
            "path": m,
            "rel": _rel(m, input_dir),
            "bytes": os.path.getsize(m),
            "ext": os.path.splitext(m)[1].lower(),
        }
        out.append(meta)
    return out


def build_extraction_report(case_path, task_path, materials, input_dir, summary,
                            warnings):
    report = {
        "case": summary,
        "task_md": [],
        "case_json_keys": summary.get("case_keys", []),
        "materials": list_material_meta(materials, input_dir),
        "images": [],
        "pdfs": [],
        "warnings": warnings,
    }
    if task_path and os.path.isfile(task_path):
        try:
            for i, line in enumerate(read_text(task_path).splitlines(), 1):
                if line.strip():
                    report["task_md"].append({"line": i, "text": line})
        except Exception:
            report["warnings"].append("task.md 无法读取")
    for m in materials:
        ext = os.path.splitext(m)[1].lower()
        if ext in IMAGE_EXTS:
            report["images"].append({"path": m, "rel": _rel(m, input_dir)})
        elif ext in PDF_EXTS:
            report["pdfs"].append({"path": m, "rel": _rel(m, input_dir)})
    return report


# --------------------------------------------------------------------------
# style_spec -> prompt 组装
# --------------------------------------------------------------------------
def _style_tokens(spec):
    """从 style_spec 生成全局样式 token 文本。"""
    toks = []
    style = spec.get("style", {})
    palette = style.get("palette", [])
    if palette:
        toks.append("统一调色板: %s" % ", ".join(str(x) for x in palette))
    font = style.get("font")
    if font:
        toks.append("统一字体: %s" % font)
    icon = style.get("icon_style")
    if icon:
        toks.append("统一图标风格: %s" % icon)
    render = style.get("rendering")
    if render:
        toks.append("统一画法: %s" % render)
    objects = spec.get("objects", {})
    if objects:
        toks.append("对象画法规则:")
        for oid, o in objects.items():
            label = o.get("label", oid) if isinstance(o, dict) else str(o)
            rule = o.get("rendering", "") if isinstance(o, dict) else ""
            toks.append("  - %s: %s%s" % (oid, label,
                                          ("，画法: %s" % rule) if rule else ""))
    return "\n".join(toks)


def build_prompts(spec):
    """为 style_spec 中每个 figure 组装统一 prompt，返回 {"figures":[...]}。"""
    figures = spec.get("figures", [])
    style_block = _style_tokens(spec)
    prompts = {"style_block": style_block, "figures": []}
    if isinstance(figures, dict):
        figures = [figures]
    for fig in figures:
        if not isinstance(fig, dict):
            continue
        fid = fig.get("id", "figure")
        parts = []
        parts.append("生成一张科研插图，必须遵循以下统一风格规范：")
        if style_block:
            parts.append(style_block)
        if fig.get("caption") or fig.get("description"):
            parts.append("图稿内容: %s" % (fig.get("caption") or fig.get("description")))
        objs = fig.get("objects", [])
        if objs:
            parts.append("本图必须包含且仅包含以下对象（数量与含义不得增减）：%s"
                         % json.dumps(objs, ensure_ascii=False))
        preserve = fig.get("preserve", [])
        if preserve:
            parts.append("必须原样保留的科学内容: %s" % json.dumps(preserve, ensure_ascii=False))
        if fig.get("layout"):
            parts.append("布局方向与层级: %s" % json.dumps(fig.get("layout"),
                                                           ensure_ascii=False))
        if fig.get("reference_image"):
            parts.append("以参考图为底稿重绘并统一风格（保留其内容与布局），参考图: %s"
                         % fig["reference_image"])
        prompts["figures"].append({"id": fid, "prompt": "\n".join(parts),
                                   "reference_image": fig.get("reference_image")})
    return prompts


# --------------------------------------------------------------------------
# 校验
# --------------------------------------------------------------------------
def _validate_evidence(res, errors, warnings):
    evs = res.get("evidence_map", [])
    if not isinstance(evs, list):
        errors.append("evidence_map 必须是数组")
        return
    if not evs:
        warnings.append("evidence_map 为空；若材料不足请在 uncertainty 说明")
        return
    seen = set()
    for i, ev in enumerate(evs):
        if not isinstance(ev, dict):
            errors.append("evidence_map[%d] 非对象" % i)
            continue
        eid = ev.get("id")
        if not eid:
            errors.append("evidence_map[%d] 缺 id" % i)
        elif eid in seen:
            errors.append("evidence_map 中 id 重复: %s" % eid)
        else:
            seen.add(eid)
        if not ev.get("locator"):
            errors.append("evidence %s 缺 locator" % (eid or i))
        if not ev.get("quote"):
            errors.append("evidence %s 缺 quote（逐字原文）" % (eid or i))
        kind = ev.get("claim_kind")
        if kind and kind not in EVIDENCE_KINDS:
            warnings.append("evidence %s 的 claim_kind 不在枚举内: %s" % (eid or i, kind))
        status = ev.get("status")
        if status and status not in EVIDENCE_STATUSES:
            warnings.append("evidence %s 的 status 不在枚举内: %s" % (eid or i, status))


def _validate_asset_mapping(res, errors):
    am = res.get("asset_mapping", [])
    if not isinstance(am, list):
        errors.append("asset_mapping 必须是数组")
        return
    for i, m in enumerate(am):
        if not isinstance(m, dict):
            errors.append("asset_mapping[%d] 非对象" % i)
            continue
        if not m.get("object_id"):
            errors.append("asset_mapping[%d] 缺 object_id" % i)
        if not m.get("asset_ref") and not m.get("asset_path"):
            errors.append("asset_mapping[%d] 缺 asset_ref/asset_path" % i)


def validate_result(result_path, output_dir):
    errors, warnings = [], []
    if not os.path.isfile(result_path):
        return ["result.json 不存在: %s" % result_path], []
    res = load_json(result_path)
    if not isinstance(res, dict):
        return ["result.json 不可解析"], []
    if not res.get("case_id"):
        errors.append("result.json 缺 case_id")
    if not res.get("status"):
        errors.append("result.json 缺 status")
    _validate_evidence(res, errors, warnings)
    _validate_asset_mapping(res, errors)
    # 校验 figures 文件实际存在
    figures = res.get("figures", [])
    for f in figures:
        if not isinstance(f, dict):
            errors.append("figures 中存在非对象项")
            continue
        p = f.get("path")
        if not p:
            errors.append("figure 缺 path")
            continue
        abspath = p if os.path.isabs(p) else os.path.join(output_dir, p)
        if not os.path.isfile(abspath):
            errors.append("figure 文件不存在: %s" % p)
    # style_config 引用
    sc = res.get("style_config", {})
    if isinstance(sc, dict) and sc.get("path"):
        sp = sc["path"]
        abspath = sp if os.path.isabs(sp) else os.path.join(output_dir, sp)
        if not os.path.isfile(abspath):
            errors.append("style_spec 文件不存在: %s" % sp)
    return errors, warnings


# --------------------------------------------------------------------------
# 合并
# --------------------------------------------------------------------------
def merge_result(result_path, spec_path, evidence_path, output_dir):
    res = load_json(result_path) or {}
    spec = load_json(spec_path) or {}
    evidence = load_json(evidence_path) or []
    if isinstance(evidence, dict):
        evidence = evidence.get("items", evidence.get("evidence_map", []))
    if isinstance(spec, dict):
        spec_rel = "style_spec.json"
        # 把可复用配置作为交付物落到 output_dir，供下游直接复用
        if os.path.exists(spec_path):
            try:
                dst = os.path.join(output_dir, "style_spec.json")
                if os.path.abspath(spec_path) != os.path.abspath(dst):
                    save_json(dst, spec)
                spec_rel = os.path.basename(dst)
            except Exception:
                spec_rel = os.path.relpath(spec_path, output_dir)
        res["style_config"] = {
            "path": spec_rel,
            "schema_version": spec.get("schema_version", "1.0.0"),
            "summary": spec.get("style", {}).get("summary", {}),
        }
        am = spec.get("asset_mapping", [])
        if am:
            res["asset_mapping"] = am
        res.setdefault("provenance", [])
        for oid, o in spec.get("objects", {}).items():
            if isinstance(o, dict):
                res["provenance"].append({
                    "element": oid, "kind": "object",
                    "source_ref": o.get("source_ref", ""),
                    "mapping": "label=%s" % o.get("label", oid),
                    "version": "v1", "confirmed": True,
                })
    if evidence:
        res["evidence_map"] = evidence
    res["status"] = res.get("status", "partial")
    save_json(result_path, res)
    return res
