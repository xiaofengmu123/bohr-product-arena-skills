#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""main.py — 系列科研图「素材与风格统一」Skill 入口（薄调度层）。

子命令：
  scaffold   先落盘合法 partial 结果骨架（前 3 分钟内必须调用一次）
  inspect    发现并分类 /input 材料，写 /app/work/inventory.json
  init       写可编辑模板：style_config.json / asset_mapping.json /
             figure_model.json / plan.json
  render     figure_model.json + style_config.json → 分层可编辑 SVG
  validate   校验 result.json 契约、产物可打开性、模型↔证据一致性
  finalize   把 evidence / asset_mapping / style / model / plan 合并进 result.json

默认（无子命令）：打印帮助并退出 0；不静默覆盖已存在的正式产物。
仅依赖 Python 标准库。脚本调用一律用相对路径（scripts/main.py）。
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
    case_path, task_path, _materials, warnings = C.discover_inputs(a.input)
    summary, cwarn = C.scan_case(case_path)
    res = C.make_skeleton(summary, C.now_iso())
    for w in warnings + cwarn:
        res["errors"].append(w)
    os.makedirs(a.out, exist_ok=True)
    os.makedirs(a.work, exist_ok=True)
    out_path = os.path.join(a.out, "result.json")
    C.write_json(out_path, res)
    return _emit({"ok": True, "case_id": res["case_id"], "status": res["status"],
                  "out": out_path,
                  "contract_keys": res.get("_contract_keys", [])})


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
                      "kind": C.classify_material(m), "bytes": size,
                      "sha256": C.sha256_file(m)})
    report = {"case": summary, "case_path": case_path, "task_path": task_path,
              "materials": items, "warnings": warnings + cwarn,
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
        C.write_json(result_path, C.make_skeleton(summary, C.now_iso()))
    return _emit({"ok": True, "materials": len(items),
                  "counts": report["counts"],
                  "report": os.path.join(a.work, "inventory.json")})


def cmd_init(a):
    os.makedirs(a.work, exist_ok=True)
    style_path = os.path.join(a.work, "style_config.json")
    assets_path = os.path.join(a.work, "asset_mapping.json")
    model_path = os.path.join(a.work, "figure_model.json")
    plan_path = os.path.join(a.work, "plan.json")
    if not os.path.exists(style_path):
        C.write_json(style_path, C.default_style())
    if not os.path.exists(assets_path):
        C.write_json(assets_path, C.default_asset_mapping())
    if not os.path.exists(model_path):
        C.write_json(model_path, C.default_figure_model())
    if not os.path.exists(plan_path):
        C.write_json(plan_path, C.default_plan())
    return _emit({"ok": True, "style": style_path, "assets": assets_path,
                  "model": model_path, "plan": plan_path})


def cmd_render(a):
    os.makedirs(a.out, exist_ok=True)
    produced, err = C.render_svgs(a.model, a.style, a.out)
    if err:
        return _emit({"ok": False, "error": err})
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
                                 a.model, a.plan, a.out)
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

    s = sub.add_parser("scaffold", parents=[common], help="写 partial 结果骨架")
    s.set_defaults(func=cmd_scaffold)

    i = sub.add_parser("inspect", parents=[common], help="发现并分类输入材料")
    i.set_defaults(func=cmd_inspect)

    n = sub.add_parser("init", parents=[common], help="写风格/素材/图模型/计划模板")
    n.set_defaults(func=cmd_init)

    r = sub.add_parser("render", parents=[common], help="figure_model+style → SVG")
    r.add_argument("--model", required=True)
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
    f.add_argument("--model", default="")
    f.add_argument("--plan", default="")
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
        print(json.dumps({"ok": False, "error": "interrupted"}))
        return 130
    except Exception as exc:  # noqa: BLE001 —— 绝不让入口崩溃
        print(json.dumps({"ok": False, "error": "%s: %s"
                          % (type(exc).__name__, exc)}, ensure_ascii=False))
        return 2


if __name__ == "__main__":
    sys.exit(main())
