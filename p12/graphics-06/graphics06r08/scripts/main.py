#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""main.py — 「电池充放电与循环性能作图」Skill 入口（薄调度层，实现见 core.py）。

子命令：
  scaffold  读取 case.json/task.md，先落盘合法 partial 结果骨架（前 3 分钟内调用）
  discover  发现材料并解析电池数据表，写 /app/work/data_index.json
  generate  由数据表生成 figure_spec.json + plot_data.json + 可复现 plot_figures.py
  render    执行绘图（优先 matplotlib，回退纯标准库 SVG），导出 PNG/SVG/PDF
  validate  校验 result.json 契约与产物可打开性
  finalize  合并来源/产物/不确定性，写终版 result.json
  run       scaffold → discover → generate → render → finalize 一键执行

默认（无子命令）：打印帮助并退出 0；不静默覆盖已存在产物。
只依赖 Python 标准库；matplotlib 通过生成的绘图脚本调用。
"""
import argparse
import json
import os
import sys

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)

import core as C  # noqa: E402


def cmd_scaffold(a):
    makedirs_for(a)
    case_path, task_path, _materials, warns = C.discover_inputs(a.input)
    case_data, err = C.load_case(case_path)
    task_text = C.load_task(task_path)
    contract = C.output_contract_of(case_data)
    started = C.now_iso()
    result = C.make_skeleton(case_data, task_text, started, contract)
    if err:
        result["errors"].append({"detail": err})
        result["status"] = "partial"
    for w in (warns or []):
        result["uncertainty"].append({"item": "input", "reason": w,
                                      "impact": "输入不可用", "mitigation": "补足输入"})
    out_path = os.path.join(a.out, "result.json")
    C.save_json(out_path, result)
    print(json.dumps({"ok": True, "case_id": result["case_id"],
                      "status": result["status"], "out": out_path},
                     ensure_ascii=False))
    return 0


def cmd_discover(a):
    makedirs_for(a)
    case_path, task_path, materials, warns = C.discover_inputs(a.input)
    case_data, _ = C.load_case(case_path)
    data_index = C.scan_data_files(materials)
    report = {"case_id": C.case_id_of(case_data), "materials": materials,
              "warnings": warns or [], "data_index": data_index}
    C.save_json(os.path.join(a.work, "data_index.json"), report)
    # 若 result.json 不存在，先补骨架
    result_path = os.path.join(a.out, "result.json")
    if not os.path.exists(result_path):
        task_text = C.load_task(task_path)
        contract = C.output_contract_of(case_data)
        C.save_json(result_path,
                    C.make_skeleton(case_data, task_text, C.now_iso(), contract))
    print(json.dumps({"ok": True, "materials": len(materials),
                      "parsed": len([d for d in data_index if d.get("role") not in
                                     ("unknown", "unparseable")]),
                      "report": os.path.join(a.work, "data_index.json")},
                     ensure_ascii=False))
    return 0


def cmd_generate(a):
    makedirs_for(a)
    report_path = os.path.join(a.work, "data_index.json")
    report, err = C.load_json(report_path)
    if report is None:
        # 无 report 时现场重建
        case_path, task_path, materials, warns = C.discover_inputs(a.input)
        case_data, _ = C.load_case(case_path)
        data_index = C.scan_data_files(materials)
        report = {"case_id": C.case_id_of(case_data), "materials": materials,
                  "warnings": warns or [], "data_index": data_index}
    else:
        case_path, task_path, _m, _w = C.discover_inputs(a.input)
        case_data, _ = C.load_case(case_path)
    data_index = report.get("data_index", [])
    plot_data = C.build_plot_data(data_index)
    task_text = C.load_task(task_path) if task_path else ""
    spec = C.build_figure_spec(case_data, data_index, plot_data, task_text)
    C.save_json(os.path.join(a.work, "figure_spec.json"), spec)
    C.save_json(os.path.join(a.work, "plot_data.json"),
                {"preferences": spec.get("preferences", {}),
                 "figures": plot_data.get("figures", [])})
    script_path = C.write_plot_script(spec, os.path.join(a.work, "plot_figures.py"))
    print(json.dumps({"ok": True, "figures": len(plot_data.get("figures", [])),
                      "spec": os.path.join(a.work, "figure_spec.json"),
                      "script": script_path}, ensure_ascii=False))
    return 0


def cmd_render(a):
    makedirs_for(a)
    spec_path = os.path.join(a.work, "figure_spec.json")
    spec, err = C.load_json(spec_path)
    if spec is None:
        print(json.dumps({"ok": False, "error": "figure_spec.json 缺失: %s" % (err or "")},
                         ensure_ascii=False))
        return 2
    records, method = C.render_figures(spec, a.work, a.out)
    C.save_json(os.path.join(a.work, "render_records.json"),
                {"records": records, "method": method, "time": C.now_iso()})
    print(json.dumps({"ok": method != "failed", "method": method,
                      "records": records}, ensure_ascii=False))
    return 0 if method != "failed" else 1


def cmd_validate(a):
    result, err = C.load_json(a.result)
    if result is None:
        print(json.dumps({"ok": False, "errors": ["result.json 不可解析: %s" % (err or "")]},
                         ensure_ascii=False))
        return 1
    errors, warnings = C.validate_result(result, a.output_dir)
    print(json.dumps({"ok": not errors, "errors": errors, "warnings": warnings},
                     ensure_ascii=False))
    return 0 if not errors else 1


def cmd_finalize(a):
    result_path = os.path.join(a.out, "result.json")
    result, err = C.load_json(result_path)
    if result is None:
        print(json.dumps({"ok": False, "error": "result.json 不存在或不可解析: %s" % (err or "")},
                         ensure_ascii=False))
        return 2
    case_path, task_path, materials, warns = C.discover_inputs(a.input)
    case_data, _ = C.load_case(case_path)
    data_index = C.scan_data_files(materials)
    spec, _ = C.load_json(os.path.join(a.work, "figure_spec.json"))
    if spec is None:
        spec = {"plot_data": {}, "preferences": C.build_figure_spec(
            case_data, data_index, C.build_plot_data(data_index),
            C.load_task(task_path))["preferences"]}
    records_path = os.path.join(a.work, "render_records.json")
    rec_json, _ = C.load_json(records_path)
    records = (rec_json or {}).get("records", [])
    method = (rec_json or {}).get("method", "none")
    result = C.finalize(result, case_data, data_index, spec, records, method,
                        a.out, warns)
    # 回填 output_contract（若之前骨架未填全）
    contract = C.output_contract_of(case_data)
    fig_records = result.get("outputs", {}).get("figures", [])
    fig_paths = [r.get("path") for r in fig_records if r.get("path")]
    ctx = {
        "case_id": result.get("case_id"),
        "status": result.get("status"),
        "figures": fig_records,
        "figure_files": fig_paths,
        "plots": fig_records,
        "images": fig_paths,
        "script": result.get("outputs", {}).get("script"),
        "script_file": result.get("outputs", {}).get("script"),
        "spec": result.get("outputs", {}).get("spec"),
        "data_files": result.get("sources", []),
        "sources": result.get("sources", []),
        "uncertainty": result.get("uncertainty", []),
        "change_log": result.get("change_log", []),
    }
    if contract is not None:
        C.fill_contract(result, contract, ctx)
    C.save_json(result_path, result)
    print(json.dumps({"ok": True, "status": result.get("status"),
                      "figures": len(result.get("outputs", {}).get("figures", [])),
                      "sources": len(result.get("sources", [])),
                      "uncertainty": len(result.get("uncertainty", []))},
                     ensure_ascii=False))
    return 0


def cmd_run(a):
    steps = [cmd_scaffold, cmd_discover, cmd_generate, cmd_render, cmd_finalize]
    codes = []
    for fn in steps:
        code = fn(a)
        codes.append(code)
        if code not in (0,):
            # render 失败不阻断 finalize（仍有 SVG 回退或诚实标注）
            pass
    return 0 if codes[-1] == 0 else 1


def makedirs_for(a):
    C.makedirs(a.out)
    C.makedirs(a.work)


def build_parser():
    ap = argparse.ArgumentParser(prog="main.py",
                                 description="电池充放电与循环性能作图 Skill 管线")
    common = argparse.ArgumentParser(add_help=False)
    common.add_argument("--input", default="/input")
    common.add_argument("--out", default="/app/output")
    common.add_argument("--work", default="/app/work")
    sub = ap.add_subparsers(dest="cmd")

    for name in ("scaffold", "discover", "generate", "render", "finalize", "run"):
        p = sub.add_parser(name, parents=[common], help="%s 阶段" % name)
        p.set_defaults(func=globals()["cmd_" + name])

    v = sub.add_parser("validate", parents=[common], help="校验 result.json 与产物")
    v.add_argument("--result", default="/app/output/result.json")
    v.add_argument("--output-dir", default="/app/output")
    v.set_defaults(func=cmd_validate)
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
