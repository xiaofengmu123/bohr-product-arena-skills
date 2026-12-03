#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""selftest.py — 交付前自检：空目录 / 坏 JSON / 缺输入 / 完整契约四态 + 产物校验。

退出码 0 表示通过。仅用 Python 标准库，调用同目录 main.py 的核心函数。
"""
import json
import os
import shutil
import subprocess
import sys
import tempfile
from types import SimpleNamespace

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)
import main  # noqa: E402

FAIL = []


def check(name, cond, detail=""):
    tag = "PASS" if cond else "FAIL"
    print("[%s] %s %s" % (tag, name, detail))
    if not cond:
        FAIL.append(name)


def write(path, text):
    os.makedirs(os.path.dirname(path), exist_ok=True)
    with open(path, "w", encoding="utf-8") as f:
        f.write(text)


def ns(inp, out, work, **kw):
    d = {"input": inp, "out": out, "work": work}
    d.update(kw)
    return SimpleNamespace(**d)


def test_help():
    rc = subprocess.call([sys.executable, "-B", os.path.join(HERE, "main.py"), "--help"],
                         stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
    check("help 退出码 0", rc == 0, "(rc=%d)" % rc)


def test_empty():
    root = tempfile.mkdtemp()
    inp, out, work = (os.path.join(root, k) for k in ("input", "output", "work"))
    for d in (inp, out, work):
        os.makedirs(d)
    rc = main.cmd_scaffold(ns(inp, out, work))
    r = json.load(open(os.path.join(out, "result.json"), encoding="utf-8"))
    check("空目录退出码 0", rc == 0)
    check("空目录 status=insufficient_evidence",
          r["status"] == "insufficient_evidence")
    check("空目录 case_id=unknown", r["case_id"] == "unknown")
    shutil.rmtree(root, ignore_errors=True)


def test_bad_json():
    root = tempfile.mkdtemp()
    inp, out, work = (os.path.join(root, k) for k in ("input", "output", "work"))
    for d in (inp, out, work):
        os.makedirs(d)
    write(os.path.join(inp, "case.json"), "{not json")
    rc = main.cmd_scaffold(ns(inp, out, work))
    r = json.load(open(os.path.join(out, "result.json"), encoding="utf-8"))
    check("坏 JSON 退出码 0", rc == 0)
    check("坏 JSON 仍落盘", os.path.exists(os.path.join(out, "result.json")))
    check("坏 JSON status 非 complete", r["status"] != "complete")
    shutil.rmtree(root, ignore_errors=True)


def test_contract():
    root = tempfile.mkdtemp()
    inp, out, work = (os.path.join(root, k) for k in ("input", "output", "work"))
    for d in (inp, out, work):
        os.makedirs(d)
    write(os.path.join(inp, "case.json"), json.dumps({
        "case_id": "demo-1",
        "output_contract": {
            "recovered_csv": "/app/output/points.csv",
            "figure_svg": "/app/output/curve.svg",
            "calibration": {"xmin": 0, "xmax": 1},
        }}))
    write(os.path.join(inp, "task.md"), "# demo task\n")
    rc = main.cmd_scaffold(ns(inp, out, work))
    r = json.load(open(os.path.join(out, "result.json"), encoding="utf-8"))
    check("契约回填退出码 0", rc == 0)
    check("case_id 回填", r["case_id"] == "demo-1")
    check("output_contract 键原样回填",
          all(k in r for k in ("recovered_csv", "figure_svg", "calibration")))
    check("runtime.contract_keys 记录", r["runtime"]["contract_keys"] ==
          ["calibration", "figure_svg", "recovered_csv"])
    shutil.rmtree(root, ignore_errors=True)


def test_validate_artifact():
    root = tempfile.mkdtemp()
    out = os.path.join(root, "output")
    os.makedirs(out)
    svg = os.path.join(out, "curve.svg")
    csvp = os.path.join(out, "points.csv")
    write(svg, '<svg xmlns="http://www.w3.org/2000/svg"><path d="M0 0L1 1"/></svg>')
    write(csvp, "curve_id,x,y\nc1,0,1\nc1,1,2\n")
    res = {
        "case_id": "demo-1", "status": "complete",
        "primary_outputs": [{"path": "curve.svg", "kind": "svg"}],
        "editable_source_files": [{"path": "curve.svg", "kind": "svg"}],
        "export_files": [], "data_files": [{"path": "points.csv", "kind": "csv"}],
        "provenance": [{"source_ref": "fig.png"}],
        "evidence_map": [{"locator": "p1", "quote": "x"}],
        "sources": [], "uncertainty": [], "pending_human": [],
        "errors": [], "degradations": [], "change_log": [],
        "runtime": {"contract_keys": ["recovered_csv"]},
        "recovered_csv": "points.csv",
    }
    write(os.path.join(out, "result.json"), json.dumps(res))
    rc = main.cmd_validate(ns("/input", out, os.path.join(root, "work"),
                              result=os.path.join(out, "result.json"), output_dir=out))
    check("产物校验通过", rc == 0, "(rc=%d)" % rc)
    # 缺产物应报错
    res2 = dict(res, primary_outputs=[{"path": "missing.svg", "kind": "svg"}])
    write(os.path.join(out, "result.json"), json.dumps(res2))
    rc2 = main.cmd_validate(ns("/input", out, os.path.join(root, "work"),
                               result=os.path.join(out, "result.json"), output_dir=out))
    check("缺产物退出码 1", rc2 == 1)
    shutil.rmtree(root, ignore_errors=True)


def main_selftest():
    test_help()
    test_empty()
    test_bad_json()
    test_contract()
    test_validate_artifact()
    print("=" * 50)
    if FAIL:
        print("FAILED: %s" % ", ".join(FAIL))
        return 1
    print("ALL PASS")
    return 0


if __name__ == "__main__":
    sys.exit(main_selftest())
