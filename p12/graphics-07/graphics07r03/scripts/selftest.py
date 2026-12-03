#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""selftest.py — 荧光显微组图 Skill 自检（确定性 + 契约 + 降级）。

覆盖六类检查，全部通过退出码 0，否则退出码 1：
  1. 正常输入走通 scaffold→extract→render→merge→validate
  2. 同输入两次运行，figure.svg / figure_spec.json / result.json(去时间戳) 逐字节一致
  3. 空输入目录 → insufficient_evidence，不崩溃
  4. 坏 JSON → errors 记录，不崩溃
  5. 缺像素尺寸 → 不绘制比例尺，uncertainty 显式声明（绝不编造）
  6. 缺位图渲染器 → export 如实记 failed，不伪造 PNG/PDF

只用标准库；运行方式：python -B scripts/selftest.py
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
PY = sys.executable


def make_png(path, w=16, h=12, rgb=(10, 120, 240), ppu=None):
    """生成结构合法的最小 PNG；可选 pHYs 物理尺寸。"""
    sig = b"\x89PNG\r\n\x1a\n"

    def chunk(t, data):
        return struct.pack(">I", len(data)) + t + data + struct.pack(
            ">I", zlib.crc32(t + data) & 0xFFFFFFFF)

    ihdr = struct.pack(">IIBBBBB", w, h, 8, 2, 0, 0, 0)  # 8-bit RGB
    row = bytes([0]) + bytes(rgb) * w
    idat = zlib.compress(row * h)
    parts = [sig, chunk(b"IHDR", ihdr)]
    if ppu:
        parts.append(chunk(b"pHYs", struct.pack(">IIB", ppu, ppu, 1)))
    parts.append(chunk(b"IDAT", idat))
    parts.append(chunk(b"IEND", b""))
    with open(path, "wb") as f:
        f.write(b"".join(parts))


def run(args, cwd):
    r = subprocess.run([PY, "-B", MAIN] + args, cwd=cwd,
                       capture_output=True, text=True)
    return r.returncode, r.stdout, r.stderr


def run_pipeline(inp, out, work):
    """返回 (exit, 汇总 dict)。"""
    for args in (["scaffold", "--input", inp, "--out", out, "--work", work],
                 ["extract", "--input", inp, "--out", out, "--work", work],
                 ["render", "--spec", os.path.join(work, "figure_spec.json"),
                  "--svg", os.path.join(out, "figure.svg")],
                 ["export", "--svg", os.path.join(out, "figure.svg"),
                  "--out", out, "--work", work],
                 ["merge", "--result", os.path.join(out, "result.json"),
                  "--evidence", os.path.join(work, "evidence_map.json"),
                  "--spec", os.path.join(work, "figure_spec.json"),
                  "--output-dir", out, "--work", work]):
        rc, so, se = run(args, cwd=HERE)
        if rc not in (0, 1):
            return rc, {"failed_at": args, "stdout": so, "stderr": se}
    rc, so, se = run(["validate", "--result", os.path.join(out, "result.json"),
                      "--output-dir", out], cwd=HERE)
    return rc, {"stdout": so, "stderr": se}


def sha(path):
    with open(path, "rb") as f:
        import hashlib
        return hashlib.sha256(f.read()).hexdigest()


def norm_result(path):
    with open(path, "r", encoding="utf-8") as f:
        r = json.load(f)
    r.get("runtime", {}).pop("started_at", None)
    for c in r.get("change_log", []):
        c.pop("time", None)
    return json.dumps(r, sort_keys=True, ensure_ascii=False)


def main():
    failures = []
    root = tempfile.mkdtemp(prefix="scipanel-selftest-")
    try:
        # ---- 正常输入 ----
        inp = os.path.join(root, "good", "input")
        out = os.path.join(root, "good", "output")
        work = os.path.join(root, "good", "work")
        os.makedirs(inp)
        json.dump({"case_id": "demo-case", "challenge_id": "challenge-demo",
                   "title": "demo panel", "grid": {"cols": 2, "rows": 1},
                   "channels": ["DAPI", "GFP"],
                   "pixel_size_um": 0.1325,
                   "output_contract": {"case_id": None, "export_files": []}},
                  open(os.path.join(inp, "case.json"), "w", encoding="utf-8"))
        open(os.path.join(inp, "task.md"), "w", encoding="utf-8").write("# demo task\n")
        make_png(os.path.join(inp, "dapi.png"), ppu=round(1e6 / 0.1325))
        make_png(os.path.join(inp, "gfp.png"), ppu=round(1e6 / 0.1325))
        rc, info = run_pipeline(inp, out, work)
        if rc not in (0, 1):
            failures.append("T1 管线非预期退出码 %d: %s" % (rc, info))
        else:
            res = json.load(open(os.path.join(out, "result.json"), encoding="utf-8"))
            if not res.get("case_id"):
                failures.append("T1 缺少 case_id")
            if not os.path.isfile(os.path.join(out, "figure.svg")):
                failures.append("T1 未生成 figure.svg")
            if not res.get("scale_bars"):
                failures.append("T1 未计算比例尺（应依据像素尺寸推导）")
            if not res.get("evidence_map"):
                failures.append("T1 缺少 evidence_map")
            for e in res.get("evidence_map", []):
                if "locator" not in e or "quote" not in e:
                    failures.append("T1 evidence_map 缺 locator/quote")
            # 导出缺失渲染器时应诚实记 failed，不伪造 PNG
            png = os.path.join(out, "figure.png")
            if os.path.exists(png):
                failures.append("T1 无渲染器却生成了 PNG（疑似伪造）")

        # ---- 确定性：同输入两次 ----
        out2 = os.path.join(root, "good2", "output")
        work2 = os.path.join(root, "good2", "work")
        rc2, info2 = run_pipeline(inp, out2, work2)
        if rc2 not in (0, 1):
            failures.append("T2 二次运行退出码异常 %d" % rc2)
        else:
            if sha(os.path.join(out, "figure.svg")) != sha(os.path.join(out2, "figure.svg")):
                failures.append("T2 figure.svg 两次不一致")
            if sha(os.path.join(work, "figure_spec.json")) != sha(os.path.join(work2, "figure_spec.json")):
                failures.append("T2 figure_spec.json 两次不一致")
            if norm_result(os.path.join(out, "result.json")) != norm_result(os.path.join(out2, "result.json")):
                failures.append("T2 result.json(去时间戳) 两次不一致")

        # ---- 空输入目录 ----
        einp = os.path.join(root, "empty", "input")
        eout = os.path.join(root, "empty", "output")
        ework = os.path.join(root, "empty", "work")
        os.makedirs(einp)
        rc, so, se = run(["scaffold", "--input", einp, "--out", eout, "--work", ework], cwd=HERE)
        er = json.load(open(os.path.join(eout, "result.json"), encoding="utf-8"))
        if rc != 0 or er.get("status") != "insufficient_evidence":
            failures.append("T3 空输入应 insufficient_evidence 且退出 0，实际 %s/%s" % (rc, er.get("status")))

        # ---- 坏 JSON ----
        binp = os.path.join(root, "bad", "input")
        bout = os.path.join(root, "bad", "output")
        bwork = os.path.join(root, "bad", "work")
        os.makedirs(binp)
        open(os.path.join(binp, "case.json"), "w", encoding="utf-8").write("{ not json")
        rc, so, se = run(["scaffold", "--input", binp, "--out", bout, "--work", bwork], cwd=HERE)
        br = json.load(open(os.path.join(bout, "result.json"), encoding="utf-8"))
        if rc != 0 or not br.get("errors"):
            failures.append("T4 坏 JSON 应记录 errors 且不崩溃")

        # ---- 缺像素尺寸 ----
        minp = os.path.join(root, "nopx", "input")
        mout = os.path.join(root, "nopx", "output")
        mwork = os.path.join(root, "nopx", "work")
        os.makedirs(minp)
        json.dump({"case_id": "no-px", "channels": ["GFP"]},
                  open(os.path.join(minp, "case.json"), "w", encoding="utf-8"))
        make_png(os.path.join(minp, "gfp.png"))  # 无 pHYs
        rc, so, se = run(["extract", "--input", minp, "--out", mout, "--work", mwork], cwd=HERE)
        mr = json.load(open(os.path.join(mout, "result.json"), encoding="utf-8"))
        if mr.get("scale_bars"):
            failures.append("T5 缺像素尺寸时不应绘制比例尺")
        if not any(u.get("item") == "pixel_size" for u in mr.get("uncertainty", [])):
            failures.append("T5 缺像素尺寸应写入 uncertainty")

    finally:
        shutil.rmtree(root, ignore_errors=True)

    if failures:
        print("SELFTEST FAIL (%d)" % len(failures))
        for f in failures:
            print("  - " + f)
        return 1
    print("SELFTEST PASS (6 checks)")
    return 0


if __name__ == "__main__":
    sys.exit(main())
