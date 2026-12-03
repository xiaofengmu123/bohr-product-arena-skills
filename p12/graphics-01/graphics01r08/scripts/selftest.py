#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""selftest.py — figure-style-unifier 交付前自检。

覆盖：空输入、坏 JSON、全链路（scaffold→inspect→init→render→finalize→validate）、
契约缺失检出、重复渲染确定性。只用标准库，无网络依赖，退出码 0 为通过。
"""
import io
import json
import os
import shutil
import sys
import tempfile
import traceback

HERE = os.path.dirname(os.path.abspath(__file__))
if HERE not in sys.path:
    sys.path.insert(0, HERE)

import core as C  # noqa: E402
import main as M  # noqa: E402

PASS, FAIL = [], []


def check(name, cond, detail=""):
    if cond:
        PASS.append(name)
        print("PASS  %s" % name)
    else:
        FAIL.append(name)
        print("FAIL  %s %s" % (name, detail))


def run_cli(argv):
    buf = io.StringIO()
    old = sys.stdout
    sys.stdout = buf
    try:
        code = M.main(argv)
    finally:
        sys.stdout = old
    return code, buf.getvalue()


def make_dir(tmp, name):
    p = os.path.join(tmp, name)
    os.makedirs(p, exist_ok=True)
    return p


def write(path, text):
    os.makedirs(os.path.dirname(path), exist_ok=True)
    with open(path, "w", encoding="utf-8") as fh:
        fh.write(text)


def test_empty_input(tmp):
    inp = make_dir(tmp, "empty_in")
    out = make_dir(tmp, "empty_out")
    work = make_dir(tmp, "empty_work")
    code, _ = run_cli(["scaffold", "--input", inp, "--out", out, "--work", work])
    res = C.read_json(os.path.join(out, "result.json"))
    check("空输入 scaffold 退出码 0", code == 0)
    check("空输入 status=insufficient_evidence",
          isinstance(res, dict) and res.get("status") == "insufficient_evidence")
    check("空输入 errors 非空", isinstance(res, dict) and bool(res.get("errors")))


def test_bad_json(tmp):
    inp = make_dir(tmp, "bad_in")
    out = make_dir(tmp, "bad_out")
    work = make_dir(tmp, "bad_work")
    write(os.path.join(inp, "case.json"), "{ this is not json")
    code, _ = run_cli(["scaffold", "--input", inp, "--out", out, "--work", work])
    res = C.read_json(os.path.join(out, "result.json"))
    check("坏 JSON scaffold 退出码 0", code == 0)
    check("坏 JSON 记录 errors", isinstance(res, dict) and bool(res.get("errors")))
    check("坏 JSON status 可解析", isinstance(res, dict) and res.get("status") in C.ALLOWED_STATUS)


def test_full_pipeline(tmp):
    inp = make_dir(tmp, "full_in")
    out = make_dir(tmp, "full_out")
    work = make_dir(tmp, "full_work")
    contract = {
        "output_contract": {
            "primary_outputs": [],
            "figures": [],
            "asset_mapping": {},
            "style_config": {},
        },
    }
    case = {"case_id": "case-self-001", "title": "自检案例",
            "output_contract": contract["output_contract"]}
    write(os.path.join(inp, "case.json"), json.dumps(case, ensure_ascii=False))
    write(os.path.join(inp, "task.md"), "# 自检任务\n")
    write(os.path.join(inp, "material.md"),
          "对象：细胞 A 激活细胞 B。数量：A×2，B×3。方向：A→B。\n")

    code, _ = run_cli(["scaffold", "--input", inp, "--out", out, "--work", work])
    check("全链路 scaffold 退出码 0", code == 0)
    code, _ = run_cli(["inspect", "--input", inp, "--out", out, "--work", work])
    check("全链路 inspect 退出码 0", code == 0)
    code, _ = run_cli(["init", "--input", inp, "--out", out, "--work", work])
    check("全链路 init 退出码 0", code == 0)

    spec = {
        "figure_id": "fig1",
        "title": "信号通路 A→B",
        "source_ref": "/input/material.md",
        "width": 640,
        "height": 400,
        "preserve": {
            "objects": ["细胞A", "细胞B"],
            "counts": {"细胞A": 2, "细胞B": 3},
            "directions": ["A→B"],
            "layout_orientation": "landscape",
        },
        "nodes": [
            {"id": "A", "label": "细胞A", "object_class": "node", "x": 160,
             "y": 200, "count": 2, "evidence_id": "ev_1"},
            {"id": "B", "label": "细胞B", "object_class": "node", "x": 480,
             "y": 200, "count": 3, "evidence_id": "ev_2"},
        ],
        "edges": [{"from": "A", "to": "B", "directed": True, "label": "激活",
                   "evidence_id": "ev_3"}],
    }
    write(os.path.join(work, "figure_spec.json"),
          json.dumps({"figures": [spec]}, ensure_ascii=False))
    write(os.path.join(work, "visual_contract.json"),
          json.dumps(C.default_style(), ensure_ascii=False))
    write(os.path.join(work, "asset_mapping.json"),
          json.dumps(C.default_asset_mapping(), ensure_ascii=False))
    evidence = [{
        "id": "ev_1", "claim_kind": "object", "claim": "细胞A",
        "source_ref": "/input/material.md",
        "locator": {"file": "material.md", "line": 1},
        "quote": "细胞 A 激活细胞 B", "status": "confirmed", "basis": "text",
        "maps_to": ["A"],
    }]
    write(os.path.join(work, "evidence_map.json"),
          json.dumps(evidence, ensure_ascii=False))

    code, _ = run_cli(["render", "--spec", os.path.join(work, "figure_spec.json"),
                       "--style", os.path.join(work, "visual_contract.json"),
                       "--out", out, "--work", work])
    check("全链路 render 退出码 0", code == 0)
    svg_path = os.path.join(out, "fig1.svg")
    check("SVG 已生成", os.path.isfile(svg_path))

    code, _ = run_cli(["finalize",
                       "--result", os.path.join(out, "result.json"),
                       "--evidence", os.path.join(work, "evidence_map.json"),
                       "--assets", os.path.join(work, "asset_mapping.json"),
                       "--style", os.path.join(work, "visual_contract.json"),
                       "--spec", os.path.join(work, "figure_spec.json"),
                       "--out", out, "--input", inp, "--work", work])
    check("全链路 finalize 退出码 0", code == 0)
    res = C.read_json(os.path.join(out, "result.json"))
    check("result.json 含 case_id",
          isinstance(res, dict) and res.get("case_id") == "case-self-001")
    for k in contract["output_contract"]:
        check("回填契约字段 %s" % k, isinstance(res, dict) and k in res)

    code, outtext = run_cli(["validate",
                             "--result", os.path.join(out, "result.json"),
                             "--output-dir", out, "--input", inp, "--work", work])
    check("全链路 validate 退出码 0", code == 0, outtext)
    check("finalize 后 status=complete",
          isinstance(res, dict) and res.get("status") == "complete")

    re_out = make_dir(tmp, "re_render")
    run_cli(["render", "--spec", os.path.join(work, "figure_spec.json"),
             "--style", os.path.join(work, "visual_contract.json"),
             "--out", re_out, "--work", work])
    with open(svg_path, "r", encoding="utf-8") as fh:
        s1 = fh.read()
    with open(os.path.join(re_out, "fig1.svg"), "r", encoding="utf-8") as fh:
        s2 = fh.read()
    check("重复渲染结果一致", s1 == s2)


def test_contract_missing(tmp):
    inp = make_dir(tmp, "miss_in")
    out = make_dir(tmp, "miss_out")
    work = make_dir(tmp, "miss_work")
    case = {"case_id": "case-miss", "output_contract": {"required_field": "x"}}
    write(os.path.join(inp, "case.json"), json.dumps(case, ensure_ascii=False))
    code, _ = run_cli(["scaffold", "--input", inp, "--out", out, "--work", work])
    res = C.read_json(os.path.join(out, "result.json"))
    check("scaffold 回填契约字段",
          isinstance(res, dict) and "required_field" in res)
    del res["required_field"]
    C.write_json(os.path.join(out, "result.json"), res)
    code, outtext = run_cli(["validate",
                             "--result", os.path.join(out, "result.json"),
                             "--output-dir", out, "--input", inp, "--work", work])
    check("validate 能检出缺失契约字段", code != 0, outtext)


def main():
    tmp = tempfile.mkdtemp(prefix="figure_style_selftest_")
    try:
        code, _ = run_cli([])
        check("无子命令退出码 0", code == 0)
        test_empty_input(tmp)
        test_bad_json(tmp)
        test_full_pipeline(tmp)
        test_contract_missing(tmp)
    except Exception:
        traceback.print_exc()
        FAIL.append("发生未捕获异常")
    finally:
        shutil.rmtree(tmp, ignore_errors=True)
    print("\n%d passed, %d failed" % (len(PASS), len(FAIL)))
    return 0 if not FAIL else 1


if __name__ == "__main__":
    sys.exit(main())
