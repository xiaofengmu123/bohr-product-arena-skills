#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""main.py — 科研绘图 Skill 入口（薄调度层，实现见 core_impl.py）。

子命令：
  scaffold  先落盘合法 partial 结果骨架（前 3 分钟内必须调用一次）
  extract   发现材料并抽取文本/表格索引，写 /app/work/extraction_report.json
  render    把 figure_spec.json 渲染为分层可编辑 SVG（确定性）
  export    把 SVG 导出为 PNG/PDF；外部工具优先，内置确定性渲染兜底
  check     校验 result.json 契约与 SVG/PNG/PDF 产物，写 file_checks.json
  finalize  合并 evidence/provenance/checks，置 status 与 build_fingerprint

默认（无子命令）：打印帮助并退出 0；不静默覆盖产物。
"""
import argparse
import json
import os
import sys

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)

import core_impl as C  # noqa: E402


def _ok(**kw):
    print(json.dumps(dict(ok=True, **kw), ensure_ascii=False))
    return 0


def _fail(msg, code=2):
    print(json.dumps({"ok": False, "error": msg}, ensure_ascii=False))
    return code


def cmd_scaffold(a):
    os.makedirs(a.out, exist_ok=True)
    os.makedirs(a.work, exist_ok=True)
    case_path, task_path, materials, warnings = C.discover_inputs(a.input)
    summary = C.scan_case(case_path, task_path)
    summary["materials"] = materials
    res = C.make_skeleton(summary, C.now_iso())
    if summary["case_id"] == "unknown" and not summary["case_keys"]:
        res["uncertainty"].append({
            "item": "case.json",
            "reason": "未找到 /input/case.json 或为空",
            "impact": "无案例标识，无法继续抽取",
            "mitigation": "补足输入后重跑 scaffold",
        })
    out_path = os.path.join(a.out, "result.json")
    C.save_json(out_path, res)
    return _ok(case_id=res["case_id"], out=out_path, materials=len(materials),
               warnings=warnings)


def cmd_extract(a):
    os.makedirs(a.work, exist_ok=True)
    case_path, task_path, materials, warnings = C.discover_inputs(a.input)
    summary = C.scan_case(case_path, task_path)
    report = {"case": {"case_id": summary["case_id"], "case_keys": summary["case_keys"],
                       "layout_rules": summary["layout_rules"]},
              "materials": [], "warnings": warnings, "ocr_needed": []}
    for m in materials:
        item = C.extract_material(m, a.input, a.work)
        if item.get("no_text_layer"):
            report["ocr_needed"].append(m)
        report["materials"].append(item)
    C.save_json(os.path.join(a.work, "extraction_report.json"), report)
    result_path = os.path.join(a.out, "result.json")
    if not os.path.exists(result_path):
        C.save_json(result_path, C.make_skeleton(summary, C.now_iso()))
    return _ok(materials=len(materials), ocr_needed=report["ocr_needed"],
               report=os.path.join(a.work, "extraction_report.json"))


def cmd_render(a):
    spec = C.load_json(a.spec, None)
    if spec is None:
        return _fail("figure_spec.json 缺失或不可解析: %s" % a.spec)
    os.makedirs(os.path.dirname(os.path.abspath(a.svg)), exist_ok=True)
    C.render_svg(spec, a.svg)
    inv = C.svg_inventory(a.svg)
    return _ok(out=a.svg, **inv)


def cmd_export(a):
    os.makedirs(a.out, exist_ok=True)
    os.makedirs(a.work, exist_ok=True)
    if not os.path.exists(a.svg):
        return _fail("SVG 不存在: %s" % a.svg)
    records = C.export_svg(a.svg, a.spec, a.out, a.work, a.engine)
    return _ok(records=records, engine=a.engine)


def cmd_check(a):
    checks = C.run_checks(a.result, a.output_dir, a.spec)
    C.save_json(os.path.join(a.work, "file_checks.json"), checks)
    issues = [k for k, v in checks.items() if isinstance(v, dict) and v.get("ok") is False]
    print(json.dumps({"ok": not issues, "issues": issues, "checks": checks},
                     ensure_ascii=False))
    return 0 if not issues else 1


def cmd_finalize(a):
    if not os.path.exists(a.result):
        return _fail("result.json 不存在: %s" % a.result)
    res = C.merge_result(a.result, a.evidence, a.spec, a.work, a.checks)
    return _ok(status=res.get("status"), evidence=len(res.get("evidence_map", [])),
               provenance=len(res.get("provenance", [])),
               fingerprint=res.get("runtime", {}).get("build_fingerprint"))


def build_parser():
    ap = argparse.ArgumentParser(prog="main.py", description="科研绘图 Skill 管线")
    common = argparse.ArgumentParser(add_help=False)
    common.add_argument("--input", default="/input")
    common.add_argument("--case", default="/input/case.json")
    common.add_argument("--out", default="/app/output")
    common.add_argument("--work", default="/app/work")
    sub = ap.add_subparsers(dest="cmd")

    s = sub.add_parser("scaffold", parents=[common], help="写 partial 结果骨架")
    s.set_defaults(func=cmd_scaffold)

    e = sub.add_parser("extract", parents=[common], help="发现材料并抽取文本")
    e.set_defaults(func=cmd_extract)

    r = sub.add_parser("render", parents=[common], help="figure_spec.json -> SVG")
    r.add_argument("--spec", required=True)
    r.add_argument("--svg", dest="svg", required=True)
    r.set_defaults(func=cmd_render)

    x = sub.add_parser("export", parents=[common], help="SVG -> PNG/PDF")
    x.add_argument("--svg", required=True)
    x.add_argument("--spec", default="")
    x.add_argument("--engine", default="auto", choices=["auto", "builtin", "external"])
    x.set_defaults(func=cmd_export)

    v = sub.add_parser("check", parents=[common], help="校验 result.json 与产物")
    v.add_argument("--result", required=True)
    v.add_argument("--output-dir", default="/app/output")
    v.add_argument("--spec", default="")
    v.set_defaults(func=cmd_check)

    m = sub.add_parser("finalize", parents=[common], help="合并 evidence/provenance/checks")
    m.add_argument("--result", required=True)
    m.add_argument("--evidence", default="")
    m.add_argument("--spec", default="")
    m.add_argument("--checks", default="")
    m.set_defaults(func=cmd_finalize)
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
