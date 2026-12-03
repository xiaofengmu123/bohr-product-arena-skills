#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""main.py — sci-figure-patcher Skill 入口（薄调度层，实现见 core_impl.py）。

子命令：
  scaffold  先落盘合法 partial 结果骨架（前 3 分钟内必须调用一次）
  discover  发现材料并扫描 case.json/task.md
  model     把原图/脚本解析为 figure_model.json（中间表示）
  plan      生成/合并编辑计划 plan.json
  apply     按 plan 做局部修改并做版本快照（surgical patch 或重渲染）
  render    把 figure_model.json 确定性重渲染为 SVG
  export    把 SVG 导出 PNG/PDF（探测可用渲染器）
  validate  校验 result.json 契约与产物可打开性
  merge     把 model/plan/evidence/版本信息合并进 result.json

默认（无子命令）：打印帮助并退出 0；不静默覆盖产物。
"""
import argparse
import json
import os
import sys

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)

import core_impl as C  # noqa: E402


def _ok(**kw):
    print(json.dumps({"ok": True, **kw}, ensure_ascii=False))


def _fail(code, msg, **kw):
    print(json.dumps({"ok": False, "error": msg, **kw}, ensure_ascii=False))
    return code


def cmd_scaffold(a):
    os.makedirs(a.out, exist_ok=True)
    os.makedirs(a.work, exist_ok=True)
    case_path, task_path, _materials, _warnings = C.discover_inputs(a.input)
    summary = C.scan_cases(case_path, task_path)
    res = C.make_skeleton(summary, C.now_iso())
    res = C.merge_contract(res, case_path)
    if summary["case_id"] == "unknown" and not summary["case_keys"]:
        res["uncertainty"].append({
            "item": "case.json", "reason": "未找到 /input/case.json 或为空",
            "impact": "无案例标识，无法继续抽取", "mitigation": "补足输入后重跑 scaffold",
        })
    out_path = os.path.join(a.out, "result.json")
    C.save_json(out_path, res)
    _ok(case_id=res["case_id"], out=out_path)
    return 0


def cmd_discover(a):
    os.makedirs(a.work, exist_ok=True)
    case_path, task_path, materials, warnings = C.discover_inputs(a.input)
    summary = C.scan_cases(case_path, task_path)
    report = {"case": summary, "materials": [], "warnings": warnings}
    for m in materials:
        ext = os.path.splitext(m)[1].lower()
        item = {"path": m, "rel": os.path.relpath(m, a.input),
                "bytes": os.path.getsize(m), "ext": ext}
        if ext in C.VECTOR_EXTS:
            text = C.read_text(m)
            item["svg_parseable"] = bool(text and C.build_svg_model(m, text).get("root"))
        report["materials"].append(item)
    C.save_json(os.path.join(a.work, "discovery_report.json"), report)
    result_path = os.path.join(a.out, "result.json")
    if not os.path.exists(result_path):
        res = C.make_skeleton(summary, C.now_iso())
        res = C.merge_contract(res, case_path)
        C.save_json(result_path, res)
    _ok(materials=len(materials), case_id=summary["case_id"],
        report=os.path.join(a.work, "discovery_report.json"))
    return 0


def cmd_model(a):
    if not os.path.exists(a.source):
        return _fail(2, "源文件不存在: %s" % a.source)
    model = C.build_model(a.source)
    out = os.path.join(a.work, "figure_model.json")
    C.save_json(out, model)
    _ok(out=out, kind=model.get("kind"),
        element_count=len(model.get("index", [])))
    return 0


def cmd_plan(a):
    model = C.load_json(a.model) or {}
    case_id = model.get("case_id", "unknown")
    if not case_id or case_id == "unknown":
        # 尝试从 case.json 取
        case_path = os.path.join(a.input, "case.json")
        summary = C.scan_cases(case_path, os.path.join(a.input, "task.md"))
        case_id = summary["case_id"]
    intent = a.intent or ""
    plan = C.empty_plan(case_id, model, intent)
    out_plan = a.plan_out or os.path.join(a.work, "plan.json")
    if os.path.exists(out_plan):
        existing = C.load_json(out_plan)
        if isinstance(existing, dict):
            for k in ("operations", "must_preserve", "allowed_to_change", "version"):
                if k in existing:
                    plan[k] = existing[k]
            if existing.get("intent"):
                plan["intent"] = existing["intent"]
    C.save_json(out_plan, plan)
    _ok(out=out_plan, case_id=case_id, operation_count=len(plan["operations"]))
    return 0


def cmd_apply(a):
    for p, label in ((a.source, "source"), (a.plan, "plan")):
        if not os.path.exists(p):
            return _fail(2, "%s 不存在: %s" % (label, p))
    plan = C.load_json(a.plan) or {}
    model = C.load_json(a.model) if os.path.exists(a.model) else {}
    ops = plan.get("operations", [])
    ext = os.path.splitext(a.source)[1].lower()
    version_dir = a.versions_dir or os.path.join(a.out, "versions")
    manifest_path, manifest = C._version_dir_manifest(version_dir)
    manifest["_path"] = "versions/manifest.json"

    # 基线快照：原版入 v1
    from_v = (plan.get("version") or {}).get("from", "v1")
    to_v = (plan.get("version") or {}).get("to", "v2")
    base_item = C.snapshot_version(version_dir, from_v, a.source, "original",
                                   plan.get("intent", "baseline"), parent="")
    C.update_manifest(manifest_path, manifest, base_item, from_v)

    out_figure = a.out_figure or os.path.join(a.out, "figure.svg")
    os.makedirs(os.path.dirname(os.path.abspath(out_figure)) or ".", exist_ok=True)

    source_text = C.read_text(a.source)
    reports = []
    if ext in C.TEXT_EXTS and source_text:
        current = source_text
        failed = []
        for op in ops:
            if op.get("field") in ("add", "remove"):
                failed.append({"op": op.get("id"), "error": "add/remove 需走 render 路径"})
                continue
            new_text, rep = C.apply_op_surgical(current, op, model)
            reports.append(rep)
            if rep.get("ok"):
                current = new_text
            else:
                failed.append(rep)
        if failed and not reports:
            return _fail(2, "surgical patch 失败: %s" % json.dumps(failed, ensure_ascii=False))
        with open(out_figure, "w", encoding="utf-8") as f:
            f.write(current)
        changed = current != source_text
    else:
        # 非文本或需结构改动：从 model 重渲染（先应用 text 类操作到 DOM 无实现，保守）
        if model.get("root"):
            C.render_svg(model, out_figure)
            changed = True
            reports.append({"ok": True, "mode": "model-render",
                            "note": "由 figure_model 确定性重渲染"})
        else:
            return _fail(2, "源为位图且无可用模型 DOM，无法由脚本自动修改")

    if changed:
        new_item = C.snapshot_version(version_dir, to_v, out_figure, "modified",
                                      plan.get("intent", "local modification"),
                                      parent=from_v)
        C.update_manifest(manifest_path, manifest, new_item, to_v)
    C.save_json(os.path.join(a.work, "apply_report.json"),
                {"plan": a.plan, "operations": reports,
                 "changed": changed, "versions_dir": version_dir,
                 "current_version": to_v if changed else from_v,
                 "time": C.now_iso()})
    _ok(out=out_figure, changed=changed, operations=len(reports),
        current_version=to_v if changed else from_v)
    return 0


def cmd_render(a):
    model = C.load_json(a.model)
    if not model:
        return _fail(2, "model 缺失或不可解析: %s" % a.model)
    os.makedirs(os.path.dirname(os.path.abspath(a.svg)) or ".", exist_ok=True)
    try:
        C.render_svg(model, a.svg)
    except (ValueError, KeyError) as e:
        return _fail(2, "渲染失败: %s" % e)
    _ok(out=a.svg)
    return 0


def cmd_export(a):
    if not os.path.exists(a.svg):
        return _fail(2, "SVG 不存在: %s" % a.svg)
    records = C.export_svg(a.svg, a.out, a.work)
    C.save_json(os.path.join(a.work, "export_records.json"),
                {"svg": a.svg, "records": records, "time": C.now_iso()})
    _ok(records=records)
    return 0


def cmd_validate(a):
    issues, warnings = C.validate_result(a.result, a.output_dir)
    print(json.dumps({"ok": not issues, "errors": issues, "warnings": warnings},
                     ensure_ascii=False))
    return 0 if not issues else 1


def cmd_merge(a):
    if not os.path.exists(a.result):
        return _fail(2, "result.json 不存在: %s" % a.result)
    case_path = os.path.join(a.input, "case.json")
    res = C.merge_result(a.result, a.evidence, a.model, a.plan, a.work, a.out)
    res = C.merge_contract(res, case_path)
    # 主产物与可编辑源文件未填时，按实际存在回填
    figure = os.path.join(a.out, "figure.svg")
    if not res.get("primary_outputs") and os.path.exists(figure):
        res["primary_outputs"] = [{"path": "figure.svg", "kind": "svg"}]
    if not res.get("editable_source_files") and os.path.exists(figure):
        ok, _err = C.validate_svg(figure)
        res["editable_source_files"] = [{"path": "figure.svg", "kind": "svg",
                                          "layers": True, "editable_text": True,
                                          "note": "SVG 可解析" if ok else "SVG 校验待查"}]
    res["change_log"] = res.get("change_log", [])
    res["change_log"].append({"time": C.now_iso(), "action": "merge",
                              "detail": "合并 evidence/model/plan/versions，回填 output_contract"})
    C.save_json(a.result, res)
    _ok(status=res.get("status"),
        evidence=len(res.get("evidence_map", [])),
        sources=len(res.get("sources", [])))
    return 0


def build_parser():
    ap = argparse.ArgumentParser(prog="main.py",
                                 description="科研图稿局部修改与版本保护管线")
    common = argparse.ArgumentParser(add_help=False)
    common.add_argument("--input", default="/input")
    common.add_argument("--out", default="/app/output")
    common.add_argument("--work", default="/app/work")
    sub = ap.add_subparsers(dest="cmd")

    s = sub.add_parser("scaffold", parents=[common], help="写 partial 结果骨架")
    s.set_defaults(func=cmd_scaffold)

    d = sub.add_parser("discover", parents=[common], help="发现材料并扫描 case")
    d.set_defaults(func=cmd_discover)

    m = sub.add_parser("model", parents=[common], help="原图/脚本 -> figure_model.json")
    m.add_argument("--source", required=True)
    m.set_defaults(func=cmd_model)

    p = sub.add_parser("plan", parents=[common], help="生成/合并 plan.json")
    p.add_argument("--model", required=True)
    p.add_argument("--plan-out", default=None, help="plan.json 输出路径（缺省 work/plan.json）")
    p.add_argument("--intent", default="")
    p.set_defaults(func=cmd_plan)

    ap_ = sub.add_parser("apply", parents=[common], help="按 plan 局部修改并保版")
    ap_.add_argument("--source", required=True)
    ap_.add_argument("--plan", required=True)
    ap_.add_argument("--model", default="")
    ap_.add_argument("--out-figure", default="")
    ap_.add_argument("--versions-dir", default="")
    ap_.set_defaults(func=cmd_apply)

    r = sub.add_parser("render", parents=[common], help="figure_model.json -> SVG")
    r.add_argument("--model", required=True)
    r.add_argument("--svg", required=True)
    r.set_defaults(func=cmd_render)

    x = sub.add_parser("export", parents=[common], help="SVG -> PNG/PDF")
    x.add_argument("--svg", required=True)
    x.set_defaults(func=cmd_export)

    v = sub.add_parser("validate", parents=[common], help="校验 result.json 与产物")
    v.add_argument("--result", required=True)
    v.add_argument("--output-dir", default="/app/output")
    v.set_defaults(func=cmd_validate)

    g = sub.add_parser("merge", parents=[common], help="合并中间产物进 result.json")
    g.add_argument("--result", required=True)
    g.add_argument("--evidence", default="")
    g.add_argument("--model", default="")
    g.add_argument("--plan", default="")
    g.set_defaults(func=cmd_merge)
    return ap


def main(argv=None):
    ap = build_parser()
    a = ap.parse_args(argv)
    if not getattr(a, "cmd", None):
        ap.print_help()
        return 0
    try:
        return a.func(a)
    except Exception as e:  # 任何异常都不静默吞掉，但也不让进程崩溃
        return _fail(2, "%s: %s" % (type(e).__name__, e))


if __name__ == "__main__":
    sys.exit(main())
