#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""selftest.py — 交付前自检：验证管线可运行、产物合法、且同输入两次产物一致。

运行方式（Skill 根目录）：
    python -B scripts/selftest.py
退出码 0 为通过，1 为失败。

覆盖场景：
  1) scaffold -> extract -> render -> export -> merge -> validate 全链路；
  2) result.json 契约字段完整、SVG 可解析、主产物存在；
  3) 确定性：两次 render 的 figure.svg 字节一致；result.json 去掉时间戳后一致。
"""
import json
import os
import shutil
import subprocess
import sys
import tempfile

try:
    import xml.etree.ElementTree as ET
except Exception:
    ET = None

HERE = os.path.dirname(os.path.abspath(__file__))
MAIN = os.path.join(HERE, "main.py")


def run(args):
    return subprocess.run([sys.executable, "-B", MAIN] + args,
                          capture_output=True, text=True)


def normalize(obj):
    """去掉时间戳类字段，比较其余内容是否一致。"""
    if isinstance(obj, dict):
        out = {}
        for k, v in obj.items():
            if k in ("started_at", "finished_at"):
                out[k] = "<time>"
            elif k == "change_log":
                out[k] = [{"action": x.get("action"), "detail": x.get("detail")}
                          for x in v if isinstance(x, dict)]
            else:
                out[k] = normalize(v)
        return out
    if isinstance(obj, list):
        return [normalize(x) for x in obj]
    return obj


def make_fixture(root):
    indir = os.path.join(root, "input")
    outdir = os.path.join(root, "output")
    work = os.path.join(root, "work")
    for d in (indir, outdir, work):
        os.makedirs(d, exist_ok=True)

    case = {
        "case_id": "selftest-case-001",
        "output_contract": {
            "required": ["case_id", "figure_files", "caption",
                         "error_bar_type", "sample_sizes"]
        },
        "materials": ["data.csv"],
        "task": "绘制样本计数与误差线图",
    }
    with open(os.path.join(indir, "case.json"), "w", encoding="utf-8") as fh:
        json.dump(case, fh, ensure_ascii=False, indent=2)
    with open(os.path.join(indir, "task.md"), "w", encoding="utf-8") as fh:
        fh.write("# 生物实验样本计数与误差线\n")
    with open(os.path.join(indir, "data.csv"), "w", encoding="utf-8") as fh:
        fh.write("group,count,sd,n\nControl,12,1.5,3\nTreated,8,1.0,3\n")

    # 模拟 agent 语义抽取出的证据与图规格
    spec = {
        "version": "1",
        "figure": {
            "type": "bar_with_errorbar",
            "width": 900, "height": 560,
            "title": "Sample counts", "x_label": "Group", "y_label": "Count",
            "unit": "", "error_bar_type": "SD",
            "error_bar_caption": "Bars show mean ± SD; dots are individual plates; n = independent experiments.",
            "show_points": True, "baseline_zero": True,
            "series": [
                {"id": "s1", "label": "Control", "value": 12.0, "error": 1.5,
                 "n": 3, "points": [10.0, 12.0, 14.0], "evidence_id": "ev_001"},
                {"id": "s2", "label": "Treated", "value": 8.0, "error": 1.0,
                 "n": 3, "points": [7.0, 8.0, 9.0], "evidence_id": "ev_002"},
            ],
        },
    }
    with open(os.path.join(work, "figure_spec.json"), "w", encoding="utf-8") as fh:
        json.dump(spec, fh, ensure_ascii=False, indent=2)
    evidence = [
        {"id": "ev_001", "claim_kind": "series", "claim": "Control count=12 SD=1.5 n=3",
         "source_ref": "data.csv", "locator": {"page": 1, "anchor": "row 2"},
         "quote": "Control,12,1.5,3", "status": "confirmed", "basis": "text",
         "maps_to": ["s1"], "notes": ""},
        {"id": "ev_002", "claim_kind": "series", "claim": "Treated count=8 SD=1.0 n=3",
         "source_ref": "data.csv", "locator": {"page": 1, "anchor": "row 3"},
         "quote": "Treated,8,1.0,3", "status": "confirmed", "basis": "text",
         "maps_to": ["s2"], "notes": ""},
    ]
    with open(os.path.join(work, "evidence_map.json"), "w", encoding="utf-8") as fh:
        json.dump(evidence, fh, ensure_ascii=False, indent=2)
    return indir, outdir, work


def run_pipeline(indir, outdir, work):
    spec = os.path.join(work, "figure_spec.json")
    ev = os.path.join(work, "evidence_map.json")
    svg = os.path.join(outdir, "figure.svg")
    steps = [
        ["scaffold", "--input", indir, "--out", outdir, "--work", work],
        ["extract", "--input", indir, "--out", outdir, "--work", work],
        ["render", "--spec", spec, "--svg", svg],
        ["export", "--svg", svg, "--out", outdir, "--work", work],
        ["merge", "--result", os.path.join(outdir, "result.json"),
         "--evidence", ev, "--spec", spec, "--work", work],
        ["validate", "--result", os.path.join(outdir, "result.json"),
         "--output-dir", outdir],
    ]
    for step in steps:
        r = run(step)
        if r.returncode != 0:
            print("FAIL step %s\nstdout=%s\nstderr=%s" % (step, r.stdout, r.stderr))
            return False
    return True


def main():
    root = tempfile.mkdtemp(prefix="skill_selftest_")
    try:
        indir, outdir, work = make_fixture(root)
        if not run_pipeline(indir, outdir, work):
            return 1

        result_path = os.path.join(outdir, "result.json")
        res = json.load(open(result_path, encoding="utf-8"))
        if res.get("case_id") != "selftest-case-001":
            print("FAIL case_id mismatch: %r" % res.get("case_id"))
            return 1
        if res.get("status") not in ("complete", "partial"):
            print("FAIL unexpected status: %r" % res.get("status"))
            return 1
        for field in ("case_id", "figure_files", "caption", "error_bar_type", "sample_sizes"):
            if field not in res:
                print("FAIL contract field missing: %s" % field)
                return 1
        prov = res.get("provenance") or []
        if not prov or not all(p.get("evidence_id") and p.get("confirmed") for p in prov):
            print("FAIL provenance/evidence linkage: %r" % (prov,))
            return 1

        svg = os.path.join(outdir, "figure.svg")
        if not os.path.exists(svg):
            print("FAIL figure.svg missing")
            return 1
        if ET is not None:
            try:
                ET.parse(svg)
            except Exception as exc:
                print("FAIL SVG parse: %s" % exc)
                return 1

        # 确定性：第二次运行同规格，比较 figure.svg 字节一致、result.json 去时间戳一致
        outdir2 = os.path.join(root, "output2")
        work2 = os.path.join(root, "work2")
        for d in (outdir2, work2):
            os.makedirs(d, exist_ok=True)
        spec = os.path.join(work, "figure_spec.json")
        ev = os.path.join(work, "evidence_map.json")
        svg2 = os.path.join(outdir2, "figure.svg")
        steps2 = [
            ["scaffold", "--input", indir, "--out", outdir2, "--work", work2],
            ["extract", "--input", indir, "--out", outdir2, "--work", work2],
            ["render", "--spec", spec, "--svg", svg2],
            ["export", "--svg", svg2, "--out", outdir2, "--work", work2],
            ["merge", "--result", os.path.join(outdir2, "result.json"),
             "--evidence", ev, "--spec", spec, "--work", work2],
        ]
        for step in steps2:
            r = run(step)
            if r.returncode != 0:
                print("FAIL second-run step %s: %s" % (step, r.stderr))
                return 1
        a = open(svg, "rb").read()
        b = open(svg2, "rb").read()
        if a != b:
            print("FAIL determinism: figure.svg differs across identical runs")
            return 1
        ra = normalize(json.load(open(result_path, encoding="utf-8")))
        rb = normalize(json.load(open(os.path.join(outdir2, "result.json"), encoding="utf-8")))
        if ra != rb:
            print("FAIL determinism: result.json (normalized) differs across runs")
            return 1

        print("selftest ok: pipeline + contract + SVG parse + determinism all passed")
        return 0
    finally:
        shutil.rmtree(root, ignore_errors=True)


if __name__ == "__main__":
    sys.exit(main())
