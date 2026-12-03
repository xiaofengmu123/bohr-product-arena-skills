#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""selftest.py — 荧光显微组图与比例尺 Skill 的自检。

用法：从 Skill 根目录执行 `python -B scripts/selftest.py`；退出码 0 为通过。
覆盖：PNG 五类滤波器解码、RGB 编码回环、伪彩色/合并、比例尺物理量纲、
契约解析、scaffold→inspect→compose→check→render→validate→finalize 全链路，
以及空输入/坏 JSON 的诚实降级。
"""
import json
import os
import shutil
import struct
import sys
import tempfile
import zlib

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)
import pipeline as P  # noqa: E402

PASS = []
FAIL = []


def check(name, cond, detail=""):
    if cond:
        PASS.append(name)
    else:
        FAIL.append((name, detail))
        print("  FAIL %s: %s" % (name, detail))


def _paeth(a, b, c):
    p = a + b - c
    pa, pb, pc = abs(p - a), abs(p - b), abs(p - c)
    if pa <= pb and pa <= pc:
        return a
    return b if pb <= pc else c


def make_gray_png(path, w, h, pixels, ft=0):
    """生成指定滤波器类型的 8-bit 灰度 PNG（用于测解码器）。"""
    raw = bytearray()
    prev = bytearray(w)
    for row in pixels:
        raw.append(ft)
        line = bytearray(w)
        for x in range(w):
            v = row[x]
            a = row[x - 1] if x > 0 else 0
            b = prev[x]
            c = prev[x - 1] if x > 0 else 0
            if ft == 0:
                fv = v
            elif ft == 1:
                fv = v - a
            elif ft == 2:
                fv = v - b
            elif ft == 3:
                fv = v - ((a + b) >> 1)
            else:
                fv = v - _paeth(a, b, c)
            line[x] = fv & 0xFF
        raw += line
        prev = bytearray(row)
    comp = zlib.compress(bytes(raw), 6)
    ihdr = struct.pack(">IIBBBBB", w, h, 8, 0, 0, 0, 0)
    with open(path, "wb") as f:
        f.write(P.PNG_SIG + P._png_chunk(b"IHDR", ihdr)
                + P._png_chunk(b"IDAT", comp) + P._png_chunk(b"IEND", b""))


def test_png_filters(tmp):
    w, h = 6, 5
    base = [[(x * 37 + y * 11 + (x * y)) % 256 for x in range(w)] for y in range(h)]
    for ft in range(5):
        p = os.path.join(tmp, "g%d.png" % ft)
        make_gray_png(p, w, h, base, ft)
        dec, err = P.png_decode(p)
        check("png_filter_%d_decode" % ft, err is None and dec is not None,
              str(err))
        if dec is not None:
            ok = dec["mode"] == "L" and dec["pixels"] == base
            check("png_filter_%d_roundtrip" % ft, ok, "pixel mismatch")


def test_png_rgb_roundtrip(tmp):
    w, h = 5, 4
    px = [[((x * 53 + y * 29) % 256, (x * 7 + y * 61) % 256,
            (x * 97 + y * 13) % 256) for x in range(w)] for y in range(h)]
    p = os.path.join(tmp, "rgb.png")
    P.png_encode_rgb(p, w, h, px)
    dec, err = P.png_decode(p)
    check("png_rgb_decode", err is None and dec is not None, str(err))
    if dec is not None:
        check("png_rgb_roundtrip", dec["mode"] == "RGB" and dec["pixels"] == px,
              "RGB mismatch")


def test_color_merge():
    gray = [[0, 128, 255], [64, 200, 10]]
    ch1 = {"pixels": gray, "color": (255, 0, 0), "dmin": 0, "dmax": 255}
    ch2 = {"pixels": gray, "color": (0, 255, 0), "dmin": 0, "dmax": 255}
    out = P.merge_channels([ch1, ch2], 3, 2)
    check("merge_shape", len(out) == 2 and len(out[0]) == 3)
    # 128 归一化=128 → 各分量 128/255*255=128
    check("merge_value", out[0][1] == (128, 128, 0), str(out[0][1]))
    # 255 归一化=255 → 分量 255
    check("merge_saturate", out[0][2] == (255, 255, 0), str(out[0][2]))
    # 超过 255 会被裁剪
    ch3 = {"pixels": gray, "color": (255, 255, 255), "dmin": 0, "dmax": 255}
    out2 = P.merge_channels([ch1, ch3], 3, 2)
    check("merge_clamp", all(all(max(c) <= 255 for c in row) for row in out2))


def test_scale_math():
    length, bar, sf = P.compute_scale(800, 800, 0.1625, None)
    check("nice_length", length == 20, str(length))
    check("bar_px", abs(bar - 20 / 0.1625) < 0.01, str(bar))
    check("scale_factor", sf == 1.0, str(sf))
    # 缩放后比例尺要放大
    length2, bar2, sf2 = P.compute_scale(1600, 800, 0.1625, 100)
    check("scaled_bar", abs(sf2 - 2.0) < 1e-9 and abs(bar2 - 2 * 100 / 0.1625) < 0.01,
          "sf=%s bar=%s" % (sf2, bar2))
    # 缺像素尺寸 → 无法画
    l3, b3, s3 = P.compute_scale(800, 800, None, None)
    check("no_pixel_size", l3 is None and b3 is None and s3 is None)


def test_contract():
    names = P.resolve_contract_fields({"required": ["a", "b"], "properties": {"c": {}}})
    check("contract_dict", names == ["a", "b", "c"], str(names))
    names2 = P.resolve_contract_fields(["x", "y"])
    check("contract_list", names2 == ["x", "y"], str(names2))
    names3 = P.resolve_contract_fields([{"name": "m"}, "n"])
    check("contract_mixed", names3 == ["m", "n"], str(names3))
    sk = P.make_skeleton({"case_id": "c1", "case_keys": ["k"],
                          "output_contract": {"required": ["custom_field"]}})
    check("skeleton_custom", "custom_field" in sk and sk["custom_field"] is None)
    check("skeleton_status", sk["status"] == "partial")


def build_case(tmp):
    inp = os.path.join(tmp, "input")
    out = os.path.join(tmp, "output")
    work = os.path.join(tmp, "work")
    for d in (inp, out, work):
        os.makedirs(d, exist_ok=True)
    # 两张 40x40 灰度通道
    ch0 = [[(x * 3 + y) % 256 for x in range(40)] for y in range(40)]
    ch1 = [[(x + y * 3) % 256 for x in range(40)] for y in range(40)]
    make_gray_png(os.path.join(inp, "ch0.png"), 40, 40, ch0, 0)
    make_gray_png(os.path.join(inp, "ch1.png"), 40, 40, ch1, 4)
    case = {
        "case_id": "test-fluo",
        "pixel_size_um_per_px": 0.2,
        "task": "荧光显微组图与比例尺",
        "output_contract": {"required": ["figure_files"]},
    }
    with open(os.path.join(inp, "case.json"), "w", encoding="utf-8") as f:
        json.dump(case, f, ensure_ascii=False)
    with open(os.path.join(inp, "task.md"), "w", encoding="utf-8") as f:
        f.write("# 荧光显微组图与比例尺\n")
    return inp, out, work


def test_pipeline(tmp):
    inp, out, work = build_case(tmp)
    r0 = P.stage_scaffold(inp, out, work)
    check("scaffold_ok", r0["ok"] and r0["case_id"] == "test-fluo", str(r0))
    r1 = P.stage_inspect(inp, out, work)
    check("inspect_ok", r1["ok"] and len(r1["images"]) == 2, str(r1.get("degradations")))
    manifest = P.load_json(os.path.join(work, "image_manifest.json"))
    check("manifest_px_hint", manifest.get("pixel_size_um_per_px_hint") == 0.2)

    spec = {
        "case_id": "test-fluo",
        "canvas": {"cols": 3, "rows": 1, "panel_w_px": 80, "gap_px": 10,
                   "margin_px": 20, "bg": "#ffffff"},
        "pixel_size_um_per_px": 0.2,
        "scale_bar": {"length_um": 10, "color": "#ffffff", "thickness_px": 4,
                      "font_px": 16, "position": "bottom-right"},
        "channels": [
            {"id": "ch0", "name": "DAPI", "color": "#3f6bd8",
             "source": os.path.join(inp, "ch0.png")},
            {"id": "ch1", "name": "GFP", "color": "#3faf6b",
             "source": os.path.join(inp, "ch1.png")},
        ],
        "panels": [
            {"id": "p1", "label": "A", "kind": "channel", "channel": "ch0"},
            {"id": "p2", "label": "B", "kind": "channel", "channel": "ch1"},
            {"id": "p3", "label": "C", "kind": "merge", "channels": ["ch0", "ch1"]},
        ],
    }
    P.save_json(os.path.join(work, "figure_spec.json"), spec)
    chk = P.stage_check(os.path.join(work, "figure_spec.json"),
                        os.path.join(work, "image_manifest.json"))
    check("check_ok", chk["ok"] and len(chk["scale_map"]) == 3,
          str(chk.get("errors")))
    if chk["ok"]:
        bar = chk["scale_map"]["p1"]["bar_px"]
        check("check_bar_px", abs(bar - 10 / 0.2 * (80 / 40)) < 1e-6,
              "bar=%s (scale_factor 2 应得 100px)" % bar)

    comp = P.stage_compose(os.path.join(work, "figure_spec.json"),
                           os.path.join(work, "image_manifest.json"), out, work)
    check("compose_ok", comp["ok"] and len(comp["panels"]) == 3,
          str(comp.get("degradations")))
    panels_map = P.load_json(os.path.join(work, "panels_map.json"))
    check("panels_map", len(panels_map) == 3)

    svg = os.path.join(out, "figure.svg")
    rend = P.stage_render(os.path.join(work, "figure_spec.json"),
                          os.path.join(work, "image_manifest.json"),
                          os.path.join(work, "panels_map.json"),
                          os.path.join(work, "scale_map.json"), svg)
    check("render_ok", rend["ok"] and os.path.exists(svg), str(rend.get("errors")))
    inv = P.svg_inventory(svg)
    check("svg_scales", inv["ok"] and len(inv["scales"]) == 3, str(inv))

    # 组装 result.json 并 validate
    res = P.load_json(os.path.join(out, "result.json"))
    res["primary_outputs"] = [{"path": "figure.svg", "kind": "svg"}]
    res["editable_source_files"] = [{"path": "figure.svg", "kind": "svg",
                                     "layers": True, "editable_text": True}]
    res["export_files"] = []
    res["evidence_map"] = [{
        "id": "ev1", "claim_kind": "pixel_size", "claim": "0.2 µm/px",
        "source_ref": "case.json", "locator": {"file": "case.json", "anchor": "field"},
        "quote": "\"pixel_size_um_per_px\": 0.2", "status": "confirmed",
        "basis": "text", "maps_to": ["scale"],
    }]
    P.save_json(os.path.join(out, "result.json"), res)
    issues, warns = P.validate_result(os.path.join(out, "result.json"), out)
    check("validate_pass", not issues, str(issues))

    fin = P.merge_result(os.path.join(out, "result.json"),
                         os.path.join(work, "inspect_evidence.json"),
                         os.path.join(work, "figure_spec.json"), work)
    check("finalize_complete", fin["status"] == "complete", fin["status"])
    check("finalize_evidence", len(fin["evidence_map"]) >= 1)
    check("contract_backfill", "figure_files" in fin)


def test_degrade(tmp):
    inp = os.path.join(tmp, "empty_in")
    out = os.path.join(tmp, "empty_out")
    work = os.path.join(tmp, "empty_work")
    os.makedirs(inp, exist_ok=True)
    r = P.stage_scaffold(inp, out, work)
    res = P.load_json(os.path.join(out, "result.json"))
    check("empty_status", res["status"] in ("insufficient_evidence", "partial"),
          res["status"])
    check("empty_uncertainty", bool(res.get("uncertainty")))
    # 坏 JSON
    bad = os.path.join(tmp, "bad_in")
    os.makedirs(bad, exist_ok=True)
    with open(os.path.join(bad, "case.json"), "w", encoding="utf-8") as f:
        f.write("{not json")
    r2 = P.stage_scaffold(bad, os.path.join(tmp, "bad_out"),
                          os.path.join(tmp, "bad_work"))
    check("bad_json_no_crash", r2["ok"] is True, str(r2))


def main():
    tmp = tempfile.mkdtemp(prefix="fluo_selftest_")
    try:
        test_png_filters(tmp)
        test_png_rgb_roundtrip(tmp)
        test_color_merge()
        test_scale_math()
        test_contract()
        test_pipeline(tmp)
        test_degrade(tmp)
    finally:
        shutil.rmtree(tmp, ignore_errors=True)
    print("PASS %d / %d" % (len(PASS), len(PASS) + len(FAIL)))
    if FAIL:
        print("FAILURES:")
        for name, detail in FAIL:
            print("  - %s: %s" % (name, detail))
        return 1
    return 0


if __name__ == "__main__":
    sys.exit(main())
