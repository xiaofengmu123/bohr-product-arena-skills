#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""selftest.py — 荧光显微组图 Skill 自检（退出码 0 为通过）。

覆盖三类场景：
  1. 正常案例：case.json(含 output_contract) + 元数据 + 两张小图，全流程跑通；
  2. 空输入目录：仍产出合法 insufficient_evidence 结果；
  3. 坏 JSON：捕获并记录 degradation，进程不崩溃。

仅用标准库。可用 `python -B scripts/selftest.py` 运行。
"""
import json
import os
import shutil
import struct
import subprocess
import sys
import tempfile
import zlib
import xml.etree.ElementTree as ET

for _stream in (sys.stdout, sys.stderr):
    if hasattr(_stream, "reconfigure"):
        try:
            _stream.reconfigure(encoding="utf-8", errors="replace")
        except (ValueError, OSError):
            pass

HERE = os.path.dirname(os.path.abspath(__file__))
ROOT = os.path.dirname(HERE)
MAIN = os.path.join(HERE, "main.py")
PY = sys.executable


def make_png(path, w=64, h=64, rgb=(30, 120, 200)):
    """用 zlib/struct 生成一张纯色小 PNG（标准库，无 PIL 依赖）。"""
    def chunk(tag, data):
        c = tag + data
        return struct.pack(">I", len(data)) + c + struct.pack(">I", zlib.crc32(c) & 0xffffffff)
    sig = b"\x89PNG\r\n\x1a\n"
    ihdr = struct.pack(">IIBBBBB", w, h, 8, 2, 0, 0, 0)
    row = b"\x00" + bytes(rgb) * w
    idat = zlib.compress(row * h, 9)
    with open(path, "wb") as f:
        f.write(sig + chunk(b"IHDR", ihdr) + chunk(b"IDAT", idat) + chunk(b"IEND", b""))


def run(args, cwd=None):
    r = subprocess.run([PY, "-B", MAIN] + args, capture_output=True, text=True,
                       cwd=cwd or ROOT, timeout=180)
    return r.returncode, r.stdout, r.stderr


def make_demo_input(root):
    os.makedirs(root, exist_ok=True)
    case = {
        "case_id": "demo-micro-panel",
        "task": "fluorescence microscopy panel with scale bars",
        "output_contract": {
            "case_id": {"type": "string", "required": True},
            "status": {"type": "string", "required": True},
            "primary_outputs": {"type": "array", "required": True},
            "editable_source_files": {"type": "array", "required": True},
            "export_files": {"type": "array", "required": True},
            "provenance": {"type": "array"},
            "sources": {"type": "array"},
            "uncertainty": {"type": "array"},
            "change_log": {"type": "array"},
            "custom_field_not_in_semantics": {"type": "string"},
        },
        "materials": ["images/dapi.png", "images/merge.png", "images/meta.json"],
    }
    with open(os.path.join(root, "case.json"), "w", encoding="utf-8") as f:
        json.dump(case, f, ensure_ascii=False, indent=2)
    with open(os.path.join(root, "task.md"), "w", encoding="utf-8") as f:
        f.write("# 荧光显微组图与比例尺\n\n固定题面：荧光显微组图与比例尺\n")
    os.makedirs(os.path.join(root, "images"), exist_ok=True)
    make_png(os.path.join(root, "images", "dapi.png"), rgb=(20, 40, 200))
    make_png(os.path.join(root, "images", "merge.png"), rgb=(140, 20, 180))
    meta = {
        "pixel_size_um": 0.21,
        "channels": [
            {"name": "DAPI", "color": "#1f6fd6", "file": "dapi.png"},
            {"name": "Merge", "color": "#9b26b6", "file": "merge.png"},
        ],
    }
    with open(os.path.join(root, "images", "meta.json"), "w", encoding="utf-8") as f:
        json.dump(meta, f, ensure_ascii=False, indent=2)
    return root


def check_result(path, expect_case_id="demo-micro-panel"):
    with open(path, encoding="utf-8") as f:
        res = json.load(f)
    assert isinstance(res, dict), "result.json 不是对象"
    for k in ("case_id", "status", "sources", "uncertainty", "change_log"):
        assert k in res, "缺少簿记字段 %s" % k
    for k in ("case_id", "status", "primary_outputs", "editable_source_files",
              "export_files", "provenance", "sources", "uncertainty", "change_log",
              "custom_field_not_in_semantics"):
        assert k in res, "契约字段缺失 %s" % k
    assert res["case_id"] == expect_case_id, "case_id 不一致"
    assert res["status"] in ("complete", "partial", "failed",
                             "insufficient_evidence", "input_error", "ok"), "status 非法"
    assert isinstance(res["change_log"], list) and res["change_log"], "change_log 为空"
    return res


def main():
    failures = []
    base = tempfile.mkdtemp(prefix="scimicro_selftest_")
    try:
        # --- 场景 1：正常案例 ---
        demo_in = os.path.join(base, "input")
        demo_out = os.path.join(base, "output")
        demo_work = os.path.join(base, "work")
        make_demo_input(demo_in)
        rc, so, se = run(["pipeline", "--input", demo_in, "--case",
                          os.path.join(demo_in, "case.json"),
                          "--out", demo_out, "--work", demo_work])
        assert rc == 0, "pipeline 退出码非 0: %s\n%s" % (rc, se)
        res = check_result(os.path.join(demo_out, "result.json"))
        svg = os.path.join(demo_out, "figure.svg")
        assert os.path.exists(svg), "缺少 figure.svg"
        ET.parse(svg)  # SVG 必须可解析
        # 面板与比例尺覆盖
        ns = {"s": "http://www.w3.org/2000/svg"}
        root = ET.parse(svg).getroot()
        panels = root.findall(".//s:g[@data-kind='panel']", ns)
        bars = root.findall(".//s:g[@data-kind='scale-bar']", ns)
        assert len(panels) >= 2, "面板数不足"
        assert len(bars) >= 1, "未绘制比例尺（元数据给了 pixel_size_um）"
        print("[PASS] 正常案例：panels=%d, scale_bars=%d, status=%s"
              % (len(panels), len(bars), res["status"]))

        # --- 场景 2：空输入目录 ---
        empty_in = os.path.join(base, "empty_in")
        empty_out = os.path.join(base, "empty_out")
        empty_work = os.path.join(base, "empty_work")
        os.makedirs(empty_in, exist_ok=True)
        rc2, _so, _se = run(["pipeline", "--input", empty_in,
                             "--out", empty_out, "--work", empty_work])
        assert rc2 == 0, "空输入 pipeline 退出码非 0"
        with open(os.path.join(empty_out, "result.json"), encoding="utf-8") as f:
            r2 = json.load(f)
        assert r2.get("status") in ("partial", "insufficient_evidence", "input_error"), \
            "空输入应如实降级"
        assert r2.get("case_id") == "unknown", "空输入 case_id 应为 unknown"
        print("[PASS] 空输入目录：status=%s" % r2["status"])

        # --- 场景 3：坏 JSON ---
        bad_in = os.path.join(base, "bad_in")
        bad_out = os.path.join(base, "bad_out")
        bad_work = os.path.join(base, "bad_work")
        os.makedirs(bad_in, exist_ok=True)
        with open(os.path.join(bad_in, "case.json"), "w", encoding="utf-8") as f:
            f.write("{ this is not json ")
        rc3, _so, _se = run(["scaffold", "--input", bad_in, "--case",
                             os.path.join(bad_in, "case.json"),
                             "--out", bad_out, "--work", bad_work])
        assert rc3 == 0, "坏 JSON scaffold 应退出 0"
        with open(os.path.join(bad_out, "result.json"), encoding="utf-8") as f:
            r3 = json.load(f)
        assert r3.get("case_id") == "unknown", "坏 JSON 应回退 unknown"
        print("[PASS] 坏 JSON：不崩溃，case_id=unknown")

        # --- 场景 4：重复运行一致（确定性）---
        run(["pipeline", "--input", demo_in, "--case",
             os.path.join(demo_in, "case.json"),
             "--out", demo_out, "--work", demo_work])
        with open(os.path.join(demo_out, "result.json"), encoding="utf-8") as f:
            res2 = json.load(f)
        assert res2["case_id"] == res["case_id"], "重复运行 case_id 不一致"
        print("[PASS] 重复运行：确定性 ok")

        print("\nSELFTEST OK")
        return 0
    except AssertionError as e:
        print("[FAIL] %s" % e)
        return 1
    finally:
        shutil.rmtree(base, ignore_errors=True)


if __name__ == "__main__":
    sys.exit(main())
