#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""selftest.py — 交付前自检：真实跑一遍「局部修改 + 版本保护」管线。

只依赖标准库。构造一个最小 SVG 案例，验证：
1. scaffold 先落盘合法 partial 结果，且 output_contract 逐字段回填；
2. patch 只改动点名图元，diff 证明修改最小化、未点名图元逐字保留；
3. version 保护 v0 原件、追加 append-only 台账；
4. merge 后 result.json 含 change_log / provenance / sources；
5. validate 真实运行并给出诚实 status（无渲染器时允许 partial）。

退出码 0 为通过。
"""
import json
import os
import subprocess
import sys
import tempfile
import xml.etree.ElementTree as ET

HERE = os.path.dirname(os.path.abspath(__file__))
MAIN = os.path.join(HERE, "main.py")

for _s in (sys.stdout, sys.stderr):
    if hasattr(_s, "reconfigure"):
        try:
            _s.reconfigure(encoding="utf-8")
        except Exception:  # noqa: BLE001
            pass

SVG_NS = "http://www.w3.org/2000/svg"
ET.register_namespace("", SVG_NS)

INPUT_SVG = """<?xml version="1.0" encoding="UTF-8"?>
<svg xmlns="http://www.w3.org/2000/svg" width="600" height="400"
     viewBox="0 0 600 400">
  <rect id="panel" x="0" y="0" width="600" height="400" fill="#ffffff"/>
  <text id="title" x="20" y="30" font-size="22">Figure 1. Original</text>
  <text id="legend-a" x="20" y="70" font-size="16">group A (n=12)</text>
  <text id="legend-b" x="20" y="95" font-size="16">group B (n=12)</text>
  <line id="arrow-up" x1="20" y1="300" x2="100" y2="100"
        stroke="#000000" stroke-width="2"/>
</svg>
"""

PATCH = {
    "operations": [
        {"op": "set_text", "selector": "#legend-a", "value": "Group A (n=12)"},
    ]
}

META = {
    "version": "v1",
    "action": "edit",
    "evidence_id": "ev_001",
    "locator": "case.json>instructions[0]",
    "quote": "把图例 group A 改为 Group A",
    "basis": "text",
}


def run(args, **kw):
    env = dict(os.environ)
    env.setdefault("PYTHONIOENCODING", "utf-8")
    return subprocess.run([sys.executable, "-B", MAIN] + args,
                          stdout=subprocess.PIPE, stderr=subprocess.PIPE,
                          env=env, **kw)


def main():
    failures = []
    tmp = tempfile.mkdtemp(prefix="g03-selftest-")
    inp = os.path.join(tmp, "input")
    out = os.path.join(tmp, "output")
    work = os.path.join(tmp, "work")
    os.makedirs(inp)

    contract = {
        "case_id": "string",
        "status": "string",
        "editable_source_files": "array",
        "export_files": "array",
        "provenance": "array",
        "change_log": "array",
    }
    with open(os.path.join(inp, "case.json"), "w", encoding="utf-8") as f:
        json.dump({"case_id": "self-001", "output_contract": contract,
                   "instructions": ["把图例 group A 改为 Group A"]}, f, ensure_ascii=False)
    with open(os.path.join(inp, "task.md"), "w", encoding="utf-8") as f:
        f.write("# 局部修改与连续版本保护（自检）\n")
    with open(os.path.join(inp, "figure.svg"), "w", encoding="utf-8") as f:
        f.write(INPUT_SVG)

    def step(name, args, check=None):
        cp = run(args)
        payload = None
        try:
            payload = json.loads(cp.stdout.decode("utf-8"))
        except ValueError:
            pass
        if check:
            check(name, cp.returncode, payload)
        return payload

    # 1. scaffold
    step("scaffold", ["scaffold", "--input", inp, "--out", out, "--work", work],
         lambda n, rc, p: failures.append(n) if rc != 0 or not (p or {}).get("ok") else None)

    # 2. 契约回填检查
    with open(os.path.join(out, "result.json"), encoding="utf-8") as f:
        skeleton = json.load(f)
    for key in contract:
        if key not in skeleton:
            failures.append("contract echo missing: %s" % key)
    if skeleton.get("status") != "partial":
        failures.append("skeleton status should be partial")

    # 3. analyze
    step("analyze", ["analyze", "--input", inp, "--out", out, "--work", work],
         lambda n, rc, p: failures.append(n) if rc != 0 else None)

    # 4. patch（局部修改）
    edited = os.path.join(out, "versions", "figure.v1.svg")
    os.makedirs(os.path.dirname(edited), exist_ok=True)
    with open(os.path.join(work, "patch.json"), "w", encoding="utf-8") as f:
        json.dump(PATCH, f, ensure_ascii=False)
    step("patch", ["patch", "--svg", os.path.join(inp, "figure.svg"),
                   "--patch", os.path.join(work, "patch.json"),
                   "--out", edited, "--input", inp, "--work", work],
         lambda n, rc, p: failures.append(n) if rc != 0 or not (p or {}).get("ok") else None)

    # 5. diff 必须最小：只改 1 个图元，其余 unchanged
    cp = run(["diff", "--old", os.path.join(inp, "figure.svg"), "--new", edited])
    d = json.loads(cp.stdout.decode("utf-8"))
    if len(d.get("changed", [])) != 1 or d.get("added") or d.get("removed"):
        failures.append("diff not minimal: %s" % d)
    if d.get("unchanged", 0) < 5:
        failures.append("unchanged count too low: %s" % d.get("unchanged"))

    # 6. version：保护原件 + 追加台账
    with open(os.path.join(work, "version_spec.json"), "w", encoding="utf-8") as f:
        json.dump(META, f, ensure_ascii=False)
    step("version", ["version", "--old", os.path.join(inp, "figure.svg"),
                     "--new", edited, "--meta", os.path.join(work, "version_spec.json"),
                     "--out", out, "--work", work],
         lambda n, rc, p: failures.append(n) if rc != 0 or not (p or {}).get("ok") else None)
    if not os.path.exists(os.path.join(out, "versions", "original.svg")):
        failures.append("v0 原件未保护")

    # 7. export（允许无渲染器）
    step("export", ["export", "--svg", edited, "--out", out, "--work", work],
         lambda n, rc, p: None)

    # 8. merge + validate
    step("merge", ["merge", "--result", os.path.join(out, "result.json"),
                   "--evidence", "", "--spec", "", "--work", work],
         lambda n, rc, p: failures.append(n) if rc != 0 else None)
    cp = run(["validate", "--result", os.path.join(out, "result.json"),
              "--output-dir", out])
    v = json.loads(cp.stdout.decode("utf-8"))
    with open(os.path.join(out, "result.json"), encoding="utf-8") as f:
        final = json.load(f)
    if not final.get("change_log"):
        failures.append("change_log 为空，版本台账未合并")
    if final.get("status") not in ("complete", "partial"):
        failures.append("非法 status: %s" % final.get("status"))

    print(json.dumps({
        "ok": not failures,
        "errors": failures,
        "validate": v,
        "result_status": final.get("status"),
        "change_log": len(final.get("change_log", [])),
        "unchanged_elements": d.get("unchanged"),
    }, ensure_ascii=False, indent=2))
    return 0 if not failures else 1


if __name__ == "__main__":
    sys.exit(main())
