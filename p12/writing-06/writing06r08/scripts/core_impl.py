#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""core_impl.py — 讨论稿去冗余防御性表达 Skill 的共享实现（纯标准库）。

被 main.py 与 selftest.py 复用。本模块只做：输入发现、骨架落盘、防御性表达
候选扫描、证据溯源校验、边界保护与数字保留检查、报告合并、最小夹具自检。
不生成科研内容，不编造材料数据；所有取舍由 Agent 依据材料完成并留痕。
"""
from __future__ import annotations

import json
import os
import re
import tempfile
import time

MAX_FILE_BYTES = 2 * 1024 * 1024
ALLOWED_STATUS = {"complete", "partial", "insufficient_evidence", "input_error", "failed"}
EVIDENCE_REQUIRED_KEYS = ("change_id", "locator", "quote_before", "quote_after",
                          "kind", "reason", "material_refs", "status")
PRESERVE_REQUIRED_KEYS = ("id", "category", "quote", "disposition", "revised_quote")
EVIDENCE_KINDS = {"remove_hedge", "rephrase", "keep_limit", "keep_as_is", "restore"}

# 防御性表达候选标记（仅提示，取舍由 Agent 依据材料与编辑要求决定）
HEDGE_MARKERS = [
    "可能", "或许", "也许", "恐怕", "大概", "似乎", "未必", "不一定",
    "尚不", "尚需", "尚待", "尚未", "不能排除", "无法排除", "不能确定",
    "无法确定", "有待", "仍需", "需要进一步", "进一步证实", "进一步研究",
    "需要更多", "需要更大样本", "解释需谨慎", "应谨慎解释", "谨慎解读",
    "may ", "might ", "could ", "possibly", "potentially", "perhaps",
    "cannot rule out", "cannot be ruled out", "remains unclear", "remains unknown",
    "further studies are needed", "further research is needed",
    "should be interpreted with caution", "interpreted with caution",
    "needs to be confirmed", "remains to be confirmed",
]
OVERCLAIM_MARKERS = ["所有", "全部", "普遍", "任何", "始终", "无一例外", "all ", "every ", "universal"]
RETRACT_MARKERS = ["但", "然而", "不过", "可是", "but ", "however ", "nevertheless ", "yet "]
# 必要限定保护关键词（误删会触发保护告警）
PRESERVE_MARKERS = [
    "非随机", "non-random", "nonrandom", "observational", "观察性",
    "阴性", "negative", "null", "限制", "limitation", "局限性",
    "样本量", "sample size", "置信区间", "confidence interval", "confound",
    "混杂", "bias", "偏倚", "未发现", "未观察到", "无显著", "no significant",
    "not significant", "no association", "未相关", "未关联",
]
NUMBER_RE = re.compile(
    r"(?<![A-Za-z0-9_.])(?:\d+(?:\.\d+)?%?|\d{1,3}(?:,\d{3})+(?:\.\d+)?%?)(?![A-Za-z0-9_.])"
)


def now_ts() -> str:
    return time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime())


def norm(text: str) -> str:
    """空白归一化，用于逐字 quote 匹配时容忍换行/多空格。"""
    return re.sub(r"\s+", " ", text or "").strip()


def read_text(path: str, max_bytes: int = MAX_FILE_BYTES) -> str:
    if not path or not os.path.isfile(path):
        raise FileNotFoundError(str(path))
    size = os.path.getsize(path)
    if size > max_bytes:
        return ""
    with open(path, "rb") as f:
        raw = f.read()
    for enc in ("utf-8-sig", "utf-8", "gb18030", "latin-1"):
        try:
            return raw.decode(enc)
        except (UnicodeDecodeError, ValueError):
            continue
    return raw.decode("utf-8", errors="replace")


def safe_json(path: str):
    """返回 (data, error)。坏 JSON 返回 (None, err)，绝不抛异常。"""
    try:
        with open(path, "rb") as f:
            raw = f.read()
    except OSError as e:
        return None, str(e)
    try:
        return json.loads(raw.decode("utf-8-sig")), None
    except (UnicodeDecodeError, ValueError) as e:
        try:
            return json.loads(raw.decode("utf-8-sig", errors="ignore")), None
        except ValueError as e2:
            return None, "json: %s / %s" % (e, e2)


def write_json(path: str, obj) -> None:
    d = os.path.dirname(path)
    if d:
        os.makedirs(d, exist_ok=True)
    with open(path, "w", encoding="utf-8") as f:
        json.dump(obj, f, ensure_ascii=False, indent=2)


def discover_input(input_dir: str) -> dict:
    """扫描输入目录：识别 case.json / task.md / 材料，不假设固定文件名。"""
    out = {"case": None, "case_path": None, "case_err": None,
           "task_path": None, "materials": [], "errors": []}
    if not os.path.isdir(input_dir):
        out["errors"].append("input directory missing: %s" % input_dir)
        return out
    for root, dirs, files in os.walk(input_dir):
        dirs[:] = [d for d in dirs if d not in (".git", "__pycache__", ".parser", ".trash")]
        for name in sorted(files):
            p = os.path.join(root, name)
            low = name.lower()
            if low == "case.json":
                out["case_path"] = p
            elif low == "task.md":
                out["task_path"] = p
            elif low.endswith((".md", ".txt", ".json", ".csv", ".pdf")):
                try:
                    size = os.path.getsize(p)
                except OSError:
                    size = -1
                out["materials"].append({"path": p, "name": name, "size": size})
    if out["case_path"]:
        data, err = safe_json(out["case_path"])
        if err:
            out["case_err"] = err
            out["errors"].append("case.json 不可解析：%s" % err)
        else:
            out["case"] = data
    return out


def _extract_case_id(case: dict, case_path: str) -> str:
    if isinstance(case, dict):
        for k in ("id", "case_id", "challenge_id"):
            if case.get(k):
                return str(case[k])
    base = os.path.basename(case_path or "").replace(".json", "")
    return base or "unknown_case"


def _oc_fields(case: dict) -> list:
    if isinstance(case, dict) and isinstance(case.get("output_contract"), dict):
        return list(case["output_contract"].keys())
    return ["result", "evidence", "status", "uncertainties"]


def new_result_skeleton(case_id: str, oc_fields: list, status: str) -> dict:
    res = {
        "case_id": case_id,
        "result": {"text": "", "revision_summary": "", "unchanged": False},
        "evidence": [],
        "preserved_limits": [],
        "status": status,
        "sources": [],
        "uncertainties": [],
        "pending_human": [],
        "change_log": [],
        "errors": [],
        "degradations": [],
        "inputs": {
            "case_path": None,
            "materials": [],
            "original_draft_text": "",
            "original_draft_locator": None,
            "revised_draft_path": "/app/output/revised_discussion.md",
        },
    }
    for f in oc_fields:
        if f not in res:
            res[f] = None
    return res


def bootstrap_result(input_dir: str, output_dir: str, work_dir: str) -> dict:
    os.makedirs(work_dir, exist_ok=True)
    os.makedirs(output_dir, exist_ok=True)
    disc = discover_input(input_dir)
    case = disc["case"] if isinstance(disc["case"], dict) else {}
    case_id = _extract_case_id(case, disc["case_path"])
    oc_fields = _oc_fields(case)

    material_index = {
        "case_id": case_id,
        "materials": [],
        "claims": [],
        "citations": [],
        "conflicts": [],
        "gaps": [],
        "generated_at": now_ts(),
    }
    for i, m in enumerate(disc["materials"]):
        entry = {"id": "m%03d" % i, "path": m["path"], "name": m["name"],
                 "size": m["size"], "parse_status": "unread", "chars": 0, "text": None}
        try:
            txt = read_text(m["path"])
            entry["chars"] = len(txt)
            entry["text"] = txt[:50000]
            entry["parse_status"] = "ok" if txt else "empty_or_too_large"
        except FileNotFoundError:
            entry["parse_status"] = "missing"
        material_index["materials"].append(entry)

    contract_meta = {
        "case_id": case_id,
        "output_contract_fields": oc_fields,
        "errors": disc["errors"],
        "generated_at": now_ts(),
    }

    status = "partial"
    if disc["case_path"] is None and not case:
        status = "insufficient_evidence"
    if disc["case_err"]:
        status = "input_error"

    result = new_result_skeleton(case_id, oc_fields, status)
    result["inputs"]["case_path"] = disc["case_path"]
    result["inputs"]["materials"] = [m["path"] for m in disc["materials"]]
    result["errors"] = disc["errors"]
    result["change_log"].append({"ts": now_ts(), "step": "init",
                                 "note": "落盘 partial 骨架与材料索引"})

    write_json(os.path.join(work_dir, "material_index.json"), material_index)
    write_json(os.path.join(work_dir, "contract_meta.json"), contract_meta)
    write_json(os.path.join(output_dir, "result.json"), result)
    return {
        "case_id": case_id,
        "status": status,
        "output_contract_fields": oc_fields,
        "material_count": len(disc["materials"]),
        "errors": disc["errors"],
    }


def _match(marker: str, line: str) -> bool:
    if marker.isascii():
        return marker in line.lower()
    return marker in line


def scan_hedges(draft_path: str, work_dir: str) -> dict:
    """对稿件做防御性表达候选扫描，落盘 hedge_scan.json，仅提示不自动删改。"""
    if not draft_path or not os.path.isfile(draft_path):
        return {"ok": False, "error": "draft not found: %s" % draft_path}
    text = read_text(draft_path)
    lines = text.splitlines()
    candidates = []
    cid = 0
    for ln, line in enumerate(lines, 1):
        s = line.strip()
        if not s:
            continue
        kinds = []
        for mk in HEDGE_MARKERS:
            if _match(mk, s):
                kinds.append(("hedge", mk))
                break
        has_over = any(_match(m, s) for m in OVERCLAIM_MARKERS)
        has_retr = any(_match(m, s) for m in RETRACT_MARKERS)
        if has_over and has_retr:
            kinds.append(("overclaim_retract", "强主张+退让并存"))
        has_preserve = any(_match(m, s) for m in PRESERVE_MARKERS)
        for kind, mk in kinds:
            cid += 1
            candidates.append({
                "id": "hs%04d" % cid,
                "line": ln,
                "quote": s[:400],
                "kind": kind,
                "marker": mk,
                "has_preserve_marker": has_preserve,
                "decision": "pending",
                "decision_note": "",
            })
    report = {
        "draft": draft_path,
        "generated_at": now_ts(),
        "candidate_count": len(candidates),
        "candidates": candidates,
    }
    os.makedirs(work_dir, exist_ok=True)
    write_json(os.path.join(work_dir, "hedge_scan.json"), report)
    return {"ok": True, "candidate_count": len(candidates),
            "hedge_scan": os.path.join(work_dir, "hedge_scan.json")}


def _numbers(text: str) -> list:
    return NUMBER_RE.findall(text or "")


def _subseq_in(haystack: str, needle: str) -> bool:
    return norm(needle) != "" and norm(needle) in norm(haystack)


def validate_evidence(result_path: str, draft_path: str, work_dir: str) -> dict:
    """校验 evidence / preserved_limits 的 quote 是否落在原稿/修订稿中。"""
    res, err = safe_json(result_path)
    if err or not isinstance(res, dict):
        return {"ok": False, "error": "result.json 不可读：%s" % err, "issues": []}
    orig = norm(res.get("inputs", {}).get("original_draft_text", ""))
    revised = ""
    if draft_path and os.path.isfile(draft_path):
        revised = norm(read_text(draft_path))
    issues, warnings = [], []
    sources = []

    for i, ev in enumerate(res.get("evidence", []) or []):
        rid = ev.get("change_id") or "evidence[%d]" % i
        missing = [k for k in EVIDENCE_REQUIRED_KEYS if k not in ev or ev.get(k) is None]
        if missing:
            issues.append({"item": rid, "kind": "missing_keys", "detail": missing})
        if ev.get("kind") not in EVIDENCE_KINDS:
            warnings.append({"item": rid, "kind": "unknown_kind", "detail": ev.get("kind")})
        if orig and not _subseq_in(orig, ev.get("quote_before", "")):
            issues.append({"item": rid, "kind": "quote_before_not_in_original",
                           "detail": "quote_before 未在原稿中逐字找到"})
        if ev.get("status") == "pending":
            warnings.append({"item": rid, "kind": "pending_evidence",
                             "detail": "该改动证据待复核，合并时保留 partial"})
        for ref in ev.get("material_refs", []) or []:
            sources.append({"change_id": rid, "ref": ref})

    for j, pl in enumerate(res.get("preserved_limits", []) or []):
        pid = pl.get("id") or "preserved_limits[%d]" % j
        missing = [k for k in PRESERVE_REQUIRED_KEYS if k not in pl or pl.get(k) is None]
        if missing:
            issues.append({"item": pid, "kind": "preserve_missing_keys", "detail": missing})
        if orig and not _subseq_in(orig, pl.get("quote", "")):
            issues.append({"item": pid, "kind": "preserve_quote_not_in_original",
                           "detail": "保留项 quote 未在原稿中找到"})
        if pl.get("disposition") == "retained":
            if revised and not _subseq_in(revised, pl.get("quote", "")):
                warnings.append({"item": pid, "kind": "retained_quote_missing_in_revision",
                                 "detail": "声明保留的原句未在修订稿中找到（可能被误删）"})
        elif pl.get("disposition") == "rephrased":
            if revised and not _subseq_in(revised, pl.get("revised_quote", "")):
                warnings.append({"item": pid, "kind": "rephrased_quote_missing_in_revision",
                                 "detail": "改写后的保留句未在修订稿中找到"})

    report = {
        "ok": len(issues) == 0,
        "issue_count": len(issues),
        "warning_count": len(warnings),
        "issues": issues,
        "warnings": warnings,
        "sources": sources,
        "uncertainties": [{"item": w["item"], "reason": w["detail"]} for w in warnings],
    }
    os.makedirs(work_dir, exist_ok=True)
    write_json(os.path.join(work_dir, "evidence_report.json"), report)
    return report


def check_consistency(result_path: str, draft_path: str, work_dir: str) -> dict:
    """收口三查：契约完整、数字保留、必要限定保留、状态诚实、改动留痕。"""
    res, err = safe_json(result_path)
    if err or not isinstance(res, dict):
        return {"ok": False, "error": "result.json 不可读：%s" % err, "issues": []}
    issues, warnings = [], []
    orig = norm(res.get("inputs", {}).get("original_draft_text", ""))
    revised_text = res.get("result", {}).get("text", "")
    revised = norm(revised_text)
    if draft_path and os.path.isfile(draft_path):
        revised = norm(read_text(draft_path))

    if not res.get("case_id"):
        issues.append({"item": "case_id", "kind": "missing", "detail": "缺 case_id"})
    if res.get("status") not in ALLOWED_STATUS:
        issues.append({"item": "status", "kind": "invalid", "detail": res.get("status")})
    if not revised:
        issues.append({"item": "result.text", "kind": "empty", "detail": "修订稿正文为空"})
    if not isinstance(res.get("evidence"), list):
        issues.append({"item": "evidence", "kind": "not_list", "detail": "evidence 应为列表"})

    # 数字保留核对（警告，需 Agent 逐一确认是否有依据删除）
    orig_nums, rev_nums = _numbers(orig), _numbers(revised)
    missing_nums = sorted(set(orig_nums) - set(rev_nums))
    if missing_nums:
        warnings.append({"item": "numbers", "kind": "numbers_missing_from_revision",
                         "detail": missing_nums[:30]})

    # 必要限定关键词保护（警告）
    for mk in PRESERVE_MARKERS:
        if _match(mk, orig) and not _match(mk, revised):
            warnings.append({"item": "preserve_marker", "kind": "preserve_marker_missing",
                             "detail": "原稿含必要限定关键词“%s”，修订稿未找到" % mk})

    # 改动留痕
    for i, cl in enumerate(res.get("change_log", []) or []):
        if not all(k in cl for k in ("ts", "step", "note")):
            issues.append({"item": "change_log[%d]" % i, "kind": "incomplete",
                           "detail": "change_log 条目缺 ts/step/note"})

    # output_contract 字段（从 contract_meta 校验存在性）
    meta, _ = safe_json(os.path.join(work_dir, "contract_meta.json"))
    if isinstance(meta, dict):
        for f in meta.get("output_contract_fields", []):
            if f not in res:
                issues.append({"item": "output_contract.%s" % f, "kind": "missing_field",
                               "detail": "output_contract 字段缺失"})

    # 状态诚实性：有 pending 证据或 pending_human 时不得 complete
    if res.get("status") == "complete":
        has_pending_ev = any(e.get("status") == "pending" for e in (res.get("evidence") or []))
        if has_pending_ev or res.get("pending_human"):
            issues.append({"item": "status", "kind": "status_too_strong",
                           "detail": "存在待复核项但 status=complete，应降为 partial"})

    report = {
        "ok": len(issues) == 0,
        "issue_count": len(issues),
        "warning_count": len(warnings),
        "issues": issues,
        "warnings": warnings,
        "missing_numbers": missing_nums,
        "uncertainties": [{"item": w["item"], "reason": w["detail"]} for w in warnings],
    }
    os.makedirs(work_dir, exist_ok=True)
    write_json(os.path.join(work_dir, "check_report.json"), report)
    return report


def _dedupe(items: list) -> list:
    seen, out = set(), []
    for it in items or []:
        key = json.dumps(it, ensure_ascii=False, sort_keys=True)
        if key not in seen:
            seen.add(key)
            out.append(it)
    return out


def merge_reports(result_path: str, work_dir: str) -> dict:
    """把 evidence/check 报告合并回 result.json，自动回填 sources/uncertainties 并判状态。"""
    res, err = safe_json(result_path)
    if err or not isinstance(res, dict):
        return {"ok": False, "error": "result.json 不可读：%s" % err}
    ev, _ = safe_json(os.path.join(work_dir, "evidence_report.json"))
    chk, _ = safe_json(os.path.join(work_dir, "check_report.json"))
    ev, chk = (ev if isinstance(ev, dict) else {}), (chk if isinstance(chk, dict) else {})

    res["sources"] = _dedupe((res.get("sources") or []) + (ev.get("sources") or []))
    new_unc = _dedupe((res.get("uncertainties") or []) + (ev.get("uncertainties") or [])
                      + (chk.get("uncertainties") or []))
    res["uncertainties"] = new_unc

    has_text = bool((res.get("result") or {}).get("text", "").strip())
    issues = len((ev.get("issues") or [])) + len((chk.get("issues") or []))
    has_pending_ev = any(e.get("status") == "pending" for e in (res.get("evidence") or []))
    if has_text and issues == 0 and not res.get("pending_human") and not has_pending_ev:
        new_status = "complete"
    elif has_text:
        new_status = "partial"
    else:
        new_status = res.get("status") or "partial"
    old_status = res.get("status")
    res["status"] = new_status
    res["change_log"].append({
        "ts": now_ts(),
        "step": "merge",
        "note": "合并 evidence/check 报告；status %s -> %s（issues=%d）" % (old_status, new_status, issues),
    })
    write_json(result_path, res)
    return {"ok": True, "status": new_status, "issues": issues,
            "uncertainties_added": len(new_unc)}


def selfcheck() -> dict:
    """最小夹具自检：空输入、坏 JSON、正常稿件扫描与证据校验、合并。"""
    tmp = tempfile.mkdtemp(prefix="dehedge_selftest_")
    inp = os.path.join(tmp, "input")
    out = os.path.join(tmp, "output")
    work = os.path.join(tmp, "work")
    os.makedirs(inp, exist_ok=True)
    checks = []

    # 1) 空输入 -> insufficient_evidence 且不抛异常
    r = bootstrap_result(inp, out, work)
    checks.append(("empty_input_status", r.get("status") == "insufficient_evidence"))

    # 2) 坏 JSON -> input_error
    with open(os.path.join(inp, "case.json"), "w", encoding="utf-8") as f:
        f.write("{not valid json")
    r = bootstrap_result(inp, out, work)
    checks.append(("bad_json_status", r.get("status") == "input_error"))

    # 3) 正常稿件 + 防御性表达扫描
    draft = (
        "受试者均为非随机入组。\n"
        "结果可能受到未测量混杂因素的影响。\n"
        "所有患者均适用该结论，但这可能不适用于其他人群。\n"
        "结果仍需500例样本进一步证实。\n"
        "两组差异无显著统计学意义（P=0.42）。"
    )
    dp = os.path.join(work, "draft.md")
    with open(dp, "w", encoding="utf-8") as f:
        f.write(draft)
    scan = scan_hedges(dp, work)
    checks.append(("scan_found_candidates", scan.get("candidate_count", 0) >= 2))

    # 4) 证据校验：quote 命中 + 数字保留警告（删除含 500 的空泛退让句）
    res_path = os.path.join(out, "result.json")
    res, _ = safe_json(res_path)
    res["inputs"]["original_draft_text"] = draft
    res["result"]["text"] = draft.replace("结果仍需500例样本进一步证实。\n", "")
    res["evidence"] = [{
        "change_id": "c1", "locator": "draft.md:2",
        "quote_before": "结果可能受到未测量混杂因素的影响。",
        "quote_after": "结果未受材料报告的混杂因素影响。",
        "kind": "remove_hedge", "reason": "材料未报告该混杂因素，属无据疑虑",
        "material_refs": ["m000"], "status": "confirmed",
    }]
    res["preserved_limits"] = [{
        "id": "p1", "category": "negative_result",
        "quote": "两组差异无显著统计学意义（P=0.42）。",
        "disposition": "retained", "revised_quote": "",
    }]
    write_json(res_path, res)
    ev = validate_evidence(res_path, None, work)
    checks.append(("evidence_ok", ev.get("ok") is True))
    chk = check_consistency(res_path, None, work)
    checks.append(("check_has_number_warning", any(
        w["kind"] == "numbers_missing_from_revision" for w in chk.get("warnings", []))))

    # 5) 合并 -> complete（quote 命中原稿，无 issue）
    merged = merge_reports(res_path, work)
    checks.append(("merge_complete", merged.get("status") == "complete"))

    ok = all(v for _, v in checks)
    return {"ok": ok, "checks": [{"name": n, "pass": v} for n, v in checks], "tmp": tmp}


if __name__ == "__main__":
    import sys
    rep = selfcheck()
    print(json.dumps(rep, ensure_ascii=False, indent=2))
    sys.exit(0 if rep.get("ok") else 1)
