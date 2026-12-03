#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""selftest.py — 本 Skill 的自检与确定性验证脚本。

从 Skill 根目录运行：`python -B scripts/selftest.py`，退出码 0 为通过。

覆盖三类检查：
  1. 全管线：合成电池数据 → scaffold/extract/build-spec/render/export/merge/validate。
  2. 确定性：同一输入在 SKILL_DETERMINISTIC=1 下跑两遍，产物逐字节一致。
  3. 降级：空输入目录、坏 JSON 输入均不崩溃并写出合法 result.json。

只用 Python 标准库；不预写正式测试产物，夹具在系统临时目录生成后删除。
"""
import json
import os
import shutil
import subprocess
import sys
import tempfile

HERE = os.path.dirname(os.path.abspath(__file__))
MAIN = os.path.join(HERE, "main.py")

FIXTURE_CSV = """cycle,discharge_capacity(mAh/g),charge_capacity(mAh/g),coulombic_efficiency(%)
1,198.2,201.5,98.4
2,196.8,200.1,98.3
5,194.3,197.9,98.2
10,191.7,195.4,98.1
20,188.9,192.8,98.0
50,184.1,188.3,97.8
100,179.6,184.0,97.6
200,175.2,179.8,97.4
300,171.0,175.9,97.2
400,167.3,172.4,97.0
"""

VOLTAGE_CSV = """cycle,voltage(V),specific_capacity(mAh/g)
1,3.5,0.0
1,3.8,42.1
1,4.1,128.6
1,4.2,198.2
1,3.0,0.0
1,2.8,52.4
1,2.6,108.9
1,2.5,196.8
10,3.5,0.0
10,3.8,41.3
10,4.1,127.1
10,4.2,191.7
10,3.0,0.0
10,2.8,51.8
10,2.6,107.4
10,2.5,191.7
"""

CASE_JSON = {
    "case_id": "self-test-battery",
    "id": "self-test-battery",
    "output_contract": {
        "case_id": "string",
        "editable_source_files": "list",
        "export_files": "list",
        "provenance": "list",
        "status": "string",
        "sources": "list",
        "uncertainty": "list",
        "change_log": "list",
    },
}

TASK_MD = "# 电池充放电与循环性能作图\n\n固定自检夹具。\n"


def run_pipeline(input_dir, out_dir, work_dir):
    """运行完整管线，返回每个子命令的 (ok, 输出)。"""
    env = dict(os.environ)
    env["SKILL_DETERMINISTIC"] = "1"
    steps = []
    commands = [
        ["scaffold", "--input", input_dir, "--out", out_dir, "--work", work_dir],
        ["extract", "--input", input_dir, "--out", out_dir, "--work", work_dir],
        ["build-spec", "--input", input_dir, "--out", out_dir, "--work", work_dir],
        ["render", "--spec", os.path.join(work_dir, "figure_spec.json"),
         "--svg", os.path.join(out_dir, "figure.svg")],
        ["export", "--svg", os.path.join(out_dir, "figure.svg"),
         "--out", out_dir, "--work", work_dir],
        ["merge", "--result", os.path.join(out_dir, "result.json"),
         "--evidence", os.path.join(work_dir, "evidence_map.json"),
         "--spec", os.path.join(work_dir, "figure_spec.json"),
         "--work", work_dir],
        ["validate", "--result", os.path.join(out_dir, "result.json"),
         "--output-dir", out_dir, "--case", os.path.join(input_dir, "case.json")],
    ]
    for cmd in commands:
        try:
            proc = subprocess.run([sys.executable, "-B", MAIN] + cmd,
                                  cwd=HERE, env=env, capture_output=True,
                                  text=True, timeout=120)
            steps.append((cmd[0], proc.returncode, proc.stdout, proc.stderr))
        except Exception as exc:  # noqa: BLE001
            steps.append((cmd[0], 1, "", str(exc)))
    return steps


def make_fixture(root):
    in_dir = os.path.join(root, "input")
    os.makedirs(in_dir)
    with open(os.path.join(in_dir, "case.json"), "w", encoding="utf-8") as f:
        json.dump(CASE_JSON, f, ensure_ascii=False)
    with open(os.path.join(in_dir, "task.md"), "w", encoding="utf-8") as f:
        f.write(TASK_MD)
    with open(os.path.join(in_dir, "cycling.csv"), "w", encoding="utf-8") as f:
        f.write(FIXTURE_CSV)
    with open(os.path.join(in_dir, "voltage_profiles.csv"), "w",
              encoding="utf-8") as f:
        f.write(VOLTAGE_CSV)
    return in_dir


def check_full_pipeline():
    tmp = tempfile.mkdtemp(prefix="skill_selftest_")
    try:
        in_dir = make_fixture(tmp)
        out1 = os.path.join(tmp, "out1")
        work1 = os.path.join(tmp, "work1")
        os.makedirs(out1)
        os.makedirs(work1)
        steps = run_pipeline(in_dir, out1, work1)
        fails = []
        for name, code, stdout, stderr in steps:
            if code != 0:
                fails.append("%s exited %d: %s %s" % (name, code, stdout, stderr))
        if fails:
            return False, "; ".join(fails)

        rpath = os.path.join(out1, "result.json")
        with open(rpath, encoding="utf-8") as f:
            res = json.load(f)
        required = ["case_id", "status", "primary_outputs", "editable_source_files",
                    "export_files", "provenance", "evidence_map", "sources",
                    "uncertainty", "change_log"]
        for key in required:
            if key not in res:
                return False, "result.json 缺字段 %s" % key
        svg = os.path.join(out1, "figure.svg")
        if not os.path.exists(svg):
            return False, "figure.svg 未生成"
        import xml.etree.ElementTree as ET
        try:
            ET.parse(svg)
        except ET.ParseError as exc:
            return False, "figure.svg 不可解析: %s" % exc
        if res.get("status") not in ("complete", "partial"):
            return False, "status 非法: %s" % res.get("status")
        if res.get("status") == "complete":
            if not any(e.get("format") == "png" and e.get("width_px")
                       for e in res.get("export_files", [])):
                return False, "status=complete 但无成功 PNG 导出记录"
        return True, ""
    finally:
        shutil.rmtree(tmp, ignore_errors=True)


def check_determinism():
    tmp = tempfile.mkdtemp(prefix="skill_det_")
    try:
        in_dir = make_fixture(tmp)
        outs = []
        for i in (1, 2):
            out = os.path.join(tmp, "out%d" % i)
            work = os.path.join(tmp, "work%d" % i)
            os.makedirs(out)
            os.makedirs(work)
            steps = run_pipeline(in_dir, out, work)
            for name, code, stdout, stderr in steps:
                if code != 0:
                    return False, "run%d %s failed: %s %s" % (i, name, stdout, stderr)
            outs.append(out)

        def read_bytes(path):
            with open(path, "rb") as f:
                return f.read()

        for name in ("result.json", "figure.svg"):
            a = read_bytes(os.path.join(outs[0], name))
            b = read_bytes(os.path.join(outs[1], name))
            if a != b:
                return False, "%s 两次运行内容不一致（%d vs %d 字节）" % (
                    name, len(a), len(b))
        # 对比 figure_spec.json 与证据
        for name in ("figure_spec.json",):
            w1 = os.path.join(tmp, "work1", name)
            w2 = os.path.join(tmp, "work2", name)
            if not (os.path.exists(w1) and os.path.exists(w2)):
                return False, "work 文件缺失: %s" % name
            if read_bytes(w1) != read_bytes(w2):
                return False, "%s 两次运行内容不一致" % name
        return True, ""
    finally:
        shutil.rmtree(tmp, ignore_errors=True)


def check_degradation():
    tmp = tempfile.mkdtemp(prefix="skill_deg_")
    try:
        # 1) 空输入目录
        empty = os.path.join(tmp, "empty")
        os.makedirs(empty)
        out = os.path.join(tmp, "out_empty")
        work = os.path.join(tmp, "work_empty")
        os.makedirs(out)
        os.makedirs(work)
        proc = subprocess.run([sys.executable, "-B", MAIN, "scaffold",
                               "--input", empty, "--out", out, "--work", work],
                              cwd=HERE, capture_output=True, text=True, timeout=60)
        if proc.returncode != 0:
            return False, "空输入 scaffold 退出码非 0"
        with open(os.path.join(out, "result.json"), encoding="utf-8") as f:
            res = json.load(f)
        if res.get("case_id") != "unknown":
            return False, "空输入应 case_id=unknown"

        # 2) 坏 JSON 输入
        bad = os.path.join(tmp, "bad")
        os.makedirs(bad)
        with open(os.path.join(bad, "case.json"), "w", encoding="utf-8") as f:
            f.write("{ this is not json ]")
        out2 = os.path.join(tmp, "out_bad")
        work2 = os.path.join(tmp, "work_bad")
        os.makedirs(out2)
        os.makedirs(work2)
        proc = subprocess.run([sys.executable, "-B", MAIN, "scaffold",
                               "--input", bad, "--out", out2, "--work", work2],
                              cwd=HERE, capture_output=True, text=True, timeout=60)
        if proc.returncode != 0:
            return False, "坏 JSON scaffold 退出码非 0"
        with open(os.path.join(out2, "result.json"), encoding="utf-8") as f:
            json.load(f)
        return True, ""
    finally:
        shutil.rmtree(tmp, ignore_errors=True)


def main():
    checks = [
        ("full_pipeline", check_full_pipeline),
        ("determinism", check_determinism),
        ("degradation", check_degradation),
    ]
    all_ok = True
    for name, fn in checks:
        ok, msg = fn()
        print("[%s] %s%s" % ("PASS" if ok else "FAIL", name,
                             (" — " + msg) if msg else ""))
        all_ok = all_ok and ok
    print("SELFTEST %s" % ("PASS" if all_ok else "FAIL"))
    return 0 if all_ok else 1


if __name__ == "__main__":
    sys.exit(main())
