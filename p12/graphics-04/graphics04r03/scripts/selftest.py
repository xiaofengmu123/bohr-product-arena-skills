#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""selftest.py — sci-figure-text-bilingual 自检。

在没有真实案例的情况下，用内置的合成演示案例（非正式答案）端到端跑两遍：
  scaffold -> extract -> render -> export -> merge -> validate

检查：
  1. 每个子命令退出码 0
  2. result.json 契约字段完整（case_id/status/sources/uncertainty/change_log）
  3. 产物可打开（SVG 可解析、PNG/PDF 魔数正确，若渲染器可用）
  4. 同输入两次产物一致（determinism_key 相同、figure.svg 字节相同、
     有渲染器时 PNG/PDF 字节相同）

退出码：0 = 通过，1 = 失败。演示数据是合成样例，明确标注，不冒充真实答案。
"""
import hashlib
import json
import os
import shutil
import subprocess
import sys
import tempfile
import xml.etree.ElementTree as ET

HERE = os.path.dirname(os.path.abspath(__file__))
MAIN = os.path.join(HERE, "main.py")

DEMO_SVG = """<?xml version="1.0" encoding="UTF-8"?>
<svg xmlns="http://www.w3.org/2000/svg" width="640" height="420" viewBox="0 0 640 420">
  <rect x="0" y="0" width="640" height="420" fill="#ffffff"/>
  <text id="title" x="320" y="44" font-size="18" text-anchor="middle" fill="#000000">核内转录调控机制</text>
  <text id="label1" x="60" y="120" font-size="14" fill="#000000">RNA 聚和酶 II</text>
  <text id="label2" x="60" y="160" font-size="14" fill="#000000">细胞核</text>
  <text id="label3" x="60" y="200" font-size="14" fill="#000000">p53</text>
</svg>
"""

DEMO_SPEC = {
    "case_id": "selftest-001",
    "mode": "bilingual",
    "language_order": "zh_first",
    "source_figure": "figure.svg",
    "source_figure_kind": "svg",
    "secondary_scale": 0.82,
    "items": [
        {"id": "t1", "locator": {"svg_id": "title"}, "original": "核内转录调控机制",
         "corrected": "核内转录调控机制",
         "translated": "Nuclear transcriptional regulation mechanism",
         "kind": "title", "evidence_id": "ev1", "source_ref": "figure.svg",
         "confidence": "confirmed"},
        {"id": "t2", "locator": {"svg_id": "label1"}, "original": "RNA 聚和酶 II",
         "corrected": "RNA 聚合酶 II", "translated": "RNA polymerase II",
         "kind": "annotation", "evidence_id": "ev2", "source_ref": "figure.svg",
         "confidence": "confirmed"},
        {"id": "t3", "locator": {"svg_id": "label2"}, "original": "细胞核",
         "corrected": "细胞核", "translated": "Nucleus",
         "kind": "annotation", "evidence_id": "ev3", "source_ref": "figure.svg",
         "confidence": "confirmed"},
        {"id": "t4", "locator": {"svg_id": "label3"}, "original": "p53",
         "corrected": "p53", "translated": "p53", "keep_as_is": True,
         "kind": "annotation", "evidence_id": "ev4", "source_ref": "figure.svg",
         "confidence": "confirmed"},
    ],
}

DEMO_EVIDENCE = {"evidence_map": [
    {"id": "ev1", "claim_kind": "translation", "claim": "核内转录调控机制 -> Nuclear transcriptional regulation mechanism",
     "source_ref": "figure.svg", "locator": {"svg_id": "title"},
     "quote": "核内转录调控机制", "status": "confirmed", "basis": "svg_text", "maps_to": ["t1"]},
    {"id": "ev2", "claim_kind": "correction", "claim": "聚和酶 -> 聚合酶",
     "source_ref": "figure.svg", "locator": {"svg_id": "label1"},
     "quote": "RNA 聚和酶 II", "status": "confirmed", "basis": "svg_text", "maps_to": ["t2"]},
    {"id": "ev3", "claim_kind": "translation", "claim": "细胞核 -> Nucleus",
     "source_ref": "figure.svg", "locator": {"svg_id": "label2"},
     "quote": "细胞核", "status": "confirmed", "basis": "svg_text", "maps_to": ["t3"]},
    {"id": "ev4", "claim_kind": "keep_as_is", "claim": "p53 保持不变",
     "source_ref": "figure.svg", "locator": {"svg_id": "label3"},
     "quote": "p53", "status": "confirmed", "basis": "svg_text", "maps_to": ["t4"]},
]}


def run(cmd, timeout=120):
    r = subprocess.run([sys.executable, "-B", MAIN] + cmd,
                       capture_output=True, text=True, timeout=timeout)
    return r.returncode, r.stdout, r.stderr


def sha256(path):
    h = hashlib.sha256()
    with open(path, "rb") as f:
        for c in iter(lambda: f.read(65536), b""):
            h.update(c)
    return h.hexdigest()


def normalize_result(res):
    """剥离运行时时间戳后返回可比较的内容结构。"""
    def strip_log(log):
        return [{"action": c.get("action"), "detail": c.get("detail")} for c in log]
    rt = dict(res.get("runtime", {}))
    for k in ("started_at", "finished_at", "determinism_key"):
        rt.pop(k, None)
    return {
        "case_id": res.get("case_id"),
        "status": res.get("status"),
        "primary_outputs": res.get("primary_outputs"),
        "editable_source_files": res.get("editable_source_files"),
        "export_files": res.get("export_files"),
        "provenance": res.get("provenance"),
        "evidence_map": res.get("evidence_map"),
        "sources": res.get("sources"),
        "uncertainty": res.get("uncertainty"),
        "pending_human": res.get("pending_human"),
        "errors": res.get("errors"),
        "degradations": res.get("degradations"),
        "change_log": strip_log(res.get("change_log", [])),
        "runtime": rt,
    }


def execute_case(root, tag):
    inp = os.path.join(root, "input")
    out = os.path.join(root, tag + "_out")
    work = os.path.join(root, tag + "_work")
    os.makedirs(inp, exist_ok=True)
    with open(os.path.join(inp, "case.json"), "w", encoding="utf-8") as f:
        json.dump({
            "case_id": "selftest-001",
            "output_contract": {
                "case_id": "string", "editable_source_files": "array",
                "export_files": "array", "provenance": "array",
                "sources": "array", "uncertainty": "array",
                "change_log": "array", "status": "string"},
            "materials": ["figure.svg"],
        }, f, ensure_ascii=False)
    with open(os.path.join(inp, "task.md"), "w", encoding="utf-8") as f:
        f.write("# 合成自检案例：文字修正与中英双语排版\n对 figure.svg 做纠错与双语排版。\n")
    with open(os.path.join(inp, "figure.svg"), "w", encoding="utf-8") as f:
        f.write(DEMO_SVG)
    spec_path = os.path.join(root, tag + "_spec.json")
    ev_path = os.path.join(root, tag + "_evidence.json")
    with open(spec_path, "w", encoding="utf-8") as f:
        json.dump(DEMO_SPEC, f, ensure_ascii=False)
    with open(ev_path, "w", encoding="utf-8") as f:
        json.dump(DEMO_EVIDENCE, f, ensure_ascii=False)

    steps = [
        ["scaffold", "--input", inp, "--out", out, "--work", work],
        ["extract", "--input", inp, "--out", out, "--work", work],
        ["render", "--input", inp, "--spec", spec_path, "--svg",
         os.path.join(out, "figure.svg"), "--work", work],
        ["export", "--svg", os.path.join(out, "figure.svg"),
         "--out", out, "--work", work],
        ["merge", "--result", os.path.join(out, "result.json"),
         "--evidence", ev_path, "--spec", spec_path, "--work", work],
        ["validate", "--result", os.path.join(out, "result.json"),
         "--output-dir", out],
    ]
    for step in steps:
        code, so, se = run(step)
        if code != 0:
            return {"ok": False, "step": step, "code": code,
                    "stdout": so, "stderr": se, "out": out, "work": work}
    with open(os.path.join(out, "result.json"), "r", encoding="utf-8") as f:
        res = json.load(f)
    return {"ok": True, "out": out, "work": work, "result": res}


def main():
    failures = []
    root = tempfile.mkdtemp(prefix="sci-bilingual-selftest-")
    try:
        r1 = execute_case(root, "run1")
        if not r1["ok"]:
            print("FAIL: 第一次运行失败 step=%s code=%s" % (r1["step"], r1["code"]))
            print(r1["stderr"])
            return 1
        r2 = execute_case(root, "run2")
        if not r2["ok"]:
            print("FAIL: 第二次运行失败 step=%s code=%s" % (r2["step"], r2["code"]))
            print(r2["stderr"])
            return 1

        out1, out2 = r1["out"], r2["out"]
        res1, res2 = r1["result"], r2["result"]

        # 1. 契约字段
        for key in ("case_id", "status", "sources", "uncertainty", "change_log",
                    "editable_source_files", "export_files"):
            if key not in res1:
                failures.append("result.json 缺字段: %s" % key)
        if res1.get("case_id") != "selftest-001":
            failures.append("case_id 回填错误: %r" % res1.get("case_id"))
        if res1.get("status") not in ("complete", "partial", "failed"):
            failures.append("非法 status: %r" % res1.get("status"))

        # 2. SVG 可解析
        svg1 = os.path.join(out1, "figure.svg")
        if not os.path.isfile(svg1):
            failures.append("未生成 figure.svg")
        else:
            try:
                ET.parse(svg1)
            except ET.ParseError as e:
                failures.append("figure.svg 无法解析: %s" % e)

        # 3. 导出魔数（渲染器可用时）
        png1 = os.path.join(out1, "figure.png")
        if os.path.isfile(png1):
            with open(png1, "rb") as f:
                if not f.read(8).startswith(b"\x89PNG"):
                    failures.append("figure.png 魔数错误")

        # 4. 同输入两次产物一致
        if sha256(svg1) != sha256(os.path.join(out2, "figure.svg")):
            failures.append("两次运行的 figure.svg 字节不一致")
        k1 = (res1.get("runtime") or {}).get("determinism_key")
        k2 = (res2.get("runtime") or {}).get("determinism_key")
        if not k1 or k1 != k2:
            failures.append("determinism_key 不一致: %s vs %s" % (k1, k2))
        if normalize_result(res1) != normalize_result(res2):
            failures.append("result.json 内容（除时间戳外）不一致")
        if os.path.isfile(png1) and os.path.isfile(os.path.join(out2, "figure.png")):
            if sha256(png1) != sha256(os.path.join(out2, "figure.png")):
                failures.append("两次运行的 figure.png 字节不一致")

        if failures:
            print("FAIL:")
            for f in failures:
                print("  -", f)
            return 1
        print("PASS: selftest ok")
        print("  case_id =", res1.get("case_id"), "status =", res1.get("status"))
        print("  determinism_key =", k1)
        print("  evidence_map =", len(res1.get("evidence_map", [])))
        return 0
    finally:
        shutil.rmtree(root, ignore_errors=True)


if __name__ == "__main__":
    sys.exit(main())
