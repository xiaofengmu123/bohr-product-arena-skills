# -*- coding: utf-8 -*-
"""selftest.py — 确定性自检：空输入 / 坏 JSON / 缺输入 / 双跑一致 / 契约校验 / 核心函数。

只依赖标准库。退出码 0 表示全部通过，非 0 表示有失败项。
用法：python3 -B scripts/selftest.py
"""

import json
import os
import sys
import tempfile
from pathlib import Path

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))

import core_impl as C
import main

PASS = []
FAIL = []


def check(name, cond, detail=""):
    if cond:
        PASS.append(name)
        print("[PASS] %s" % name)
    else:
        FAIL.append((name, detail))
        print("[FAIL] %s%s" % (name, (" — " + detail) if detail else ""))


def write_workorder(d, case_id="case-test", contract=None, docs=None):
    wf = Path(d) / "comparison-workorder.json"
    wf.write_text(json.dumps({
        "case_id": case_id,
        "output_contract": contract if contract is not None else {"answer": None},
        "documents": docs or [{"id": "doc-A", "path": "a.pdf"}, {"id": "doc-B", "path": "b.pdf"}],
    }, ensure_ascii=False), encoding="utf-8")
    return wf


def write_pdf(d, name, content=b"%PDF-1.4 fake text layer"):
    p = Path(d) / name
    p.write_bytes(content)
    return p


def cell(value, unit=None, status="reported", locator="p1.b1", quote=None, paragraph_id="p1.par1"):
    return {
        "status": status,
        "value": value,
        "normalized_value": None,
        "unit": unit,
        "dataset": None,
        "metric_definition": None,
        "evidence": [{
            "paragraph_id": paragraph_id,
            "locator": locator,
            "quote": quote if quote is not None else str(value),
            "page": 1,
        }],
    }


def fill_doc(extr, sid, pollutant, result_value, material="tio2"):
    doc = next(d for d in extr["documents"] if d["source_document_id"] == sid)
    c = doc["cells"]
    c["task"] = cell("photocatalytic degradation")
    c["object"] = cell(pollutant)
    c["pollutant"] = cell(pollutant)
    c["material"] = cell(material)
    c["method"] = cell("photocatalysis under UV")
    c["conditions"] = cell("pH 7, 25 C")
    c["metric"] = cell("degradation efficiency")
    c["units"] = cell("%")
    c["result"] = cell(result_value)
    c["budget"] = cell("1 g/L")
    c["data_source"] = cell("lab synthesis")
    c["conclusion"] = cell("positive")
    c["limitations"] = cell("single pollutant")
    return doc


def run_empty_input():
    with tempfile.TemporaryDirectory() as d:
        inp, out, wrk = Path(d) / "input", Path(d) / "output", Path(d) / "work"
        inp.mkdir()
        result, _, _ = main.scaffold(str(inp), str(out), str(wrk))
        check("empty_input_scaffold", result["status"] in C.RESULT_STATUS_VALUES)
        ok, errs = C.verify_result(result, {"answer": None})
        check("empty_input_legal_result", ok, "; ".join(errs))
        # 骨架必须已落盘
        check("empty_input_result_on_disk", (out / "result.json").is_file())


def run_bad_json():
    with tempfile.TemporaryDirectory() as d:
        inp, out, wrk = Path(d) / "input", Path(d) / "output", Path(d) / "work"
        inp.mkdir()
        (inp / "comparison-workorder.json").write_text("{not json", encoding="utf-8")
        write_pdf(inp, "a.pdf")
        result, _, _ = main.scaffold(str(inp), str(out), str(wrk))
        check("bad_json_status", result["status"] in ("input_error", "partial", "insufficient_evidence"))
        ok, errs = C.verify_result(result, {"answer": None})
        check("bad_json_legal_result", ok, "; ".join(errs))
        check("bad_json_limitations_recorded", bool(result.get("limitations")))


def run_missing_input():
    with tempfile.TemporaryDirectory() as d:
        out, wrk = Path(d) / "output", Path(d) / "work"
        missing = Path(d) / "no_such_input"
        result, _, _ = main.scaffold(str(missing), str(out), str(wrk))
        check("missing_input_graceful", result["status"] in ("insufficient_evidence", "input_error"))
        check("missing_input_result_on_disk", (out / "result.json").is_file())


def _build_fixture(base):
    inp, out, wrk = Path(base) / "input", Path(base) / "output", Path(base) / "work"
    inp.mkdir(parents=True)
    write_workorder(inp)
    write_pdf(inp, "a.pdf")
    write_pdf(inp, "b.pdf")
    return inp, out, wrk


def run_determinism():
    with tempfile.TemporaryDirectory() as d:
        inp, out, wrk = _build_fixture(Path(d) / "run1")
        main.scaffold(str(inp), str(out), str(wrk))
        skeleton1 = (out / "result.json").read_bytes()
        extr = json.loads((wrk / "extractions.json").read_text(encoding="utf-8"))
        fill_doc(extr, "doc-A", "methylene blue", "95%")
        fill_doc(extr, "doc-B", "methylene blue", "88%")
        (wrk / "extractions.json").write_text(json.dumps(extr, ensure_ascii=False), encoding="utf-8")
        main.finalize(str(inp), str(out), str(wrk))
        final1 = (out / "result.json").read_bytes()
        report1 = (out / "report.md").read_bytes()

        inp2, out2, wrk2 = _build_fixture(Path(d) / "run2")
        main.scaffold(str(inp2), str(out2), str(wrk2))
        skeleton2 = (out2 / "result.json").read_bytes()
        extr2 = json.loads((wrk2 / "extractions.json").read_text(encoding="utf-8"))
        fill_doc(extr2, "doc-A", "methylene blue", "95%")
        fill_doc(extr2, "doc-B", "methylene blue", "88%")
        (wrk2 / "extractions.json").write_text(json.dumps(extr2, ensure_ascii=False), encoding="utf-8")
        main.finalize(str(inp2), str(out2), str(wrk2))
        final2 = (out2 / "result.json").read_bytes()
        report2 = (out2 / "report.md").read_bytes()

        check("determinism_scaffold", skeleton1 == skeleton2)
        check("determinism_finalize", final1 == final2)
        check("determinism_report", report1 == report2)


def run_complete_fixture():
    with tempfile.TemporaryDirectory() as d:
        inp, out, wrk = _build_fixture(Path(d))
        main.scaffold(str(inp), str(out), str(wrk))
        extr = json.loads((wrk / "extractions.json").read_text(encoding="utf-8"))
        fill_doc(extr, "doc-A", "methylene blue", "95%")
        fill_doc(extr, "doc-B", "methylene blue", "88%")
        (wrk / "extractions.json").write_text(json.dumps(extr, ensure_ascii=False), encoding="utf-8")
        _, ok, verrors = main.finalize(str(inp), str(out), str(wrk))
        check("complete_finalize_ok", ok, "; ".join(verrors))
        result = json.loads((out / "result.json").read_text(encoding="utf-8"))
        check("complete_status_ok", result["status"] == "ok", result["status"])
        check("complete_comparable", result["comparability"]["verdict"] == "comparable",
              result["comparability"]["verdict"])
        # 结果值不同 → 应检测到 result_difference
        kinds = [c["kind"] for c in result.get("conflicts", [])]
        check("conflict_detected", "result_difference" in kinds, str(kinds))
        # 报告与 CSV 产物存在
        check("report_exists", (out / "report.md").is_file())
        check("csv_exists", (out / "comparison_matrix.csv").is_file())
        check("evidence_map_exists", (out / "evidence_map.json").is_file())
        # CSV 列数一致（表头与数据行同宽）
        import csv
        with open(out / "comparison_matrix.csv", encoding="utf-8", newline="") as fh:
            csv_rows = list(csv.reader(fh))
        ncols = len(csv_rows[0]) if csv_rows else 0
        check("csv_column_width_consistent", ncols > 0 and all(len(r) == ncols for r in csv_rows), str(ncols))


def run_divergent_fixture():
    with tempfile.TemporaryDirectory() as d:
        inp, out, wrk = _build_fixture(Path(d))
        main.scaffold(str(inp), str(out), str(wrk))
        extr = json.loads((wrk / "extractions.json").read_text(encoding="utf-8"))
        fill_doc(extr, "doc-A", "methylene blue", "95%")
        fill_doc(extr, "doc-B", "rhodamine b", "80%")
        (wrk / "extractions.json").write_text(json.dumps(extr, ensure_ascii=False), encoding="utf-8")
        _, ok, _ = main.finalize(str(inp), str(out), str(wrk))
        result = json.loads((out / "result.json").read_text(encoding="utf-8"))
        # 污染物不同 → 不可比，不得合并
        check("divergent_verdict_noncomparable",
              result["comparability"]["verdict"] in ("noncomparable", "comparable_subset"),
              result["comparability"]["verdict"])
        check("divergent_no_pool", len(result["comparability"].get("comparable_subsets", [])) == 0,
              str(result["comparability"].get("comparable_subsets")))
        check("divergent_do_not_pool", len(result["comparability"].get("do_not_pool", [])) >= 2)


def run_empty_extractions_fixture():
    with tempfile.TemporaryDirectory() as d:
        inp, out, wrk = _build_fixture(Path(d))
        main.scaffold(str(inp), str(out), str(wrk))
        # 不填任何字段，直接 finalize
        _, ok, _ = main.finalize(str(inp), str(out), str(wrk))
        result = json.loads((out / "result.json").read_text(encoding="utf-8"))
        check("empty_extractions_status", result["status"] == "insufficient_evidence", result["status"])
        check("empty_extractions_noncomparable",
              result["comparability"]["verdict"] == "noncomparable",
              result["comparability"]["verdict"])
        check("empty_extractions_no_pool",
              len(result["comparability"].get("comparable_subsets", [])) == 0,
              str(result["comparability"].get("comparable_subsets")))
        check("empty_extractions_legal", ok)


def run_unit_functions():
    q = C.parse_quantity("95%")
    check("parse_percent", q and q["unit"] == "percent" and q["value"] == 95.0, str(q))
    q = C.parse_quantity("120 mg/g")
    check("parse_mg_per_g", q and q["unit"] == "mg_per_g" and q["value"] == 120.0, str(q))
    q = C.parse_quantity("1.5 g/L")
    check("parse_g_per_l", q and q["unit"] == "g_per_l", str(q))
    q = C.parse_quantity("not a number")
    check("parse_bad_input_none", q is None, str(q))
    # 空证据校验：reported 无证据应报问题
    bad = C.build_matrix({"documents": [{"source_document_id": "x", "cells": {"pollutant": cell("mb")}}]})
    bad["rows"][0]["cells"]["pollutant"]["evidence"] = []
    issues = C.validate_evidence(bad)
    check("evidence_missing_detected", any(i["issue"] == "reported_without_evidence" for i in issues), str(issues))


def run_cli_contract():
    args = main.parse_args([])
    check("default_args", args.input == "/input" and args.output == "/app/output" and args.work == "/app/work",
          str(args))
    try:
        main.parse_args(["--help"])
        code = 0
    except SystemExit as exc:
        code = exc.code
    check("help_exit_zero", code == 0, str(code))


def main_selftest():
    print("== sci-multi-doc-compare selftest ==")
    run_empty_input()
    run_bad_json()
    run_missing_input()
    run_determinism()
    run_complete_fixture()
    run_divergent_fixture()
    run_empty_extractions_fixture()
    run_unit_functions()
    run_cli_contract()
    print("== %d passed, %d failed ==" % (len(PASS), len(FAIL)))
    for name, detail in FAIL:
        print("  FAILED: %s %s" % (name, detail))
    return 0 if not FAIL else 1


if __name__ == "__main__":
    sys.exit(main_selftest())
