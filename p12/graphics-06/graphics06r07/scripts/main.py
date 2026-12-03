#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""main.py — 电池充放电与循环性能作图 Skill 的薄调度层（鲁棒性优先）。

子命令：
  scaffold   先落盘合法 partial 结果骨架（前 3 分钟内必须调用一次）
  extract    发现材料、解析电池数据、写 plan.json + figure_model.json + evidence_map.json
  render     figure_model.json -> figure.svg（内置标准库渲染器）
  export     figure.svg -> figure.png/pdf（外部渲染器经 subprocess，缺失降级）
  validate   校验 result.json 契约与产物
  merge      把 evidence_map / provenance 合并进 result.json
  run        一键串行执行全流程（每步检查点化，单步失败继续，不整流程崩溃）
  probe      探测外部渲染器与运行环境

默认（无子命令）：打印帮助并退出 0。参数缺省指向 /input、/app/output、/app/work。
未知参数忽略并记录，缺必要参数时受控退出（码 2），不抛 traceback。
实现见 core.py，仅依赖 Python 标准库。
"""
import argparse
import json
import os
import sys

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)

import core as C  # noqa: E402


class UsageError(Exception):
    pass


class TolerantParser(argparse.ArgumentParser):
    def error(self, message):
        raise UsageError(message)


def _add_common(ap):
    ap.add_argument("--input", default="/input")
    ap.add_argument("--case", default=None)
    ap.add_argument("--out", default="/app/output")
    ap.add_argument("--work", default="/app/work")


def cmd_scaffold(a):
    for d in (a.out, a.work):
        try:
            os.makedirs(d, exist_ok=True)
        except OSError as e:
            print(json.dumps({"ok": False, "error": "无法创建目录 %s: %s" % (d, e)},
                             ensure_ascii=False))
            return 2
    case_path, task_path, _materials, warnings = C.discover_inputs(a.input)
    summary = C.scan_cases_and_tasks(case_path, task_path)
    res = C.make_skeleton(summary, C.now_iso())
    if summary["case_id"] == "unknown":
        res["uncertainty"].append({
            "item": "case.json",
            "reason": "未找到 /input/case.json 或缺少 case_id",
            "impact": "无法确认案例标识，抽取仍可进行",
            "mitigation": "补足输入后重跑 scaffold"})
    for w in warnings:
        res.setdefault("degradations", []).append(
            {"item": "输入发现", "reason": w, "fallback": "跳过该材料或继续"})
    out_path = os.path.join(a.out, "result.json")
    wr = C.save_json(out_path, res)
    print(json.dumps({"ok": wr.ok, "case_id": res["case_id"],
                      "out": out_path, "warnings": warnings},
                     ensure_ascii=False))
    return 0 if wr.ok else 1


def cmd_extract(a):
    try:
        os.makedirs(a.work, exist_ok=True)
    except OSError as e:
        print(json.dumps({"ok": False, "error": str(e)}, ensure_ascii=False))
        return 2
    case_path, task_path, materials, warnings = C.discover_inputs(a.input)
    summary = C.scan_cases_and_tasks(case_path, task_path)
    model, evidence, model_warnings = C.build_figure_model(summary, materials,
                                                           a.work)
    all_warnings = warnings + model_warnings
    report = {
        "case": {"case_id": summary["case_id"]},
        "materials": [{"path": m, "rel": os.path.basename(m),
                       "bytes": os.path.getsize(m)} for m in materials],
        "warnings": all_warnings,
        "n_panels": len(model.get("figure", {}).get("panels", [])),
        "n_series": sum(len(p.get("series", []))
                        for p in model.get("figure", {}).get("panels", [])),
        "n_evidence": len(evidence),
    }
    C.save_json(os.path.join(a.work, "extraction_report.json"), report)
    C.save_json(os.path.join(a.work, "figure_model.json"), model)
    C.save_json(os.path.join(a.work, "evidence_map.json"), {
        "evidence_map": evidence,
        "provenance": model.get("provenance", []),
        "sources": model.get("sources", []),
    })
    C.save_json(os.path.join(a.work, "plan.json"),
                C.build_plan(summary, materials, model))

    result_path = os.path.join(a.out, "result.json")
    r = C.load_json(result_path)
    res = r.value if r.ok else C.make_skeleton(summary, C.now_iso())
    res["sources"] = model.get("sources", [])
    res["provenance"] = model.get("provenance", [])
    res["evidence_map"] = evidence
    for w in all_warnings:
        res.setdefault("uncertainty", []).append({
            "item": "材料解析", "reason": w,
            "impact": "可能缺图面或数据列未识别",
            "mitigation": "人工核对数据列名后重跑 extract"})
    res.setdefault("change_log", []).append({
        "time": C.now_iso(), "action": "extract",
        "detail": "写 plan/figure_model/evidence_map；%d 面板 %d 序列"
                  % (report["n_panels"], report["n_series"])})
    C.save_json(result_path, res)
    print(json.dumps({
        "ok": True, "materials": len(materials),
        "panels": report["n_panels"], "series": report["n_series"],
        "warnings": all_warnings,
        "model": os.path.join(a.work, "figure_model.json"),
        "evidence": os.path.join(a.work, "evidence_map.json"),
        "plan": os.path.join(a.work, "plan.json")}, ensure_ascii=False))
    return 0


def cmd_render(a):
    r = C.load_json(a.spec)
    if not r.ok:
        print(json.dumps({"ok": False, "error": "spec 缺失或不可解析: %s (%s)"
                          % (a.spec, r.error)}, ensure_ascii=False))
        return 2
    rr = C.render_svg(r.value, a.out)
    if not rr.ok:
        print(json.dumps({"ok": False, "error": rr.error}, ensure_ascii=False))
        return 1
    inv = C.svg_inventory(a.out)
    print(json.dumps({"ok": True, "out": a.out, **inv}, ensure_ascii=False))
    return 0


def cmd_export(a):
    try:
        os.makedirs(a.out, exist_ok=True)
    except OSError as e:
        print(json.dumps({"ok": False, "error": str(e)}, ensure_ascii=False))
        return 2
    if not os.path.exists(a.svg):
        print(json.dumps({"ok": False, "error": "SVG 不存在: %s" % a.svg},
                         ensure_ascii=False))
        return 2
    records = C.export_svg(a.svg, a.out, a.work)
    C.save_json(os.path.join(a.work, "export_records.json"),
                {"svg": a.svg, "records": records, "time": C.now_iso()})
    result_path = os.path.join(a.out, "result.json")
    r = C.load_json(result_path)
    res = r.value if r.ok else C.make_skeleton(
        {"case_id": "unknown", "case_keys": [], "output_contract": None})
    res["export_files"] = records
    ok_exports = [x["path"] for x in records if x.get("status") == "ok"]
    res["primary_outputs"] = [
        {"path": p, "kind": p.rsplit(".", 1)[-1]} for p in ok_exports]
    res["editable_source_files"] = [{
        "path": "figure.svg", "kind": "svg", "layers": True,
        "editable_text": True, "note": "内置标准库渲染器产出，可编辑"}]
    if any(x.get("status") == "failed" for x in records):
        res.setdefault("degradations", []).append({
            "item": "导出", "reason": "外部渲染器不可用",
            "fallback": "保留可编辑 SVG 源文件"})
        res["status"] = "partial"
    res.setdefault("change_log", []).append({
        "time": C.now_iso(), "action": "export",
        "detail": "%d 个导出文件（%d 成功）"
                  % (len(records), len(ok_exports))})
    C.save_json(result_path, res)
    print(json.dumps({"ok": True, "records": records}, ensure_ascii=False))
    return 0


def cmd_validate(a):
    issues, warnings = C.validate_result(a.result, a.output_dir)
    print(json.dumps({"ok": not issues, "errors": issues,
                      "warnings": warnings}, ensure_ascii=False))
    return 0 if not issues else 1


def cmd_merge(a):
    if not os.path.exists(a.result):
        print(json.dumps({"ok": False, "error": "result.json 不存在"},
                         ensure_ascii=False))
        return 2
    res = C.merge_result(a.result, a.evidence, a.spec, a.work)
    print(json.dumps({"ok": True, "status": res.get("status"),
                      "evidence": len(res.get("evidence_map", [])),
                      "provenance": len(res.get("provenance", []))},
                     ensure_ascii=False))
    return 0


def cmd_probe(a):
    print(json.dumps(C.probe_environment(), ensure_ascii=False))
    return 0


def cmd_run(a):
    """一键串行执行，每步检查点化，单步失败继续，最后仍写 result.json。"""
    steps = [
        ("scaffold", {"--input": a.input, "--out": a.out, "--work": a.work}),
        ("extract", {"--input": a.input, "--out": a.out, "--work": a.work}),
    ]
    model = os.path.join(a.work, "figure_model.json")
    svg = os.path.join(a.out, "figure.svg")
    evidence = os.path.join(a.work, "evidence_map.json")
    result = os.path.join(a.out, "result.json")
    steps.append(("render", {"--spec": model, "--svg": svg}))
    steps.append(("export", {"--svg": svg, "--out": a.out, "--work": a.work}))
    steps.append(("merge", {"--result": result, "--evidence": evidence,
                            "--spec": model, "--work": a.work}))
    run_log = []
    for cmd, kwargs in steps:
        argv = [cmd]
        for k, v in kwargs.items():
            argv += [k, v]
        rc = _dispatch(argv)
        run_log.append({"cmd": cmd, "rc": rc})
    # 末步校验（校验失败不视为整流程失败，只反映在 result 内容）
    _dispatch(["validate", "--result", result, "--output-dir", a.out])
    print(json.dumps({"ok": True, "steps": run_log, "result": result},
                     ensure_ascii=False))
    return 0


def _dispatch(argv):
    ap = build_parser()
    try:
        a = ap.parse_args(argv)
    except UsageError as e:
        print(json.dumps({"ok": False, "error": str(e)}, ensure_ascii=False))
        return 2
    if not getattr(a, "cmd", None):
        ap.print_help()
        return 0
    try:
        return a.func(a)
    except UsageError as e:
        print(json.dumps({"ok": False, "error": str(e)}, ensure_ascii=False))
        return 2
    except KeyboardInterrupt:
        return 130
    except Exception as e:
        return _record_crash(a, e)


def _record_crash(a, e):
    out = getattr(a, "out", "/app/output")
    try:
        os.makedirs(out, exist_ok=True)
    except OSError:
        pass
    res_path = os.path.join(out, "result.json")
    r = C.load_json(res_path)
    res = r.value if r.ok else C.make_skeleton(
        {"case_id": "unknown", "case_keys": [], "output_contract": None})
    res.setdefault("errors", []).append({
        "cmd": getattr(a, "cmd", "unknown"),
        "error": "%s: %s" % (type(e).__name__, e)})
    res["status"] = "failed"
    res.setdefault("change_log", []).append({
        "time": C.now_iso(), "action": "crash-" + getattr(a, "cmd", "unknown"),
        "detail": "%s: %s" % (type(e).__name__, e)})
    C.save_json(res_path, res)
    print(json.dumps({"ok": False, "cmd": getattr(a, "cmd", "unknown"),
                      "error": "%s: %s" % (type(e).__name__, e)},
                     ensure_ascii=False))
    return 1


def build_parser():
    ap = TolerantParser(prog="main.py",
                        description="电池充放电与循环性能作图 Skill 管线")
    common = TolerantParser(add_help=False)
    _add_common(common)
    sub = ap.add_subparsers(dest="cmd")

    s = sub.add_parser("scaffold", parents=[common], help="写 partial 结果骨架")
    s.set_defaults(func=cmd_scaffold)

    e = sub.add_parser("extract", parents=[common],
                       help="解析数据并构建中间表示")
    e.set_defaults(func=cmd_extract)

    r = sub.add_parser("render", parents=[common], help="figure_model.json -> SVG")
    r.add_argument("--spec", required=True)
    r.add_argument("--svg", dest="out", required=True)
    r.set_defaults(func=cmd_render)

    x = sub.add_parser("export", parents=[common], help="SVG -> PNG/PDF")
    x.add_argument("--svg", required=True)
    x.set_defaults(func=cmd_export)

    v = sub.add_parser("validate", parents=[common], help="校验 result.json 与产物")
    v.add_argument("--result", required=True)
    v.add_argument("--output-dir", default="/app/output")
    v.set_defaults(func=cmd_validate)

    m = sub.add_parser("merge", parents=[common], help="合并 evidence/provenance")
    m.add_argument("--result", required=True)
    m.add_argument("--evidence", default="")
    m.add_argument("--spec", default="")
    m.set_defaults(func=cmd_merge)

    run = sub.add_parser("run", parents=[common], help="一键串行全流程")
    run.set_defaults(func=cmd_run)

    p = sub.add_parser("probe", parents=[common], help="探测环境与渲染器")
    p.set_defaults(func=cmd_probe)
    return ap


def main(argv=None):
    ap = build_parser()
    try:
        a = ap.parse_args(argv)
    except UsageError as e:
        ap.print_help()
        print("参数错误: %s" % e, file=sys.stderr)
        return 2
    if not getattr(a, "cmd", None):
        ap.print_help()
        return 0
    try:
        return a.func(a)
    except UsageError as e:
        print(json.dumps({"ok": False, "error": str(e)}, ensure_ascii=False))
        return 2
    except KeyboardInterrupt:
        return 130
    except Exception as e:
        return _record_crash(a, e)


if __name__ == "__main__":
    sys.exit(main())
