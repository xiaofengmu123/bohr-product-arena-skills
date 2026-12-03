#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""selftest.py — 关系图 Skill 的自检脚本。

用纯标准库在临时目录跑通 scaffold → extract → check → render → verify →
export → merge → validate 全链路，并覆盖空输入/坏 JSON 降级。任何断言失败
退出码非 0；全部通过退出码 0。
"""
import json
import os
import subprocess
import sys
import tempfile

HERE = os.path.dirname(os.path.abspath(__file__))
MAIN = os.path.join(HERE, "main.py")


def run(args, cwd=None):
    return subprocess.run([sys.executable, "-B", MAIN] + args,
                          stdout=subprocess.PIPE, stderr=subprocess.PIPE,
                          text=True, encoding="utf-8", errors="replace",
                          cwd=cwd or HERE)


def check(cond, msg):
    if not cond:
        sys.stderr.write("FAIL: %s\n" % msg)
        sys.exit(1)
    print("  ok - %s" % msg)


def load(p):
    with open(p, "r", encoding="utf-8") as f:
        return json.load(f)


MATERIAL = (
    "Background. The Wnt ligand binds Frizzled receptors.\n"
    "APC activates Axin, and Axin inhibits beta-catenin.\n"
    "The degradation complex consists of APC, Axin and GSK3B.\n"
    "beta-catenin then translocates to the nucleus.\n"
)

MODEL = {
    "case_id": "selftest-case",
    "title": "Wnt pathway (selftest)",
    "figure_label": "Figure 1",
    "canvas_width": 1000,
    "entities": [
        {"id": "e1", "label": "Wnt", "type": "ligand", "evidence_id": "ev_e1"},
        {"id": "e2", "label": "Frizzled", "type": "receptor", "evidence_id": "ev_e2"},
        {"id": "e3", "label": "APC", "type": "protein", "evidence_id": "ev_e3"},
        {"id": "e4", "label": "Axin", "type": "protein", "evidence_id": "ev_e4"},
        {"id": "e5", "label": "beta-catenin", "type": "protein", "evidence_id": "ev_e5"},
        {"id": "e6", "label": "GSK3B", "type": "kinase", "evidence_id": "ev_e6"},
        {"id": "e7", "label": "nucleus", "type": "compartment", "evidence_id": "ev_e7"},
    ],
    "relations": [
        {"id": "r1", "from": "e1", "to": "e2", "type": "binds",
         "direction": "A_to_B", "evidence_id": "ev_r1"},
        {"id": "r2", "from": "e3", "to": "e4", "type": "activates",
         "direction": "A_to_B", "evidence_id": "ev_r2"},
        {"id": "r3", "from": "e4", "to": "e5", "type": "inhibits",
         "direction": "A_to_B", "evidence_id": "ev_r3"},
        {"id": "r4", "from": "e5", "to": "e7", "type": "transports",
         "direction": "A_to_B", "evidence_id": "ev_r4"},
    ],
    "groups": [
        {"id": "g1", "label": "degradation complex",
         "members": ["e3", "e4", "e6"], "evidence_id": "ev_g1"},
    ],
    "legend_extra": [{"key": "dashed", "meaning": "indirect or unknown"}],
    "evidence_map": [
        {"id": "ev_e1", "claim_kind": "entity", "claim": "Wnt 是配体",
         "source_ref": "material.txt",
         "locator": {"file": "material.txt", "line": 1, "anchor": "Background"},
         "quote": "The Wnt ligand binds Frizzled receptors.",
         "status": "confirmed", "basis": "text", "maps_to": ["e1"]},
        {"id": "ev_e2", "claim_kind": "entity", "claim": "Frizzled 是受体",
         "source_ref": "material.txt",
         "locator": {"file": "material.txt", "line": 1},
         "quote": "The Wnt ligand binds Frizzled receptors.",
         "status": "confirmed", "basis": "text", "maps_to": ["e2"]},
        {"id": "ev_e3", "claim_kind": "entity", "claim": "APC 是蛋白",
         "source_ref": "material.txt",
         "locator": {"file": "material.txt", "line": 2},
         "quote": "APC activates Axin",
         "status": "confirmed", "basis": "text", "maps_to": ["e3"]},
        {"id": "ev_e4", "claim_kind": "entity", "claim": "Axin 是蛋白",
         "source_ref": "material.txt",
         "locator": {"file": "material.txt", "line": 2},
         "quote": "APC activates Axin",
         "status": "confirmed", "basis": "text", "maps_to": ["e4"]},
        {"id": "ev_e5", "claim_kind": "entity", "claim": "beta-catenin 是蛋白",
         "source_ref": "material.txt",
         "locator": {"file": "material.txt", "line": 2},
         "quote": "Axin inhibits beta-catenin.",
         "status": "confirmed", "basis": "text", "maps_to": ["e5"]},
        {"id": "ev_e6", "claim_kind": "entity", "claim": "GSK3B 是激酶",
         "source_ref": "material.txt",
         "locator": {"file": "material.txt", "line": 3},
         "quote": "The degradation complex consists of APC, Axin and GSK3B.",
         "status": "confirmed", "basis": "text", "maps_to": ["e6"]},
        {"id": "ev_e7", "claim_kind": "entity", "claim": "nucleus 是区室",
         "source_ref": "material.txt",
         "locator": {"file": "material.txt", "line": 4},
         "quote": "translocates to the nucleus",
         "status": "confirmed", "basis": "text", "maps_to": ["e7"]},
        {"id": "ev_r1", "claim_kind": "relation_type", "claim": "Wnt 结合 Frizzled",
         "subject": "e1", "predicate": "binds", "object": "e2",
         "source_ref": "material.txt",
         "locator": {"file": "material.txt", "line": 1},
         "quote": "The Wnt ligand binds Frizzled receptors.",
         "status": "confirmed", "basis": "text", "maps_to": ["r1"]},
        {"id": "ev_r2", "claim_kind": "relation_direction",
         "claim": "APC 激活 Axin（A→B）", "subject": "e3", "predicate": "activates",
         "object": "e4", "source_ref": "material.txt",
         "locator": {"file": "material.txt", "line": 2},
         "quote": "APC activates Axin",
         "status": "confirmed", "basis": "text", "maps_to": ["r2"]},
        {"id": "ev_r3", "claim_kind": "relation_direction",
         "claim": "Axin 抑制 beta-catenin（A→B）", "subject": "e4",
         "predicate": "inhibits", "object": "e5", "source_ref": "material.txt",
         "locator": {"file": "material.txt", "line": 2},
         "quote": "Axin inhibits beta-catenin.",
         "status": "confirmed", "basis": "text", "maps_to": ["r3"]},
        {"id": "ev_r4", "claim_kind": "relation_direction",
         "claim": "beta-catenin 转位到核（A→B）", "subject": "e5",
         "predicate": "transports", "object": "e7", "source_ref": "material.txt",
         "locator": {"file": "material.txt", "line": 4},
         "quote": "translocates to the nucleus",
         "status": "confirmed", "basis": "text", "maps_to": ["r4"]},
        {"id": "ev_g1", "claim_kind": "hierarchy",
         "claim": "降解复合体包含 APC/Axin/GSK3B", "source_ref": "material.txt",
         "locator": {"file": "material.txt", "line": 3},
         "quote": "The degradation complex consists of APC, Axin and GSK3B.",
         "status": "confirmed", "basis": "text", "maps_to": ["g1"]},
        {"id": "ev_neg1", "claim_kind": "negative",
         "claim": "材料未给出任何浓度数值", "source_ref": "material.txt",
         "locator": {"file": "material.txt", "anchor": "全文"},
         "quote": "",
         "status": "not_reported", "basis": "text", "maps_to": [],
         "notes": "显式负向核验，防止编造浓度/时间点"},
    ],
    "sources": [{"ref": "material.txt", "path": "material.txt",
                 "used_for": "实体与关系抽取"}],
}


def main():
    print("== selftest: relationship-schematic skill ==")
    tmp = tempfile.mkdtemp(prefix="relskill_")
    input_dir = os.path.join(tmp, "input")
    out_dir = os.path.join(tmp, "output")
    work_dir = os.path.join(tmp, "work")
    os.makedirs(input_dir)
    os.makedirs(out_dir)

    case = {"case_id": "selftest-case",
            "output_contract": {"editable_source_files": "可编辑源文件",
                                "export_files": "导出件",
                                "evidence_map": "证据映射"},
            "materials": ["material.txt"]}
    with open(os.path.join(input_dir, "case.json"), "w", encoding="utf-8") as f:
        json.dump(case, f, ensure_ascii=False)
    with open(os.path.join(input_dir, "task.md"), "w", encoding="utf-8") as f:
        f.write("# 自检测试任务\n")
    with open(os.path.join(input_dir, "material.txt"), "w", encoding="utf-8") as f:
        f.write(MATERIAL)

    # 1. scaffold
    r = run(["scaffold", "--input", input_dir, "--out", out_dir, "--work", work_dir])
    check(r.returncode == 0, "scaffold 退出码 0")
    res = load(os.path.join(out_dir, "result.json"))
    check(res["case_id"] == "selftest-case", "骨架 case_id 正确")
    check(res["status"] == "partial", "骨架 status=partial")
    check("editable_source_files" in res, "契约字段回填到骨架")

    # 2. extract
    r = run(["extract", "--input", input_dir, "--work", work_dir, "--out", out_dir])
    check(r.returncode == 0, "extract 退出码 0")
    index = load(os.path.join(work_dir, "sources_index.json"))
    check(any(s["rel"] == "material.txt" for s in index["sources"]),
          "来源索引包含 material.txt")

    # 3. check
    model_path = os.path.join(work_dir, "model.json")
    with open(model_path, "w", encoding="utf-8") as f:
        json.dump(MODEL, f, ensure_ascii=False)
    r = run(["check", "--model", model_path, "--index",
             os.path.join(work_dir, "sources_index.json")])
    check(r.returncode == 0, "check 退出码 0（证据溯源通过）")
    check("relation_no_evidence" not in r.stdout, "所有关系都有证据")

    # 4. render
    svg_path = os.path.join(out_dir, "figure.svg")
    r = run(["render", "--model", model_path, "--svg", svg_path,
             "--report", os.path.join(work_dir, "layout.json")])
    check(r.returncode == 0, "render 退出码 0")
    check(os.path.isfile(svg_path), "SVG 已生成")
    svg_txt = open(svg_path, "r", encoding="utf-8").read()
    check("data-evidence-id" in svg_txt, "SVG 图元带 data-evidence-id 互指")
    check("layer-edges" in svg_txt and "layer-nodes" in svg_txt,
          "SVG 分层可编辑")

    # 5. verify
    verify_path = os.path.join(work_dir, "verify.json")
    r = run(["verify", "--model", model_path, "--svg", svg_path,
             "--report", verify_path])
    check(r.returncode == 0, "verify 退出码 0（箭头方向几何核对通过）")
    v = load(verify_path)
    check(v["fail"] == 0, "verify fail=0")

    # 6. export
    r = run(["export", "--svg", svg_path, "--out", out_dir, "--work", work_dir])
    check(r.returncode == 0, "export 退出码 0")
    check(os.path.isfile(os.path.join(out_dir, "figure.png")), "PNG 已生成")
    rec = load(os.path.join(work_dir, "export_records.json"))
    check(any(x["format"] == "png" and x.get("status") != "failed"
              for x in rec["records"]), "PNG 导出记录为成功")

    # 7. merge
    r = run(["merge", "--result", os.path.join(out_dir, "result.json"),
             "--model", model_path, "--verify", verify_path,
             "--export", os.path.join(work_dir, "export_records.json"),
             "--out", out_dir])
    check(r.returncode == 0, "merge 退出码 0")
    res = load(os.path.join(out_dir, "result.json"))
    check(res["status"] == "complete", "终版 status=complete")
    check(len(res["evidence_map"]) == len(MODEL["evidence_map"]),
          "evidence_map 完整合并")

    # 8. validate
    r = run(["validate", "--result", os.path.join(out_dir, "result.json"),
             "--case", os.path.join(input_dir, "case.json"),
             "--output-dir", out_dir])
    check(r.returncode == 0, "validate 退出码 0")

    # 9. 空输入降级
    empty_in = os.path.join(tmp, "empty")
    empty_out = os.path.join(tmp, "empty_out")
    empty_work = os.path.join(tmp, "empty_work")
    os.makedirs(empty_in)
    r = run(["scaffold", "--input", empty_in, "--out", empty_out,
             "--work", empty_work])
    check(r.returncode == 0, "空输入 scaffold 仍退出码 0（降级）")
    r2 = load(os.path.join(empty_out, "result.json"))
    check(r2["case_id"] == "unknown", "空输入 case_id=unknown")

    # 10. 坏 JSON 降级
    bad_in = os.path.join(tmp, "bad")
    os.makedirs(bad_in)
    with open(os.path.join(bad_in, "case.json"), "w", encoding="utf-8") as f:
        f.write("{ 这不是合法 JSON")
    bad_out = os.path.join(tmp, "bad_out")
    r = run(["scaffold", "--input", bad_in, "--out", bad_out,
             "--work", os.path.join(tmp, "bad_work")])
    check(r.returncode == 0, "坏 JSON scaffold 仍退出码 0（不崩溃）")

    print("ALL SELFTESTS PASSED")
    return 0


if __name__ == "__main__":
    sys.exit(main())
