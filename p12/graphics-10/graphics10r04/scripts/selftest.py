#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""selftest.py — 交付前自检：在临时目录跑通 scaffold/extract/render/export/validate/merge，
并覆盖空输入、坏 JSON 两种降级路径。退出码 0 表示全部通过。仅依赖标准库。"""
import json
import os
import shutil
import subprocess
import sys
import tempfile

HERE = os.path.dirname(os.path.abspath(__file__))
ROOT = os.path.dirname(HERE)
MAIN = os.path.join(HERE, "main.py")

DEMO_CASE = {
    "case_id": "selftest-demo-001",
    "task": "绘制 A 激活 B、C 抑制 B 的机制示意图，并导出合规 PNG/PDF。",
    "output_contract": {
        "primary_outputs": {"type": "array", "required": True},
        "editable_source_files": {"type": "array", "required": True},
        "export_files": {"type": "array", "required": True},
        "evidence_map": {"type": "array", "required": True},
        "dpi": {"type": "integer", "required": True},
    },
}

DEMO_SPEC = {
    "meta": {"width": 800, "height": 500, "title": "selftest mechanism",
             "dpi": 150, "background": "#ffffff"},
    "entities": [
        {"id": "n1", "label": "Protein A", "x": 80, "y": 200, "w": 140, "h": 56,
         "kind": "entity", "fill": "#dbeafe", "stroke": "#1e40af",
         "evidence_id": "ev_001", "source_ref": "notes.txt"},
        {"id": "n2", "label": "Protein B", "x": 360, "y": 200, "w": 140, "h": 56,
         "kind": "entity", "fill": "#dcfce7", "stroke": "#15803d",
         "evidence_id": "ev_002", "source_ref": "notes.txt"},
        {"id": "n3", "label": "Protein C", "x": 360, "y": 40, "w": 140, "h": 56,
         "kind": "entity", "fill": "#fee2e2", "stroke": "#b91c1c",
         "evidence_id": "ev_003", "source_ref": "notes.txt"},
    ],
    "relations": [
        {"id": "r1", "from": "n1", "to": "n2", "type": "activates",
         "label": "activates", "evidence_id": "ev_004", "source_ref": "notes.txt"},
        {"id": "r2", "from": "n3", "to": "n2", "type": "inhibits",
         "label": "inhibits", "evidence_id": "ev_005", "source_ref": "notes.txt"},
    ],
    "legend": [
        {"id": "lg1", "label": "activates", "symbol": "arrow", "color": "#16a34a",
         "x": 560, "y": 80, "evidence_id": "ev_006", "source_ref": "notes.txt"},
        {"id": "lg2", "label": "inhibits", "symbol": "bar", "color": "#dc2626",
         "x": 560, "y": 120, "evidence_id": "ev_007", "source_ref": "notes.txt"},
    ],
}

DEMO_EVIDENCE = [
    {"id": "ev_001", "claim_kind": "entity", "claim": "Protein A 是上游分子",
     "source_ref": "notes.txt", "locator": {"page": 1, "anchor": "para 1"},
     "quote": "Protein A activates Protein B", "status": "confirmed",
     "basis": "text", "maps_to": ["n1"], "notes": ""},
    {"id": "ev_002", "claim_kind": "entity", "claim": "Protein B 被激活",
     "source_ref": "notes.txt", "locator": {"page": 1, "anchor": "para 1"},
     "quote": "Protein A activates Protein B", "status": "confirmed",
     "basis": "text", "maps_to": ["n2"], "notes": ""},
]


def run(*args, cwd=None):
    return subprocess.run([sys.executable, MAIN, *args], cwd=cwd,
                          capture_output=True, text=True, timeout=120)


def check(label, cond, detail=""):
    if cond:
        print("  PASS  %s" % label)
        return True
    print("  FAIL  %s  %s" % (label, detail))
    return False


def main():
    ok = True
    tmp = tempfile.mkdtemp(prefix="scifig-selftest-")
    try:
        inp = os.path.join(tmp, "input")
        out = os.path.join(tmp, "output")
        work = os.path.join(tmp, "work")
        os.makedirs(inp)
        with open(os.path.join(inp, "case.json"), "w", encoding="utf-8") as f:
            json.dump(DEMO_CASE, f, ensure_ascii=False)
        with open(os.path.join(inp, "task.md"), "w", encoding="utf-8") as f:
            f.write("# selftest task\n")
        with open(os.path.join(inp, "notes.txt"), "w", encoding="utf-8") as f:
            f.write("Protein A activates Protein B\n")

        print("[1] scaffold")
        r = run("scaffold", "--input", inp, "--out", out, "--work", work)
        ok &= check("exit 0", r.returncode == 0, r.stderr)
        res_path = os.path.join(out, "result.json")
        res, err = (None, None)
        if os.path.exists(res_path):
            with open(res_path, encoding="utf-8") as f:
                res = json.load(f)
        ok &= check("result.json exists", res is not None)
        ok &= check("contract fields echoed",
                    res and "primary_outputs" in res and "dpi" in res)
        ok &= check("status legal", res and res.get("status") in
                    ("complete", "partial", "insufficient_evidence",
                     "input_error", "failed"))

        print("[2] extract")
        r = run("extract", "--input", inp, "--out", out, "--work", work)
        ok &= check("exit 0", r.returncode == 0, r.stderr)
        ok &= check("report exists",
                    os.path.exists(os.path.join(work, "extraction_report.json")))

        print("[3] render")
        spec_path = os.path.join(work, "figure_spec.json")
        with open(spec_path, "w", encoding="utf-8") as f:
            json.dump(DEMO_SPEC, f, ensure_ascii=False)
        svg_path = os.path.join(out, "figure.svg")
        r = run("render", "--spec", spec_path, "--svg", svg_path)
        ok &= check("exit 0", r.returncode == 0, r.stderr)
        import xml.etree.ElementTree as ET
        try:
            ET.parse(svg_path)
            ok &= check("SVG parseable", True)
        except Exception as e:  # noqa: BLE001
            ok &= check("SVG parseable", False, str(e))

        print("[4] export")
        r = run("export", "--svg", svg_path, "--out", out, "--work", work)
        ok &= check("exit 0", r.returncode == 0, r.stderr)
        png = os.path.join(out, "figure.png")
        pdf = os.path.join(out, "figure.pdf")
        ok &= check("PNG exists", os.path.exists(png))
        ok &= check("PDF exists", os.path.exists(pdf))
        if os.path.exists(png):
            with open(png, "rb") as f:
                ok &= check("PNG signature", f.read(8) == b"\x89PNG\r\n\x1a\n")
        if os.path.exists(pdf):
            with open(pdf, "rb") as f:
                ok &= check("PDF signature", f.read(5) == b"%PDF-")

        print("[5] merge")
        ev_path = os.path.join(work, "evidence_map.json")
        with open(ev_path, "w", encoding="utf-8") as f:
            json.dump(DEMO_EVIDENCE, f, ensure_ascii=False)
        r = run("merge", "--result", res_path, "--evidence", ev_path,
                "--spec", spec_path, "--work", work)
        ok &= check("exit 0", r.returncode == 0, r.stderr)

        print("[6] validate")
        r = run("validate", "--result", res_path, "--output-dir", out)
        ok &= check("exit 0", r.returncode == 0,
                    (r.stdout or "") + (r.stderr or ""))

        print("[7] empty input degradation")
        empty = os.path.join(tmp, "empty_input")
        os.makedirs(empty)
        r = run("scaffold", "--input", empty, "--out",
                os.path.join(tmp, "out_empty"), "--work", os.path.join(tmp, "w_empty"))
        ok &= check("exit 0 (no crash)", r.returncode == 0, r.stderr)
        rp = os.path.join(tmp, "out_empty", "result.json")
        if os.path.exists(rp):
            with open(rp, encoding="utf-8") as f:
                robj = json.load(f)
            ok &= check("status insufficient_evidence",
                        robj.get("status") == "insufficient_evidence")

        print("[8] bad JSON degradation")
        bad = os.path.join(tmp, "bad_input")
        os.makedirs(bad)
        with open(os.path.join(bad, "case.json"), "w", encoding="utf-8") as f:
            f.write("{ not valid json")
        r = run("scaffold", "--input", bad, "--out",
                os.path.join(tmp, "out_bad"), "--work", os.path.join(tmp, "w_bad"))
        ok &= check("exit 0 (no crash)", r.returncode == 0, r.stderr)
        rp = os.path.join(tmp, "out_bad", "result.json")
        if os.path.exists(rp):
            with open(rp, encoding="utf-8") as f:
                robj = json.load(f)
            ok &= check("status input_error", robj.get("status") == "input_error")
    finally:
        shutil.rmtree(tmp, ignore_errors=True)
    print("=" * 40)
    print("SELFTEST %s" % ("PASS" if ok else "FAIL"))
    return 0 if ok else 1


if __name__ == "__main__":
    sys.exit(main())
