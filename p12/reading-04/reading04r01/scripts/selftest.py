#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""selftest.py —— 验证 result.json 契约完整性 + 端到端自检。

用法：
    python3 -B scripts/selftest.py --verify --output /app/output/result.json
    python3 -B scripts/selftest.py --selftest

--verify：校验 result.json 是否满足输出契约（退出码 0 表示通过）。
--selftest：在临时目录里跑空输入 / 坏 JSON / 缺输入 / 正常四种场景的端到端测试。
只依赖标准库；所有临时文件落在系统临时目录。
"""

import argparse
import json
import os
import sys
import tempfile

# 保证可 import 同目录下的 bootstrap.py 与 align.py。
_HERE = os.path.dirname(os.path.abspath(__file__))
if _HERE not in sys.path:
    sys.path.insert(0, _HERE)

import bootstrap  # noqa: E402
import align  # noqa: E402

VALID_STATUS = ("ok", "partial", "insufficient_evidence", "input_error")
REQUIRED_TOP_KEYS = (
    "case_id", "status", "comparison_matrix", "consistency", "evidence_map",
    "sources", "uncertainty", "pending_human", "change_log",
)


def _load(path):
    if not os.path.exists(path):
        return None, ["missing_result_file"]
    try:
        with open(path, "r", encoding="utf-8-sig") as f:
            obj = json.load(f)
    except (OSError, ValueError) as exc:
        return None, ["invalid_json: %s" % exc]
    if not isinstance(obj, dict):
        return None, ["result_not_object"]
    return obj, []


def verify(result_path):
    """校验 result.json；返回 (problems, warnings)。"""
    obj, problems = _load(result_path)
    if obj is None:
        return problems, []
    warnings = []

    for k in REQUIRED_TOP_KEYS:
        if k not in obj:
            problems.append("missing_top_key:%s" % k)

    if obj.get("status") not in VALID_STATUS:
        problems.append("invalid_status:%s" % obj.get("status"))

    # 契约字段不能缺（骨架里已全部保留；这里只警告而非硬错，便于诚实降级场景）。
    # 证据溯源：evidence_map 中 reported 的条目必须有 locator + quote。
    em = obj.get("evidence_map")
    if isinstance(em, dict):
        n_reported = 0
        n_missing_evidence = 0
        for fk, docmap in em.items():
            if not isinstance(docmap, dict):
                continue
            for doc, entry in docmap.items():
                if not isinstance(entry, dict):
                    continue
                st = entry.get("status")
                if st in ("reported", "source_conflict", "noncomparable"):
                    n_reported += 1
                    if not entry.get("locator") or not entry.get("quote"):
                        n_missing_evidence += 1
                        warnings.append(
                            "evidence_missing_locator_quote:%s/%s" % (fk, doc)
                        )
        if n_reported > 0 and n_missing_evidence == n_reported:
            problems.append("all_reported_evidence_lacks_locator_or_quote")
        elif n_missing_evidence > 0:
            warnings.append("some_reported_evidence_lacks_locator_or_quote:%d" % n_missing_evidence)

    cm = obj.get("comparison_matrix")
    if isinstance(cm, dict):
        for k in ("field_definitions", "rows", "comparability", "synthesis_decision"):
            if k not in cm:
                problems.append("comparison_matrix_missing:%s" % k)
        comp = cm.get("comparability")
        if isinstance(comp, dict):
            for dim in align.COMPARABILITY_DIMS:
                if dim not in comp:
                    warnings.append("comparability_missing_dim:%s" % dim)
        sd = cm.get("synthesis_decision")
        if isinstance(sd, dict) and "allowed" not in sd:
            problems.append("synthesis_decision_missing_allowed")

    cons = obj.get("consistency")
    if not isinstance(cons, dict) or "judgments" not in cons:
        problems.append("consistency_missing_judgments")

    unc = obj.get("uncertainty")
    if isinstance(unc, dict):
        for k in ("not_reported", "conflicts", "low_confidence"):
            if k not in unc:
                problems.append("uncertainty_missing:%s" % k)
    else:
        problems.append("uncertainty_not_object")

    if not isinstance(obj.get("change_log"), list) or len(obj.get("change_log") or []) == 0:
        problems.append("change_log_empty")

    if obj.get("status") in ("ok", "partial") and not isinstance(obj.get("case_id"), str):
        warnings.append("case_id_missing_but_status_not_input_error")

    return problems, warnings


def _write(path, data, mode="w"):
    os.makedirs(os.path.dirname(path), exist_ok=True)
    if isinstance(data, bytes):
        with open(path, "wb") as f:
            f.write(data)
    else:
        with open(path, mode, encoding="utf-8") as f:
            f.write(data)


def _fake_pdf(path, header=b"%PDF-1.4\n1 0 obj\n<<>>\nendobj\n%%EOF\n"):
    _write(path, header)


def _run_case(tmp, name, setup, expect_status):
    """运行一个端到端场景，返回 (ok, detail)。"""
    inp = os.path.join(tmp, name, "input")
    out = os.path.join(tmp, name, "output")
    work = os.path.join(tmp, name, "work")
    os.makedirs(inp, exist_ok=True)
    setup(inp)
    code = bootstrap.run(inp, out, work)
    if code != 0:
        return False, "bootstrap_exit_%d" % code
    rp = os.path.join(out, "result.json")
    obj, probs = _load(rp)
    if obj is None:
        return False, "no_valid_result: %s" % probs
    if obj.get("status") != expect_status:
        return False, "status=%s expect=%s" % (obj.get("status"), expect_status)
    return True, "ok"


def selftest():
    results = []

    with tempfile.TemporaryDirectory(prefix="sci_selftest_") as tmp:
        # 1. 空输入目录。
        ok, detail = _run_case(tmp, "empty", lambda d: None, "insufficient_evidence")
        results.append(("empty_input", ok, detail))

        # 2. 坏 JSON 的 case.json（无 workorder）+ 两篇语料：任务书不可解析 → input_error。
        def setup_bad(d):
            _write(os.path.join(d, "case.json"), "{not valid json")
            _fake_pdf(os.path.join(d, "a.pdf"))
            _fake_pdf(os.path.join(d, "b.pdf"))
        ok, detail = _run_case(tmp, "badjson", setup_bad, "input_error")
        results.append(("bad_json_case", ok, detail))

        # 3. 缺输入（只有 workorder，无 case.json）。
        def setup_no_case(d):
            _write(os.path.join(d, "comparison-workorder.json"),
                   json.dumps({"case_id": "c1", "output_contract": {"answer": None},
                               "documents": ["a", "b"]}))
            _fake_pdf(os.path.join(d, "a.pdf"))
            _fake_pdf(os.path.join(d, "b.pdf"))
        ok, detail = _run_case(tmp, "no_case", setup_no_case, "partial")
        results.append(("no_case_json", ok, detail))

        # 4. 正常：workorder + case.json + 两篇语料，随后跑 align。
        def setup_normal(d):
            _write(os.path.join(d, "case.json"),
                   json.dumps({"case_id": "case-001", "output_contract": {"answer": None}}))
            _write(os.path.join(d, "comparison-workorder.json"),
                   json.dumps({
                       "case_id": "case-001",
                       "workorder_id": "wo-001",
                       "output_contract": {"answer": None, "summary": None},
                       "documents": [{"source_document_id": "docA", "file": "a.pdf"},
                                     {"source_document_id": "docB", "file": "b.pdf"}],
                       "fields": {
                           "metric": {"label": "指标", "definition": "", "value_rule": ""},
                           "conclusion": {"label": "结论", "definition": "", "value_rule": ""},
                       },
                   }))
            _fake_pdf(os.path.join(d, "a.pdf"))
            _fake_pdf(os.path.join(d, "b.pdf"))
        inp = os.path.join(tmp, "normal", "input")
        out = os.path.join(tmp, "normal", "output")
        work = os.path.join(tmp, "normal", "work")
        os.makedirs(inp, exist_ok=True)
        setup_normal(inp)
        code = bootstrap.run(inp, out, work)
        rp = os.path.join(out, "result.json")
        if code != 0:
            results.append(("normal_bootstrap", False, "exit_%d" % code))
        else:
            # 手工填入两条证据，再跑 align。
            obj = bootstrap.read_json_robust(rp)
            obj["evidence_map"]["conclusion"] = {
                "docA": {"value": "A improves performance", "status": "reported",
                         "locator": "p2.col1", "paragraph_id": "p2-p1",
                         "quote": "performance increased", "unit": None, "metric": "accuracy"},
                "docB": {"value": "B decreases performance", "status": "reported",
                         "locator": "p3.col2", "paragraph_id": "p3-p4",
                         "quote": "performance decreased", "unit": None, "metric": "accuracy"},
            }
            obj["evidence_map"]["metric"] = {
                "docA": {"value": "accuracy", "status": "reported", "locator": "p1", "quote": "accuracy"},
                "docB": {"value": "accuracy", "status": "reported", "locator": "p1", "quote": "accuracy"},
            }
            bootstrap.write_json(rp, obj)
            acode, _ = align.run(rp)
            if acode != 0:
                results.append(("normal_align", False, "exit_%d" % acode))
            else:
                aobj = bootstrap.read_json_robust(rp)
                cm = aobj.get("comparison_matrix", {})
                rows = cm.get("rows", [])
                cons = aobj.get("consistency", {}).get("judgments", [])
                if len(rows) < 2:
                    results.append(("normal_rows", False, "rows=%d" % len(rows)))
                elif not cons:
                    results.append(("normal_consistency", False, "no_judgments"))
                else:
                    results.append(("normal_pipeline", True, "ok"))

        # 5. verify 与 selftest 自身的校验函数。
        vp = os.path.join(out, "result.json") if os.path.exists(rp) else None
        if vp and os.path.exists(vp):
            problems, warnings = verify(vp)
            results.append(("verify_function", len(problems) == 0,
                            "problems=%d warnings=%d" % (len(problems), len(warnings))))

    failed = [r for r in results if not r[1]]
    print("selftest results:")
    for name, ok, detail in results:
        print("  [%s] %s: %s" % ("PASS" if ok else "FAIL", name, detail))
    if failed:
        print("selftest FAILED (%d)" % len(failed))
        return 1
    print("selftest OK (%d cases)" % len(results))
    return 0


def main(argv=None):
    ap = argparse.ArgumentParser(description="result.json 校验与端到端自检")
    ap.add_argument("--verify", action="store_true", help="校验 result.json 契约")
    ap.add_argument("--selftest", action="store_true", help="端到端自检")
    ap.add_argument("--output", default="/app/output/result.json", help="result.json 路径（--verify 用）")
    args = ap.parse_args(argv)

    if args.selftest:
        return selftest()
    if args.verify:
        problems, warnings = verify(args.output)
        for w in warnings:
            print("warning: %s" % w)
        if problems:
            for p in problems:
                print("problem: %s" % p)
            print("verify FAILED (%d problems)" % len(problems))
            return 1
        print("verify OK")
        return 0
    ap.print_help()
    return 0


if __name__ == "__main__":
    sys.exit(main())
