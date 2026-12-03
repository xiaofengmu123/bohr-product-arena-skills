#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""selftest.py — 无外部依赖的自检。

在临时目录合成两套电池数据（充放电曲线 + 循环性能），跑完整管线
scaffold→extract→render→export→merge→validate，随后校验：
  * result.json 可解析且含 case_id/status/sources/uncertainty/change_log
  * 生成 2 张图（充放电曲线 + 循环性能），figure*.svg 是合法 XML
  * figure*.png 实际落盘（外部渲染器缺失时由标准库回退器保证）
  * 空输入目录也能落合法 partial 骨架且不崩溃
退出码 0 表示通过；任何断言失败返回非 0。
"""
import json
import math
import os
import shutil
import subprocess
import sys
import tempfile
import xml.etree.ElementTree as ET

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
MAIN = os.path.join(ROOT, "scripts", "main.py")


def write(path, text):
    os.makedirs(os.path.dirname(path), exist_ok=True)
    with open(path, "w", encoding="utf-8") as f:
        f.write(text)


def make_demo(inp):
    write(os.path.join(inp, "case.json"), json.dumps({
        "case_id": "demo-battery", "title": "Demo Li-ion cell performance",
        "output_contract": {
            "case_id": "", "status": "", "editable_source_files": [],
            "export_files": [], "provenance": [], "sources": [],
            "uncertainty": [], "change_log": [],
        },
    }, ensure_ascii=False))
    write(os.path.join(inp, "task.md"),
          "# 电池充放电与循环性能作图\n\n依据给定数据绘制充放电曲线与循环性能图。\n")

    lines = ["Cycle,Voltage (V),Specific Capacity (mAh/g)"]
    for cyc in (1, 2, 50):
        for k in range(61):
            cap = k * 3.0
            v = 2.7 + 1.4 * math.sin(k / 60 * math.pi) + 0.03 * cyc
            lines.append("%d,%.4f,%.3f" % (cyc, v, cap))
    write(os.path.join(inp, "charge_discharge.csv"), "\n".join(lines) + "\n")

    cyc_lines = ["Cycle number,Discharge capacity (mAh/g),Charge capacity (mAh/g),Coulombic efficiency (%)"]
    for n in range(1, 101):
        dis = 165 * (1 - 0.0012 * n) + 2 * math.sin(n / 7)
        chg = dis * 1.005
        ce = 100 * (0.985 + 0.013 * (1 - math.exp(-n / 8)))
        cyc_lines.append("%d,%.3f,%.3f,%.3f" % (n, dis, chg, ce))
    write(os.path.join(inp, "cycling.csv"), "\n".join(cyc_lines) + "\n")


def run(args):
    p = subprocess.run([sys.executable, "-B", MAIN] + args,
                       stdout=subprocess.PIPE, stderr=subprocess.PIPE)
    if p.returncode != 0:
        raise RuntimeError("命令失败 %s -> rc=%d stderr=%s"
                           % (args, p.returncode, p.stderr.decode("utf-8", "replace")))
    return p.stdout.decode("utf-8", "replace").strip()


def main():
    tmp = tempfile.mkdtemp(prefix="batt-selftest-")
    inp = os.path.join(tmp, "input")
    out = os.path.join(tmp, "output")
    work = os.path.join(tmp, "work")
    try:
        make_demo(inp)
        run(["scaffold", "--input", inp, "--out", out, "--work", work])
        run(["extract", "--input", inp, "--out", out, "--work", work])
        run(["render", "--spec", os.path.join(work, "figure_spec.json"),
             "--out", out, "--work", work])
        run(["export", "--out", out, "--work", work])
        run(["merge", "--result", os.path.join(out, "result.json"),
             "--evidence", os.path.join(work, "evidence_map.json"),
             "--spec", os.path.join(work, "figure_spec.json"), "--work", work])
        validate_out = run(["validate", "--result", os.path.join(out, "result.json"),
                            "--output-dir", out])

        res = json.load(open(os.path.join(out, "result.json"), encoding="utf-8"))
        for key in ("case_id", "status", "sources", "uncertainty", "change_log",
                    "editable_source_files", "export_files", "provenance"):
            assert key in res, "result.json 缺字段 %s" % key
        assert res["case_id"] == "demo-battery", "case_id 错误"
        assert res["status"] in ("complete", "partial"), "status 异常: %s" % res["status"]
        assert len(res.get("figures", [])) == 2, "应生成 2 张图"

        for name in ("figure.svg", "figure_2.svg"):
            assert os.path.exists(os.path.join(out, name)), name + " 未生成"
            ET.parse(os.path.join(out, name))
        assert os.path.exists(os.path.join(out, "figure.png")), "figure.png 未生成"
        assert os.path.getsize(os.path.join(out, "figure.png")) > 100, "figure.png 为空"
        assert os.path.exists(os.path.join(out, "figure_2.png")), "figure_2.png 未生成"

        empty_in = os.path.join(tmp, "empty_input")
        empty_out = os.path.join(tmp, "empty_out")
        write(os.path.join(empty_in, "case.json"), '{"case_id": "empty-case"}')
        run(["scaffold", "--input", empty_in, "--out", empty_out, "--work",
             os.path.join(tmp, "empty_work")])
        eres = json.load(open(os.path.join(empty_out, "result.json"), encoding="utf-8"))
        assert eres["case_id"] == "empty-case" and eres["status"] == "partial"

        print("selftest ok  (validate: %s)" % validate_out)
        return 0
    finally:
        shutil.rmtree(tmp, ignore_errors=True)


if __name__ == "__main__":
    sys.exit(main())
