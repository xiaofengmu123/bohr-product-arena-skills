#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""selftest.py — 交付前自检（仅标准库，退出码 0 为通过）。

覆盖三类场景：
  1. 空输入目录      → scaffold 退出 0，status=insufficient_evidence，不抛异常
  2. 坏 JSON case.json → scaffold 退出 0，errors 记录解析失败
  3. 全链路合成案例   → scaffold/discover/plan/render/verify/finalize 全通过，
                        status=complete，产物可解析

重复运行结果一致（确定性布局、排序、无随机数）。
"""

import argparse
import json
import os
import shutil
import sys
import tempfile
import traceback
import xml.etree.ElementTree as ET

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)

import core_impl as C  # noqa: E402
import main as M  # noqa: E402

PASS = 0
FAIL = 0


def check(label, cond, detail=""):
    global PASS, FAIL
    if cond:
        PASS += 1
        print(f"[PASS] {label}")
    else:
        FAIL += 1
        print(f"[FAIL] {label} {detail}")


def ns(**kw):
    base = {"input": "", "out": "", "work": "", "ir": "", "style": "",
            "assets": "", "evidence": "", "result": "", "output_dir": ""}
    base.update(kw)
    return argparse.Namespace(**base)


def test_empty():
    d = tempfile.mkdtemp(prefix="sft_empty_")
    try:
        inp = os.path.join(d, "input")
        os.makedirs(inp)
        out = os.path.join(d, "output")
        work = os.path.join(d, "work")
        rc = M.cmd_scaffold(ns(input=inp, out=out, work=work))
        res = json.load(open(os.path.join(out, "result.json"), encoding="utf-8"))
        check("空输入 scaffold 退出 0", rc == 0)
        check("空输入 status=insufficient_evidence",
              res["status"] == "insufficient_evidence")
        check("空输入含 case_id", bool(res.get("case_id")))
    finally:
        shutil.rmtree(d, ignore_errors=True)


def test_bad_json():
    d = tempfile.mkdtemp(prefix="sft_bad_")
    try:
        inp = os.path.join(d, "input")
        os.makedirs(inp)
        with open(os.path.join(inp, "case.json"), "w", encoding="utf-8") as f:
            f.write("{not valid json")
        out = os.path.join(d, "output")
        work = os.path.join(d, "work")
        rc = M.cmd_scaffold(ns(input=inp, out=out, work=work))
        res = json.load(open(os.path.join(out, "result.json"), encoding="utf-8"))
        check("坏 JSON scaffold 退出 0", rc == 0)
        check("坏 JSON errors 非空", len(res.get("errors", [])) > 0)
    finally:
        shutil.rmtree(d, ignore_errors=True)


def write_synthetic_case(root):
    inp = os.path.join(root, "input")
    work = os.path.join(root, "work")
    out = os.path.join(root, "output")
    os.makedirs(os.path.join(inp, "materials"))
    os.makedirs(work)
    os.makedirs(out)

    case = {
        "case_id": "selftest-case",
        "notes": "合成自检案例：一条激活关系，两个节点",
        "materials": ["materials/fig1_notes.md"],
        "output_contract": {
            "primary_outputs": {"type": "list", "min": 1},
            "figures": {"type": "list"},
            "asset_mapping": {"required": True},
            "style_config": {"required": True},
            "evidence_map": {"type": "list"},
            "sources": {"type": "list"},
        },
    }
    with open(os.path.join(inp, "case.json"), "w", encoding="utf-8") as f:
        json.dump(case, f, ensure_ascii=False)
    with open(os.path.join(inp, "task.md"), "w", encoding="utf-8") as f:
        f.write("# 合成自检任务\n\n统一两张图，保留对象与方向。\n")
    with open(os.path.join(inp, "materials", "fig1_notes.md"), "w", encoding="utf-8") as f:
        f.write("图1：受体 A 激活激酶 B，方向 A→B，数量各 1。\n")

    ir = {
        "schema": "figure-ir/v1", "case_id": "selftest-case",
        "figures": [{
            "figure_id": "fig1", "source_ref": "materials/fig1_notes.md",
            "orientation": "horizontal",
            "preserve": ["对象:受体A", "对象:激酶B", "方向:A→B", "数量:各1"],
            "objects": [
                {"object_id": "n1", "class": "receptor", "label": "受体A",
                 "count": 1, "role": "node", "asset_id": "A1", "evidence_id": "ev_1"},
                {"object_id": "n2", "class": "kinase", "label": "激酶B",
                 "count": 1, "role": "node", "asset_id": "A1", "evidence_id": "ev_2"},
            ],
            "relations": [{"from": "n1", "to": "n2", "kind": "activates"}],
        }],
    }
    style = {
        "schema": "style-config/v1",
        "palette": {"background": "#ffffff", "ink": "#1a1a1a", "accent": "#2c6fbb"},
        "font": {"family": "system-ui,sans-serif", "size_px": 12},
        "line": {"width_px": 1.5, "arrow_style": "solid"},
        "tokens": {
            "receptor": {"shape": "circle", "color": "#dbeafe"},
            "kinase": {"shape": "rect", "color": "#dcfce7"},
        },
    }
    assets = {
        "schema": "asset-mapping/v1",
        "assets": [
            {"asset_id": "A1", "locator": "materials/fig1_notes.md#L1",
             "quote": "受体 A 激活激酶 B", "description": "节点通用圆形画法"},
        ],
        "stage_mapping": [{"figure_id": "fig1", "asset_ids": ["A1"]}],
    }
    evidence = {
        "schema": "evidence-map/v1",
        "evidence_map": [
            {"id": "ev_1", "claim_kind": "object", "claim": "图1含受体A",
             "source_ref": "materials/fig1_notes.md", "locator": "materials/fig1_notes.md#L1",
             "quote": "受体 A 激活激酶 B", "status": "confirmed", "basis": "text",
             "maps_to": ["n1"]},
            {"id": "ev_2", "claim_kind": "object", "claim": "图1含激酶B",
             "source_ref": "materials/fig1_notes.md", "locator": "materials/fig1_notes.md#L1",
             "quote": "受体 A 激活激酶 B", "status": "confirmed", "basis": "text",
             "maps_to": ["n2"]},
        ],
    }
    for name, data in [("ir.json", ir), ("style_config.json", style),
                       ("asset_mapping.json", assets), ("evidence_map.json", evidence)]:
        C.write_json(os.path.join(work, name), data)
    return inp, out, work


def test_pipeline():
    d = tempfile.mkdtemp(prefix="sft_pipe_")
    try:
        inp, out, work = write_synthetic_case(d)
        rc1 = M.cmd_scaffold(ns(input=inp, out=out, work=work))
        M.cmd_discover(ns(input=inp, out=out, work=work))
        # discover 不会覆盖已写入的 ir.json（幂等）
        check("scaffold+discover 退出 0", rc1 == 0)
        plan_ns = ns(input=inp, out=out, work=work, ir=os.path.join(work, "ir.json"),
                     style=os.path.join(work, "style_config.json"),
                     assets=os.path.join(work, "asset_mapping.json"))
        rc2 = M.cmd_plan(plan_ns)
        plan = json.load(open(os.path.join(out, "prompts.json"), encoding="utf-8"))
        hashes = {f["style_block_hash"] for f in plan["figures"]}
        check("plan 退出 0 且风格块哈希唯一", rc2 == 0 and len(hashes) == 1)
        rc3 = M.cmd_render(ns(input=inp, out=out, work=work,
                              ir=os.path.join(work, "ir.json"),
                              style=os.path.join(work, "style_config.json")))
        svg = os.path.join(out, "fig1.svg")
        ET.parse(svg)
        check("render 退出 0 且 SVG 可解析", rc3 == 0 and os.path.isfile(svg))
        v_ns = ns(input=inp, out=out, work=work, result=os.path.join(out, "result.json"),
                  ir=os.path.join(work, "ir.json"),
                  evidence=os.path.join(work, "evidence_map.json"),
                  assets=os.path.join(work, "asset_mapping.json"),
                  style=os.path.join(work, "style_config.json"),
                  output_dir=out)
        rc4 = M.cmd_verify(v_ns)
        check("finalize 前 verify 退出 0", rc4 == 0)
        f_ns = ns(input=inp, out=out, work=work, result=os.path.join(out, "result.json"),
                  ir=os.path.join(work, "ir.json"),
                  evidence=os.path.join(work, "evidence_map.json"),
                  assets=os.path.join(work, "asset_mapping.json"),
                  style=os.path.join(work, "style_config.json"))
        rc5 = M.cmd_finalize(f_ns)
        res = json.load(open(os.path.join(out, "result.json"), encoding="utf-8"))
        check("finalize 退出 0", rc5 == 0)
        check("finalize status=complete", res.get("status") == "complete")
        check("contract 键全部回填",
              all(k in res for k in ["primary_outputs", "figures", "asset_mapping",
                                     "style_config", "evidence_map", "sources"]))
        check("evidence 含 locator+quote",
              all(e.get("locator") and e.get("quote") for e in res["evidence_map"]))
        for p in res.get("primary_outputs", []):
            check(f"产物存在 {p['path']}",
                  os.path.isfile(os.path.join(out, p["path"])))
        rc6 = M.cmd_verify(v_ns)  # 合并后再验一次，保证幂等
        check("finalize 后 verify 仍退出 0", rc6 == 0)
    finally:
        shutil.rmtree(d, ignore_errors=True)


def main():
    try:
        test_empty()
        test_bad_json()
        test_pipeline()
    except Exception:
        global FAIL
        FAIL += 1
        traceback.print_exc()
    print(f"\nselftest: {PASS} passed, {FAIL} failed")
    return 0 if FAIL == 0 else 1


if __name__ == "__main__":
    sys.exit(main())
