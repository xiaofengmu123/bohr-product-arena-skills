#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""slides-01 命令行入口。

子命令是「可选单次工具」，Agent 按需调用，不必串成一条流水线：

  scaffold    立即落盘一版合法 partial result.json 骨架 + 三份中间产物骨架
              （前 3 分钟必须执行，之后只做增量改进）
  inspect     扫描 /input，打印 case_id、output_contract 键名与材料清单
  init-model  幂等补全 work/ 下 source_model/figure_model/plan 三份骨架
  validate    校验三份中间表示与 result.json 的证据溯源 / 契约完整
  build-pptx  由 work/plan.json 生成可编辑 pptx（提供模板则尽力继承主题配色）
  pdf-pages   统计 PDF 页数（核对「源文件页数 == 导出 PDF 页数」）
  finalize    合并骨架 + 中间表示 + 产物信息，写回最终 result.json

退出码约定：0=成功；1=业务性失败（输入缺失/校验不过，已写 errors）；2=意外异常。
"""

from __future__ import annotations

import argparse
import json
import sys
import time
from pathlib import Path

import core_impl as core

for _s in (sys.stdout, sys.stderr):
    try:
        _s.reconfigure(encoding="utf-8", errors="replace")
    except (AttributeError, ValueError):
        pass


def _path_of(dest, default=None):
    if dest is None or dest == "":
        return Path(default) if default else Path.cwd()
    p = Path(dest)
    return p if p.is_absolute() else (Path.cwd() / p)


def _load_case(input_root):
    case, err = core.read_json(Path(input_root) / "case.json")
    if err:
        return {}, [f"case.json unavailable: {err}"]
    return (case if isinstance(case, dict) else {}), []


def _emit(obj):
    print(json.dumps(obj, ensure_ascii=False, indent=2))


def cmd_scaffold(args):
    input_root = _path_of(getattr(args, "input", None), core.DEFAULT_INPUT)
    output = _path_of(getattr(args, "output", None), core.DEFAULT_OUTPUT)
    work = _path_of(getattr(args, "work", None), core.DEFAULT_WORK)
    case, errs = _load_case(input_root)
    result = core.scaffold_result(case, status=getattr(args, "status", None) or "partial")
    for e in errs:
        result.setdefault("errors", []).append(e)
    models = core.init_models(input_root, work)
    ok = core.write_json(output / "result.json", result)
    _emit({"ok": ok, "case_id": result.get("case_id"),
           "status": result.get("status"),
           "result": str(output / "result.json"),
           "models": models, "errors": errs})
    return 0 if ok else 1


def cmd_inspect(args):
    input_root = _path_of(getattr(args, "input", None), core.DEFAULT_INPUT)
    case, errs = _load_case(input_root)
    case_id, keys, degraded = core.discover_contract(case)
    items = core.inventory_input(input_root)
    _emit({"case_id": case_id, "output_contract_keys": keys,
           "contract_degraded": degraded, "materials": items, "errors": errs})
    return 0


def cmd_init_model(args):
    input_root = _path_of(getattr(args, "input", None), core.DEFAULT_INPUT)
    work = _path_of(getattr(args, "work", None), core.DEFAULT_WORK)
    _emit({"ok": True, "models": core.init_models(input_root, work)})
    return 0


def _load_models(work):
    models = {}
    for name in ("source_model.json", "figure_model.json", "plan.json"):
        obj, err = core.read_json(Path(work) / name)
        models[name] = (obj if isinstance(obj, dict) else {}), err
    return models


def cmd_validate(args):
    work = _path_of(getattr(args, "work", None), core.DEFAULT_WORK)
    result_path = _path_of(getattr(args, "result", None),
                           core.DEFAULT_OUTPUT / "result.json")
    models = _load_models(work)
    findings = []
    if models["source_model.json"][1] is None:
        findings += core.validate_source_model(models["source_model.json"][0])
    else:
        findings.append({"level": "warning", "code": "source_missing",
                         "message": models["source_model.json"][1]})
    fig_obj = models["figure_model.json"][0]
    if models["figure_model.json"][1] is None:
        findings += [f for it in (fig_obj.get("items") or [])
                     for f in core.validate_figure_item(it)]
        figure_ids = {it.get("id") for it in (fig_obj.get("items") or [])
                      if isinstance(it, dict)}
    else:
        findings.append({"level": "warning", "code": "figure_missing",
                         "message": models["figure_model.json"][1]})
        figure_ids = None
    plan_obj = models["plan.json"][0]
    if models["plan.json"][1] is None:
        findings += core.validate_plan(plan_obj, figure_ids)
    else:
        findings.append({"level": "error", "code": "plan_missing",
                         "message": models["plan.json"][1]})

    if result_path and Path(result_path).is_file():
        res, rerr = core.read_json(result_path)
        if rerr is None and isinstance(res, dict):
            _, keys, _ = core.discover_contract(
                {"output_contract": res.get("output_contract")}
                if res.get("output_contract") else {})
            findings += core.validate_result(res, keys)
    errors = [f for f in findings if f["level"] == "error"]
    _emit({"ok": not errors, "findings": findings,
           "errors": errors, "warnings":
           [f for f in findings if f["level"] == "warning"]})
    return 0 if not errors else 1


def cmd_build(args):
    work = _path_of(getattr(args, "work", None), core.DEFAULT_WORK)
    plan_path = _path_of(getattr(args, "plan", None), Path(work) / "plan.json")
    out_path = _path_of(getattr(args, "out", None))
    template = _path_of(getattr(args, "template", None)) \
        if getattr(args, "template", None) else None
    if out_path is None:
        print(json.dumps({"ok": False, "errors": ["--out 必填"]},
                         ensure_ascii=False))
        return 1
    plan, err = core.read_json(plan_path)
    if err:
        print(json.dumps({"ok": False, "errors": [err]}, ensure_ascii=False))
        return 1
    fig_obj, _ = core.read_json(Path(work) / "figure_model.json")
    figure_ids = {it.get("id") for it in (fig_obj or {}).get("items", [])
                  if isinstance(it, dict)}
    findings = core.validate_plan(plan, figure_ids)
    if any(f["level"] == "error" for f in findings):
        print(json.dumps({"ok": False, "errors": findings},
                         ensure_ascii=False, indent=2))
        return 1
    ok, err2, info = core.build_pptx(plan, out_path, template_path=template)
    if not ok:
        print(json.dumps({"ok": False, "errors": [err2]}, ensure_ascii=False))
        return 1
    ok_v, verr = core.validate_pptx(out_path)
    _emit({"ok": ok_v, "slides": info.get("slides"),
           "inherited_template": info.get("inherited_template"),
           "theme_note": info.get("theme_note"), "pptx_validate": verr,
           "output": str(out_path)})
    return 0 if ok_v else 1


def cmd_pdfpages(args):
    n = core.pdf_page_count(_path_of(args.pdf))
    _emit({"pages": n, "valid": n >= 0})
    return 0


def cmd_finalize(args):
    input_root = _path_of(getattr(args, "input", None), core.DEFAULT_INPUT)
    output = _path_of(getattr(args, "output", None), core.DEFAULT_OUTPUT)
    work = _path_of(getattr(args, "work", None), core.DEFAULT_WORK)
    pptx_path = _path_of(getattr(args, "pptx", None))
    pdf_path = _path_of(getattr(args, "pdf", None))

    result_path = output / "result.json"
    if Path(result_path).is_file():
        result, rerr = core.read_json(result_path)
        result = result if (rerr is None and isinstance(result, dict)) \
            else core.scaffold_result({})
    else:
        case, case_errs = _load_case(input_root)
        result = core.scaffold_result(case)
        for e in case_errs:
            result.setdefault("errors", []).append(e)

    # 中间表示合并进 result（可复核性核心）。
    models = _load_models(work)
    intermediates = {}
    for name, (obj, err) in models.items():
        key = name.replace(".json", "")
        if err is None and isinstance(obj, dict):
            intermediates[key] = obj
        else:
            result.setdefault("degradations", []).append(
                {"artifact": name, "reason": err or "missing"})

    plan = models["plan.json"][0]
    evidence_map = []
    for s in (plan.get("slides") or []):
        evidence_map.append({
            "page_id": s.get("page_id"),
            "role": s.get("role"),
            "claim": s.get("claim"),
            "figure_refs": s.get("figure_refs") or [],
            "evidence": s.get("evidence") or [],
            "numeric_inference": bool(s.get("numeric_inference")),
            "speaker_note": s.get("speaker_note") or s.get("notes"),
        })
    result["evidence_map"] = evidence_map

    artifacts = {}
    if pptx_path and Path(pptx_path).is_file():
        ok_v, verr = core.validate_pptx(pptx_path)
        artifacts["pptx"] = str(pptx_path)
        if not ok_v:
            result.setdefault("degradations", []).append(
                {"artifact": "pptx", "reason": verr})
    if pdf_path and Path(pdf_path).is_file():
        pages = core.pdf_page_count(pdf_path)
        artifacts["pdf"] = str(pdf_path)
        artifacts["pdf_pages"] = pages
    result["artifacts"] = artifacts
    result["intermediates"] = intermediates

    # 来源清单：优先取 source_model 的 document，其次回退输入目录扫描。
    if result.get("sources") in (None, []):
        srcs = []
        doc = intermediates.get("source_model", {}).get("document") or {}
        if doc.get("source_id"):
            srcs.append({"path": doc.get("source_id"),
                         "kind": "paper", "pages": doc.get("pages")})
        for it in core.inventory_input(input_root):
            if it["kind"] in ("paper", "report", "template"):
                srcs.append({"path": it["path"], "kind": it["kind"],
                             "size": it["size"]})
        # 去重保序
        seen, uniq = set(), []
        for s in srcs:
            if s["path"] in seen:
                continue
            seen.add(s["path"])
            uniq.append(s)
        result["sources"] = uniq

    # 契约字段回填 + 诚实状态。
    core.fill_contract_values(result, artifacts, intermediates, evidence_map)
    if not evidence_map:
        if not (result.get("errors") or result.get("degradations")):
            result["status"] = "insufficient_evidence"
        else:
            result["status"] = "input_error" if result.get("errors") \
                else "partial"
    elif (result.get("degradations") or result.get("errors")
          or result.get("pending_human")):
        result["status"] = "partial"
    else:
        result["status"] = "ok"
    result["runtime"]["seconds"] = round(
        time.time() - result["runtime"].get("started_at", time.time()), 1)
    result["change_log"].append({
        "step": "finalize", "at": time.time(),
        "note": f"合并中间表示与产物；slides={len(evidence_map)}，"
                f"status={result['status']}"})

    ok = core.write_json(result_path, result)
    _emit({"ok": ok, "case_id": result.get("case_id"),
           "status": result.get("status"),
           "slides": len(evidence_map), "output": str(result_path)})
    return 0 if ok else 1


def build_parser():
    ap = argparse.ArgumentParser(
        prog="main.py",
        description="论文转学术 PPT（slides-01）：证据溯源 + 中间表示 + 可复核产物")
    sub = ap.add_subparsers(dest="cmd", required=True)

    p = sub.add_parser("scaffold", help="落盘 result.json 骨架 + 中间产物骨架")
    p.add_argument("--input", default=None)
    p.add_argument("--output", default=None)
    p.add_argument("--work", default=None)
    p.add_argument("--status", default=None,
                   choices=core.STATUSES)
    p.set_defaults(func=cmd_scaffold)

    p = sub.add_parser("inspect", help="扫描输入，打印契约键与材料清单")
    p.add_argument("--input", default=None)
    p.set_defaults(func=cmd_inspect)

    p = sub.add_parser("init-model", help="幂等补全三份中间表示骨架")
    p.add_argument("--input", default=None)
    p.add_argument("--work", default=None)
    p.set_defaults(func=cmd_init_model)

    p = sub.add_parser("validate", help="校验中间表示与 result.json")
    p.add_argument("--work", default=None)
    p.add_argument("--result", default=None)
    p.set_defaults(func=cmd_validate)

    p = sub.add_parser("build-pptx", help="由 plan.json 生成可编辑 pptx")
    p.add_argument("--plan", default=None)
    p.add_argument("--work", default=None)
    p.add_argument("--out", required=True)
    p.add_argument("--template", default=None)
    p.set_defaults(func=cmd_build)

    p = sub.add_parser("pdf-pages", help="统计 PDF 页数")
    p.add_argument("--pdf", required=True)
    p.set_defaults(func=cmd_pdfpages)

    p = sub.add_parser("finalize", help="合并骨架/中间表示/产物，写回 result.json")
    p.add_argument("--input", default=None)
    p.add_argument("--output", default=None)
    p.add_argument("--work", default=None)
    p.add_argument("--pptx", default=None)
    p.add_argument("--pdf", default=None)
    p.set_defaults(func=cmd_finalize)

    return ap


def main(argv=None):
    ap = build_parser()
    args = ap.parse_args(argv)
    try:
        return args.func(args)
    except Exception as e:  # noqa: BLE001
        print(json.dumps({"ok": False, "fatal": f"{type(e).__name__}: {e}"},
                         ensure_ascii=False))
        return 2


if __name__ == "__main__":
    sys.exit(main())
