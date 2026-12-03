#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""main.py — 荧光显微组图与比例尺 Skill 薄调度层（实现见 core_impl.py）。

子命令（均可从 Skill 根目录用相对路径调用）：
  scaffold   先落盘 status=partial 的合法 result.json（前 3 分钟内必须调用一次）
  extract    发现材料、探测图像头部、抽取比例尺/通道事实 -> /app/work/extraction_report.json
  plan       写结构化执行计划 plan.json
  model      构建 render-ready 中间表示 figure_model.json + evidence_map.json
  render     figure_model.json -> 分层可编辑 figure.svg
  export     figure.svg/figure_model.json -> figure.pdf + figure.png
  validate   校验 result.json 契约与产物可打开性
  merge      把 evidence_map/provenance 合并进 result.json
  run        端到端流水线（骨架 -> 抽取 -> 建模 -> 成图 -> 导出 -> 收尾）

默认（无子命令）：打印帮助并退出 0；不静默覆盖产物。所有路径默认为
/input、/app/output、/app/work，可用 --input/--out/--work 覆盖。
"""
import argparse
import json
import os
import sys

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)

import core_impl as C  # noqa: E402


def _load_result(path):
    return C.load_json(path, {}) or {}


def cmd_scaffold(a):
    C.save_json = C.save_json  # noop 保持可读
    os.makedirs(a.out, exist_ok=True)
    os.makedirs(a.work, exist_ok=True)
    case_path, task_path, _materials, warnings = C.discover_inputs(a.input)
    scan = C.scan_case(case_path)
    task = C.scan_task(task_path)
    t0 = C.now_iso()
    res = C.make_skeleton(scan, t0)
    if scan.get("error"):
        res["errors"].append(scan["error"])
        res["status"] = "failed"
    if scan.get("case_id") == "unknown" and not scan.get("raw"):
        res["uncertainty"].append({
            "item": "case.json", "reason": "未找到 /input/case.json 或为空",
            "impact": "无案例标识与 output_contract，无法继续抽取",
            "mitigation": "补足输入后重跑 scaffold"})
    if warnings:
        res["degradations"] += warnings
    out_path = os.path.join(a.out, "result.json")
    C.save_json(out_path, res)
    print(json.dumps({"ok": True, "case_id": res["case_id"], "status": res["status"],
                      "out": out_path}, ensure_ascii=False))
    return 0


def cmd_extract(a):
    os.makedirs(a.work, exist_ok=True)
    case_path, task_path, materials, warnings = C.discover_inputs(a.input)
    scan = C.scan_case(case_path)
    report = {"case_id": scan.get("case_id"), "materials": [], "warnings": warnings,
              "facts": scan.get("facts", []),
              "scale": C.infer_scale_params(scan.get("facts", []))}
    for m in materials:
        item = {"path": m, "rel": C.rel(a.input, m), "bytes": os.path.getsize(m)}
        if m.lower().endswith(tuple(C.IMAGE_EXTS)):
            item["probe"] = C.probe_image(m)
        report["materials"].append(item)
    C.save_json(os.path.join(a.work, "extraction_report.json"), report)
    result_path = os.path.join(a.out, "result.json")
    if not os.path.exists(result_path):
        C.save_json(result_path, C.make_skeleton(scan, C.now_iso()))
    print(json.dumps({"ok": True, "n_materials": len(materials),
                      "pixel_size_um": report["scale"].get("pixel_size_um"),
                      "report": os.path.join(a.work, "extraction_report.json")},
                     ensure_ascii=False))
    return 0


def cmd_plan(a):
    os.makedirs(a.work, exist_ok=True)
    case_path, task_path, materials, warnings = C.discover_inputs(a.input)
    scan = C.scan_case(case_path)
    task = C.scan_task(task_path)
    plan = C.build_plan(scan, task, materials, warnings, C.now_iso())
    C.save_json(os.path.join(a.work, "plan.json"), plan)
    print(json.dumps({"ok": True, "plan": os.path.join(a.work, "plan.json"),
                      "case_id": plan["case_id"]}, ensure_ascii=False))
    return 0


def cmd_model(a):
    os.makedirs(a.work, exist_ok=True)
    case_path, task_path, materials, warnings = C.discover_inputs(a.input)
    scan = C.scan_case(case_path)
    task = C.scan_task(task_path)
    model = C.build_figure_model(scan, task, materials, warnings, a.work)
    C.save_json(os.path.join(a.work, "figure_model.json"), model)
    C.save_json(os.path.join(a.work, "evidence_map.json"), model.get("evidence_map", []))
    print(json.dumps({"ok": True, "model": os.path.join(a.work, "figure_model.json"),
                      "n_panels": model["stats"]["n_panels"],
                      "n_scalebars": model["stats"]["n_scalebars_computed"],
                      "pixel_size_known": model["stats"]["pixel_size_known"]},
                     ensure_ascii=False))
    return 0


def cmd_render(a):
    model = C.load_json(a.spec)
    if not model:
        print(json.dumps({"ok": False, "error": "figure_model 缺失或不可解析: %s" % a.spec},
                         ensure_ascii=False))
        return 2
    os.makedirs(os.path.dirname(os.path.abspath(a.out)) or ".", exist_ok=True)
    C.render_svg(model, a.out)
    inv = C.svg_inventory(a.out)
    print(json.dumps({"ok": True, "out": a.out, **inv}, ensure_ascii=False))
    return 0


def cmd_export(a):
    os.makedirs(a.out, exist_ok=True)
    os.makedirs(a.work, exist_ok=True)
    model = C.load_json(os.path.join(a.work, "figure_model.json"))
    if not model:
        # 退化为从 SVG 本身导出 PDF（无模型时只写 PDF 占位并诚实标注）
        model = {"canvas": {"width_px": 1600, "height_px": 1100, "background": "#0a0a0a"},
                 "title": {"text": "figure", "x": 800, "y": 42, "size_px": 30},
                 "panels": [], "legend": None,
                 "scale": {"pixel_size_um": None}}
        C.render_pdf(model, os.path.join(a.out, "figure.pdf"))
        print(json.dumps({"ok": False, "error": "缺少 figure_model.json，仅写 PDF 占位",
                          "records": []}, ensure_ascii=False))
        return 2
    if not os.path.exists(a.svg):
        C.render_svg(model, a.svg)
    records = C.export_svg(a.svg, a.out, a.work, model)
    C.save_json(os.path.join(a.work, "export_records.json"),
                {"svg": a.svg, "records": records, "time": C.now_iso()})
    print(json.dumps({"ok": True, "records": records}, ensure_ascii=False))
    return 0


def cmd_validate(a):
    issues, warnings = C.validate_result(a.result, a.output_dir)
    print(json.dumps({"ok": not issues, "errors": issues, "warnings": warnings},
                     ensure_ascii=False))
    return 0 if not issues else 1


def cmd_merge(a):
    if not os.path.exists(a.result):
        print(json.dumps({"ok": False, "error": "result.json 不存在"}, ensure_ascii=False))
        return 2
    evidence = C.load_json(a.evidence) or []
    model = C.load_json(a.spec) or {}
    res = C.merge_result(a.result, evidence, model, a.work)
    print(json.dumps({"ok": True, "status": res.get("status"),
                      "evidence": len(res.get("evidence_map", [])),
                      "provenance": len(res.get("provenance", []))}, ensure_ascii=False))
    return 0


def cmd_run(a):
    """端到端：骨架 -> 抽取 -> 建模 -> 成图 -> 导出 -> 收尾，幂等且确定性。"""
    os.makedirs(a.out, exist_ok=True)
    os.makedirs(a.work, exist_ok=True)
    case_path, task_path, materials, warnings = C.discover_inputs(a.input)
    scan = C.scan_case(case_path)
    task = C.scan_task(task_path)
    t0 = C.now_iso()

    res = C.make_skeleton(scan, t0)
    result_path = os.path.join(a.out, "result.json")
    C.save_json(result_path, res)  # 先落 partial 骨架

    plan = C.build_plan(scan, task, materials, warnings, t0)
    C.save_json(os.path.join(a.work, "plan.json"), plan)

    model = C.build_figure_model(scan, task, materials, warnings, a.work)
    C.save_json(os.path.join(a.work, "figure_model.json"), model)
    C.save_json(os.path.join(a.work, "evidence_map.json"), model.get("evidence_map", []))

    svg_path = os.path.join(a.out, "figure.svg")
    C.render_svg(model, svg_path)
    inv = C.svg_inventory(svg_path)

    records = C.export_svg(svg_path, a.out, a.work, model)

    # 回填 result.json 主产物字段
    res["primary_outputs"] = [{"path": "figure.svg", "kind": "svg"}]
    res["editable_source_files"] = [{
        "path": "figure.svg", "kind": "svg", "layers": True, "editable_text": True,
        "note": "分层可编辑；图元带 data-evidence-id 可机器复核；改 figure_model.json 重跑 render 即重绘"}]
    export_files = []
    for rec in records:
        ef = {"path": rec["path"], "format": rec["format"], "tool": rec.get("tool"),
              "note": rec.get("note", ""), "ok": bool(rec.get("ok"))}
        if rec["path"].endswith(".png") and os.path.exists(os.path.join(a.out, rec["path"])):
            probe = C.probe_image(os.path.join(a.out, rec["path"]))
            ef["width_px"] = probe.get("width")
            ef["height_px"] = probe.get("height")
            ef["dpi"] = probe.get("dpi")
            ef["font_check"] = "bitmap-fallback" if rec.get("tool") == "pure-stdlib-rasterizer" else "rasterized"
        else:
            ef["width_px"] = model["canvas"]["width_px"]
            ef["height_px"] = model["canvas"]["height_px"]
            ef["font_check"] = "vector"
        export_files.append(ef)
    res["export_files"] = export_files
    res["degradations"] = (res.get("degradations") or []) + warnings
    C.save_json(result_path, res)  # 先把主产物字段落盘，merge 读取后再合并溯源

    C.merge_result(result_path, model.get("evidence_map", []), model, a.work)
    issues, warns = C.validate_result(result_path, a.out)
    if issues:
        res = C.load_json(result_path, {})
        res["errors"] = (res.get("errors") or []) + issues
        res["status"] = "failed"
        C.save_json(result_path, res)
        print(json.dumps({"ok": False, "errors": issues, "warnings": warns,
                          "out": result_path, "inventory": inv}, ensure_ascii=False))
        return 1
    res = C.load_json(result_path, {})
    res["change_log"].append({"time": C.now_iso(), "action": "run",
                              "detail": "端到端完成；%s" % json.dumps(inv, ensure_ascii=False)})
    C.save_json(result_path, res)
    print(json.dumps({"ok": True, "case_id": res["case_id"], "status": res["status"],
                      "out": result_path, "inventory": inv,
                      "export_files": [e["path"] for e in export_files]},
                     ensure_ascii=False))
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

    e = sub.add_parser("extract", parents=[common], help="发现材料并抽取事实")
    e.set_defaults(func=cmd_extract)

    p = sub.add_parser("plan", parents=[common], help="写执行计划 plan.json")
    p.set_defaults(func=cmd_plan)

    m = sub.add_parser("model", parents=[common], help="构建 figure_model.json")
    m.set_defaults(func=cmd_model)

    r = sub.add_parser("render", parents=[common], help="figure_model.json -> SVG")
    r.add_argument("--spec", required=True)
    r.add_argument("--svg", dest="out", required=True)
    r.set_defaults(func=cmd_render)

    x = sub.add_parser("export", parents=[common], help="SVG/model -> PNG/PDF")
    x.add_argument("--svg", required=True)
    x.set_defaults(func=cmd_export)

    v = sub.add_parser("validate", parents=[common], help="校验 result.json 与产物")
    v.add_argument("--result", required=True)
    v.add_argument("--output-dir", default="/app/output")
    v.set_defaults(func=cmd_validate)

    g = sub.add_parser("merge", parents=[common], help="合并 evidence_map/provenance")
    g.add_argument("--result", required=True)
    g.add_argument("--evidence", default="")
    g.add_argument("--spec", default="")
    g.set_defaults(func=cmd_merge)

    u = sub.add_parser("run", parents=[common], help="端到端流水线")
    u.set_defaults(func=cmd_run)
    return ap


def main(argv=None):
    ap = build_parser()
    args = ap.parse_args(argv)
    if not getattr(args, "cmd", None):
        ap.print_help()
        return 0
    try:
        return args.func(args)
    except KeyboardInterrupt:
        print(json.dumps({"ok": False, "error": "interrupted"}, ensure_ascii=False))
        return 130
    except Exception as exc:  # 兜底：任何异常不崩溃，尽量留合法结果
        print(json.dumps({"ok": False, "error": "%s: %s" % (type(exc).__name__, exc)},
                         ensure_ascii=False))
        return 2


if __name__ == "__main__":
    sys.exit(main())
