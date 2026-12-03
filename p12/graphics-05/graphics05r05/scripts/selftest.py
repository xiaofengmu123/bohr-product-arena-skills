#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""selftest.py — 交付前自检（仅 Python 标准库，退出码 0 为通过）。

覆盖：合成 XRD 案例端到端跑通、output_contract 字段逐一对齐、SVG 可解析、
change_log 非空且字段齐全、空输入/坏 JSON 降级不崩。
"""
import json
import math
import os
import shutil
import subprocess
import sys
import tempfile
import xml.etree.ElementTree as ET

HERE = os.path.dirname(os.path.abspath(__file__))
MAIN = os.path.join(HERE, "main.py")
ROOT = os.path.dirname(HERE)


def run(args):
    cp = subprocess.run([sys.executable, "-B", MAIN] + args,
                        stdout=subprocess.PIPE, stderr=subprocess.PIPE,
                        cwd=ROOT)
    try:
        out = json.loads(cp.stdout.decode("utf-8", "replace"))
    except ValueError:
        out = {"raw_stdout": cp.stdout.decode("utf-8", "replace")[:500]}
    return cp.returncode, out, cp.stderr.decode("utf-8", "replace")


def make_synthetic_case(root):
    """构造合成 XRD 案例：case.json 带 output_contract，一个 2θ/强度 CSV。"""
    inp = os.path.join(root, "input")
    os.makedirs(inp, exist_ok=True)
    contract = {
        "case_id": "xrd-synth-001",
        "figure": {"type": "string", "required": True,
                   "description": "主图文件路径"},
        "report": {"type": "string", "required": True,
                   "description": "质检报告路径"},
        "peaks_found": {"type": "integer", "required": True},
        "notes": {"type": "array", "required": False},
    }
    case = {
        "case_id": "xrd-synth-001",
        "task": "合成硅粉 XRD 数据成图并自查",
        "output_contract": contract,
        "materials": ["si_pattern.csv"],
    }
    with open(os.path.join(inp, "case.json"), "w", encoding="utf-8") as fh:
        json.dump(case, fh, ensure_ascii=False, indent=2)
    with open(os.path.join(inp, "task.md"), "w", encoding="utf-8") as fh:
        fh.write("# 合成 XRD 案例\n将数据画成 2θ/强度图并自查。\n")
    # 合成 Si 衍射：几个高斯峰 + 线性背景 + 一个负值点与一个尖刺（供检出）
    lines = ["2theta,intensity"]
    xs = []
    for i in range(400):
        t = 20.0 + i * 0.1
        y = 200.0 + 0.3 * t
        for center, h, w in ((28.4, 9000.0, 0.15), (47.3, 4200.0, 0.2),
                             (56.1, 2600.0, 0.25), (69.1, 800.0, 0.3),
                             (76.4, 700.0, 0.3)):
            y += h * math.exp(-((t - center) ** 2) / (2 * w * w))
        xs.append((t, y))
    xs[200] = (xs[200][0], -5.0)          # 负值（应检出）
    xs[300] = (xs[300][0], 25000.0)       # 尖刺（应检出）
    for t, y in xs:
        lines.append("%.4f,%.4f" % (t, y))
    with open(os.path.join(inp, "si_pattern.csv"), "w", encoding="utf-8") as fh:
        fh.write("\n".join(lines) + "\n")
    return inp


def main():
    failures = []
    with tempfile.TemporaryDirectory(prefix="xrdselftest_") as td:
        inp = make_synthetic_case(td)
        out = os.path.join(td, "output")
        work = os.path.join(td, "work")

        # 1) scaffold
        code, o, err = run(["scaffold", "--input", inp, "--out", out, "--work", work])
        if code != 0 or not o.get("ok"):
            failures.append("scaffold 失败: %s %s" % (o, err))

        # 2) extract
        code, o, err = run(["extract", "--input", inp, "--out", out, "--work", work])
        if code != 0 or not o.get("ok") or o.get("data_files") != 1:
            failures.append("extract 失败: %s %s" % (o, err))

        # 3) render
        spec = os.path.join(work, "figure_spec.json")
        svg = os.path.join(out, "figure.svg")
        code, o, err = run(["render", "--spec", spec, "--svg", svg, "--input", inp,
                            "--out", out, "--work", work])
        if code != 0 or not o.get("ok"):
            failures.append("render 失败: %s %s" % (o, err))

        # 4) export（无导出器时应诚实 failed，不视为失败）
        code, o, err = run(["export", "--svg", svg, "--out", out, "--work", work,
                            "--input", inp])
        if code != 0:
            failures.append("export 返回非零: %s" % (o,))

        # 5) merge
        ev = os.path.join(work, "evidence_map.json")
        code, o, err = run(["merge", "--result", os.path.join(out, "result.json"),
                            "--evidence", ev, "--spec", spec, "--work", work])
        if code != 0:
            failures.append("merge 失败: %s %s" % (o, err))

        # 6) validate
        code, o, err = run(["validate", "--result", os.path.join(out, "result.json"),
                            "--output-dir", out])
        if code != 0:
            failures.append("validate 失败: %s" % (o,))

        # 断言契约与产物
        res_path = os.path.join(out, "result.json")
        res = json.load(open(res_path, encoding="utf-8"))
        for key in ("case_id", "status", "change_log", "sources", "uncertainty",
                    "pending_human"):
            if key not in res:
                failures.append("result.json 缺少字段: %s" % key)
        # output_contract 全部必填字段都要出现在 result.json
        for key in ("case_id", "figure", "report", "peaks_found", "notes"):
            if key not in res:
                failures.append("output_contract 字段未回填: %s" % key)
        if not isinstance(res.get("change_log"), list) or not res["change_log"]:
            failures.append("change_log 为空或非数组")
        else:
            for entry in res["change_log"]:
                if not all(k in entry for k in ("time", "action", "detail")):
                    failures.append("change_log 条目缺字段")
                    break
        if not os.path.exists(svg):
            failures.append("SVG 未生成")
        else:
            try:
                ET.parse(svg)
            except ET.ParseError as exc:
                failures.append("SVG 不可解析: %s" % exc)
        issues = json.load(open(os.path.join(work, "extraction_report.json"),
                                encoding="utf-8")).get("issues", [])
        codes = {i["code"] for i in issues}
        if "negative_intensity" not in codes or "spike" not in codes:
            failures.append("未检出预期异常（负值/尖刺）: %s" % codes)

        # 7) 空输入目录：应退出 0 并写 insufficient 语义骨架，不崩
        empty_in = os.path.join(td, "empty_input")
        os.makedirs(empty_in, exist_ok=True)
        code, o, err = run(["scaffold", "--input", empty_in, "--out",
                            os.path.join(td, "empty_out"),
                            "--work", os.path.join(td, "empty_work")])
        if code != 0:
            failures.append("空输入 scaffold 非零退出: %s" % (o,))

        # 8) 坏 JSON：应容错不崩
        bad_in = os.path.join(td, "bad_input")
        os.makedirs(bad_in, exist_ok=True)
        with open(os.path.join(bad_in, "case.json"), "w", encoding="utf-8") as fh:
            fh.write("{ this is not json ")
        code, o, err = run(["scaffold", "--input", bad_in, "--out",
                            os.path.join(td, "bad_out"),
                            "--work", os.path.join(td, "bad_work")])
        if code != 0:
            failures.append("坏 JSON scaffold 非零退出: %s" % (o,))

    if failures:
        print("SELFTEST FAILED (%d)" % len(failures))
        for f in failures:
            print(" -", f)
        return 1
    print("SELFTEST PASSED: scaffold/extract/render/export/merge/validate 全链路通过，"
          "契约字段齐全、SVG 可解析、异常可检出、空输入与坏 JSON 降级正常。")
    return 0


if __name__ == "__main__":
    sys.exit(main())
