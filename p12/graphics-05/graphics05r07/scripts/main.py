#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""main.py — XRD 图稿自查与修复 Skill 入口（薄调度层，实现见 core_impl.py）。

子命令：
  scaffold  先落盘合法 partial 结果骨架（前 3 分钟内必须调用一次）
  inspect   发现材料并解析 XRD 数据 / 既有图稿，写 /app/work 下的中间产物
  check     基于解析结果做逐项自查，写 check_report.json 与 figure_spec.json
  render    把 figure_spec.json 渲染为分层可编辑 SVG
  export    把 SVG 导出为 PNG/PDF（外部渲染器降级链）
  validate  校验 result.json 契约与产物可打开性
  merge     把 check_report / figure_spec 合并进 result.json 并置状态
  run       确定性兜底全流程（无模型判断时也能产出完整合法结果）

所有子命令都保证：异常被捕获、缺参数用默认值、退出码诚实（0=成功，1=校验失败，
2=参数/文件错误）。不静默覆盖已存在的正式产物。
"""
import argparse
import json
import os
import sys

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)
import core_impl as C  # noqa: E402


def _out_json(payload):
    print(json.dumps(payload, ensure_ascii=False))


def cmd_scaffold(a):
    os.makedirs(a.out, exist_ok=True)
    os.makedirs(a.work, exist_ok=True)
    case_path, task_path, materials, warnings = C.discover_inputs(a.input)
    summary = C.scan_cases_and_tasks(case_path, task_path)
    res = C.make_skeleton(summary, C.now_iso())
    for w in warnings:
        res.setdefault("degradations", []).append({"item": "input", "reason": w})
    if not summary["case_found"]:
        res["uncertainty"].append({
            "item": "case.json",
            "reason": "未找到 /input/case.json 或文件为空/坏 JSON",
            "impact": "无案例标识，无法回填题目 output_contract 全部字段",
            "mitigation": "补足输入后重跑 scaffold，缺失字段已置 null",
        })
    out_path = os.path.join(a.out, "result.json")
    C.save_json(out_path, res)
    _out_json({"ok": True, "case_id": res["case_id"], "out": out_path,
               "status": res["status"], "materials": len(materials)})
    return 0


def cmd_inspect(a):
    os.makedirs(a.work, exist_ok=True)
    case_path, task_path, materials, warnings = C.discover_inputs(a.input)
    summary = C.scan_cases_and_tasks(case_path, task_path)
    report = {"case": summary, "materials": [], "warnings": warnings,
              "series": [], "figures": [], "spec_files": []}
    for m in materials:
        low = m.lower()
        ext = os.path.splitext(low)[1]
        item = {"path": m, "rel": C.relpath_of(m, a.input),
                "bytes": os.path.getsize(m) if os.path.exists(m) else 0}
        if ext in C.DATA_EXTENSIONS:
            series, headers, err = C.parse_xy_series(m)
            if err:
                item["parse_error"] = err
                report["warnings"].append("解析失败 %s: %s" % (m, err))
            else:
                item["series"] = {
                    "n_points": series["n_points"], "xmin": series["xmin"],
                    "xmax": series["xmax"], "ymax": series["ymax"],
                    "detect_mode": series["detect_mode"],
                }
                report["series"].append(series)
        elif ext in C.FIGURE_EXTENSIONS:
            item["figure"] = True
            report["figures"].append(m)
        elif ext in C.SPEC_EXTENSIONS and os.path.basename(low) not in ("case.json",):
            item["spec"] = True
            report["spec_files"].append(m)
        report["materials"].append(item)
    C.save_json(os.path.join(a.work, "input_report.json"), report)
    if not os.path.exists(os.path.join(a.out, "result.json")):
        C.save_json(os.path.join(a.out, "result.json"),
                    C.make_skeleton(summary, C.now_iso()))
    _out_json({"ok": True, "materials": len(materials),
               "series": len(report["series"]),
               "figures": len(report["figures"]),
               "warnings": report["warnings"],
               "report": os.path.join(a.work, "input_report.json")})
    return 0


def _load_work(path):
    if not os.path.exists(path):
        return None, None
    return C.load_json(path)


def cmd_check(a):
    os.makedirs(a.work, exist_ok=True)
    os.makedirs(a.out, exist_ok=True)
    report, err = _load_work(os.path.join(a.work, "input_report.json"))
    if report is None:
        _out_json({"ok": False, "error": err or "请先运行 inspect 生成 input_report.json"})
        return 2
    series_list = report.get("series") or []
    # 材料里若带既有 SVG，抽取其可见文本做“缺标签/缺单位”检查
    svg_labels = None
    for f in report.get("figures") or []:
        if f.lower().endswith(".svg"):
            labels, lerr = C.check_existing_svg_labels(f)
            svg_labels = labels
            if lerr:
                report.setdefault("warnings", []).append(lerr)
    meta = {}
    # 若存在用户/上游准备的 spec 文件，作为参考卡片与标签信息源
    for sp in report.get("spec_files") or []:
        obj, e2 = C.load_json(sp)
        if isinstance(obj, dict) and e2 is None:
            if obj.get("reference_cards") or obj.get("meta"):
                meta = obj.get("meta") or meta
                meta.setdefault("reference_cards", obj.get("reference_cards") or [])
    # 保留已存在的 figure_spec.json 中人工补充的参考卡片，重跑 check 不丢失增量
    prev_spec, _ = C.load_json(os.path.join(a.work, "figure_spec.json"))
    if isinstance(prev_spec, dict) and (prev_spec.get("reference_cards") or
                                        prev_spec.get("meta")):
        if prev_spec.get("reference_cards") and not meta.get("reference_cards"):
            meta["reference_cards"] = prev_spec["reference_cards"]
        pm = prev_spec.get("meta") or {}
        for k in ("x_axis_label", "y_axis_label"):
            if pm.get(k) and not meta.get(k):
                meta[k] = pm[k]
    meta.setdefault("x_axis_label", "2θ (°)")
    meta.setdefault("y_axis_label", "Intensity (a.u.)")
    meta.setdefault("reference_cards", [])
    check_report, issues = C.build_check_report(
        report.get("case") or {}, series_list, meta, svg_labels)
    C.save_json(os.path.join(a.work, "check_report.json"), check_report)
    spec = C.build_figure_spec(report.get("case") or {}, series_list, meta)
    C.save_json(os.path.join(a.work, "figure_spec.json"), spec)
    _out_json({"ok": True, "summary": check_report["summary"],
               "issues": len(issues),
               "check_report": os.path.join(a.work, "check_report.json"),
               "figure_spec": os.path.join(a.work, "figure_spec.json")})
    return 0


def cmd_render(a):
    spec, err = _load_work(a.spec)
    if spec is None or not isinstance(spec, dict):
        _out_json({"ok": False, "error": "spec 缺失或不可解析: %s (err=%s)" % (a.spec, err)})
        return 2
    out = a.out if a.out.endswith(".svg") else os.path.join(a.out, "figure.svg")
    os.makedirs(os.path.dirname(os.path.abspath(out)) or ".", exist_ok=True)
    C.render_svg(spec, out)
    inv = C.svg_inventory(out)
    _out_json({"ok": True, "out": out, **inv})
    return 0


def cmd_export(a):
    os.makedirs(a.out, exist_ok=True)
    os.makedirs(a.work, exist_ok=True)
    if not os.path.exists(a.svg):
        _out_json({"ok": False, "error": "SVG 不存在: %s" % a.svg})
        return 2
    records = C.export_svg(a.svg, a.out, a.work)
    C.save_json(os.path.join(a.work, "export_records.json"),
                {"svg": a.svg, "records": records, "time": C.now_iso()})
    _out_json({"ok": True, "records": records})
    return 0


def cmd_validate(a):
    issues, warnings = C.validate_result(a.result, a.output_dir)
    _out_json({"ok": not issues, "errors": issues, "warnings": warnings})
    return 0 if not issues else 1


def cmd_merge(a):
    if not os.path.exists(a.result):
        _out_json({"ok": False, "error": "result.json 不存在"})
        return 2
    res = C.merge_result(a.result, a.check, a.spec, a.work)
    if not isinstance(res, dict) or not res.get("ok", True):
        _out_json({"ok": False, "error": res.get("error", "merge 失败")})
        return 2
    _out_json({"ok": True, "status": res.get("status"),
               "check_count": len((res.get("check_report") or {}).get("checks") or []),
               "provenance": len(res.get("provenance") or [])})
    return 0


def cmd_run(a):
    """确定性兜底：scaffold → inspect → check → render → export → merge → validate。"""
    steps = []
    for fn in (cmd_scaffold, cmd_inspect, cmd_check):
        rc = fn(a)
        steps.append(fn.__name__)
        if rc != 0 and fn is not cmd_scaffold:
            _out_json({"ok": False, "steps": steps, "failed": fn.__name__})
            return rc
    a2 = argparse.Namespace(**vars(a))
    a2.spec = os.path.join(a.work, "figure_spec.json")
    a2.out = os.path.join(a.out, "figure.svg")
    rc = cmd_render(a2)
    if rc != 0:
        return rc
    a3 = argparse.Namespace(**vars(a))
    a3.svg = os.path.join(a.out, "figure.svg")
    cmd_export(a3)
    a4 = argparse.Namespace(**vars(a))
    a4.result = os.path.join(a.out, "result.json")
    a4.check = os.path.join(a.work, "check_report.json")
    a4.spec = os.path.join(a.work, "figure_spec.json")
    cmd_merge(a4)
    a5 = argparse.Namespace(**vars(a))
    a5.result = os.path.join(a.out, "result.json")
    a5.output_dir = a.out
    return cmd_validate(a5)


def build_parser():
    ap = argparse.ArgumentParser(prog="main.py",
                                 description="XRD 图稿自查与修复 Skill 管线")
    common = argparse.ArgumentParser(add_help=False)
    common.add_argument("--input", default="/input")
    common.add_argument("--case", default="/input/case.json")
    common.add_argument("--out", default="/app/output")
    common.add_argument("--work", default="/app/work")
    sub = ap.add_subparsers(dest="cmd")

    s = sub.add_parser("scaffold", parents=[common], help="写 partial 结果骨架")
    s.set_defaults(func=cmd_scaffold)

    i = sub.add_parser("inspect", parents=[common], help="发现材料并解析数据/图稿")
    i.set_defaults(func=cmd_inspect)

    c = sub.add_parser("check", parents=[common], help="逐项自查并生成 spec")
    c.set_defaults(func=cmd_check)

    r = sub.add_parser("render", parents=[common], help="figure_spec.json -> SVG")
    r.add_argument("--spec", required=True)
    r.set_defaults(func=cmd_render)

    x = sub.add_parser("export", parents=[common], help="SVG -> PNG/PDF")
    x.add_argument("--svg", required=True)
    x.set_defaults(func=cmd_export)

    v = sub.add_parser("validate", parents=[common], help="校验 result.json 与产物")
    v.add_argument("--result", required=True)
    v.add_argument("--output-dir", default="/app/output")
    v.set_defaults(func=cmd_validate)

    m = sub.add_parser("merge", parents=[common], help="合并 check_report/spec")
    m.add_argument("--result", required=True)
    m.add_argument("--check", default="")
    m.add_argument("--spec", default="")
    m.set_defaults(func=cmd_merge)

    u = sub.add_parser("run", parents=[common], help="确定性兜底全流程")
    u.set_defaults(func=cmd_run)
    return ap


def main(argv=None):
    ap = build_parser()
    args = ap.parse_args(argv)
    if not getattr(args, "cmd", None):
        ap.print_help()
        return 0
    try:
        return args.func(args)
    except Exception as exc:  # 顶层兜底：任何未预期异常都转成诚实失败，不崩溃
        _out_json({"ok": False, "error": "未预期异常 %s: %s" % (type(exc).__name__, exc)})
        return 2


if __name__ == "__main__":
    sys.exit(main())
