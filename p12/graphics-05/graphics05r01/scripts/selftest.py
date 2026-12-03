#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""selftest.py — 在临时目录跑完整管线，验证退出码、产物与契约。

覆盖：空输入、坏 JSON、坏编码、演示 spec 全链路（scaffold→extract→audit→
render→export→merge→validate）、确定性重绘。全部通过返回退出码 0。
"""
import json
import math
import os
import shutil
import subprocess
import sys
import tempfile
from xml.etree import ElementTree as ET

HERE = os.path.dirname(os.path.abspath(__file__))
MAIN = os.path.join(HERE, "main.py")


def run(args, **kw):
    env = dict(os.environ)
    env.setdefault("PYTHONUTF8", "1")
    env.setdefault("PYTHONIOENCODING", "utf-8")
    return subprocess.run([sys.executable, "-B", MAIN] + args,
                          capture_output=True, text=True, encoding="utf-8",
                          errors="replace", env=env, **kw)


def demo_spec():
    def curve(peaks, base=40.0):
        pts = []
        i = 0
        x = 10.0
        while x <= 80.0 + 1e-9:
            y = base
            for p, amp, w in peaks:
                y += amp * math.exp(-((x - p) ** 2) / (2 * w * w))
            pts.append([round(x, 2), round(y, 2)])
            i += 1
            x = 10.0 + i * 0.2
        return pts

    return {
        "meta": {"title": "demo anatase/rutile XRD", "wavelength_angstrom": 1.5406,
                 "x_label": "2θ (°)", "y_label": "Intensity (a.u.)",
                 "x_min": 10, "x_max": 80, "y_max": 1000, "stack_step": 0.0},
        "samples": [
            {"id": "curve_1", "label": "Anatase", "color": "#1f77b4", "style": "line",
             "offset_y": 0.0, "evidence_id": "ev_001", "source_ref": "sample.csv",
             "data": curve([(25.2, 900, 0.22), (37.8, 500, 0.28), (48.0, 350, 0.32)])},
            {"id": "curve_2", "label": "Rutile", "color": "#d62728", "style": "line",
             "offset_y": 0.0, "evidence_id": "ev_002", "source_ref": "sample.csv",
             "data": curve([(27.4, 700, 0.22), (36.0, 450, 0.28), (54.4, 300, 0.32)])},
        ],
        "reference_cards": [
            {"id": "ref_1", "phase": "TiO2 (anatase)", "pdf_no": "PDF#21-1272",
             "color": "#7f7f7f", "evidence_id": "ev_003",
             "peaks": [{"2theta": 25.2, "d": 3.53, "hkl": "(101)", "I_rel": 100},
                       {"2theta": 37.8, "d": 2.38, "hkl": "(004)", "I_rel": 56},
                       {"2theta": 48.0, "d": 1.89, "hkl": "(200)", "I_rel": 39}]},
        ],
        "peak_labels": [
            {"id": "pk_1", "curve": "curve_1", "2theta": 25.2, "d": 3.53,
             "hkl": "(101)", "phase": "anatase", "evidence_id": "ev_001"},
            {"id": "pk_2", "curve": "curve_1", "2theta": 37.8, "d": 2.38,
             "hkl": "(004)", "phase": "anatase", "evidence_id": "ev_001"},
        ],
        "legend": [
            {"curve": "curve_1", "label": "Anatase", "color": "#1f77b4"},
            {"curve": "curve_2", "label": "Rutile", "color": "#d62728"},
        ],
        "layout": {"width_px": 1200, "height_px": 800},
    }


def write(path, content, binary=False):
    os.makedirs(os.path.dirname(path) or ".", exist_ok=True)
    if binary:
        with open(path, "wb") as f:
            f.write(content)
    else:
        with open(path, "w", encoding="utf-8") as f:
            f.write(content)


def check(name, cond, detail=""):
    print("%-40s %s %s" % (name, "PASS" if cond else "FAIL", detail))
    return bool(cond)


def main():
    fails = []
    tmp = tempfile.mkdtemp(prefix="xrd_selftest_")
    inp = os.path.join(tmp, "input")
    out = os.path.join(tmp, "output")
    work = os.path.join(tmp, "work")
    os.makedirs(inp)
    os.makedirs(out)
    os.makedirs(work)

    # 0) 空输入目录
    r = run(["scaffold", "--input", inp, "--out", out, "--work", work])
    fails.append(check("空输入 scaffold 退出码 0", r.returncode == 0, r.stdout[:80]))
    res0 = json.load(open(os.path.join(out, "result.json"), encoding="utf-8"))
    fails.append(check("空输入 status=partial", res0.get("status") == "partial"))

    # 1) 坏 JSON / 坏编码
    write(os.path.join(inp, "case.json"), b"\xff\xfe{bad json}\x00", binary=True)
    r = run(["scaffold", "--input", inp, "--out", out, "--work", work])
    fails.append(check("坏 JSON scaffold 不崩溃", r.returncode == 0))
    res1 = json.load(open(os.path.join(out, "result.json"), encoding="utf-8"))
    fails.append(check("坏 JSON 时 case_id=unknown", res1.get("case_id") == "unknown"))

    # 2) 正常输入
    write(os.path.join(inp, "case.json"), json.dumps({
        "case_id": "demo-xrd-001", "title": "demo XRD",
        "output_contract": {"figure_path": "figure.svg", "report_path": "check_report.md"},
    }, ensure_ascii=False))
    write(os.path.join(inp, "task.md"), "# XRD 图稿自查与修复（demo）\n")
    write(os.path.join(inp, "sample.csv"), "2theta,intensity\n25.2,940\n37.8,540\n48.0,390\n")

    r = run(["scaffold", "--input", inp, "--out", out, "--work", work])
    fails.append(check("scaffold 退出码 0", r.returncode == 0))
    r = run(["extract", "--input", inp, "--out", out, "--work", work])
    fails.append(check("extract 退出码 0", r.returncode == 0, r.stdout[:80]))
    report = json.load(open(os.path.join(work, "extraction_report.json"), encoding="utf-8"))
    fails.append(check("extract 发现 1 份材料", len(report.get("materials", [])) == 1))

    spec_path = os.path.join(work, "figure_spec.json")
    write(spec_path, json.dumps(demo_spec(), ensure_ascii=False))

    # 2.5) 先写 agent 侧证据（真实材料逐字 quote），audit 只追加机器证据
    agent_evidence = [
        {"id": "ev_001", "claim_kind": "curve", "claim": "Anatase 曲线峰位",
         "subject": "curve_1", "status": "confirmed",
         "observed": {"value": "2θ=25.2° I=940", "basis": "measurement",
                      "locator": {"file": "sample.csv", "anchor": "row 25.2"},
                      "quote": "25.2,940"},
         "required": {"rule": "数据来源", "reference": "sample.csv", "value": "",
                      "basis": "standard"},
         "decision": {"verdict": "confirmed", "action": "keep", "confidence": 1.0,
                      "reason": ""}, "maps_to": ["curve_1"], "notes": ""},
        {"id": "ev_002", "claim_kind": "curve", "claim": "Rutile 曲线峰位",
         "subject": "curve_2", "status": "confirmed",
         "observed": {"value": "2θ=27.4° I=740", "basis": "measurement",
                      "locator": {"file": "sample.csv", "anchor": "row 27.4"},
                      "quote": "27.4,740"},
         "required": {"rule": "数据来源", "reference": "sample.csv", "value": "",
                      "basis": "standard"},
         "decision": {"verdict": "confirmed", "action": "keep", "confidence": 1.0,
                      "reason": ""}, "maps_to": ["curve_2"], "notes": ""},
        {"id": "ev_003", "claim_kind": "phase", "claim": "anatase 参考卡号",
         "subject": "ref_1", "status": "confirmed",
         "observed": {"value": "PDF#21-1272", "basis": "text",
                      "locator": {"file": "task.md", "anchor": "materials"},
                      "quote": "PDF#21-1272"},
         "required": {"rule": "C1 物相卡号", "reference": "PDF 卡", "value": "",
                      "basis": "standard"},
         "decision": {"verdict": "confirmed", "action": "keep", "confidence": 1.0,
                      "reason": ""}, "maps_to": ["ref_1"], "notes": ""},
    ]
    write(os.path.join(work, "evidence_map.json"),
          json.dumps(agent_evidence, ensure_ascii=False))

    # 3) audit：故意在 bad spec 中制造 d/2θ 矛盾
    bad = demo_spec()
    bad["peak_labels"][0]["d"] = 3.40  # 与 25.2° 不满足 Bragg
    bad_path = os.path.join(work, "bad_spec.json")
    write(bad_path, json.dumps(bad, ensure_ascii=False))
    r = run(["audit", "--spec", bad_path, "--work", work])
    fails.append(check("audit 退出码 0", r.returncode == 0))
    audit = json.load(open(os.path.join(work, "audit.json"), encoding="utf-8"))
    fails.append(check("audit 检出 B2 错误", audit["summary"]["issues_found"] >= 1,
                       str(audit["summary"])))
    ev = json.load(open(os.path.join(work, "evidence_map.json"), encoding="utf-8"))
    fails.append(check("机器证据有 locator+quote",
                       all((e.get("observed") or {}).get("locator")
                           and (e.get("observed") or {}).get("quote") for e in ev)))

    # 4) 用修正后 spec 重新 audit（0 错误）
    r = run(["audit", "--spec", spec_path, "--work", work])
    fails.append(check("修正 spec audit 退出码 0", r.returncode == 0))
    audit = json.load(open(os.path.join(work, "audit.json"), encoding="utf-8"))
    fails.append(check("修正 spec 0 错误", audit["summary"]["open_issues"] == 0,
                       str(audit["summary"])))

    # 5) render（确定性）
    svg1 = os.path.join(out, "figure.svg")
    svg2 = os.path.join(work, "figure2.svg")
    r = run(["render", "--spec", spec_path, "--svg", svg1])
    fails.append(check("render 退出码 0", r.returncode == 0))
    ET.parse(svg1)
    fails.append(check("SVG 可解析", True))
    run(["render", "--spec", spec_path, "--svg", svg2])
    fails.append(check("重复渲染确定一致",
                       open(svg1, "rb").read() == open(svg2, "rb").read()))

    # 6) export（纯标准库降级也必须能出 PNG/PDF）
    r = run(["export", "--svg", svg1, "--spec", spec_path, "--out", out, "--work", work])
    fails.append(check("export 退出码 0", r.returncode == 0, r.stdout[:120]))
    records = json.load(open(os.path.join(work, "export_records.json"), encoding="utf-8"))
    fmts = {rec.get("format") for rec in records["records"]}
    fails.append(check("导出含 PNG 与 PDF", {"png", "pdf"} <= fmts, str(fmts)))
    fails.append(check("figure.png 存在", os.path.exists(os.path.join(out, "figure.png"))))
    fails.append(check("figure.pdf 存在", os.path.exists(os.path.join(out, "figure.pdf"))))

    # 7) merge
    r = run(["merge", "--result", os.path.join(out, "result.json"),
             "--evidence", os.path.join(work, "evidence_map.json"),
             "--spec", spec_path, "--work", work])
    fails.append(check("merge 退出码 0", r.returncode == 0))

    # 8) validate
    r = run(["validate", "--result", os.path.join(out, "result.json"),
             "--output-dir", out])
    fails.append(check("validate 退出码 0", r.returncode == 0, r.stdout[:200]))
    res = json.load(open(os.path.join(out, "result.json"), encoding="utf-8"))
    fails.append(check("status=complete", res.get("status") == "complete"))
    fails.append(check("output_contract 回填", isinstance(res.get("output_contract"), dict)))
    fails.append(check("evidence_map 非空", len(res.get("evidence_map", [])) > 0))
    fails.append(check("provenance 非空", len(res.get("provenance", [])) > 0))

    shutil.rmtree(tmp, ignore_errors=True)
    print("-" * 60)
    print("总计 %d 项，失败 %d 项" % (len(fails), fails.count(False)))
    return 0 if not any(not f for f in fails) else 1


if __name__ == "__main__":
    sys.exit(main())
