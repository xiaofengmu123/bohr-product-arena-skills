#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""main.py — series-figure-unifier 的薄调度层（实现见 core_impl.py）。

子命令：
  scaffold  先落盘合法 partial 结果骨架（前 3 分钟内必须调用一次）
  extract   发现材料并抽取 case.json/task.md 摘要与图像清单
  prompt    把 style_spec.json 组装为逐图统一生图提示词
  merge     把 style_spec / evidence_map 合并进 result.json
  validate  校验 result.json 契约与产物可打开性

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


def cmd_scaffold(a):
    os.makedirs(a.out, exist_ok=True)
    os.makedirs(a.work, exist_ok=True)
    case_path, task_path, _materials, _warnings = C.discover_inputs(a.input)
    summary = C.scan_cases_and_tasks(case_path, task_path)
    res = C.make_skeleton(summary, C.now_iso())
    if not summary.get("case_keys") and summary["case_id"] == "unknown":
        res["uncertainty"].append({
            "item": "case.json",
            "reason": "未找到 /input/case.json 或为空",
            "impact": "无案例标识，无法继续抽取",
            "mitigation": "补足输入后重跑 scaffold",
        })
    out_path = os.path.join(a.out, "result.json")
    C.save_json(out_path, res)
    _emit({"ok": True, "case_id": res["case_id"], "out": out_path})
    return 0


def cmd_extract(a):
    os.makedirs(a.work, exist_ok=True)
    case_path, task_path, materials, warnings = C.discover_inputs(a.input)
    summary = C.scan_cases_and_tasks(case_path, task_path)
    report = C.build_extraction_report(case_path, task_path, materials,
                                       a.input, summary, warnings)
    C.save_json(os.path.join(a.work, "extraction_report.json"), report)
    result_path = os.path.join(a.out, "result.json")
    if not os.path.exists(result_path):
        res = C.make_skeleton(summary, C.now_iso())
        C.save_json(result_path, res)
    _emit({"ok": True, "materials": len(materials),
           "images": len(report["images"]), "pdfs": len(report["pdfs"]),
           "warnings": warnings,
           "report": os.path.join(a.work, "extraction_report.json")})
    return 0


def cmd_prompt(a):
    spec = C.load_json(a.spec)
    if not isinstance(spec, dict):
        _emit({"ok": False, "error": "spec 缺失或不可解析: %s" % a.spec})
        return 2
    prompts = C.build_prompts(spec)
    out_dir = os.path.dirname(os.path.abspath(a.out))
    os.makedirs(out_dir, exist_ok=True)
    C.save_json(a.out, prompts)
    _emit({"ok": True, "out": a.out,
           "figures": len(prompts.get("figures", [])),
           "style_block_present": bool(prompts.get("style_block"))})
    return 0


def cmd_merge(a):
    if not os.path.exists(a.result):
        _emit({"ok": False, "error": "result.json 不存在: %s" % a.result})
        return 2
    res = C.merge_result(a.result, a.spec, a.evidence, a.output_dir)
    _emit({"ok": True, "status": res.get("status"),
           "evidence": len(res.get("evidence_map", [])),
           "asset_mapping": len(res.get("asset_mapping", [])),
           "provenance": len(res.get("provenance", []))})
    return 0


def cmd_validate(a):
    errors, warnings = C.validate_result(a.result, a.output_dir)
    _emit({"ok": not errors, "errors": errors, "warnings": warnings})
    return 0 if not errors else 1


def build_parser():
    ap = argparse.ArgumentParser(
        prog="main.py", description="系列科研插图·素材与风格统一管线")
    common = argparse.ArgumentParser(add_help=False)
    common.add_argument("--input", default="/input")
    common.add_argument("--out", default="/app/output")
    common.add_argument("--work", default="/app/work")
    sub = ap.add_subparsers(dest="cmd")

    s = sub.add_parser("scaffold", parents=[common], help="写 partial 结果骨架")
    s.set_defaults(func=cmd_scaffold)

    e = sub.add_parser("extract", parents=[common], help="发现材料并抽取摘要")
    e.set_defaults(func=cmd_extract)

    p = sub.add_parser("prompt", help="style_spec -> 生图提示词")
    p.add_argument("--spec", required=True)
    p.add_argument("--out", required=True, help="prompts JSON 输出路径")
    p.set_defaults(func=cmd_prompt)

    m = sub.add_parser("merge", parents=[common], help="合并 spec/evidence 进 result")
    m.add_argument("--result", required=True)
    m.add_argument("--spec", default="")
    m.add_argument("--evidence", default="")
    m.add_argument("--output-dir", default="/app/output")
    m.set_defaults(func=cmd_merge)

    v = sub.add_parser("validate", parents=[common], help="校验 result.json 与产物")
    v.add_argument("--result", required=True)
    v.add_argument("--output-dir", default="/app/output")
    v.set_defaults(func=cmd_validate)
    return ap


def main(argv=None):
    ap = build_parser()
    a = ap.parse_args(argv)
    if not getattr(a, "func", None):
        ap.print_help()
        return 0
    try:
        return a.func(a)
    except Exception as exc:  # 不让单步异常打断整条管线
        _emit({"ok": False, "error": "%s: %s" % (type(exc).__name__, exc)})
        return 3


if __name__ == "__main__":
    sys.exit(main())
