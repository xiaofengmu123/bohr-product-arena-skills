#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""nanopub-reader 自检脚本：全链路 + 降级场景 + 确定性。

不依赖第三方包；不调用外部进程。用临时目录构造合成输入，验证：
  1) discover → plan → skeleton → index → extract → validate → finalize 全链路；
  2) 引文真实性与 locator 反向定位；
  3) 空输入、坏 JSON、缺契约、超限文件、PDF 无文本层各降级不崩溃；
  4) 重复运行确定性（剥离时间戳后一致）。
退出码 0=全部通过，1=存在失败。
"""
import json
import os
import shutil
import sys
import tempfile

from core_impl import (
    build_corpus, build_plan, build_report, build_skeleton, finalize,
    load_plan, merge_pool, save_corpus, save_manifest, save_plan, save_result,
    scan_input, segment_text, validate_result, norm,
)

PAPER = """# 研究论文摘要

本研究测量了化合物 A 在 37 摄氏度下的半衰期为 2.3 小时。

化合物 B 的活性显著高于化合物 A。但该结果仅在体外实验条件下成立。

作者认为该机制可能与线粒体功能相关。
"""


def make_case(root, contract=None, extra_materials=None):
    case = {"case_id": "selftest-1"}
    if contract is not None:
        case["output_contract"] = contract
    os.makedirs(os.path.join(root, "input", "materials"), exist_ok=True)
    with open(os.path.join(root, "input", "case.json"), "w", encoding="utf-8") as f:
        json.dump(case, f, ensure_ascii=False)
    with open(os.path.join(root, "input", "task.md"), "w", encoding="utf-8") as f:
        f.write("# selftest task\n")
    with open(os.path.join(root, "input", "materials", "paper.md"),
              "w", encoding="utf-8") as f:
        f.write(PAPER)
    for name, content in (extra_materials or {}).items():
        with open(os.path.join(root, "input", "materials", name),
                  "w", encoding="utf-8") as f:
            f.write(content)


def run_pipeline(root, contract, pool):
    inp = os.path.join(root, "input")
    work = os.path.join(root, "work")
    out = os.path.join(root, "output")
    manifest = scan_input(inp)
    save_manifest(work, manifest)
    case_path = os.path.join(inp, manifest["case_files"][0])
    with open(case_path, "r", encoding="utf-8") as f:
        case = json.load(f)
    plan = build_plan(case, manifest)
    save_plan(work, plan)
    result = build_skeleton(plan)
    save_result(out, result)
    corpus, deg = build_corpus(manifest)
    save_corpus(work, corpus)
    result = build_skeleton(plan)
    merge_pool(result, pool, corpus, plan)
    ok, errors, warnings = validate_result(result, plan)
    for e in errors:
        result.setdefault("errors", []).append(e)
    finalize(result, plan, corpus)
    save_result(out, result)
    with open(os.path.join(out, "report.md"), "w", encoding="utf-8") as f:
        f.write(build_report(result, plan))
    return result, plan, corpus


def strip_ts(obj):
    if isinstance(obj, dict):
        return {k: strip_ts(v) for k, v in obj.items() if k != "ts"}
    if isinstance(obj, list):
        return [strip_ts(v) for v in obj]
    return obj


def main():
    failures = []
    checks = []

    def check(name, cond, detail=""):
        checks.append((name, bool(cond), detail))

    # 1) 全链路 + 引文定位
    root = tempfile.mkdtemp(prefix="nanopub-selftest-")
    try:
        make_case(root, contract={"answer": {"type": "string"},
                                  "findings": {"type": "array"}})
        pool = [
            {"text": "化合物 A 在 37 摄氏度下的半衰期为 2.3 小时",
             "subject": "化合物 A", "relation": "measures", "object": "半衰期 2.3 小时",
             "scope": "37 摄氏度", "relation_type": "measures",
             "evidence": {"quote": "化合物 A 在 37 摄氏度下的半衰期为 2.3 小时",
                          "evidence_type": "quote"},
             "support_level": "direct", "confidence": "high", "source_id": "paper.md"},
            {"text": "化合物 B 的活性高于化合物 A",
             "subject": "化合物 B", "relation": "compares", "object": "活性高于化合物 A",
             "scope": "体外实验", "relation_type": "compares",
             "evidence": {"quote": "这段引文在原文中不存在",
                          "evidence_type": "quote"},
             "support_level": "unsupported", "confidence": "low", "source_id": "paper.md"},
        ]
        result, plan, corpus = run_pipeline(root, contract={"answer": {"type": "string"},
                                                            "findings": {"type": "array"}},
                                            pool=pool)
        check("pipeline_result_is_dict", isinstance(result, dict))
        check("pipeline_status", result.get("status") in ("ok", "partial"),
              result.get("status"))
        check("contract_field_answer", "answer" in result)
        check("contract_field_findings", "findings" in result)
        check("canonical_assertions", "assertions" in result)
        check("canonical_evidence_map", "evidence_map" in result)
        check("canonical_answer_summary", "answer_summary" in result)
        a0 = result["assertions"][0]
        check("quote_verified", a0["evidence"].get("locator_verified") is True,
              str(a0["evidence"]))
        check("locator_auto_filled", bool(a0["evidence"].get("locator")),
              a0["evidence"].get("locator"))
        a1 = result["assertions"][1]
        check("fabricated_quote_flagged",
              "quote_not_verified" in a1.get("lint", []), str(a1.get("lint")))
        check("evidence_map_rebuilt", len(result["evidence_map"]) == 2)

        # 2) 确定性（剥离时间戳）
        result2, _, _ = run_pipeline(root, contract={"answer": {"type": "string"},
                                                     "findings": {"type": "array"}},
                                     pool=pool)
        check("deterministic", strip_ts(result) == strip_ts(result2))

        # 3) 缺契约 → 标准主结构仍存在
        root2 = tempfile.mkdtemp(prefix="nanopub-selftest-")
        make_case(root2, contract=None)
        result3, plan3, _ = run_pipeline(root2, contract=None, pool=[])
        check("no_contract_canonical", "assertions" in result3
              and "evidence_map" in result3, plan3.get("target_mode"))

        # 4) 空输入目录
        root3 = tempfile.mkdtemp(prefix="nanopub-selftest-")
        os.makedirs(os.path.join(root3, "input"), exist_ok=True)
        manifest = scan_input(os.path.join(root3, "input"))
        plan = build_plan({}, manifest)
        result4 = build_skeleton(plan)
        finalize(result4, plan, [])
        check("empty_input_status",
              result4["status"] == "insufficient_evidence", result4["status"])

        # 5) 坏 JSON
        root4 = tempfile.mkdtemp(prefix="nanopub-selftest-")
        os.makedirs(os.path.join(root4, "input"), exist_ok=True)
        with open(os.path.join(root4, "input", "case.json"), "w", encoding="utf-8") as f:
            f.write("{ not valid json")
        manifest = scan_input(os.path.join(root4, "input"))
        plan = build_plan({}, manifest)
        result5 = build_skeleton(plan)
        finalize(result5, plan, [])
        check("bad_json_no_crash", isinstance(result5, dict) and result5.get("status"))

        # 6) 超限文件被跳过
        root5 = tempfile.mkdtemp(prefix="nanopub-selftest-")
        make_case(root5, contract={"x": {"type": "string"}},
                  extra_materials={"big.txt": "z" * (3 * 1024 * 1024)})
        manifest = scan_input(os.path.join(root5, "input"))
        big_skipped = any(w.get("reason") == "size_exceeded" for w in manifest["warnings"])
        check("oversize_skipped", big_skipped)

        # 7) PDF 无文本层降级（pdftotext 缺失或空输出时不崩溃）
        root6 = tempfile.mkdtemp(prefix="nanopub-selftest-")
        make_case(root6, contract=None,
                  extra_materials={"scan.pdf": "%PDF-1.4 fake"})
        manifest = scan_input(os.path.join(root6, "input"))
        corpus, deg = build_corpus(manifest)
        check("pdf_degradation_no_crash", isinstance(corpus, list),
              str(deg[:1]))

        # 8) 分段 locator 稳定性
        segs = segment_text("paper.md", PAPER)
        check("segment_locator_format",
              all(s["locator"].startswith("paper.md#p1.par") for s in segs),
              str([s["locator"] for s in segs]))

        # 9) 冲突检测
        pool_c = [
            {"text": "X 升高", "subject": "X", "relation": "measures",
             "object": "升高", "relation_type": "measures",
             "evidence": {"quote": "X 升高", "evidence_type": "quote"},
             "support_level": "direct", "confidence": "high", "source_id": "s1"},
            {"text": "X 下降", "subject": "X", "relation": "measures",
             "object": "下降", "relation_type": "measures",
             "evidence": {"quote": "X 下降", "evidence_type": "quote"},
             "support_level": "direct", "confidence": "high", "source_id": "s2"},
        ]
        result_c = build_skeleton(plan)
        merge_pool(result_c, pool_c, [], plan)
        conflicts = [a for a in result_c["assertions"] if a.get("source_conflict")]
        check("conflict_marked", len(conflicts) == 2, str(len(conflicts)))
    finally:
        shutil.rmtree(root, ignore_errors=True)
        shutil.rmtree(root2, ignore_errors=True)
        shutil.rmtree(root3, ignore_errors=True)
        shutil.rmtree(root4, ignore_errors=True)
        shutil.rmtree(root5, ignore_errors=True)
        shutil.rmtree(root6, ignore_errors=True)

    passed = sum(1 for _, ok, _ in checks if ok)
    for name, ok, detail in checks:
        print(("PASS" if ok else "FAIL") + "  " + name + (("  -> " + detail) if detail else ""))
    print("-" * 60)
    print("selftest: %d/%d passed" % (passed, len(checks)))
    return 0 if passed == len(checks) else 1


if __name__ == "__main__":
    sys.exit(main())
