#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""Nanopub result.json 质检门禁。

读 result.json、evidence_corpus.jsonl 与 case.json，做四层检查：
  1 结构门禁：JSON 合法、case_id/status 存在、契约字段齐全
  2 逐条断言：原子性启发式、逐字 quote、locator 真实存在、关系词表、来源元数据
  3 跨断言：重复、冲突检测
  4 量化：计算 quality_metrics 写回 result.json（使使用增益可复核）

原则：只标注与量化，不篡改 Agent 已写的断言正文；修正由 Agent 在步 3 完成。
退出码：0=通过（含 warnings），1=硬错误（JSON 不可解析 / 缺 case_id）。
"""
from __future__ import annotations

import argparse
import json
import os
import re
import sys
from datetime import datetime, timezone

ALLOWED_STATUS = {"ok", "partial", "insufficient_evidence", "input_error"}
ALLOWED_RELATION = {
    "claim", "finding", "method", "comparison", "causation", "correlation",
    "definition", "classification", "quantification", "citation",
    "condition", "negation", "recommendation",
}
ALLOWED_SUPPORT = {
    "fully_supported", "partially_supported", "unsupported", "not_reported",
}
ALLOWED_EVIDENCE_TYPE = {"direct", "indirect_inference", "contextual", "not_reported"}

# 复合连接词启发式：命中且断言较长时提示"疑似复合句未拆净"
COMPOUND_RE = re.compile(
    r"(以及|并且|同时|而且|并[且可]?|及|或|分别|一方面|另一方面|"
    r"与.{0,8}(相比|对比)|比.{0,6}更|\band\b|\bor\b|\bwhile\b|\bwhereas\b|"
    r"\bboth\b|\brather than\b|\bin contrast\b)", re.IGNORECASE)


def utcnow() -> str:
    return datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")


def norm(s: str) -> str:
    return re.sub(r"\s+", " ", (s or "").strip())


def read_json(path: str):
    try:
        with open(path, "r", encoding="utf-8-sig") as fh:
            return json.load(fh), None
    except FileNotFoundError:
        return None, "missing_file"
    except (json.JSONDecodeError, UnicodeDecodeError, OSError) as exc:
        return None, "read_failed:" + str(exc)


def load_corpus(work: str):
    """返回 {source: {'blocks': {locator: text}, 'full': 归一化全文}}。"""
    corpus = {}
    path = os.path.join(work, "evidence_corpus.jsonl")
    if not os.path.isfile(path):
        return corpus
    try:
        with open(path, "r", encoding="utf-8-sig") as fh:
            for line in fh:
                line = line.strip()
                if not line:
                    continue
                try:
                    rec = json.loads(line)
                except json.JSONDecodeError:
                    continue
                src = rec.get("source", "")
                entry = corpus.setdefault(src, {"blocks": {}, "full": []})
                entry["blocks"][rec.get("locator", "")] = norm(rec.get("text", ""))
                entry["full"].append(norm(rec.get("text", "")))
    except OSError:
        return corpus
    return corpus


def find_assertions(result: dict):
    """定位断言列表：优先 'assertions' 键，否则取含断言样字段的顶层列表。"""
    if isinstance(result.get("assertions"), list):
        return result["assertions"]
    for val in result.values():
        if isinstance(val, list) and val and all(
                isinstance(x, dict) and ("text" in x or "assertion_id" in x)
                for x in val[:5]):
            return val
    return []


def check_quote(quote: str, locator: str, corpus: dict) -> str:
    """逐字校验：locator 命中块 → locator_verified；源内命中 → locator_mismatch；
    未命中 → quote_not_verbatim。返回状态字符串。"""
    q = norm(quote)
    if not q:
        return "quote_empty"
    src = locator.split("#")[0] if "#" in locator else ""
    entry = corpus.get(src)
    if not entry:
        return "corpus_not_loaded"
    block = entry["blocks"].get(locator, "")
    if block and q in block:
        return "locator_verified"
    full = " ".join(entry["full"])
    if q in full:
        return "locator_mismatch"
    return "quote_not_verbatim"


def validate_assertion(a: dict, corpus: dict, sources: list, i: int):
    issues = []
    if not isinstance(a, dict):
        return issues
    text = norm(a.get("text", ""))
    if not text:
        issues.append("missing_text")
    if COMPOUND_RE.search(a.get("text", "")) and len(text) > 60:
        issues.append("compound_suspected")

    ev = a.get("evidence") or {}
    if not isinstance(ev, dict):
        issues.append("missing_evidence")
    else:
        if not norm(ev.get("quote", "")):
            issues.append("missing_quote")
        locator = ev.get("locator", "")
        if not locator:
            issues.append("missing_locator")
        elif corpus:
            qstate = check_quote(ev.get("quote", ""), locator, corpus)
            if qstate != "locator_verified":
                issues.append(qstate)
        if ev.get("evidence_type") not in ALLOWED_EVIDENCE_TYPE:
            issues.append("bad_evidence_type")

    if a.get("relation_type") not in ALLOWED_RELATION:
        issues.append("bad_relation_type")
    if a.get("support_level") not in ALLOWED_SUPPORT:
        issues.append("bad_support_level")
    conf = a.get("confidence")
    if not (isinstance(conf, (int, float)) and 0 <= conf <= 1):
        issues.append("bad_confidence")
    if not a.get("subject") or not a.get("predicate"):
        issues.append("missing_spo")
    src = a.get("source", "")
    if not src or src not in {s.get("source_id", "") for s in sources}:
        issues.append("source_unlinked")
    return issues


def main(argv=None) -> int:
    ap = argparse.ArgumentParser(description="Nanopub 质检门禁")
    ap.add_argument("--input", default="/input")
    ap.add_argument("--output", default="/app/output")
    ap.add_argument("--work", default="/app/work")
    args = ap.parse_args(argv)

    result_path = os.path.join(args.output, "result.json")
    result, err = read_json(result_path)
    if result is None:
        print("HARD_FAIL: result.json 不可读: " + str(err), file=sys.stderr)
        return 1
    if not result.get("case_id"):
        print("HARD_FAIL: 缺 case_id", file=sys.stderr)
        return 1

    report = {"structural": [], "assertions": {}, "cross": {"duplicates": [], "conflicts": []},
              "metrics": {}, "ts": utcnow()}

    # 1 结构门禁
    if result.get("status") not in ALLOWED_STATUS:
        report["structural"].append("bad_status:" + str(result.get("status")))
    case, _ = read_json(os.path.join(args.input, "case.json"))
    contract = {}
    if isinstance(case, dict):
        raw = None
        for k, v in case.items():
            if k.lower().replace("_", "") in ("outputcontract", "outputcontractfields"):
                raw = v
                break
        if isinstance(raw, dict):
            contract = raw
    for field in contract:
        if field not in result and field not in {"case_id", "status", "sources",
                                                 "uncertainty", "change_log",
                                                 "errors", "degradations",
                                                 "pending_human", "runtime",
                                                 "quality_metrics", "validation"}:
            report["structural"].append("missing_contract_field:" + field)

    # 2 逐条断言
    corpus = load_corpus(args.work)
    sources = result.get("sources", [])
    if not isinstance(sources, list):
        sources = []
    assertions = find_assertions(result)
    per_assertion = []
    for i, a in enumerate(assertions):
        issues = validate_assertion(a, corpus, sources, i)
        per_assertion.append({"id": a.get("assertion_id", "a-%04d" % i),
                              "issues": issues})

    # 3 跨断言：重复（同主体/关系/对象）与冲突（同主体+相反极性/否定谓词）
    key_map = {}
    dup = []
    conflict = []
    for i, a in enumerate(assertions):
        if not isinstance(a, dict):
            continue
        subj = norm(a.get("subject", ""))
        pred = norm(a.get("predicate", ""))
        obj = norm(a.get("object", ""))
        key = subj + "||" + pred + "||" + obj
        aid = a.get("assertion_id", "a-%04d" % i)
        if key in key_map:
            dup.append({"first": key_map[key], "second": aid})
        else:
            key_map[key] = aid
        if subj:
            neg = (a.get("polarity") == "negative"
                   or re.match(r"^(未|不|无|没有|非)", pred or "")
                   or re.match(r"^(not|no|never)", pred or "", re.IGNORECASE))
            for j, b in enumerate(assertions[:i]):
                if not isinstance(b, dict):
                    continue
                if norm(b.get("subject", "")) != subj:
                    continue
                b_neg = (b.get("polarity") == "negative"
                         or re.match(r"^(未|不|无|没有|非)", b.get("predicate", "") or "")
                         or re.match(r"^(not|no|never)", b.get("predicate", "") or "", re.IGNORECASE))
                if neg != b_neg and norm(b.get("predicate", "")) == pred:
                    conflict.append({"a": b.get("assertion_id", "a-%04d" % j),
                                     "b": aid, "note": "同主体相反极性"})

    report["assertions"] = per_assertion
    report["cross"] = {"duplicates": dup, "conflicts": conflict}

    # 4 量化指标
    n = len(assertions)
    n_blocks = sum(len(e["blocks"]) for e in corpus.values())
    def rate(cond):
        return round(sum(1 for p in per_assertion if cond(p["issues"])) / max(1, n), 4)

    direct = sum(1 for a in assertions if isinstance(a, dict)
                 and (a.get("evidence") or {}).get("evidence_type") == "direct")
    if corpus:
        verified = sum(1 for p in per_assertion
                       if not (set(p["issues"]) & {"missing_locator", "missing_quote",
                                                   "quote_empty", "locator_mismatch",
                                                   "quote_not_verbatim"}))
        locator_verified_rate = round(verified / max(1, n), 4)
    else:
        locator_verified_rate = None
        report["structural"].append("corpus_missing:无法逐字校验 quote")
    metrics = {
        "n_sources": len(sources),
        "n_blocks": n_blocks,
        "n_assertions": n,
        "assertions_per_block": round(n / max(1, n_blocks), 3),
        "atomicity_pass_rate": rate(lambda i: "compound_suspected" not in i),
        "evidence_binding_rate": rate(lambda i: "missing_quote" not in i and "missing_locator" not in i),
        "verbatim_quote_rate": rate(lambda i: "quote_not_verbatim" not in i
                                    and "quote_empty" not in i),
        "locator_verified_rate": locator_verified_rate,
        "direct_evidence_rate": round(direct / max(1, n), 4),
        "source_linked_rate": rate(lambda i: "source_unlinked" not in i),
        "duplicate_count": len(dup),
        "conflict_count": len(conflict),
    }
    report["metrics"] = metrics

    # 只标注/量化，不覆盖断言正文；写入 quality_metrics 与 validation
    if not isinstance(result.get("quality_metrics"), dict):
        result["quality_metrics"] = {}
    result["quality_metrics"].update(metrics)
    if not isinstance(result.get("validation"), dict):
        result["validation"] = {}
    result["validation"].update({
        "structural_issues": report["structural"],
        "assertion_issue_count": sum(1 for p in per_assertion if p["issues"]),
        "duplicates": dup,
        "conflicts": conflict,
        "checked_at": utcnow(),
    })
    # 冲突/重复自动上报 uncertainty（不删改断言）
    if conflict or dup:
        if not isinstance(result.get("uncertainty"), list):
            result["uncertainty"] = []
        for c in conflict:
            result["uncertainty"].append({"type": "source_conflict", "detail": c})
        for d in dup:
            result["uncertainty"].append({"type": "duplicate", "detail": d})

    try:
        os.makedirs(args.output, exist_ok=True)
        with open(result_path, "w", encoding="utf-8") as fh:
            json.dump(result, fh, ensure_ascii=False, indent=2)
    except OSError as exc:
        print("write_failed: " + str(exc), file=sys.stderr)
        return 1
    with open(os.path.join(args.work, "validation_report.json"), "w",
              encoding="utf-8") as fh:
        json.dump(report, fh, ensure_ascii=False, indent=2)

    print("validate ok: assertions=%d metrics=%s" % (n, json.dumps(metrics, ensure_ascii=False)))
    return 0


if __name__ == "__main__":
    sys.exit(main())
