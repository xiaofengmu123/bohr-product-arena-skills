#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""core_impl.py — 讨论起草 Skill（防冗余防御性表达）的共享实现（纯标准库）。

本模块不生成科研正文，只提供可复核的工程支撑：

  1. 输入发现与 result.json 骨架落盘（先落盘 partial，再增量改进）；
  2. 材料索引与证据状态分级模板（每条 claim 必须带 locator + 逐字 quote）；
  3. 证据溯源校验：[S:claim_id] / [C:key] 标记 ↔ 材料索引的悬空与缺 trace 检查；
  4. 防御性表达扫描（函数级候选，非禁词）＋ 字数/文体范围 ＋ 溯源一致性；
  5. 收口：去除内部标记、合并报告、按完成度诚实提升 status；
  6. 最小夹具自检（空输入 / 坏 JSON / 缺输入 均不崩溃且状态诚实）。

所有路径以命令行参数传入；默认值对应 Harness 的 /input、/app/output、/app/work。
"""
from __future__ import annotations

import json
import os
import re
import sys
import time
import traceback

DEFAULT_INPUT = "/input"
DEFAULT_OUTPUT = "/app/output"
DEFAULT_WORK = "/app/work"
MAX_FILE_BYTES = 2 * 1024 * 1024  # 单材料文件 2MB 上限

# ---------------------------------------------------------------------------
# 证据状态分级（核心机制）：材料中的每一条论断只能取其一。
# 只有 finding / negative_result / design_boundary / real_limitation 可作为
# “已发生的事实”写进讨论正文；inference 需按证据强度措辞；unverified_question
# 与 future_recommendation 不得写成研究缺陷；conflict/missing 显式标注。
# ---------------------------------------------------------------------------
CLAIM_STATUSES = {
    "finding",              # 研究事实：研究记录中被观测/计算到的结果
    "inference",            # 推断：由结果支撑的解释，但非直接测量
    "unverified_question",  # 待核实问题：提纲提出、材料尚未证实
    "future_recommendation",# 未来建议：明确的下一步，属展望而非缺陷
    "design_boundary",      # 设计边界：对象/人群/条件/纳入排除等设定
    "negative_result",      # 阴性结果：被真实测量到的空/阴性/无显著
    "real_limitation",      # 真实限制：材料中明确报告的限制（样本量等）
    "conflict",             # 冲突：多来源不一致
    "missing",              # 缺失：要求出现但材料中不存在
}

S_MARK = re.compile(r"\[S:([A-Za-z0-9_.\-]+)\]")
C_MARK = re.compile(r"\[C:([A-Za-z0-9_.\-]+)\]")

# ---------------------------------------------------------------------------
# 防御性表达线索（函数级候选，绝不按禁词硬删）。
# 每个线索对应一个“待判断函数”的动作，最终由 Agent 按 §必要限定判定保留或改写。
# ---------------------------------------------------------------------------
DEFENSIVE_CUES = [
    ("apology", re.compile(r"遗憾|不幸的是|美中不足|差强人意|仅为|仅达到|仅有|只有|尚不|尚属|不尽如人意"), "judge_function"),
    ("apologetic_opening", re.compile(r"虽然本文[^。；。]*?(有限|不足|缺陷)|尽管本研究[^。；。]*?(有限|局限|不足)|本文尚有[^。；。]*(不足|缺陷|局限)|本研究[^。；。]{0,12}(仍|尚)[^。；。]*(不足|有限)"), "judge_function"),
    ("stacked_hedge", re.compile(r"可能或许|可能在一定程度上|或许可能|大概也许|似乎可能|潜在的可能|可能大致|也许可能"), "judge_function"),
    ("claim_negation", re.compile(r"不声称|并未试图|并不意味着|不能排除|不旨在|无意于|不是要|本文没有证明|本研究不试图|尚不能证实"), "judge_function"),
    ("reflexive_contrast", re.compile(r"与其说[^。；。]*不如说|并非[^。；。]*而是|不是[^。；。]*而是"), "judge_function"),
    ("self_grade", re.compile(r"尚可|仍然有限|仍有不足|仍显不足|不够充分|效果有限|存在严重不足|仍有较大差距|仍较薄弱"), "judge_function"),
    ("stacked_scope", re.compile(r"在所有情况下|任何情况下|无论如何|无一例外地"), "judge_function"),
]

# 必要限定关键词：命中时提示“保留并写明必要性”，不作删除建议。
NECESSARY_QUALIFIERS = re.compile(
    r"仅限|限定于|在本[^。；。]*条件下|样本量|单中心|未干预|观察性|横断面|未验证|未测量|"
    r"未报告|未能检测|未观察|未发现|阴性|无显著|未控制|设计边界|纳入标准|排除标准|"
    r"适用范围|前瞻性|回顾性|盲法|随机化|随访"
)

# 元数据键（读取 case.json 时不当作案例材料）
META_KEYS = {
    "id", "case_id", "challenge_id", "armiId", "attempts", "benchmarkId", "title",
    "title_zh", "scoring", "output_contract", "resources", "content", "content_gated",
    "datasets", "difficulty", "disc", "figureData", "figures", "hackathon",
    "hackathonSeasonId", "hasContent", "origin", "reviewStatus", "status",
    "submittedBy", "tags", "visibility", "roundEndAt", "roundId", "roundSeq",
    "roundStartAt", "stars", "grader_name", "strategy", "score_range",
    "expected_metrics", "formula_summary", "protocol_url", "task_id",
}


# ---------------------------------------------------------------------------
# 基础 IO（容错 utf-8-sig，BOM / 坏编码 / 坏 JSON 不崩溃）
# ---------------------------------------------------------------------------
def _now() -> str:
    return time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime())


def _ensure_dir(path: str) -> str | None:
    try:
        os.makedirs(path, exist_ok=True)
        return None
    except OSError as exc:
        return f"无法创建目录 {path}: {exc}"


def _read_text(path: str):
    """返回 (text | None, error | None)。"""
    try:
        if not os.path.isfile(path):
            return None, f"文件不存在: {path}"
        if os.path.getsize(path) > MAX_FILE_BYTES:
            return None, f"文件超过 {MAX_FILE_BYTES} 字节上限: {path}"
        with open(path, "r", encoding="utf-8-sig", errors="replace") as fh:
            return fh.read(), None
    except OSError as exc:
        return None, f"读取失败 {path}: {exc}"


def _read_json(path: str):
    """返回 (obj | None, error | None)。坏 JSON 返回 None + 错误描述。"""
    text, err = _read_text(path)
    if err:
        return None, err
    try:
        return json.loads(text), None
    except (json.JSONDecodeError, ValueError) as exc:
        return None, f"坏 JSON {path}: {exc}"


def _write_text(path: str, text: str) -> str | None:
    try:
        _ensure_dir(os.path.dirname(path))
        with open(path, "w", encoding="utf-8", newline="\n") as fh:
            fh.write(text)
        return None
    except OSError as exc:
        return f"写入失败 {path}: {exc}"


def _write_json(path: str, obj) -> str | None:
    return _write_text(path, json.dumps(obj, ensure_ascii=False, indent=2))


def _log_change(result: dict, step: str, note: str) -> None:
    result.setdefault("change_log", []).append({"ts": _now(), "step": step, "note": note})


# ---------------------------------------------------------------------------
# 输入发现（不假设固定文件名；case.json / input.json / task.md 均可识别）
# ---------------------------------------------------------------------------
def discover_inputs(input_dir: str) -> dict:
    out = {
        "case_path": None, "case_error": None, "case_obj": None,
        "task_path": None, "task_error": None, "task_text": None,
        "materials": [], "has_case": False, "has_task": False, "empty": True,
    }
    if not os.path.isdir(input_dir):
        out["case_error"] = f"输入目录不存在: {input_dir}"
        return out

    for root, _dirs, files in os.walk(input_dir):
        for name in files:
            full = os.path.join(root, name)
            rel = os.path.relpath(full, input_dir)
            base = name.lower()
            try:
                size = os.path.getsize(full)
            except OSError:
                size = -1
            if base in ("case.json", "input.json") and out["case_path"] is None:
                out["case_path"] = full
                out["has_case"] = True
                obj, err = _read_json(full)
                if err:
                    out["case_error"] = err
                else:
                    out["case_obj"] = obj
                continue
            if base == "task.md" and out["task_path"] is None:
                out["task_path"] = full
                out["has_task"] = True
                text, err = _read_text(full)
                if err:
                    out["task_error"] = err
                else:
                    out["task_text"] = text
                continue
            # 其余文件视为材料（超限标记 skipped）
            if size < 0:
                out["materials"].append({"path": rel, "abs": full, "size": size,
                                         "status": "unreadable", "note": "无法读取大小"})
            elif size > MAX_FILE_BYTES:
                out["materials"].append({"path": rel, "abs": full, "size": size,
                                         "status": "skipped", "note": f"超过 {MAX_FILE_BYTES} 字节"})
            else:
                out["materials"].append({"path": rel, "abs": full, "size": size,
                                         "status": "ok"})
    if out["case_obj"] is not None:
        for item in _extract_embedded_materials(out["case_obj"]):
            out["materials"].append(item)
    out["empty"] = (not out["has_case"] and not out["has_task"] and not out["materials"])
    return out


def _extract_embedded_materials(obj, prefix: str = "case.json", depth: int = 0) -> list:
    """从 case.json 内嵌文本字段提取案例材料（研究记录/提纲/要求等）。"""
    found: list = []
    if depth > 3:
        return found
    if isinstance(obj, dict):
        for key, value in obj.items():
            if key in META_KEYS:
                continue
            loc = f"{prefix}#{key}"
            found.extend(_extract_embedded_materials(value, loc, depth + 1))
    elif isinstance(obj, list):
        for i, value in enumerate(obj):
            loc = f"{prefix}[{i}]"
            found.extend(_extract_embedded_materials(value, loc, depth + 1))
    elif isinstance(obj, str):
        stripped = obj.strip()
        if len(stripped) >= 20:
            found.append({"path": prefix, "locator": prefix, "abs": None,
                          "size": len(stripped), "status": "ok",
                          "inline": True, "text": stripped})
    return found


def _extract_contract(case_obj) -> tuple[list, dict]:
    """output_contract 支持 dict / list / list-of-dict / 缺省 四种形态。"""
    fields: list = []
    defaults: dict = {}
    if not isinstance(case_obj, dict):
        case_obj = {}
    oc = case_obj.get("output_contract")
    if isinstance(oc, dict):
        for key, value in oc.items():
            if key not in fields:
                fields.append(key)
            if isinstance(value, dict):
                if "default" in value:
                    defaults[key] = value["default"]
                elif any(k in value for k in ("type", "description", "title", "required")):
                    defaults[key] = None  # schema 描述型字段，缺省 null
                else:
                    defaults[key] = value  # 默认值本身
            else:
                defaults[key] = value
    elif isinstance(oc, list):
        for item in oc:
            if isinstance(item, str) and item not in fields:
                fields.append(item)
            elif isinstance(item, dict) and item.get("name") and item["name"] not in fields:
                fields.append(item["name"])
                defaults[item["name"]] = item.get("default")
    if not fields:
        fields = ["deliverable", "fact_source_map", "version_limits"]
    return fields, defaults


STYLE_KEYS = {"style", "文体", "genre", "register", "tone", "voice", "写作风格", "语言风格"}
WORD_RANGE_KEYS = {"word_range", "字数", "字数范围", "范围", "range", "length", "word_count", "字数要求"}
WORD_UNIT_KEYS = {"unit", "单位", "字数单位"}


def _detect_contract_hints(case_obj) -> dict:
    """从 case.json 常见键名自动提取文体/字数范围，写进 contract_meta（Agent 可覆盖）。"""
    hints = {"style": None, "word_unit": None, "word_min": None, "word_max": None}
    if not isinstance(case_obj, dict):
        return hints

    def _look(d):
        if not isinstance(d, dict):
            return
        for k, v in d.items():
            if k in STYLE_KEYS and isinstance(v, str) and hints["style"] is None:
                hints["style"] = v
            if k in WORD_RANGE_KEYS:
                _parse_range(v)
            if isinstance(v, dict):
                _look(v)
            elif isinstance(v, list):
                for item in v:
                    if isinstance(item, dict):
                        _look(item)

    def _parse_range(v):
        if isinstance(v, dict):
            for kk, vv in v.items():
                if kk in ("min", "最小") and isinstance(vv, int):
                    hints["word_min"] = vv
                if kk in ("max", "最大") and isinstance(vv, int):
                    hints["word_max"] = vv
                if kk in WORD_UNIT_KEYS and isinstance(vv, str):
                    hints["word_unit"] = vv
        elif isinstance(v, (list, tuple)) and len(v) >= 2:
            try:
                hints["word_min"] = int(v[0])
                hints["word_max"] = int(v[1])
            except (TypeError, ValueError):
                pass
        elif isinstance(v, int):
            hints["word_max"] = v

    _look(case_obj)
    # 排除无意义的范围（min>max）
    if hints["word_min"] is not None and hints["word_max"] is not None and hints["word_min"] > hints["word_max"]:
        hints["word_min"], hints["word_max"] = hints["word_max"], hints["word_min"]
    return hints


# ---------------------------------------------------------------------------
# 防御性表达扫描（函数级候选 + 段落开头弱起检查）
# ---------------------------------------------------------------------------
def scan_defensive(text: str) -> dict:
    lines = text.splitlines()
    hits = []
    for idx, line in enumerate(lines, 1):
        for category, pattern, action in DEFENSIVE_CUES:
            for match in pattern.finditer(line):
                hits.append({
                    "line": idx, "category": category, "action": action,
                    "cue": match.group(0),
                    "context": line.strip()[:160],
                })
    weak_openings = []
    paragraphs = [p.strip() for p in re.split(r"\n\s*\n", text) if p.strip()]
    weak_categories = {"apology", "apologetic_opening", "claim_negation", "self_grade"}
    for pno, para in enumerate(paragraphs, 1):
        first = para.split("\n")[0][:200]
        for category, pattern, _action in DEFENSIVE_CUES:
            if category in weak_categories and pattern.search(first):
                weak_openings.append({"paragraph": pno, "category": category,
                                      "context": first[:160]})
                break
    preserve = []
    for idx, line in enumerate(lines, 1):
        if NECESSARY_QUALIFIERS.search(line):
            preserve.append({"line": idx, "context": line.strip()[:160]})
    return {"hits": hits, "weak_openings": weak_openings,
            "necessary_qualifier_lines": preserve}


def _count_cjk(text: str) -> int:
    n = 0
    for ch in text:
        o = ord(ch)
        if 0x4E00 <= o <= 0x9FFF or 0x3400 <= o <= 0x4DBF or 0xF900 <= o <= 0xFAFF:
            n += 1
    return n


def word_stats(text: str, meta: dict) -> dict:
    cjk = _count_cjk(text)
    tokens = len(re.findall(r"\S+", text))
    chars = len(re.sub(r"\s", "", text))
    unit = (meta or {}).get("word_unit") or ("cjk_chars" if cjk >= tokens else "words")
    lo = (meta or {}).get("word_min")
    hi = (meta or {}).get("word_max")
    value = cjk if unit == "cjk_chars" else tokens
    if lo is None and hi is None:
        in_range = "unknown"
    else:
        in_range = True
        if lo is not None and value < lo:
            in_range = False
        if hi is not None and value > hi:
            in_range = False
    return {"unit": unit, "value": value, "chars": chars, "cjk_chars": cjk,
            "tokens": tokens, "word_min": lo, "word_max": hi, "in_range": in_range}


# ---------------------------------------------------------------------------
# Step 0：骨架落盘（前 3 分钟必做）
# ---------------------------------------------------------------------------
def bootstrap_result(input_dir: str, output_dir: str, work_dir: str) -> dict:
    _ensure_dir(output_dir)
    _ensure_dir(work_dir)
    ts = _now()
    disc = discover_inputs(input_dir)
    case_id = None
    status = "partial"
    errors: list = []
    degradations: list = []

    if disc["case_error"]:
        errors.append(disc["case_error"])
    if disc["task_error"]:
        errors.append(disc["task_error"])

    case_obj = disc["case_obj"]
    if case_obj is None:
        if disc["has_case"]:
            status = "input_error"
            errors.append("case.json 不可读或坏 JSON：" + (disc["case_error"] or "未知错误"))
        elif disc["has_task"] or disc["materials"]:
            status = "input_error"
            degradations.append("缺少必需输入 case.json（仅存在其他文件）")
        else:
            status = "insufficient_evidence"
            degradations.append("输入为空或材料不足")
    else:
        if isinstance(case_obj, dict):
            case_id = case_obj.get("id") or case_obj.get("case_id")
        else:
            errors.append("case.json 顶层不是对象")
            status = "input_error"

    if not case_id and disc["case_path"]:
        case_id = os.path.splitext(os.path.basename(disc["case_path"]))[0]
    if not case_id:
        case_id = os.path.basename(input_dir.rstrip("/\\")) or "unknown"

    fields, defaults = _extract_contract(case_obj)
    hints = _detect_contract_hints(case_obj)
    contract_meta = {
        "case_id": case_id,
        "output_contract_fields": fields,
        "output_contract_defaults": defaults,
        "style": hints["style"],
        "word_unit": hints["word_unit"],
        "word_min": hints["word_min"],
        "word_max": hints["word_max"],
        "deliverable_file": "discussion.md",
        "materials_count": len(disc["materials"]),
    }

    result = {
        "case_id": case_id,
        "status": status,
        "sources": [],
        "uncertainty": [],
        "pending_human": [],
        "change_log": [],
        "errors": errors,
        "degradations": degradations,
        "runtime": {"start_ts": ts, "end_ts": None, "requests_estimate": 0},
    }
    for field in fields:
        result.setdefault(field, defaults.get(field))
    _log_change(result, "init", f"骨架落盘：状态={status}，材料数={len(disc['materials'])}")

    index = {
        "case_id": case_id,
        "materials": disc["materials"],
        "claims": [],
        "citations": [],
        "conflicts": [],
        "gaps": [],
        "contract": contract_meta,
    }

    write_errors = []
    for path, obj in ((os.path.join(work_dir, "material_index.json"), index),
                      (os.path.join(work_dir, "contract_meta.json"), contract_meta),
                      (os.path.join(output_dir, "result.json"), result)):
        err = _write_json(path, obj)
        if err:
            write_errors.append(err)
    return {
        "case_id": case_id, "status": status,
        "materials_count": len(disc["materials"]),
        "output_contract_fields": fields,
        "written": [os.path.join(work_dir, "material_index.json"),
                    os.path.join(work_dir, "contract_meta.json"),
                    os.path.join(output_dir, "result.json")],
        "errors": errors, "write_errors": write_errors,
    }


# ---------------------------------------------------------------------------
# Step 3a：证据溯源校验（locator + 逐字 quote）
# ---------------------------------------------------------------------------
def validate_evidence(draft_path: str, index_path: str, work_dir: str) -> dict:
    _ensure_dir(work_dir)
    draft, derr = _read_text(draft_path)
    index, ierr = _read_json(index_path)
    if derr or ierr:
        rep = {"ok": False, "errors": [x for x in (derr, ierr) if x]}
        _write_json(os.path.join(work_dir, "evidence_report.json"), rep)
        return rep

    claims = index.get("claims", []) if isinstance(index, dict) else []
    citations = index.get("citations", []) if isinstance(index, dict) else []
    claim_by_id = {c.get("claim_id"): c for c in claims if isinstance(c, dict)}
    cite_by_key = {c.get("key"): c for c in citations if isinstance(c, dict)}

    s_used = S_MARK.findall(draft)
    c_used = C_MARK.findall(draft)
    dangling = [x for x in s_used if x not in claim_by_id]
    dangling_c = [x for x in c_used if x not in cite_by_key]

    missing_locator = []
    missing_quote = []
    for cid in sorted(set(s_used)):
        claim = claim_by_id.get(cid)
        if claim is None:
            continue
        if not (claim.get("locator") or "").strip():
            missing_locator.append(cid)
        q = (claim.get("quote") or "").strip()
        if not q or q in ("[无法解析]", "[缺失]", "[待确认]"):
            missing_quote.append(cid)

    # 索引中已定义但未在草稿使用（warning，不判失败）
    unused = [cid for cid in claim_by_id if cid not in set(s_used)]
    ok = not dangling and not dangling_c and not missing_locator and not missing_quote and bool(s_used)

    rep = {
        "ok": ok,
        "claims_used": sorted(set(s_used)),
        "citations_used": sorted(set(c_used)),
        "dangling_claims": dangling,
        "dangling_citations": dangling_c,
        "missing_locator": missing_locator,
        "missing_quote": missing_quote,
        "unused_claims": unused,
        "errors": [],
    }
    _write_json(os.path.join(work_dir, "evidence_report.json"), rep)
    return rep


# ---------------------------------------------------------------------------
# Step 3b：防御性表达 + 字数范围 + 溯源一致性三查
# ---------------------------------------------------------------------------
def check_discussion(draft_path: str, index_path: str, work_dir: str,
                     result_path: str | None = None) -> dict:
    _ensure_dir(work_dir)
    draft, derr = _read_text(draft_path)
    index, ierr = _read_json(index_path)
    if derr or ierr:
        rep = {"ok": False, "errors": [x for x in (derr, ierr) if x]}
        _write_json(os.path.join(work_dir, "check_report.json"), rep)
        return rep

    index = index if isinstance(index, dict) else {}
    meta = index.get("contract", {}) or {}
    defensive = scan_defensive(draft or "")
    stats = word_stats(draft or "", meta)

    # 悬空/缺 trace（复用 evidence 的判定逻辑）
    ev_rep = validate_evidence(draft_path, index_path, work_dir)

    # 状态诚实性：草稿中的未决标记必须进入 uncertainty/pending_human
    unresolved_markers = []
    for mark in ("[待确认]", "[缺失]", "[冲突待确认]", "[无法解析]", "[待核]"):
        if mark in (draft or ""):
            unresolved_markers.append(mark)

    # 正文若出现溯源表/自评表标题，属于交付违规（正文不另附来源表/自评表）
    audit_headers = [h for h in ("来源表", "自评表", "证据映射", "Self-Assessment", "Source Table")
                     if h in (draft or "")]
    style = meta.get("style")
    style_note = None if style else "contract_meta 未记录文体要求"
    range_ok = stats["in_range"] in (True, "unknown")

    ok = ev_rep.get("ok", False) and range_ok and not audit_headers and not unresolved_markers
    rep = {
        "ok": ok,
        "evidence": ev_rep,
        "defensive": {
            "hits": defensive["hits"],
            "weak_openings": defensive["weak_openings"],
            "necessary_qualifier_lines": defensive["necessary_qualifier_lines"],
            "cue_count": len(defensive["hits"]),
        },
        "word_stats": stats,
        "style": style,
        "style_note": style_note,
        "unresolved_markers": unresolved_markers,
        "audit_tables_in_body": audit_headers,
        "errors": [],
    }
    _write_json(os.path.join(work_dir, "check_report.json"), rep)
    return rep


# ---------------------------------------------------------------------------
# Step 4：收口（去除内部标记 → 干净正文；合并报告 → result.json）
# ---------------------------------------------------------------------------
def strip_markers(text: str) -> str:
    text = S_MARK.sub("", text)
    text = C_MARK.sub("", text)
    # 去除中文标点前残留的空格，保证干净正文可直接编辑
    text = re.sub(r"\s+([，。；：、！？）】])", r"\1", text)
    text = re.sub(r"([（【])\s+", r"\1", text)
    return text


def merge_reports(result_path: str, work_dir: str) -> dict:
    result, rerr = _read_json(result_path)
    if rerr:
        return {"ok": False, "errors": [rerr]}
    result = result if isinstance(result, dict) else {}

    ev, _ = _read_json(os.path.join(work_dir, "evidence_report.json"))
    chk, _ = _read_json(os.path.join(work_dir, "check_report.json"))
    idx, _ = _read_json(os.path.join(work_dir, "material_index.json"))

    if isinstance(idx, dict):
        claims = idx.get("claims", [])
        result["sources"] = [
            {"claim_id": c.get("claim_id"), "status": c.get("status"),
             "locator": c.get("locator"), "quote": c.get("quote"), "source": c.get("source")}
            for c in claims if isinstance(c, dict)
        ]
        result["fact_source_map"] = result["sources"]
        result.setdefault("uncertainty", [])
        for item in idx.get("conflicts", []):
            result["uncertainty"].append({"type": "conflict", **item})
        for item in idx.get("gaps", []):
            result["uncertainty"].append({"type": "gap", **item})

    if isinstance(chk, dict):
        if chk.get("word_stats"):
            result.setdefault("word_stats", chk["word_stats"])
        if chk.get("style_note"):
            result.setdefault("pending_human", []).append(
                {"type": "style_unspecified", "note": chk["style_note"]})
        for item in chk.get("unresolved_markers", []):
            result.setdefault("pending_human", []).append(
                {"type": "unresolved_marker", "note": f"正文含未决标记 {item}"})

    if isinstance(ev, dict) and not ev.get("ok"):
        for cid in ev.get("missing_quote", []):
            result.setdefault("uncertainty", []).append(
                {"type": "missing_quote", "claim_id": cid})
        for cid in ev.get("dangling_claims", []):
            result.setdefault("pending_human", []).append(
                {"type": "dangling_claim", "claim_id": cid})

    err = _write_json(result_path, result)
    return {"ok": err is None, "errors": [err] if err else []}


def finalize(draft_path: str, index_path: str, result_path: str, deliver_path: str,
             work_dir: str, forced_status: str | None = None) -> dict:
    _ensure_dir(work_dir)
    draft, derr = _read_text(draft_path)
    if derr:
        return {"ok": False, "errors": [derr]}

    clean = strip_markers(draft)
    werr = _write_text(deliver_path, clean)
    if werr:
        return {"ok": False, "errors": [werr]}

    idx, _ = _read_json(index_path)
    meta = (idx or {}).get("contract", {}) if isinstance(idx, dict) else {}
    stats = word_stats(clean, meta)
    ev = validate_evidence(draft_path, index_path, work_dir)
    chk = check_discussion(draft_path, index_path, work_dir, result_path)
    merge_reports(result_path, work_dir)

    result, _ = _read_json(result_path)
    result = result if isinstance(result, dict) else {}
    if forced_status:
        new_status = forced_status
    else:
        new_status = "complete" if (ev.get("ok") and chk.get("ok")) else "partial"
    result["status"] = new_status
    result["word_stats"] = stats
    result["runtime"] = result.get("runtime") or {}
    result["runtime"]["end_ts"] = _now()
    # 主产物路径回填到“deliverable 类”契约字段
    deliver_field = None
    for field in (result.keys() or []):
        if field.lower() in ("deliverable", "discussion", "manuscript", "draft", "body"):
            deliver_field = field
            break
    if deliver_field is None:
        deliver_field = "deliverable"
        result.setdefault("deliverable", None)
    result[deliver_field] = os.path.basename(deliver_path)
    _log_change(result, "finalize",
                f"收口：状态={new_status}，正文字数({stats['unit']})={stats['value']}，"
                f"防御线索数={len(chk.get('defensive', {}).get('hits', []))}")
    rerr = _write_json(result_path, result)
    return {"ok": rerr is None, "status": new_status, "word_stats": stats,
            "deliverable": os.path.basename(deliver_path),
            "errors": [rerr] if rerr else []}


# ---------------------------------------------------------------------------
# 最小夹具自检
# ---------------------------------------------------------------------------
def selfcheck() -> dict:
    import tempfile
    base = tempfile.mkdtemp(prefix="dds_selftest_")
    inp = os.path.join(base, "input")
    out = os.path.join(base, "output")
    work = os.path.join(base, "work")
    _ensure_dir(inp)

    checks = []

    # 1) 空输入 → insufficient_evidence，不崩溃
    r = bootstrap_result(inp, out, work)
    rj, _ = _read_json(os.path.join(out, "result.json"))
    checks.append(("empty_input_status", rj.get("status") == "insufficient_evidence" and r.get("status") == "insufficient_evidence"))

    # 2) 坏 JSON → input_error，不崩溃
    _write_text(os.path.join(inp, "case.json"), "{ not valid json")
    r = bootstrap_result(inp, out, work)
    rj, _ = _read_json(os.path.join(out, "result.json"))
    checks.append(("bad_json_status", rj.get("status") == "input_error"))

    # 3) 正常夹具全流程
    case = {
        "id": "fixture-case",
        "output_contract": {"deliverable": "讨论正文", "fact_source_map": [], "version_limits": {}},
        "research_record": "受试者 n=120，随机分为两组；干预组 6 个月后主要终点改善（p=0.02）。",
        "outline": "讨论：报告主要终点改善；提出可能受单中心影响。",
        "style": "中文、正式、讨论段",
        "word_range": [150, 400],
    }
    _write_json(os.path.join(inp, "case.json"), case)
    _write_text(os.path.join(inp, "task.md"), "# 任务\n起草讨论正文\n")
    r = bootstrap_result(inp, out, work)
    idx, _ = _read_json(os.path.join(work, "material_index.json"))
    checks.append(("normal_materials_found", len(idx.get("materials", [])) >= 2))

    idx["claims"] = [
        {"claim_id": "S1", "status": "finding", "locator": "case.json#research_record",
         "quote": "干预组 6 个月后主要终点改善（p=0.02）", "source": "case.json#research_record"},
        {"claim_id": "S2", "status": "design_boundary", "locator": "case.json#research_record",
         "quote": "n=120，随机分为两组", "source": "case.json#research_record"},
        {"claim_id": "S3", "status": "unverified_question", "locator": "case.json#outline",
         "quote": "提出可能受单中心影响", "source": "case.json#outline"},
    ]
    _write_json(os.path.join(work, "material_index.json"), idx)
    draft = ("# 讨论\n\n本研究观察到干预组主要终点在 6 个月时改善 [S:S1]。"
             "该结果来自 n=120 的随机分组设计 [S:S2]。"
             "单中心是否影响结论仍需进一步验证 [S:S3]。\n")
    _write_text(os.path.join(work, "discussion.draft.md"), draft)

    ev = validate_evidence(os.path.join(work, "discussion.draft.md"),
                           os.path.join(work, "material_index.json"), work)
    checks.append(("evidence_ok", ev.get("ok") is True))

    chk = check_discussion(os.path.join(work, "discussion.draft.md"),
                           os.path.join(work, "material_index.json"), work)
    checks.append(("check_runs", "word_stats" in chk))

    fin = finalize(os.path.join(work, "discussion.draft.md"),
                   os.path.join(work, "material_index.json"),
                   os.path.join(out, "result.json"),
                   os.path.join(out, "discussion.md"), work)
    checks.append(("finalize_delivers", fin.get("ok") and os.path.isfile(os.path.join(out, "discussion.md"))))
    clean, _ = _read_text(os.path.join(out, "discussion.md"))
    checks.append(("markers_stripped", "[S:" not in clean and "[C:" not in clean))
    rj, _ = _read_json(os.path.join(out, "result.json"))
    checks.append(("final_status", rj.get("status") in ("complete", "partial")))

    ok = all(flag for _, flag in checks)
    return {"ok": ok, "checks": [{"name": n, "pass": f} for n, f in checks]}
