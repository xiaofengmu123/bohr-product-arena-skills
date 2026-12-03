#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""main.py — XRD 图稿自查与修复 Skill 的薄调度层（实现见 core_impl.py）。

子命令：
  scaffold  先落盘合法 partial 结果骨架（前 3 分钟内必须调用一次）
  inspect   发现材料并抽取 PDF 文本 / 数值列 / 图像尺寸，写 /app/work
  render    把 figure_spec.json 确定性渲染为可编辑分层 SVG
  export    把 SVG 导出为 PNG/PDF（经 subprocess 调用外部渲染器）
  validate  校验 result.json 契约与产物存在性
  merge     把 evidence_map / provenance / limitations 合并进 result.json

无子命令时打印帮助并退出 0；任何异常都会被捕获并以 JSON 报错退出 3，不崩溃。
"""

import argparse
import json
import os
import sys

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)

import core_impl as C  # noqa: E402


def _out(res):
    print(json.dumps(res, ensure_ascii=False))
    return 0


def cmd_scaffold(a):
    os.makedirs(a.out, exist_ok=True)
    os.makedirs(a.work, exist_ok=True)
    case_path, task_path, materials, warnings = C.discover_inputs(a.input)
    summary = C.scan_case(case_path, task_path)
    for w in warnings:
        if isinstance(w, dict):
            summary.setdefault("degradations", []).append(w)
        else:
            summary.setdefault("degradations", []).append({"item": "input", "detail": str(w)})
    res = C.make_skeleton(summary, C.now_iso())
    if not summary.get("case_keys") and summary.get("case_id") == "unknown":
        res["uncertainty"].append({
            "item": "case.json",
            "reason": "未找到 /input/case.json 或为空",
            "impact": "无案例标识与输出契约，无法继续抽取",
            "mitigation": "补足输入后重跑 scaffold",
        })
    out_path = os.path.join(a.out, "result.json")
    C.save_json(out_path, res)
    return _out({"ok": True, "case_id": res["case_id"], "out": out_path,
                 "materials": len(materials)})


def cmd_inspect(a):
    os.makedirs(a.work, exist_ok=True)
    case_path, task_path, materials, warnings = C.discover_inputs(a.input)
    summary = C.scan_case(case_path, task_path)
    report = C.inspect_materials(a.input, materials, a.work)
    report["case"] = summary
    report["materials_count"] = len(materials)
    C.save_json(os.path.join(a.work, "inspection_report.json"), report)
    result_path = os.path.join(a.out, "result.json")
    if not os.path.exists(result_path):
        res = C.make_skeleton(summary, C.now_iso())
        C.save_json(result_path, res)
    return _out({"ok": True, "materials": len(materials),
                 "ocr_needed": report.get("ocr_needed", []),
                 "report": os.path.join(a.work, "inspection_report.json")})


def cmd_render(a):
    spec, err = C.load_json(a.spec)
    if spec is None:
        return _out({"ok": False, "error": "spec 缺失或不可解析: %s" % err})
    os.makedirs(os.path.dirname(os.path.abspath(a.out)) or ".", exist_ok=True)
    C.render_svg(spec, a.out)
    inv = C.svg_inventory(a.out)
    return _out({"ok": True, "out": a.out, **inv})


def cmd_export(a):
    os.makedirs(a.out, exist_ok=True)
    if not os.path.exists(a.svg):
        return _out({"ok": False, "error": "SVG 不存在: %s" % a.svg})
    records = C.export_svg(a.svg, a.out, a.work)
    C.save_json(os.path.join(a.work, "export_records.json"),
                {"svg": a.svg, "records": records, "time": C.now_iso()})
    return _out({"ok": True, "records": records})


def cmd_validate(a):
    issues, warnings = C.validate_result(a.result, a.output_dir)
    print(json.dumps({"ok": not issues, "errors": issues, "warnings": warnings},
                     ensure_ascii=False))
    return 0 if not issues else 1


def cmd_merge(a):
    if not os.path.exists(a.result):
        return _out({"ok": False, "error": "result.json 不存在"})
    res = C.merge_result(a.result, a.evidence, a.spec, a.work, a.inspection)
    return _out({"ok": True, "status": res.get("status"),
                 "evidence": len(res.get("evidence_map", [])),
                 "provenance": len(res.get("provenance", [])),
                 "limitations": len(res.get("limitations", []))})


def build_parser():
    ap = argparse.ArgumentParser(prog="main.py", description="XRD 图稿自查与修复 Skill 管线")
    common = argparse.ArgumentParser(add_help=False)
    common.add_argument("--input", default="/input")
    common.add_argument("--case", default="/input/case.json")
    common.add_argument("--out", default="/app/output")
    common.add_argument("--work", default="/app/work")
    sub = ap.add_subparsers(dest="cmd")

    s = sub.add_parser("scaffold", parents=[common], help="写 partial 结果骨架")
    s.set_defaults(func=cmd_scaffold)

    e = sub.add_parser("inspect", parents=[common], help="发现材料并抽取信息")
    e.set_defaults(func=cmd_inspect)

    r = sub.add_parser("render", parents=[common], help="figure_spec.json -> SVG")
    r.add_argument("--spec", required=True)
    r.add_argument("--svg", dest="out", required=True)
    r.set_defaults(func=cmd_render)

    x = sub.add_parser("export", parents=[common], help="SVG -> PNG/PDF")
    x.add_argument("--svg", required=True)
    x.set_defaults(func=cmd_export)

    v = sub.add_parser("validate", parents=[common], help="校验 result.json 与产物")
    v.add_argument("--result", required=True)
    v.add_argument("--output-dir", default="/app/output")
    v.set_defaults(func=cmd_validate)

    m = sub.add_parser("merge", parents=[common], help="合并 evidence_map/provenance")
    m.add_argument("--result", required=True)
    m.add_argument("--evidence", default="")
    m.add_argument("--spec", default="")
    m.add_argument("--inspection", default="")
    m.set_defaults(func=cmd_merge)
    return ap


def main(argv=None):
    ap = build_parser()
    a = ap.parse_args(argv)
    if not getattr(a, "func", None):
        ap.print_help()
        return 0
    try:
        return a.func(a)
    except Exception as e:  # noqa: BLE001 —— 任何异常都不崩溃，如实报错
        print(json.dumps({"ok": False, "error": "%s: %s" % (type(e).__name__, e)},
                         ensure_ascii=False))
        return 3


if __name__ == "__main__":
    sys.exit(main())
