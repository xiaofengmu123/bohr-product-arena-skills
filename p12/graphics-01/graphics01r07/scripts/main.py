#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""main.py — figure-series-unifier Skill 入口（薄调度层，实现见 core.py）。

子命令：
  scaffold   先落盘合法 partial/insufficient 骨架（前 3 分钟内必须调用一次）
  inspect    发现并分类 /input 材料，写 /app/work/inventory.json
  init       在工作目录写 style_config.json / asset_mapping.json / figure_spec.json 模板
  render     figure_spec.json + style_config.json → 分层可编辑 SVG
  validate   校验 result.json 契约与产物可打开性（失败退出码 1）
  finalize   把 evidence/asset_mapping/style_config/spec 合并进 result.json

默认（无子命令）：打印帮助并退出 0。所有命令缺省 --input/--out/--work。
鲁棒性：任何阶段异常都写成合法 JSON 结果，不崩溃、不静默覆盖既有产物。
"""
import argparse
import json
import os
import sys

HERE = os.path.dirname(os.path.abspath(__file__))
if HERE not in sys.path:
    sys.path.insert(0, HERE)

import core as C  # noqa: E402


def _emit(obj):
    print(json.dumps(obj, ensure_ascii=False))
    return 0


def cmd_scaffold(a):
    case_path, _task, _materials, warnings = C.discover_inputs(a.input)
    summary, cwarn = C.scan_case(case_path)
    res = C.make_skeleton(summary, C.now_iso())
    for w in warnings + cwarn:
        res["errors"].append(w)
    res.setdefault("errors", [])
    os.makedirs(a.out, exist_ok=True)
    os.makedirs(a.work, exist_ok=True)
    out_path = os.path.join(a.out, "result.json")
    werr = C.write_json(out_path, res)
    if werr:
        # 写盘失败也要退出 0：降级为最小合法产物，并如实记录
        res["errors"].append(werr)
        return _emit({"ok": False, "case_id": res["case_id"],
                      "status": res["status"], "out": out_path,
                      "error": werr, "contract_keys": res["runtime"]["case_keys"]})
    return _emit({"ok": True, "case_id": res["case_id"], "status": res["status"],
                  "out": out_path,
                  "contract_keys": res["runtime"]["case_keys"]})


def cmd_inspect(a):
    case_path, task_path, materials, warnings = C.discover_inputs(a.input)
    summary, cwarn = C.scan_case(case_path)
    items = []
    degradations = []
    for m in materials:
        try:
            size = os.path.getsize(m)
        except OSError:
            size = -1
        kind = C.classify_material(m)
        note = None
        if size < 0:
            note = "stat failed"
        elif kind == "text" and size > C.MAX_TEXT_BYTES:
            note = "text file exceeds {} bytes; will be skipped on read".format(
                C.MAX_TEXT_BYTES)
            degradations.append({"path": m, "reason": note})
        items.append({"path": m, "rel": os.path.relpath(m, a.input),
                      "kind": kind, "bytes": size, "note": note})
    report = {"case": summary, "case_path": case_path, "task_path": task_path,
              "materials": items, "warnings": warnings + cwarn,
              "degradations": degradations,
              "counts": {"materials": len(items),
                         "images": sum(1 for i in items if i["kind"] in ("image", "vector")),
                         "text": sum(1 for i in items if i["kind"] == "text"),
                         "pdf": sum(1 for i in items if i["kind"] == "pdf")}}
    os.makedirs(a.work, exist_ok=True)
    C.write_json(os.path.join(a.work, "inventory.json"), report)
    # 骨架以 case_id 为准；已存在的正式产物不覆盖
    result_path = os.path.join(a.out, "result.json")
    if not os.path.exists(result_path):
        os.makedirs(a.out, exist_ok=True)
        res = C.make_skeleton(summary, C.now_iso())
        for w in warnings + cwarn:
            res["errors"].append(w)
        res.setdefault("errors", [])
        C.write_json(result_path, res)
    return _emit({"ok": True, "materials": len(items),
                  "counts": report["counts"],
                  "degradations": len(degradations),
                  "report": os.path.join(a.work, "inventory.json")})


def cmd_init(a):
    os.makedirs(a.work, exist_ok=True)
    paths = {}
    templates = (("style_config.json", C.default_style()),
                 ("asset_mapping.json", C.default_asset_mapping()),
                 ("figure_spec.json", C.default_spec()))
    for name, obj in templates:
        p = os.path.join(a.work, name)
        if not os.path.exists(p):
            C.write_json(p, obj)
        paths[name] = p
    return _emit({"ok": True, "templates": paths})


def cmd_render(a):
    spec, err = C.load_json_robust(a.spec)
    if err:
        return _emit({"ok": False, "error": err})
    style = C.default_style()
    if a.style and os.path.isfile(a.style):
        s, serr = C.load_json_robust(a.style)
        if serr:
            return _emit({"ok": False, "error": "style unreadable: {}".format(serr)})
        if isinstance(s, dict):
            style = s
    os.makedirs(a.out, exist_ok=True)
    produced, rerr = C.render_svgs(spec, style, a.out)
    if rerr:
        return _emit({"ok": False, "error": rerr, "produced": produced})
    return _emit({"ok": True, "produced": produced, "dir": a.out})


def cmd_validate(a):
    case_path, _task, _mats, _warns = C.discover_inputs(a.input)
    summary, _cw = C.scan_case(case_path)
    errors, warnings = C.validate_result(a.result, a.output_dir,
                                         summary.get("contract_keys"))
    _emit({"ok": not errors, "errors": errors, "warnings": warnings})
    return 0 if not errors else 1


def cmd_finalize(a):
    res, err = C.finalize_result(a.result, a.evidence, a.assets, a.style,
                                 a.spec, a.out)
    if err:
        return _emit({"ok": False, "error": err})
    return _emit({"ok": True, "status": res.get("status"),
                  "evidence": len(res.get("evidence_map", [])),
                  "figures": len(res.get("figures", [])),
                  "primary_outputs": len(res.get("primary_outputs", []))})


def build_parser():
    ap = argparse.ArgumentParser(
        prog="main.py",
        description="系列科研图素材与风格统一 Skill 管线")
    common = argparse.ArgumentParser(add_help=False)
    common.add_argument("--input", default=C.DEFAULT_INPUT)
    common.add_argument("--out", default=C.DEFAULT_OUTPUT)
    common.add_argument("--work", default=C.DEFAULT_WORK)
    sub = ap.add_subparsers(dest="cmd")

    s = sub.add_parser("scaffold", parents=[common],
                       help="写 partial/insufficient 结果骨架")
    s.set_defaults(func=cmd_scaffold)

    i = sub.add_parser("inspect", parents=[common], help="发现并分类输入材料")
    i.set_defaults(func=cmd_inspect)

    n = sub.add_parser("init", parents=[common], help="写 style/asset/spec 模板")
    n.set_defaults(func=cmd_init)

    r = sub.add_parser("render", parents=[common], help="spec+style → SVG")
    r.add_argument("--spec", required=True)
    r.add_argument("--style", default="")
    r.set_defaults(func=cmd_render)

    v = sub.add_parser("validate", parents=[common], help="校验 result.json 与产物")
    v.add_argument("--result", required=True)
    v.add_argument("--output-dir", default=C.DEFAULT_OUTPUT)
    v.set_defaults(func=cmd_validate)

    f = sub.add_parser("finalize", parents=[common], help="合并进 result.json")
    f.add_argument("--result", required=True)
    f.add_argument("--evidence", default="")
    f.add_argument("--assets", default="")
    f.add_argument("--style", default="")
    f.add_argument("--spec", default="")
    f.set_defaults(func=cmd_finalize)
    return ap


def main(argv=None):
    ap = build_parser()
    a = ap.parse_args(argv)
    if not getattr(a, "cmd", None):
        ap.print_help()
        return 0
    try:
        return a.func(a)
    except Exception as e:  # noqa: BLE001 —— 顶层兜底，绝不把异常抛给 Harness
        return _emit({"ok": False, "uncaught_error": "{}: {}".format(
            type(e).__name__, e)})


if __name__ == "__main__":
    sys.exit(main())
