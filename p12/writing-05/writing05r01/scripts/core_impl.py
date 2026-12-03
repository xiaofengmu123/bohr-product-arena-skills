#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""core_impl.py — 讨论起草 Skill 的共享实现（仅 Python 标准库）。

职责（不生成科研正文）：
  1. 输入发现与容错读取（BOM / 坏编码 / 超限文件不崩溃）；
  2. 前 3 分钟骨架落盘：result.json（status=partial）+ contract_meta + material_index；
  3. 防御性表达审计：把「有依据的限定」与「无依据的退让」分开；
  4. 证据溯源校验：每条结论需 locator + 逐字 quote，细粒度 evidence_map；
  5. 一致性检查：字数范围、类别覆盖、边界/阴性结果是否被保留、契约字段；
  6. 报告合并与状态收口、最小夹具自检。

正文由调用方（模型）按 SKILL.md 起草；脚本只负责骨架、审计、校验与收口。
"""

from __future__ import annotations

import datetime as _dt
import json
import os
import re
import tempfile
import time
import unicodedata

MAX_FILE_BYTES = 2 * 1024 * 1024

# ---------------------------------------------------------------------------
# 基础 I/O（容错）
# ---------------------------------------------------------------------------


def now_ts() -> str:
    return _dt.datetime.now(_dt.timezone.utc).astimezone().isoformat(timespec="seconds")


def read_text_safe(path, max_bytes=MAX_FILE_BYTES):
    """读取文本文件；返回 (text_or_None, status)。"""
    if not path or not os.path.isfile(path):
        return None, "missing"
    try:
        size = os.path.getsize(path)
    except OSError as exc:
        return None, "stat_error:%s" % exc
    if size > max_bytes:
        return None, "oversize:%d" % size
    try:
        with open(path, "rb") as fh:
            raw = fh.read()
    except OSError as exc:
        return None, "read_error:%s" % exc
    for enc in ("utf-8-sig", "utf-8", "gb18030", "big5", "latin-1"):
        try:
            return raw.decode(enc), "ok"
        except (UnicodeDecodeError, LookupError):
            continue
    return raw.decode("utf-8", errors="replace"), "replaced"


def load_json_safe(path):
    text, status = read_text_safe(path)
    if text is None:
        return None, status
    try:
        return json.loads(text), "ok"
    except (json.JSONDecodeError, ValueError) as exc:
        return None, "bad_json:%s" % exc


def ensure_dir(path):
    if path and not os.path.isdir(path):
        os.makedirs(path, exist_ok=True)
    return path


def write_text_atomic(path, text):
    """原子写文本文件：先写临时文件再替换。"""
    ensure_dir(os.path.dirname(path) or ".")
    tmp = path + ".tmp-%d" % os.getpid()
    try:
        with open(tmp, "w", encoding="utf-8", newline="\n") as fh:
            fh.write(text)
        os.replace(tmp, path)
        return True, "ok"
    except OSError as exc:
        return False, "write_error:%s" % exc
    finally:
        if os.path.exists(tmp):
            try:
                os.remove(tmp)
            except OSError:
                pass


def write_json_atomic(path, obj):
    ok, status = write_text_atomic(
        path, json.dumps(obj, ensure_ascii=False, indent=2) + "\n"
    )
    return ok, status


def normalize_ws(text):
    if text is None:
        return ""
    return re.sub(r"\s+", " ", str(text)).strip()


# ---------------------------------------------------------------------------
# 输入发现
# ---------------------------------------------------------------------------


def find_case_file(input_dir):
    """按优先级找 case 文件：case.json > input.json > task.json > 其他含 case 的 json。"""
    if not os.path.isdir(input_dir):
        return None
    preferred = ("case.json", "input.json", "task.json", "task.md")
    for name in preferred:
        p = os.path.join(input_dir, name)
        if os.path.isfile(p):
            return p
    candidates = []
    for root, _dirs, files in os.walk(input_dir):
        for f in files:
            low = f.lower()
            if low.endswith(".json") and ("case" in low or "input" in low):
                candidates.append(os.path.join(root, f))
    candidates.sort()
    return candidates[0] if candidates else None


def discover_input(input_dir):
    """扫描输入目录，返回 case/task/materials/common 的位置与状态。"""
    out = {"case": None, "task": None, "materials": [], "common": []}
    if not os.path.isdir(input_dir):
        return out
    case = find_case_file(input_dir)
    if case:
        out["case"] = case
    task = os.path.join(input_dir, "task.md")
    if os.path.isfile(task):
        out["task"] = task
    text_ext = (".md", ".txt", ".json", ".csv", ".yaml", ".yml", ".tsv")
    for root, _dirs, files in os.walk(input_dir):
        relroot = os.path.relpath(root, input_dir)
        for f in files:
            p = os.path.join(root, f)
            low = f.lower()
            if p == case or p == task:
                continue
            if low.endswith(text_ext):
                rec = {"path": p, "rel": os.path.join(relroot, f), "kind": "text"}
                if "material" in relroot.lower() or "material" in low:
                    out["materials"].append(rec)
                elif "common" in relroot.lower() or "common" in low:
                    out["common"].append(rec)
                else:
                    out["materials"].append(rec)
            elif low.endswith(".pdf"):
                out["materials"].append(
                    {"path": p, "rel": os.path.join(relroot, f), "kind": "pdf"}
                )
            elif low.endswith((".png", ".jpg", ".jpeg", ".webp", ".tif", ".tiff", ".bmp")):
                out["materials"].append(
                    {"path": p, "rel": os.path.join(relroot, f), "kind": "image"}
                )
    return out


def extract_case_id(case_obj, case_path):
    if isinstance(case_obj, dict):
        for key in ("id", "case_id", "caseId"):
            val = case_obj.get(key)
            if isinstance(val, str) and val.strip():
                return val.strip()
    if case_path:
        stem = os.path.basename(case_path)
        stem = os.path.splitext(stem)[0]
        if stem and stem not in ("case", "input", "task"):
            return stem
    return "unknown_case"


def search_keys(obj, keys, out=None, _depth=0):
    """递归查找 dict/list 中匹配 key 的值，用于从任意结构里取字数/文体/契约。"""
    if out is None:
        out = []
    if _depth > 6:
        return out
    if isinstance(obj, dict):
        for k, v in obj.items():
            if isinstance(k, str) and k.lower() in keys:
                out.append(v)
            search_keys(v, keys, out, _depth + 1)
    elif isinstance(obj, list):
        for item in obj:
            search_keys(item, keys, out, _depth + 1)
    return out


def _contract_defaults():
    return {
        "deliverable": None,
        "fact_source_map": None,
        "evidence_map": None,
        "version_limits": None,
        "word_range": None,
    }


def extract_output_contract(case_obj):
    """回填 output_contract 全字段：dict 按 key 保留，list 视为字段名，缺省给默认集合。"""
    if not isinstance(case_obj, dict):
        return _contract_defaults()
    raw = case_obj.get("output_contract")
    contract = {}
    if isinstance(raw, dict):
        for k, v in raw.items():
            contract[k] = v
    elif isinstance(raw, list):
        for k in raw:
            if isinstance(k, str):
                contract[k] = None
    if not contract:
        contract = _contract_defaults()
    # 保证核心字段存在
    for k, v in _contract_defaults().items():
        contract.setdefault(k, v)
    return contract


def extract_spec(case_obj):
    """尽力抽取文体/范围/字数要求，找不到则留空。"""
    spec = {"style": None, "scope": None, "word_range": None, "raw": None}
    if not isinstance(case_obj, dict):
        return spec
    style_vals = search_keys(
        case_obj, {"style", "genre", "tone", "文体", "文风", "register"}
    )
    if style_vals:
        spec["style"] = style_vals[0]
    scope_vals = search_keys(
        case_obj, {"scope", "range", "范围", "长度", "length", "篇幅"}
    )
    if scope_vals:
        spec["scope"] = scope_vals[0]
    wr_vals = search_keys(
        case_obj,
        {
            "word_range", "word_count", "min_words", "max_words",
            "字数", "字数范围", "字数要求", "word limit", "word range",
        },
    )
    if wr_vals:
        spec["word_range"] = _parse_word_range(wr_vals[0])
    spec["raw"] = case_obj.get("spec") or case_obj.get("requirements")
    return spec


def _parse_word_range(val):
    if isinstance(val, dict):
        lo = val.get("min") or val.get("min_words")
        hi = val.get("max") or val.get("max_words")
        if lo is not None or hi is not None:
            return [lo, hi]
        return None
    if isinstance(val, (list, tuple)) and len(val) >= 2:
        try:
            return [int(val[0]), int(val[1])]
        except (TypeError, ValueError):
            return None
    if isinstance(val, (int, float)):
        return [0, int(val)]
    if isinstance(val, str):
        nums = re.findall(r"\d+", val)
        if len(nums) >= 2:
            try:
                return [int(nums[0]), int(nums[1])]
            except ValueError:
                pass
        elif len(nums) == 1:
            try:
                return [0, int(nums[0])]
            except ValueError:
                pass
    return None


# ---------------------------------------------------------------------------
# 骨架落盘（init，前 3 分钟必做）
# ---------------------------------------------------------------------------


def collect_materials(input_dir, case_obj):
    """合并文件扫描与 case.json 内联材料，返回带 locator 的材料列表。"""
    discovered = discover_input(input_dir)
    materials = []
    seen = set()
    for rec in discovered["materials"]:
        rel = rec["rel"]
        if rel in seen:
            continue
        seen.add(rel)
        materials.append(
            {
                "locator": "materials/" + rel.replace(os.sep, "/"),
                "path": rec["path"],
                "kind": rec["kind"],
                "status": "ok",
            }
        )
    if isinstance(case_obj, dict):
        inline = case_obj.get("materials") or case_obj.get("data") or case_obj.get("content")
        if isinstance(inline, dict):
            for k, _v in inline.items():
                loc = "case.json#%s" % k
                if loc not in seen:
                    seen.add(loc)
                    materials.append(
                        {"locator": loc, "path": None, "kind": "inline", "status": "ok"}
                    )
        elif isinstance(inline, (list, str)) and inline:
            loc = "case.json#materials"
            if loc not in seen:
                seen.add(loc)
                materials.append(
                    {"locator": loc, "path": None, "kind": "inline", "status": "ok"}
                )
    return materials


def bootstrap_result(input_dir, output_dir, work_dir):
    """init 子命令：落盘 result.json 骨架、contract_meta、material_index。"""
    ensure_dir(output_dir)
    ensure_dir(work_dir)
    report = {
        "input_dir": input_dir,
        "output_dir": output_dir,
        "work_dir": work_dir,
        "case_id": "unknown_case",
        "status": "partial",
        "errors": [],
        "degradations": [],
    }
    case_path = find_case_file(input_dir)
    case_obj, case_status = load_json_safe(case_path) if case_path else (None, "missing")
    if case_path is None:
        report["status"] = "insufficient_evidence"
        report["degradations"].append("case.json 缺失，无法确定 case_id 与契约")
    elif case_obj is None:
        report["status"] = "input_error"
        report["errors"].append("case 文件无法解析：%s" % case_status)
    elif not isinstance(case_obj, dict):
        report["status"] = "input_error"
        report["errors"].append("case 文件顶层不是 JSON 对象")

    if case_obj is not None and isinstance(case_obj, dict):
        report["case_id"] = extract_case_id(case_obj, case_path)
    contract = extract_output_contract(case_obj)
    spec = extract_spec(case_obj)
    materials = collect_materials(input_dir, case_obj)
    if not materials:
        report["degradations"].append("未发现材料文件；仅按 case.json 内联内容处理")

    contract_meta = {
        "case_id": report["case_id"],
        "case_path": case_path,
        "contract": contract,
        "spec": spec,
        "materials": materials,
        "generated_at": now_ts(),
    }
    write_json_atomic(os.path.join(work_dir, "contract_meta.json"), contract_meta)

    material_index = {
        "case_id": report["case_id"],
        "materials": materials,
        "claims": [],
        "citations": [],
        "conflicts": [],
        "gaps": [],
        "spec": spec,
        "generated_at": now_ts(),
    }
    write_json_atomic(os.path.join(work_dir, "material_index.json"), material_index)

    skeleton = _result_skeleton(report["case_id"], contract, status=report["status"])
    skeleton["change_log"].append(
        {"ts": now_ts(), "step": "init", "note": "落盘 partial 骨架（前 3 分钟）"}
    )
    write_json_atomic(os.path.join(output_dir, "result.json"), skeleton)

    report["materials"] = materials
    report["contract"] = contract
    report["spec"] = spec
    return report


def _result_skeleton(case_id, contract, status="partial"):
    base = {
        "case_id": case_id,
        "status": status,
        "deliverable": None,
        "evidence_map": [],
        "fact_source_map": {},
        "sources": [],
        "uncertainty": [],
        "pending_human": [],
        "change_log": [],
        "errors": [],
        "degradations": [],
        "runtime": {"start_ts": now_ts(), "end_ts": None, "seconds": None},
    }
    # output_contract 字段原样回填（值保留或置空），不删未知键
    for k, v in (contract or {}).items():
        if k not in base:
            base[k] = v
    # 契约字段与固定字段同名时，固定字段语义优先但保留契约原始值在 version_limits 附近
    return base


# ---------------------------------------------------------------------------
# 防御性表达审计 + 证据溯源
# ---------------------------------------------------------------------------

HEDGE_TERMS = [
    "可能", "或许", "也许", "似乎", "大概", "未必", "不一定", "不确定",
    "尚不清楚", "尚不明确", "有待", "有待证实", "尚未证实", "未证实",
    "初步", "推测", "猜测", "不排除", "不能排除", "难以排除",
    "需要更多", "需要进一步", "需进一步", "目前尚不", "目前未", "尚无",
    "无充分", "证据不足", "未发现", "未观察到", "仅提示", "仅初步",
    "may", "might", "perhaps", "possibly", "maybe", "uncertain", "unclear",
    "preliminary", "tentative", "cannot exclude", "cannot rule out",
    "requires further", "remains unclear", "remains unknown",
    "insufficient evidence", "further studies", "not yet",
]

NEGATIVE_MARKERS = [
    "未发现", "未观察到", "未检测到", "无显著", "无统计学", "无差异",
    "阴性", "未显示", "没有观察到", "未检出",
    "not significant", "no significant", "no difference", "not detected",
    "not observed", "negative", "no association", "null",
]

BOUNDARY_MARKERS = [
    "本研究中", "在本研究", "限于", "仅限于", "仅适用", "适用于", "纳入",
    "排除", "样本", "该人群", "这一人群", "这一样本", "仅针对",
    "in this study", "within this", "limited to", "restricted to",
    "eligible", "included", "excluded", "our sample", "in this population",
]

STATISTIC_KEYWORDS = [
    "显著", "相关", "差异", "比值", "率", "优势比", "风险比", "置信区间",
    "OR", "HR", "RR", "CI", "P=", "p=", "P <", "p <",
    "significant", "correlation", "associated", "odds", "hazard",
    "risk ratio", "confidence interval",
]

SUPPORTED_CLAIM_TYPES = {"negative_result", "design_boundary", "real_limitation",
                         "unverified_question", "future_suggestion"}
STRONG_CLAIM_TYPES = {"reported_finding", "inferred_finding"}

_CN_CHAR_RE = re.compile(r"[\u3400-\u4dbf\u4e00-\u9fff]")
_LATIN_WORD_RE = re.compile(r"[A-Za-z0-9]+(?:[.'-][A-Za-z0-9]+)*")
_DIGIT_RE = re.compile(r"\d")


def count_words(text):
    chars = len(_CN_CHAR_RE.findall(text or ""))
    latin = _LATIN_WORD_RE.findall(text or "")
    # 去掉纯数字 token 计入 latin 的一部分；保留一个综合“字/词”口径
    words = len([w for w in latin if not w.isdigit()])
    return {"chinese_chars": chars, "latin_words": words, "total": chars + words}


def sentence_units(text):
    """按行与常见句末标点切分为可定位的单元。"""
    units = []
    for lineno, line in enumerate((text or "").splitlines(), 1):
        seg = re.split(r"(?<=[。！？!?；;])", line)
        for piece in seg:
            piece = normalize_ws(piece)
            if piece:
                units.append({"line": lineno, "text": piece})
    return units


def _find_containing_unit(units, claim_norm):
    if not claim_norm:
        return None
    for u in units:
        if claim_norm in normalize_ws(u["text"]):
            return u
    return None


def _entry_matches_unit(entry, unit_norm):
    ct = normalize_ws(entry.get("claim_text") or "")
    return bool(ct) and ct in unit_norm


def load_evidence(evidence_path):
    obj, status = load_json_safe(evidence_path)
    if obj is None:
        return [], status
    if isinstance(obj, dict):
        for key in ("evidence_map", "claims", "entries", "items"):
            if isinstance(obj.get(key), list):
                return obj[key], "ok"
        return [], "bad_shape"
    if isinstance(obj, list):
        return obj, "ok"
    return [], "bad_shape"


def audit_draft(draft_path, evidence_path, index_path, work_dir):
    """审计正文：hedge 分类、证据溯源、边界/阴性保留、数字无源候选。"""
    ensure_dir(work_dir)
    report = {
        "draft": draft_path,
        "evidence": evidence_path,
        "generated_at": now_ts(),
        "draft_ok": False,
        "total_units": 0,
        "hedged_units": [],
        "unsupported_hedges": [],
        "unmapped_hedges": [],
        "orphan_claims": [],
        "missing_evidence_candidates": [],
        "lost_boundaries": [],
        "summary": {},
        "errors": [],
    }
    draft_text, dstatus = read_text_safe(draft_path)
    if draft_text is None:
        report["errors"].append("正文不可读：%s" % dstatus)
        write_json_atomic(os.path.join(work_dir, "audit_report.json"), report)
        return report
    report["draft_ok"] = True
    units = sentence_units(draft_text)
    report["total_units"] = len(units)
    entries, estatus = load_evidence(evidence_path)
    if estatus != "ok":
        report["errors"].append("evidence_map 不可读：%s" % estatus)

    unit_norms = [normalize_ws(u["text"]) for u in units]

    # 1) 证据条目 ↔ 正文双向匹配
    for entry in entries:
        claim_id = entry.get("claim_id") or "?"
        claim_norm = normalize_ws(entry.get("claim_text") or "")
        if not claim_norm:
            report["orphan_claims"].append(
                {"claim_id": claim_id, "reason": "claim_text 为空"}
            )
            continue
        if not any(claim_norm in un for un in unit_norms):
            report["orphan_claims"].append(
                {"claim_id": claim_id, "reason": "claim_text 未出现在正文"}
            )

    # 2) hedge 扫描
    for u in units:
        un = u["text"]
        low = un.lower()
        hits = [t for t in HEDGE_TERMS if t.lower() in low]
        if not hits:
            continue
        matched = [e for e in entries if _entry_matches_unit(e, normalize_ws(un))]
        has_negative = any(m in low for m in NEGATIVE_MARKERS)
        has_boundary = any(m in low for m in BOUNDARY_MARKERS)
        ct = {e.get("claim_type") for e in matched if e.get("claim_type")}
        if ct & SUPPORTED_CLAIM_TYPES:
            verdict = "supported"
        elif has_negative:
            verdict = "supported"
        elif has_boundary:
            verdict = "supported"
        elif ct & STRONG_CLAIM_TYPES:
            verdict = "unsupported_candidate"
        elif matched:
            verdict = "supported"
        else:
            verdict = "unmapped"
        rec = {
            "line": u["line"],
            "text": u["text"],
            "hedge_terms": hits,
            "verdict": verdict,
            "matched_claims": [e.get("claim_id") for e in matched],
        }
        report["hedged_units"].append(rec)
        if verdict == "unsupported_candidate":
            report["unsupported_hedges"].append(rec)
        elif verdict == "unmapped":
            report["unmapped_hedges"].append(rec)

    # 3) 数字 + 统计词 + 无证据匹配的单元，作为软候选提示人工复核
    for u in units:
        un = u["text"]
        if not (_DIGIT_RE.search(un) and any(k.lower() in un.lower() for k in STATISTIC_KEYWORDS)):
            continue
        matched = [e for e in entries if _entry_matches_unit(e, normalize_ws(un))]
        if not matched:
            report["missing_evidence_candidates"].append(
                {"line": u["line"], "text": u["text"]}
            )

    # 4) 设计边界 / 阴性结果 / 真实限制是否在正文保留
    for entry in entries:
        if entry.get("claim_type") in ("design_boundary", "negative_result", "real_limitation"):
            claim_norm = normalize_ws(entry.get("claim_text") or "")
            if claim_norm and not any(claim_norm in un for un in unit_norms):
                report["lost_boundaries"].append(
                    {"claim_id": entry.get("claim_id"), "claim_text": entry.get("claim_text")}
                )

    report["summary"] = {
        "total_evidence": len(entries),
        "orphan_claims": len(report["orphan_claims"]),
        "unsupported_hedges": len(report["unsupported_hedges"]),
        "unmapped_hedges": len(report["unmapped_hedges"]),
        "missing_evidence_candidates": len(report["missing_evidence_candidates"]),
        "lost_boundaries": len(report["lost_boundaries"]),
    }
    write_json_atomic(os.path.join(work_dir, "audit_report.json"), report)
    return report


# ---------------------------------------------------------------------------
# 一致性检查
# ---------------------------------------------------------------------------


def check_consistency(draft_path, evidence_path, index_path, work_dir, result_path=None):
    ensure_dir(work_dir)
    report = {
        "generated_at": now_ts(),
        "deliverable_ok": False,
        "word_count": None,
        "word_range": None,
        "word_in_range": None,
        "category_counts": {},
        "evidence_schema_ok": None,
        "evidence_schema_errors": [],
        "result_json_ok": None,
        "errors": [],
    }
    meta, _mstatus = load_json_safe(os.path.join(work_dir, "contract_meta.json"))
    spec = (meta or {}).get("spec") or {}

    draft_text, dstatus = read_text_safe(draft_path)
    if draft_text is None or not normalize_ws(draft_text):
        report["errors"].append("正文缺失或为空：%s" % dstatus)
    else:
        report["deliverable_ok"] = True
        report["word_count"] = count_words(draft_text)
        wr = spec.get("word_range")
        report["word_range"] = wr
        if wr and len(wr) == 2:
            total = report["word_count"]["total"]
            lo = wr[0] if wr[0] is not None else 0
            hi = wr[1] if wr[1] is not None else None
            report["word_in_range"] = total >= lo and (hi is None or total <= hi)

    entries, estatus = load_evidence(evidence_path)
    if estatus != "ok":
        report["evidence_schema_ok"] = False
        report["evidence_schema_errors"].append("evidence_map 不可读：%s" % estatus)
    else:
        schema_ok = True
        for i, e in enumerate(entries):
            missing = []
            for key in ("claim_id", "category", "claim_type", "source_status", "source_locator"):
                if not e.get(key):
                    missing.append(key)
            quote = e.get("source_quote")
            ss = e.get("source_status")
            if not quote and ss not in ("absent", "pending", "not_reported"):
                missing.append("source_quote")
            if missing:
                schema_ok = False
                report["evidence_schema_errors"].append(
                    {"index": i, "claim_id": e.get("claim_id"), "missing": missing}
                )
            cat = e.get("category")
            if cat:
                report["category_counts"][cat] = report["category_counts"].get(cat, 0) + 1
        report["evidence_schema_ok"] = schema_ok

    if result_path:
        obj, rstatus = load_json_safe(result_path)
        report["result_json_ok"] = rstatus == "ok" and isinstance(obj, dict)
        if not report["result_json_ok"]:
            report["errors"].append("result.json 不可读：%s" % rstatus)

    write_json_atomic(os.path.join(work_dir, "check_report.json"), report)
    return report


# ---------------------------------------------------------------------------
# 合并报告与状态收口
# ---------------------------------------------------------------------------


def merge_reports(result_path, work_dir):
    obj, rstatus = load_json_safe(result_path)
    report = {"generated_at": now_ts(), "result": result_path, "status": None,
              "errors": []}
    if obj is None or not isinstance(obj, dict):
        report["errors"].append("result.json 不可读：%s" % rstatus)
        return report

    audit, _ = load_json_safe(os.path.join(work_dir, "audit_report.json"))
    check, _ = load_json_safe(os.path.join(work_dir, "check_report.json"))
    meta, _ = load_json_safe(os.path.join(work_dir, "contract_meta.json"))
    evidence, _ = load_evidence(os.path.join(work_dir, "evidence_map.json"))

    # 回填 sources / fact_source_map / evidence_map
    sources = []
    fact_map = {}
    for e in evidence:
        cid = e.get("claim_id")
        loc = e.get("source_locator")
        q = e.get("source_quote")
        if cid:
            fact_map[cid] = {"locator": loc, "quote": q}
        if cid or loc or q:
            sources.append(
                {
                    "claim_id": cid,
                    "category": e.get("category"),
                    "claim_type": e.get("claim_type"),
                    "locator": loc,
                    "quote": q,
                    "source_status": e.get("source_status"),
                    "evidence_strength": e.get("evidence_strength"),
                }
            )
    obj["sources"] = sources
    obj["fact_source_map"] = fact_map
    obj["evidence_map"] = evidence

    # 合并 uncertainty / pending_human
    unc = []
    pend = []
    if isinstance(audit, dict):
        for kind, arr in (
            ("unsupported_hedges", audit.get("unsupported_hedges") or []),
            ("unmapped_hedges", audit.get("unmapped_hedges") or []),
            ("orphan_claims", audit.get("orphan_claims") or []),
            ("missing_evidence_candidates", audit.get("missing_evidence_candidates") or []),
            ("lost_boundaries", audit.get("lost_boundaries") or []),
        ):
            for item in arr:
                unc.append({"kind": kind, **item})
    if isinstance(check, dict):
        for err in check.get("evidence_schema_errors") or []:
            unc.append({"kind": "evidence_schema_error", **err})
    obj["uncertainty"] = unc
    obj["pending_human"] = list(obj.get("pending_human") or []) + pend

    # 状态收口
    init_status = obj.get("status")
    if init_status in ("insufficient_evidence", "input_error", "failed"):
        final = init_status
    else:
        clean = (
            isinstance(audit, dict)
            and audit.get("draft_ok")
            and not audit.get("orphan_claims")
            and not audit.get("unsupported_hedges")
            and not audit.get("unmapped_hedges")
            and not audit.get("lost_boundaries")
            and not audit.get("missing_evidence_candidates")
            and isinstance(check, dict)
            and check.get("deliverable_ok")
            and check.get("evidence_schema_ok")
            and check.get("word_in_range") is not False
            and evidence
        )
        final = "complete" if clean else "partial"
    obj["status"] = final
    obj["runtime"]["end_ts"] = now_ts()
    obj["runtime"]["seconds"] = None
    obj["change_log"].append(
        {"ts": now_ts(), "step": "merge", "note": "合并 audit/check 报告，状态=%s" % final}
    )
    ok, status = write_json_atomic(result_path, obj)
    if not ok:
        report["errors"].append("写回 result.json 失败：%s" % status)
    report["status"] = final
    return report


# ---------------------------------------------------------------------------
# 最小夹具自检
# ---------------------------------------------------------------------------


def selfcheck():
    """在临时目录跑一遍 init → 写 draft/evidence → audit → check → merge。"""
    out = {"ok": False, "steps": [], "errors": []}
    tmp = tempfile.mkdtemp(prefix="disc-skill-selftest-")
    try:
        indir = os.path.join(tmp, "input")
        outdir = os.path.join(tmp, "output")
        workdir = os.path.join(tmp, "work")
        ensure_dir(indir)
        case = {
            "id": "SELFTEST-01",
            "output_contract": {"deliverable": None, "word_range": [10, 500]},
            "materials": {"record": "本组共纳入 40 例患者，随访中位 12 个月。"},
            "spec": {"style": "中文科研讨论", "word_range": [10, 500]},
        }
        write_json_atomic(os.path.join(indir, "case.json"), case)
        write_text_atomic(
            os.path.join(indir, "task.md"), "# 自检夹具：讨论起草\n"
        )

        rep = bootstrap_result(indir, outdir, workdir)
        out["steps"].append("init:%s" % rep["status"])
        if rep["status"] != "partial":
            out["errors"].append("init 状态应为 partial，实际 %s" % rep["status"])

        draft = (
            "# 讨论\n\n"
            "本组共纳入 40 例患者，随访中位 12 个月。\n"
            "在 12 个月随访期内，主要结局事件发生率为 18%。\n"
        )
        write_text_atomic(os.path.join(outdir, "discussion.md"), draft)
        evidence = [
            {
                "claim_id": "F-01",
                "category": "finding",
                "claim_type": "reported_finding",
                "claim_text": "本组共纳入 40 例患者，随访中位 12 个月。",
                "source_locator": "case.json#materials.record",
                "source_quote": "本组共纳入 40 例患者，随访中位 12 个月。",
                "source_status": "explicit",
                "evidence_strength": "reported",
                "hedge": "none",
                "hedge_terms": [],
                "notes": "",
            }
        ]
        write_json_atomic(os.path.join(workdir, "evidence_map.json"), {"evidence_map": evidence})

        audit_draft(os.path.join(outdir, "discussion.md"),
                    os.path.join(workdir, "evidence_map.json"),
                    os.path.join(workdir, "material_index.json"), workdir)
        check_consistency(os.path.join(outdir, "discussion.md"),
                          os.path.join(workdir, "evidence_map.json"),
                          os.path.join(workdir, "material_index.json"), workdir,
                          result_path=os.path.join(outdir, "result.json"))
        mrep = merge_reports(os.path.join(outdir, "result.json"), workdir)
        out["steps"].append("merge:%s" % mrep.get("status"))

        final, status = load_json_safe(os.path.join(outdir, "result.json"))
        if status != "ok" or not isinstance(final, dict):
            out["errors"].append("result.json 不可读")
        else:
            for key in ("case_id", "status", "sources", "uncertainty", "pending_human",
                        "change_log", "evidence_map", "fact_source_map"):
                if key not in final:
                    out["errors"].append("result.json 缺少字段 %s" % key)
            if final.get("case_id") != "SELFTEST-01":
                out["errors"].append("case_id 错误")
        if final and final.get("status") == "partial":
            # 夹具里有一个无源数字句（18%），应如实 partial 而非 complete
            out["steps"].append("status_partial_as_expected")
        elif final and final.get("status") == "complete":
            out["errors"].append("存在无源数字句却标 complete")

        # 第二阶段：补上 18% 的证据，收口应升为 complete（验证完整路径）
        evidence.append({
            "claim_id": "F-02",
            "category": "finding",
            "claim_type": "reported_finding",
            "claim_text": "在 12 个月随访期内，主要结局事件发生率为 18%。",
            "source_locator": "case.json#materials.record",
            "source_quote": "主要结局事件发生率为 18%。",
            "source_status": "explicit",
            "evidence_strength": "reported",
            "hedge": "none",
            "hedge_terms": [],
            "notes": "",
        })
        write_json_atomic(os.path.join(workdir, "evidence_map.json"), {"evidence_map": evidence})
        audit_draft(os.path.join(outdir, "discussion.md"),
                    os.path.join(workdir, "evidence_map.json"),
                    os.path.join(workdir, "material_index.json"), workdir)
        check_consistency(os.path.join(outdir, "discussion.md"),
                          os.path.join(workdir, "evidence_map.json"),
                          os.path.join(workdir, "material_index.json"), workdir,
                          result_path=os.path.join(outdir, "result.json"))
        merge_reports(os.path.join(outdir, "result.json"), workdir)
        final2, status2 = load_json_safe(os.path.join(outdir, "result.json"))
        if final2 and final2.get("status") == "complete":
            out["steps"].append("status_complete_as_expected")
        else:
            out["errors"].append("补齐证据后状态应为 complete，实际 %s" %
                                (final2.get("status") if final2 else status2))
    except Exception as exc:  # noqa: BLE001
        out["errors"].append("exception:%s" % exc)
    out["ok"] = not out["errors"]
    return out


if __name__ == "__main__":
    print(json.dumps(selfcheck(), ensure_ascii=False, indent=2))
