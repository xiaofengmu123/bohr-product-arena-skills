#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""main.py — 科研图「文字修正与中英双语排版」Skill 入口（薄调度层）。

子命令（实现见 core_impl.py）：
  scaffold  扫描输入并落盘合法的 partial result.json 骨架（前 3 分钟必调一次）
  extract   发现材料、抽取 SVG 全部 <text> / PDF 文本，写 /app/work 清单与 plan 模板
  prepare   把 text_inventory.json 转成待填写的 plan.json（Agent 填语义字段）
  apply     把 plan.json 确定性应用到源 SVG：原位改字 + 双语 tspan + data-* 回写
  export    把 SVG 导出为 PNG/PDF（多渲染器回退，PNG 头/PDF 头真实校验）
  validate  校验 result.json 契约与产物可打开性（evidence 缺 locator/quote 即报错）
  merge     把 plan/evidence/export 合并进 result.json，自动生成 content_map 等
  pipeline  scaffold→extract→apply→export→merge→validate 一键编排

所有子命令在空输入、坏 JSON、缺参数、超大文件、缺工具时都退出 0 并写合法结果，
绝不抛异常（validate 例外：发现硬错误返回 1，但那是明确的校验信号而非崩溃）。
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
    try:
        return _emit(C.run_scaffold(a.input, a.out, a.work))
    except Exception as e:  # 兜底：任何异常也要写合法结果
        try:
            os.makedirs(a.out, exist_ok=True)
            os.makedirs(a.work, exist_ok=True)
            res = C.make_skeleton("unknown", {}, C.now_iso())
            C.add_uncertainty(res, "scaffold", "scaffold 异常: %s" % e)
            C.append_log(res, "scaffold", "异常兜底: %s" % e)
            C.save_json(os.path.join(a.out, "result.json"), res)
        except Exception:
            pass
        print(json.dumps({"ok": False, "error": str(e)}, ensure_ascii=False))
        return 0


def cmd_extract(a):
    try:
        return _emit(C.run_extract(a.input, a.out, a.work))
    except Exception as e:
        print(json.dumps({"ok": False, "error": str(e)}, ensure_ascii=False))
        return 0


def cmd_prepare(a):
    try:
        inv = C.load_json(a.inventory, {})
        texts = inv.get("texts", []) if isinstance(inv, dict) else []
        plan = C.build_plan_template(texts)
        out = a.plan_out or os.path.join(os.path.dirname(a.inventory or "") or ".", "plan.json")
        C.save_json(out, plan)
        return _emit({"ok": True, "plan": out, "entries": len(plan)})
    except Exception as e:
        print(json.dumps({"ok": False, "error": str(e)}, ensure_ascii=False))
        return 0


def cmd_apply(a):
    try:
        out_svg = a.out
        if not out_svg.lower().endswith(".svg"):
            out_svg = os.path.join(a.out, "figure.svg")
        return _emit(C.run_apply(a.plan, a.svg, out_svg, a.work))
    except Exception as e:
        print(json.dumps({"ok": False, "error": str(e)}, ensure_ascii=False))
        return 0


def cmd_export(a):
    try:
        return _emit(C.run_export(a.svg, a.out, a.work))
    except Exception as e:
        print(json.dumps({"ok": False, "error": str(e)}, ensure_ascii=False))
        return 0


def cmd_validate(a):
    try:
        r = C.run_validate(a.result, a.output_dir)
        print(json.dumps(r, ensure_ascii=False))
        return 0 if r.get("ok") else 1
    except Exception as e:
        print(json.dumps({"ok": False, "errors": [str(e)], "warnings": []}, ensure_ascii=False))
        return 1


def cmd_merge(a):
    try:
        return _emit(C.run_merge(a.result, a.plan, a.evidence, a.out, a.work))
    except Exception as e:
        print(json.dumps({"ok": False, "error": str(e)}, ensure_ascii=False))
        return 0


def cmd_pipeline(a):
    try:
        return _emit(C.run_pipeline(a.input, a.out, a.work))
    except Exception as e:
        print(json.dumps({"ok": False, "error": str(e)}, ensure_ascii=False))
        return 0


def build_parser():
    ap = argparse.ArgumentParser(
        prog="main.py",
        description="科研图文字修正与中英双语排版 Skill 管线（仅标准库）")
    common = argparse.ArgumentParser(add_help=False)
    common.add_argument("--input", default=C.DEFAULT_INPUT, help="输入目录（默认 /input）")
    common.add_argument("--out", default=C.DEFAULT_OUT, help="产物目录（默认 /app/output）")
    common.add_argument("--work", default=C.DEFAULT_WORK, help="工作目录（默认 /app/work）")
    sub = ap.add_subparsers(dest="cmd")

    s = sub.add_parser("scaffold", parents=[common], help="写 partial 结果骨架")
    s.set_defaults(func=cmd_scaffold)

    e = sub.add_parser("extract", parents=[common], help="发现材料并抽取文字")
    e.set_defaults(func=cmd_extract)

    p = sub.add_parser("prepare", parents=[common], help="inventory -> plan 模板")
    p.add_argument("--inventory", required=True)
    p.add_argument("--plan-out", dest="plan_out", default="")
    p.set_defaults(func=cmd_prepare)

    ap1 = sub.add_parser("apply", parents=[common], help="plan -> SVG")
    ap1.add_argument("--plan", required=True)
    ap1.add_argument("--svg", required=True, help="源 SVG")
    ap1.set_defaults(func=cmd_apply)

    x = sub.add_parser("export", parents=[common], help="SVG -> PNG/PDF")
    x.add_argument("--svg", required=True)
    x.set_defaults(func=cmd_export)

    v = sub.add_parser("validate", parents=[common], help="校验 result.json 与产物")
    v.add_argument("--result", required=True)
    v.add_argument("--output-dir", dest="output_dir", default=C.DEFAULT_OUT)
    v.set_defaults(func=cmd_validate)

    m = sub.add_parser("merge", parents=[common], help="合并 plan/evidence/export")
    m.add_argument("--result", required=True)
    m.add_argument("--plan", default="")
    m.add_argument("--evidence", default="")
    m.set_defaults(func=cmd_merge)

    pl = sub.add_parser("pipeline", parents=[common], help="一键编排")
    pl.set_defaults(func=cmd_pipeline)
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
