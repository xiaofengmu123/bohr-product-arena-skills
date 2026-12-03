#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""main.py — figure-series-contract 入口（薄调度层，实现见 core_impl.py）。

子命令：
  scaffold   落盘合法 partial/insufficient 结果骨架 + 回填 output_contract
  inspect    发现并分类 /input 材料，写 /app/work/inventory.json
  init       写 style_config.json / asset_mapping.json / figure_spec.json 模板
  contract   对已存在的 result.json 重放 output_contract 回填（可重复、幂等）
  prompts    style_config + figure_spec → /app/work/prompts.json（风格块全图一致）
  render     figure_spec.json + style_config.json → 分层可编辑 SVG
  validate   校验 result.json 契约与产物可打开性（失败退出码 1）
  finalize   把 evidence/asset_mapping/style_config/spec 合并进 result.json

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


def _common(p):
    p.add_argument("--input", default="/input")
    p.add_argument("--out", default="/app/output")
    p.add_argument("--work", default="/app/work")


def cmd_scaffold(a):
    _case_path, _task_path, _materials, warns = C.discover_inputs(a.input)
    case = C.parse_case(_case_path)
    res = C.make_skeleton(case)
    for w in warns:
        if w not in res["errors"]:
            res["errors"].append(w)
    os.makedirs(a.out, exist_ok=True)
    os.makedirs(a.work, exist_ok=True)
    out_path = os.path.join(a.out, "result.json")
    C.write_json(out_path, res)
    return _emit({"ok": True, "case_id": res["case_id"], "status": res["status"],
                  "out": out_path, "contract": res["_contract"]})


def cmd_inspect(a):
    case_path, task_path, materials, warns = C.discover_inputs(a.input)
    case = C.parse_case(case_path)
    items = [{"path": m, "kind": C.classify_material(m),
              "bytes": os.path.getsize(m) if os.path.isfile(m) else -1}
             for m in materials]
    report = {"case_id": case.get("case_id"), "case_path": case_path,
              "task_path": task_path, "materials": items,
              "declared_materials": case.get("materials", []),
              "warnings": warns + ([] if case.get("ok") else [case.get("error")])}
    os.makedirs(a.work, exist_ok=True)
    C.write_json(os.path.join(a.work, "inventory.json"), report)
    result_path = os.path.join(a.out, "result.json")
    if not os.path.isfile(result_path):
        os.makedirs(a.out, exist_ok=True)
        C.write_json(result_path, C.make_skeleton(case))
    return _emit({"ok": True, "materials": len(items),
                  "report": os.path.join(a.work, "inventory.json")})


def cmd_init(a):
    os.makedirs(a.work, exist_ok=True)
    style_path = os.path.join(a.work, "style_config.json")
    assets_path = os.path.join(a.work, "asset_mapping.json")
    spec_path = os.path.join(a.work, "figure_spec.json")
    if not os.path.isfile(style_path):
        C.write_json(style_path, C.default_style())
    if not os.path.isfile(assets_path):
        C.write_json(assets_path, {"schema": "asset-mapping/v1",
                                   "assets": [], "stage_mapping": []})
    if not os.path.isfile(spec_path):
        C.write_json(spec_path, {"schema": "figure-spec/v1", "figures": []})
    return _emit({"ok": True, "style": style_path, "assets": assets_path,
                  "spec": spec_path})


def cmd_contract(a):
    case_path, _t, _m, _w = C.discover_inputs(a.input)
    case = C.parse_case(case_path)
    res, err = C.read_json(a.result)
    if err or not isinstance(res, dict):
        return _emit({"ok": False, "error": "result unreadable: %s" % err})
    info = C.backfill_contract(res, case)
    res["_contract"] = {"fields": info["field_names"], "shape": info["shape"],
                        "notes": info["notes"], "added": info["added"],
                        "missing_filled": info["missing_filled"]}
    C.add_change_log(res, "contract_backfill",
                     "declared=%d added=%d missing_filled=%d shape=%s"
                     % (len(info["field_names"]), len(info["added"]),
                        len(info["missing_filled"]), info["shape"]))
    C.write_json(a.result, res)
    return _emit({"ok": True, "out": a.result, "contract": res["_contract"]})


def cmd_prompts(a):
    spec, err = C.read_json(a.spec)
    if err or not isinstance(spec, dict):
        return _emit({"ok": False, "error": "spec unreadable: %s" % err})
    style = {}
    if a.style:
        style, e2 = C.read_json(a.style)
        if e2 or not isinstance(style, dict):
            style = {}
    prompts = C.compose_prompts(spec, style)
    os.makedirs(a.work, exist_ok=True)
    out = os.path.join(a.work, "prompts.json")
    identical = len({p["style_block"] for p in prompts}) <= 1
    C.write_json(out, {"schema": "prompts/v1",
                       "style_block_identical": identical, "prompts": prompts})
    return _emit({"ok": True, "prompts": len(prompts), "out": out,
                  "style_block_identical": identical})


def cmd_render(a):
    produced, err = C.render_svgs(a.spec, a.style, a.out)
    if err:
        return _emit({"ok": False, "error": err})
    return _emit({"ok": True, "produced": produced, "dir": a.out})


def cmd_validate(a):
    case_path, _t, _m, _w = C.discover_inputs(a.input)
    case = C.parse_case(case_path)
    expected = []
    if case.get("output_contract") is not None:
        expected = C.normalize_contract(case["output_contract"])[0]
    errors, warnings = C.validate_result(a.result, a.output_dir, expected)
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
                  "contract_fields": res.get("_contract", {}).get("fields", [])})


def build_parser():
    ap = argparse.ArgumentParser(prog="main.py",
                                 description="系列科研图素材/风格/契约统一 Skill 管线")
    sub = ap.add_subparsers(dest="cmd")

    s = sub.add_parser("scaffold", help="写 partial/insufficient 结果骨架并回填契约")
    _common(s)
    s.set_defaults(func=cmd_scaffold)

    i = sub.add_parser("inspect", help="发现并分类输入材料")
    _common(i)
    i.set_defaults(func=cmd_inspect)

    n = sub.add_parser("init", help="写 style_config/asset_mapping/figure_spec 模板")
    _common(n)
    n.set_defaults(func=cmd_init)

    c = sub.add_parser("contract", help="重放 output_contract 回填（幂等）")
    _common(c)
    c.add_argument("--result", required=True)
    c.set_defaults(func=cmd_contract)

    p = sub.add_parser("prompts", help="组合生图提示词并断言风格块一致")
    _common(p)
    p.add_argument("--spec", required=True)
    p.add_argument("--style", default="")
    p.set_defaults(func=cmd_prompts)

    r = sub.add_parser("render", help="spec+style → 可编辑 SVG")
    _common(r)
    r.add_argument("--spec", required=True)
    r.add_argument("--style", default="")
    r.set_defaults(func=cmd_render)

    v = sub.add_parser("validate", help="校验 result.json 与产物")
    _common(v)
    v.add_argument("--result", required=True)
    v.add_argument("--output-dir", default="/app/output")
    v.set_defaults(func=cmd_validate)

    f = sub.add_parser("finalize", help="合并进 result.json 并重算 status")
    _common(f)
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
    if getattr(a, "cmd", None) is None:
        ap.print_help()
        return 0
    return a.func(a)


if __name__ == "__main__":
    sys.exit(main())
