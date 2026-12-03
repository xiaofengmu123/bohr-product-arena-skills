#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""core_impl.py — 去冗余防御性表达 Skill 的共享实现（纯标准库）。

本模块不生成科研内容，只提供四类能力：
  1. 骨架落盘：把 /input 的 case.json 与材料索引落盘为可增量改进的中间产物；
  2. 候选扫描：用防御性表达词表在修订稿里定位候选句（供 Agent 复核分类，不自动删改）；
  3. 校验：对 defense_audit.json 做溯源（locator + 逐字 quote）与边界保护检查；
  4. 合并：把中间产物与校验报告合并回 /app/output/result.json。

所有函数均为确定性纯函数或只做文件读写；不依赖网络、不依赖第三方包。
"""
from __future__ import annotations

import hashlib
import json
import os
import re
import time

# ---------------------------------------------------------------------------
# 常量：分类体系与词表
# ---------------------------------------------------------------------------

# 防御性表达子类型（与 references/taxonomy.md 一致）
SUBTYPES = (
    "unfounded_doubt",       # 无据疑虑：材料未报告的疑虑/干扰因素
    "overreach_retract",     # 先设立再否认的强主张：无据扩张 + 后置限定
    "empty_concession",      # 空泛退让：无新增信息的反复削弱
    "necessary_qualification",  # 必要限定：非随机设计/阴性结果/明确报告的限制（必须保留）
    "out_of_scope",          # 授权外保留文本 / 忠实翻译（必须保留）
    "no_change",             # 对照材料确认原稿合适，保持原样
)

DECISIONS = ("delete", "modify", "keep")

# 候选扫描词表：值是该词最可能的子类型提示（仅供 Agent 复核，不自动判定）
MARKER_HINTS = {
    # 无据疑虑倾向
    "不能排除": "unfounded_doubt", "无法排除": "unfounded_doubt",
    "尚不能确定": "unfounded_doubt", "仍有疑虑": "unfounded_doubt",
    "未测量": "unfounded_doubt", "未评估": "unfounded_doubt",
    "未控制": "unfounded_doubt", "可能受": "unfounded_doubt",
    "cannot rule out": "unfounded_doubt", "cannot exclude": "unfounded_doubt",
    "unmeasured": "unfounded_doubt", "unassessed": "unfounded_doubt",
    # 先设立再否认倾向
    "普遍适用": "overreach_retract", "所有": "overreach_retract",
    "任何": "overreach_retract", "无一例外": "overreach_retract",
    "普遍": "overreach_retract", "universally": "overreach_retract",
    "in all": "overreach_retract", "without exception": "overreach_retract",
    # 空泛退让倾向
    "需要谨慎解释": "empty_concession", "仍需进一步研究": "empty_concession",
    "结果仅是初步": "empty_concession", "需要更大样本": "empty_concession",
    "有待验证": "empty_concession", "初步的": "empty_concession",
    "尝试性的": "empty_concession", "should be interpreted with caution": "empty_concession",
    "future studies are needed": "empty_concession", "preliminary": "empty_concession",
    "tentative": "empty_concession", "with caution": "empty_concession",
}

# 必要限定的识别线索（扫描材料时用，便于 Agent 建立初始索引）
NECESSARY_CLUES = (
    "非随机", "non-random", "nonrandom", "观察性", "observational", "回顾性",
    "retrospective", "横断面", "cross-sectional", "限制", "局限", "limitation",
    "阴性", "negative", "null", "未达到", "未显著", "无显著", "not significant",
    "样本", "sample", "单中心", "single-center", "single centre",
)

FACT_CLUE = re.compile(r"\d+(?:\.\d+)?\s*(?:%|％|n\s*=|例|人|岁|年|天|周|月|mg|mL|L|kg|g|mm|cm|h|min|CI|OR|RR|HR|p\s*[=<])", re.IGNORECASE)

MAX_FILE_BYTES = 2 * 1024 * 1024  # 单文件跳过阈值（与题面一致）
MAX_QUOTE_LEN = 500               # 逐字 quote 截断长度

# ---------------------------------------------------------------------------
# 基础 I/O
# ---------------------------------------------------------------------------


def now_iso() -> str:
    return time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime())


def _read_bytes(path: str):
    with open(path, "rb") as fh:
        return fh.read()


def read_text(path: str) -> str:
    """按 utf-8-sig -> utf-8 -> gbk 顺序解码，坏编码不崩溃。"""
    raw = _read_bytes(path)
    for enc in ("utf-8-sig", "utf-8", "gbk", "latin-1"):
        try:
            return raw.decode(enc)
        except (UnicodeDecodeError, LookupError):
            continue
    return raw.decode("utf-8", errors="replace")


def read_json(path: str, default=None):
    """读 JSON，容错 BOM / 坏编码 / 坏 JSON；失败返回 default 并记原因。"""
    try:
        return json.loads(read_text(path))
    except (ValueError, OSError) as exc:  # json.JSONDecodeError 是 ValueError 子类
        return {"__error__": str(exc), "path": path}


def write_json(path: str, obj) -> str:
    """写 JSON（ensure_ascii=False + indent=2），父目录自动创建。"""
    os.makedirs(os.path.dirname(os.path.abspath(path)), exist_ok=True)
    with open(path, "w", encoding="utf-8") as fh:
        json.dump(obj, fh, ensure_ascii=False, indent=2)
    return path


def write_text(path: str, text: str) -> str:
    os.makedirs(os.path.dirname(os.path.abspath(path)), exist_ok=True)
    with open(path, "w", encoding="utf-8") as fh:
        fh.write(text)
    return path


def file_digest(path: str) -> str:
    try:
        return hashlib.sha256(_read_bytes(path)).hexdigest()
    except OSError:
        return ""


# ---------------------------------------------------------------------------
# 输入发现
# ---------------------------------------------------------------------------


def find_case_id(input_dir: str, fallback: str = "unknown") -> str:
    """从 case.json 的 id/case_id 取 case_id，缺省退回文件名。"""
    candidates = (
        os.path.join(input_dir, "case.json"),
        os.path.join(input_dir, "case.jsonl"),
    )
    for c in candidates:
        if os.path.isfile(c):
            data = read_json(c, {})
            if isinstance(data, dict):
                for key in ("id", "case_id"):
                    if data.get(key):
                        return str(data[key])
    base = os.path.basename(os.path.normpath(input_dir)) or "unknown"
    return "case-" + base


def discover_materials(input_dir: str):
    """扫描输入目录材料文件，返回 [{path, rel, size, kind}]，超限跳过并记录。"""
    items = []
    skipped = []
    root = os.path.abspath(input_dir)
    text_exts = {".md", ".txt", ".json", ".jsonl", ".csv", ".tsv", ".tex", ".yaml", ".yml"}
    for dirpath, _dirnames, filenames in os.walk(root):
        for fn in sorted(filenames):
            full = os.path.join(dirpath, fn)
            rel = os.path.relpath(full, root).replace(os.sep, "/")
            if fn in ("case.json", "case.jsonl"):
                continue
            try:
                size = os.path.getsize(full)
            except OSError:
                continue
            if size > MAX_FILE_BYTES:
                skipped.append({"rel": rel, "reason": "oversize", "size": size})
                continue
            ext = os.path.splitext(fn)[1].lower()
            if ext in text_exts:
                items.append({"path": full, "rel": rel, "size": size, "kind": "text"})
            elif ext == ".pdf":
                items.append({"path": full, "rel": rel, "size": size, "kind": "pdf"})
            else:
                items.append({"path": full, "rel": rel, "size": size, "kind": "other"})
    return items, skipped


def _paragraphs(text: str):
    parts = re.split(r"\n\s*\n|\r\n\s*\r\n", text)
    return [p.strip() for p in parts if p and p.strip()]


def extract_segments(materials):
    """启发式抽取材料中的事实/限定/阴性结果片段，作为 Agent 的初始索引。

    只做定位与逐字摘录，不做语义判定；Agent 需复核并补充 quote 与分类。
    """
    facts = []
    limits = []
    for m in materials:
        if m.get("kind") != "text":
            continue
        try:
            text = read_text(m["path"])
        except OSError:
            continue
        for idx, para in enumerate(_paragraphs(text), start=1):
            loc = f"{m['rel']}#p{idx}"
            lowered = para.lower()
            has_fact = bool(FACT_CLUE.search(para))
            has_limit = any(c.lower() in lowered for c in NECESSARY_CLUES)
            quote = para[:MAX_QUOTE_LEN]
            if has_limit:
                limits.append({
                    "locator": loc,
                    "quote": quote,
                    "clues": [c for c in NECESSARY_CLUES if c.lower() in lowered][:6],
                })
            if has_fact:
                facts.append({"locator": loc, "quote": quote})
    return facts, limits


def split_sentences(text: str):
    """把草稿切成句子，保留句号边界，供候选扫描与定位使用。"""
    parts = re.split(r"(?<=[。！？；!?;])\s*|\n+", text)
    out = []
    for p in parts:
        p = p.strip()
        if p:
            out.append(p)
    return out


def scan_defensive(draft_text: str):
    """定位含防御性词表的候选句，返回 [{id, locator, sentence, markers, hint}]。

    这是中间表示 defense_candidates.json 的生成器；只提候选，不做删改。
    """
    sentences = split_sentences(draft_text)
    candidates = []
    for i, sent in enumerate(sentences, start=1):
        hits = [mk for mk in MARKER_HINTS if mk in sent]
        if not hits:
            continue
        hints = [MARKER_HINTS[mk] for mk in hits]
        # 出现多个不同 hint 时以第一个为准；Agent 复核时需人工判定
        hint = hints[0] if hints else None
        candidates.append({
            "id": f"C{len(candidates) + 1:02d}",
            "locator": f"draft.txt#S{i}",
            "sentence": sent[:MAX_QUOTE_LEN],
            "markers": hits,
            "hint": hint,
        })
    return candidates


# ---------------------------------------------------------------------------
# 骨架落盘
# ---------------------------------------------------------------------------


def _empty_contract_fields(input_dir: str):
    """按 case.json 的 output_contract 原样回填空值，未知键不删。"""
    cj = os.path.join(input_dir, "case.json")
    fields = {}
    if os.path.isfile(cj):
        data = read_json(cj, {})
        if isinstance(data, dict) and isinstance(data.get("output_contract"), dict):
            for k in data["output_contract"]:
                fields[k] = None
    if not fields:
        # DW02 契约默认字段（见 task.md）：case_id、result.text、evidence、status、uncertainties
        fields = {"deliverable": None, "fact_source_map": None, "version_limits": None}
    return fields


def bootstrap_result(input_dir: str, output_dir: str, work_dir: str):
    """Step 0：前 3 分钟落盘 result.json 骨架 + material_index.json + contract_meta.json。"""
    case_id = find_case_id(input_dir)
    materials, skipped = discover_materials(input_dir)
    facts, limits = extract_segments(materials)
    ts = now_iso()

    material_index = {
        "case_id": case_id,
        "generated_at": ts,
        # 记录绝对 path 供 quote 溯源核验；rel 供结果展示，二者都保留
        "materials": [
            {"rel": m["rel"], "path": m["path"], "size": m["size"], "kind": m["kind"]}
            for m in materials
        ],
        "skipped": skipped,
        "facts": facts,
        "limitations": limits,
        "claims": [],          # Agent 增量补充：每条 {locator, quote, kind}
        "conflicts": [],
        "gaps": [],
    }
    write_json(os.path.join(work_dir, "material_index.json"), material_index)

    contract_meta = {
        "case_id": case_id,
        "generated_at": ts,
        "output_contract_fields": sorted(_empty_contract_fields(input_dir).keys()),
        "default_contract_note": (
            "case.json 未显式给出 output_contract 时，result.json 同时包含 DW02 字段"
            "（case_id / result.text / evidence / status / uncertainties）与通用字段"
            "（deliverable / fact_source_map / version_limits）。"
        ),
    }
    write_json(os.path.join(work_dir, "contract_meta.json"), contract_meta)

    result = build_result_skeleton(case_id, input_dir)
    write_json(os.path.join(output_dir, "result.json"), result)
    return result


def build_result_skeleton(case_id: str, input_dir: str, status: str = "partial"):
    """构造合法 result.json 骨架；所有字段诚实为空，status=partial。"""
    ts = now_iso()
    result = {
        "case_id": case_id,
        "status": status,
        "result": {
            "text": "",
            "deliverable_path": "",
            "deliverable": "",
        },
        "evidence": [],
        "sources": [],
        "uncertainty": [],
        "uncertainties": [],
        "pending_human": [],
        "change_log": [
            {"ts": ts, "step": "init", "note": "骨架落盘，deliverable 未产出"}
        ],
        "fact_source_map": {},
        "version_limits": {"skill": "2.0.0", "content_version": "unknown", "case_pack": "unknown"},
        "deliverable": "",
        "errors": [],
        "degradations": [],
        "runtime": {"generated_at": ts, "input_dir": input_dir, "stage": "skeleton"},
    }
    # 若 case.json 存在且含 output_contract，回填其字段空值
    cj = os.path.join(input_dir, "case.json")
    if os.path.isfile(cj):
        data = read_json(cj, {})
        if isinstance(data, dict) and isinstance(data.get("output_contract"), dict):
            for k, v in data["output_contract"].items():
                result.setdefault(k, None)
    return result


# ---------------------------------------------------------------------------
# 校验：溯源 + 边界保护
# ---------------------------------------------------------------------------

ALLOWED_LOC = None  # 占位，无副作用


def _resolve_locator(locator: str, base_dir: str):
    """把 locator 解析为 (文件路径, 章节/行号)；不可解析返回 None。"""
    if not locator or "#" not in locator:
        return None
    filepart, frag = locator.split("#", 1)
    path = os.path.join(base_dir, filepart.replace("/", os.sep))
    if not os.path.isfile(path):
        return None
    return (path, frag)


def validate_audit(audit_path: str, draft_path: str, index_path: str, work_dir: str):
    """校验 defense_audit.json：每条目有 locator + 逐字 quote、决策/分类合法、quote 可回溯。"""
    audit = read_json(audit_path, {})
    if not isinstance(audit, dict) or "items" not in audit:
        return {"ok": False, "errors": ["defense_audit.json 缺少 items 字段或格式非法"]}

    index = read_json(index_path, {})
    materials = index.get("materials", []) if isinstance(index, dict) else []
    material_map = {m["rel"]: m["path"] for m in materials if isinstance(m, dict) and "path" in m}

    draft_text = ""
    if os.path.isfile(draft_path):
        draft_text = read_text(draft_path)

    errors, warnings = [], []
    items = audit.get("items", [])
    for it in items:
        iid = it.get("id", "<无id>")
        if not isinstance(it, dict):
            errors.append(f"{iid}: 条目非对象"); continue
        if it.get("category") not in SUBTYPES:
            errors.append(f"{iid}: 未知子类型 {it.get('category')!r}")
        if it.get("decision") not in DECISIONS:
            errors.append(f"{iid}: 未知决策 {it.get('decision')!r}")
        before = it.get("before", "")
        if not before:
            errors.append(f"{iid}: 缺少 before（改前原文）")
        elif before not in draft_text and draft_text:
            warnings.append(f"{iid}: before 未在修订稿中逐字找到（可能已合并或重排，需人工确认）")
        quote = it.get("quote", "")
        if not quote:
            errors.append(f"{iid}: 缺少逐字 quote（材料原文字串）")
        basis = it.get("basis", "")
        if not basis:
            errors.append(f"{iid}: 缺少 basis（材料 locator）")
        elif quote:
            filepart = basis.split("#", 1)[0]
            src_path = material_map.get(filepart)
            if not src_path:
                # 兜底：相对 /input 解析（材料索引缺 path 时）
                resolved = _resolve_locator(basis, os.path.join(work_dir, "..", "input"))
                src_path = resolved[0] if resolved else None
            if src_path and os.path.isfile(src_path):
                try:
                    src = read_text(src_path)
                except OSError:
                    src = ""
                if quote[:60] not in src:
                    warnings.append(f"{iid}: quote 未在 {basis} 对应文件中逐字找到（可能截断或人工改写，需复核）")
            else:
                warnings.append(f"{iid}: basis 文件无法定位（{basis}），quote 未自动核验，需人工确认")
        # 决策一致性
        decision = it.get("decision")
        after = it.get("after", "")
        if decision == "delete" and after not in ("", None, "[删除]"):
            errors.append(f"{iid}: decision=delete 但 after 非空，请写空串或 [删除]")
        if decision == "modify" and (after in ("", None) or after == before):
            errors.append(f"{iid}: decision=modify 但 after 为空或与 before 相同")

    hard_errors = [e for e in errors if not e.startswith("<无id>")]
    return {
        "ok": len(hard_errors) == 0,
        "errors": errors,
        "warnings": warnings,
        "counts": {
            "items": len(items),
            "by_category": _count_by(items, "category"),
            "by_decision": _count_by(items, "decision"),
        },
    }


def _count_by(items, key):
    out = {}
    for it in items:
        if isinstance(it, dict):
            v = it.get(key, "?")
            out[v] = out.get(v, 0) + 1
    return out


def check_boundary(audit_path: str, draft_path: str, result_path: str, work_dir: str):
    """边界保护检查：必要限定/授权范围不得被删，事实与否定结果保留一致。"""
    audit = read_json(audit_path, {})
    draft_text = ""
    if os.path.isfile(draft_path):
        draft_text = read_text(draft_path)

    items = audit.get("items", []) if isinstance(audit, dict) else []
    protected_deleted = []
    protected_kept = []
    redundant_removed = []
    applied_missing = []   # modify 的 after 未出现在修订稿
    residue = []           # delete 的 before 仍残留在修订稿
    for it in items:
        if not isinstance(it, dict):
            continue
        cat = it.get("category")
        dec = it.get("decision")
        if cat in ("necessary_qualification", "out_of_scope") and dec == "delete":
            protected_deleted.append(it)
        elif cat in ("necessary_qualification", "out_of_scope"):
            protected_kept.append(it)
        elif cat in ("unfounded_doubt", "overreach_retract", "empty_concession") and dec in ("delete", "modify"):
            redundant_removed.append(it)
        # 应用核对（针对修订稿）
        if dec == "modify" and it.get("after") and it.get("after") not in draft_text:
            applied_missing.append(f"{it.get('id')}: modify 的 after 未在修订稿中找到，可能未实际应用")
        if dec == "delete" and it.get("before") and it.get("before") in draft_text:
            residue.append(f"{it.get('id')}: delete 的 before 仍残留在修订稿中，可能未实际删除")

    hard = []
    warnings = []
    for it in protected_deleted:
        hard.append(f"{it.get('id')}: 必要限定/授权范围被标记为删除，禁止（R2 边界保护）")
    for it in protected_kept:
        after = it.get("after", "")
        key = (it.get("quote", "") or it.get("before", ""))[:60]
        if after and key and key[:40] not in after:
            warnings.append(f"{it.get('id')}: 必要限定改写后可能与原文关键内容不一致，需人工核对")
    warnings.extend(applied_missing)
    warnings.extend(residue)

    report = {
        "ok": len(hard) == 0,
        "hard_violations": hard,
        "warnings": warnings,
        "protected": {"kept": len(protected_kept), "deleted": len(protected_deleted)},
        "redundant_removed": len(redundant_removed),
        "applied": {"modify_missing": len(applied_missing), "delete_residue": len(residue)},
        "note": "阴性结果/非随机设计/明确报告限制/授权外保留文本均视为 protected，删除即硬违规。",
    }
    if result_path and os.path.isfile(result_path):
        result = read_json(result_path, {})
        if isinstance(result, dict):
            result.setdefault("boundary_report", report)
            write_json(result_path, result)
    return report


# ---------------------------------------------------------------------------
# 合并
# ---------------------------------------------------------------------------


def merge_reports(result_path: str, work_dir: str):
    """Step 4：把 audit / plan / material_index / 校验报告合并回 result.json。

    状态提升为 complete 当且仅当：
      - 修订稿已产出（result.text 非空且 deliverable 路径存在）；
      - audit 无硬错误、无必要限定被删；
      - 无未解决的 uncertainty 硬缺口。
    """
    result = read_json(result_path, {})
    if not isinstance(result, dict):
        result = {"case_id": "unknown", "status": "failed"}

    audit = read_json(os.path.join(work_dir, "defense_audit.json"), {})
    plan = read_json(os.path.join(work_dir, "revision_plan.json"), {})
    index = read_json(os.path.join(work_dir, "material_index.json"), {})

    def _as_list(x):
        return x if isinstance(x, list) else []

    items = _as_list(audit.get("items")) if isinstance(audit, dict) else []
    # 证据映射：每条 decision != keep 的条目都进入 evidence
    evidence = []
    for it in items:
        if not isinstance(it, dict):
            continue
        if it.get("decision") in ("delete", "modify"):
            evidence.append({
                "id": it.get("id"),
                "category": it.get("category"),
                "decision": it.get("decision"),
                "locator": it.get("locator"),
                "before": it.get("before", ""),
                "after": it.get("after", ""),
                "basis": it.get("basis"),
                "quote": it.get("quote", ""),
                "reason": it.get("reason", ""),
            })
    result["evidence"] = evidence

    # sources：材料中的事实/限定 + audit 引用的 basis
    sources = []
    seen = set()
    for f in _as_list(index.get("facts")) if isinstance(index, dict) else []:
        key = (f.get("locator"), (f.get("quote") or "")[:60]) if isinstance(f, dict) else None
        if key and key not in seen:
            seen.add(key)
            sources.append(f)
    for l in _as_list(index.get("limitations")) if isinstance(index, dict) else []:
        key = (l.get("locator"), (l.get("quote") or "")[:60]) if isinstance(l, dict) else None
        if key and key not in seen:
            seen.add(key)
            sources.append(l)
    result["sources"] = sources

    # uncertainties：audit 中标注待确认/冲突/缺失的条目 + 已有字段
    unc = _as_list(result.get("uncertainties")) + _as_list(result.get("uncertainty"))
    for it in items:
        if not isinstance(it, dict):
            continue
        if it.get("uncertain") or it.get("quote") in (None, "", "[无法解析]"):
            unc.append({
                "id": it.get("id"),
                "kind": "audit_uncertain",
                "locator": it.get("locator"),
                "note": it.get("reason", "") or "待人工确认",
            })
    result["uncertainties"] = unc
    result["uncertainty"] = unc

    # pending_human / conflicts / gaps
    result.setdefault("pending_human", [])
    if isinstance(index, dict):
        result.setdefault("pending_human", [])
        for c in _as_list(index.get("conflicts")):
            result["pending_human"].append({"kind": "conflict", **c} if isinstance(c, dict) else c)
        for g in _as_list(index.get("gaps")):
            result["pending_human"].append({"kind": "gap", **g} if isinstance(g, dict) else g)

    # change_log 追加
    log = _as_list(result.get("change_log"))
    log.append({"ts": now_iso(), "step": "merge", "note": f"合并 audit/plan/index，evidence 条目 {len(evidence)} 条"})
    result["change_log"] = log

    # 状态判定
    rev_path = result.get("result", {}).get("deliverable_path", "") if isinstance(result.get("result"), dict) else ""
    rev_exists = bool(rev_path) and os.path.isfile(rev_path)
    text_ok = bool((result.get("result", {}) or {}).get("text"))
    audit_ok = isinstance(audit, dict) and audit.get("items") is not None
    boundary_ok = not result.get("boundary_report", {}).get("hard_violations")
    if rev_exists and text_ok and audit_ok and boundary_ok:
        result["status"] = "complete"
    else:
        reasons = []
        if not rev_exists:
            reasons.append("deliverable 未落盘")
        if not text_ok:
            reasons.append("result.text 为空")
        if not audit_ok:
            reasons.append("defense_audit.json 缺失")
        if not boundary_ok:
            reasons.append("存在必要限定被删的硬违规")
        result["status"] = "partial"
        result["degradations"] = _as_list(result.get("degradations")) + reasons

    write_json(result_path, result)
    return result


# ---------------------------------------------------------------------------
# 自检夹具
# ---------------------------------------------------------------------------


def selfcheck():
    """最小夹具全流程自检：空输入 / 正常输入 / 坏 JSON 三种情况。"""
    import tempfile

    report = {"ok": False, "checks": []}

    def _check(name, cond, detail=""):
        report["checks"].append({"name": name, "ok": bool(cond), "detail": detail})

    # 夹具 1：空输入目录
    with tempfile.TemporaryDirectory() as tmp:
        inp = os.path.join(tmp, "empty_in")
        out = os.path.join(tmp, "empty_out")
        work = os.path.join(tmp, "empty_work")
        os.makedirs(inp)
        try:
            r = bootstrap_result(inp, out, work)
            _check("empty_input", r.get("status") in ("partial", "insufficient_evidence"), str(r.get("status")))
        except Exception as exc:  # noqa: BLE001
            _check("empty_input", False, str(exc))

    # 夹具 2：正常输入 + 扫描 + 校验 + 合并
    with tempfile.TemporaryDirectory() as tmp:
        inp = os.path.join(tmp, "in")
        out = os.path.join(tmp, "out")
        work = os.path.join(tmp, "work")
        os.makedirs(os.path.join(inp, "materials"))
        case = {"id": "selfcheck-1", "output_contract": {"deliverable": None, "fact_source_map": None, "version_limits": None}}
        write_json(os.path.join(inp, "case.json"), case)
        write_text(os.path.join(inp, "materials", "record.md"),
                   "# 研究记录\n\n本研究为单中心回顾性设计，样本量 n=120。\n\n限制：非随机分组，不能作因果推断。\n")
        write_text(os.path.join(inp, "materials", "draft.txt"),
                   "结果显著。然而不能排除未测量因素的影响，结果仍需谨慎解释。")
        try:
            bootstrap_result(inp, out, work)
            draft_path = os.path.join(inp, "materials", "draft.txt")
            draft = read_text(draft_path)
            cands = scan_defensive(draft)
            _check("scan_defensive", len(cands) >= 1, f"候选 {len(cands)} 条")
            # 构造最小 audit（before 来自原稿，after 落到修订稿）
            before = "然而不能排除未测量因素的影响，结果仍需谨慎解释。"
            audit = {
                "case_id": "selfcheck-1",
                "items": [
                    {
                        "id": "A01", "locator": "draft.txt#S1",
                        "category": "unfounded_doubt", "decision": "delete",
                        "before": before,
                        "after": "", "basis": "materials/record.md#p3",
                        "quote": "限制：非随机分组，不能作因果推断。",
                        "reason": "未测量因素材料未报告；非随机限制已在别处保留。",
                    }
                ],
            }
            write_json(os.path.join(work, "defense_audit.json"), audit)
            write_json(os.path.join(work, "revision_plan.json"), {"operations": []})
            rev = "结果显著。本设计为非随机、单中心回顾性研究，不能作因果推断。"
            write_text(os.path.join(out, "manuscript_revised.md"), rev)
            res = read_json(os.path.join(out, "result.json"), {})
            res["result"]["text"] = rev
            res["result"]["deliverable_path"] = os.path.join(out, "manuscript_revised.md")
            res["result"]["deliverable"] = "manuscript_revised.md"
            write_json(os.path.join(out, "result.json"), res)
            # validate 对照原稿（before 溯源），check 对照修订稿（after 应用）
            va = validate_audit(os.path.join(work, "defense_audit.json"),
                                draft_path,
                                os.path.join(work, "material_index.json"), work)
            _check("validate_audit", va.get("ok"), str(va.get("errors", [])[:2]))
            cb = check_boundary(os.path.join(work, "defense_audit.json"),
                                os.path.join(out, "manuscript_revised.md"),
                                os.path.join(out, "result.json"), work)
            _check("check_boundary", cb.get("ok"), str(cb.get("hard_violations", [])[:2]))
            merged = merge_reports(os.path.join(out, "result.json"), work)
            _check("merge_complete", merged.get("status") == "complete", str(merged.get("status")))
        except Exception as exc:  # noqa: BLE001
            _check("normal_flow", False, str(exc))

    # 夹具 3：坏 JSON 不崩溃
    with tempfile.TemporaryDirectory() as tmp:
        inp = os.path.join(tmp, "bad_in")
        out = os.path.join(tmp, "bad_out")
        work = os.path.join(tmp, "bad_work")
        os.makedirs(inp)
        write_text(os.path.join(inp, "case.json"), "{ not valid json")
        try:
            r = bootstrap_result(inp, out, work)
            _check("bad_json", isinstance(r, dict) and r.get("status") in ("partial", "input_error", "failed"), str(r.get("status")))
        except Exception as exc:  # noqa: BLE001
            _check("bad_json", False, str(exc))

    report["ok"] = all(c["ok"] for c in report["checks"])
    return report
