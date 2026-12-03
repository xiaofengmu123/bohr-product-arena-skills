#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""selftest.py — 交付前自检（退出码 0 为通过）。

覆盖（本版变体重点=鲁棒性）：脚本可导入、空输入降级、坏 JSON 容错、坏编码容错、
超大文件跳过、缺参数/未知参数受控退出、合成电池数据全流程（含 charge/discharge 分段）、
结果契约校验、重复运行确定性、--help 与 probe。全部只用标准库，不预写正式答案。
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

FAILURES = []


def check(name, cond, detail=""):
    tag = "PASS" if cond else "FAIL"
    print("[%s] %s%s" % (tag, name, (" - " + detail) if detail else ""))
    if not cond:
        FAILURES.append(name)


def run(args, cwd=None):
    proc = subprocess.run([PY, "-B", MAIN] + args, cwd=cwd or HERE,
                          stdout=subprocess.PIPE, stderr=subprocess.PIPE)
    out = proc.stdout.decode("utf-8", "replace")
    err = proc.stderr.decode("utf-8", "replace")
    try:
        data = json.loads(out.strip().splitlines()[-1])
    except Exception:
        data = None
    return proc.returncode, data, out, err


def has_traceback(out, err):
    return "Traceback" in out or "Traceback" in err


def make_battery_csv(path):
    """构造含充放电路径（容量先升后降）的电池数据。"""
    lines = ["Cycle Index,Specific Capacity (mAh/g),Voltage (V),"
             "Current (mA),Coulombic Efficiency (%)"]
    for cyc in (1, 2, 5, 10):
        n = 80
        for i in range(n):
            if i < n // 2:
                cap = i * 2.0
            else:
                cap = (n - 1 - i) * 2.0
            vol = 3.0 + 0.9 * cap / max(1, (n // 2 - 1) * 2.0)
            ce = 98.0 - 0.05 * cyc + 0.2 * (i % 3)
            lines.append("%d,%.4f,%.4f,100.0,%.4f" % (cyc, cap, vol, ce))
    with open(path, "w", encoding="utf-8") as f:
        f.write("\n".join(lines) + "\n")


def make_case_json(path):
    with open(path, "w", encoding="utf-8") as f:
        json.dump({
            "case_id": "selftest-case-001",
            "task": "电池充放电与循环性能作图",
            "output_contract": {
                "required": ["case_id", "status", "primary_outputs",
                             "editable_source_files", "export_files",
                             "provenance", "sources", "uncertainty",
                             "pending_human", "change_log", "evidence_map"]
            },
            "materials": ["battery.csv"],
        }, f, ensure_ascii=False)


def write_file(path, data, encoding="utf-8"):
    mode = "wb" if isinstance(data, bytes) else "w"
    kwargs = {} if isinstance(data, bytes) else {"encoding": encoding}
    with open(path, mode, **kwargs) as f:
        f.write(data)


def main():
    tmp = tempfile.mkdtemp(prefix="skill-selftest-")
    try:
        # 1) 空输入目录：不崩溃，退出码 0，写合法 partial 骨架
        empty_in = os.path.join(tmp, "empty_in")
        empty_out = os.path.join(tmp, "empty_out")
        empty_work = os.path.join(tmp, "empty_work")
        os.makedirs(empty_in)
        rc, data, out, err = run(["scaffold", "--input", empty_in,
                                  "--out", empty_out, "--work", empty_work])
        check("空输入 scaffold 退出码 0", rc == 0, "rc=%d" % rc)
        check("空输入无 traceback", not has_traceback(out, err))
        res_path = os.path.join(empty_out, "result.json")
        check("空输入仍写 result.json", os.path.exists(res_path))
        if os.path.exists(res_path):
            with open(res_path, encoding="utf-8") as f:
                res = json.load(f)
            check("空输入 status 为 partial", res.get("status") == "partial")
            check("空输入记录 uncertainty",
                  any("case.json" in (u.get("item") or "")
                      for u in res.get("uncertainty", [])))

        # 2) 坏 JSON：不崩溃，退出码 0
        bad_in = os.path.join(tmp, "bad_in")
        bad_out = os.path.join(tmp, "bad_out")
        bad_work = os.path.join(tmp, "bad_work")
        os.makedirs(bad_in)
        write_file(os.path.join(bad_in, "case.json"), "{ broken json")
        rc, data, out, err = run(["scaffold", "--input", bad_in,
                                  "--out", bad_out, "--work", bad_work])
        check("坏 JSON scaffold 不崩溃", rc == 0, "rc=%d" % rc)
        check("坏 JSON 无 traceback", not has_traceback(out, err))

        # 3) 缺参数 / 未知参数：受控退出码 2，无 traceback
        rc, data, out, err = run(["render"])
        check("render 缺参数受控退出", rc == 2, "rc=%d" % rc)
        check("render 缺参数无 traceback", not has_traceback(out, err))
        rc, data, out, err = run(["--no-such-flag"])
        check("未知参数不崩溃", rc in (0, 2), "rc=%d" % rc)
        check("未知参数无 traceback", not has_traceback(out, err))

        # 4) 超大文件：跳过并记录，不崩溃
        big_in = os.path.join(tmp, "big_in")
        big_out = os.path.join(tmp, "big_out")
        big_work = os.path.join(tmp, "big_work")
        os.makedirs(big_in)
        write_file(os.path.join(big_in, "case.json"),
                   '{"case_id": "big-case", "output_contract": {}}')
        write_file(os.path.join(big_in, "huge.csv"),
                   b"cycle,capacity,voltage\n" + b"1,10,3\n" * 800000)
        rc, data, out, err = run(["extract", "--input", big_in,
                                  "--out", big_out, "--work", big_work])
        check("超大文件 extract 不崩溃", rc == 0, "rc=%d" % rc)
        check("超大文件无 traceback", not has_traceback(out, err))
        report_path = os.path.join(big_work, "extraction_report.json")
        if os.path.exists(report_path):
            with open(report_path, encoding="utf-8") as f:
                rep = json.load(f)
            check("超大文件被记录为 warning",
                  any("过大" in w or "too large" in w
                      for w in rep.get("warnings", [])))

        # 5) 合成数据全流程
        case_in = os.path.join(tmp, "case_in")
        case_out = os.path.join(tmp, "case_out")
        case_work = os.path.join(tmp, "case_work")
        os.makedirs(case_in)
        make_case_json(os.path.join(case_in, "case.json"))
        write_file(os.path.join(case_in, "task.md"),
                   "# 电池充放电与循环性能作图\n")
        make_battery_csv(os.path.join(case_in, "battery.csv"))

        rc, data, out, err = run(["run", "--input", case_in,
                                  "--out", case_out, "--work", case_work])
        check("run 全流程退出码 0", rc == 0, "rc=%d" % rc)
        check("run 无 traceback", not has_traceback(out, err))

        model_path = os.path.join(case_work, "figure_model.json")
        ev_path = os.path.join(case_work, "evidence_map.json")
        plan_path = os.path.join(case_work, "plan.json")
        svg_path = os.path.join(case_out, "figure.svg")
        result_path = os.path.join(case_out, "result.json")
        check("figure_model.json 存在", os.path.exists(model_path))
        check("evidence_map.json 存在", os.path.exists(ev_path))
        check("plan.json 存在", os.path.exists(plan_path))
        check("figure.svg 存在", os.path.exists(svg_path))

        if os.path.exists(model_path):
            with open(model_path, encoding="utf-8") as f:
                model = json.load(f)
            panels = model.get("figure", {}).get("panels", [])
            check("模型含充放电面板",
                  any(p.get("kind") == "charge_discharge" for p in panels))
            check("模型含循环面板",
                  any(p.get("kind") == "cycling" for p in panels))
            cd = next((p for p in panels
                       if p.get("kind") == "charge_discharge"), None)
            if cd:
                labels = [s.get("label", "") for s in cd.get("series", [])]
                check("充放电面板含 charge 段",
                      any("charge" in l for l in labels))
                check("充放电面板含 discharge 段",
                      any("discharge" in l for l in labels))
            check("模型 series 带 evidence_id",
                  all(s.get("evidence_id")
                      for p in panels for s in p.get("series", [])))
        if os.path.exists(ev_path):
            with open(ev_path, encoding="utf-8") as f:
                ev = json.load(f)
            ok = bool(ev.get("evidence_map")) and all(
                it.get("locator") and it.get("quote")
                for it in ev.get("evidence_map", []))
            check("evidence 条目含 locator+quote", ok)

        if os.path.exists(svg_path):
            try:
                ET.parse(svg_path)
                check("SVG 可被 XML 解析", True)
            except Exception as e:
                check("SVG 可被 XML 解析", False, str(e))

        if os.path.exists(result_path):
            with open(result_path, encoding="utf-8") as f:
                res = json.load(f)
            for k in ("case_id", "status", "primary_outputs", "sources",
                      "uncertainty", "pending_human", "change_log",
                      "evidence_map", "export_files"):
                check("result.json 含字段 %s" % k, k in res)
            check("case_id 正确", res.get("case_id") == "selftest-case-001")
            check("evidence_map 非空", len(res.get("evidence_map", [])) > 0)

        # 6) 重复运行确定性：同 spec 两次 render 字节一致
        rc1, _d, _o, _e = run(["render", "--spec", model_path,
                                "--svg", svg_path])
        with open(svg_path, "rb") as f:
            svg1 = f.read()
        rc2, _d, _o, _e = run(["render", "--spec", model_path,
                                "--svg", svg_path])
        with open(svg_path, "rb") as f:
            svg2 = f.read()
        check("重复 render 结果一致", rc1 == 0 and rc2 == 0 and svg1 == svg2)

        # 7) 坏编码材料文件：不崩溃
        enc_in = os.path.join(tmp, "enc_in")
        enc_out = os.path.join(tmp, "enc_out")
        enc_work = os.path.join(tmp, "enc_work")
        os.makedirs(enc_in)
        write_file(os.path.join(enc_in, "case.json"),
                   '{"case_id": "enc-case", "output_contract": {}}')
        write_file(os.path.join(enc_in, "data.csv"),
                   b"cycle,capacity,voltage\n1,10,\xff\xfe\n2,11,3.2\n")
        rc, data, out, err = run(["extract", "--input", enc_in,
                                  "--out", enc_out, "--work", enc_work])
        check("坏编码 extract 不崩溃", rc == 0, "rc=%d" % rc)
        check("坏编码无 traceback", not has_traceback(out, err))

        # 8) --help 与 probe
        rc, data, out, err = run(["--help"])
        check("--help 退出码 0", rc == 0, "rc=%d" % rc)
        rc, data, out, err = run(["probe"])
        check("probe 退出码 0", rc == 0, "rc=%d" % rc)
    finally:
        shutil.rmtree(tmp, ignore_errors=True)

    print("\n%s" % ("ALL PASS" if not FAILURES else
                    "FAILURES: %s" % ", ".join(FAILURES)))
    return 0 if not FAILURES else 1


if __name__ == "__main__":
    sys.exit(main())
