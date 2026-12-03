#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""selftest.py — 交付前自检：在临时目录跑完整管线并断言关键不变量。

覆盖：空输入降级、局部修改、版本链与 evidence 完整性、SVG 可解析性、回滚。
只依赖 Python 标准库；退出码 0 表示通过。
"""
import json
import os
import subprocess
import sys
import tempfile
import xml.etree.ElementTree as ET

HERE = os.path.dirname(os.path.abspath(__file__))
MAIN = os.path.join(HERE, "main.py")

DEMO_SVG = """<?xml version="1.0" encoding="UTF-8"?>
<svg xmlns="http://www.w3.org/2000/svg" width="800" height="400" viewBox="0 0 800 400">
  <title>demo mechanism</title>
  <g id="layer-nodes">
    <rect id="n1-rect" x="50" y="150" width="120" height="60" fill="#ffffff" stroke="#000000"/>
    <text id="n1-label" x="110" y="185">GeneX</text>
    <text id="dose-label" x="110" y="205">50 nM</text>
  </g>
</svg>
"""

CASE_JSON = {
    "case_id": "selftest-case-001",
    "task": "将节点标签 GeneX 改为 GeneY，并将剂量 50 nM 改为 75 nM",
    "output_contract": {
        "case_id": "string",
        "editable_source_files": "array",
        "export_files": "array",
        "status": "string",
    },
}

TASK_MD = "# 科研绘图·局部修改与连续版本保护（自检）\n只改应改处，保留版本链。\n"

EDIT_SPEC = {
    "source": "input.svg",
    "source_ref": "input.svg",
    "output_name": "figure.svg",
    "edits": [
        {"op": "set_text", "element_id": "n1-label", "new": "GeneY",
         "evidence_id": "ev_001"},
        {"op": "replace_text", "element_id": "dose-label", "old": "50",
         "new": "75", "evidence_id": "ev_002"},
    ],
}

EVIDENCE = {
    "evidence_map": [
        {"id": "ev_001", "claim_kind": "edit", "claim": "节点标签改为 GeneY",
         "source_ref": "input.svg", "locator": {"anchor": "n1-label"},
         "quote": "GeneX", "status": "confirmed", "basis": "text",
         "edit": {"op": "set_text", "element_id": "n1-label",
                  "before": "GeneX", "after": "GeneY"},
         "maps_to": ["n1-label"], "notes": ""},
        {"id": "ev_002", "claim_kind": "value", "claim": "剂量 50 nM 改为 75 nM",
         "source_ref": "input.svg", "locator": {"anchor": "dose-label"},
         "quote": "50 nM", "status": "confirmed", "basis": "text",
         "edit": {"op": "replace_text", "element_id": "dose-label",
                  "before": "50", "after": "75"},
         "maps_to": ["dose-label"], "notes": ""},
    ],
}


def run(cmd, **kw):
    r = subprocess.run([sys.executable, "-B", MAIN] + cmd,
                       capture_output=True, text=True, **kw)
    return r.returncode, (r.stdout or "").strip(), (r.stderr or "").strip()


def fail(msg):
    print("SELFTEST FAIL:", msg)
    sys.exit(1)


def main():
    tmp = tempfile.mkdtemp(prefix="sci-figure-patch-selftest-")
    inp = os.path.join(tmp, "input")
    out = os.path.join(tmp, "output")
    work = os.path.join(tmp, "work")
    os.makedirs(inp)

    # 1) 空输入：scaffold 退出 0 且写合法 partial
    code, so, se = run(["scaffold", "--input", inp, "--out", out, "--work", work])
    if code != 0:
        fail("空输入 scaffold 退出码 %d: %s %s" % (code, so, se))
    r0 = json.loads(open(os.path.join(out, "result.json"), encoding="utf-8").read())
    if r0.get("status") != "partial" or not r0.get("change_log"):
        fail("空输入骨架不合法: %s" % json.dumps(r0, ensure_ascii=False)[:200])

    # 2) 放入真实输入，走 discover -> edit -> export -> merge -> validate
    with open(os.path.join(inp, "case.json"), "w", encoding="utf-8") as f:
        json.dump(CASE_JSON, f, ensure_ascii=False)
    with open(os.path.join(inp, "task.md"), "w", encoding="utf-8") as f:
        f.write(TASK_MD)
    with open(os.path.join(inp, "input.svg"), "w", encoding="utf-8") as f:
        f.write(DEMO_SVG)

    code, so, se = run(["discover", "--input", inp, "--out", out, "--work", work])
    if code != 0:
        fail("discover 退出码 %d: %s %s" % (code, so, se))
    disc = json.loads(open(os.path.join(work, "discovery.json"), encoding="utf-8").read())
    svg_item = [m for m in disc["materials"] if m["rel"] == "input.svg"]
    if not svg_item or not svg_item[0].get("svg", {}).get("ok"):
        fail("discover 未清点出 SVG 图元: %s"
             % json.dumps(disc, ensure_ascii=False)[:300])

    spec_path = os.path.join(work, "edit_spec.json")
    evi_path = os.path.join(work, "evidence_map.json")
    with open(spec_path, "w", encoding="utf-8") as f:
        json.dump(EDIT_SPEC, f, ensure_ascii=False)
    with open(evi_path, "w", encoding="utf-8") as f:
        json.dump(EVIDENCE, f, ensure_ascii=False)

    code, so, se = run(["edit", "--spec", spec_path, "--input", inp,
                        "--out", out, "--work", work])
    if code != 0:
        fail("edit 退出码 %d: %s %s" % (code, so, se))
    svg_path = os.path.join(out, "figure.svg")
    if not os.path.exists(svg_path):
        fail("edit 未产出 figure.svg")
    root = ET.parse(svg_path).getroot()
    texts = ["".join(t.itertext()).strip() for t in root.iter()
             if t.tag.rsplit("}", 1)[-1] in ("text", "tspan")]
    if "GeneY" not in texts or "75 nM" not in texts:
        fail("局部修改未生效，文本为: %s" % texts)
    if "GeneX" in texts or "50 nM" in texts:
        fail("旧文本残留: %s" % texts)
    v0 = os.path.join(out, "versions", "v0_original", "figure.svg")
    if not os.path.exists(v0) or "GeneX" not in open(v0, encoding="utf-8").read():
        fail("v0 原图未保留")

    # 版本链 append-only：连续第二次修改应得到 v2 且 v1 不被覆盖
    spec2 = dict(EDIT_SPEC, edits=[
        {"op": "set_text", "element_id": "n1-label", "new": "GeneZ",
         "evidence_id": "ev_003"}])
    spec2_path = os.path.join(work, "edit_spec2.json")
    with open(spec2_path, "w", encoding="utf-8") as f:
        json.dump(spec2, f, ensure_ascii=False)
    code, so, se = run(["edit", "--spec", spec2_path, "--input", inp,
                        "--out", out, "--work", work])
    if code != 0:
        fail("链式 edit 退出码 %d: %s %s" % (code, so, se))
    manifest = json.loads(open(os.path.join(out, "versions", "manifest.json"),
                               encoding="utf-8").read())
    if manifest.get("current") != "v2" or len(manifest.get("items", [])) != 3:
        fail("版本链应为 v0/v1/v2，实际: %s" % json.dumps(manifest, ensure_ascii=False))

    # 回滚到 v1 后主产物应恢复 GeneY
    code, so, se = run(["rollback", "--version", "v1", "--name", "figure.svg",
                        "--out", out, "--work", work])
    if code != 0:
        fail("rollback 退出码 %d: %s %s" % (code, so, se))
    if "GeneY" not in open(svg_path, encoding="utf-8").read():
        fail("rollback 到 v1 后未恢复 GeneY")
    # 恢复 v2 再继续
    run(["rollback", "--version", "v2", "--name", "figure.svg",
         "--out", out, "--work", work])

    run(["export", "--svg", svg_path, "--out", out, "--work", work])

    code, so, se = run(["merge", "--result", os.path.join(out, "result.json"),
                        "--evidence", evi_path, "--spec", spec_path, "--work", work])
    if code != 0:
        fail("merge 退出码 %d: %s %s" % (code, so, se))

    code, so, se = run(["validate", "--result", os.path.join(out, "result.json"),
                        "--output-dir", out])
    if code != 0:
        fail("validate 未通过: %s %s" % (so, se))
    r = json.loads(open(os.path.join(out, "result.json"), encoding="utf-8").read())
    for k in ("case_id", "status", "editable_source_files", "export_files",
              "versions", "provenance", "evidence_map", "sources", "uncertainty",
              "pending_human", "change_log"):
        if k not in r:
            fail("result.json 缺字段 %s" % k)
    if r["case_id"] != "selftest-case-001":
        fail("case_id 未回填: %r" % r["case_id"])
    if len(r["versions"]) != 3:
        fail("result.json 版本链应为 3，实际 %d" % len(r["versions"]))
    if len(r["evidence_map"]) != 2 or any(not e.get("quote") or not e.get("locator")
                                          for e in r["evidence_map"]):
        fail("evidence_map 不满足 locator+quote 硬要求")

    print("SELFTEST OK: 空输入降级、局部修改、v0/v1/v2 版本链、回滚、"
          "evidence(locator+quote)、SVG 解析、合并校验全部通过")
    return 0


if __name__ == "__main__":
    sys.exit(main())
