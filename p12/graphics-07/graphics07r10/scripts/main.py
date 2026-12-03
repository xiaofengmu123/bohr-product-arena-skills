#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""main.py — 荧光显微组图与比例尺 Skill 入口（薄调度层，实现见 fluoresce_core.py）。

子命令：
  scaffold   先落盘合法 partial 结果骨架（前 3 分钟内必须调用一次）
  calibrate  发现材料并抽取 μm/pixel 标定，写 calibration.json / evidence_map.json
  render     由标定表生成组图布局并渲染分层 SVG
  export     SVG → PNG/PDF（外部渲染器逐级降级）
  validate   校验标定、SVG 比例尺诚信与 result.json 契约
  merge      把 calibration/evidence/provenance 合并进 result.json

默认（无子命令）：打印帮助并退出 0；不静默覆盖产物。
"""
import argparse
import json
import os
import sys

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)

import fluoresce_core as C  # noqa: E402


def _ensure_dirs(a):
    os.makedirs(a.out, exist_ok=True)
    os.makedirs(a.work, exist_ok=True)


def cmd_scaffold(a):
    _ensure_dirs(a)
    case_path, task_path, images, metas, warnings = C.discover_inputs(a.input)
    case = None
    if case_path:
        case, _ = C.load_json(case_path)
    contract = C.parse_output_contract(case)
    res = C.make_skeleton(case, contract, "scaffold")
    if not case:
        res["uncertainty"].append({
            "item": "case.json", "reason": "未找到 /input/case.json 或为空",
            "impact": "无案例标识与输出契约", "mitigation": "补足输入后重跑 scaffold",
        })
    else:
        res["runtime"]["inputs"] = {
            "case": os.path.basename(case_path) if case_path else None,
            "task": os.path.basename(task_path) if task_path else None,
            "images": len(images), "metadata": len(metas),
        }
    out_path = os.path.join(a.out, "result.json")
    C.save_json(out_path, res)
    print(json.dumps({"ok": True, "case_id": res["case_id"], "out": out_path},
                     ensure_ascii=False))
    return 0


def cmd_calibrate(a):
    _ensure_dirs(a)
    case_path, task_path, images, metas, warnings = C.discover_inputs(a.input)
    case = None
    if case_path:
        case, _ = C.load_json(case_path)
    contract = C.parse_output_contract(case)
    cal, evidence, cal_warnings = C.extract_calibration(a.input, case or {}, images, metas)
    manifest = {
        "case_id": C.find_case_id(case) if isinstance(case, dict) else "unknown",
        "case_path": case_path, "task_path": task_path,
        "images": images, "metadata": metas,
        "warnings": warnings + cal_warnings,
    }
    C.save_json(os.path.join(a.work, "inputs_manifest.json"), manifest)
    C.save_json(os.path.join(a.work, "calibration.json"), cal)
    C.save_json(os.path.join(a.work, "evidence_map.json"), evidence)

    # 骨架不存在则先写一份
    result_path = os.path.join(a.out, "result.json")
    if not os.path.exists(result_path):
        C.save_json(result_path, C.make_skeleton(case, contract, "calibrate"))
    else:
        res, _ = C.load_json(result_path)
        if isinstance(res, dict):
            res.setdefault("sources", [])
            res.setdefault("uncertainty", [])
            for p in cal.get("panels", []):
                res["sources"].append({"ref": p["name"], "path": p["image"],
                                       "used_for": "标定/面板"})
            res["change_log"].append({"time": C.now_iso(), "action": "calibrate",
                                      "detail": "面板 %d 张，标定完成 %d 张"
                                                % (len(cal["panels"]),
                                                   sum(1 for x in cal["panels"]
                                                       if x.get("calibration_status") == "ok"))})
            C.save_json(result_path, res)

    missing = [p["name"] for p in cal["panels"] if p.get("calibration_status") == "missing"]
    print(json.dumps({"ok": True, "panels": len(cal["panels"]),
                      "calibrated": len(cal["panels"]) - len(missing),
                      "missing": missing,
                      "evidence": len(evidence)}, ensure_ascii=False))
    return 0


def cmd_render(a):
    _ensure_dirs(a)
    cal_path = a.calibration or os.path.join(a.work, "calibration.json")
    cal, e1 = C.load_json(cal_path)
    if not cal:
        print(json.dumps({"ok": False, "error": "calibration.json 缺失或不可解析: %s" % e1},
                         ensure_ascii=False))
        return 2
    case_path, _task, _img, _met, _w = C.discover_inputs(a.input)
    case = None
    if case_path:
        case, _ = C.load_json(case_path)
    spec = C.build_figure_spec(cal, case or {}, a.work, a.out)
    if not spec:
        print(json.dumps({"ok": False, "error": "无可用面板，无法布局"},
                         ensure_ascii=False))
        return 2
    C.save_json(os.path.join(a.work, "figure_spec.json"), spec)
    # 先准备嵌图素材（含 merge 合成），再渲染 SVG（SVG 引用 assets/ 相对路径）
    prepared, p_warns = C.prepare_panel_images(spec, a.work, a.out)
    C.save_json(os.path.join(a.work, "prepared_panels.json"), prepared)
    svg_path = os.path.join(a.out, getattr(a, "svg_name", "figure.svg") or "figure.svg")
    svg_path = a.out_svg or svg_path
    C.render_svg(spec, svg_path, a.work)
    inv = C.svg_inventory(svg_path)
    print(json.dumps({"ok": True, "out": svg_path, "panels": len(spec["panels"]),
                      **inv}, ensure_ascii=False))
    return 0


def cmd_export(a):
    _ensure_dirs(a)
    if not os.path.exists(a.svg):
        print(json.dumps({"ok": False, "error": "SVG 不存在: %s" % a.svg},
                         ensure_ascii=False))
        return 2
    records = C.export_svg(a.svg, a.out, a.work)
    C.save_json(os.path.join(a.work, "export_records.json"),
                {"svg": a.svg, "records": records, "time": C.now_iso()})
    print(json.dumps({"ok": True, "records": records}, ensure_ascii=False))
    return 0


def cmd_validate(a):
    issues, warnings = [], []
    cal_path = os.path.join(a.work, "calibration.json")
    if os.path.exists(cal_path):
        cal, _ = C.load_json(cal_path)
        ci, cw = C.validate_calibration(cal or {})
        issues += ci
        warnings += cw
    svg_path = os.path.join(a.output_dir, a.svg_name or "figure.svg")
    if os.path.exists(svg_path):
        issues += C.validate_svg_scalebars(svg_path)
    ri, rw = C.validate_result(a.result, a.output_dir)
    issues += ri
    warnings += rw
    print(json.dumps({"ok": not issues, "errors": issues, "warnings": warnings},
                     ensure_ascii=False))
    return 0 if not issues else 1


def cmd_merge(a):
    if not os.path.exists(a.result):
        print(json.dumps({"ok": False, "error": "result.json 不存在"}, ensure_ascii=False))
        return 2
    cal = spec = None
    cal_path = a.calibration or os.path.join(a.work, "calibration.json")
    spec_path = a.spec or os.path.join(a.work, "figure_spec.json")
    ev_path = a.evidence or os.path.join(a.work, "evidence_map.json")
    if cal_path and os.path.exists(cal_path):
        cal, _ = C.load_json(cal_path)
    if spec_path and os.path.exists(spec_path):
        spec, _ = C.load_json(spec_path)
    ev = []
    if ev_path and os.path.exists(ev_path):
        ev, _ = C.load_json(ev_path)
    warnings = []
    manifest = os.path.join(a.work, "inputs_manifest.json")
    if os.path.exists(manifest):
        m, _ = C.load_json(manifest)
        if isinstance(m, dict):
            warnings = m.get("warnings", []) or []
    res = C.merge_result(a.result, cal, spec, a.work, ev or [], warnings)
    print(json.dumps({"ok": True, "status": res.get("status"),
                      "provenance": len(res.get("provenance", [])),
                      "evidence": len(res.get("evidence_map", []))}, ensure_ascii=False))
    return 0


def build_parser():
    ap = argparse.ArgumentParser(prog="main.py", description="荧光显微组图与比例尺 Skill 管线")
    common = argparse.ArgumentParser(add_help=False)
    common.add_argument("--input", default="/input")
    common.add_argument("--out", default="/app/output")
    common.add_argument("--work", default="/app/work")
    sub = ap.add_subparsers(dest="cmd")

    s = sub.add_parser("scaffold", parents=[common], help="写 partial 结果骨架")
    s.set_defaults(func=cmd_scaffold)

    c = sub.add_parser("calibrate", parents=[common], help="发现材料并抽取 μm/pixel 标定")
    c.set_defaults(func=cmd_calibrate)

    r = sub.add_parser("render", parents=[common], help="calibration.json -> figure.svg")
    r.add_argument("--calibration", default=None)
    r.add_argument("--svg-name", default="figure.svg", dest="svg_name")
    r.add_argument("--out-svg", default=None, dest="out_svg")
    r.set_defaults(func=cmd_render)

    x = sub.add_parser("export", parents=[common], help="SVG -> PNG/PDF")
    x.add_argument("--svg", required=True)
    x.set_defaults(func=cmd_export)

    v = sub.add_parser("validate", parents=[common], help="校验标定/SVG/契约")
    v.add_argument("--result", required=True)
    v.add_argument("--output-dir", default="/app/output")
    v.add_argument("--svg-name", default="figure.svg", dest="svg_name")
    v.set_defaults(func=cmd_validate)

    m = sub.add_parser("merge", parents=[common], help="合并 calibration/evidence/provenance")
    m.add_argument("--result", required=True)
    m.add_argument("--calibration", default=None)
    m.add_argument("--evidence", default=None)
    m.add_argument("--spec", default=None)
    m.set_defaults(func=cmd_merge)
    return ap


def main(argv=None):
    ap = build_parser()
    args = ap.parse_args(argv)
    if not getattr(args, "cmd", None):
        ap.print_help()
        return 0
    try:
        return args.func(args)
    except Exception as e:  # noqa: BLE001 — 任何异常都要落盘失败态，不让进程裸崩
        try:
            out = getattr(args, "out", "/app/output")
            os.makedirs(out, exist_ok=True)
            p = os.path.join(out, "result.json")
            if not os.path.exists(p):
                C.save_json(p, {"case_id": "unknown", "status": "failed",
                                "errors": ["%s: %s" % (type(e).__name__, e)],
                                "sources": [], "uncertainty": [{
                                    "item": "unhandled_error", "reason": str(e),
                                    "impact": "流程中断", "mitigation": "查看 errors"}],
                                "change_log": [{"time": C.now_iso(),
                                                "action": "crash", "detail": str(e)}]})
        except Exception:
            pass
        sys.stderr.write("ERROR: %s: %s\n" % (type(e).__name__, e))
        return 2


if __name__ == "__main__":
    sys.exit(main())
