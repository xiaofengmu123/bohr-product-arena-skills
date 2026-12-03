#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""main.py — thin CLI dispatcher for series-figure-style-engine.

Subcommands
-----------
scaffold   write a valid partial/insufficient result skeleton (call first,
           within the first 3 minutes; never crashes, never overwrites a
           richer result already produced)
inspect    discover and classify /input materials -> work/inventory.json
init       write editable style_config.json / asset_mapping.json templates
render     figure_spec.json + style_config.json -> deterministic editable SVG
validate   check result.json contract, output files and evidence entries
finalize   merge evidence/asset/style/spec into result.json and set status

All commands degrade gracefully: empty input, bad JSON and bad encodings are
recorded in errors/degradations and return exit code 0 (validate returns 1
only when a real contract violation is detected).
"""

import argparse
import json
import os
import sys

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)

import core as C  # noqa: E402


def _emit(obj, code=0):
    print(json.dumps(obj, ensure_ascii=False))
    return code


def _common_defaults(args):
    return args


def cmd_scaffold(args):
    case_path, _task, _materials, warnings = C.discover_inputs(args.input)
    summary, cwarn = C.scan_case(case_path)
    has_case = os.path.isfile(case_path)
    res = C.make_skeleton(summary, C.now_iso(), has_case=has_case)
    for w in warnings + cwarn:
        res["errors"].append(w)
    os.makedirs(args.out, exist_ok=True)
    os.makedirs(args.work, exist_ok=True)
    out_path = os.path.join(args.out, "result.json")
    if os.path.isfile(out_path):
        existing, _ = C.read_json_safe(out_path)
        # Never clobber an existing result (including an in-progress partial one);
        # overwrite only to recover from an unreadable/corrupt file.
        if isinstance(existing, dict):
            return _emit({"ok": True, "kept_existing": True, "out": out_path,
                          "status": existing.get("status")})
    C.write_json(out_path, res)
    return _emit({"ok": True, "case_id": res["case_id"], "status": res["status"],
                  "out": out_path, "contract_keys": res["runtime"]["case_keys"]})


def cmd_inspect(args):
    case_path, task_path, materials, warnings = C.discover_inputs(args.input)
    summary, cwarn = C.scan_case(case_path)
    items = []
    for mat in materials:
        try:
            size = os.path.getsize(mat)
        except OSError:
            size = -1
        items.append({"path": mat, "rel": os.path.relpath(mat, args.input),
                      "kind": C.classify_material(mat), "bytes": size})
    report = {
        "case": {"case_id": summary["case_id"], "case_path": case_path},
        "task_path": task_path,
        "materials": items,
        "warnings": warnings + cwarn,
        "counts": {
            "materials": len(items),
            "images": sum(1 for i in items if i["kind"] in ("image", "vector")),
            "text": sum(1 for i in items if i["kind"] == "text"),
            "pdf": sum(1 for i in items if i["kind"] == "pdf"),
        },
    }
    os.makedirs(args.work, exist_ok=True)
    C.write_json(os.path.join(args.work, "inventory.json"), report)
    result_path = os.path.join(args.out, "result.json")
    if not os.path.isfile(result_path):
        os.makedirs(args.out, exist_ok=True)
        C.write_json(result_path, C.make_skeleton(summary, C.now_iso(),
                                                  has_case=os.path.isfile(case_path)))
    return _emit({"ok": True, "materials": len(items),
                  "counts": report["counts"],
                  "report": os.path.join(args.work, "inventory.json")})


def cmd_init(args):
    os.makedirs(args.work, exist_ok=True)
    style_path = os.path.join(args.work, "style_config.json")
    assets_path = os.path.join(args.work, "asset_mapping.json")
    if not os.path.isfile(style_path):
        C.write_json(style_path, C.default_style())
    if not os.path.isfile(assets_path):
        C.write_json(assets_path, {
            "schema": C.SCHEMA_ASSET,
            "assets": [],
            "stage_mapping": [],
            "_note": "assets: register given materials; stage_mapping: "
                     "figure_id -> list of asset_id used",
        })
    return _emit({"ok": True, "style": style_path, "assets": assets_path})


def cmd_render(args):
    os.makedirs(args.out, exist_ok=True)
    produced, err = C.render_svgs(args.spec, args.style, args.out)
    if err:
        return _emit({"ok": False, "error": err}, code=1)
    return _emit({"ok": True, "produced": produced, "dir": args.out})


def cmd_validate(args):
    case_path, _task, _mats, _warns = C.discover_inputs(args.input)
    summary, _cw = C.scan_case(case_path)
    errors, warnings = C.validate_result(
        args.result, args.output_dir, C.contract_keys(summary.get("output_contract")))
    _emit({"ok": not errors, "errors": errors, "warnings": warnings})
    return 0 if not errors else 1


def cmd_finalize(args):
    case_path, _task, _mats, _warns = C.discover_inputs(args.input)
    summary, _cw = C.scan_case(case_path)
    res, err = C.finalize_result(
        args.result, args.evidence, args.assets, args.style, args.spec, args.out,
        C.contract_keys(summary.get("output_contract")))
    if err:
        return _emit({"ok": False, "error": err}, code=1)
    return _emit({"ok": True, "status": res.get("status"),
                  "evidence": len(res.get("evidence_map", [])),
                  "figures": len(res.get("figures", [])),
                  "primary_outputs": len(res.get("primary_outputs", []))})


def cmd_version(_args):
    return _emit({"name": "series-figure-style-engine", "version": "3.0.0"})


def build_parser():
    ap = argparse.ArgumentParser(
        prog="main.py",
        description="系列科研图风格统一 Skill 确定性管线")
    common = argparse.ArgumentParser(add_help=False)
    common.add_argument("--input", default="/input")
    common.add_argument("--out", default="/app/output")
    common.add_argument("--work", default="/app/work")
    sub = ap.add_subparsers(dest="cmd")

    s = sub.add_parser("scaffold", parents=[common],
                       help="写 partial/insufficient 结果骨架（前 3 分钟内调用）")
    s.set_defaults(func=cmd_scaffold)

    i = sub.add_parser("inspect", parents=[common], help="发现并分类输入材料")
    i.set_defaults(func=cmd_inspect)

    n = sub.add_parser("init", parents=[common],
                       help="写 style_config/asset_mapping 模板")
    n.set_defaults(func=cmd_init)

    r = sub.add_parser("render", parents=[common], help="spec+style -> SVG")
    r.add_argument("--spec", required=True)
    r.add_argument("--style", default="")
    r.set_defaults(func=cmd_render)

    v = sub.add_parser("validate", parents=[common], help="校验 result.json 与产物")
    v.add_argument("--result", required=True)
    v.add_argument("--output-dir", default="/app/output")
    v.set_defaults(func=cmd_validate)

    f = sub.add_parser("finalize", parents=[common], help="合并进 result.json")
    f.add_argument("--result", required=True)
    f.add_argument("--evidence", default="")
    f.add_argument("--assets", default="")
    f.add_argument("--style", default="")
    f.add_argument("--spec", default="")
    f.set_defaults(func=cmd_finalize)

    ver = sub.add_parser("version", parents=[common], help="打印版本")
    ver.set_defaults(func=cmd_version)
    return ap


def main(argv=None):
    ap = build_parser()
    args = ap.parse_args(argv)
    if not getattr(args, "cmd", None):
        ap.print_help()
        return 0
    try:
        return args.func(args)
    except Exception as exc:  # pragmatic safety net: never leave a bare traceback
        sys.stderr.write(f"main.py: unexpected error: {exc}\n")
        return 1


if __name__ == "__main__":
    sys.exit(main())
