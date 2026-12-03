#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""core_impl.py — 讨论起草 Skill 的共享实现（纯标准库）。

本模块不生成科研内容：只负责
  1) 落盘 result.json 骨架与材料索引（先落盘、再增量）；
  2) 对讨论正文做"防御性表达扫描"与"契约一致性检查"；
  3) 把扫描/检查报告合并回 result.json；
  4) 最小夹具自检。

设计取向（与"通用学术写作引擎"的区别）：
  - 中间表示是 **claim ledger**（主张分类账），而不是贴在正文里的 [S:]/[C:] 标记；
  - 正文交付物保持干净可编辑（本题要求正文不附来源表/自评表），溯源只进 result.json；
  - 校验顺序是"分类 -> 起草 -> 防御性回扫 -> 契约检查"，防御性回扫是独立的收口闸门。
"""

from __future__ import annotations

import hashlib
import json
import os
import re
import time

# --------------------------------------------------------------------------
# 常量与分类学
# --------------------------------------------------------------------------

CLAIM_KINDS = ("FACT", "LIMIT", "QUERY", "FUTURE", "UNSUPPORTED")

# 主张分类：对应评分维度
#   FACT       研究事实（材料明确报告/观测到）            -> 直接陈述，可溯源
#   LIMIT      有据限制（材料报告的阴性结果/设计边界/局限）-> 保留，按其原文口径
#   QUERY      待核实问题（提纲中的开放问题/待证假设）     -> 只能作"开放问题/未来方向"
#   FUTURE     未来建议                                  -> 放入未来方向，不混作缺陷
#   UNSUPPORTED 材料未报告                                -> 删除或 [待确认]，绝不硬填

# 防御性表达特征：把"待核实问题"改写成"研究缺陷"的高危句式
DEFECT_PATTERNS = [
    re.compile(r"本研究(未能|未|没有|无法|尚未|不能|未能够)?(排除|控制|校正|测量|评估|验证|考虑|记录|收集|比较|区分)"),
    re.compile(r"(未能|无法|不能|尚不能|未能够)(排除|控制|校正|验证|确定|区分)"),
    re.compile(r"(本研究|本实验|本项工作|当前研究)(的)?(缺陷|不足|局限|问题)(在于|是|包括|主要)"),
    re.compile(r"(这是|构成)(本研究的)?(一个|一项)?(缺陷|不足|局限)"),
]

# 无据退让性措辞：材料未报告却以"可能/不排除/尚不清楚"弱化有据结论
HEDGE_PATTERNS = [
    re.compile(r"可能是由于"),
    re.compile(r"可能(是|源于|由于|存在|受|与|导致)"),
    re.compile(r"或许|也许|大概|恐怕"),
    re.compile(r"不排除|不能排除|无法排除|尚不能排除|难以排除"),
    re.compile(r"尚不清楚|尚不明确|仍不清楚|仍不明确|无法确定|不能确定|难以确定"),
    re.compile(r"有待(进一步|后续|更多)"),
    re.compile(r"需要(进一步|更多|更深入|后续)"),
]

# 正文交付物禁止出现的内联标记（溯源只进 result.json，不进正文）
INLINE_MARKER = re.compile(r"\[[SC]:[^\]]*\]")

# 不应出现在正文末尾的附注性章节
ANNOTATION_HEADING = re.compile(
    r"^#{1,6}\s*(来源|自评|证据|参考文献|References|Sources|Self[- ]?assessment)",
    re.MULTILINE,
)

MAX_FILE_BYTES = 2 * 1024 * 1024  # 单文件大小上限，超限跳过并记录


# --------------------------------------------------------------------------
# 基础工具
# --------------------------------------------------------------------------

def _iso_ts() -> str:
    return time.strftime("%Y-%m-%dT%H:%M:%S%z")


def ensure_dir(path: str) -> None:
    os.makedirs(path, exist_ok=True)


def read_text(path: str) -> str:
    """按 utf-8-sig / utf-8 / gb18030 顺序容错解码，最终以 replace 兜底。"""
    if not path or not os.path.exists(path):
        return ""
    data = open(path, "rb").read()
    for enc in ("utf-8-sig", "utf-8", "gb18030"):
        try:
            return data.decode(enc)
        except (UnicodeDecodeError, LookupError):
            continue
    return data.decode("utf-8", errors="replace")


def read_json(path: str):
    """容错读 JSON；缺失/坏 JSON 返回 None。"""
    if not path or not os.path.exists(path):
        return None
    text = read_text(path)
    if not text.strip():
        return None
    try:
        return json.loads(text)
    except Exception:
        return None


def write_json(path: str, obj) -> None:
    ensure_dir(os.path.dirname(path))
    tmp = path + ".tmp"
    with open(tmp, "w", encoding="utf-8") as f:
        json.dump(obj, f, ensure_ascii=False, indent=2)
    os.replace(tmp, path)


def _sha256(text: str) -> str:
    return hashlib.sha256(text.encode("utf-8")).hexdigest()


# --------------------------------------------------------------------------
# 输入发现
# --------------------------------------------------------------------------

def _walk_files(root: str):
    """列出目录下所有文件（按大小过滤超限项），返回 (relpath, abspath, size, skipped)。"""
    out = []
    skipped = []
    if not os.path.isdir(root):
        return out, skipped
    for dirpath, _dirs, files in os.walk(root):
        for name in files:
            abspath = os.path.join(dirpath, name)
            try:
                size = os.path.getsize(abspath)
            except OSError:
                continue
            rel = os.path.relpath(abspath, root).replace("\\", "/")
            if size > MAX_FILE_BYTES:
                skipped.append({"file": rel, "reason": f"超过 {MAX_FILE_BYTES} 字节上限"})
                continue
            out.append((rel, abspath, size))
    return out, skipped


def find_case_and_task(input_dir: str):
    """发现 case.json / task.md / 材料文件。返回 (case_path, task_path, extra_files)。

    识别顺序（不假设固定文件名）：
      case.json -> input.json -> cases/*/input.json（取第一个）
      task.md -> common/task.md
    """
    case_path = None
    task_path = None
    extra = []

    candidates = [
        os.path.join(input_dir, "case.json"),
        os.path.join(input_dir, "input.json"),
    ]
    for cand in candidates:
        if os.path.isfile(cand):
            case_path = cand
            break

    if case_path is None:
        cases_dir = os.path.join(input_dir, "cases")
        if os.path.isdir(cases_dir):
            for entry in sorted(os.listdir(cases_dir)):
                p = os.path.join(cases_dir, entry, "input.json")
                if os.path.isfile(p):
                    case_path = p
                    break

    for cand in (
        os.path.join(input_dir, "task.md"),
        os.path.join(input_dir, "common", "task.md"),
    ):
        if os.path.isfile(cand):
            task_path = cand
            break

    files, skipped = _walk_files(input_dir)
    case_rel = os.path.relpath(case_path, input_dir).replace("\\", "/") if case_path else None
    task_rel = os.path.relpath(task_path, input_dir).replace("\\", "/") if task_path else None
    for rel, _abspath, _size in files:
        if rel in (case_rel, task_rel):
            continue
        extra.append(rel)

    return case_path, task_path, extra, skipped


def extract_case_id(case_obj, case_path: str) -> str:
    if isinstance(case_obj, dict):
        for key in ("id", "case_id", "caseId"):
            if case_obj.get(key):
                return str(case_obj[key])
    if case_path:
        base = os.path.basename(case_path)
        if base.lower().endswith(".json"):
            base = base[:-5]
        if base and base not in ("input", "case"):
            return base
    return "unknown"


def extract_output_contract(case_obj) -> dict:
    """从 case.json 抽取 output_contract；容错多种键名。"""
    if not isinstance(case_obj, dict):
        return {}
    for key in ("output_contract", "outputContract", "output", "output_spec"):
        if isinstance(case_obj.get(key), dict):
            return dict(case_obj[key])
    # 兼容把契约放在 task 字段里的情况
    task = case_obj.get("task")
    if isinstance(task, dict):
        for key in ("output_contract", "outputContract", "output_spec"):
            if isinstance(task.get(key), dict):
                return dict(task[key])
    return {}


# --------------------------------------------------------------------------
# Step 0：骨架落盘
# --------------------------------------------------------------------------

def bootstrap_result(input_dir: str, output_dir: str, work_dir: str) -> dict:
    ensure_dir(output_dir)
    ensure_dir(work_dir)
    ts = _iso_ts()

    case_path, task_path, extra, skipped = find_case_and_task(input_dir)
    case_obj = None
    case_err = None
    if case_path:
        case_obj = read_json(case_path)
        if case_obj is None:
            case_err = "case.json 无法解析为合法 JSON"

    contract = extract_output_contract(case_obj) if case_obj else {}
    case_id = extract_case_id(case_obj, case_path)

    errors, degradations = [], []
    if skipped:
        degradations.extend(skipped)

    status = "partial"
    if case_path is None:
        status = "insufficient_evidence"
        errors.append("输入目录未发现 case.json / input.json")
        case_id = os.path.basename(os.path.normpath(input_dir)) or "unknown"
    elif case_obj is None:
        status = "input_error"
        errors.append(case_err or "case.json 无法解析")

    # 默认交付字段：本题主产物为可编辑讨论正文
    default_fields = {"deliverable": "discussion.md"}
    contract_full = dict(contract)
    for k, v in default_fields.items():
        contract_full.setdefault(k, v)

    result = {"case_id": case_id, "status": status}
    # 原样回填 output_contract 全部键：未知键不删不改名，值先保留契约默认值
    for k, v in contract_full.items():
        result[k] = v
    result.update({
        "sources": [],
        "uncertainty": [],
        "pending_human": [],
        "change_log": [{"ts": ts, "step": "init", "note": "落盘 result.json 骨架与材料索引"}],
        "errors": errors,
        "degradations": degradations,
        "runtime": {"started_at": ts},
    })
    write_json(os.path.join(output_dir, "result.json"), result)

    index = {
        "case_id": case_id,
        "input_files": [],
        "claims": [],
        "conflicts": [],
        "gaps": [],
    }
    if case_path:
        index["input_files"].append({"role": "case", "path": os.path.relpath(case_path, input_dir).replace("\\", "/")})
    if task_path:
        index["input_files"].append({"role": "task", "path": os.path.relpath(task_path, input_dir).replace("\\", "/")})
    for rel in extra:
        index["input_files"].append({"role": "material", "path": rel})
    write_json(os.path.join(work_dir, "claim_ledger.json"), index)

    write_json(os.path.join(work_dir, "contract_meta.json"), {
        "case_id": case_id,
        "contract": contract_full,
        "case_path": case_path,
        "task_path": task_path,
        "extra_files": extra,
        "skipped_files": skipped,
        "bootstrapped_at": ts,
    })

    return result


# --------------------------------------------------------------------------
# 防御性表达扫描
# --------------------------------------------------------------------------

def _ngrams(s: str, n: int):
    s = re.sub(r"\s+", "", s)
    if not s:
        return set()
    if len(s) < n:
        return {s}
    return {s[i:i + n] for i in range(len(s) - n + 1)}


def _overlap_ratio(a: str, b: str) -> float:
    na = _ngrams(a, 3) | _ngrams(a, 4)
    nb = _ngrams(b, 3) | _ngrams(b, 4)
    if not na or not nb:
        return 0.0
    return len(na & nb) / min(len(na), len(nb))


def _find_basis(sentence: str, claims, kinds, threshold: float = 0.12):
    hits = []
    for c in claims:
        if not isinstance(c, dict):
            continue
        if c.get("kind") not in kinds:
            continue
        quote = c.get("quote") or ""
        if not quote:
            continue
        if _overlap_ratio(sentence, quote) >= threshold:
            hits.append(c)
    return hits


def _split_sentences(text: str):
    # 去掉标题行后按句末标点/换行切分
    text = re.sub(r"^#{1,6}\s+.*$", "", text, flags=re.MULTILINE)
    parts = re.split(r"[。！？!?；;\n]+", text)
    return [p.strip() for p in parts if p.strip()]


def scan_defensive(draft_path: str, ledger_path: str, work_dir: str) -> dict:
    draft = read_text(draft_path)
    ledger = read_json(ledger_path) or {}
    claims = ledger.get("claims") or []

    findings = []
    sentences = _split_sentences(draft)
    for idx, sent in enumerate(sentences):
        if INLINE_MARKER.search(sent):
            findings.append({
                "severity": "medium",
                "code": "inline_marker",
                "sentence": sent[:120],
                "note": "正文出现 [S:]/[C:] 溯源标记；本题正文应保持干净，溯源只进 result.json",
            })
        defect_hit = any(p.search(sent) for p in DEFECT_PATTERNS)
        hedge_hit = any(p.search(sent) for p in HEDGE_PATTERNS)
        if defect_hit:
            basis = _find_basis(sent, claims, kinds=("LIMIT", "QUERY"))
            if any(c.get("kind") == "LIMIT" for c in basis):
                continue  # 有据限制，合法
            if any(c.get("kind") == "QUERY" for c in basis):
                findings.append({
                    "severity": "high",
                    "code": "query_inflated_to_defect",
                    "sentence": sent[:160],
                    "basis": [c.get("claim_id") for c in basis if c.get("kind") == "QUERY"],
                    "note": "提纲中的待核实问题被改写为研究缺陷；应降级为开放问题或未来方向",
                })
            else:
                findings.append({
                    "severity": "high",
                    "code": "unsupported_defect",
                    "sentence": sent[:160],
                    "note": "正文声称研究缺陷/局限，但材料无对应报告；删除或标注 [待确认]",
                })
        elif hedge_hit:
            basis = _find_basis(sent, claims, kinds=("LIMIT", "QUERY"))
            if not basis:
                findings.append({
                    "severity": "medium",
                    "code": "unsupported_hedge",
                    "sentence": sent[:160],
                    "note": "退让性措辞无材料依据，会弱化有据结论；按材料力度重写",
                })

    # 附注章节检查
    if ANNOTATION_HEADING.search(draft):
        findings.append({
            "severity": "medium",
            "code": "annotation_section",
            "sentence": "",
            "note": "正文末尾疑似出现来源表/自评表；本题要求正文不另附来源表或自评表",
        })

    report = {
        "draft_path": draft_path,
        "draft_sha256": _sha256(draft) if draft else None,
        "sentences_scanned": len(sentences),
        "findings": findings,
        "count_by_code": {},
        "generated_at": _iso_ts(),
    }
    for f in findings:
        report["count_by_code"][f["code"]] = report["count_by_code"].get(f["code"], 0) + 1
    write_json(os.path.join(work_dir, "scan_report.json"), report)
    return report


# --------------------------------------------------------------------------
# 契约一致性检查
# --------------------------------------------------------------------------

def count_words(text: str) -> int:
    zh = len(re.findall(r"[\u4e00-\u9fff]", text))
    lat = len(re.findall(r"[A-Za-z0-9]+(?:[.\-][A-Za-z0-9]+)*", text))
    return zh + lat


def _coerce_int(v):
    try:
        return int(v)
    except (TypeError, ValueError):
        return None


def check_consistency(draft_path: str, ledger_path: str, result_path: str, work_dir: str) -> dict:
    draft = read_text(draft_path)
    ledger = read_json(ledger_path) or {}
    result = read_json(result_path) or {}

    issues = []
    word_count = count_words(draft)
    if not draft.strip():
        issues.append({"severity": "high", "code": "draft_empty", "note": "讨论正文为空"})

    # 字数范围（从 result.json 或 contract 的常见键读取，不假设键名）
    lo = hi = None
    for key in ("word_count_min", "word_min", "min_words"):
        if key in result:
            lo = _coerce_int(result.get(key))
            break
    for key in ("word_count_max", "word_max", "max_words"):
        if key in result:
            hi = _coerce_int(result.get(key))
            break
    if lo is not None and word_count < lo:
        issues.append({"severity": "medium", "code": "under_length",
                       "note": f"正文字数 {word_count} 低于下限 {lo}"})
    if hi is not None and word_count > hi:
        issues.append({"severity": "medium", "code": "over_length",
                       "note": f"正文字数 {word_count} 高于上限 {hi}"})

    # result.json 基本契约
    if result is None:
        issues.append({"severity": "high", "code": "result_invalid", "note": "result.json 无法解析"})
    else:
        if not result.get("case_id"):
            issues.append({"severity": "high", "code": "missing_case_id", "note": "result.json 缺 case_id"})

    # 正文交付物与溯源分离：正文不得含来源/自评章节，已在 scan 检查
    # 这里核验 ledger 引用完整性
    claims = ledger.get("claims") or []
    sources = result.get("sources") or [] if result else []
    if sources:
        claim_ids = {c.get("claim_id") for c in claims if isinstance(c, dict)}
        for s in sources:
            if not isinstance(s, dict):
                continue
            cid = s.get("claim_id")
            if cid and cid not in claim_ids:
                issues.append({"severity": "medium", "code": "dangling_source",
                               "note": f"result.json sources 引用了账本中不存在的 claim_id {cid}"})

    report = {
        "word_count": word_count,
        "issues": issues,
        "generated_at": _iso_ts(),
    }
    write_json(os.path.join(work_dir, "check_report.json"), report)
    return report


# --------------------------------------------------------------------------
# 合并报告
# --------------------------------------------------------------------------

_SEVERITY_ORDER = {"high": 3, "medium": 2, "low": 1}


def merge_reports(result_path: str, work_dir: str, draft_path: str = None) -> dict:
    result = read_json(result_path)
    if not isinstance(result, dict):
        result = {"status": "failed", "errors": ["result.json 无法解析"]}
    scan = read_json(os.path.join(work_dir, "scan_report.json")) or {}
    check = read_json(os.path.join(work_dir, "check_report.json")) or {}

    findings = []
    for f in (scan.get("findings") or []):
        findings.append(f)
    for f in (check.get("issues") or []):
        findings.append(f)

    # 把发现写回 uncertainty（不覆盖已有手工项）
    uncertainty = list(result.get("uncertainty") or [])
    existing_keys = {json.dumps(u, ensure_ascii=False, sort_keys=True) for u in uncertainty}
    for f in findings:
        entry = {
            "code": f.get("code"),
            "severity": f.get("severity"),
            "detail": f.get("note") or f.get("sentence"),
            "source": "scan" if f.get("code", "").endswith(("defect", "hedge", "marker", "section")) else "check",
        }
        key = json.dumps(entry, ensure_ascii=False, sort_keys=True)
        if key not in existing_keys:
            uncertainty.append(entry)

    # 校验产物是否存在、非空
    deliverable = result.get("deliverable") or "discussion.md"
    if draft_path is None:
        draft_path = os.path.join(os.path.dirname(result_path), deliverable)
    draft_text = read_text(draft_path)
    deliverable_ok = bool(draft_text.strip()) and os.path.exists(draft_path)

    high = [f for f in findings if f.get("severity") == "high"]
    base_status = result.get("status")
    if base_status in ("insufficient_evidence", "input_error", "failed") and not deliverable_ok:
        status = base_status
    elif high or not deliverable_ok:
        status = "partial"
    else:
        status = "complete"

    ts = _iso_ts()
    result.update({
        "status": status,
        "uncertainty": uncertainty,
        "word_count": check.get("word_count"),
        "scan_report": {"count_by_code": scan.get("count_by_code") or {}, "findings_count": len(findings)},
        "change_log": list(result.get("change_log") or []) + [{
            "ts": ts,
            "step": "merge",
            "note": f"合并 scan/check 报告，状态 -> {status}（findings={len(findings)}，high={len(high)}）",
        }],
    })
    write_json(result_path, result)
    return result


# --------------------------------------------------------------------------
# 自检
# --------------------------------------------------------------------------

def selfcheck() -> dict:
    import tempfile

    root = tempfile.mkdtemp(prefix="discussion-skill-")
    inp = os.path.join(root, "input")
    out = os.path.join(root, "output")
    work = os.path.join(root, "work")
    os.makedirs(os.path.join(inp, "materials"), exist_ok=True)

    case = {
        "id": "selftest-01",
        "output_contract": {"deliverable": "discussion.md", "word_count_min": 10, "word_count_max": 5000},
    }
    write_json(os.path.join(inp, "case.json"), case)
    with open(os.path.join(inp, "task.md"), "w", encoding="utf-8") as f:
        f.write("# 讨论起草自检\n")
    with open(os.path.join(inp, "materials", "notes.md"), "w", encoding="utf-8") as f:
        f.write("研究记录：干预组平均得分 82，对照组 75，n=40。\n提纲：是否存在其他混杂因素？\n")

    ok = True
    msgs = []
    try:
        r = bootstrap_result(inp, out, work)
        msgs.append(f"bootstrap status={r.get('status')} case_id={r.get('case_id')}")
    except Exception as e:  # noqa: BLE001
        ok = False
        msgs.append(f"bootstrap FAILED: {e}")

    # 写入最小账本与草稿（草稿含一处"待核实问题被写成缺陷"的坏样例）
    ledger = {
        "claims": [
            {"claim_id": "C01", "kind": "FACT", "text": "干预组平均得分 82，对照组 75",
             "locator": "materials/notes.md#L1", "quote": "干预组平均得分 82，对照组 75"},
            {"claim_id": "C02", "kind": "QUERY", "text": "是否存在其他混杂因素",
             "locator": "materials/notes.md#L2", "quote": "是否存在其他混杂因素？"},
        ]
    }
    write_json(os.path.join(work, "claim_ledger.json"), ledger)
    draft = ("干预组平均得分高于对照组（82 对 75，n=40）。\n"
             "本研究未能排除其他混杂因素的影响，这是一个局限。\n")
    draft_path = os.path.join(out, "discussion.md")
    with open(draft_path, "w", encoding="utf-8") as f:
        f.write(draft)

    try:
        scan = scan_defensive(draft_path, os.path.join(work, "claim_ledger.json"), work)
        codes = scan.get("count_by_code") or {}
        msgs.append(f"scan codes={codes}")
        if "query_inflated_to_defect" not in codes:
            ok = False
            msgs.append("scan 未检出 query_inflated_to_defect")
    except Exception as e:  # noqa: BLE001
        ok = False
        msgs.append(f"scan FAILED: {e}")

    try:
        check_consistency(draft_path, os.path.join(work, "claim_ledger.json"),
                          os.path.join(out, "result.json"), work)
        merged = merge_reports(os.path.join(out, "result.json"), work, draft_path)
        msgs.append(f"merge status={merged.get('status')}")
    except Exception as e:  # noqa: BLE001
        ok = False
        msgs.append(f"check/merge FAILED: {e}")

    # 空输入目录
    empty_in = os.path.join(root, "empty")
    empty_out = os.path.join(root, "empty_out")
    empty_work = os.path.join(root, "empty_work")
    os.makedirs(empty_in, exist_ok=True)
    try:
        r2 = bootstrap_result(empty_in, empty_out, empty_work)
        msgs.append(f"empty-input status={r2.get('status')}")
        if r2.get("status") != "insufficient_evidence":
            ok = False
            msgs.append("空输入未返回 insufficient_evidence")
    except Exception as e:  # noqa: BLE001
        ok = False
        msgs.append(f"empty-input FAILED: {e}")

    return {"ok": ok, "messages": msgs}
