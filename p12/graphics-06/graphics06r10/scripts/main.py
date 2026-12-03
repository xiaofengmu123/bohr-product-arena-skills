#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""main.py — battery-plot-spec 的薄调度层（实现见 pipeline.py）。

子命令：
  scaffold  先落盘合法 partial 结果骨架（前 3 分钟内必须调用一次）
  extract   发现材料并解析为 dataset.json + plot_spec.json + plan.json
  check     渲染前校验列绑定/轴量纲/图例同源（快速失败）
  render    把 plot_spec + dataset 渲染为可编辑 SVG
  export    把 SVG 导出为 PNG/PDF（外部渲染器优先，纯标准库光栅化兜底）
  validate  校验 result.json 契约与产物可打开性
  merge     把 evidence_map/provenance/sources 合并进 result.json 并定 status
  run       依次执行 scaffold->extract->check->render->export->merge

默认（无子命令）：打印帮助并退出 0；不静默覆盖产物。
"""
import argparse
import json
import os
import sys

# 输出统一 UTF-8，避免 Windows GBK 控制台因箭头/中文/JSON 打印报编码错误
for _stream in (sys.stdout, sys.stderr):
    try:
        _stream.reconfigure(encoding="utf-8")
    except Exception:
        pass

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)

import pipeline as P  # noqa: E402


def cmd_scaffold(a):
    r = P.stage_scaffold(a.input, a.out, a.work)
    print(json.dumps({"ok": r["ok"], "case_id": r["case_id"]}, ensure_ascii=False))
    return 0


def cmd_extract(a):
    r = P.stage_extract(a.input, a.out, a.work)
    print(json.dumps(r, ensure_ascii=False))
    return 0


def cmd_check(a):
    r = P.stage_check(a.spec, a.dataset)
    print(json.dumps(r, ensure_ascii=False))
    return 0 if r["ok"] else 1


def cmd_render(a):
    r = P.stage_render(a.spec, a.dataset, a.svg)
    print(json.dumps(r, ensure_ascii=False))
    return 0 if r.get("ok") else 1


def cmd_export(a):
    os.makedirs(a.out, exist_ok=True)
    if not os.path.exists(a.svg):
        print(json.dumps({"ok": False, "error": "SVG 不存在: %s" % a.svg}, ensure_ascii=False))
        return 2
    records = P.export_svg(a.svg, a.out, a.work)
    P.save_json(os.path.join(a.work, "export_records.json"),
                {"svg": a.svg, "records": records, "time": P.now_iso()})
    print(json.dumps({"ok": True, "records": records}, ensure_ascii=False))
    return 0


def cmd_validate(a):
    issues, warnings = P.validate_result(a.result, a.output_dir)
    print(json.dumps({"ok": not issues, "errors": issues, "warnings": warnings},
                     ensure_ascii=False))
    return 0 if not issues else 1


def cmd_merge(a):
    if not os.path.exists(a.result):
        print(json.dumps({"ok": False, "error": "result.json 不存在"}, ensure_ascii=False))
        return 2
    res = P.merge_result(a.result, a.spec, a.work)
    print(json.dumps({"ok": True, "status": res.get("status"),
                      "evidence": len(res.get("evidence_map", [])),
                      "provenance": len(res.get("provenance", []))}, ensure_ascii=False))
    return 0


def cmd_run(a):
    r = P.stage_run(a.input, a.out, a.work)
    print(json.dumps(r, ensure_ascii=False))
    return 0 if r.get("ok") else 1


def build_parser():
    ap = argparse.ArgumentParser(prog="main.py", description="电池充放电与循环性能作图 Skill 管线")
    common = argparse.ArgumentParser(add_help=False)
    common.add_argument("--input", default="/input")
    common.add_argument("--out", default="/app/output")
    common.add_argument("--work", default="/app/work")
    sub = ap.add_subparsers(dest="cmd")

    s = sub.add_parser("scaffold", parents=[common], help="写 partial 结果骨架")
    s.set_defaults(func=cmd_scaffold)

    e = sub.add_parser("extract", parents=[common], help="发现材料并抽取建模")
    e.set_defaults(func=cmd_extract)

    c = sub.add_parser("check", parents=[common], help="渲染前校验 spec<->dataset")
    c.add_argument("--spec", required=True)
    c.add_argument("--dataset", default="")
    c.set_defaults(func=cmd_check)

    r = sub.add_parser("render", parents=[common], help="plot_spec + dataset -> SVG")
    r.add_argument("--spec", required=True)
    r.add_argument("--dataset", default="")
    r.add_argument("--svg", required=True)
    r.set_defaults(func=cmd_render)

    x = sub.add_parser("export", parents=[common], help="SVG -> PNG/PDF")
    x.add_argument("--svg", required=True)
    x.set_defaults(func=cmd_export)

    v = sub.add_parser("validate", parents=[common], help="校验 result.json 与产物")
    v.add_argument("--result", required=True)
    v.add_argument("--output-dir", default="/app/output")
    v.set_defaults(func=cmd_validate)

    m = sub.add_parser("merge", parents=[common], help="合并证据/溯源并定 status")
    m.add_argument("--result", required=True)
    m.add_argument("--spec", default="")
    m.set_defaults(func=cmd_merge)

    u = sub.add_parser("run", parents=[common], help="一键编排全流程")
    u.set_defaults(func=cmd_run)
    return ap


def main(argv=None):
    ap = build_parser()
    args = ap.parse_args(argv)
    if not getattr(args, "func", None):
        ap.print_help()
        return 0
    try:
        return args.func(args)
    except Exception as exc:
        # 兜底：尽力写一版 failed 结果，不让进程静默崩溃
        try:
            res = P.load_json(os.path.join(args.out, "result.json"))
            if res is None:
                res = P.make_skeleton({"case_id": "unknown", "case_keys": [],
                                       "output_contract": None})
            res["status"] = "failed"
            res.setdefault("errors", []).append({"stage": args.cmd, "reason": str(exc)})
            res.setdefault("change_log", []).append({
                "time": P.now_iso(), "action": "error", "detail": str(exc),
            })
            P.save_json(os.path.join(args.out, "result.json"), res)
        except Exception:
            pass
        print(json.dumps({"ok": False, "error": str(exc)}, ensure_ascii=False))
        return 1


if __name__ == "__main__":
    sys.exit(main())
