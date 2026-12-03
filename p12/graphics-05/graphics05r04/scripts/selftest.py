#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""selftest.py — 交付前自检：空输入 / 坏 JSON / 正常 fixture / 校验捕获四类场景。

用法：python -B scripts/selftest.py（退出码 0 为通过）。
测试产物全部写入临时目录，不污染 outputs/，不预写正式答案。
"""

import io
import json
import os
import shutil
import sys
import tempfile
import contextlib

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)

import main  # noqa: E402
import core_impl as C  # noqa: E402

PASS = 0
FAIL = 0


def check(name, cond, detail=""):
    global PASS, FAIL
    if cond:
        PASS += 1
        print("  [PASS] %s" % name)
    else:
        FAIL += 1
        print("  [FAIL] %s %s" % (name, detail))


def run(argv):
    buf = io.StringIO()
    with contextlib.redirect_stdout(buf):
        rc = main.main(argv)
    return rc, buf.getvalue()


def test_empty_input():
    print("[1] 空输入目录")
    d = tempfile.mkdtemp(prefix="xrd_empty_")
    try:
        ind = os.path.join(d, "input")
        out = os.path.join(d, "output")
        work = os.path.join(d, "work")
        os.makedirs(ind)
        rc, msg = run(["scaffold", "--input", ind, "--out", out, "--work", work])
        check("scaffold 退出码 0", rc == 0, "rc=%d" % rc)
        res, err = C.load_json(os.path.join(out, "result.json"))
        check("result.json 可解析", res is not None, err)
        check("case_id=unknown", res.get("case_id") == "unknown")
        check("status 合法", res.get("status") in ("input_error", "partial"))
        check("uncertainty 说明空输入", bool(res.get("uncertainty")))
    finally:
        shutil.rmtree(d, ignore_errors=True)


def test_bad_json():
    print("[2] 坏 JSON case.json")
    d = tempfile.mkdtemp(prefix="xrd_bad_")
    try:
        ind = os.path.join(d, "input")
        out = os.path.join(d, "output")
        work = os.path.join(d, "work")
        os.makedirs(ind)
        with open(os.path.join(ind, "case.json"), "w", encoding="utf-8") as f:
            f.write("{ not valid json !!!")
        rc, msg = run(["scaffold", "--input", ind, "--out", out, "--work", work])
        check("scaffold 不崩溃退出 0", rc == 0, "rc=%d" % rc)
        res, err = C.load_json(os.path.join(out, "result.json"))
        check("result.json 可解析", res is not None, err)
        check("errors 记录坏 JSON", bool(res.get("errors")), json.dumps(res.get("errors"), ensure_ascii=False))
    finally:
        shutil.rmtree(d, ignore_errors=True)


def test_full_pipeline():
    print("[3] 正常 fixture 全管线")
    d = tempfile.mkdtemp(prefix="xrd_fix_")
    try:
        ind = os.path.join(d, "input")
        out = os.path.join(d, "output")
        work = os.path.join(d, "work")
        os.makedirs(ind)
        case = {
            "case_id": "xrd-test-001",
            "task": "检查并修复 XRD 图",
            "output_contract": {
                "required_files": ["figure.svg", "result.json"],
                "result_schema": {"case_id": "str", "status": "str"},
            },
        }
        with open(os.path.join(ind, "case.json"), "w", encoding="utf-8") as f:
            json.dump(case, f, ensure_ascii=False)
        with open(os.path.join(ind, "task.md"), "w", encoding="utf-8") as f:
            f.write("# XRD 图稿自查与修复\n\n按 output_contract 交付。\n")
        data = ["# 2theta intensity", "20.0 100", "25.0 320", "30.0 180",
                "35.0 420", "40.0 150"]
        with open(os.path.join(ind, "sample.xy"), "w", encoding="utf-8") as f:
            f.write("\n".join(data) + "\n")

        rc, _ = run(["scaffold", "--input", ind, "--out", out, "--work", work])
        check("scaffold 退出 0", rc == 0)
        rc, _ = run(["inspect", "--input", ind, "--out", out, "--work", work])
        check("inspect 退出 0", rc == 0)
        rep, _ = C.load_json(os.path.join(work, "inspection_report.json"))
        m0 = rep.get("materials", [{}])[0]
        check("数据文件解析出数值列", m0.get("data", {}).get("n_points", 0) >= 5,
              json.dumps(m0.get("data", {}), ensure_ascii=False))

        spec = {
            "figure": {"title": "Test XRD", "width": 1000, "height": 640,
                       "xlabel": "2\u03b8 (\u00b0)", "ylabel": "Intensity (a.u.)",
                       "svg_output": os.path.join(out, "figure.svg"),
                       "stem": "figure"},
            "curves": [{"id": "c1", "label": "Sample", "color": "#1f77b4",
                        "points": [[20, 100], [25, 320], [30, 180], [35, 420], [40, 150]],
                        "evidence_id": "ev_001"}],
            "peaks": [{"x": 25.0, "y": 320, "hkl": "101", "evidence_id": "ev_001"}],
            "legend": {"items": ["Sample"]},
            "provenance": [{"element": "c1", "evidence_id": "ev_001",
                            "source_ref": "sample.xy", "mapping": "curve",
                            "version": "v1", "confirmed": True}],
        }
        spec_path = os.path.join(work, "figure_spec.json")
        C.save_json(spec_path, spec)
        svg_path = os.path.join(out, "figure.svg")
        rc, _ = run(["render", "--spec", spec_path, "--svg", svg_path])
        check("render 退出 0", rc == 0)
        check("SVG 生成", os.path.exists(svg_path) and os.path.getsize(svg_path) > 0)
        inv = C.svg_inventory(svg_path)
        check("SVG 含可编辑文本", inv.get("editable_text") is True)
        check("SVG 含证据回指", inv.get("has_evidence_ids") is True)

        evidence = {
            "evidence_map": [{
                "id": "ev_001", "claim_kind": "peak", "claim": "25.0\u00b0 峰标注",
                "source_ref": "sample.xy", "locator": {"page": 1, "anchor": "line 3"},
                "quote": "25.0 320", "status": "confirmed", "basis": "data",
                "maps_to": ["c1", "p1"], "notes": "",
            }],
            "sources": [{"ref": "sample.xy", "path": os.path.join(ind, "sample.xy"),
                         "locator": "whole file", "used_for": "曲线与峰位"}],
            "limitations": [{
                "id": "lim_001", "scope": "phase", "claim": "未做物相归属",
                "reason": "输入未提供 PDF 卡数据库", "impact": "不标注 hkl/卡号",
                "mitigation": "pending_human 交由人工", "evidence_status": "not_reported",
            }],
        }
        ev_path = os.path.join(work, "evidence_map.json")
        C.save_json(ev_path, evidence)
        rc, _ = run(["merge", "--result", os.path.join(out, "result.json"),
                     "--evidence", ev_path, "--spec", spec_path,
                     "--work", work, "--inspection", os.path.join(work, "inspection_report.json")])
        check("merge 退出 0", rc == 0)
        res, _ = C.load_json(os.path.join(out, "result.json"))
        check("case_id 回填", res.get("case_id") == "xrd-test-001")
        check("output_contract 键回填", "required_files" in res and "result_schema" in res,
              json.dumps({k: res.get(k) for k in ("required_files", "result_schema")}, ensure_ascii=False))
        check("evidence_map 合并", len(res.get("evidence_map", [])) == 1)
        check("limitations 合并", len(res.get("limitations", [])) == 1)
        check("status=complete", res.get("status") == "complete", res.get("status"))

        rc, outmsg = run(["validate", "--result", os.path.join(out, "result.json"),
                          "--output-dir", out])
        check("validate 通过", rc == 0, outmsg)
    finally:
        shutil.rmtree(d, ignore_errors=True)


def test_validate_catches():
    print("[4] validate 捕获缺证据")
    d = tempfile.mkdtemp(prefix="xrd_val_")
    try:
        out = os.path.join(d, "output")
        os.makedirs(out)
        res = C.make_skeleton({"case_id": "x", "output_contract": {}}, C.now_iso())
        res["evidence_map"] = [{"id": "ev_bad", "claim": "x", "source_ref": "a",
                                "locator": "", "quote": ""}]
        res["provenance"] = [{"element": "n1", "evidence_id": "ev_bad"}]
        C.save_json(os.path.join(out, "result.json"), res)
        rc, msg = run(["validate", "--result", os.path.join(out, "result.json"),
                       "--output-dir", out])
        check("validate 退出码非 0", rc == 1, "rc=%d" % rc)
        check("报错含 locator", "locator" in msg, msg[:200])
        check("报错含 quote", "quote" in msg, msg[:200])
    finally:
        shutil.rmtree(d, ignore_errors=True)


def main_selftest():
    print("XRD Skill selftest")
    test_empty_input()
    test_bad_json()
    test_full_pipeline()
    test_validate_catches()
    print("=" * 48)
    print("PASS=%d FAIL=%d" % (PASS, FAIL))
    return 0 if FAIL == 0 else 1


if __name__ == "__main__":
    sys.exit(main_selftest())
