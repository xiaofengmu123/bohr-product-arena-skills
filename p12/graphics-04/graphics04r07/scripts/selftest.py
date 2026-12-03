#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""selftest.py — 鲁棒性自检：覆盖空输入、坏 JSON、坏编码、缺参数、超大文件、
正常 SVG 全流程。全部场景都必须退出 0 且产出合法 result.json。

运行：python -B scripts/selftest.py （从 Skill 根目录）
退出码 0 = 全部通过；非 0 = 有断言失败（打印具体场景与原因）。
"""
import json
import os
import shutil
import subprocess
import sys
import tempfile

HERE = os.path.dirname(os.path.abspath(__file__))
ROOT = os.path.dirname(HERE)
MAIN = os.path.join(HERE, "main.py")
PY = sys.executable or "python"

RESULTS = []


def check(name, cond, detail=""):
    RESULTS.append((name, bool(cond), detail))
    if not cond:
        print("[FAIL] %s  %s" % (name, detail))
    else:
        print("[ ok ] %s" % name)


def run(args, cwd=ROOT):
    p = subprocess.run([PY, "-B", MAIN] + args, cwd=cwd,
                       stdout=subprocess.PIPE, stderr=subprocess.PIPE,
                       timeout=300, encoding="utf-8", errors="replace")
    return p.returncode, p.stdout, p.stderr


def read_result(out_dir):
    p = os.path.join(out_dir, "result.json")
    if not os.path.exists(p):
        return None
    with open(p, "r", encoding="utf-8") as f:
        return json.load(f)


def make_svg(path, texts=("温度 (C)", "CO2 浓度", "对照 Control")):
    lines = ['<?xml version="1.0" encoding="UTF-8"?>',
             '<svg xmlns="http://www.w3.org/2000/svg" width="800" height="600" viewBox="0 0 800 600">',
             '<g id="layer-figure"><rect x="10" y="10" width="200" height="80" fill="#eee"/></g>',
             '<g id="layer-text" font-family="sans-serif" font-size="16">']
    for i, t in enumerate(texts):
        lines.append('<text id="t%d" x="20" y="%d">%s</text>' % (i + 1, 40 + i * 40, t))
    lines += ['</g>', '</svg>']
    with open(path, "w", encoding="utf-8") as f:
        f.write("\n".join(lines))


def scenario_empty_dir():
    d = tempfile.mkdtemp(prefix="st_empty_")
    inp = os.path.join(d, "input"); out = os.path.join(d, "output"); work = os.path.join(d, "work")
    os.makedirs(inp)
    rc, so, se = run(["scaffold", "--input", inp, "--out", out, "--work", work])
    r = read_result(out)
    check("空输入目录: 退出码 0", rc == 0, "rc=%d" % rc)
    check("空输入目录: result.json 存在且可解析", isinstance(r, dict))
    check("空输入目录: case_id=unknown", r and r.get("case_id") == "unknown")
    check("空输入目录: status 合法", r and r.get("status") in ("partial", "input_error", "insufficient_evidence", "failed"))
    check("空输入目录: uncertainty 说明", r and any(u.get("item") for u in (r.get("uncertainty") or [])))
    shutil.rmtree(d, ignore_errors=True)


def scenario_bad_json():
    d = tempfile.mkdtemp(prefix="st_badjson_")
    inp = os.path.join(d, "input"); out = os.path.join(d, "output"); work = os.path.join(d, "work")
    os.makedirs(inp)
    with open(os.path.join(inp, "case.json"), "w", encoding="utf-8") as f:
        f.write('{"case_id": "C1", "output_contract": {"editable_source": ')
    rc, so, se = run(["scaffold", "--input", inp, "--out", out, "--work", work])
    r = read_result(out)
    check("坏 JSON: 退出码 0", rc == 0, "rc=%d" % rc)
    check("坏 JSON: result.json 合法", isinstance(r, dict))
    check("坏 JSON: 有 case_id 字段", r and "case_id" in r)
    check("坏 JSON: 使用默认契约", r and r.get("case_id") == "unknown")
    shutil.rmtree(d, ignore_errors=True)


def scenario_bad_encoding():
    d = tempfile.mkdtemp(prefix="st_badenc_")
    inp = os.path.join(d, "input"); out = os.path.join(d, "output"); work = os.path.join(d, "work")
    os.makedirs(inp)
    # GBK 编码的 case.json（BOM 无关），内容含中文
    payload = '{"case_id":"G04-中文","output_contract":{"editable_source":null,"export_artifact":null}}'
    with open(os.path.join(inp, "case.json"), "wb") as f:
        f.write(payload.encode("gb18030"))
    rc, so, se = run(["scaffold", "--input", inp, "--out", out, "--work", work])
    r = read_result(out)
    check("坏编码: 退出码 0", rc == 0, "rc=%d" % rc)
    check("坏编码: case_id 提取", r and r.get("case_id") == "G04-中文")
    check("坏编码: 契约键回填", r and "editable_source" in r and "export_artifact" in r)
    shutil.rmtree(d, ignore_errors=True)


def scenario_oversized():
    d = tempfile.mkdtemp(prefix="st_oversz_")
    inp = os.path.join(d, "input"); out = os.path.join(d, "output"); work = os.path.join(d, "work")
    os.makedirs(inp)
    with open(os.path.join(inp, "case.json"), "w", encoding="utf-8") as f:
        f.write('{"case_id":"C3"}')
    big = os.path.join(inp, "big.svg")
    with open(big, "wb") as f:
        f.write(b"<svg>" + b"x" * (17 * 1024 * 1024) + b"</svg>")
    rc, so, se = run(["scaffold", "--input", inp, "--out", out, "--work", work])
    r = read_result(out)
    check("超大文件: 退出码 0", rc == 0, "rc=%d" % rc)
    check("超大文件: 记录 degradation", r and any(d.get("item") == "big.svg" for d in (r.get("degradations") or [])))
    check("超大文件: 不崩溃且 result.json 合法", isinstance(r, dict))
    shutil.rmtree(d, ignore_errors=True)


def scenario_normal_svg():
    d = tempfile.mkdtemp(prefix="st_normal_")
    inp = os.path.join(d, "input"); out = os.path.join(d, "output"); work = os.path.join(d, "work")
    os.makedirs(inp)
    with open(os.path.join(inp, "case.json"), "w", encoding="utf-8") as f:
        json.dump({
            "case_id": "G04-DEMO",
            "output_contract": {
                "case_id": None, "status": None, "editable_source": None,
                "export_artifact": None, "content_map": [], "compliance_checks": [],
                "exceptions": [],
            },
        }, f, ensure_ascii=False)
    make_svg(os.path.join(inp, "figure.svg"))

    rc, so, se = run(["pipeline", "--input", inp, "--out", out, "--work", work])
    r = read_result(out)
    check("正常 SVG: pipeline 退出码 0", rc == 0, "rc=%d stderr=%s" % (rc, se[:200]))
    check("正常 SVG: 契约七字段齐", r and all(k in r for k in
          ("case_id", "status", "editable_source", "export_artifact", "content_map", "compliance_checks", "exceptions")))
    check("正常 SVG: figure.svg 存在", os.path.exists(os.path.join(out, "figure.svg")))
    svg = None
    if os.path.exists(os.path.join(out, "figure.svg")):
        with open(os.path.join(out, "figure.svg"), encoding="utf-8") as f:
            svg = f.read()
    check("正常 SVG: 文字仍是 <text>（可编辑）", svg is not None and "<text" in svg)
    # evidence 缺 quote 时 validate 应报错（硬约束验证）
    with open(os.path.join(work, "evidence_map.json"), "w", encoding="utf-8") as f:
        json.dump([{"id": "e1", "claim_kind": "text_fix", "claim": "x",
                    "source_ref": "figure.svg", "locator": "figure.svg#t1", "quote": ""}], f, ensure_ascii=False)
    run(["merge", "--result", os.path.join(out, "result.json"),
         "--plan", os.path.join(work, "plan.json"),
         "--evidence", os.path.join(work, "evidence_map.json"),
         "--out", out, "--work", work])
    rc2, so2, se2 = run(["validate", "--result", os.path.join(out, "result.json"),
                         "--output-dir", out])
    check("证据硬约束: 缺 quote 时 validate 报错", rc2 == 1, "rc=%d" % rc2)
    shutil.rmtree(d, ignore_errors=True)


def scenario_determinism():
    d = tempfile.mkdtemp(prefix="st_det_")
    inp = os.path.join(d, "input"); out1 = os.path.join(d, "o1"); out2 = os.path.join(d, "o2")
    work1 = os.path.join(d, "w1"); work2 = os.path.join(d, "w2")
    os.makedirs(inp)
    with open(os.path.join(inp, "case.json"), "w", encoding="utf-8") as f:
        f.write('{"case_id":"C5"}')
    make_svg(os.path.join(inp, "figure.svg"))
    run(["scaffold", "--input", inp, "--out", out1, "--work", work1])
    run(["scaffold", "--input", inp, "--out", out2, "--work", work2])
    r1 = read_result(out1); r2 = read_result(out2)
    # 剔除时间戳字段比较
    for r in (r1, r2):
        if isinstance(r, dict):
            r.pop("change_log", None)
            if isinstance(r.get("runtime"), dict):
                r["runtime"].pop("started_at", None)
    same = json.dumps(r1, sort_keys=True) == json.dumps(r2, sort_keys=True)
    check("确定性: 两次 scaffold 结果一致（去时间戳）", same)
    shutil.rmtree(d, ignore_errors=True)


def main():
    print("=== sci-bilingual-figure-fixer selftest ===")
    print("python=%s" % (PY,))
    scenario_empty_dir()
    scenario_bad_json()
    scenario_bad_encoding()
    scenario_oversized()
    scenario_normal_svg()
    scenario_determinism()

    failed = [r for r in RESULTS if not r[1]]
    print("\n%d/%d 通过" % (len(RESULTS) - len(failed), len(RESULTS)))
    if failed:
        for name, _, detail in failed:
            print("  FAIL: %s | %s" % (name, detail))
        return 1
    print("SELFTEST OK")
    return 0


if __name__ == "__main__":
    sys.exit(main())
