#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""selftest.py — 电池充放电与循环性能作图 Skill 自检。

覆盖四个场景：
  1) 空输入目录 -> scaffold 落合法 partial/input_error，退出码 0
  2) 坏 JSON case.json -> 不崩溃，仍落合法骨架
  3) 正常合成数据 -> 全链路 scaffold/extract/spec/render/export/merge/validate
  4) validate 真实捕获缺 locator/quote 的错误

运行：python -B scripts/selftest.py （全部通过退出码 0）
"""
import json
import os
import shutil
import sys
import tempfile
import xml.etree.ElementTree as ET

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)

import core as C  # noqa: E402
import main as M  # noqa: E402


CHECKS = []


def check(name, cond, detail=""):
    CHECKS.append((name, bool(cond), detail))
    mark = "PASS" if cond else "FAIL"
    print("[%s] %s%s" % (mark, name, (" :: " + detail) if detail else ""))


def run(cmdline):
    return M.main(cmdline)


# 合成电池数据（明确标注为合成数据，仅用于自检，不代表任何真实实验）
CYCLE_CSV = (
    "cycle,charge_capacity,discharge_capacity,coulombic_efficiency\n"
    "1,150.2,148.9,99.1\n"
    "2,149.1,147.8,99.5\n"
    "3,147.5,146.3,99.2\n"
    "4,146.0,145.1,99.4\n"
    "5,144.8,143.9,99.4\n"
    "10,140.2,139.5,99.5\n"
    "20,133.1,132.6,99.6\n"
    "50,120.4,120.0,99.7\n"
    "100,105.3,105.0,99.7\n"
)

CD_CSV = (
    "cycle,step,voltage,capacity\n"
    "1,chg,3.0,0\n"
    "1,chg,3.5,20\n"
    "1,chg,3.8,60\n"
    "1,chg,4.2,148\n"
    "1,dchg,3.8,40\n"
    "1,dchg,3.5,90\n"
    "1,dchg,3.0,148\n"
    "50,chg,3.0,0\n"
    "50,chg,3.5,18\n"
    "50,chg,3.8,55\n"
    "50,chg,4.2,140\n"
    "50,dchg,3.8,35\n"
    "50,dchg,3.5,85\n"
    "50,dchg,3.0,140\n"
)


def write(path, text):
    d = os.path.dirname(path)
    if d:
        os.makedirs(d, exist_ok=True)
    with open(path, "w", encoding="utf-8") as f:
        f.write(text)


def scenario_empty():
    root = tempfile.mkdtemp(prefix="selftest_empty_")
    inp, out, work = os.path.join(root, "in"), os.path.join(root, "out"), os.path.join(root, "work")
    os.makedirs(inp)
    rc = run(["scaffold", "--input", inp, "--out", out, "--work", work])
    r = C.read_json_any(os.path.join(out, "result.json"))
    check("空输入-scaffold退出0", rc == 0, "rc=%d" % rc)
    check("空输入-落合法result", isinstance(r, dict) and r.get("case_id") == "unknown",
          "case_id=%r" % (r or {}).get("case_id"))
    check("空输入-status诚实", (r or {}).get("status") in ("partial", "failed"),
          "status=%r" % (r or {}).get("status"))
    shutil.rmtree(root, ignore_errors=True)


def scenario_bad_json():
    root = tempfile.mkdtemp(prefix="selftest_badjson_")
    inp, out, work = os.path.join(root, "in"), os.path.join(root, "out"), os.path.join(root, "work")
    os.makedirs(inp)
    write(os.path.join(inp, "case.json"), "{not valid json")
    rc = run(["scaffold", "--input", inp, "--out", out, "--work", work])
    r = C.read_json_any(os.path.join(out, "result.json"))
    check("坏JSON-不崩溃", rc == 0, "rc=%d" % rc)
    check("坏JSON-仍落骨架", isinstance(r, dict) and "case_id" in r, "keys=%s" % sorted((r or {}).keys())[:6])
    shutil.rmtree(root, ignore_errors=True)


def scenario_full():
    root = tempfile.mkdtemp(prefix="selftest_full_")
    inp, out, work = os.path.join(root, "in"), os.path.join(root, "out"), os.path.join(root, "work")
    os.makedirs(inp)
    write(os.path.join(inp, "case.json"), json.dumps({
        "case_id": "selftest-battery-001",
        "output_contract": {
            "case_id": "selftest-battery-001",
            "primary_outputs": [{"path": "figure.svg", "kind": "svg"}],
            "required_formats": ["svg", "png"],
        },
    }, ensure_ascii=False))
    write(os.path.join(inp, "task.md"), "# 电池充放电与循环性能作图\n")
    write(os.path.join(inp, "cycle_data.csv"), CYCLE_CSV)
    write(os.path.join(inp, "cd_data.csv"), CD_CSV)

    rc0 = run(["scaffold", "--input", inp, "--out", out, "--work", work])
    rc1 = run(["extract", "--input", inp, "--out", out, "--work", work])
    spec_path = os.path.join(work, "figure_spec.json")
    rc2 = run(["spec", "--input", inp, "--out", spec_path, "--work", work])
    svg_path = os.path.join(out, "figure.svg")
    rc3 = run(["render", "--spec", spec_path, "--svg", svg_path])
    rc4 = run(["export", "--svg", svg_path, "--out", out, "--work", work, "--spec", spec_path])
    result_path = os.path.join(out, "result.json")
    rc5 = run(["merge", "--result", result_path,
               "--evidence", os.path.join(work, "evidence_map.json"),
               "--spec", spec_path, "--work", work])
    rc6 = run(["validate", "--result", result_path, "--output-dir", out])

    spec = C.read_json_any(spec_path)
    check("全链路-各步退出码", [rc0, rc1, rc2, rc3, rc4, rc5] == [0, 0, 0, 0, 0, 0],
          "rcs=%s" % [rc0, rc1, rc2, rc3, rc4, rc5])
    check("全链路-spec识别双面板", (spec or {}).get("plot_kind") in ("dual", "cycle_performance", "charge_discharge"),
          "plot_kind=%r" % (spec or {}).get("plot_kind"))
    check("全链路-SVG可解析", os.path.exists(svg_path) and _svg_ok(svg_path))
    inv = C.svg_inventory(svg_path) if os.path.exists(svg_path) else {}
    check("全链路-SVG含polyline", inv.get("counts", {}).get("polylines", 0) > 0,
          "polylines=%d" % inv.get("counts", {}).get("polylines", 0))
    png = os.path.join(out, "figure.png")
    w, h = C.png_dimensions(png) if os.path.exists(png) else (None, None)
    check("全链路-PNG产出且尺寸正确", w == C.CANVAS_W and h == C.CANVAS_H, "%sx%s" % (w, h))
    check("全链路-validate通过", rc6 == 0, "rc=%d" % rc6)
    r = C.read_json_any(result_path)
    evs = (r or {}).get("evidence_map", [])
    check("全链路-证据含locator+quote",
          all(e.get("locator") and e.get("quote") for e in evs) and len(evs) > 0,
          "evidence=%d" % len(evs))
    check("全链路-契约键回填",
          (r or {}).get("required_formats") == ["svg", "png"],
          "required_formats=%r" % (r or {}).get("required_formats"))
    # 确定性：重跑 render 字节一致
    svg2 = os.path.join(work, "figure2.svg")
    run(["render", "--spec", spec_path, "--svg", svg2])
    b1 = open(svg_path, "rb").read()
    b2 = open(svg2, "rb").read()
    check("确定性-重复渲染一致", b1 == b2)
    shutil.rmtree(root, ignore_errors=True)


def scenario_validate_catches():
    root = tempfile.mkdtemp(prefix="selftest_val_")
    out = os.path.join(root, "out")
    os.makedirs(out)
    bad = os.path.join(out, "result.json")
    C.save_json(bad, {
        "case_id": "x", "status": "complete",
        "primary_outputs": [], "editable_source_files": [], "export_files": [],
        "sources": [], "uncertainty": [], "pending_human": [], "change_log": [],
        "evidence_map": [{"id": "ev_bad", "claim": "缺locator和quote"}],
    })
    issues, _w = C.validate_result(bad, out)
    check("校验-捕获缺locator/quote",
          any("locator" in i for i in issues) and any("quote" in i for i in issues),
          "issues=%s" % issues)
    shutil.rmtree(root, ignore_errors=True)


def _svg_ok(path):
    try:
        ET.parse(path)
        return True
    except Exception:
        return False


def main():
    print("== selftest: battery charge/discharge & cycle performance ==")
    scenario_empty()
    scenario_bad_json()
    scenario_full()
    scenario_validate_catches()
    failed = [c for c in CHECKS if not c[1]]
    print("\n%d/%d checks passed" % (len(CHECKS) - len(failed), len(CHECKS)))
    if failed:
        for name, _ok, detail in failed:
            print("FAILED: %s :: %s" % (name, detail))
        return 1
    return 0


if __name__ == "__main__":
    sys.exit(main())
