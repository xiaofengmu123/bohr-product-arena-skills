#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""main.py — sci-figure-version-editor Skill 入口（薄调度层，实现见 core_impl.py）。

子命令：
  scaffold   先落盘合法 partial 结果骨架（前 3 分钟内必须调用一次）
  inspect    发现材料、建立不可变 baseline 与可寻址元素库存
  apply      读取 patch_spec.json，对 SVG 定点 patch，产出版本化文件
  export     把当前 SVG 导出为 PNG/PDF 并测量参数
  validate   校验 result.json 契约与产物/版本链
  merge      把版本历史、改动、导出记录合并进 result.json

默认（无子命令）：打印帮助并退出 0；不静默覆盖产物。
"""
import argparse
import json
import os
import sys

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)

import core_impl as C  # noqa: E402


# --------------------------------------------------------------------------- #
# scaffold
# --------------------------------------------------------------------------- #
def cmd_scaffold(a):
    os.makedirs(a.out, exist_ok=True)
    os.makedirs(a.work, exist_ok=True)
    case_path, task_path, _materials = C.discover_inputs(a.input)
    summary = C.scan_case(case_path, task_path)
    started = C.now_iso()
    res = C.make_skeleton(summary, started)
    if summary["case_id"] == "unknown" and not summary.get("task_head"):
        res["uncertainty"].append({
            "item": "case.json",
            "reason": "未找到 /input/case.json 或为空",
            "impact": "无案例标识与修改请求，无法继续",
            "mitigation": "补足输入后重跑 scaffold",
        })
    out_path = os.path.join(a.out, "result.json")
    C.save_json(out_path, res)
    print(json.dumps({"ok": True, "case_id": res["case_id"],
                      "out": out_path, "status": res["status"]},
                     ensure_ascii=False))
    return 0


# --------------------------------------------------------------------------- #
# inspect
# --------------------------------------------------------------------------- #
def cmd_inspect(a):
    os.makedirs(a.work, exist_ok=True)
    base_dir = C.baseline_dir(a.work)
    os.makedirs(base_dir, exist_ok=True)
    case_path, task_path, materials = C.discover_inputs(a.input)
    summary = C.scan_case(case_path, task_path)
    warnings, figures = [], []

    for m in materials:
        low = m.lower()
        if os.path.getsize(m) > C.MAX_INPUT_BYTES:
            warnings.append("跳过超大文件(>2MB): %s" % os.path.basename(m))
            continue
        if low.endswith(".svg"):
            dst = os.path.join(base_dir, "figure.svg")
            C.copy_file(m, dst)
            figures.append({
                "path": m, "rel": os.path.relpath(m, a.input),
                "sha256": C.sha256_file(m), "kind": "svg",
                "baseline_svg": dst,
                "inventory": C.svg_inventory(dst),
            })
        elif low.endswith((".png", ".jpg", ".jpeg")):
            dst_svg = os.path.join(base_dir, "figure.svg")
            C.make_raster_canvas(m, dst_svg, base_dir)
            figures.append({
                "path": m, "rel": os.path.relpath(m, a.input),
                "sha256": C.sha256_file(m), "kind": "raster",
                "baseline_svg": dst_svg,
                "inventory": C.svg_inventory(dst_svg),
                "note": "栅格输入，已包成 SVG 画布；文本类修改为叠加而非重绘",
            })
        elif low.endswith(".pdf"):
            figures.append({
                "path": m, "rel": os.path.relpath(m, a.input),
                "sha256": C.sha256_file(m), "kind": "pdf",
                "baseline_svg": None,
                "note": "PDF 需先转 SVG 才能局部编辑，见 degradation",
            })
            warnings.append("PDF 基底需人工/工具转换为 SVG 后再定点修改")
        else:
            figures.append({"path": m, "rel": os.path.relpath(m, a.input),
                            "kind": "data", "sha256": C.sha256_file(m)})

    if not figures:
        warnings.append("未发现可编辑图形材料（svg/png/jpg/pdf）")

    baseline = {"case": summary, "figures": figures,
                "warnings": warnings, "time": C.now_iso()}
    C.save_json(os.path.join(a.work, "baseline.json"), baseline)
    result_path = os.path.join(a.out, "result.json")
    if not os.path.exists(result_path):
        C.save_json(result_path, C.make_skeleton(summary, C.now_iso()))
    print(json.dumps({"ok": True, "figures": len(figures),
                      "warnings": warnings,
                      "baseline": os.path.join(a.work, "baseline.json")},
                     ensure_ascii=False))
    return 0


# --------------------------------------------------------------------------- #
# apply
# --------------------------------------------------------------------------- #
def _locate_source_svg(a, spec):
    cand = spec.get("svg")
    if cand and os.path.exists(cand):
        return cand, cand
    cur = C.current_svg_path(a.work)
    if os.path.exists(cur):
        return cur, cur
    base = C.baseline_dir(a.work)
    first = os.path.join(base, "figure.svg")
    if os.path.exists(first):
        return first, first
    for fn in sorted(os.listdir(base) if os.path.isdir(base) else []):
        if fn.lower().endswith(".svg"):
            return os.path.join(base, fn), os.path.join(base, fn)
    return None, None


def cmd_apply(a):
    os.makedirs(a.out, exist_ok=True)
    spec = C.load_json(a.spec)
    if not isinstance(spec, dict) or not spec.get("ops"):
        print(json.dumps({"ok": False,
                          "error": "patch_spec 缺失或 ops 为空: %s" % a.spec},
                         ensure_ascii=False))
        return 2

    src_svg, base_ref = _locate_source_svg(a, spec)
    if not src_svg or not os.path.exists(src_svg):
        print(json.dumps({"ok": False, "error": "找不到可编辑 SVG，先运行 inspect"},
                         ensure_ascii=False))
        return 2

    state = C.load_version_state(a.work)
    version = "v%d" % state["next"]
    before = C.svg_inventory(src_svg)
    if not before.get("ok"):
        print(json.dumps({"ok": False, "error": "SVG 解析失败: %s" % before.get("error")},
                         ensure_ascii=False))
        return 2

    tree, root = C.parse_svg(src_svg)
    if spec.get("ensure_ids", True):
        mapping = C.ensure_ids(root)
    else:
        mapping = {}
    changes, warnings = C.apply_ops(root, spec.get("ops", []))
    root.set("data-skill", C.SKILL_NAME)
    root.set("data-skill-version", C.SKILL_VERSION)
    root.set("data-version", version)
    root.set("data-edited-at", C.now_iso())

    out_version = os.path.join(a.out, "figure.%s.svg" % version)
    out_current = os.path.join(a.out, "figure.svg")
    C._register_ns(root)
    tree.write(out_version, encoding="utf-8", xml_declaration=True)
    tree.write(out_current, encoding="utf-8", xml_declaration=True)
    # 更新工作拷贝，支持同一会话内连续版本
    C.copy_file(out_current, C.current_svg_path(a.work))

    after = C.svg_inventory(out_version)
    diff = C.inventory_diff(before, after)
    touched_ids = sorted({c["element"] for c in changes})
    touched_ids = [i for i in touched_ids if i and i != "unknown"]

    parent = "v0" if state["next"] == 1 else ("v%d" % (state["next"] - 1))
    ver_entry = {
        "version": version, "path": os.path.basename(out_version),
        "kind": "svg", "sha256": C.sha256_file(out_version),
        "parent": parent, "role": "edited",
        "touched_ids": touched_ids,
        "untouched_count": diff.get("untouched_count"),
    }
    state["versions"].append(ver_entry)
    state["next"] += 1
    C.save_version_state(a.work, state)

    report = {
        "svg_in": base_ref, "svg_out": out_version,
        "version": version, "ops": spec.get("ops", []),
        "changes": changes, "warnings": warnings,
        "touched_ids": touched_ids,
        "diff": diff, "id_mapping": mapping,
        "ensure_ids": bool(mapping), "notes": spec.get("notes", ""),
        "versions": state["versions"],
        "sha256_in": C.sha256_file(base_ref),
        "time": C.now_iso(),
    }
    C.save_json(os.path.join(a.work, "patch_report.json"), report)
    print(json.dumps({"ok": True, "version": version,
                      "out": out_version, "touched_ids": touched_ids,
                      "diff": diff, "warnings": warnings},
                     ensure_ascii=False))
    return 0


# --------------------------------------------------------------------------- #
# export / validate / merge
# --------------------------------------------------------------------------- #
def cmd_export(a):
    os.makedirs(a.out, exist_ok=True)
    if not os.path.exists(a.svg):
        print(json.dumps({"ok": False, "error": "SVG 不存在: %s" % a.svg},
                         ensure_ascii=False))
        return 2
    records = C.export_svg(a.svg, a.out, a.work)
    print(json.dumps({"ok": True, "records": records}, ensure_ascii=False))
    return 0


def cmd_validate(a):
    issues, warnings = C.validate_result(a.result, a.output_dir)
    print(json.dumps({"ok": not issues, "errors": issues,
                      "warnings": warnings}, ensure_ascii=False))
    return 0 if not issues else 1


def cmd_merge(a):
    if not os.path.exists(a.result):
        print(json.dumps({"ok": False, "error": "result.json 不存在"}, ensure_ascii=False))
        return 2
    res = C.merge_result(a.result, a.patch_report, a.work)
    print(json.dumps({"ok": True, "status": res.get("status"),
                      "versions": len(res.get("version_history", [])),
                      "provenance": len(res.get("provenance", []))},
                     ensure_ascii=False))
    return 0


# --------------------------------------------------------------------------- #
# CLI
# --------------------------------------------------------------------------- #
def build_parser():
    ap = argparse.ArgumentParser(
        prog="main.py",
        description="科研图稿局部修改与连续版本保护 Skill 管线")
    common = argparse.ArgumentParser(add_help=False)
    common.add_argument("--input", default="/input")
    common.add_argument("--out", default="/app/output")
    common.add_argument("--work", default="/app/work")
    sub = ap.add_subparsers(dest="cmd")

    s = sub.add_parser("scaffold", parents=[common],
                       help="写 partial 结果骨架（前 3 分钟先落盘）")
    s.set_defaults(func=cmd_scaffold)

    i = sub.add_parser("inspect", parents=[common],
                       help="发现材料并建立 baseline 与元素库存")
    i.set_defaults(func=cmd_inspect)

    p = sub.add_parser("apply", parents=[common],
                       help="patch_spec.json -> 版本化 SVG")
    p.add_argument("--spec", required=True)
    p.set_defaults(func=cmd_apply)

    x = sub.add_parser("export", parents=[common], help="SVG -> PNG/PDF")
    x.add_argument("--svg", required=True)
    x.set_defaults(func=cmd_export)

    v = sub.add_parser("validate", parents=[common],
                       help="校验 result.json 契约与产物/版本链")
    v.add_argument("--result", required=True)
    v.add_argument("--output-dir", default="/app/output")
    v.set_defaults(func=cmd_validate)

    m = sub.add_parser("merge", parents=[common],
                       help="合并版本历史/改动/导出记录进 result.json")
    m.add_argument("--result", required=True)
    m.add_argument("--patch-report", default="")
    m.set_defaults(func=cmd_merge)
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
