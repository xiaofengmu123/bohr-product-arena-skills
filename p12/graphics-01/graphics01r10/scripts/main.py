#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""main.py — figure-series-harmonizer Skill 入口（薄调度层）。

子命令：
  scaffold  先落盘合法 partial/insufficient 骨架（前 3 分钟内必须调用一次）
  discover  发现并分类 /input 材料，写 inventory.json 与 ir.json 模板
  plan      ir.json + style_config.json → prompts.json（风格块逐字一致）
  render    ir.json + style_config.json → 可编辑兜底 SVG
  verify    校验 IR 不变量、证据、契约回填与产物
  finalize  合并证据/素材/样式/IR 进 result.json，诚实置 status

默认（无子命令）：打印帮助并退出 0；绝不静默覆盖产物。
所有实现见 core_impl.py；本文件只做参数解析与调度。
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
    case_path, _task, _mats, warnings = C.discover_inputs(a.input)
    summary, cwarn = C.parse_case(case_path)
    res = C.make_skeleton(summary, C.now_iso())
    for w in warnings + cwarn:
        if w not in res["errors"]:
            res["errors"].append(w)
    os.makedirs(a.out, exist_ok=True)
    os.makedirs(a.work, exist_ok=True)
    out_path = os.path.join(a.out, "result.json")
    C.write_json(out_path, res)
    return _emit({"ok": True, "case_id": res["case_id"], "status": res["status"],
                  "out": out_path, "contract_keys": list(
                      (summary.get("contract") or {}).keys())})


def cmd_discover(a):
    case_path, task_path, materials, warnings = C.discover_inputs(a.input)
    summary, cwarn = C.parse_case(case_path)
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
                         "images": sum(1 for i in items if i["kind"] in ("image", "vector", "pdf")),
                         "text": sum(1 for i in items if i["kind"] in ("text", "code"))}}
    os.makedirs(a.work, exist_ok=True)
    C.write_json(os.path.join(a.work, "inventory.json"), report)
    ir_path = os.path.join(a.work, "ir.json")
    if not os.path.exists(ir_path):
        C.write_json(ir_path, C.default_ir_template(summary.get("case_id", "unknown")))
    # 已存在的正式产物不覆盖，保证重复运行幂等
    result_path = os.path.join(a.out, "result.json")
    if not os.path.exists(result_path):
        os.makedirs(a.out, exist_ok=True)
        C.write_json(result_path, C.make_skeleton(summary, C.now_iso()))
    return _emit({"ok": True, "materials": len(items), "counts": report["counts"],
                  "report": os.path.join(a.work, "inventory.json"),
                  "ir": ir_path})


def cmd_plan(a):
    ir, ierr = C.load_json_opt(a.ir)
    if ir is None:
        return _emit({"ok": False, "error": "; ".join(ierr)})
    style = C.load_json_opt(a.style)[0] or C.default_style()
    assets = C.load_json_opt(a.assets)[0] or C.default_assets()
    ir = C.norm_ir(ir, ir.get("case_id", "unknown"))
    plan = C.build_prompts(ir, style, assets)
    out_dir = a.out or os.path.dirname(a.ir)
    os.makedirs(out_dir, exist_ok=True)
    C.write_json(os.path.join(out_dir, "prompts.json"), plan)
    for f in plan["figures"]:
        fid = f["figure_id"]
        safe = "".join(ch if ch.isalnum() or ch in "-_" else "_" for ch in fid)
        with open(os.path.join(out_dir, f"prompt_{safe}.txt"), "w",
                  encoding="utf-8", newline="\n") as fh:
            fh.write(f["prompt"] + "\n")
    return _emit({"ok": True, "style_block_hash": plan["style_block_hash"],
                  "figures": len(plan["figures"]), "out": os.path.join(out_dir, "prompts.json")})


def cmd_render(a):
    ir, ierr = C.load_json_opt(a.ir)
    if ir is None:
        return _emit({"ok": False, "error": "; ".join(ierr)})
    style = C.load_json_opt(a.style)[0] or C.default_style()
    ir = C.norm_ir(ir, ir.get("case_id", "unknown"))
    os.makedirs(a.out, exist_ok=True)
    produced = []
    for fig in ir.get("figures", []) or []:
        fid = fig.get("figure_id", "fig")
        safe = "".join(ch if ch.isalnum() or ch in "-_" else "_" for ch in fid)
        p = os.path.join(a.out, f"{safe}.svg")
        with open(p, "w", encoding="utf-8", newline="\n") as fh:
            fh.write(C.render_svg(fig, style) + "\n")
        produced.append(p)
    return _emit({"ok": True, "produced": produced, "dir": a.out})


def cmd_verify(a):
    case_path, _task, _mats, _warns = C.discover_inputs(a.input)
    summary, _cw = C.parse_case(case_path)
    result, rerr = C.load_json_opt(a.result)
    if result is None:
        _emit({"ok": False, "errors": rerr})
        return 1
    ir = C.load_json_opt(a.ir)[0] or C.norm_ir({}, result.get("case_id", "unknown"))
    evidence = (C.load_json_opt(a.evidence)[0] or {}).get("evidence_map", [])
    assets = C.load_json_opt(a.assets)[0] or C.default_assets()
    style = C.load_json_opt(a.style)[0] or C.default_style()
    contract = summary.get("contract")
    errors, warnings = C.verify_result(result, ir, style, assets, evidence,
                                       a.output_dir, contract)
    _emit({"ok": not errors, "errors": errors, "warnings": warnings})
    return 0 if not errors else 1


def cmd_finalize(a):
    summary, _cw = C.parse_case(C.discover_inputs(a.input)[0])
    res = C.finalize_result(a.result, a.ir, a.evidence, a.assets, a.style, a.out,
                            summary.get("contract"))
    if not res.get("ok"):
        return _emit(res)
    return _emit({"ok": True, "status": res.get("status"),
                  "errors": res.get("errors"), "warnings": res.get("warnings"),
                  "figures": res.get("figures"), "evidence": res.get("evidence")})


def build_parser():
    ap = argparse.ArgumentParser(prog="main.py",
                                 description="系列科研图素材与风格统一 Skill 管线")
    common = argparse.ArgumentParser(add_help=False)
    common.add_argument("--input", default="/input")
    common.add_argument("--out", default="/app/output")
    common.add_argument("--work", default="/app/work")

    s = ap.add_subparsers(dest="cmd")

    p = s.add_parser("scaffold", parents=[common], help="落 partial 骨架")
    p.set_defaults(func=cmd_scaffold)

    d = s.add_parser("discover", parents=[common], help="发现材料并写 inventory/ir 模板")
    d.set_defaults(func=cmd_discover)

    pl = s.add_parser("plan", parents=[common], help="ir+style → prompts.json")
    pl.add_argument("--ir", required=True)
    pl.add_argument("--style", default="")
    pl.add_argument("--assets", default="")
    pl.set_defaults(func=cmd_plan)

    r = s.add_parser("render", parents=[common], help="ir+style → 兜底 SVG")
    r.add_argument("--ir", required=True)
    r.add_argument("--style", default="")
    r.set_defaults(func=cmd_render)

    v = s.add_parser("verify", parents=[common], help="校验 IR/证据/契约/产物")
    v.add_argument("--result", required=True)
    v.add_argument("--ir", default="")
    v.add_argument("--evidence", default="")
    v.add_argument("--assets", default="")
    v.add_argument("--style", default="")
    v.add_argument("--output-dir", default="/app/output")
    v.set_defaults(func=cmd_verify)

    f = s.add_parser("finalize", parents=[common], help="合并进 result.json")
    f.add_argument("--result", required=True)
    f.add_argument("--ir", default="")
    f.add_argument("--evidence", default="")
    f.add_argument("--assets", default="")
    f.add_argument("--style", default="")
    f.set_defaults(func=cmd_finalize)
    return ap


def main(argv=None):
    ap = build_parser()
    a = ap.parse_args(argv)
    if not getattr(a, "cmd", None):
        ap.print_help()
        return 0
    return a.func(a)


if __name__ == "__main__":
    sys.exit(main())
