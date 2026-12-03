#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""main.py — 关系图箭头校正与版面重排 Skill 入口（薄调度层，实现见 core_impl.py）。

子命令：
  scaffold  先落盘合法 partial 结果骨架（前 3 分钟内必须调用一次）
  extract   发现材料并建立来源索引（逐字引文核验用）
  check     校验 model.json 的结构与证据溯源（quote/locator 必填、逐字子串）
  render    把 model.json 渲染为分层可编辑 SVG
  verify    回读核对 SVG（覆盖/符号语义/箭头尖端几何方向/包含/图例/证据互指）
  export    SVG -> PNG/PDF（外部渲染器降级链 -> 纯标准库兜底）
  merge     把 model/evidence/verify/export 组装进 result.json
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

# 统一 UTF-8 输出，避免管道/控制台在不同平台的编码不一致
for _s in (sys.stdout, sys.stderr):
    try:
        _s.reconfigure(encoding="utf-8", errors="replace")
    except Exception:
        pass


def _emit(obj):
    print(json.dumps(obj, ensure_ascii=False))


def cmd_scaffold(a):
    os.makedirs(a.out, exist_ok=True)
    os.makedirs(a.work, exist_ok=True)
    case_path, task_path, _m, _w = C.discover_inputs(a.input)
    summary = C.scan_case(case_path, task_path)
    res = C.make_skeleton(summary, C.now_iso())
    out_path = os.path.join(a.out, "result.json")
    C.save_json(out_path, res)
    _emit({"ok": True, "case_id": res["case_id"], "out": out_path,
           "contract_keys": summary.get("contract_keys", [])})
    return 0


def cmd_extract(a):
    os.makedirs(a.work, exist_ok=True)
    case_path, task_path, materials, warnings = C.discover_inputs(a.input)
    summary = C.scan_case(case_path, task_path)
    index = C.build_sources_index(materials, a.input)
    index["case"] = summary
    index["warnings"] += warnings
    C.save_json(os.path.join(a.work, "sources_index.json"), index)
    result_path = os.path.join(a.out, "result.json")
    if not os.path.exists(result_path):
        C.save_json(result_path, C.make_skeleton(summary, C.now_iso()))
    _emit({"ok": True, "materials": len(materials),
           "sources": len(index["sources"]),
           "ocr_needed": [s["rel"] for s in index["sources"]
                          if s.get("status") == "no_text"],
           "index": os.path.join(a.work, "sources_index.json")})
    return 0


def cmd_check(a):
    model = C.load_json(a.model)
    if model is None:
        _emit({"ok": False, "error": "model.json 缺失或不可解析: %s" % a.model})
        return 2
    index = C.load_json(a.index) if a.index else None
    errors, warnings = C.check_model(model, index)
    _emit({"ok": not errors, "errors": errors, "warnings": warnings,
           "error_count": len(errors), "warning_count": len(warnings)})
    return 0 if not errors else 1


def cmd_render(a):
    model = C.load_json(a.model)
    if model is None:
        _emit({"ok": False, "error": "model.json 缺失或不可解析: %s" % a.model})
        return 2
    os.makedirs(os.path.dirname(os.path.abspath(a.svg)) or ".", exist_ok=True)
    lay = C.render_svg(model, a.svg, a.report)
    _emit({"ok": True, "out": a.svg, "nodes": len(lay["nodes"]),
           "edges": len(lay["edges"]), "groups": len(lay["groups"]),
           "canvas": lay["canvas"], "layout_warnings": lay["warnings"]})
    return 0


def cmd_verify(a):
    if not os.path.exists(a.model) or not os.path.exists(a.svg):
        _emit({"ok": False, "error": "model 或 svg 不存在"})
        return 2
    summary = C.verify_svg(a.model, a.svg, a.report)
    _emit({"ok": summary["fail"] == 0, "pass": summary["pass"],
           "fail": summary["fail"], "warn": summary["warn"],
           "out": a.out, "items": summary["items"]})
    return 0 if summary["fail"] == 0 else 1


def cmd_export(a):
    if not os.path.exists(a.svg):
        _emit({"ok": False, "error": "SVG 不存在: %s" % a.svg})
        return 2
    records = C.export_svg(a.svg, a.out, a.work, a.scale)
    _emit({"ok": True, "records": records,
           "failed": [r for r in records if r.get("status") == "failed"]})
    return 0


def cmd_merge(a):
    if not os.path.exists(a.result):
        _emit({"ok": False, "error": "result.json 不存在: %s" % a.result})
        return 2
    res = C.merge_result(a.result, a.model, a.verify, a.export, a.out)
    _emit({"ok": True, "status": res.get("status"),
           "evidence": len(res.get("evidence_map", [])),
           "provenance": len(res.get("provenance", [])),
           "export_files": len(res.get("export_files", []))})
    return 0


def cmd_validate(a):
    errors, warnings = C.validate_result(a.result, a.case, a.output_dir)
    _emit({"ok": not errors, "errors": errors, "warnings": warnings})
    return 0 if not errors else 1


def build_parser():
    ap = argparse.ArgumentParser(
        prog="main.py", description="关系图箭头校正与版面重排 Skill 管线")
    common = argparse.ArgumentParser(add_help=False)
    common.add_argument("--input", default="/input")
    common.add_argument("--out", default="/app/output")
    common.add_argument("--work", default="/app/work")
    sub = ap.add_subparsers(dest="cmd")

    s = sub.add_parser("scaffold", parents=[common], help="写 partial 结果骨架")
    s.set_defaults(func=cmd_scaffold)

    e = sub.add_parser("extract", parents=[common], help="发现材料并建来源索引")
    e.set_defaults(func=cmd_extract)

    c = sub.add_parser("check", parents=[common], help="校验 model.json")
    c.add_argument("--model", required=True)
    c.add_argument("--index", default="")
    c.set_defaults(func=cmd_check)

    r = sub.add_parser("render", parents=[common], help="model.json -> SVG")
    r.add_argument("--model", required=True)
    r.add_argument("--svg", required=True)
    r.add_argument("--report", default="")
    r.set_defaults(func=cmd_render)

    v = sub.add_parser("verify", parents=[common], help="回读核对 SVG")
    v.add_argument("--model", required=True)
    v.add_argument("--svg", required=True)
    v.add_argument("--report", default="")
    v.set_defaults(func=cmd_verify)

    x = sub.add_parser("export", parents=[common], help="SVG -> PNG/PDF")
    x.add_argument("--svg", required=True)
    x.add_argument("--scale", type=float, default=None)
    x.set_defaults(func=cmd_export)

    m = sub.add_parser("merge", parents=[common], help="组装 result.json")
    m.add_argument("--result", required=True)
    m.add_argument("--model", required=True)
    m.add_argument("--verify", default="")
    m.add_argument("--export", default="")
    m.set_defaults(func=cmd_merge)

    val = sub.add_parser("validate", parents=[common], help="校验 result.json 契约")
    val.add_argument("--result", required=True)
    val.add_argument("--case", default="/input/case.json")
    val.add_argument("--output-dir", default="/app/output")
    val.set_defaults(func=cmd_validate)
    return ap


def main(argv=None):
    ap = build_parser()
    a = ap.parse_args(argv)
    if not getattr(a, "func", None):
        ap.print_help()
        return 0
    try:
        return a.func(a)
    except Exception as exc:
        _emit({"ok": False, "error": "%s: %s" % (type(exc).__name__, exc)})
        return 3


if __name__ == "__main__":
    sys.exit(main())
