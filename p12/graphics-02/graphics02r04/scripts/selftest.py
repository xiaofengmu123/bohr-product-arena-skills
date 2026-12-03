#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""selftest.py — 交付前自检：空输入、坏 JSON、正常全链路（SVG 解析 → 箭头
校正 → 重排 → 渲染 → 校验 → 合并）、缺 ground truth 的诚实降级、导出降级。

全部使用临时目录与合成演示数据（明确标注），不产生正式案例结果。
退出码 0 = 全部通过；1 = 存在失败项。
"""
import json
import os
import shutil
import struct
import subprocess
import sys
import tempfile
import zlib

HERE = os.path.dirname(os.path.abspath(__file__))
MAIN = os.path.join(HERE, "main.py")

for _s in (sys.stdout, sys.stderr):
    try:
        _s.reconfigure(encoding="utf-8", errors="replace")
    except Exception:
        pass

DEMO_CASE = {
    "case_id": "case-selftest-g02",
    "id": "case-selftest-g02",
    "title": "selftest 关系图箭头校正",
    "output_contract": {
        "corrected_figure": "list of corrected figure file objects",
        "correction_log": "list",
        "layout_report": "object",
        "notes": "string",
    },
    "ground_truth": {
        "nodes": [
            {"id": "n1", "label": "Receptor"},
            {"id": "n2", "label": "Kinase"},
            {"id": "n3", "label": "TF"},
        ],
        "edges": [
            {"id": "e1", "from": "n1", "to": "n2", "kind": "activates"},
            {"id": "e2", "from": "n2", "to": "n3", "kind": "activates"},
        ],
    },
}

# 原图：e1 方向倒置且类型错误（inhibits 应为 activates）
DEMO_SVG = """<?xml version="1.0" encoding="UTF-8"?>
<svg xmlns="http://www.w3.org/2000/svg" width="800" height="600" data-schema="relgraph-svg/v1" data-figure-id="demo">
  <g class="node" data-object-id="n1" data-label="Receptor"></g>
  <g class="node" data-object-id="n2" data-label="Kinase"></g>
  <g class="node" data-object-id="n3" data-label="TF"></g>
  <g class="edge" data-edge-id="e1" data-from="n2" data-to="n1" data-kind="inhibits"></g>
  <g class="edge" data-edge-id="e2" data-from="n2" data-to="n3" data-kind="activates"></g>
</svg>
"""


def write(path, data):
    os.makedirs(os.path.dirname(path), exist_ok=True)
    if isinstance(data, str):
        with open(path, "w", encoding="utf-8") as f:
            f.write(data)
    else:
        with open(path, "w", encoding="utf-8") as f:
            json.dump(data, f, ensure_ascii=False)


def read_json(path):
    with open(path, "r", encoding="utf-8") as f:
        return json.load(f)


def run(*argv):
    return subprocess.run([sys.executable, "-B", MAIN] + list(argv),
                          capture_output=True, text=True,
                          encoding="utf-8", errors="replace")


def main():
    results = []

    def check(name, cond, detail=""):
        results.append((name, bool(cond), "" if detail == "" else str(detail)))

    tmp = tempfile.mkdtemp(prefix="g02-selftest-")
    try:
        # 1) 空输入目录
        empty = os.path.join(tmp, "empty")
        os.makedirs(empty)
        p = run("scaffold", "--input", empty, "--out", os.path.join(tmp, "o1"),
                "--work", os.path.join(tmp, "w1"))
        r1 = read_json(os.path.join(tmp, "o1", "result.json"))
        check("空输入 scaffold 退出码 0", p.returncode == 0, p.stdout.strip())
        check("空输入 status=insufficient_evidence",
              r1.get("status") == "insufficient_evidence")

        # 2) 坏 JSON
        bad = os.path.join(tmp, "bad")
        write(os.path.join(bad, "case.json"), "{not valid json")
        p = run("scaffold", "--input", bad, "--out", os.path.join(tmp, "o2"),
                "--work", os.path.join(tmp, "w2"))
        r2 = read_json(os.path.join(tmp, "o2", "result.json"))
        check("坏 JSON scaffold 退出码 0", p.returncode == 0)
        check("坏 JSON 记录到 errors", any("解析失败" in e for e in r2.get("errors", [])))

        # 3) 正常全链路
        good = os.path.join(tmp, "good")
        write(os.path.join(good, "case.json"), DEMO_CASE)
        write(os.path.join(good, "task.md"), "# selftest task\n")
        write(os.path.join(good, "diagram.svg"), DEMO_SVG)
        o3, w3 = os.path.join(tmp, "o3"), os.path.join(tmp, "w3")
        p = run("scaffold", "--input", good, "--out", o3, "--work", w3)
        r3 = read_json(os.path.join(o3, "result.json"))
        check("正常 scaffold 退出码 0", p.returncode == 0)
        check("case_id 正确", r3.get("case_id") == "case-selftest-g02")
        for k in ("corrected_figure", "correction_log", "layout_report", "notes"):
            check("契约字段存在: %s" % k, k in r3)

        p = run("inspect", "--input", good, "--out", o3, "--work", w3)
        inv = read_json(os.path.join(w3, "inventory.json"))
        check("inspect 退出码 0", p.returncode == 0)
        check("inspect 登记 SVG", inv.get("counts", {}).get("vector") == 1)

        p = run("extract", "--input", good, "--out", o3, "--work", w3)
        out = json.loads(p.stdout)
        check("extract 退出码 0", p.returncode == 0, p.stdout.strip())
        check("extract 检出 1 处校正", out.get("corrections") == 1, str(out.get("corrections")))
        corr = read_json(os.path.join(w3, "corrections.json"))
        check("校正动作含 flip_direction",
              any("flip_direction" in c.get("action", "") for c in corr))
        spec = read_json(os.path.join(w3, "figure_spec.json"))
        check("spec 节点数=3", len(spec.get("nodes", [])) == 3)
        check("spec 边数=2", len(spec.get("edges", [])) == 2)
        # 校正后的边方向：应存在 n1→n2 的 activation
        ok_dir = any(e.get("from") == "n1" and e.get("to") == "n2"
                     and e.get("kind") == "activation" for e in spec.get("edges", []))
        check("箭头方向已校正为 n1→n2 activation", ok_dir)

        p = run("render", "--spec", os.path.join(w3, "figure_spec.json"),
                "--svg", os.path.join(o3, "figure.svg"))
        check("render 退出码 0", p.returncode == 0, p.stdout.strip())
        import xml.etree.ElementTree as ET
        svg_path = os.path.join(o3, "figure.svg")
        try:
            root = ET.parse(svg_path).getroot()
            ns = "{http://www.w3.org/2000/svg}"
            nodes = root.findall(".//%sg[@class='node']" % ns)
            edges = root.findall(".//%sg[@class='edge']" % ns)
            check("SVG 可解析且节点数=3", len(nodes) == 3, "nodes=%d" % len(nodes))
            check("SVG 边数=2", len(edges) == 2, "edges=%d" % len(edges))
            corrected = [e for e in edges if e.get("data-corrected") == "true"]
            check("SVG 标记 1 条校正边", len(corrected) == 1, "corrected=%d" % len(corrected))
        except Exception as e:
            check("SVG 可解析", False, str(e))

        # 4) finalize + validate
        p = run("finalize", "--input", good, "--result", os.path.join(o3, "result.json"),
                "--evidence", os.path.join(w3, "evidence_map.json"),
                "--spec", os.path.join(w3, "figure_spec.json"),
                "--corrections", os.path.join(w3, "corrections.json"),
                "--out", o3)
        check("finalize 退出码 0", p.returncode == 0, p.stdout.strip())
        r4 = read_json(os.path.join(o3, "result.json"))
        check("finalize 后 status=complete", r4.get("status") == "complete",
              r4.get("status"))
        p = run("validate", "--input", good, "--result", os.path.join(o3, "result.json"),
                "--output-dir", o3)
        check("validate 完整结果退出码 0", p.returncode == 0, p.stdout.strip())

        # 5) 导出降级（自检环境无渲染器也应诚实记录失败，不伪造 PNG）
        p = run("export", "--svg", svg_path, "--out", o3, "--work", w3)
        rec = read_json(os.path.join(w3, "export_records.json"))
        has_failed = any(r.get("status") == "failed" for r in rec.get("records", []))
        check("export 退出码 0", p.returncode == 0)
        check("无渲染器时导出诚实记录 failed 或成功", has_failed or
              os.path.exists(os.path.join(o3, "figure.png")))

        # 6) 缺 ground_truth：应写 uncertainty/pending，不盲改箭头
        ngt = os.path.join(tmp, "ngt")
        case2 = dict(DEMO_CASE)
        case2.pop("ground_truth")
        write(os.path.join(ngt, "case.json"), case2)
        write(os.path.join(ngt, "diagram.svg"), DEMO_SVG)
        o5, w5 = os.path.join(tmp, "o5"), os.path.join(tmp, "w5")
        run("scaffold", "--input", ngt, "--out", o5, "--work", w5)
        p = run("extract", "--input", ngt, "--out", o5, "--work", w5)
        r5 = read_json(os.path.join(o5, "result.json"))
        check("缺 ground_truth 仍退出码 0", p.returncode == 0)
        check("缺 ground_truth 写入 uncertainty",
              any("ground_truth" in (u.get("item") or "") for u in r5.get("uncertainty", [])))

    finally:
        shutil.rmtree(tmp, ignore_errors=True)

    fails = [r for r in results if not r[1]]
    for name, ok, detail in results:
        print("[%s] %s%s" % ("PASS" if ok else "FAIL", name,
                             ("  -> " + detail) if detail else ""))
    print("selftest: %d/%d passed" % (len(results) - len(fails), len(results)))
    return 1 if fails else 0


if __name__ == "__main__":
    sys.exit(main())
