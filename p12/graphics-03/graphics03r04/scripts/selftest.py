#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""selftest.py — 交付前自检：用合成 demo 输入走通全管线，退出码 0 为通过。

仅用 Python 标准库；不预写任何正式测试案例答案。合成数据只用于验证脚本
可运行性（scaffold→extract→render→patch→snapshot→export→validate→merge→diff）。
"""
import json
import os
import shutil
import subprocess
import sys
import tempfile

HERE = os.path.dirname(os.path.abspath(__file__))
MAIN = os.path.join(HERE, "main.py")


def run(args, **kw):
    return subprocess.run([sys.executable, "-B", MAIN] + args,
                          capture_output=True, text=True, **kw)


def fail(msg):
    print("SELFTEST FAIL: %s" % msg)
    return 1


def main():
    tmp = tempfile.mkdtemp(prefix="sci-fig-selftest-")
    inp = os.path.join(tmp, "input")
    out = os.path.join(tmp, "output")
    work = os.path.join(tmp, "work")
    os.makedirs(inp)
    os.makedirs(out)
    os.makedirs(work)
    try:
        case = {
            "case_id": "selftest-demo", "id": "selftest-demo",
            "output_contract": {"extra_required_field": []},
            "scoring": {"actual_effect": 40, "usability": 25, "innovation": 15,
                        "reliability": 10, "ecosystem": 10},
        }
        with open(os.path.join(inp, "case.json"), "w", encoding="utf-8") as f:
            json.dump(case, f, ensure_ascii=False)
        with open(os.path.join(inp, "task.md"), "w", encoding="utf-8") as f:
            f.write("# 合成自检任务\n局部修改与连续版本保护\n")
        with open(os.path.join(inp, "material.txt"), "w", encoding="utf-8") as f:
            f.write("蛋白 A 激活蛋白 B；蛋白 C 抑制蛋白 B。\n")

        r = run(["scaffold", "--input", inp, "--out", out, "--work", work])
        if r.returncode != 0:
            return fail("scaffold 非零退出:\n%s" % r.stderr)
        res_path = os.path.join(out, "result.json")
        if not os.path.exists(res_path):
            return fail("scaffold 未写 result.json")
        res = json.load(open(res_path, encoding="utf-8"))
        if res.get("status") != "partial":
            return fail("scaffold status 应为 partial")
        if "extra_required_field" not in res:
            return fail("output_contract 未回填")

        r = run(["extract", "--input", inp, "--out", out, "--work", work])
        if r.returncode != 0:
            return fail("extract 非零退出:\n%s" % r.stderr)

        spec = {
            "meta": {"title": "selftest", "width": 1600, "height": 1000, "version": "v1"},
            "entities": [
                {"id": "nA", "label": "蛋白A", "kind": "protein", "x": 200, "y": 200,
                 "evidence_id": "ev1", "source_ref": "material.txt"},
                {"id": "nB", "label": "蛋白B", "kind": "protein", "x": 500, "y": 300,
                 "evidence_id": "ev1", "source_ref": "material.txt"},
                {"id": "nC", "label": "蛋白C", "kind": "protein", "x": 200, "y": 500,
                 "evidence_id": "ev1", "source_ref": "material.txt"},
            ],
            "relations": [
                {"id": "rAB", "from": "nA", "to": "nB", "type": "activation",
                 "evidence_id": "ev1", "source_ref": "material.txt"},
                {"id": "rCB", "from": "nC", "to": "nB", "type": "inhibition",
                 "evidence_id": "ev1", "source_ref": "material.txt"},
            ],
            "legend": [{"id": "lg1", "label": "激活", "color": "#1f4e79",
                        "evidence_id": "ev1", "source_ref": "material.txt"}],
            "annotations": [],
        }
        spec_path = os.path.join(work, "figure_spec.json")
        with open(spec_path, "w", encoding="utf-8") as f:
            json.dump(spec, f, ensure_ascii=False)
        evidence = [{"id": "ev1", "claim_kind": "relation", "claim": "A 激活 B",
                     "source_ref": "material.txt", "locator": {"page": 1, "anchor": "L1"},
                     "quote": "蛋白 A 激活蛋白 B", "status": "confirmed",
                     "basis": "text", "maps_to": ["nA", "nB", "rAB"], "notes": ""}]
        evidence_path = os.path.join(work, "evidence_map.json")
        with open(evidence_path, "w", encoding="utf-8") as f:
            json.dump(evidence, f, ensure_ascii=False)

        svg_path = os.path.join(out, "figure.svg")
        r = run(["render", "--spec", spec_path, "--svg", svg_path])
        if r.returncode != 0:
            return fail("render 非零退出:\n%s" % r.stderr)
        if not os.path.exists(svg_path):
            return fail("render 未产出 SVG")

        # patch：局部修改只改一个实体标签 + 一个关系方向
        spec2 = json.loads(json.dumps(spec))
        spec2["entities"][1]["label"] = "蛋白B'"
        spec2["relations"][1]["type"] = "activation"
        spec2["meta"]["version"] = "v2"
        spec2_path = os.path.join(work, "figure_spec_v2.json")
        with open(spec2_path, "w", encoding="utf-8") as f:
            json.dump(spec2, f, ensure_ascii=False)
        patched = os.path.join(out, "figure_v2.svg")
        r = run(["patch", "--svg", svg_path, "--old", spec_path, "--new", spec2_path,
                 "--out", patched])
        if r.returncode != 0:
            return fail("patch 非零退出:\n%s" % r.stderr)
        if not os.path.exists(patched):
            return fail("patch 未产出 SVG")
        if "modified_entities" not in r.stdout:
            return fail("patch 未返回变更集")

        r = run(["diff", "--old", spec_path, "--new", spec2_path,
                 "--change-file", os.path.join(work, "changes.json")])
        if r.returncode != 0:
            return fail("diff 非零退出")

        r = run(["snapshot", "--spec", spec_path, "--svg", svg_path,
                 "--work", work, "--label", "v1 baseline"])
        if r.returncode != 0:
            return fail("snapshot 非零退出")

        r = run(["export", "--svg", svg_path, "--out", out, "--work", work])
        # 导出允许失败（缺渲染器是合法降级），只要命令不崩溃即可
        if r.returncode != 0:
            return fail("export 非零退出:\n%s" % r.stderr)
        # 把 export 记录写回 result.json，再 merge
        res = json.load(open(res_path, encoding="utf-8"))
        rec_path = os.path.join(work, "export_records.json")
        if os.path.exists(rec_path):
            recs = json.load(open(rec_path, encoding="utf-8"))["records"]
            res["export_files"] = recs
            with open(res_path, "w", encoding="utf-8") as f:
                json.dump(res, f, ensure_ascii=False)

        r = run(["merge", "--result", res_path, "--evidence", evidence_path,
                 "--spec", spec_path, "--work", work])
        if r.returncode != 0:
            return fail("merge 非零退出:\n%s" % r.stderr)
        res = json.load(open(res_path, encoding="utf-8"))
        if res.get("status") not in ("complete", "partial", "failed"):
            return fail("merge 后 status 非法")

        r = run(["validate", "--result", res_path, "--output-dir", out])
        if r.returncode != 0:
            return fail("validate 未通过:\n%s" % r.stdout)

        print("SELFTEST OK  status=%s  evidence=%d" %
              (res.get("status"), len(res.get("evidence_map", []))))
        return 0
    finally:
        shutil.rmtree(tmp, ignore_errors=True)


if __name__ == "__main__":
    sys.exit(main())
