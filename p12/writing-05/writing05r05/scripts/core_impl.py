# -*- coding: utf-8 -*-
"""core_impl.py — 讨论起草 Skill 的共享实现（纯标准库，确定性、可复现）。

职责边界：本模块只负责（1）输入发现与骨架落盘、（2）output_contract 原样回填、
（3）证据台账校验（locator+逐字 quote+四类分层）、（4）防御性表达候选审计、
（5）确定性 merge 与自检。它不生成科研正文，不伪造任何数值或结论。
"""
from __future__ import annotations

import json
import os
import re
from datetime import datetime, timezone

# --------------------------------------------------------------------------- #
# 通用工具
# --------------------------------------------------------------------------- #

def now_ts() -> str:
    return datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")


def load_json(path, default=None):
    """utf-8-sig 容错读取；坏 JSON / 坏编码返回 default，不抛异常。"""
    try:
        with open(path, "r", encoding="utf-8-sig") as f:
            return json.load(f)
    except Exception:
        return default


def read_text(path, default=""):
    try:
        with open(path, "r", encoding="utf-8-sig") as f:
            return f.read()
    except Exception:
        return default


def write_json(path, obj):
    os.makedirs(os.path.dirname(path) or ".", exist_ok=True)
    with open(path, "w", encoding="utf-8") as f:
        json.dump(obj, f, ensure_ascii=False, indent=2)
    return path


def _rel(path, base):
    try:
        return os.path.relpath(path, base)
    except Exception:
        return path


# --------------------------------------------------------------------------- #
# 输入发现与契约提取
# --------------------------------------------------------------------------- #

TEXT_EXTS = (".md", ".txt", ".json", ".yaml", ".yml", ".csv", ".jsonl", ".tex")


def discover_input(input_dir):
    """扫描输入目录，不假设固定文件名；返回 case/task/materials 的路径。"""
    out = {"case": None, "task": None, "materials": [], "other": []}
    if not input_dir or not os.path.isdir(input_dir):
        return out
    for root, _dirs, files in os.walk(input_dir):
        for fn in sorted(files):
            p = os.path.join(root, fn)
            low = fn.lower()
            if low == "case.json":
                out["case"] = out["case"] or p
            elif low == "task.md":
                out["task"] = out["task"] or p
            elif low == "input.json" and out["case"] is None:
                out["case"] = p
            elif low.endswith(TEXT_EXTS):
                out["materials"].append(p)
            else:
                out["other"].append(p)
    return out


def map_case_keys(case):
    """把 case.json 顶层键的结构摘要列出来，供 Agent 快速定位材料。"""
    rows = []
    if isinstance(case, dict):
        for k, v in case.items():
            kind = "str"
            length = None
            if isinstance(v, str):
                kind, length = "str", len(v)
            elif isinstance(v, list):
                kind, length = "list", len(v)
            elif isinstance(v, dict):
                kind, length = "dict", len(v)
            elif isinstance(v, bool) or isinstance(v, (int, float)) or v is None:
                kind, length = type(v).__name__, None
            rows.append({"key": k, "kind": kind, "size": length})
    return rows


def extract_output_contract(case):
    if not isinstance(case, dict):
        return None
    return case.get("output_contract") or case.get("outputContract")


def contract_fields(case):
    """从 output_contract 提取必填字段名；支持 dict / list / {'fields': [...]} 三种形态。"""
    oc = extract_output_contract(case)
    fields = []
    if isinstance(oc, dict):
        if "fields" in oc and isinstance(oc["fields"], list):
            for item in oc["fields"]:
                if isinstance(item, str):
                    fields.append(item)
                elif isinstance(item, dict):
                    fields.append(item.get("name") or item.get("key") or "field")
        else:
            fields = [k for k in oc.keys() if k != "fields"]
    elif isinstance(oc, list):
        for item in oc:
            if isinstance(item, str):
                fields.append(item)
            elif isinstance(item, dict):
                fields.append(item.get("name") or item.get("key") or "field")
    if not fields:
        fields = ["deliverable", "fact_source_map", "version_limits"]
    # 去重并保序
    seen, dedup = set(), []
    for f in fields:
        if f not in seen:
            seen.add(f)
            dedup.append(f)
    return dedup


def resolve_case_id(case, case_path):
    if isinstance(case, dict):
        for key in ("id", "case_id", "caseId"):
            v = case.get(key)
            if isinstance(v, str) and v:
                return v
            if isinstance(v, (int, float)):
                return str(v)
    if case_path:
        stem = os.path.splitext(os.path.basename(case_path))[0]
        if stem and stem.lower() != "case":
            return stem
    return "unknown"


# --------------------------------------------------------------------------- #
# Step 0：骨架落盘
# --------------------------------------------------------------------------- #

def bootstrap_result(input_dir, output_dir, work_dir):
    os.makedirs(output_dir, exist_ok=True)
    os.makedirs(work_dir, exist_ok=True)

    discovery = discover_input(input_dir)
    case_path = discovery["case"]
    case = load_json(case_path) if case_path else None
    parse_error = None
    if case_path and not isinstance(case, dict):
        parse_error = "case.json 解析失败（坏 JSON/坏编码），按空输入降级处理：%s" % _rel(case_path, input_dir)
    if not isinstance(case, dict):
        case = {}
    case_id = resolve_case_id(case, case_path)
    fields = contract_fields(case)

    has_material = bool(discovery["materials"] or case.get("materials") or case.get("records")
                        or case.get("outline") or case.get("style") or case.get("scope"))
    result = {"case_id": case_id}
    for f in fields:
        result[f] = None
    # 保证主产物键恒存在，便于 Harness 定位正文（不重命名、不删契约字段）
    if "deliverable" not in result:
        result["deliverable"] = None
    result["status"] = "partial" if has_material else "insufficient_evidence"
    result["sources"] = []
    result["uncertainty"] = []
    result["pending_human"] = []
    result["errors"] = []
    if parse_error:
        result["errors"].append({"type": "input_parse", "note": parse_error})
    result["change_log"] = [
        {"ts": now_ts(), "step": "init", "note": "落盘 result.json 骨架，status=%s" % result["status"]}
    ]
    result["runtime"] = {"started_at": now_ts()}
    write_json(os.path.join(output_dir, "result.json"), result)

    index = {
        "case_id": case_id,
        "inputs": {k: _rel(p, input_dir) if p else None for k, p in discovery.items() if k != "materials"},
        "materials": [_rel(p, input_dir) for p in discovery["materials"]],
        "case_keys": map_case_keys(case),
        "claims": [],
        "conflicts": [],
        "gaps": [],
    }
    write_json(os.path.join(work_dir, "material_index.json"), index)

    # 提取题面文体/范围约束（可能在 case.json 顶层，也可能在 output_contract 内）
    case_style = {}
    for k in ("style", "scope", "word_range", "word_count", "length", "audience",
              "language", "word_limit", "min_words", "max_words"):
        if case.get(k) is not None:
            case_style[k] = case[k]
    oc = extract_output_contract(case)
    if isinstance(oc, dict):
        for k in ("style", "scope", "word_range", "word_count", "length",
                  "audience", "language", "word_limit", "min_words", "max_words"):
            if oc.get(k) is not None:
                case_style.setdefault(k, oc[k])

    meta = {
        "case_id": case_id,
        "output_contract": oc,
        "fields": fields,
        "case_style": case_style,
        "deliverable_paths": {
            "discussion": os.path.join(output_dir, "discussion.md"),
            "result": os.path.join(output_dir, "result.json"),
        },
    }
    write_json(os.path.join(work_dir, "contract_meta.json"), meta)
    return result


# --------------------------------------------------------------------------- #
# Step 1：证据台账校验
# --------------------------------------------------------------------------- #

VALID_CLASSES = {"established", "unverified", "future", "limit"}
VALID_LAYERS = {"finding", "question", "suggestion", "limitation"}


def validate_ledger(index_path):
    """校验 material_index.json 的 claims：每条需 id/locator/quote/class/layer/disposition。"""
    index = load_json(index_path)
    if not isinstance(index, dict):
        return {"ok": False, "errors": ["material_index 不可读或不是 dict"], "claims_total": 0}
    claims = index.get("claims", [])
    problems = []
    seen = set()
    for i, c in enumerate(claims):
        tag = c.get("id") if isinstance(c, dict) else None
        if not isinstance(c, dict):
            problems.append({"claim": "#%d" % i, "error": "非 dict"})
            continue
        cid = c.get("id") or c.get("claim_id")
        if not cid:
            problems.append({"claim": "#%d" % i, "error": "缺 id"})
        elif cid in seen:
            problems.append({"claim": cid, "error": "id 重复"})
        seen.add(cid)
        if not c.get("locator"):
            problems.append({"claim": cid, "error": "缺 locator"})
        if not c.get("quote"):
            problems.append({"claim": cid, "error": "缺逐字 quote"})
        if c.get("class") not in VALID_CLASSES:
            problems.append({"claim": cid, "error": "class 必须属于 %s" % sorted(VALID_CLASSES)})
        if c.get("layer") not in VALID_LAYERS:
            problems.append({"claim": cid, "error": "layer 必须属于 %s" % sorted(VALID_LAYERS)})
        if not c.get("disposition"):
            problems.append({"claim": cid, "error": "缺 disposition"})
    return {"ok": not problems, "errors": problems, "claims_total": len(claims),
            "classes": {k: sum(1 for c in claims if isinstance(c, dict) and c.get("class") == k)
                        for k in VALID_CLASSES}}


# --------------------------------------------------------------------------- #
# Step 3：防御性表达候选审计（定位 + 分类辅助，非自动评分）
# --------------------------------------------------------------------------- #

# 只做“候选定位”，不按词数计分；最终是否删改由 Agent 依据台账逐条判定。
HEDGE_MARKERS = [
    "可能", "或许", "也许", "或可", "或存在", "不排除", "难以排除", "无法排除",
    "尚不清楚", "尚不明确", "尚待", "有待", "需要进一步", "需要更多", "未必",
    "不一定", "谨慎", "不能排除", "恐怕", "恐",
]
DEFECT_MARKERS = [
    "缺陷", "不足", "局限", "局限性", "短板", "漏洞", "混杂", "偏倚", "偏差",
    "样本量", "样本偏", "代表性", "普遍性", "外推", "推广", "泛化", "未测量",
]


def split_sentences(text):
    parts = re.split(r"(?<=[。！？!?；;])\s*|\n+", text)
    return [p.strip() for p in parts if p and p.strip()]


def _find_markers(sent, markers):
    return [m for m in markers if m in sent]


def audit_defensive(draft_path, index_path, work_dir):
    draft = read_text(draft_path)
    index = load_json(index_path) or {}
    claims = index.get("claims", []) if isinstance(index, dict) else []
    limit_quotes = [c.get("quote", "") for c in claims
                    if isinstance(c, dict) and c.get("class") == "limit" and c.get("quote")]
    unverified = [c for c in claims if isinstance(c, dict) and c.get("class") == "unverified"]

    hits = []
    for lineno, line in enumerate(draft.splitlines(), 1):
        for sent in split_sentences(line):
            hm = _find_markers(sent, HEDGE_MARKERS)
            dm = _find_markers(sent, DEFECT_MARKERS)
            if not (hm or dm):
                continue
            # 该句是否与某个“有据限制”claim 的逐字 quote 有文本重叠（粗筛，供 Agent 复核）
            trace = any(_overlap(sent, q) for q in limit_quotes if q)
            hit = {
                "line": lineno,
                "sentence": sent[:400],
                "hedge_markers": hm,
                "defect_markers": dm,
                "trace_to_limit": trace,
                "agent_class": None,   # necessary_limit | reframe_question | reframe_suggestion | remove_defensive | keep
                "agent_note": "",
            }
            if dm and not trace:
                hit["hint"] = "疑似把未核实问题写成具体缺陷：核对台账 unverified 项，改写为开放问题或删除"
            elif hm and not trace:
                hit["hint"] = "无据退让候选：确认是否有台账 limit/negative 证据支撑，否则删除或改写为事实陈述"
            else:
                hit["hint"] = "有据限制候选：确认确为材料报告的设计边界/阴性结果/真实限制"
            hits.append(hit)

    report = {
        "draft": _rel(draft_path, os.getcwd()) if os.path.isabs(draft_path) else draft_path,
        "hits_total": len(hits),
        "unverified_claims": len(unverified),
        "hits": hits,
    }
    write_json(os.path.join(work_dir, "audit_report.json"), report)
    return report


def _overlap(sent, quote, min_tokens=4):
    """两个文本是否共享足够长的连续字符片段（粗筛证据重叠）。"""
    if not quote or not sent:
        return False
    q = quote.strip()
    if len(q) < 6:
        return q in sent
    # 取 quote 的 4-gram 是否出现在句中
    grams = set(q[i:i + min_tokens] for i in range(0, max(1, len(q) - min_tokens + 1)))
    return any(g in sent for g in grams)


# --------------------------------------------------------------------------- #
# 字数统计
# --------------------------------------------------------------------------- #

def count_units(text):
    cjk = len(re.findall(r"[\u4e00-\u9fff\u3400-\u4dbf]", text))
    latin = len(re.findall(r"[A-Za-z0-9]+(?:[-'][A-Za-z0-9]+)*", text))
    return {"cjk_chars": cjk, "latin_words": latin, "total": cjk + latin,
            "raw_chars": len(text.replace("\n", "").replace(" ", ""))}


# --------------------------------------------------------------------------- #
# Step 4：merge（把台账/审计/正文信息回填 result.json）
# --------------------------------------------------------------------------- #

_DELIVERABLE_HINTS = ("deliver", "discuss", "body", "manuscript", "text", "content",
                      "draft", "article", "paper", "output", "main", "正文", "讨论", "稿")
_FACTMAP_HINTS = ("fact", "source", "evidence", "claim", "trace", "ledger", "map", "证据", "来源", "溯源")
_LIMIT_HINTS = ("limit", "version", "scope", "range", "style", "constraint", "requirement",
                "word", "compliance", "格式", "范围", "文体", "字数", "版本")


def _is_deliverable_field(key_lower):
    return any(h in key_lower for h in _DELIVERABLE_HINTS) and "map" not in key_lower


def _is_fact_map_field(key_lower):
    return any(h in key_lower for h in _FACTMAP_HINTS)


def _is_limit_field(key_lower):
    return any(h in key_lower for h in _LIMIT_HINTS)


def _scope_from_case(oc):
    out = {}
    for k in ("style", "scope", "word_range", "word_count", "length", "audience", "language"):
        if k in oc:
            out[k] = oc[k]
    return out


def find_deliverable(output_dir):
    for name in ("discussion.md", "manuscript.md", "body.md", "draft.md"):
        p = os.path.join(output_dir, name)
        if os.path.isfile(p):
            return p
    # 退而求其次：任何 .md 文件
    try:
        for fn in sorted(os.listdir(output_dir)):
            if fn.lower().endswith(".md"):
                return os.path.join(output_dir, fn)
    except Exception:
        pass
    return None


def merge_reports(result_path, work_dir):
    result = load_json(result_path)
    if not isinstance(result, dict):
        result = {"case_id": "unknown"}
    ledger = load_json(os.path.join(work_dir, "material_index.json")) or {}
    audit = load_json(os.path.join(work_dir, "audit_report.json")) or {}
    meta = load_json(os.path.join(work_dir, "contract_meta.json")) or {}

    output_dir = os.path.dirname(result_path) or "."
    deliverable_path = find_deliverable(output_dir)
    text = read_text(deliverable_path) if deliverable_path else ""
    units = count_units(text)
    claims = ledger.get("claims", []) if isinstance(ledger, dict) else []

    # 按字段名语义回填契约字段，避免未知字段名漏填主产物/证据/范围
    for key in list(result.keys()):
        k = str(key).lower()
        if key in ("case_id", "status", "sources", "uncertainty", "pending_human",
                   "errors", "change_log", "runtime"):
            continue
        if _is_deliverable_field(k):
            result[key] = {
                "path": _rel(deliverable_path, output_dir) if deliverable_path else None,
                "text": text if text.strip() else None,
                "word_count": units,
                "complete": bool(deliverable_path and text.strip()),
            }
        elif _is_fact_map_field(k):
            result[key] = [
                {"claim_id": c.get("id"), "class": c.get("class"), "locator": c.get("locator"),
                 "quote": c.get("quote"), "disposition": c.get("disposition")}
                for c in claims if isinstance(c, dict)
            ]
        elif _is_limit_field(k) and isinstance(meta, dict):
            oc = meta.get("output_contract")
            base = None
            if isinstance(oc, dict):
                base = oc.get("version_limits") or oc.get("limits")
            if base is None:
                base = {"applied": meta.get("case_style") or _scope_from_case(oc or {})}
            result[key] = base

    # 保证恒有主产物键
    if "deliverable" not in result:
        result["deliverable"] = {
            "path": _rel(deliverable_path, output_dir) if deliverable_path else None,
            "text": text if text.strip() else None,
            "word_count": units,
            "complete": bool(deliverable_path and text.strip()),
        }

    # 合并台账冲突/缺口与审计结果
    if isinstance(ledger, dict):
        result["sources"] = result.get("sources") or []
        for c in ledger.get("claims", []):
            if isinstance(c, dict) and c.get("locator"):
                result["sources"].append(
                    {"claim_id": c.get("id"), "locator": c.get("locator"), "quote": c.get("quote")})
        for c in ledger.get("conflicts", []) or []:
            result.setdefault("uncertainty", []).append({"type": "conflict", "detail": c})
        for g in ledger.get("gaps", []) or []:
            result.setdefault("uncertainty", []).append({"type": "gap", "detail": g})

    # 审计结果：已处置项汇总到 uncertainty；未处置项给作者待复核，不阻塞 complete
    resolved = {}
    unresolved = []
    if isinstance(audit, dict):
        for h in audit.get("hits", []) or []:
            if not isinstance(h, dict):
                continue
            ac = h.get("agent_class")
            if ac:
                resolved[ac] = resolved.get(ac, 0) + 1
            else:
                unresolved.append({"line": h.get("line"),
                                   "sentence": (h.get("sentence") or "")[:160],
                                   "trace_to_limit": h.get("trace_to_limit")})
    if resolved:
        result.setdefault("uncertainty", []).append(
            {"type": "defensive_audit_resolved", "detail": resolved})
    if unresolved:
        result.setdefault("pending_human", []).append(
            {"type": "defensive_audit", "unresolved_hits": len(unresolved),
             "note": "最终正文仍含 %d 处防御性候选，建议作者复核是否保留" % len(unresolved),
             "detail": unresolved})
    result["uncertainty"] = result.get("uncertainty") or []

    # 状态判定：正文存在 + 台账无硬伤 → complete；审计候选只进 pending_human，不阻塞
    ledger_ok = validate_ledger(os.path.join(work_dir, "material_index.json")).get("ok", False)
    has_body = bool(deliverable_path and text.strip())
    if has_body and ledger_ok:
        result["status"] = "complete"
    elif has_body or ledger.get("claims"):
        result["status"] = "partial"
    else:
        result["status"] = "insufficient_evidence"

    result["runtime"] = dict(result.get("runtime") or {})
    result["runtime"]["finished_at"] = now_ts()
    result["change_log"] = result.get("change_log") or []
    result["change_log"].append({"ts": now_ts(), "step": "merge", "note": "合并台账/审计，status=%s" % result["status"]})
    write_json(result_path, result)
    return result


# --------------------------------------------------------------------------- #
# 自检（最小夹具，确定性）
# --------------------------------------------------------------------------- #

def selfcheck():
    import tempfile
    report = {"ok": False, "checks": []}
    try:
        base = tempfile.mkdtemp(prefix="discussion_skill_selftest_")
        inp = os.path.join(base, "input")
        out = os.path.join(base, "output")
        work = os.path.join(base, "work")
        os.makedirs(inp)

        case = {
            "id": "selftest-c01",
            "output_contract": {
                "deliverable": {"type": "object", "description": "讨论正文"},
                "fact_source_map": {"type": "array"},
                "version_limits": {"type": "object"},
            },
            "materials": {"research_records": "第 3 组在第 2 周得分更高（n=40）。"},
        }
        write_json(os.path.join(inp, "case.json"), case)
        with open(os.path.join(inp, "task.md"), "w", encoding="utf-8") as f:
            f.write("# 讨论起草测试任务\n")

        r0 = bootstrap_result(inp, out, work)
        report["checks"].append(("bootstrap", r0.get("status") in ("partial", "insufficient_evidence")))

        # 写一份带逐字 quote 的台账
        index_path = os.path.join(work, "material_index.json")
        index = load_json(index_path)
        index["claims"] = [{
            "id": "c1", "class": "limit", "layer": "limitation",
            "statement": "样本仅覆盖第 2 周随访。",
            "locator": "case.json#materials.research_records",
            "quote": "第 3 组在第 2 周得分更高（n=40）。",
            "disposition": "keep_as_boundary",
        }]
        write_json(index_path, index)
        report["checks"].append(("ledger", validate_ledger(index_path).get("ok")))

        # 写一份正文（含一句有据限制 + 一句无据退让）
        draft = ("本研究观察到第 3 组在第 2 周得分更高（n=40）。\n"
                 "本结果的适用性可能仅限于第 2 周随访这一时间窗。\n"
                 "此外，结果可能存在未测量的混杂因素。\n")
        draft_path = os.path.join(out, "discussion.md")
        with open(draft_path, "w", encoding="utf-8") as f:
            f.write(draft)

        aud = audit_defensive(draft_path, index_path, work)
        report["checks"].append(("audit_hits", aud.get("hits_total", 0) >= 1))

        merged = merge_reports(os.path.join(out, "result.json"), work)
        # 台账无硬伤 + 正文存在 → complete；未处置审计候选进 pending_human，不阻塞
        report["checks"].append(("merge", merged.get("status") == "complete"))
        report["checks"].append(("pending_human", any(p.get("type") == "defensive_audit"
                                for p in merged.get("pending_human", []))))

        rfinal = load_json(os.path.join(out, "result.json"))
        report["checks"].append(("contract_fields", all(k in rfinal for k in ("deliverable", "fact_source_map", "version_limits"))))
        report["checks"].append(("meta_fields", all(k in rfinal for k in ("case_id", "status", "sources", "uncertainty", "change_log"))))
    except Exception as exc:  # noqa: BLE001
        report["checks"].append(("exception", False))
        report["error"] = repr(exc)

    report["ok"] = bool(report["checks"]) and all(v for _, v in report["checks"])
    return report
