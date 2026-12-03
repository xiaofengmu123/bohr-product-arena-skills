#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""selftest.py — 荧光显微组图 Skill 自检（退出码 0 为通过）。

覆盖：帮助信息、合成示例全流程、比例尺诚信检查、空输入、坏 JSON、重复运行一致性。
只用标准库；演示用例为程序合成图，非正式测试产物。
"""
import json
import os
import shutil
import subprocess
import sys
import tempfile

HERE = os.path.dirname(os.path.abspath(__file__))
ROOT = os.path.dirname(HERE)
sys.path.insert(0, HERE)

import fluoresce_core as C  # noqa: E402

FAILURES = []


def check(name, cond, detail=""):
    if cond:
        print("  [ok] %s" % name)
    else:
        print("  [FAIL] %s %s" % (name, detail))
        FAILURES.append(name)


def run_main(args, cwd=ROOT, timeout=120):
    return subprocess.run([sys.executable, "-B", "scripts/main.py"] + args,
                          cwd=cwd, stdout=subprocess.PIPE, stderr=subprocess.PIPE,
                          timeout=timeout, text=True)


def make_synthetic_png(path, w=320, h=240, base=80):
    """合成一个灰度 PNG（含轻微渐变），用于自检而非正式产物。"""
    pixels = bytearray()
    for y in range(h):
        for x in range(w):
            v = min(255, base + (x * 255) // w + (y * 60) // h)
            pixels.append(v)
    raster = {"w": w, "h": h, "mode": "L", "pixels": bytes(pixels)}
    with open(path, "wb") as f:
        f.write(C.encode_png(raster))


def build_demo_input(d):
    os.makedirs(d, exist_ok=True)
    make_synthetic_png(os.path.join(d, "DAPI.png"))
    make_synthetic_png(os.path.join(d, "GFP.png"))
    case = {
        "case_id": "demo-fluo-001",
        "task": "组装双通道荧光组图并加比例尺",
        "um_per_px": 0.25,
        "panels": [
            {"file": "DAPI.png", "channel": "DAPI", "color": "#0000FF",
             "um_per_px": 0.25},
            {"file": "GFP.png", "channel": "GFP", "color": "#00FF00",
             "um_per_px": 0.25},
        ],
        "merges": [{"id": "merge_001", "channels": ["DAPI", "GFP"], "method": "add"}],
        "output_contract": {
            "fields": ["case_id", "editable_source_files", "export_files",
                       "provenance", "status", "sources", "uncertainty",
                       "change_log"]
        },
    }
    with open(os.path.join(d, "case.json"), "w", encoding="utf-8") as f:
        json.dump(case, f, ensure_ascii=False, indent=2)
    with open(os.path.join(d, "task.md"), "w", encoding="utf-8") as f:
        f.write("# 荧光显微组图与比例尺（自检）\n")


def test_full_flow():
    print("[1] 全流程")
    tmp = tempfile.mkdtemp(prefix="fluo_selftest_")
    try:
        inp = os.path.join(tmp, "input")
        out = os.path.join(tmp, "output")
        work = os.path.join(tmp, "work")
        build_demo_input(inp)
        base = ["--input", inp, "--out", out, "--work", work]

        r = run_main(["scaffold"] + base)
        check("scaffold 退出码 0", r.returncode == 0, r.stderr.strip())
        res0 = C.load_json(os.path.join(out, "result.json"))[0]
        check("scaffold 落盘 partial", res0 and res0.get("status") == "partial")

        r = run_main(["calibrate"] + base)
        check("calibrate 退出码 0", r.returncode == 0, r.stderr.strip())
        cal = C.load_json(os.path.join(work, "calibration.json"))[0]
        check("标定面板数=3(含 1 个 merge)", cal and len(cal.get("panels", [])) == 3)
        ok_n = sum(1 for p in cal["panels"] if p.get("calibration_status") == "ok")
        check("全部标定 ok", ok_n == 3)
        check("含 merge 面板", any(p.get("kind") == "merge" for p in cal["panels"]))

        r = run_main(["render"] + base)
        check("render 退出码 0", r.returncode == 0, r.stderr.strip())
        svg_path = os.path.join(out, "figure.svg")
        check("SVG 生成", os.path.exists(svg_path))
        svg = open(svg_path, encoding="utf-8").read()
        check("SVG 含 panels 层", '<g id="panels"' in svg)
        check("SVG 含 scalebars 层", '<g id="scalebars"' in svg)
        check("SVG 含比例尺溯源属性", 'data-um-per-px="' in svg)

        # 比例尺诚信：抽查标定×像素 = 标注
        sc = C.validate_svg_scalebars(svg_path)
        check("比例尺诚信校验通过", len(sc) == 0, "; ".join(sc))

        # merge 面板真实合成（RGB）
        merge_png = os.path.join(out, "assets", "panel_merge_001.png")
        check("merge 面板 PNG 生成", os.path.exists(merge_png))
        if os.path.exists(merge_png):
            mr = C.png_decode(open(merge_png, "rb").read())
            check("merge 面板为 RGB 合成", mr and mr["mode"] == "RGB",
                  "mode=%s" % (mr or {}).get("mode"))

        r = run_main(["export", "--svg", svg_path] + base)
        check("export 退出码 0", r.returncode == 0, r.stderr.strip())

        r = run_main(["merge", "--result", os.path.join(out, "result.json"),
                      "--calibration", os.path.join(work, "calibration.json"),
                      "--evidence", os.path.join(work, "evidence_map.json"),
                      "--spec", os.path.join(work, "figure_spec.json"),
                      "--work", work])
        check("merge 退出码 0", r.returncode == 0, r.stderr.strip())

        r = run_main(["validate", "--result", os.path.join(out, "result.json"),
                      "--output-dir", out, "--work", work])
        errs = json.loads(r.stdout)["errors"]
        check("validate 无错误", r.returncode == 0 and not errs, "; ".join(errs))

        res = C.load_json(os.path.join(out, "result.json"))[0]
        for k in ("case_id", "status", "sources", "uncertainty", "change_log",
                  "evidence_map", "provenance"):
            check("result.json 含 %s" % k, k in res)
        check("case_id 正确", res.get("case_id") == "demo-fluo-001")
        check("provenance 覆盖比例尺", any(
            p.get("kind") == "scale_bar" for p in res.get("provenance", [])))
        ev_q = all(e.get("locator") and e.get("quote") for e in res.get("evidence_map", []))
        check("evidence_map 每条有 locator+quote", ev_q)

        # 重复运行一致性：render 两次 SVG 字节一致
        r1 = run_main(["render"] + base)
        b1 = open(svg_path, "rb").read()
        r2 = run_main(["render"] + base)
        b2 = open(svg_path, "rb").read()
        check("重复 render 结果一致", r1.returncode == r2.returncode == 0 and b1 == b2)
    finally:
        shutil.rmtree(tmp, ignore_errors=True)


def test_empty_input():
    print("[2] 空输入目录")
    tmp = tempfile.mkdtemp(prefix="fluo_empty_")
    try:
        inp = os.path.join(tmp, "input")
        out = os.path.join(tmp, "output")
        work = os.path.join(tmp, "work")
        os.makedirs(inp, exist_ok=True)
        r = run_main(["scaffold", "--input", inp, "--out", out, "--work", work])
        check("空输入 scaffold 退出码 0", r.returncode == 0, r.stderr.strip())
        res = C.load_json(os.path.join(out, "result.json"))[0]
        check("空输入落盘合法结果", res and res.get("status") in ("partial", "failed"))
        check("空输入记录缺口", any(u.get("item") == "case.json"
                                    for u in res.get("uncertainty", [])))
    finally:
        shutil.rmtree(tmp, ignore_errors=True)


def test_bad_json():
    print("[3] 坏 JSON")
    tmp = tempfile.mkdtemp(prefix="fluo_badjson_")
    try:
        inp = os.path.join(tmp, "input")
        out = os.path.join(tmp, "output")
        work = os.path.join(tmp, "work")
        os.makedirs(inp, exist_ok=True)
        with open(os.path.join(inp, "case.json"), "w", encoding="utf-8") as f:
            f.write("{ bad json !!!")
        r = run_main(["scaffold", "--input", inp, "--out", out, "--work", work])
        check("坏 JSON 不崩溃退出码 0", r.returncode == 0, r.stderr.strip())
        res = C.load_json(os.path.join(out, "result.json"))[0]
        check("坏 JSON 落盘结果", res and isinstance(res, dict))
    finally:
        shutil.rmtree(tmp, ignore_errors=True)


def main():
    print("selftest: 荧光显微组图与比例尺 Skill")
    r = run_main(["--help"])
    check("main.py --help 退出码 0", r.returncode == 0, r.stderr.strip())
    test_full_flow()
    test_empty_input()
    test_bad_json()
    if FAILURES:
        print("\nFAILED: %d 项 -> %s" % (len(FAILURES), "; ".join(FAILURES)))
        return 1
    print("\nALL PASS")
    return 0


if __name__ == "__main__":
    sys.exit(main())
