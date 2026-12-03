#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""main.py — 系列图素材与风格统一 Skill 的薄调度入口（实现见 core.py）。

子命令：
  scaffold  先落盘合法 partial 结果骨架（前 3 分钟内必须调用一次）
  inspect   发现并分类 /input 材料，写 /app/work/inventory.json
  init      写 style_config.json / asset_mapping.json / figure_spec.json 模板
  render    figure_spec.json + style_config.json → 分层可编辑 SVG
  validate  校验 result.json 契约、证据溯源与产物可打开性
  finalize  把 evidence/asset_mapping/style_config/spec 合并进 result.json

默认（无子命令）打印帮助并退出 0；不静默覆盖已存在的正式产物。
"""
import argparse
import json
import os
import sys

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)

import core as C  # noqa: E402


def _emit(obj):
    print(json.dumps(obj, ensure_ascii=False))
    return 0


def cmd_scaffold(a):
    case_path, _task, _mats, warnings = C.discover_inputs(a.input)
    summary, cwarn = C.scan_case(case_path)
    res = C.make_skeleton(summary)
    for w in warnings + cwarn:
        if w not in res["errors"]:
            res["errors"].append(w)
    os.makedirs(a.out, exist_ok=True)
    os.makedirs(a.work, exist_ok=True)
    out_path = os.path.join(a.out, "result.json")
    if os.path.exists(out_path):
        existing, eerr = C.read_json_loose(out_path)
        if not eerr and isinstance(existing, dict):
            # 保留已增强的产物，只补 runtime/变更记录
            existing.setdefault("case_id", res["case_id"])
            existing.setdefault("runtime", res["runtime"])
            C.log_change(existing, "scaffold", "重跑 scaffold，保留已有产物")
            C.write_json(out_path, existing)
            return _emit({"ok": True, "case_id": existing.get("case_id"),
                          "status": existing.get("status"), "out": out_path,
                          "reused": True})
    C.write_json(out_path, res)
    return _emit({"ok": True, "case_id": res["case_id"], "status": res["status"],
                  "out": out_path, "contract_keys": res.get("_contract_keys", [])})


def cmd_inspect(a):
    case_path, task_path, materials, warnings = C.discover_inputs(a.input)
    summary, cwarn = C.scan_case(case_path)
    items = []
    for m in materials:
        try:
            size = os.path.getsize(m)
        except OSError:
            size = -1
        items.append({"path": m, "rel": os.path.relpath(m, a.input),
                      "kind": C.classify_material(m), "bytes": size})
    report = {"case": summary, "case_path": case_path, "task_path": task_path,
              "materials": items, "warnings": warnings + cwarn,
              "counts": {"materials": len(items),
                         "images": sum(1 for i in items if i["kind"] in ("image", "vector")),
                         "text": sum(1 for i in items if i["kind"] == "text"),
                         "pdf": sum(1 for i in items if i["kind"] == "pdf")}}
    os.makedirs(a.work, exist_ok=True)
    C.write_json(os.path.join(a.work, "inventory.json"), report)
    result_path = os.path.join(a.out, "result.json")
    if not os.path.exists(result_path):
        os.makedirs(a.out, exist_ok=True)
        C.write_json(result_path, C.make_skeleton(summary))
    return _emit({"ok": True, "materials": len(items),
                  "counts": report["counts"],
                  "report": os.path.join(a.work, "inventory.json")})


def cmd_init(a):
    os.makedirs(a.work, exist_ok=True)
    style_path = os.path.join(a.work, "style_config.json")
    assets_path = os.path.join(a.work, "asset_mapping.json")
    spec_path = os.path.join(a.work, "figure_spec.json")
    if not os.path.exists(style_path):
        C.write_json(style_path, C.default_style())
    if not os.path.exists(assets_path):
        C.write_json(assets_path, C.default_asset_mapping())
    if not os.path.exists(spec_path):
        C.write_json(spec_path, C.default_figure_spec())
    return _emit({"ok": True, "style": style_path, "assets": assets_path,
                  "spec": spec_path})


def cmd_render(a):
    os.makedirs(a.out, exist_ok=True)
    if not os.path.isfile(a.spec):
        return _emit({"ok": False, "error": "spec_missing:%s" % a.spec})
    produced, err = C.render_svgs(a.spec, a.style, a.out)
    if err:
        return _emit({"ok": False, "error": err})
    return _emit({"ok": True, "produced": produced, "dir": a.out})


def cmd_validate(a):
    case_path, _t, _m, _w = C.discover_inputs(a.input)
    summary, _c = C.scan_case(case_path)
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
                  "validation": res.get("_validation", {})})


def build_parser():
    ap = argparse.ArgumentParser(prog="main.py",
                                 description="系列科研图素材与风格统一 Skill 管线")
    common = argparse.ArgumentParser(add_help=False)
    common.add_argument("--input", default="/input")
    common.add_argument("--out", default="/app/output")
    common.add_argument("--work", default="/app/work")
    sub = ap.add_subparsers(dest="cmd")

    s = sub.add_parser("scaffold", parents=[common],
                       help="写 partial 结果骨架（前 3 分钟必调）")
    s.set_defaults(func=cmd_scaffold)

    i = sub.add_parser("inspect", parents=[common], help="发现并分类输入材料")
    i.set_defaults(func=cmd_inspect)

    n = sub.add_parser("init", parents=[common],
                       help="写 style_config/asset_mapping/figure_spec 模板")
    n.set_defaults(func=cmd_init)

    r = sub.add_parser("render", parents=[common], help="spec+style → SVG")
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
    return ap


def main(argv=None):
    ap = build_parser()
    a = ap.parse_args(argv)
    if not getattr(a, "cmd", None):
        ap.print_help()
        return 0
    try:
        return a.func(a)
    except KeyboardInterrupt:
        return 130
    except Exception as e:  # 兜底：任何异常都要能解释，不裸奔
        return _emit({"ok": False, "error": "uncaught:%s:%s"
                      % (type(e).__name__, e)}) or 1


if __name__ == "__main__":
    sys.exit(main())
