#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""selftest.py — 交付前自检：在临时目录跑通 scaffold→extract→model→apply→
export→merge→validate 全链路，验证核心不变量后清理临时产物。

退出码 0 为通过；非 0 时打印失败原因。纯标准库，不依赖外部渲染器
（export 为 best-effort，无渲染器时验证记录结构而非 PNG 存在性）。
"""
import json
import os
import shutil
import subprocess
import sys
import tempfile

HERE = os.path.dirname(os.path.abspath(__file__))
MAIN = os.path.join(HERE, "main.py")
PY = sys.executable

DEMO_SVG = """<?xml version="1.0" encoding="utf-8"?>
<svg xmlns="http://www.w3.org/2000/svg" width="800" height="600"
     viewBox="0 0 800 600">
  <rect x="20" y="10" width="360" height="90" fill="#f2f2f2" stroke="#333"/>
  <text id="t1" x="40" y="60" font-size="16" fill="#000">Endoplasmic Reticlum</text>
  <text id="t2" x="40" y="140" font-size="16" fill="#000">细胞核</text>
  <text id="t3" x="40" y="220" font-size="16" fill="#000">Mitochondrion</text>
</svg>
"""

DEMO_CASE = {
    "case_id": "G04-selftest",
    "output_contract": {
        "case_id": None,
        "primary_outputs": [],
        "editable_source_files": [],
        "export_files": [],
        "provenance": [],
        "evidence_map": [],
        "sources": [],
        "uncertainty": [],
        "pending_human": [],
        "errors": [],
        "degradations": [],
        "change_log": [],
    },
}


def run(args):
    return subprocess.run([PY, "-B", MAIN] + args,
                          stdout=subprocess.PIPE, stderr=subprocess.PIPE)


def fail(msg):
    print("SELFTEST FAIL:", msg)
    sys.exit(1)


def main():
    base = tempfile.mkdtemp(prefix="skill_selftest_")
    inp = os.path.join(base, "input")
    out = os.path.join(base, "output")
    work = os.path.join(base, "work")
    os.makedirs(inp)
    try:
        with open(os.path.join(inp, "case.json"), "w", encoding="utf-8") as fh:
            json.dump(DEMO_CASE, fh, ensure_ascii=False)
        with open(os.path.join(inp, "figure.svg"), "w", encoding="utf-8") as fh:
            fh.write(DEMO_SVG)

        # 1) scaffold
        r = run(["scaffold", "--input", inp, "--out", out, "--work", work])
        if r.returncode != 0:
            fail("scaffold exit %d: %s" % (r.returncode, r.stderr.decode("utf-8", "replace")))
        res = json.load(open(os.path.join(out, "result.json"), encoding="utf-8"))
        if res.get("case_id") != "G04-selftest" or res.get("status") != "partial":
            fail("scaffold 未写合法 partial 骨架")

        # 2) extract
        r = run(["extract", "--input", inp, "--out", out, "--work", work])
        if r.returncode != 0:
            fail("extract exit %d" % r.returncode)
        inv_path = os.path.join(work, "text_inventory.json")
        inv = json.load(open(inv_path, encoding="utf-8"))
        if len(inv.get("items", [])) != 3:
            fail("extract 应识别 3 处文字，实际 %d" % len(inv.get("items", [])))

        # 3) model
        plan_path = os.path.join(work, "plan.json")
        r = run(["model", "--inventory", inv_path, "--plan-out", plan_path, "--work", work])
        if r.returncode != 0:
            fail("model exit %d" % r.returncode)
        plan = json.load(open(plan_path, encoding="utf-8"))
        if len(plan.get("edits", [])) != 3:
            fail("model 应生成 3 条 edit")

        # 4) 模拟 Agent 的智能决策：改 plan 后 apply
        by_id = {e["id"]: e for e in plan["edits"]}
        by_id["t1"]["action"] = "replace"
        by_id["t1"]["new_text"] = "Endoplasmic Reticulum"
        by_id["t1"]["status"] = "confirmed"
        by_id["t1"]["evidence_id"] = "ev_t1"
        by_id["t2"]["action"] = "append_bilingual"
        by_id["t2"]["translation"] = "Nucleus"
        by_id["t2"]["bilingual"] = {"stack": "below", "lang": "en", "font_scale": 0.85}
        by_id["t2"]["status"] = "confirmed"
        by_id["t2"]["evidence_id"] = "ev_t2"
        with open(plan_path, "w", encoding="utf-8") as fh:
            json.dump(plan, fh, ensure_ascii=False, indent=2)

        svg_out = os.path.join(out, "figure.svg")
        r = run(["apply", "--plan", plan_path, "--svg", os.path.join(inp, "figure.svg"),
                 "--out", svg_out, "--work", work])
        if r.returncode != 0:
            fail("apply exit %d" % r.returncode)
        applied = json.loads(r.stdout.decode())
        if not applied.get("ok") or applied.get("missing"):
            fail("apply 未全部命中: %s" % r.stdout.decode())
        svg_text = open(svg_out, encoding="utf-8").read()
        if "Endoplasmic Reticlum" in svg_text and "Endoplasmic Reticulum" not in svg_text:
            fail("apply 未修正 t1")
        if "Nucleus" not in svg_text:
            fail("apply 未加入双语 t2")

        # 5) export（best-effort）
        run(["export", "--svg", svg_out, "--out", out, "--work", work])
        rec_path = os.path.join(work, "export_records.json")
        if not os.path.exists(rec_path):
            fail("export 未写记录")
        records = json.load(open(rec_path, encoding="utf-8")).get("records", [])

        # 6) 填主产物字段后 merge
        res = json.load(open(os.path.join(out, "result.json"), encoding="utf-8"))
        res["primary_outputs"] = [{"path": "figure.svg", "kind": "svg"}]
        res["editable_source_files"] = [{"path": "figure.svg", "kind": "svg",
                                         "layers": True, "editable_text": True}]
        res["export_files"] = [r for r in records if r.get("status") == "ok"]
        with open(os.path.join(out, "result.json"), "w", encoding="utf-8") as fh:
            json.dump(res, fh, ensure_ascii=False, indent=2)

        ev_path = os.path.join(work, "evidence_map.json")
        evidence = {"items": [
            {"id": "ev_t1", "claim_kind": "correction",
             "claim": "Endoplasmic Reticlum 拼写修正为 Endoplasmic Reticulum",
             "source_ref": "figure.svg", "locator": {"index": 0},
             "quote": "Endoplasmic Reticlum", "status": "confirmed", "basis": "text"},
            {"id": "ev_t2", "claim_kind": "translation",
             "claim": "细胞核 对应英文 Nucleus", "source_ref": "figure.svg",
             "locator": {"index": 1}, "quote": "细胞核", "status": "confirmed",
             "basis": "text"},
        ]}
        with open(ev_path, "w", encoding="utf-8") as fh:
            json.dump(evidence, fh, ensure_ascii=False, indent=2)

        r = run(["merge", "--result", os.path.join(out, "result.json"),
                 "--plan", plan_path, "--model", os.path.join(work, "figure_model.json"),
                 "--evidence", ev_path, "--work", work])
        if r.returncode != 0:
            fail("merge exit %d" % r.returncode)
        res = json.load(open(os.path.join(out, "result.json"), encoding="utf-8"))
        if not res.get("evidence_map") or not res.get("provenance"):
            fail("merge 未写回证据/溯源")

        # 7) validate
        r = run(["validate", "--result", os.path.join(out, "result.json"),
                 "--output-dir", out])
        parsed = json.loads(r.stdout.decode())
        if parsed.get("errors"):
            fail("validate 报错: %s" % parsed["errors"])

        print("SELFTEST OK: case_id=%s status=%s texts=%d provenance=%d evidence=%d" % (
            res["case_id"], res["status"], len(inv["items"]),
            len(res["provenance"]), len(res["evidence_map"])))
    finally:
        shutil.rmtree(base, ignore_errors=True)
    return 0


if __name__ == "__main__":
    sys.exit(main())
