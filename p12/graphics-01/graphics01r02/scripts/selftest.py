#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""selftest.py — 交付前自检：空输入、坏 JSON、正常脚手架、渲染、校验与
finalize 全链路。全部使用临时目录与合成演示数据，不产生正式案例结果。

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

for _stream in (sys.stdout, sys.stderr):
    try:
        _stream.reconfigure(encoding="utf-8", errors="replace")
    except Exception:
        pass

DEMO_CASE = {
    "case_id": "case-selftest-000",
    "id": "case-selftest-000",
    "title": "selftest 系列图",
    "output_contract": {
        "figures": "list of generated figure file objects",
        "asset_mapping": "object",
        "style_config": "object",
        "notes": "string",
    },
}
DEMO_SPEC = {
    "schema": "figure-spec/v1",
    "width": 800, "height": 560,
    "figures": [
        {
            "figure_id": "fig_a", "title": "通路 A", "caption": "fig_a",
            "source_ref": "demo/fig_a.png",
            "objects": [
                {"id": "n1", "class": "enzyme", "label": "Kinase",
                 "evidence_id": "ev_1"},
                {"id": "n2", "class": "substrate", "label": "Substrate",
                 "evidence_id": "ev_2"},
                {"id": "n3", "class": "product", "label": "Product",
                 "evidence_id": "ev_3"},
            ],
            "relationships": [
                {"from": "n1", "to": "n2", "kind": "activates",
                 "evidence_id": "ev_4"},
                {"from": "n2", "to": "n3", "kind": "inhibits",
                 "evidence_id": "ev_5"},
            ],
        }
    ],
}
DEMO_STYLE = {
    "schema": "style-config/v1",
    "palette": {"background": "#FFFFFF", "node": "#EAF1FA",
                "node_border": "#2C5F8A", "text": "#1A1A1A",
                "edge": "#444444"},
    "typography": {"family": "Arial, sans-serif",
                   "sizes": {"title": 22, "label": 13, "caption": 12}},
    "object_render_rules": {"enzyme": {"fill": "#4C78A8"}},
    "consistency_constraints": ["同类同色"],
}
DEMO_EVIDENCE = [
    {"id": "ev_1", "claim": "存在 Kinase 节点", "source_ref": "demo/fig_a.png",
     "locator": {"page": 1, "anchor": "node n1"}, "quote": "Kinase",
     "status": "confirmed", "basis": "vision", "maps_to": ["n1"]},
    {"id": "ev_2", "claim": "存在 Substrate 节点", "source_ref": "demo/fig_a.png",
     "locator": {"page": 1, "anchor": "node n2"}, "quote": "Substrate",
     "status": "confirmed", "basis": "vision", "maps_to": ["n2"]},
    {"id": "ev_3", "claim": "存在 Product 节点", "source_ref": "demo/fig_a.png",
     "locator": {"page": 1, "anchor": "node n3"}, "quote": "Product",
     "status": "confirmed", "basis": "vision", "maps_to": ["n3"]},
]


def tiny_png(path):
    """用标准库写 1x1 合法 PNG（仅自检用，明确为合成测试数据）。"""
    def chunk(tag, data):
        c = tag + data
        return struct.pack(">I", len(data)) + c + \
            struct.pack(">I", zlib.crc32(c) & 0xFFFFFFFF)
    ihdr = struct.pack(">IIBBBBB", 1, 1, 8, 2, 0, 0, 0)
    idat = zlib.compress(b"\x00\x00\x00\x00")
    png = (b"\x89PNG\r\n\x1a\n" + chunk(b"IHDR", ihdr) +
           chunk(b"IDAT", idat) + chunk(b"IEND", b""))
    with open(path, "wb") as f:
        f.write(png)


def run(*argv, **kw):
    return subprocess.run([sys.executable, "-B", MAIN] + list(argv),
                          capture_output=True, text=True,
                          encoding="utf-8", errors="replace", **kw)


def write(path, data):
    os.makedirs(os.path.dirname(path), exist_ok=True)
    with open(path, "w", encoding="utf-8") as f:
        if isinstance(data, str):
            f.write(data)
        else:
            json.dump(data, f, ensure_ascii=False)


def main():
    results = []

    def check(name, cond, detail=""):
        results.append((name, bool(cond), "" if detail == "" else str(detail)))

    tmp = tempfile.mkdtemp(prefix="figure-series-selftest-")
    try:
        # 1) 空输入目录
        empty = os.path.join(tmp, "empty")
        os.makedirs(empty)
        p = run("scaffold", "--input", empty, "--out", os.path.join(tmp, "o1"),
                "--work", os.path.join(tmp, "w1"))
        r1 = json.load(open(os.path.join(tmp, "o1", "result.json"),
                            encoding="utf-8"))
        check("空输入 scaffold 退出码 0", p.returncode == 0)
        check("空输入 status=insufficient_evidence",
              r1.get("status") == "insufficient_evidence")

        # 2) 坏 JSON
        bad = os.path.join(tmp, "bad")
        write(os.path.join(bad, "case.json"), "{not valid json")
        p = run("scaffold", "--input", bad, "--out", os.path.join(tmp, "o2"),
                "--work", os.path.join(tmp, "w2"))
        r2 = json.load(open(os.path.join(tmp, "o2", "result.json"),
                            encoding="utf-8"))
        check("坏 JSON scaffold 退出码 0", p.returncode == 0)
        check("坏 JSON 记录到 errors", any("解析失败" in e for e in r2.get("errors", [])))

        # 3) 正常 scaffold + 契约回填
        good = os.path.join(tmp, "good")
        write(os.path.join(good, "case.json"), DEMO_CASE)
        write(os.path.join(good, "task.md"), "# selftest task\n")
        write(os.path.join(good, "ref.png"), "")  # 占位材料，仅登记
        p = run("scaffold", "--input", good, "--out", os.path.join(tmp, "o3"),
                "--work", os.path.join(tmp, "w3"))
        r3 = json.load(open(os.path.join(tmp, "o3", "result.json"),
                            encoding="utf-8"))
        check("正常 scaffold 退出码 0", p.returncode == 0)
        check("case_id 正确", r3.get("case_id") == "case-selftest-000")
        for k in ("figures", "asset_mapping", "style_config", "notes"):
            check("契约字段存在: %s" % k, k in r3, r3.get(k))
        check("figures 默认值为列表", r3.get("figures") == [])

        # 4) inspect
        p = run("inspect", "--input", good, "--out", os.path.join(tmp, "o3"),
                "--work", os.path.join(tmp, "w3"))
        inv = json.load(open(os.path.join(tmp, "w3", "inventory.json"),
                             encoding="utf-8"))
        check("inspect 退出码 0", p.returncode == 0)
        check("inspect 登记 1 份材料", inv.get("counts", {}).get("materials") == 1)

        # 5) init
        p = run("init", "--work", os.path.join(tmp, "w3"))
        check("init 退出码 0", p.returncode == 0)
        check("style_config 模板存在",
              os.path.exists(os.path.join(tmp, "w3", "style_config.json")))
        check("asset_mapping 模板存在",
              os.path.exists(os.path.join(tmp, "w3", "asset_mapping.json")))

        # 6) render（确定性 SVG）
        write(os.path.join(tmp, "w3", "figure_spec.json"), DEMO_SPEC)
        write(os.path.join(tmp, "w3", "style_config.json"), DEMO_STYLE)
        write(os.path.join(tmp, "w3", "asset_mapping.json"),
              {"schema": "asset-mapping/v1", "assets": [], "stage_mapping": []})
        write(os.path.join(tmp, "w3", "evidence_map.json"), DEMO_EVIDENCE)
        p = run("render", "--spec", os.path.join(tmp, "w3", "figure_spec.json"),
                "--style", os.path.join(tmp, "w3", "style_config.json"),
                "--out", os.path.join(tmp, "o3"))
        svg_path = os.path.join(tmp, "o3", "fig_a.svg")
        check("render 退出码 0", p.returncode == 0)
        check("SVG 已生成", os.path.exists(svg_path))
        import xml.etree.ElementTree as ET
        try:
            tree = ET.parse(svg_path)
            root = tree.getroot()
            nodes = root.findall(".//{http://www.w3.org/2000/svg}g[@class='node']")
            edges = root.findall(".//{http://www.w3.org/2000/svg}g[@class='edge']")
            check("SVG 可解析且节点数=3", len(nodes) == 3, "nodes=%d" % len(nodes))
            check("SVG 边数=2", len(edges) == 2, "edges=%d" % len(edges))
        except Exception as e:
            check("SVG 可解析", False, str(e))

        # 7) 结果完整性 + validate 通过
        r3["primary_outputs"] = [
            {"path": "fig_a.svg", "kind": "svg"},
            {"path": "fig_a.png", "kind": "png"},
        ]
        r3["figures"] = [{"figure_id": "fig_a", "source_ref": "demo/fig_a.png"}]
        r3["asset_mapping"] = {"path": "asset_mapping.json",
                               "schema": "asset-mapping/v1",
                               "assets": [], "stage_mapping": []}
        r3["style_config"] = {"path": "style_config.json",
                              "schema": "style-config/v1"}
        r3["notes"] = "selftest"
        r3["evidence_map"] = DEMO_EVIDENCE
        r3["status"] = "partial"
        write(os.path.join(tmp, "o3", "result.json"), r3)
        shutil.copy(os.path.join(tmp, "w3", "asset_mapping.json"),
                    os.path.join(tmp, "o3", "asset_mapping.json"))
        shutil.copy(os.path.join(tmp, "w3", "style_config.json"),
                    os.path.join(tmp, "o3", "style_config.json"))
        tiny_png(os.path.join(tmp, "o3", "fig_a.png"))
        p = run("validate", "--input", good, "--result",
                os.path.join(tmp, "o3", "result.json"),
                "--output-dir", os.path.join(tmp, "o3"))
        check("validate 完整结果退出码 0", p.returncode == 0, p.stdout.strip())

        # 8) validate 缺字段应失败
        r_bad = dict(r3)
        r_bad.pop("notes")
        write(os.path.join(tmp, "o4", "result.json"), r_bad)
        os.makedirs(os.path.join(tmp, "o4"), exist_ok=True)
        p = run("validate", "--input", good, "--result",
                os.path.join(tmp, "o4", "result.json"),
                "--output-dir", os.path.join(tmp, "o3"))
        check("validate 缺字段退出码 1", p.returncode == 1)

        # 9) finalize 全链路
        write(os.path.join(tmp, "o3", "result.json"), r3)
        p = run("finalize", "--input", good, "--result",
                os.path.join(tmp, "o3", "result.json"),
                "--evidence", os.path.join(tmp, "w3", "evidence_map.json"),
                "--assets", os.path.join(tmp, "w3", "asset_mapping.json"),
                "--style", os.path.join(tmp, "w3", "style_config.json"),
                "--spec", os.path.join(tmp, "w3", "figure_spec.json"),
                "--out", os.path.join(tmp, "o3"))
        check("finalize 退出码 0", p.returncode == 0, p.stdout.strip())
        r4 = json.load(open(os.path.join(tmp, "o3", "result.json"),
                            encoding="utf-8"))
        check("finalize 后 status=complete", r4.get("status") == "complete",
              r4.get("status"))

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
