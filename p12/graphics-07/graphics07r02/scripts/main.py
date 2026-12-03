#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""main.py — 荧光显微组图与比例尺 Skill 的薄调度层（实现见 pipeline.py）。

子命令：
  scaffold  先落盘合法 partial 结果骨架（前 3 分钟内必须调用一次）
  inspect   发现图像材料并读图像头/元数据 → image_manifest.json + 证据
  compose   通道伪彩色/加权合并/裁剪/缩放 → panels/*.png + panels_map/scale_map
  check     渲染前校验 spec（比例尺物理量纲/通道/图例同源，快速失败）
  render    spec + manifest + panels_map → 分层可编辑 SVG
  export    SVG → PNG/PDF（外部渲染器优先，缺失时如实记 failed）
  validate  校验 result.json 契约与产物可打开性
  finalize  合并 evidence/provenance/sources 并定 status
  run       scaffold→inspect，若 figure_spec.json 已存在则续跑 compose→export

默认（无子命令）：打印帮助并退出 0；不静默覆盖产物。
"""
import argparse
import json
import os
import sys

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)

import pipeline as P  # noqa: E402


def _print(obj):
    print(json.dumps(obj, ensure_ascii=False))


def cmd_scaffold(a):
    r = P.stage_scaffold(a.input, a.out, a.work)
    _print({"ok": r["ok"], "case_id": r["case_id"], "status": r["status"]})
    return 0


def cmd_inspect(a):
    r = P.stage_inspect(a.input, a.out, a.work)
    _print(r)
    return 0 if r.get("ok") else 1


def cmd_compose(a):
    if not os.path.exists(a.spec):
        _print({"ok": False, "error": "spec 不存在: %s" % a.spec})
        return 2
    r = P.stage_compose(a.spec, a.manifest, a.out, a.work)
    _print(r)
    return 0 if r.get("ok") else 1


def cmd_check(a):
    r = P.stage_check(a.spec, a.manifest)
    _print(r)
    return 0 if r.get("ok") else 1


def cmd_render(a):
    r = P.stage_render(a.spec, a.manifest, a.panels_map, a.scale_map, a.svg)
    _print(r)
    return 0 if r.get("ok") else 1


def cmd_export(a):
    os.makedirs(a.out, exist_ok=True)
    if not os.path.exists(a.svg):
        _print({"ok": False, "error": "SVG 不存在: %s" % a.svg})
        return 2
    records = P.export_svg(a.svg, a.out, a.work)
    P.save_json(os.path.join(a.work, "export_records.json"),
                {"svg": a.svg, "records": records, "time": P.now_iso()})
    _print({"ok": True, "records": records})
    return 0


def cmd_validate(a):
    issues, warnings = P.validate_result(a.result, a.output_dir)
    _print({"ok": not issues, "errors": issues, "warnings": warnings})
    return 0 if not issues else 1


def cmd_finalize(a):
    if not os.path.exists(a.result):
        _print({"ok": False, "error": "result.json 不存在"})
        return 2
    res = P.merge_result(a.result, a.evidence, a.spec, a.work)
    _print({"ok": True, "status": res.get("status"),
            "evidence": len(res.get("evidence_map", [])),
            "provenance": len(res.get("provenance", []))})
    return 0


def cmd_run(a):
    r = P.stage_run(a.input, a.out, a.work)
    _print(r)
    return 0 if r.get("ok") else 1


def build_parser():
    ap = argparse.ArgumentParser(prog="main.py",
                                 description="荧光显微组图与比例尺 Skill 管线")
    common = argparse.ArgumentParser(add_help=False)
    common.add_argument("--input", default="/input")
    common.add_argument("--out", default="/app/output")
    common.add_argument("--work", default="/app/work")
    sub = ap.add_subparsers(dest="cmd")

    s = sub.add_parser("scaffold", parents=[common], help="写 partial 结果骨架")
    s.set_defaults(func=cmd_scaffold)

    e = sub.add_parser("inspect", parents=[common], help="发现图像并读头/元数据")
    e.set_defaults(func=cmd_inspect)

    c = sub.add_parser("compose", parents=[common], help="通道合并/裁剪/缩放")
    c.add_argument("--spec", required=True)
    c.add_argument("--manifest", default="/app/work/image_manifest.json")
    c.set_defaults(func=cmd_compose)

    k = sub.add_parser("check", parents=[common], help="渲染前校验 spec")
    k.add_argument("--spec", required=True)
    k.add_argument("--manifest", default="/app/work/image_manifest.json")
    k.set_defaults(func=cmd_check)

    r = sub.add_parser("render", parents=[common], help="spec -> figure.svg")
    r.add_argument("--spec", required=True)
    r.add_argument("--manifest", default="/app/work/image_manifest.json")
    r.add_argument("--panels-map", default="/app/work/panels_map.json")
    r.add_argument("--scale-map", default="/app/work/scale_map.json")
    r.add_argument("--svg", required=True)
    r.set_defaults(func=cmd_render)

    x = sub.add_parser("export", parents=[common], help="SVG -> PNG/PDF")
    x.add_argument("--svg", required=True)
    x.set_defaults(func=cmd_export)

    v = sub.add_parser("validate", parents=[common], help="校验 result.json 与产物")
    v.add_argument("--result", required=True)
    v.add_argument("--output-dir", default="/app/output")
    v.set_defaults(func=cmd_validate)

    m = sub.add_parser("finalize", parents=[common], help="合并证据并定 status")
    m.add_argument("--result", required=True)
    m.add_argument("--evidence", default="")
    m.add_argument("--spec", default="")
    m.set_defaults(func=cmd_finalize)

    u = sub.add_parser("run", parents=[common], help="一键编排")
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
    except Exception as exc:  # 兜底：尽力写 failed 结果，不静默崩溃
        try:
            res_path = os.path.join(args.out, "result.json")
            res = P.load_json(res_path)
            if res is None:
                res = P.make_skeleton({"case_id": "unknown", "case_keys": [],
                                       "output_contract": None})
            res["status"] = "failed"
            res.setdefault("errors", []).append({"stage": args.cmd, "reason": str(exc)})
            res.setdefault("change_log", []).append(
                {"time": P.now_iso(), "action": "error", "detail": str(exc)})
            P.save_json(res_path, res)
        except Exception:
            pass
        _print({"ok": False, "error": str(exc)})
        return 1


if __name__ == "__main__":
    sys.exit(main())
