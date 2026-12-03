#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""selftest.py — 交付前自检。

用临时目录跑通完整管线：核心自检 → 空目录 scaffold → 契约 scaffold →
extract → 从零 render → base+patch 局部修改 → export → merge（版本快照）→
validate。全部使用临时目录，不写 outputs/ 之外的正式产物；退出码 0 为通过。

用法：python -B scripts/selftest.py
"""
import json
import os
import shutil
import subprocess
import sys
import tempfile

HERE = os.path.dirname(os.path.abspath(__file__))
MAIN = os.path.join(HERE, "main.py")
RESULTS = []


def run(args, cwd=HERE):
    return subprocess.run([sys.executable, "-B", MAIN] + args, cwd=cwd,
                          stdout=subprocess.DEVNULL,
                          stderr=subprocess.DEVNULL, timeout=180)


def check(name, cond, detail=""):
    RESULTS.append((name, bool(cond)))
    print("%s  %-28s %s" % ("PASS" if cond else "FAIL", name,
                            detail if not cond else ""))


def read_json(path):
    with open(path, "r", encoding="utf-8") as f:
        return json.load(f)


def main():
    tmp = tempfile.mkdtemp(prefix="sfle-selftest-")
    try:
        # 1) 核心纯函数自检
        r = run(["selfcheck"])
        check("core selfcheck", r.returncode == 0)

        # 2) 空目录 scaffold
        empty_in = os.path.join(tmp, "empty")
        os.makedirs(empty_in)
        r = run(["scaffold", "--input", empty_in, "--out",
                 os.path.join(tmp, "o1"), "--work", os.path.join(tmp, "w1")])
        r1 = read_json(os.path.join(tmp, "o1", "result.json"))
        check("empty scaffold", r.returncode == 0 and r1["status"] == "partial"
              and r1["case_id"] == "unknown")

        # 3) 契约 scaffold：case.json 带 output_contract
        din = os.path.join(tmp, "input2")
        os.makedirs(din)
        case = {"case_id": "case-demo-01", "output_contract": {
            "fields": ["case_id", "editable_source_files", "export_files",
                       "provenance"]},
            "materials": ["paper.txt"]}
        with open(os.path.join(din, "case.json"), "w", encoding="utf-8") as f:
            json.dump(case, f, ensure_ascii=False)
        with open(os.path.join(din, "task.md"), "w", encoding="utf-8") as f:
            f.write("# 科研绘图·局部修改与连续版本保护\n固定题面\n")
        with open(os.path.join(din, "paper.txt"), "w", encoding="utf-8") as f:
            f.write("ATP 激活 kinase A；抑制剂 B 阻断该过程。\n")
        out2 = os.path.join(tmp, "o2")
        work2 = os.path.join(tmp, "w2")
        r = run(["scaffold", "--input", din, "--out", out2, "--work", work2])
        sk = read_json(os.path.join(out2, "result.json"))
        contract_ok = all(k in sk for k in case["output_contract"]["fields"])
        check("contract scaffold", r.returncode == 0 and contract_ok
              and sk["case_id"] == "case-demo-01")

        # 4) extract
        r = run(["extract", "--input", din, "--out", out2, "--work", work2])
        check("extract", r.returncode == 0 and os.path.exists(
            os.path.join(work2, "extraction_report.json")))

        # 5) 从零 render
        spec_fresh = {
            "case_id": "case-demo-01",
            "entities": [
                {"id": "n1", "label": "ATP", "kind": "entity",
                 "evidence_id": "ev1"},
                {"id": "n2", "label": "kinase A", "kind": "protein",
                 "evidence_id": "ev2"},
                {"id": "n3", "label": "inhibitor B", "kind": "entity",
                 "evidence_id": "ev3"}],
            "relations": [
                {"id": "r1", "from": "n1", "to": "n2", "type": "activates",
                 "label": "激活", "evidence_id": "ev1"},
                {"id": "r2", "from": "n3", "to": "n2", "type": "inhibits",
                 "label": "阻断", "evidence_id": "ev3"}],
            "legend": [{"id": "lg1", "label": "激活", "color": "#2e7d4f",
                        "evidence_id": "ev1"}],
            "layout": {"title": "局部修改自检图", "width": 1200, "height": 700},
            "meta": {"version": 1}}
        spec_path = os.path.join(tmp, "spec_fresh.json")
        with open(spec_path, "w", encoding="utf-8") as f:
            json.dump(spec_fresh, f, ensure_ascii=False)
        fig_fresh = os.path.join(out2, "figure_fresh.svg")
        r = run(["render", "--spec", spec_path, "--svg", fig_fresh,
                 "--input", din, "--work", work2])
        fresh_ok = (r.returncode == 0 and os.path.exists(fig_fresh)
                    and "<svg" in open(fig_fresh, encoding="utf-8").read())
        check("render from spec", fresh_ok)

        # 6) base+patch 局部修改（核心差异点）
        base_svg = os.path.join(din, "base.svg")
        with open(base_svg, "w", encoding="utf-8") as f:
            f.write('<svg xmlns="http://www.w3.org/2000/svg" width="400" height="200">'
                    '<!--KEEP-THIS-COMMENT-->'
                    '<text id="t1" fill="#000000">ATP</text>'
                    '<rect id="r1" fill="#00ff00" width="10" height="10"/></svg>\n')
        spec_patch = {
            "case_id": "case-demo-01",
            "base": {"path": "base.svg", "kind": "svg"},
            "patches": [
                {"op": "set-text", "selector": "t1", "text": "AMP",
                 "evidence_id": "ev1"},
                {"op": "set-fill", "selector": "t1", "value": "#ff0000",
                 "evidence_id": "ev1"},
                {"op": "set-attr", "selector": "r1", "name": "width",
                 "value": "40", "evidence_id": "ev1"}],
            "meta": {"version": 1}}
        spec_patch_path = os.path.join(tmp, "spec_patch.json")
        with open(spec_patch_path, "w", encoding="utf-8") as f:
            json.dump(spec_patch, f, ensure_ascii=False)
        fig = os.path.join(out2, "figure.svg")
        r = run(["render", "--spec", spec_patch_path, "--svg", fig,
                 "--input", din, "--work", work2])
        out_txt = open(fig, encoding="utf-8").read() if os.path.exists(fig) else ""
        patch_ok = (r.returncode == 0 and "AMP" in out_txt
                    and "fill=\"#ff0000\"" in out_txt
                    and "width=\"40\"" in out_txt
                    and "KEEP-THIS-COMMENT" in out_txt
                    and "ATP" not in out_txt)
        check("base+patch local edit", patch_ok)

        # 7) export（缺渲染器也须退出 0 并诚实记录 failed）
        r = run(["export", "--svg", fig, "--out", out2, "--work", work2])
        rec_path = os.path.join(work2, "export_records.json")
        rec_ok = (r.returncode == 0 and os.path.exists(rec_path))
        check("export", rec_ok)

        # 8) 写 evidence_map + figure_spec，merge（版本快照）
        evidence = [
            {"id": "ev1", "claim_kind": "relation", "claim": "ATP 激活 kinase A",
             "source_ref": "paper.txt", "locator": {"anchor": "line 1"},
             "quote": "ATP 激活 kinase A", "status": "confirmed", "basis": "text",
             "maps_to": ["r1"]},
            {"id": "ev2", "claim_kind": "entity", "claim": "kinase A",
             "source_ref": "paper.txt", "locator": {"anchor": "line 1"},
             "quote": "kinase A", "status": "confirmed", "basis": "text",
             "maps_to": ["n2"]},
            {"id": "ev3", "claim_kind": "relation", "claim": "抑制剂 B 阻断该过程",
             "source_ref": "paper.txt", "locator": {"anchor": "line 1"},
             "quote": "抑制剂 B 阻断该过程", "status": "confirmed", "basis": "text",
             "maps_to": ["r2"]}]
        with open(os.path.join(work2, "evidence_map.json"), "w",
                  encoding="utf-8") as f:
            json.dump(evidence, f, ensure_ascii=False)
        with open(os.path.join(work2, "figure_spec.json"), "w",
                  encoding="utf-8") as f:
            json.dump(spec_fresh, f, ensure_ascii=False)
        result_path = os.path.join(out2, "result.json")
        r = run(["merge", "--result", result_path, "--out", out2,
                 "--work", work2, "--evidence",
                 os.path.join(work2, "evidence_map.json"),
                 "--spec", os.path.join(work2, "figure_spec.json"),
                 "--input", din])
        mres = read_json(result_path)
        merge_ok = (r.returncode == 0 and mres["runtime"]["version"] >= 1
                    and len(mres["evidence_map"]) == 3
                    and len(mres["provenance"]) >= 4
                    and os.path.isdir(os.path.join(out2, "version_history")))
        check("merge + version snapshot", merge_ok)

        # 9) validate
        r = run(["validate", "--result", result_path, "--output-dir", out2,
                 "--input", din])
        check("validate", r.returncode == 0)
    finally:
        shutil.rmtree(tmp, ignore_errors=True)
    failed = [n for n, ok in RESULTS if not ok]
    print("\n%d/%d 项通过" % (len(RESULTS) - len(failed), len(RESULTS)))
    if failed:
        print("失败项: %s" % ", ".join(failed))
        return 1
    return 0


if __name__ == "__main__":
    sys.exit(main())
