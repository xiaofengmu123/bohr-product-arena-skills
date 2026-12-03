#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""selftest.py — 离线自检：在临时目录构造合成案例，走通整条管线。

覆盖：
  * SKILL.md frontmatter 齐备（name/description/version）且 <=180 行
  * main.py --help 退出码 0
  * 空输入目录 → 合法 partial 结果，不抛异常
  * 合成案例 → scaffold/extract/render/export/merge/validate/scorecard
  * result.json 含契约字段、evidence_map 溯源、selfcheck 维度对齐结果

退出码 0 表示通过；任何断言失败退出码 1。
"""
import json
import os
import shutil
import struct
import subprocess
import sys
import tempfile
import xml.etree.ElementTree as ET
import zlib

HERE = os.path.dirname(os.path.abspath(__file__))
ROOT = os.path.dirname(HERE)
PY = sys.executable


def make_test_png(path, w=64, h=48):
    def chunk(typ, data):
        c = struct.pack(">I", len(data)) + typ + data
        c += struct.pack(">I", zlib.crc32(typ + data) & 0xFFFFFFFF)
        return c
    sig = b"\x89PNG\r\n\x1a\n"
    ihdr = struct.pack(">IIBBBBB", w, h, 8, 2, 0, 0, 0)  # 8-bit RGB
    raw = b"".join(b"\x00" + b"\x00\x00\x00" * w for _ in range(h))
    png = sig + chunk(b"IHDR", ihdr) + chunk(b"IDAT", zlib.compress(raw)) + chunk(b"IEND", b"")
    with open(path, "wb") as f:
        f.write(png)


def run(args, cwd=None, check=True):
    r = subprocess.run(args, cwd=cwd, capture_output=True, text=True)
    if check and r.returncode != 0:
        print("FAIL: %s\nstdout=%s\nstderr=%s" % (args, r.stdout, r.stderr))
        sys.exit(1)
    return r


def test_frontmatter():
    md = os.path.join(ROOT, "SKILL.md")
    assert os.path.exists(md), "SKILL.md 缺失"
    text = open(md, "r", encoding="utf-8").read()
    assert text.startswith("---"), "frontmatter 缺失"
    fm = text.split("---", 2)[1]
    for key in ("name:", "description:", "version:"):
        assert key in fm, "frontmatter 缺 %s" % key
    assert len(text.splitlines()) <= 180, "SKILL.md 超过 180 行"
    print("[ok] SKILL.md frontmatter 与行数约束")


def test_help():
    run([PY, "-B", os.path.join(HERE, "main.py"), "--help"], check=True)
    print("[ok] main.py --help")


def test_empty_input():
    d = tempfile.mkdtemp(prefix="selftest_empty_")
    inp = os.path.join(d, "input")
    out = os.path.join(d, "output")
    work = os.path.join(d, "work")
    os.makedirs(inp)
    run([PY, "-B", os.path.join(HERE, "main.py"), "scaffold",
         "--input", inp, "--out", out, "--work", work])
    r = json.load(open(os.path.join(out, "result.json"), encoding="utf-8"))
    assert r["case_id"] == "unknown" and r["status"] == "partial"
    assert isinstance(r["uncertainty"], list) and isinstance(r["change_log"], list)
    assert "dimension_map" in r and "selfcheck" in r
    shutil.rmtree(d, ignore_errors=True)
    print("[ok] 空输入目录降级为 partial，不抛异常")


def test_pipeline():
    d = tempfile.mkdtemp(prefix="selftest_pipe_")
    inp, out, work = os.path.join(d, "input"), os.path.join(d, "output"), os.path.join(d, "work")
    os.makedirs(inp)
    case = {
        "case_id": "selftest-001",
        "output_contract": {
            "case_id": None, "editable_source_files": [], "export_files": [],
            "provenance": [], "sources": [], "uncertainty": [], "change_log": [],
        },
        "panels": [
            {"id": "p1", "label": "A", "channel": "DAPI", "color": "#0000FF",
             "caption": "nuclei", "evidence_id": "ev_p1"},
            {"id": "p2", "label": "B", "channel": "GFP", "color": "#00AA00",
             "caption": "target", "evidence_id": "ev_p2"},
        ],
        "scale": {"um_per_px": 0.1625, "source_ref": "case.json", "evidence_id": "ev_scale",
                  "locator": "case.json#scale", "quote": "pixel size 0.1625 um"},
        "layout": {"rows": 1, "cols": 2, "panel_w_px": 256, "panel_h_px": 256},
        "figure_title": "Self-test figure",
        "legend": [{"label": "DAPI", "color": "#0000FF"}, {"label": "GFP", "color": "#00AA00"}],
    }
    json.dump(case, open(os.path.join(inp, "case.json"), "w", encoding="utf-8"))
    open(os.path.join(inp, "task.md"), "w", encoding="utf-8").write("# 自检任务\n荧光显微组图与比例尺\n")
    make_test_png(os.path.join(inp, "img1.png"), 256, 256)
    make_test_png(os.path.join(inp, "img2.png"), 256, 256)

    M = os.path.join(HERE, "main.py")
    run([PY, "-B", M, "scaffold", "--input", inp, "--out", out, "--work", work])
    run([PY, "-B", M, "extract", "--input", inp, "--out", out, "--work", work])
    spec_path = os.path.join(work, "figure_spec.json")
    spec = json.load(open(spec_path, encoding="utf-8"))
    for i, p in enumerate(spec["panels"], 1):
        p["image"] = {"path": "img%d.png" % i, "width_px": 256, "height_px": 256}
    json.dump(spec, open(spec_path, "w", encoding="utf-8"))

    ev_path = os.path.join(work, "evidence_map.json")
    ev = json.load(open(ev_path, encoding="utf-8"))
    ev["evidence_map"] = [
        {"id": "ev_p1", "claim_kind": "channel", "claim": "channel=DAPI",
         "source_ref": "case.json", "locator": "case.json#panels/0",
         "quote": "channel DAPI", "status": "confirmed", "basis": "text",
         "maps_to": ["p1"], "notes": "自检合成案例"},
        {"id": "ev_p2", "claim_kind": "channel", "claim": "channel=GFP",
         "source_ref": "case.json", "locator": "case.json#panels/1",
         "quote": "channel GFP", "status": "confirmed", "basis": "text",
         "maps_to": ["p2"], "notes": "自检合成案例"},
        {"id": "ev_scale", "claim_kind": "scale", "claim": "µm/pixel=0.1625",
         "source_ref": "case.json", "locator": "case.json#scale",
         "quote": "pixel size 0.1625 um", "status": "confirmed", "basis": "text",
         "maps_to": ["scale_bar"], "notes": "自检合成案例"},
    ]
    json.dump(ev, open(ev_path, "w", encoding="utf-8"))

    run([PY, "-B", M, "render", "--spec", spec_path, "--svg", os.path.join(out, "figure.svg")])
    ET.parse(os.path.join(out, "figure.svg"))
    run([PY, "-B", M, "export", "--svg", os.path.join(out, "figure.svg"),
         "--out", out, "--work", work])  # 无渲染器也允许降级，退出码 0
    run([PY, "-B", M, "merge", "--result", os.path.join(out, "result.json"),
         "--evidence", ev_path, "--spec", spec_path, "--work", work])
    run([PY, "-B", M, "validate", "--result", os.path.join(out, "result.json"),
         "--output-dir", out], check=False)
    run([PY, "-B", M, "scorecard", "--result", os.path.join(out, "result.json"),
         "--out", out, "--work", work])

    r = json.load(open(os.path.join(out, "result.json"), encoding="utf-8"))
    assert r["case_id"] == "selftest-001"
    for k in ("status", "sources", "uncertainty", "change_log", "limitations",
              "primary_outputs", "editable_source_files", "provenance",
              "dimension_map", "selfcheck"):
        assert k in r, "缺字段 %s" % k
    for k in case["output_contract"]:
        assert k in r, "output_contract 字段 %s 未回填" % k
    assert r["primary_outputs"], "primary_outputs 为空"
    assert len(r["evidence_map"]) == 3
    assert r["evidence_map"][2]["quote"] == "pixel size 0.1625 um"
    sc = r["selfcheck"]
    assert sc["ran"] is True, "selfcheck 未运行"
    assert "D1" in sc["dimensions"] and "D5" in sc["dimensions"]
    d1 = sc["dimensions"]["D1"]
    assert all(c["result"] == "pass" for c in d1["checks"] if c["result"] != "na"), \
        "D1 存在 fail: %s" % [c["id"] for c in d1["checks"] if c["result"] == "fail"]
    print("[ok] 完整管线 + 契约回填 + 证据溯源 + 评分维度对齐自检（status=%s）" % r["status"])
    shutil.rmtree(d, ignore_errors=True)


def main():
    print("selftest 开始（root=%s）" % ROOT)
    test_frontmatter()
    test_help()
    test_empty_input()
    test_pipeline()
    print("ALL PASS")


if __name__ == "__main__":
    main()
