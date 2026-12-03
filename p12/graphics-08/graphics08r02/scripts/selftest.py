#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""selftest.py — 交付前自检：空输入 / 坏 JSON / 正常宽表 / 内嵌长表。

运行：python -B scripts/selftest.py   （退出码 0 为通过）
不依赖网络，不依赖第三方包，全部在系统临时目录完成。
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


def run_cli(args):
    return subprocess.run([sys.executable, "-B", MAIN] + args,
                          capture_output=True, text=True, timeout=180)


def check_common(tmp, case_id=None):
    out = os.path.join(tmp, "output")
    res_path = os.path.join(out, "result.json")
    assert os.path.exists(res_path), "result.json 缺失"
    res = json.load(open(res_path, encoding="utf-8"))
    assert "case_id" in res and "status" in res, "缺 case_id/status"
    if case_id is not None:
        assert res["case_id"] == case_id, "case_id 不符: %r" % res["case_id"]
    svg = os.path.join(out, "figure.svg")
    assert os.path.exists(svg), "figure.svg 缺失"
    ET.parse(svg)
    png = os.path.join(out, "figure.png")
    assert os.path.exists(png), "figure.png 缺失"
    with open(png, "rb") as f:
        assert f.read(8) == b"\x89PNG\r\n\x1a\n", "figure.png 魔数错误"
    return res


def test_wide(tmp):
    os.makedirs(os.path.join(tmp, "input"), exist_ok=True)
    with open(os.path.join(tmp, "input", "data.csv"), "w", encoding="utf-8") as f:
        f.write("group,n,mean,sd\nControl,12,1.05,0.21\n")
        f.write("Treatment A,10,2.34,0.45\nTreatment B,9,3.12,0.60\n")
    with open(os.path.join(tmp, "input", "case.json"), "w", encoding="utf-8") as f:
        json.dump({"case_id": "demo-wide",
                   "title": "Wide table demo",
                   "output_contract": {"figure_svg": "svg",
                                       "figure_png": "png"}}, f)
    p = run_cli(["run", "--input", os.path.join(tmp, "input"),
                 "--out", os.path.join(tmp, "output"),
                 "--work", os.path.join(tmp, "work")])
    assert p.returncode == 0, "run 退出码非 0: %s" % p.stderr
    res = check_common(tmp, "demo-wide")
    assert len(res.get("evidence_map", [])) == 3, "evidence 数应为 3"
    for e in res["evidence_map"]:
        assert e.get("locator") and e.get("quote"), "证据缺 locator/quote"
    assert res["status"] in ("complete", "partial")
    assert res.get("figure_svg") == "figure.svg"
    print("ok wide table")


def test_long(tmp):
    os.makedirs(os.path.join(tmp, "input"), exist_ok=True)
    case = {"case_id": "demo-long", "title": "Long inline data",
            "data": {"Control": [1.0, 1.1, 0.9],
                     "Treatment": [2.1, 2.3, 1.9]},
            "output_contract": ["figure.svg", "figure.png"]}
    with open(os.path.join(tmp, "input", "case.json"), "w", encoding="utf-8") as f:
        json.dump(case, f)
    p = run_cli(["run", "--input", os.path.join(tmp, "input"),
                 "--out", os.path.join(tmp, "output"),
                 "--work", os.path.join(tmp, "work")])
    assert p.returncode == 0, "run 退出码非 0: %s" % p.stderr
    res = check_common(tmp, "demo-long")
    assert len(res.get("evidence_map", [])) == 2
    print("ok long inline data")


def test_empty(tmp):
    os.makedirs(os.path.join(tmp, "input"), exist_ok=True)
    p = run_cli(["scaffold", "--input", os.path.join(tmp, "input"),
                 "--out", os.path.join(tmp, "output"),
                 "--work", os.path.join(tmp, "work")])
    assert p.returncode == 0, "scaffold 退出码非 0: %s" % p.stderr
    res_path = os.path.join(tmp, "output", "result.json")
    assert os.path.exists(res_path)
    res = json.load(open(res_path, encoding="utf-8"))
    assert res["case_id"] == "unknown" and res["status"] == "partial"
    print("ok empty input scaffold")


def test_bad_json(tmp):
    os.makedirs(os.path.join(tmp, "input"), exist_ok=True)
    with open(os.path.join(tmp, "input", "case.json"), "w", encoding="utf-8") as f:
        f.write("{this is not valid json")
    p = run_cli(["run", "--input", os.path.join(tmp, "input"),
                 "--out", os.path.join(tmp, "output"),
                 "--work", os.path.join(tmp, "work")])
    res_path = os.path.join(tmp, "output", "result.json")
    assert os.path.exists(res_path), "坏 JSON 也应留下合法 result.json"
    res = json.load(open(res_path, encoding="utf-8"))
    assert "status" in res and "case_id" in res
    print("ok bad json degradation (exit=%d)" % p.returncode)


def main():
    base = tempfile.mkdtemp(prefix="bio-plot-selftest-")
    try:
        test_wide(os.path.join(base, "wide"))
        test_long(os.path.join(base, "long"))
        test_empty(os.path.join(base, "empty"))
        test_bad_json(os.path.join(base, "badjson"))
        print("SELFTEST PASS")
        return 0
    except AssertionError as e:
        print("SELFTEST FAIL:", e)
        return 1
    finally:
        shutil.rmtree(base, ignore_errors=True)


if __name__ == "__main__":
    sys.exit(main())
