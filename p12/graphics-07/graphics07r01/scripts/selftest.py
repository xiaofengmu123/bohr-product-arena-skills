#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""selftest.py — 交付前自检（退出码 0 为通过）。

只用标准库。合成两个灰度通道图像 + case.json，跑通
scaffold -> extract -> render -> merge -> validate 全流程，并覆盖
空输入目录与坏 JSON 两种降级场景。不依赖 PIL/numpy/外部渲染器。
"""
import contextlib
import io
import json
import os
import shutil
import sys
import tempfile

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)

import core_impl as C  # noqa: E402
import main as M  # noqa: E402

FAILS = []


def check(name, cond, detail=""):
    if cond:
        print("  [ok] %s" % name)
    else:
        print("  [FAIL] %s %s" % (name, detail))
        FAILS.append(name)


def make_gray(w, h, fn):
    """合成一个灰度图：中心圆形 + 若干小斑点。"""
    buf = bytearray(w * h)
    for y in range(h):
        for x in range(w):
            v = 0
            if (x - w // 2) ** 2 + (y - h // 2) ** 2 < (w // 4) ** 2:
                v = 240
            # 小斑点
            if (x - w // 4) % 25 < 4 and (y - h // 4) % 25 < 4:
                v = max(v, 200)
            buf[y * w + x] = v
    with open(fn, "wb") as f:
        f.write(C.encode_gray_png(w, h, bytes(buf)))


def run_case(root):
    inp = os.path.join(root, "input")
    out = os.path.join(root, "output")
    wk = os.path.join(root, "work")
    os.makedirs(inp)
    os.makedirs(out)
    os.makedirs(wk)
    make_gray(160, 120, os.path.join(inp, "dapi.png"))
    make_gray(160, 120, os.path.join(inp, "gfp.png"))
    case = {
        "case_id": "case-selftest-001",
        "output_contract": {"case_id": "case-selftest-001", "figure_files": [],
                            "scale_bar_um": None, "keep_me": "contract-preserved"},
        "materials": {
            "um_per_px": 0.25,
            "channels": [
                {"name": "DAPI", "color": "#00BFFF", "path": "dapi.png"},
                {"name": "GFP", "color": "#00FF00", "path": "gfp.png"},
            ],
        },
    }
    with open(os.path.join(inp, "case.json"), "w", encoding="utf-8") as f:
        json.dump(case, f, ensure_ascii=False, indent=2)
    with open(os.path.join(inp, "task.md"), "w", encoding="utf-8") as f:
        f.write("# 荧光显微组图与比例尺\n")
    common = ["--input", inp, "--out", out, "--work", wk]

    def run(args):
        with contextlib.redirect_stdout(io.StringIO()):
            return M.main(args)

    assert run(["scaffold"] + common) == 0
    assert run(["extract"] + common) == 0
    spec_path = os.path.join(wk, "figure_spec.json")
    svg_path = os.path.join(out, "figure.svg")
    png_path = os.path.join(out, "figure.png")
    assert run(["render", "--spec", spec_path, "--svg", svg_path,
                "--png", png_path]) == 0
    assert run(["merge", "--result", os.path.join(out, "result.json"),
                "--evidence", os.path.join(wk, "evidence_map.json"),
                "--spec", spec_path, "--work", wk]) == 0
    rc = run(["validate", "--result", os.path.join(out, "result.json"),
              "--output-dir", out])
    assert rc == 0, "validate 应退出 0"
    return inp, out, wk, spec_path


def main():
    print("selftest: 荧光显微组图与比例尺")
    root = tempfile.mkdtemp(prefix="dsh-fm-")

    print("[1] 完整流程")
    inp, out, wk, spec_path = run_case(os.path.join(root, "full"))
    res, _n = C.load_json(os.path.join(out, "result.json"))
    check("result.json 存在且为对象", isinstance(res, dict))
    check("case_id 正确", res.get("case_id") == "case-selftest-001")
    check("status=complete", res.get("status") == "complete")
    check("输出契约字段原样保留", res.get("keep_me") == "contract-preserved")
    check("evidence_map 非空", len(res.get("evidence_map", [])) > 0)
    for ev in res.get("evidence_map", []):
        check("证据 %s 含 locator" % ev.get("id"), bool(ev.get("locator")))
        check("证据 %s 含 quote" % ev.get("id"), "quote" in ev)
        break
    svg = os.path.join(out, "figure.svg")
    png = os.path.join(out, "figure.png")
    check("figure.svg 存在", os.path.exists(svg))
    check("figure.png 存在", os.path.exists(png))
    if os.path.exists(png):
        img = C.read_png(png)
        check("figure.png 可解码 %d×%d" % (img.width, img.height),
              img.width > 0 and img.height > 0)
    if os.path.exists(svg):
        txt = open(svg, encoding="utf-8").read()
        check("SVG 含标尺线", "<line" in txt)
        check("SVG 含微米符号", "µm" in txt or "&#181;m" in txt)
    spec, _n = C.load_json(spec_path)
    panels = spec.get("panels", [])
    merged = next((p for p in panels if p.get("merged")), None)
    check("有合并面板", merged is not None)
    if merged and merged.get("scale_bar"):
        sb = merged["scale_bar"]
        check("标尺 1-2-5 取整", sb["um"] in (1, 2, 5, 10, 20, 50, 100, 200, 500))

    print("[2] 空输入目录")
    empty = os.path.join(root, "empty")
    os.makedirs(empty)
    eout = os.path.join(root, "empty_out")
    ewk = os.path.join(root, "empty_work")
    with contextlib.redirect_stdout(io.StringIO()):
        rc = M.main(["scaffold", "--input", empty, "--out", eout, "--work", ewk])
    check("空输入 scaffold 退出 0", rc == 0)
    eres, _n = C.load_json(os.path.join(eout, "result.json"))
    check("空输入 result.json 存在", isinstance(eres, dict))
    check("空输入 status 诚实", eres.get("status") in ("partial", "failed"))

    print("[3] 坏 JSON 不崩溃")
    bad = os.path.join(root, "bad")
    os.makedirs(bad)
    with open(os.path.join(bad, "case.json"), "w", encoding="utf-8") as f:
        f.write("{ not valid json ,,")
    bout = os.path.join(root, "bad_out")
    bwk = os.path.join(root, "bad_work")
    with contextlib.redirect_stdout(io.StringIO()):
        rc = M.main(["extract", "--input", bad, "--out", bout, "--work", bwk])
    check("坏 JSON extract 退出 0（降级不崩溃）", rc == 0)

    shutil.rmtree(root, ignore_errors=True)
    if FAILS:
        print("\nselftest FAILED: %d 项" % len(FAILS))
        return 1
    print("\nselftest PASSED")
    return 0


if __name__ == "__main__":
    sys.exit(main())
