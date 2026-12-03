#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""selftest.py — 曲线图数据恢复 Skill 的自检（退出码 0 为通过）。

覆盖场景：
  1. 空输入目录 → scaffold 落 partial 骨架，不崩溃
  2. 坏 JSON → scaffold 降级，case_error 记录
  3. 正常 fixture → model → render → export(诚实降级) → merge → validate → scorecard
  4. validate 捕获 evidence_map 缺 locator/quote
  5. scorecard 覆盖五大评分维度且权重和为 100
"""
import json
import os
import shutil
import struct
import subprocess
import sys
import tempfile
import zlib

for _stream in (sys.stdout, sys.stderr):
    try:
        _stream.reconfigure(encoding="utf-8", errors="replace")
    except (AttributeError, ValueError):
        pass

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)
import core_impl as C  # noqa: E402

FAILURES = []


def check(name, cond, detail=""):
    tag = "PASS" if cond else "FAIL"
    print("[%s] %s %s" % (tag, name, detail))
    if not cond:
        FAILURES.append(name)


def make_png(w, h, path):
    def chunk(typ, data):
        c = struct.pack(">I", len(data)) + typ + data
        c += struct.pack(">I", zlib.crc32(typ + data) & 0xFFFFFFFF)
        return c
    sig = b"\x89PNG\r\n\x1a\n"
    ihdr = struct.pack(">IIBBBBB", w, h, 8, 2, 0, 0, 0)
    raw = b"".join(b"\x00" + b"\x00\x00\x00" * w for _ in range(h))
    idat = zlib.compress(raw)
    with open(path, "wb") as f:
        f.write(sig + chunk(b"IHDR", ihdr) + chunk(b"IDAT", idat) + chunk(b"IEND", b""))


def synthetic_model():
    return {
        "schema_version": C.SCHEMA_VERSION,
        "case_id": "selftest-case",
        "source_image": {"path": "figure.png", "width_px": 1200, "height_px": 900},
        "axes": {
            "x": {"label": "Time", "unit": "s", "scale": "linear", "min": 0, "max": 120,
                  "calibration": [
                      {"value": 0, "pixel": 140, "evidence_id": "ev_ax_x0"},
                      {"value": 120, "pixel": 1060, "evidence_id": "ev_ax_x1"},
                  ]},
            "y": {"label": "Abs", "unit": "a.u.", "scale": "linear", "min": 0, "max": 1.0,
                  "calibration": [
                      {"value": 0, "pixel": 820, "evidence_id": "ev_ax_y0"},
                      {"value": 1.0, "pixel": 120, "evidence_id": "ev_ax_y1"},
                  ]},
            "y2": None,
        },
        "curves": [
            {"id": "c1", "label": "WT", "color": "#1f77b4", "y_axis": "y",
             "marker": "none", "linestyle": "solid", "evidence_id": "ev_c1",
             "points": [
                 {"x": 0, "y": 0.02, "pixel_x": 140, "pixel_y": 812,
                  "evidence_id": "ev_c1_0", "data_origin": "read"},
                 {"x": 30, "y": 0.35, "pixel_x": 370, "pixel_y": 575,
                  "evidence_id": "ev_c1_1", "data_origin": "read"},
                 {"x": 60, "y": 0.60, "pixel_x": 600, "pixel_y": 400,
                  "evidence_id": "ev_c1_2", "data_origin": "read"},
                 {"x": 90, "y": 0.80, "pixel_x": 830, "pixel_y": 260,
                  "evidence_id": "ev_c1_3", "data_origin": "read"},
                 {"x": 120, "y": 0.95, "pixel_x": 1060, "pixel_y": 155,
                  "evidence_id": "ev_c1_4", "data_origin": "read"},
             ]},
        ],
        "legend": [{"curve_id": "c1", "label": "WT", "evidence_id": "ev_legend_1"}],
        "annotations": [],
        "title": "Recovered curve",
        "notes": "",
    }


def evidence_for(model):
    ev = []
    axes = model.get("axes", {})
    for an, ax in axes.items():
        if not isinstance(ax, dict):
            continue
        for i, c in enumerate(ax.get("calibration", [])):
            ev.append({"id": c.get("evidence_id", ""), "claim_kind": "axis-calibration",
                       "claim": "axis %s value=%s pixel=%s" % (an, c.get("value"), c.get("pixel")),
                       "source_ref": "figure.png",
                       "locator": {"axis": an, "cal_index": i},
                       "quote": "图中 %s 轴刻度 %s 位于像素 %s" % (an, c.get("value"), c.get("pixel")),
                       "status": "confirmed", "basis": "image", "maps_to": []})
    for curve in model.get("curves", []):
        ev.append({"id": curve.get("evidence_id", ""), "claim_kind": "curve",
                   "claim": "curve %s label=%s" % (curve.get("id"), curve.get("label")),
                   "source_ref": "figure.png",
                   "locator": {"curve_id": curve.get("id")},
                   "quote": "图中曲线 %s（图例 %s）" % (curve.get("id"), curve.get("label")),
                   "status": "confirmed", "basis": "image", "maps_to": []})
        for i, p in enumerate(curve.get("points", [])):
            ev.append({"id": p.get("evidence_id", ""), "claim_kind": "point",
                       "claim": "x=%s y=%s" % (p.get("x"), p.get("y")),
                       "source_ref": "figure.png",
                       "locator": {"pixel": [p.get("pixel_x"), p.get("pixel_y")]},
                       "quote": "图中像素 (%s,%s) 处曲线读值 x=%s y=%s" % (
                           p.get("pixel_x"), p.get("pixel_y"), p.get("x"), p.get("y")),
                       "status": "confirmed", "basis": "image", "maps_to": []})
    for lg in model.get("legend", []):
        ev.append({"id": lg.get("evidence_id", ""), "claim_kind": "legend",
                   "claim": "legend curve_id=%s label=%s" % (lg.get("curve_id"), lg.get("label")),
                   "source_ref": "figure.png",
                   "locator": {"legend": lg.get("curve_id")},
                   "quote": "图中图例项 %s" % lg.get("label"),
                   "status": "confirmed", "basis": "image", "maps_to": []})
    return ev


def run(cmd):
    env = dict(os.environ)
    env.setdefault("PYTHONIOENCODING", "utf-8")
    cp = subprocess.run(cmd, stdout=subprocess.PIPE, stderr=subprocess.PIPE,
                        cwd=HERE, env=env)
    out = (cp.stdout or b"").decode("utf-8", "replace")
    try:
        return cp.returncode, json.loads(out), out
    except ValueError:
        return cp.returncode, None, out


def test_empty_input():
    d = tempfile.mkdtemp(prefix="cdtest-empty-")
    inp = os.path.join(d, "input")
    out = os.path.join(d, "output")
    work = os.path.join(d, "work")
    os.makedirs(inp)
    rc, res, _ = run([sys.executable, "main.py", "scaffold",
                      "--input", inp, "--out", out, "--work", work])
    check("empty: exit 0", rc == 0)
    check("empty: result.json exists", os.path.exists(os.path.join(out, "result.json")))
    r = C.load_json(os.path.join(out, "result.json"))
    check("empty: status partial", r and r.get("status") == "partial")
    check("empty: case_id unknown", r and r.get("case_id") == "unknown")
    shutil.rmtree(d, ignore_errors=True)


def test_bad_json():
    d = tempfile.mkdtemp(prefix="cdtest-bad-")
    inp = os.path.join(d, "input")
    out = os.path.join(d, "output")
    work = os.path.join(d, "work")
    os.makedirs(inp)
    with open(os.path.join(inp, "case.json"), "wb") as f:
        f.write(b"\xff\xfe{not json")
    rc, res, _ = run([sys.executable, "main.py", "scaffold",
                      "--input", inp, "--out", out, "--work", work])
    check("badjson: exit 0", rc == 0)
    r = C.load_json(os.path.join(out, "result.json"))
    check("badjson: result valid", isinstance(r, dict))
    check("badjson: case_id unknown", r and r.get("case_id") == "unknown")
    shutil.rmtree(d, ignore_errors=True)


def test_full_pipeline():
    d = tempfile.mkdtemp(prefix="cdtest-full-")
    inp = os.path.join(d, "input")
    out = os.path.join(d, "output")
    work = os.path.join(d, "work")
    os.makedirs(inp)
    os.makedirs(out)
    os.makedirs(work)

    # 输入：case.json（含 output_contract）+ 任务 + 真实小 PNG
    make_png(4, 3, os.path.join(inp, "figure.png"))
    case = {
        "case_id": "selftest-case",
        "id": "selftest-case",
        "output_contract": {"required_outputs": ["figure.svg", "curves.csv"]},
    }
    with open(os.path.join(inp, "case.json"), "w", encoding="utf-8") as f:
        json.dump(case, f, ensure_ascii=False)
    with open(os.path.join(inp, "task.md"), "w", encoding="utf-8") as f:
        f.write("# selftest task\n")

    rc, res, _ = run([sys.executable, "main.py", "extract",
                      "--input", inp, "--out", out, "--work", work])
    check("full: extract exit 0", rc == 0)
    check("full: image meta read", bool(res and res.get("image_meta")
                                        and res["image_meta"][0].get("width_px") == 4))

    # 写 plan + figure_model + evidence_map
    model = synthetic_model()
    C.save_json(os.path.join(work, "figure_model.json"), model)
    C.save_json(os.path.join(work, "evidence_map.json"), evidence_for(model))
    plan = C.make_plan_skeleton({"case_id": "selftest-case"},
                                {"path": "figure.png", "width_px": 1200, "height_px": 900})
    plan["axes"]["x"]["label"] = "Time"
    plan["axes"]["y"]["label"] = "Abs"
    C.save_json(os.path.join(work, "plan.json"), plan)

    # render
    rc, res, _ = run([sys.executable, "main.py", "render",
                      "--model", os.path.join(work, "figure_model.json"),
                      "--svg", os.path.join(out, "figure.svg")])
    check("full: render exit 0", rc == 0 and bool(res and res.get("ok")))
    check("full: svg parses", os.path.exists(os.path.join(out, "figure.svg")))
    inv = C.svg_inventory(os.path.join(out, "figure.svg"))
    check("full: svg has text elements", inv.get("ok") and inv["counts"]["text"] > 0)
    check("full: svg has curve path", inv.get("ok") and inv["counts"]["path"] >= 1)

    # export（允许无渲染器时诚实失败）
    rc, res, _ = run([sys.executable, "main.py", "export",
                      "--svg", os.path.join(out, "figure.svg"),
                      "--out", out, "--work", work])
    check("full: export exit 0", rc == 0)

    # merge
    rc, res, _ = run([sys.executable, "main.py", "merge",
                      "--result", os.path.join(out, "result.json"),
                      "--model", os.path.join(work, "figure_model.json"),
                      "--plan", os.path.join(work, "plan.json"),
                      "--out", out, "--work", work])
    check("full: merge exit 0", rc == 0)
    r = C.load_json(os.path.join(out, "result.json"))
    check("full: status in values", r.get("status") in C.STATUS_VALUES)
    check("full: data files written", os.path.exists(os.path.join(out, "curves.csv"))
          and os.path.exists(os.path.join(out, "curves.json")))
    check("full: scorecard embedded", isinstance(r.get("scorecard"), dict))

    # validate（无渲染器时 export failed 不算硬错误，model 应无硬错误）
    rc, res, _ = run([sys.executable, "main.py", "validate",
                      "--result", os.path.join(out, "result.json"),
                      "--model", os.path.join(work, "figure_model.json"),
                      "--output-dir", out])
    check("full: validate ok", rc == 0, str(res)[:200])
    shutil.rmtree(d, ignore_errors=True)


def test_validate_catches_bad_evidence():
    d = tempfile.mkdtemp(prefix="cdtest-vev-")
    out = os.path.join(d, "output")
    work = os.path.join(d, "work")
    os.makedirs(out)
    os.makedirs(work)
    model = synthetic_model()
    C.save_json(os.path.join(work, "figure_model.json"), model)
    res = C.make_skeleton({"case_id": "x"}, C.now_iso())
    res["evidence_map"] = [{"id": "e1", "claim": "no locator or quote"}]
    res["primary_outputs"] = []
    res["data_files"] = []
    res["intermediate_artifacts"] = []
    C.save_json(os.path.join(out, "result.json"), res)
    issues, _w = C.validate_result(os.path.join(out, "result.json"),
                                   os.path.join(work, "figure_model.json"), out)
    check("vev: locator missing caught", any("locator" in i for i in issues))
    check("vev: quote missing caught", any("quote" in i for i in issues))
    shutil.rmtree(d, ignore_errors=True)


def test_scorecard_dimensions():
    sc = C.SCORECARD_SPEC
    check("scorecard: five dimensions", len(sc) == 5)
    weights = [d["weight"] for d in sc]
    check("scorecard: weights sum 100", sum(weights) == 100)
    check("scorecard: every checkpoint has id/desc/process/evidence",
          all("id" in cp and "desc" in cp and "process" in cp
              and "evidence_field" in cp for d in sc for cp in d["checkpoints"]))
    check("scorecard: dimension ids unique",
          len({d["id"] for d in sc}) == len(sc))


def main():
    print("== curve-digitizer selftest ==")
    test_empty_input()
    test_bad_json()
    test_full_pipeline()
    test_validate_catches_bad_evidence()
    test_scorecard_dimensions()
    print("==" * 20)
    if FAILURES:
        print("FAILED: %s" % ", ".join(FAILURES))
        return 1
    print("ALL PASS")
    return 0


if __name__ == "__main__":
    sys.exit(main())
