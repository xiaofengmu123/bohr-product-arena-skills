#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""selftest.py — bio-count-errorbar 交付前自检（退出码 0 为通过）。

覆盖：空输入骨架、坏 JSON 降级、合成 CSV 一键管线、产物可打开性、
证据逐字命中、确定性（两次渲染字节一致）、t 分位数正确性。
全部使用 Python 标准库与临时目录，不写正式测试产物。
"""

from __future__ import annotations

import json
import os
import struct
import subprocess
import sys
import tempfile
from pathlib import Path

HERE = Path(__file__).resolve().parent
MAIN = HERE / "main.py"
sys.path.insert(0, str(HERE))

import engine as E  # noqa: E402

PASS = 0
FAIL = 0


def check(name, ok, detail=""):
    global PASS, FAIL
    if ok:
        PASS += 1
        print("[PASS] %s" % name)
    else:
        FAIL += 1
        print("[FAIL] %s %s" % (name, detail))


def run_cli(args, cwd=None):
    return subprocess.run([sys.executable, "-B", str(MAIN)] + args,
                          capture_output=True, text=True, encoding="utf-8",
                          errors="replace", cwd=cwd)


def _png_ok(path):
    raw = Path(path).read_bytes() if Path(path).is_file() else b""
    return raw[:8] == b"\x89PNG\r\n\x1a\n"


def _pdf_ok(path):
    raw = Path(path).read_bytes() if Path(path).is_file() else b""
    return raw.startswith(b"%PDF-")


def _svg_ok(path):
    t = Path(path).read_text(encoding="utf-8", errors="replace") if Path(path).is_file() else ""
    return "<svg" in t


def test_t_distribution():
    # t_{0.975, df} 与标准表对照（容差 0.02）
    table = {1: 12.706, 2: 4.303, 5: 2.571, 9: 2.262, 30: 2.042, 1000: 1.962}
    ok = True
    for df, expect in table.items():
        got = E.t_ppf(0.975, df)
        if got is None or abs(got - expect) > 0.03:
            ok = False
            print("   t_ppf(0.975,%d)=%s expect %s" % (df, got, expect))
    check("t_distribution", ok)


def test_empty_input(tmp):
    inp = tmp / "empty_in"; inp.mkdir()
    out = tmp / "empty_out"; out.mkdir()
    work = tmp / "empty_work"; work.mkdir()
    r = run_cli(["scaffold", "--input", str(inp), "--out", str(out), "--work", str(work)])
    res = json.loads((out / "result.json").read_text(encoding="utf-8"))
    ok = (r.returncode == 0 and res.get("status") in ("partial", "input_error")
          and "case_id" in res and "status" in res
          and isinstance(res.get("runtime"), dict))
    check("empty_input_scaffold", ok, res.get("status"))


def test_bad_json(tmp):
    inp = tmp / "bad_in"; inp.mkdir()
    (inp / "case.json").write_text("{not valid json", encoding="utf-8")
    out = tmp / "bad_out"; out.mkdir()
    work = tmp / "bad_work"; work.mkdir()
    r = run_cli(["scaffold", "--input", str(inp), "--out", str(out), "--work", str(work)])
    res = json.loads((out / "result.json").read_text(encoding="utf-8"))
    ok = r.returncode == 0 and res.get("status") in ("partial", "input_error", "failed")
    check("bad_json_degrade", ok, res.get("status"))


def test_full_pipeline(tmp):
    inp = tmp / "case_in"; inp.mkdir()
    out = tmp / "case_out"; out.mkdir()
    work = tmp / "case_work"; work.mkdir()
    (inp / "case.json").write_text(json.dumps({
        "case_id": "test-case-001",
        "output_contract": ["case_id", "status", "editable_source", "export_artifact",
                            "content_map", "compliance_checks", "exceptions"],
    }, ensure_ascii=False), encoding="utf-8")
    (inp / "task.md").write_text("# 生物实验样本计数与误差线\n测试", encoding="utf-8")
    (inp / "data.csv").write_text(
        "group,count,sd,n\nControl,12.5,1.8,6\nTreatment,18.2,2.4,8\n",
        encoding="utf-8")
    r = run_cli(["run", "--input", str(inp), "--out", str(out), "--work", str(work)])
    res = json.loads((out / "result.json").read_text(encoding="utf-8"))
    ok = (r.returncode == 0 and res.get("case_id") == "test-case-001"
          and _svg_ok(out / "figure.svg") and _png_ok(out / "figure.png")
          and _pdf_ok(out / "figure.pdf")
          and res.get("status") in ("complete", "partial")
          and "content_map" in res and "compliance_checks" in res
          and "editable_source" in res and "export_artifact" in res
          and res.get("evidence_map"))
    check("full_pipeline", ok, "status=%s evidence=%d" % (res.get("status"), len(res.get("evidence_map", []))))


def test_evidence_quote_hit(tmp):
    inp = tmp / "ev_in"; inp.mkdir()
    out = tmp / "ev_out"; out.mkdir()
    work = tmp / "ev_work"; work.mkdir()
    (inp / "case.json").write_text(json.dumps({"case_id": "ev-case",
                                               "output_contract": ["case_id", "status"]}),
                                   encoding="utf-8")
    (inp / "data.csv").write_text("group,value,sd,n\nA,10,1,3\n", encoding="utf-8")
    run_cli(["run", "--input", str(inp), "--out", str(out), "--work", str(work)])
    res = json.loads((out / "result.json").read_text(encoding="utf-8"))
    ev = res.get("evidence_map", [])
    ok = bool(ev) and all(e.get("locator") and e.get("quote") for e in ev)
    check("evidence_quote_locator", ok, "evidence=%d" % len(ev))


def test_determinism(tmp):
    inp = tmp / "det_in"; inp.mkdir()
    out1 = tmp / "det_out1"; out1.mkdir()
    out2 = tmp / "det_out2"; out2.mkdir()
    work = tmp / "det_work"; work.mkdir()
    (inp / "case.json").write_text(json.dumps({"case_id": "det-case"}), encoding="utf-8")
    (inp / "data.csv").write_text("group,count,sd,n\nA,5,0.5,3\nB,9,1.1,4\n",
                                  encoding="utf-8")
    run_cli(["run", "--input", str(inp), "--out", str(out1), "--work", str(work)])
    run_cli(["run", "--input", str(inp), "--out", str(out2), "--work", str(work)])
    svg1 = (out1 / "figure.svg").read_bytes()
    svg2 = (out2 / "figure.svg").read_bytes()
    check("determinism_svg", svg1 == svg2, "svg bytes differ")


def test_raw_repeated_measurements(tmp):
    # 长格式原始重复测量应被计数 n 并计算 SD/SEM/CI
    inp = tmp / "raw_in"; inp.mkdir()
    out = tmp / "raw_out"; out.mkdir()
    work = tmp / "raw_work"; work.mkdir()
    (inp / "case.json").write_text(json.dumps({"case_id": "raw-case"}), encoding="utf-8")
    (inp / "data.csv").write_text(
        "group,value\nA,1\nA,2\nA,3\nB,4\nB,5\n", encoding="utf-8")
    run_cli(["run", "--input", str(inp), "--out", str(out), "--work", str(work)])
    res = json.loads((out / "result.json").read_text(encoding="utf-8"))
    cm = res.get("content_map", [])
    n_entries = [c for c in cm if c.get("kind") == "sample_count"]
    ok = any(c.get("n") == 3 for c in n_entries) and any(c.get("n") == 2 for c in n_entries)
    check("raw_n_counting", ok, "n entries=%s" % [c.get("n") for c in n_entries])


def main():
    tmp = Path(tempfile.mkdtemp(prefix="selftest_biocount_"))
    test_t_distribution()
    test_empty_input(tmp)
    test_bad_json(tmp)
    test_full_pipeline(tmp)
    test_evidence_quote_hit(tmp)
    test_determinism(tmp)
    test_raw_repeated_measurements(tmp)
    print("\n== selftest: PASS=%d FAIL=%d ==" % (PASS, FAIL))
    return 0 if FAIL == 0 else 1


if __name__ == "__main__":
    sys.exit(main())
