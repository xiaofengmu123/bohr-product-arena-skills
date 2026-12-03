#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""main.py — 荧光显微组图与比例尺 Skill 入口（薄调度层，实现见 core_impl.py）。

子命令：
  scaffold  先落盘合法 partial 结果骨架（前 3 分钟内必须先调用一次）
  extract   发现材料，抽取图像头/元数据中的像素尺寸与比例尺事实
  render    把 figure_spec.json 渲染为分层可编辑 SVG
  export    把 SVG 导出为 PNG/PDF 并测量参数
  validate  校验 result.json 契约与产物可打开性
  merge     合并 evidence_map / provenance / 导出记录，置终版 status

默认（无子命令）打印帮助并退出 0；不静默覆盖产物。全部路径用相对路径调用。
"""
import argparse
import json
import os
import sys

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)

import core_impl as C  # noqa: E402


def _print(obj):
    print(json.dumps(obj, ensure_ascii=False))


def cmd_scaffold(a):
    res = C.run_scaffold(a.input, a.out, a.work)
    _print({"ok": True, "case_id": res["case_id"], "out": res["out"]})
    return 0


def cmd_extract(a):
    res = C.run_extract(a.input, a.out, a.work)
    _print({"ok": res.get("ok", True), **res})
    return 0


def cmd_render(a):
    res = C.run_render(a.spec, a.out)
    if not res.get("ok"):
        _print({"ok": False, "error": res.get("error")})
        return 2
    _print({"ok": True, **res})
    return 0


def cmd_export(a):
    records = C.run_export(a.svg, a.out, a.work)
    _print({"ok": True, "records": records})
    return 0


def cmd_validate(a):
    issues, warnings = C.run_validate(a.result, a.output_dir)
    _print({"ok": not issues, "errors": issues, "warnings": warnings})
    return 0 if not issues else 1


def cmd_merge(a):
    res = C.run_merge(a.result, a.evidence, a.spec, a.out, a.work)
    _print({"ok": True, "status": res.get("status"),
            "evidence": len(res.get("evidence_map", [])),
            "provenance": len(res.get("provenance", []))})
    return 0


def build_parser():
    ap = argparse.ArgumentParser(
        prog="main.py",
        description="荧光显微组图与比例尺 Skill 管线（仅标准库）")
    common = argparse.ArgumentParser(add_help=False)
    common.add_argument("--input", default="/input")
    common.add_argument("--case", default="/input/case.json")
    common.add_argument("--out", default="/app/output")
    common.add_argument("--work", default="/app/work")
    sub = ap.add_subparsers(dest="cmd")

    s = sub.add_parser("scaffold", parents=[common], help="写 partial 骨架")
    s.set_defaults(func=cmd_scaffold)

    e = sub.add_parser("extract", parents=[common],
                       help="发现材料并抽取像素尺寸/比例尺事实")
    e.set_defaults(func=cmd_extract)

    r = sub.add_parser("render", parents=[common],
                       help="figure_spec.json -> SVG")
    r.add_argument("--spec", required=True)
    r.add_argument("--svg", dest="out", required=True)
    r.set_defaults(func=cmd_render)

    x = sub.add_parser("export", parents=[common], help="SVG -> PNG/PDF")
    x.add_argument("--svg", required=True)
    x.set_defaults(func=cmd_export)

    v = sub.add_parser("validate", parents=[common],
                       help="校验 result.json 与产物")
    v.add_argument("--result", required=True)
    v.add_argument("--output-dir", default="/app/output")
    v.set_defaults(func=cmd_validate)

    m = sub.add_parser("merge", parents=[common], help="合并并终版收尾")
    m.add_argument("--result", required=True)
    m.add_argument("--evidence", default="")
    m.add_argument("--spec", default="")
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
        _print({"ok": False, "error": "interrupted"})
        return 130
    except Exception as exc:  # 任何意外都不允许带堆栈崩溃
        _print({"ok": False, "error": "%s: %s" % (type(exc).__name__, exc)})
        return 2


if __name__ == "__main__":
    sys.exit(main())
