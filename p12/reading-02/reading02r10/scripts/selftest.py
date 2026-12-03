#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""selftest.py — sci-figure-reading 自检脚本（仅标准库）。

对照 SKILL.md 自检清单逐条执行，退出码 0 表示全部通过。不依赖正式案例：
用临时目录构造空输入 / 坏 JSON / 缺输入三种场景，验证降级与运行稳定性。
"""
from __future__ import annotations

import json
import os
import subprocess
import sys
import tempfile
from typing import Any, List

_HERE = os.path.dirname(os.path.abspath(__file__))
if _HERE not in sys.path:
    sys.path.insert(0, _HERE)
import core_impl  # noqa: E402

PY = [sys.executable, "-B"]
MAIN = os.path.join(_HERE, "main.py")
CORE = os.path.join(_HERE, "core_impl.py")

PASS, FAIL = 0, 0
RESULTS: List[str] = []


def check(name: str, cond: bool, detail: str = "") -> None:
    global PASS, FAIL
    if cond:
        PASS += 1
        RESULTS.append("[PASS] %s %s" % (name, detail))
    else:
        FAIL += 1
        RESULTS.append("[FAIL] %s %s" % (name, detail))


def run(cmd: List[str], **kw: Any) -> subprocess.CompletedProcess:
    return subprocess.run(cmd, capture_output=True, text=True,
                          encoding="utf-8", errors="replace", **kw)


# --------------------------------------------------------------------------
# 1. 读数助手：轴类型 / 坐标标定 / 单位量级
# --------------------------------------------------------------------------

def test_helpers() -> None:
    lin = core_impl.classify_scale_type(["0", "10", "20", "30"])
    check("classify: 等差刻度判为 linear", lin["scale_type"] == "linear", str(lin))
    log = core_impl.classify_scale_type(["1", "10", "100", "1000"])
    check("classify: 等比刻度判为 log", log["scale_type"] == "log", str(log))
    check("calibrate: 线性标定中点", core_impl.linear_calibrate(50, 0, 0, 100, 100) == 50.0)
    v = core_impl.log_calibrate(50, 0, 1, 100, 100)
    check("logcal: 对数标定中点=10", abs(v - 10.0) < 1e-9, str(v))
    u1 = core_impl.unit_info("mV")
    check("unit: mV=1e-3 V", u1["magnitude"] == 1e-3 and u1["base_unit"] == "V", str(u1))
    u2 = core_impl.unit_info("min")
    check("unit: min 不误拆为 m+in", u2["prefix"] is None, str(u2))


# --------------------------------------------------------------------------
# 2. IR 数据模型：合法/非法
# --------------------------------------------------------------------------

def test_ir() -> None:
    fig = core_impl.FigureIR(
        figure_id="Fig. 2", type="multipanel", n_panels=1,
        panels=[core_impl.Panel(
            panel_id="a", type="line",
            axes=[core_impl.Axis(role="x", label="Time", unit="min",
                                 scale_type="linear", locator="fig2.panel_a.axis_x",
                                 quote="Time (min)")],
            series=[core_impl.Series(
                series_id="WT", label="WT", visual="solid blue circle",
                data_points=[core_impl.DataPoint(x=0, y=1.2, y_err=0.1)],
                n_points=1)],
        )],
    )
    check("IR: 合法 FigureIR 校验通过", core_impl.validate_figure(fig) == [],
          str(core_impl.validate_figure(fig)))
    bad = core_impl.FigureIR(figure_id="", panels=[core_impl.Panel(panel_id="")])
    check("IR: 缺 figure_id 被检出", any("figure_id" in e for e in core_impl.validate_figure(bad)))
    tbl = core_impl.TableIR(table_id="Table 1", n_rows=1,
                            rows=[["Control", "1.2", "0.1"]])
    check("IR: 合法 TableIR 校验通过", core_impl.validate_table(tbl) == [])
    c = core_impl.Claim(field="answer", value="1.2", evidence_class="direct_read",
                        locator="fig2.panel_a", quote="Time (min)",
                        confidence="high")
    check("IR: 直接读数 Claim 带证据校验通过", core_impl.validate_claim(c) == [])
    c2 = core_impl.Claim(field="answer", value="?", evidence_class="direct_read")
    check("IR: 缺证据的 direct_read 被检出", any("locator/quote" in e for e in core_impl.validate_claim(c2)))


# --------------------------------------------------------------------------
# 3. result 骨架与校验
# --------------------------------------------------------------------------

def test_result() -> None:
    sk = core_impl.make_skeleton("c1", {"answer": None, "axis_type": None},
                                 status="partial")
    check("result: 骨架含 case_id/status/契约字段",
          sk.get("case_id") == "c1" and sk.get("status") == "partial"
          and "answer" in sk and "axis_type" in sk)
    check("result: 骨架三态 uncertainty 齐全",
          all(k in sk["uncertainty"] for k in ("not_reported", "conflicts", "low_confidence")))
    check("result: 骨架校验通过", core_impl.validate_result(sk, ["answer", "axis_type"]) == [])
    bad = dict(sk)
    bad.pop("case_id")
    check("result: 缺 case_id 被检出", any("case_id" in e for e in core_impl.validate_result(bad)))
    bad2 = dict(sk)
    bad2["sources"] = [{"locator": "", "quote": ""}]
    check("result: 空 locator/quote 的 source 被检出",
          any("locator" in e for e in core_impl.validate_result(bad2, ["answer", "axis_type"])))


# --------------------------------------------------------------------------
# 4. 命令行稳定性与三种降级场景
# --------------------------------------------------------------------------

def test_cli() -> None:
    r = run(PY + ["-B", MAIN, "--help"])
    check("main.py --help 退出码 0", r.returncode == 0, "rc=%d" % r.returncode)
    r = run(PY + ["-B", CORE, "--help"])
    check("core_impl.py --help 退出码 0", r.returncode == 0, "rc=%d" % r.returncode)
    r = run(PY + ["-B", CORE, "classify", "--ticks", "0,10,20,30"])
    check("classify CLI 退出码 0", r.returncode == 0, r.stdout.strip())


def _run_skill(in_dir: str, out_dir: str, work_dir: str) -> subprocess.CompletedProcess:
    return run(PY + ["-B", MAIN, "--input", in_dir, "--output", out_dir,
                     "--work", work_dir])


def test_degradations() -> None:
    with tempfile.TemporaryDirectory() as base:
        # 空输入
        empty_in = os.path.join(base, "empty_in")
        os.makedirs(empty_in)
        out1, work1 = os.path.join(base, "out1"), os.path.join(base, "work1")
        r = _run_skill(empty_in, out1, work1)
        ok = r.returncode == 0
        status = None
        try:
            status = json.load(open(os.path.join(out1, "result.json"),
                                    encoding="utf-8"))["status"]
        except Exception as e:  # noqa: BLE001
            ok = False
            check("降级: 空输入写合法 result.json", False, str(e))
        check("降级: 空输入 status=insufficient_evidence",
              ok and status == "insufficient_evidence", "rc=%d status=%s" % (r.returncode, status))
        # 坏 JSON
        bad_in = os.path.join(base, "bad_in")
        os.makedirs(bad_in)
        with open(os.path.join(bad_in, "case.json"), "w", encoding="utf-8") as fh:
            fh.write("{ this is not json")
        out2, work2 = os.path.join(base, "out2"), os.path.join(base, "work2")
        r = _run_skill(bad_in, out2, work2)
        status = None
        try:
            status = json.load(open(os.path.join(out2, "result.json"),
                                    encoding="utf-8"))["status"]
        except Exception as e:  # noqa: BLE001
            check("降级: 坏 JSON 写合法 result.json", False, str(e))
        check("降级: 坏 JSON status=input_error",
              status == "input_error", "rc=%d status=%s" % (r.returncode, status))
        # 缺输入目录
        missing_in = os.path.join(base, "no_such_dir")
        out3, work3 = os.path.join(base, "out3"), os.path.join(base, "work3")
        r = _run_skill(missing_in, out3, work3)
        ok = r.returncode == 0
        try:
            status = json.load(open(os.path.join(out3, "result.json"),
                                    encoding="utf-8"))["status"]
        except Exception as e:  # noqa: BLE001
            ok = False
            check("降级: 缺输入写合法 result.json", False, str(e))
        check("降级: 缺输入 status=input_error",
              ok and status == "input_error", "rc=%d status=%s" % (r.returncode, status))


def test_finalize() -> None:
    with tempfile.TemporaryDirectory() as base:
        in_dir = os.path.join(base, "in")
        os.makedirs(in_dir)
        with open(os.path.join(in_dir, "case.json"), "w", encoding="utf-8") as fh:
            json.dump({"case_id": "c-test", "output_contract": {"answer": None}},
                      fh)
        out_dir, work_dir = os.path.join(base, "out"), os.path.join(base, "work")
        _run_skill(in_dir, out_dir, work_dir)
        r = run(PY + ["-B", MAIN, "--input", in_dir, "--output", out_dir,
                      "--work", work_dir, "--action", "finalize"])
        check("finalize 退出码 0", r.returncode == 0, r.stdout.strip())


# --------------------------------------------------------------------------

def main() -> int:
    test_helpers()
    test_ir()
    test_result()
    test_cli()
    test_degradations()
    test_finalize()
    print("\n".join(RESULTS))
    print("\nPASS=%d FAIL=%d" % (PASS, FAIL))
    return 0 if FAIL == 0 else 1


if __name__ == "__main__":
    sys.exit(main())
