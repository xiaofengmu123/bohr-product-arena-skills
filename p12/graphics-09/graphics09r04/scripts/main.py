#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""main.py — 曲线图片数据恢复与可编辑重绘 Skill 的薄调度层。

子命令：
  scaffold  先落盘合法 partial 结果骨架（前 3 分钟内必须调用一次）
  ingest    发现材料并解析图片头（PNG/JPEG/TIFF 宽高/位深/DPI）
  calibrate 读 digitize_spec.json 的坐标锚点，计算轴映射与残差、置信分级
  trace     颜色采样/显式点 → 恢复数据（CSV+JSON，含逐点不确定性）
  render    恢复数据 + 轴信息 → 分层可编辑 SVG
  export    SVG → PNG/PDF（外部渲染器，缺失时诚实降级）
  merge     把标定/数据/溯源合并进 result.json
  validate  校验 result.json 契约、证据溯源与产物一致性
  run       一键走完 scaffold→ingest→calibrate→trace→render→export→merge→validate

默认（无子命令）：打印帮助并退出 0；不静默覆盖正式产物。
实现见 core.py；本文件只做参数解析与命令边界兜底。
"""
import argparse
import json
import os
import sys

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)

import core as C  # noqa: E402


def _print(obj):
    print(json.dumps(obj, ensure_ascii=False))


def _fail(msg, code=2):
    _print({"ok": False, "error": msg})
    return code


def cmd_scaffold(a):
    try:
        os.makedirs(a.out, exist_ok=True)
        os.makedirs(a.work, exist_ok=True)
        case_path, task_path, _m, _w = C.discover_inputs(a.input)
        summary = C.scan_cases_and_tasks(case_path, task_path)
        res = C.make_skeleton(summary)
        if not summary.get("case_keys") and summary["case_id"] == "unknown":
            res["uncertainty"].append({
                "item": "case.json", "reason": "case.json missing or empty",
                "impact": "no case id / output contract, cannot continue",
                "mitigation": "provide /input/case.json and re-run scaffold"})
        out_path = os.path.join(a.out, "result.json")
        C.save_json(out_path, res)
        _print({"ok": True, "case_id": res["case_id"], "out": out_path,
                "contract_keys": res["runtime"]["output_contract_keys"]})
        return 0
    except Exception as e:
        return _fail("scaffold: %s" % e)


def cmd_ingest(a):
    try:
        os.makedirs(a.work, exist_ok=True)
        os.makedirs(a.out, exist_ok=True)
        case_path, task_path, materials, warnings = C.discover_inputs(a.input)
        summary = C.scan_cases_and_tasks(case_path, task_path)
        report = {"case": summary, "materials": [], "warnings": warnings,
                  "images": {}, "rasterize_needed": []}
        for m in materials:
            low = m.lower()
            item = {"path": m, "rel": os.path.relpath(m, a.input),
                    "bytes": os.path.getsize(m)}
            if low.endswith(C.IMAGE_EXTS):
                try:
                    probe = C.probe_image(m)
                    item["probe"] = probe
                    report["images"][item["rel"]] = probe
                except ValueError as e:
                    item["probe_error"] = str(e)
                    warnings.append("%s: %s" % (m, e))
            elif low.endswith(".pdf"):
                report["rasterize_needed"].append(m)
                item["rasterize_needed"] = True
            report["materials"].append(item)
        C.save_json(os.path.join(a.work, "extraction_report.json"), report)
        result_path = os.path.join(a.out, "result.json")
        if not os.path.exists(result_path):
            C.save_json(result_path, C.make_skeleton(summary))
        _print({"ok": True, "materials": len(materials),
                "images": list(report["images"].keys()),
                "rasterize_needed": report["rasterize_needed"],
                "report": os.path.join(a.work, "extraction_report.json")})
        return 0
    except Exception as e:
        return _fail("ingest: %s" % e)


def _load_spec(a):
    spec, err = C.load_json(a.spec)
    if err or not isinstance(spec, dict):
        return None
    return spec


def cmd_calibrate(a):
    try:
        os.makedirs(a.work, exist_ok=True)
        os.makedirs(a.out, exist_ok=True)
        spec = _load_spec(a)
        if spec is None:
            return _fail("spec missing or unparseable: %s" % a.spec)
        axes_out = {}
        issues = list(spec.get("_issues", []) or [])
        for aname, aspec in spec.get("axes", {}).items():
            m, isu = C.build_axis(aname, aspec)
            axes_out[aname] = m.to_dict()
            axes_out[aname]["evidence_id"] = aspec.get("evidence_id", "ev_axis_%s" % aname)
            issues.extend(isu)
        cal = {"axes": axes_out, "issues": issues, "time": C.now_iso()}
        C.save_json(os.path.join(a.work, "calibration.json"), cal)
        ok = all(m.get("confidence") == "confirmed" for m in axes_out.values())
        _print({"ok": True, "calibrated": len(axes_out),
                "all_confirmed": ok, "issues": issues,
                "calibration": os.path.join(a.work, "calibration.json")})
        return 0
    except Exception as e:
        return _fail("calibrate: %s" % e)


def _find_image(spec, a):
    """定位待追踪的图片路径。"""
    cand = a.image
    if cand and os.path.exists(cand):
        return cand
    src = spec.get("source", {})
    p = src.get("path")
    if p and os.path.exists(p):
        return p
    # 尝试 /input 下同名 ref
    ref = src.get("ref", "")
    if ref:
        probe = os.path.join(a.input, os.path.basename(ref))
        if os.path.exists(probe):
            return probe
    raise ValueError("trace image not found; pass --image or set source.path")


def cmd_trace(a):
    try:
        os.makedirs(a.work, exist_ok=True)
        os.makedirs(a.out, exist_ok=True)
        spec = _load_spec(a)
        if spec is None:
            return _fail("spec missing or unparseable: %s" % a.spec)
        x_axis, x_issues = C.build_axis("x", spec.get("axes", {}).get("x", {}))
        y_axis, y_issues = C.build_axis("y", spec.get("axes", {}).get("y", {}))
        issues = x_issues + y_issues + list(spec.get("_issues", []) or [])

        img = None
        curves = []
        for ci, c in enumerate(spec.get("curves", [])):
            cid = c.get("id") or ("c%d" % (ci + 1))
            explicit = c.get("points")
            pixels = None
            if explicit:
                pixels = [(p[0], p[1]) for p in explicit if len(p) >= 2]
                basis = "explicit_points"
            else:
                if img is None:
                    img = C.decode_png(_find_image(spec, a))
                color = c.get("color") or [0, 0, 0]
                tol = float(c.get("tolerance", 40))
                bbox = c.get("bbox") or spec.get("plot_area") or [0, 0, img.width, img.height]
                raw = C.trace_color(img, bbox, color, tol)
                if not raw:
                    curves.append({"id": cid, "label": c.get("label", ""),
                                   "points": [], "trace": "empty",
                                   "evidence_id": c.get("evidence_id", "ev_curve_%s" % cid)})
                    issues.append("curve %s: no pixel matched color %s tol=%s"
                                  % (cid, color, tol))
                    continue
                raw = C.thin_points(raw)
                mode = c.get("trace_mode", "single")  # single | polyline
                if mode == "polyline":
                    pixels = C.order_polyline(raw)
                else:
                    pixels = C.order_single_valued(raw)
                basis = "color_trace"
            pts = C.pixels_to_data(x_axis, y_axis, pixels) if pixels else []
            curves.append({"id": cid, "label": c.get("label", ""),
                           "points": pts, "n_points": len(pts),
                           "trace": "ok", "basis": basis, "color": c.get("color"),
                           "evidence_id": c.get("evidence_id", "ev_curve_%s" % cid),
                           "quote": c.get("quote", "")})

        meta = {
            "axes": {n: m.to_dict() for n, m in (("x", x_axis), ("y", y_axis))},
            "uncertainty_model": "sqrt(quantization^2 + calibration_residual^2)",
            "quantization": "0.5 px", "issues": issues,
            "source_ref": spec.get("source", {}).get("ref", ""),
            "time": C.now_iso(),
        }
        files = C.write_recovered_data(a.out, curves, meta)
        _print({"ok": True, "curves": len(curves),
                "total_points": sum(c["n_points"] for c in curves),
                "issues": issues, "files": files})
        return 0
    except Exception as e:
        return _fail("trace: %s" % e)


def cmd_render(a):
    try:
        spec = _load_spec(a)
        if spec is None:
            return _fail("spec missing or unparseable: %s" % a.spec)
        data, derr = C.load_json(a.data)
        if derr or not isinstance(data, dict):
            return _fail("recovered_data.json missing or unparseable: %s" % a.data)
        data_map = {}
        for c in data.get("curves", []):
            data_map[c.get("id")] = c.get("points", [])
        os.makedirs(os.path.dirname(os.path.abspath(a.svg)) or ".", exist_ok=True)
        info = C.render_svg(spec, data_map, a.svg, width=a.width, height=a.height)
        inv = C.svg_inventory(a.svg)
        _print({"ok": True, "out": a.svg, **info, **inv})
        return 0
    except Exception as e:
        return _fail("render: %s" % e)


def cmd_export(a):
    try:
        os.makedirs(a.out, exist_ok=True)
        os.makedirs(a.work, exist_ok=True)
        if not os.path.exists(a.svg):
            return _fail("SVG not found: %s" % a.svg)
        records = C.export_svg(a.svg, a.out, a.work, width=a.width, height=a.height)
        C.save_json(os.path.join(a.work, "export_records.json"),
                    {"svg": a.svg, "records": records, "time": C.now_iso()})
        _print({"ok": True, "records": records})
        return 0
    except Exception as e:
        return _fail("export: %s" % e)


def cmd_merge(a):
    try:
        if not os.path.exists(a.result):
            return _fail("result.json missing: %s" % a.result)
        res = C.merge_result(a.result, a.spec, a.data, a.calibration, a.work)
        _print({"ok": True, "status": res.get("status"),
                "evidence": len(res.get("evidence_map", [])),
                "provenance": len(res.get("provenance", []))})
        return 0
    except Exception as e:
        return _fail("merge: %s" % e)


def cmd_validate(a):
    try:
        errors, warnings = C.validate_result(a.result, a.output_dir)
        _print({"ok": not errors, "errors": errors, "warnings": warnings})
        return 0 if not errors else 1
    except Exception as e:
        return _fail("validate: %s" % e)


def cmd_run(a):
    """一键流程，单步失败继续；最终写状态并做自检。"""
    steps = []
    # 让各子命令使用一致的产物路径（而非 argparse 默认 /app 路径）
    a.spec = a.spec or os.path.join(a.work, "digitize_spec.json")
    a.data = os.path.join(a.out, "recovered_data.json")
    a.calibration = os.path.join(a.work, "calibration.json")
    a.svg = os.path.join(a.out, "figure.svg")
    a.result = os.path.join(a.out, "result.json")
    a.output_dir = a.out
    a.image = getattr(a, "image", "")
    a.width = getattr(a, "width", 900)
    a.height = getattr(a, "height", 640)
    spec = a.spec
    data = a.data
    svg = a.svg

    def run_step(name, fn):
        try:
            code = fn()
            steps.append({"step": name, "exit": code})
            return code
        except Exception as e:
            steps.append({"step": name, "exit": -1, "error": str(e)})
            return -1

    run_step("scaffold", lambda: cmd_scaffold(a))
    run_step("ingest", lambda: cmd_ingest(a))
    if os.path.exists(spec):
        run_step("calibrate", lambda: cmd_calibrate(a))
        run_step("trace", lambda: cmd_trace(a))
        run_step("render", lambda: cmd_render(a))
        run_step("export", lambda: cmd_export(a))
        run_step("merge", lambda: cmd_merge(a))
    else:
        steps.append({"step": "calibrate..merge", "exit": 0,
                      "note": "digitize_spec.json not present; waiting for Agent vision step"})

    # 收尾：诚实置状态——主产物齐全且（无导出需求或至少一个导出 ok）才 complete
    result_path = a.result
    try:
        res, err = C.load_json(result_path)
        if res and isinstance(res, dict):
            has_svg = os.path.exists(svg)
            has_data = os.path.exists(data)
            exported = res.get("export_files", [])
            any_ok = any(f.get("status") == "ok" for f in exported)
            export_ok = (not exported) or any_ok
            if has_svg and has_data and export_ok:
                res["status"] = "complete"
            else:
                res["status"] = "partial"
            if has_svg and has_data and exported and not any_ok:
                res.setdefault("degradations", []).append(
                    {"item": "export", "reason": "SVG/data produced but PNG/PDF export failed",
                     "impact": "status kept partial; SVG remains usable"})
            res["change_log"].append({"time": C.now_iso(), "action": "run",
                                      "detail": "pipeline steps: %s" % json.dumps(steps)})
            C.save_json(result_path, res)
    except Exception:
        pass
    errs, warns = C.validate_result(result_path, a.out)
    _print({"ok": True, "steps": steps, "validate_errors": errs,
            "validate_warnings": warns})
    return 0


def build_parser():
    ap = argparse.ArgumentParser(
        prog="main.py",
        description="曲线图片数据恢复与可编辑重绘 Skill 管线")
    common = argparse.ArgumentParser(add_help=False)
    common.add_argument("--input", default="/input")
    common.add_argument("--out", default="/app/output")
    common.add_argument("--work", default="/app/work")
    sub = ap.add_subparsers(dest="cmd")

    s = sub.add_parser("scaffold", parents=[common], help="写 partial 结果骨架")
    s.set_defaults(func=cmd_scaffold)

    i = sub.add_parser("ingest", parents=[common], help="发现材料并解析图片头")
    i.set_defaults(func=cmd_ingest)

    c = sub.add_parser("calibrate", parents=[common], help="计算轴映射与残差")
    c.add_argument("--spec", default="/app/work/digitize_spec.json")
    c.set_defaults(func=cmd_calibrate)

    t = sub.add_parser("trace", parents=[common], help="曲线追踪 → 恢复数据")
    t.add_argument("--spec", default="/app/work/digitize_spec.json")
    t.add_argument("--image", default="")
    t.set_defaults(func=cmd_trace)

    r = sub.add_parser("render", parents=[common], help="恢复数据 → SVG")
    r.add_argument("--spec", default="/app/work/digitize_spec.json")
    r.add_argument("--data", default="/app/output/recovered_data.json")
    r.add_argument("--svg", default="/app/output/figure.svg")
    r.add_argument("--width", type=int, default=900)
    r.add_argument("--height", type=int, default=640)
    r.set_defaults(func=cmd_render)

    x = sub.add_parser("export", parents=[common], help="SVG → PNG/PDF")
    x.add_argument("--svg", default="/app/output/figure.svg")
    x.add_argument("--width", type=int, default=900)
    x.add_argument("--height", type=int, default=640)
    x.set_defaults(func=cmd_export)

    m = sub.add_parser("merge", parents=[common], help="合并标定/数据/溯源")
    m.add_argument("--result", default="/app/output/result.json")
    m.add_argument("--spec", default="/app/work/digitize_spec.json")
    m.add_argument("--data", default="/app/output/recovered_data.json")
    m.add_argument("--calibration", default="/app/work/calibration.json")
    m.set_defaults(func=cmd_merge)

    v = sub.add_parser("validate", parents=[common], help="校验 result.json 与产物")
    v.add_argument("--result", default="/app/output/result.json")
    v.add_argument("--output-dir", default="/app/output")
    v.set_defaults(func=cmd_validate)

    ru = sub.add_parser("run", parents=[common], help="一键走全流程")
    ru.add_argument("--spec", default="")
    ru.set_defaults(func=cmd_run)
    return ap


def main(argv=None):
    ap = build_parser()
    args = ap.parse_args(argv)
    if not getattr(args, "cmd", None):
        ap.print_help()
        return 0
    return args.func(args)


if __name__ == "__main__":
    sys.exit(main())
