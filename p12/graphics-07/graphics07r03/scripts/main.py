#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""main.py — 荧光显微组图 Skill 入口（薄调度层，实现见 core_impl.py）。

子命令：
  scaffold  先落盘合法 partial 结果骨架（前 3 分钟内必须调用一次）
  extract   发现材料、解析像素尺寸/比例尺元数据，写 /app/work 与 result.json 增量
  render    把 figure_spec.json 渲染为分层可编辑 SVG（确定性）
  export    把 SVG 导出为 PNG/PDF（探测外部渲染器，缺失时如实降级）
  validate  校验 result.json 契约与产物可打开性
  merge     合并 evidence_map / provenance / 导出记录，判定最终 status

默认（无子命令）：打印帮助并退出 0；不静默覆盖产物。
"""
import argparse
import json
import os
import sys

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)

import core_impl as C  # noqa: E402


def _emit(obj):
    print(json.dumps(obj, ensure_ascii=False))
    return 0


def cmd_scaffold(a):
    os.makedirs(a.out, exist_ok=True)
    os.makedirs(a.work, exist_ok=True)
    case_path, task_path, _materials, _warnings = C.discover_inputs(a.input)
    summary = C.scan_cases_and_tasks(case_path, task_path)
    res = C.make_skeleton(summary, C.now_iso())
    if summary["case_id"] == "unknown" and not summary.get("case_keys"):
        res["status"] = "insufficient_evidence"
        res["uncertainty"].append({
            "item": "case.json",
            "reason": "未找到 /input/case.json 或内容为空",
            "impact": "无案例标识与输出契约，无法继续抽取",
            "mitigation": "补足输入后重跑 scaffold",
        })
    out_path = os.path.join(a.out, "result.json")
    C.save_json(out_path, res)
    return _emit({"ok": True, "case_id": res["case_id"], "out": out_path})


def cmd_extract(a):
    os.makedirs(a.work, exist_ok=True)
    summary = C.run_extract(a.input, a.out, a.work)
    return _emit(summary)


def cmd_render(a):
    spec, err = C.load_json(a.spec)
    if not isinstance(spec, dict):
        return _emit({"ok": False, "error": "spec 缺失或不可解析: %s (%s)" % (a.spec, err)}) or 2
    os.makedirs(os.path.dirname(os.path.abspath(a.out)) or ".", exist_ok=True)
    C.render_svg(spec, a.out)
    inv = C.svg_inventory(a.out)
    return _emit({"ok": True, "out": a.out, **inv})


def cmd_export(a):
    if not os.path.exists(a.svg):
        return _emit({"ok": False, "error": "SVG 不存在: %s" % a.svg}) or 2
    os.makedirs(a.out, exist_ok=True)
    records = C.export_svg(a.svg, a.out, a.work)
    C.save_json(os.path.join(a.work, "export_records.json"),
                {"svg": a.svg, "records": records, "time": C.now_iso()})
    return _emit({"ok": True, "records": records})


def cmd_validate(a):
    errors, warnings = C.validate_result(a.result, a.output_dir)
    print(json.dumps({"ok": not errors, "errors": errors,
                      "warnings": warnings}, ensure_ascii=False))
    return 0 if not errors else 1


def cmd_merge(a):
    if not os.path.exists(a.result):
        return _emit({"ok": False, "error": "result.json 不存在"}) or 2
    res = C.merge_result(a.result, a.evidence, a.spec, a.work, a.output_dir)
    return _emit({"ok": True, "status": res.get("status"),
                  "evidence": len(res.get("evidence_map", [])),
                  "provenance": len(res.get("provenance", []))})


def build_parser():
    ap = argparse.ArgumentParser(prog="main.py", description="荧光显微组图 Skill 管线")
    common = argparse.ArgumentParser(add_help=False)
    common.add_argument("--input", default="/input")
    common.add_argument("--out", default="/app/output")
    common.add_argument("--work", default="/app/work")
    sub = ap.add_subparsers(dest="cmd")

    s = sub.add_parser("scaffold", parents=[common], help="写 partial 结果骨架")
    s.set_defaults(func=cmd_scaffold)

    e = sub.add_parser("extract", parents=[common], help="发现材料并解析比例尺元数据")
    e.set_defaults(func=cmd_extract)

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

    m = sub.add_parser("merge", parents=[common], help="合并证据/导出并定 status")
    m.add_argument("--result", required=True)
    m.add_argument("--evidence", default="")
    m.add_argument("--spec", default="")
    m.add_argument("--output-dir", default="/app/output")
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
    except KeyboardInterrupt:
        print(json.dumps({"ok": False, "error": "interrupted"}, ensure_ascii=False))
        return 130
    except Exception as exc:  # noqa: BLE001 —— 顶层兜底，绝不让进程崩掉
        print(json.dumps({"ok": False, "error": "%s: %s" % (type(exc).__name__, exc)},
                         ensure_ascii=False))
        return 1


if __name__ == "__main__":
    sys.exit(main())
