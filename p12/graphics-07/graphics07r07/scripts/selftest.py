#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""selftest.py — 荧光显微组图 Skill 自检。

覆盖：help 退出、空输入、坏 JSON、超大文件、缺输入目录、合法演示案例全链路。
只依赖标准库；直接调用 core_impl，避免 subprocess 管道在受限环境下失效。
退出码 0 为通过，1 为失败。
"""
import json
import os
import shutil
import struct
import sys
import tempfile
import traceback
import zlib

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)

import core_impl as C  # noqa: E402
import main as M  # noqa: E402

PASSED = []


def make_png(path, width, height, rgb=(40, 40, 40), pixels_per_meter=None):
    def chunk(ctype, data):
        return (struct.pack(">I", len(data)) + ctype + data +
                struct.pack(">I", zlib.crc32(ctype + data) & 0xFFFFFFFF))
    sig = b"\x89PNG\r\n\x1a\n"
    ihdr = struct.pack(">IIBBBBB", width, height, 8, 2, 0, 0, 0)
    row = b"\x00" + bytes(rgb) * width
    body = sig + chunk(b"IHDR", ihdr)
    if pixels_per_meter:
        body += chunk(b"pHYs",
                      struct.pack(">IIB", pixels_per_meter,
                                  pixels_per_meter, 1))
    body += chunk(b"IDAT", zlib.compress(row * height))
    body += chunk(b"IEND", b"")
    with open(path, "wb") as fh:
        fh.write(body)


def run(name, fn):
    try:
        fn()
        PASSED.append(name)
        print("PASS  %s" % name)
        return True
    except Exception as exc:
        print("FAIL  %s -> %s" % (name, exc))
        traceback.print_exc()
        return False


def write(path, text):
    os.makedirs(os.path.dirname(path), exist_ok=True)
    with open(path, "w", encoding="utf-8") as fh:
        fh.write(text)


def main():
    ok = True
    tmp = tempfile.mkdtemp(prefix="sci_fig_selftest_")

    def t_help():
        assert M.main([]) == 0, "无子命令应打印帮助并退出 0"

    def t_empty_input():
        empty = os.path.join(tmp, "empty")
        os.makedirs(empty)
        out = os.path.join(tmp, "out_empty")
        work = os.path.join(tmp, "work_empty")
        res = C.run_scaffold(empty, out, work)
        r = C.load_json(os.path.join(out, "result.json"))
        assert r["status"] == "partial"
        assert r["case_id"] == "unknown"
        assert r["uncertainty"], "空输入应记录 uncertainty"

    def t_bad_json():
        bad = os.path.join(tmp, "badjson")
        write(os.path.join(bad, "case.json"), "{ not valid json")
        write(os.path.join(bad, "task.md"), "# 坏案例\n")
        out = os.path.join(tmp, "out_bad")
        work = os.path.join(tmp, "work_bad")
        C.run_scaffold(bad, out, work)
        C.run_extract(bad, out, work)
        r = C.load_json(os.path.join(out, "result.json"))
        assert r["case_id"] == "unknown"
        assert isinstance(r.get("errors"), list) or \
            isinstance(r.get("uncertainty"), list)

    def t_oversized():
        old = os.environ.get("FIG_MAX_FILE_BYTES")
        os.environ["FIG_MAX_FILE_BYTES"] = "1024"
        try:
            big = os.path.join(tmp, "big")
            os.makedirs(big)
            with open(os.path.join(big, "huge.png"), "wb") as fh:
                fh.write(b"\x00" * 5000)
            write(os.path.join(big, "case.json"),
                  json.dumps({"case_id": "big_case"}))
            out = os.path.join(tmp, "out_big")
            work = os.path.join(tmp, "work_big")
            C.run_scaffold(big, out, work)
            report = C.run_extract(big, out, work)
            assert report["images"] == 0, "超大文件应被跳过"
            r = C.load_json(os.path.join(out, "result.json"))
            assert r.get("degradations"), "超大文件跳过应记录 degradation"
        finally:
            if old is None:
                os.environ.pop("FIG_MAX_FILE_BYTES", None)
            else:
                os.environ["FIG_MAX_FILE_BYTES"] = old

    def t_missing_input():
        out = os.path.join(tmp, "out_missing")
        work = os.path.join(tmp, "work_missing")
        res = C.run_scaffold(os.path.join(tmp, "does_not_exist"), out, work)
        assert res["case_id"] == "unknown"

    def t_demo_pipeline():
        demo = os.path.join(tmp, "demo", "input")
        os.makedirs(demo)
        # 0.2 um/px => 5,000,000 px per meter
        make_png(os.path.join(demo, "cell1.png"), 256, 256, (20, 40, 200),
                 pixels_per_meter=5000000)
        write(os.path.join(demo, "meta.json"), json.dumps({
            "samples": {
                "cell1.png": {
                    "pixel_size_um": 0.2,
                    "scale_bar_um": 10,
                    "channel": "DAPI",
                }
            }
        }))
        write(os.path.join(demo, "case.json"), json.dumps({
            "case_id": "demo-fluo-001",
            "output_contract": {
                "case_id": None, "editable_source_files": [],
                "export_files": [], "provenance": [], "status": None,
                "sources": [], "uncertainty": [], "change_log": [],
            }
        }))
        write(os.path.join(demo, "task.md"),
              "# 荧光显微组图与比例尺\n演示案例\n")
        out = os.path.join(tmp, "demo", "output")
        work = os.path.join(tmp, "demo", "work")
        C.run_scaffold(demo, out, work)
        report = C.run_extract(demo, out, work)
        assert report["images"] == 1
        spec_path = os.path.join(work, "figure_spec.json")
        svg_path = os.path.join(out, "figure.svg")
        inv = C.run_render(spec_path, svg_path)
        assert inv.get("parse_ok"), "SVG 应可解析"
        C.run_export(svg_path, out, work)
        res = C.run_merge(os.path.join(out, "result.json"),
                          os.path.join(work, "evidence_map.json"),
                          spec_path, out, work)
        assert res["evidence_map"], "应有证据映射"
        assert res["scale_bars"], "应有比例尺记录"
        bar = res["scale_bars"][0]
        assert bar["scale_bar_um"] == 10, "显式 scale_bar_um 应被采用"
        assert abs(bar["scale_bar_px"] - 50.0) < 1e-6, \
            "10um / 0.2um每像素 = 50px"
        issues, _warns = C.run_validate(os.path.join(out, "result.json"), out)
        assert not issues, "validate 应无 error: %s" % issues
        assert res["status"] in ("complete", "partial")

    def t_repeat_determinism():
        demo = os.path.join(tmp, "demo", "input")
        work = os.path.join(tmp, "demo", "work")
        svg1 = os.path.join(tmp, "demo", "output", "figure.svg")
        svg2 = os.path.join(tmp, "demo", "output", "figure2.svg")
        C.run_render(os.path.join(work, "figure_spec.json"), svg2)
        a = C.read_text_file(svg1)
        b = C.read_text_file(svg2)
        assert a == b, "同一 spec 两次渲染应逐字节一致"

    ok &= run("help-exit0", t_help)
    ok &= run("empty-input", t_empty_input)
    ok &= run("bad-json", t_bad_json)
    ok &= run("oversized-file", t_oversized)
    ok &= run("missing-input-dir", t_missing_input)
    ok &= run("demo-pipeline", t_demo_pipeline)
    ok &= run("repeat-determinism", t_repeat_determinism)

    shutil.rmtree(tmp, ignore_errors=True)
    print("RESULT %s  (%d/%d)" % ("PASS" if ok else "FAIL",
                                  len(PASSED), 7))
    return 0 if ok else 1


if __name__ == "__main__":
    sys.exit(main())
