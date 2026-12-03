# -*- coding: utf-8 -*-
"""selftest.py — Skill 交付前自检（仅标准库）。

覆盖场景：
1. 正常输入：合成 case.json + task.md + 合成 PNG + 文本表格 → 运行 main.py，
   校验 result.json 合法性、契约字段、evidence_map、change_log。
2. 空输入目录 → status=insufficient_evidence，退出码 0。
3. 坏 JSON case.json → status=input_error，仍写合法 result.json。
4. 缺输入目录 → 不崩溃，写最小合法产物。
5. 校准（线性/对数）往返与残差计算。
6. evidence_map 校验器能捕获缺失 locator / 缺失逐字 quote。

退出码：0 全部通过；非 0 有失败项（并打印明细）。
"""

from __future__ import annotations

import json
import os
import struct
import subprocess
import sys
import tempfile
import zlib

HERE = os.path.dirname(os.path.abspath(__file__))
MAIN = os.path.join(HERE, "main.py")
sys.path.insert(0, HERE)

from chart_core import (  # noqa: E402
    Calibration, validate_evidence_map, load_png, find_axis_lines, find_ticks,
)

PASS = 0
FAIL = 0


def check(name: str, cond: bool, detail: str = "") -> None:
    global PASS, FAIL
    if cond:
        PASS += 1
        print(f"  ok   {name}")
    else:
        FAIL += 1
        print(f"  FAIL {name}  {detail}")


def make_png(path: str, w: int = 48, h: int = 48) -> None:
    """合成一个含底部暗色水平线的 RGB PNG，用于触发轴候选。"""
    line_y0 = max(1, int(h * 0.62))
    line_y1 = min(h - 1, line_y0 + 2)
    tick_x0 = max(1, int(w * 0.83))
    tick_x1 = min(w - 1, tick_x0 + 1)
    rows = bytearray()
    for y in range(h):
        rows.append(0)  # filter None
        for x in range(w):
            if line_y0 <= y <= line_y1:          # 暗色水平线
                rows += b"\x20\x20\x20"
            elif tick_x0 <= x <= tick_x1 and line_y0 - 10 <= y <= line_y0 + 4:  # 短竖线（刻度候选）
                rows += b"\x18\x18\x18"
            else:
                rows += b"\xf8\xf8\xf8"
    idat = zlib.compress(bytes(rows), 6)
    ihdr = struct.pack(">IIBBBBB", w, h, 8, 2, 0, 0, 0)

    def chunk(tag: bytes, data: bytes) -> bytes:
        return (struct.pack(">I", len(data)) + tag + data
                + struct.pack(">I", zlib.crc32(tag + data) & 0xFFFFFFFF))

    with open(path, "wb") as fh:
        fh.write(b"\x89PNG\r\n\x1a\n")
        fh.write(chunk(b"IHDR", ihdr))
        fh.write(chunk(b"IDAT", idat))
        fh.write(chunk(b"IEND", b""))


def make_case(root: str, case_json_text: str, with_image: bool = True,
              with_table: bool = True) -> None:
    os.makedirs(root, exist_ok=True)
    with open(os.path.join(root, "case.json"), "w", encoding="utf-8") as fh:
        fh.write(case_json_text)
    with open(os.path.join(root, "task.md"), "w", encoding="utf-8") as fh:
        fh.write("# 任务\n解析科研图表。\n")
    if with_image:
        make_png(os.path.join(root, "fig1.png"))
    if with_table:
        with open(os.path.join(root, "table1.csv"), "w", encoding="utf-8") as fh:
            fh.write("row,x,y\nA,1,2\nB,3,4\n")


CASE_OK = json.dumps({
    "case_id": "case-selftest-001",
    "output_contract": {
        "answer": None,
        "chart_elements": [],
        "curves": [],
        "units": {},
    },
}, ensure_ascii=False)


def run_main(args: list) -> subprocess.CompletedProcess:
    return subprocess.run(
        [sys.executable, "-B", MAIN] + args,
        capture_output=True, text=True, encoding="utf-8", errors="replace",
    )


def read_json(path: str):
    with open(path, "r", encoding="utf-8") as fh:
        return json.load(fh)


def test_normal(tmp: str) -> None:
    print("[1] 正常输入")
    case_dir = os.path.join(tmp, "normal")
    make_case(case_dir, CASE_OK)
    out = os.path.join(tmp, "out1")
    work = os.path.join(tmp, "work1")
    cp = run_main(["--input", case_dir, "--output", out, "--work", work])
    check("main.py 退出码 0", cp.returncode == 0, cp.stderr[-500:])
    r = read_json(os.path.join(out, "result.json"))
    check("case_id 正确", r.get("case_id") == "case-selftest-001")
    check("status 合法", r.get("status") in ("ok", "partial", "insufficient_evidence", "input_error"))
    check("契约字段回填", r.get("answer") is None and r.get("chart_elements") == [] and r.get("curves") == [])
    check("sources 存在", isinstance(r.get("sources"), list) and len(r.get("sources")) >= 2)
    check("uncertainty 三元组", set(r["uncertainty"]) == {"not_reported", "conflicts", "low_confidence"})
    check("change_log 有记录", isinstance(r.get("change_log"), list) and len(r["change_log"]) >= 1)
    check("evidence_map 存在", isinstance(r.get("evidence_map"), dict) and r["evidence_map"].get("schema"))
    st = read_json(os.path.join(out, "chart_structure.json"))
    check("structure 有图像登记", st["discovered"]["image_count"] == 1)
    check("结构含轴候选", len(st["images"][0].get("axis_candidates", [])) >= 1,
          str(st["images"][0].get("axis_candidates", [])[:2]))
    check("manifest 落盘", os.path.isfile(os.path.join(work, "manifest.json")))
    check("report.md 落盘", os.path.isfile(os.path.join(out, "report.md")))
    # verify 模式
    vp = run_main(["--verify", "--input", case_dir, "--output", out])
    check("verify 模式通过", vp.returncode == 0, vp.stdout + vp.stderr)


def test_empty(tmp: str) -> None:
    print("[2] 空输入目录")
    empty = os.path.join(tmp, "empty")
    os.makedirs(empty, exist_ok=True)
    out = os.path.join(tmp, "out2")
    cp = run_main(["--input", empty, "--output", out, "--work", os.path.join(tmp, "work2")])
    r = read_json(os.path.join(out, "result.json"))
    check("退出码 0", cp.returncode == 0, cp.stderr[-500:])
    check("status=insufficient_evidence", r.get("status") == "insufficient_evidence")
    check("缺口已记录", any("material" in x for x in r["uncertainty"]["not_reported"]))


def test_bad_json(tmp: str) -> None:
    print("[3] 坏 JSON case.json")
    case_dir = os.path.join(tmp, "badjson")
    make_case(case_dir, "{not valid json", with_image=True)
    out = os.path.join(tmp, "out3")
    cp = run_main(["--input", case_dir, "--output", out, "--work", os.path.join(tmp, "work3")])
    r = read_json(os.path.join(out, "result.json"))
    check("退出码 0（降级不崩溃）", cp.returncode == 0, cp.stderr[-500:])
    check("status=input_error", r.get("status") == "input_error")
    check("错误已记录", any("invalid" in (x or "") for x in r.get("errors", [])))


def test_missing_dir(tmp: str) -> None:
    print("[4] 缺输入目录")
    out = os.path.join(tmp, "out4")
    cp = run_main(["--input", os.path.join(tmp, "nope"), "--output", out,
                   "--work", os.path.join(tmp, "work4")])
    r = read_json(os.path.join(out, "result.json"))
    check("仍写最小合法产物", cp.returncode == 0 and r.get("status") == "insufficient_evidence")


def test_calibration() -> None:
    print("[5] 像素→数据坐标标定")
    cx = Calibration.fit("x", [0.0, 100.0, 200.0], [0.0, 10.0, 20.0])
    check("线性 x 标定", abs(cx.to_data(50.0) - 5.0) < 1e-9 and cx.max_residual < 1e-9)
    cl = Calibration.fit("y", [0.0, 100.0, 200.0], [1.0, 10.0, 100.0], scale="log")
    check("对数 y 标定", abs(cl.to_data(150.0) - 10 ** 1.5) < 1e-9)
    try:
        Calibration.fit("x", [0.0], [1.0])
        check("拒绝 <2 校准点", False, "应抛 ValueError")
    except ValueError:
        check("拒绝 <2 校准点", True)
    try:
        Calibration.fit("x", [0.0, 1.0], [0.0, 1.0], scale="log")
        check("拒绝非正对数数据", False, "应抛 ValueError")
    except ValueError:
        check("拒绝非正对数数据", True)


def test_evidence_validator() -> None:
    print("[6] evidence_map 校验")
    ok_map = {"schema": "1.0", "claims": [{
        "claim_id": "c1", "claim_type": "axis", "subject": "x", "statement": "x 轴",
        "strength": "direct_read", "status": "reported",
        "evidence": [{"locator": "fig1.axis.x", "quote": "Time (s)", "locator_type": "panel_region"}],
    }]}
    check("合法 evidence_map 通过", validate_evidence_map(ok_map) == [])
    bad_quote = {"schema": "1.0", "claims": [{
        "claim_id": "c2", "claim_type": "unit", "subject": "u", "statement": "单位",
        "strength": "direct_read", "status": "reported",
        "evidence": [{"locator": "fig1.axis.y", "quote": "  ", "locator_type": "panel_region"}],
    }]}
    problems = validate_evidence_map(bad_quote)
    check("捕获缺失逐字 quote", any("verbatim quote" in p for p in problems), str(problems))
    no_loc = {"schema": "1.0", "claims": [{
        "claim_id": "c3", "claim_type": "series", "subject": "s", "statement": "系列",
        "strength": "inferred", "status": "reported",
        "evidence": [{"quote": "Series A"}],
    }]}
    problems2 = validate_evidence_map(no_loc)
    check("捕获缺失 locator", any("locator" in p for p in problems2), str(problems2))


def test_png_roundtrip(tmp: str) -> None:
    print("[7] PNG 解码往返")
    p = os.path.join(tmp, "round.png")
    make_png(p, 20, 20)
    ras = load_png(p)
    check("PNG 尺寸", ras.width == 20 and ras.height == 20)
    line_y = int(ras.height * 0.62)
    check("暗线像素可读", ras.luminance(5, line_y) < 100,
          f"lum={ras.luminance(5, line_y)}")
    axes = find_axis_lines(ras)
    check("轴候选发现", len(axes) >= 1, str(axes[:2]))


def main() -> int:
    global PASS, FAIL
    tmp = tempfile.mkdtemp(prefix="sci_chart_selftest_")
    try:
        test_normal(tmp)
        test_empty(tmp)
        test_bad_json(tmp)
        test_missing_dir(tmp)
        test_calibration()
        test_evidence_validator()
        test_png_roundtrip(tmp)
    except Exception as exc:  # 单个用例异常不应吞掉全量结果
        import traceback
        traceback.print_exc()
        FAIL += 1
        print(f"  FAIL unexpected: {exc}")
    print(f"\nselftest: {PASS} passed, {FAIL} failed")
    return 1 if FAIL else 0


if __name__ == "__main__":
    sys.exit(main())
