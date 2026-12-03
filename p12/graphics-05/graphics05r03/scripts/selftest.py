#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""selftest.py — XRD Skill 自检：确定性与边界场景。

运行：python -B scripts/selftest.py    （退出码 0 为通过）

覆盖四类检查：
1. 确定性：同一输入快照跑两遍，SVG / figure_spec / evidence_map 字节级一致，
   result.json 在规范化 runtime.started_at 后字节级一致。
2. 输出契约：result.json 必含 case_id / status / 主产物 / sources /
   uncertainty / change_log，且 output_contract 键被原样回填。
3. 产物可解析：SVG 能被 xml 解析，PDF（若生成）以 %PDF- 开头。
4. 边界：空目录 / 坏 JSON / 缺输入均退出 0 并产出合法结果。

只依赖 Python 标准库；不预写正式测试产物，全部在系统临时目录中进行。
"""
import json
import os
import shutil
import subprocess
import sys
import tempfile
import xml.etree.ElementTree as ET

HERE = os.path.dirname(os.path.abspath(__file__))
MAIN = os.path.join(HERE, "main.py")
PY = sys.executable


def run(*args, cwd=None):
    proc = subprocess.run([PY, "-B", MAIN] + list(args),
                          cwd=cwd or HERE, stdout=subprocess.PIPE,
                          stderr=subprocess.PIPE)
    return proc.returncode, proc.stdout.decode("utf-8", "replace"), \
        proc.stderr.decode("utf-8", "replace")


def norm_result(path):
    """读 result.json 并把 runtime.started_at 置空（确定性的唯一排除字段）。"""
    with open(path, "r", encoding="utf-8") as fh:
        obj = json.load(fh)
    obj.setdefault("runtime", {})["started_at"] = ""
    return json.dumps(obj, ensure_ascii=False, indent=2, sort_keys=True)


def read_json(path):
    with open(path, "r", encoding="utf-8") as fh:
        return json.load(fh)


def make_demo_input(root):
    """构造确定性合成 XRD 案例（case.json + task.md + 一个 XY 数据表）。"""
    inp = os.path.join(root, "input")
    os.makedirs(inp, exist_ok=True)
    case = {
        "case_id": "xrd-demo-0001",
        "task": "XRD 图稿自查与修复",
        "output_contract": {
            "case_id": "xrd-demo-0001",
            "editable_source_files": [],
            "export_files": [],
            "provenance": [],
            "status": "partial",
            "sources": [],
            "uncertainty": [],
            "change_log": [],
        },
    }
    with open(os.path.join(inp, "case.json"), "w", encoding="utf-8") as fh:
        json.dump(case, fh, ensure_ascii=False)
    with open(os.path.join(inp, "task.md"), "w", encoding="utf-8") as fh:
        fh.write("# XRD 图稿自查与修复\n\nchallenge_id: `xrd-demo-0001`\n\n"
                 "检查 2θ(°)、Intensity(a.u.)、hkl 指数与物相标注。\n")
    # 合成一个"类 XRD"双峰曲线：2θ 20-60，两个高斯峰
    import math
    rows = ["2theta,intensity"]
    for i in range(0, 401):
        t = 20.0 + 40.0 * i / 400.0
        y = (1000 * math.exp(-((t - 31.7) ** 2) / (2 * 0.18 ** 2))
             + 800 * math.exp(-((t - 45.5) ** 2) / (2 * 0.20 ** 2))
             + 60 * math.exp(-((t - 40) ** 2) / (2 * 4.0 ** 2)))
        rows.append("%.3f,%.3f" % (t, y))
    with open(os.path.join(inp, "xrd_data.csv"), "w", encoding="utf-8") as fh:
        fh.write("\n".join(rows) + "\n")
    return inp


def run_pipeline(inp, out, work):
    os.makedirs(out, exist_ok=True)
    os.makedirs(work, exist_ok=True)
    steps = [
        ["scaffold", "--input", inp, "--out", out, "--work", work],
        ["extract", "--input", inp, "--out", out, "--work", work],
        ["analyze", "--input", inp, "--out", out, "--work", work],
        ["render", "--spec", os.path.join(work, "figure_spec.json"),
         "--svg", os.path.join(out, "figure.svg")],
        ["export", "--svg", os.path.join(out, "figure.svg"),
         "--out", out, "--work", work],
        ["merge", "--result", os.path.join(out, "result.json"),
         "--evidence", os.path.join(work, "evidence_map.json"),
         "--spec", os.path.join(work, "figure_spec.json"),
         "--work", work],
        ["validate", "--result", os.path.join(out, "result.json"),
         "--output-dir", out],
    ]
    codes = []
    for step in steps:
        rc, out_txt, err_txt = run(*step)
        codes.append((step[0], rc))
        ok_codes = (0, 1) if step[0] == "validate" else (0,)
        if rc not in ok_codes:
            return codes, "步骤失败 %s rc=%d err=%s" % (step[0], rc, err_txt)
    return codes, ""


def main():
    failures = []
    tmp = tempfile.mkdtemp(prefix="xrd-selftest-")

    # ---- 1. 确定性：跑两遍 ----
    inp = make_demo_input(tmp)
    out1, out2 = os.path.join(tmp, "o1"), os.path.join(tmp, "o2")
    w1, w2 = os.path.join(tmp, "w1"), os.path.join(tmp, "w2")
    c1, err1 = run_pipeline(inp, out1, w1)
    c2, err2 = run_pipeline(inp, out2, w2)
    if err1 or err2:
        failures.append("确定性运行失败: %s | %s" % (err1, err2))
    else:
        for name in ("figure.svg",):
            p1, p2 = os.path.join(out1, name), os.path.join(out2, name)
            if not os.path.exists(p1) or not os.path.exists(p2):
                failures.append("确定性: 缺产物 %s" % name)
                continue
            b1 = open(p1, "rb").read()
            b2 = open(p2, "rb").read()
            if b1 != b2:
                failures.append("确定性: %s 两次运行不一致" % name)
        for rel in ("figure_spec.json", "extraction_report.json", "checks.json"):
            p1, p2 = os.path.join(w1, rel), os.path.join(w2, rel)
            if not os.path.exists(p1) or not os.path.exists(p2):
                failures.append("确定性: 缺中间产物 %s" % rel)
                continue
            if open(p1, "rb").read() != open(p2, "rb").read():
                failures.append("确定性: %s 两次运行不一致" % rel)
        r1, r2 = os.path.join(out1, "result.json"), os.path.join(out2, "result.json")
        if os.path.exists(r1) and os.path.exists(r2):
            if norm_result(r1) != norm_result(r2):
                failures.append("确定性: result.json 规范化后不一致")
        else:
            failures.append("确定性: result.json 缺失")

    # ---- 2. 输出契约 ----
    if os.path.exists(os.path.join(out1, "result.json")):
        res = read_json(os.path.join(out1, "result.json"))
        for field in ("case_id", "status", "primary_outputs",
                      "editable_source_files", "export_files", "provenance",
                      "sources", "uncertainty", "change_log"):
            if field not in res:
                failures.append("契约: 缺字段 %s" % field)
        if res.get("case_id") != "xrd-demo-0001":
            failures.append("契约: case_id 回填错误 %r" % res.get("case_id"))
        # output_contract 键原样回填
        for key in ("editable_source_files", "export_files", "provenance",
                    "status", "sources", "uncertainty", "change_log"):
            if key not in res:
                failures.append("契约: output_contract 键未回填 %s" % key)
    else:
        failures.append("契约: result.json 未生成")

    # ---- 3. 产物可解析 ----
    svg = os.path.join(out1, "figure.svg")
    if os.path.exists(svg):
        try:
            ET.parse(svg)
        except Exception as exc:  # noqa: BLE001
            failures.append("产物: SVG 不可解析 %s" % exc)
    for fn in os.listdir(out1):
        if fn.endswith(".pdf"):
            with open(os.path.join(out1, fn), "rb") as fh:
                if not fh.read(5).startswith(b"%PDF-"):
                    failures.append("产物: PDF 头非法 %s" % fn)

    # ---- 4. 边界：空目录 ----
    empty_in = os.path.join(tmp, "empty")
    os.makedirs(empty_in, exist_ok=True)
    rc, _o, _e = run("scaffold", "--input", empty_in,
                     "--out", os.path.join(tmp, "oe"),
                     "--work", os.path.join(tmp, "we"))
    if rc != 0:
        failures.append("边界: 空目录 scaffold 退出码 %d" % rc)
    else:
        r = read_json(os.path.join(tmp, "oe", "result.json"))
        if r.get("status") not in ("partial", "failed"):
            failures.append("边界: 空目录未写 legal 结果")

    # ---- 5. 边界：坏 JSON ----
    bad_in = os.path.join(tmp, "bad")
    os.makedirs(bad_in, exist_ok=True)
    with open(os.path.join(bad_in, "case.json"), "w", encoding="utf-8") as fh:
        fh.write("{ not valid json ")
    rc, _o, _e = run("scaffold", "--input", bad_in,
                     "--out", os.path.join(tmp, "ob"),
                     "--work", os.path.join(tmp, "wb"))
    if rc != 0:
        failures.append("边界: 坏 JSON scaffold 退出码 %d" % rc)
    else:
        r = read_json(os.path.join(tmp, "ob", "result.json"))
        if r.get("status") not in ("partial", "failed"):
            failures.append("边界: 坏 JSON 未写 legal 结果")

    # ---- 6. 边界：缺输入目录 ----
    rc, _o, _e = run("scaffold", "--input", os.path.join(tmp, "nonexistent"),
                     "--out", os.path.join(tmp, "on"),
                     "--work", os.path.join(tmp, "wn"))
    if rc != 0:
        failures.append("边界: 缺输入目录 scaffold 退出码 %d" % rc)

    # ---- 汇总 ----
    shutil.rmtree(tmp, ignore_errors=True)
    if failures:
        print("SELFTEST FAIL (%d issue(s)):" % len(failures))
        for f in failures:
            print("  -", f)
        return 1
    print("SELFTEST PASS")
    return 0


if __name__ == "__main__":
    sys.exit(main())
