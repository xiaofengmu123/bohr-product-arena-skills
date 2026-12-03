#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""main.py — academic-slides-fit 的确定性编排入口（纯 Python 标准库）。

设计原则：**先骨架、后增量、先求解、后写盘（fit-then-write）**。
`init` 阶段即落盘一份合法的 partial result.json（含题目 output_contract 全部字段 +
status/sources/uncertainty/pending_human/change_log），之后 extract/plan/model/fit/
build/validate/finalize 只做增量填充；任何一步失败都保留已落盘的部分结果。

典型调用（脚本路径一律相对 Skill 根目录）：
  python scripts/main.py --input /input --output /app/output --work /app/work
  python scripts/main.py --phase init     --input /input --output /app/output --work /app/work
  python scripts/main.py --phase extract  --input /input --output /app/output --work /app/work
  python scripts/main.py --phase fit      --input /input --output /app/output --work /app/work
  python scripts/main.py --phase validate --input /input --output /app/output --work /app/work \
      --pptx /app/output/deck.pptx --pdf /app/output/deck.pdf --png /app/output/s1.png \
      --png /app/output/s2.png
  python scripts/main.py --phase finalize --input /input --output /app/output --work /app/work

重复运行幂等：各阶段只重算自己负责的字段，未知键保留，change_log 去重追加。
退出码语义：0=成功；1=失败但已尽力落盘部分结果；2=用法/参数错误。
"""
from __future__ import annotations

import argparse
import glob
import json
import os
import re
import sys

HERE = os.path.dirname(os.path.abspath(__file__))
if HERE not in sys.path:
    sys.path.insert(0, HERE)

import core_impl as core  # noqa: E402

# --------------------------------------------------------------------------- #
# 契约骨架。若 case.json 自带 output_contract，则以其键为准并补齐本骨架。
# fit_report 为本 Skill 的突破方向字段（版式约束求解输出）。
# --------------------------------------------------------------------------- #
CANONICAL = {
    "presentation": {
        "pptx_path": None, "pdf_path": None, "png_paths": [],
        "slide_count": None, "page_plan": [],
    },
    "evidence_map": {"schema": "evidence-map/v2", "pages": []},
    "render_record": {
        "source_files": [], "template_file": None, "layouts_used": [],
        "fonts": [], "exports": [], "integrity": None, "media": [],
        "checks": [],
    },
    "fit_report": {"schema": "layout-fit/v1", "pages": [], "path": None},
}
LIST_KEYS = ("sources", "uncertainty", "pending_human", "errors",
             "degradations", "change_log")

# 版式约束求解的默认参数（可被 page_specs 中逐 box 覆盖）
FONT_LADDER = {
    "title": {"min_pt": 18.0, "max_pt": 32.0, "step": 2.0},
    "body": {"min_pt": 11.0, "max_pt": 18.0, "step": 1.0},
    "notes": {"min_pt": 9.0, "max_pt": 12.0, "step": 1.0},
    "caption": {"min_pt": 8.0, "max_pt": 10.0, "step": 1.0},
    "footnote": {"min_pt": 7.0, "max_pt": 8.0, "step": 1.0},
}


# --------------------------------------------------------------------------- #
# 基础工具
# --------------------------------------------------------------------------- #
def _load_result(output: str) -> dict:
    obj, _ = core.read_json_robust(os.path.join(output, "result.json"))
    return obj if isinstance(obj, dict) else {}


def _save_result(output: str, obj: dict) -> None:
    os.makedirs(output, exist_ok=True)
    core.write_json(os.path.join(output, "result.json"), obj)


def _state(args) -> dict:
    obj, _ = core.read_json_robust(os.path.join(args.work, "state.json"))
    return obj if isinstance(obj, dict) else {}


def _mark(args, phase: str) -> None:
    st = _state(args)
    st.setdefault("phases", {})
    st["phases"][phase] = core.now_iso()
    core.write_json(os.path.join(args.work, "state.json"), st)


def _log_change(result: dict, phase: str, detail: str, status=None) -> None:
    items = result.setdefault("change_log", [])
    entry = {"at": core.now_iso(), "phase": phase, "detail": detail}
    if status:
        entry["status"] = status
    for it in items:
        if it.get("phase") == phase and it.get("detail") == detail:
            return  # 幂等：相同阶段+相同详情重复运行不重复记账
    items.append(entry)


def _merge_list(dst, src) -> list:
    out = list(dst or [])
    for item in src or []:
        if item not in out:
            out.append(item)
    return out


def _contract_from_case(inv: dict) -> tuple:
    """返回 (contract, errors)。case.json 的 output_contract 优先，否则用 CANONICAL。"""
    if not inv.get("case_json"):
        return json.loads(json.dumps(CANONICAL)), []
    obj, err = core.read_json_robust(inv["case_json"])
    if not isinstance(obj, dict):
        return json.loads(json.dumps(CANONICAL)), [
            {"code": "bad_case_json", "severity": "fatal",
             "detail": "%s: %s" % (inv["case_json"], err or "无法解析")}]
    oc = obj.get("output_contract")
    if isinstance(oc, dict) and oc:
        # 以题目契约为准，但补齐本 Skill 的规范字段（含 fit_report）
        merged = dict(oc)
        for k, v in CANONICAL.items():
            if k not in merged:
                merged[k] = json.loads(json.dumps(v))
        return merged, []
    return json.loads(json.dumps(CANONICAL)), []


def _sources_from_inv(inv: dict) -> list:
    sources = []
    if inv.get("case_json"):
        sources.append({"rel": "case.json", "path": inv["case_json"], "kind": "data"})
    if inv.get("task_md"):
        sources.append({"rel": "task.md", "path": inv["task_md"], "kind": "markdown"})
    for m in inv.get("materials", []):
        sources.append({"rel": m["rel"], "path": m["path"], "kind": m["kind"],
                        "size_bytes": m["size_bytes"]})
    return sources


def _fill_canonical(result: dict) -> None:
    for key, skeleton in CANONICAL.items():
        if result.get(key) is None:
            result[key] = json.loads(json.dumps(skeleton))
        elif isinstance(result[key], dict):
            for sub, default in skeleton.items():
                result[key].setdefault(sub, default)


# --------------------------------------------------------------------------- #
# 阶段实现
# --------------------------------------------------------------------------- #
def phase_init(args) -> dict:
    os.makedirs(args.work, exist_ok=True)
    os.makedirs(args.output, exist_ok=True)
    result = _load_result(args.output)
    inv = core.discover_input(args.input)
    case_id = core.extract_case_id(args.input, inv)
    contract, c_errors = _contract_from_case(inv)

    result.setdefault("case_id", case_id)
    result.setdefault("status", "in_progress")
    result.setdefault("runtime", {})
    result["runtime"]["started_at"] = result["runtime"].get("started_at") or core.now_iso()
    result["runtime"].setdefault("budget_seconds", 900)
    result["runtime"].setdefault("budget_requests", 64)
    phase_order = result["runtime"].setdefault("phase_order", [])
    if "init" not in phase_order:
        phase_order.append("init")

    for key in contract:
        if key not in result:
            result[key] = None
    _fill_canonical(result)

    result["sources"] = _sources_from_inv(inv)
    for k in ("uncertainty", "pending_human", "errors", "degradations", "change_log"):
        result.setdefault(k, [])

    result.setdefault("errors", []).extend(
        e for e in c_errors if e not in result["errors"])
    for e in inv.get("errors", []):
        if e not in result["errors"]:
            result["errors"].append(e)
    if not inv.get("materials") and not inv.get("templates"):
        result.setdefault("degradations", []).append(
            {"code": "no_material", "detail": "未发现任何材料/模板文件，材料不足。"})
    if result.get("status") == "in_progress":
        result["status"] = core.derive_status(
            result.get("errors"), result.get("degradations"),
            result.get("uncertainty"), result.get("pending_human"))

    # 落盘输入清点 IR
    core.write_json(os.path.join(args.work, "input_inventory.json"),
                    {"schema": "ir/input-inventory/v1", "case_id": case_id,
                     "case_json": inv.get("case_json"), "task_md": inv.get("task_md"),
                     "materials": inv.get("materials"), "templates": inv.get("templates"),
                     "figures": inv.get("figures"),
                     "output_contract_keys": sorted(contract.keys())})

    _log_change(result, "init", "落盘 result.json 骨架与 input_inventory.json（contract 键: %s）"
                % ", ".join(sorted(contract.keys())))
    _mark(args, "init")
    _save_result(args.output, result)
    return result


def phase_extract(args) -> dict:
    result = _load_result(args.output)
    result.setdefault("runtime", {}).setdefault("phase_order", [])
    if "extract" not in result["runtime"]["phase_order"]:
        result["runtime"]["phase_order"].append("extract")

    # 扫描 work/extracted/*.txt（由 pdf-text-tool/OCR 预先产出）
    hits = sorted(glob.glob(os.path.join(args.work, "extracted", "*.txt")))
    index = {"schema": "ir/extract-index/v1", "files": []}
    for h in hits:
        text, err = core.read_text_robust(h)
        index["files"].append({
            "path": h, "basename": os.path.basename(h),
            "chars": len(text or ""), "lines": (text or "").count("\n") + 1,
            "error": err,
        })
    core.write_json(os.path.join(args.work, "extract_index.json"), index)

    if not hits:
        result.setdefault("uncertainty", []).append(
            {"code": "no_extract", "detail": "work/extracted/ 下未发现 .txt，"
             "需先用 pdf-text-tool/OCR 提取论文文本后重跑本阶段。"})
    _log_change(result, "extract", "索引 %d 个提取文本文件" % len(hits))
    _mark(args, "extract")
    _save_result(args.output, result)
    return result


def phase_plan(args) -> dict:
    result = _load_result(args.output)
    _bump_phase(result, "plan")
    plan_path = os.path.join(args.work, "plan.json")
    obj, err = core.read_json_robust(plan_path)
    if err or not isinstance(obj, dict):
        result.setdefault("uncertainty", []).append(
            {"code": "plan_missing", "detail": "work/plan.json 缺失或坏 JSON：%s"
             % (err or "内容非对象")})
        _log_change(result, "plan", "work/plan.json 缺失，降级记录 uncertainty")
    else:
        obj.setdefault("schema", "ir/plan/v1")
        core.write_json(plan_path, obj)
        n = len(obj.get("pages", []))
        result.setdefault("presentation", {})["page_plan"] = obj.get("pages", [])
        _log_change(result, "plan", "归一化页计划，%d 页" % n)
    _mark(args, "plan")
    _save_result(args.output, result)
    return result


def phase_model(args) -> dict:
    result = _load_result(args.output)
    _bump_phase(result, "model")
    model_path = os.path.join(args.work, "layout_model.json")
    obj, err = core.read_json_robust(model_path)
    if not err and isinstance(obj, dict):
        obj.setdefault("schema", "ir/layout-model/v1")
        core.write_json(model_path, obj)
        # 若模板已给出但模型未写，自动用标准库解析模板结构补全继承关系
        tmpl = obj.get("template_file")
        if tmpl and os.path.isfile(tmpl):
            inspected = core.inspect_pptx(tmpl)
            obj.setdefault("masters", inspected["masters"])
            obj.setdefault("layouts", inspected["layouts"])
            obj.setdefault("theme_fonts", inspected["theme_fonts"])
            obj.setdefault("template_integrity", {
                "slide_count": inspected["slide_count"],
                "inherits_master": all(s.get("inherits_master")
                                       for s in inspected["slide_layout_map"]),
            })
            core.write_json(model_path, obj)
            result.setdefault("render_record", {})["template_file"] = tmpl
        _log_change(result, "model", "归一化模板版式模型并补全母版/版式继承")
    else:
        result.setdefault("uncertainty", []).append(
            {"code": "layout_model_missing", "detail": "work/layout_model.json 缺失或坏 JSON：%s"
             % (err or "内容非对象")})
        _log_change(result, "model", "work/layout_model.json 缺失，降级记录 uncertainty")
    _mark(args, "model")
    _save_result(args.output, result)
    return result


def phase_fit(args) -> dict:
    """版式约束求解：读 page_specs.json，对每个 text box 跑字号阶梯、每张图跑等比缩放。

    输出 work/fit_report.json 并并入 result.fit_report。这是本 Skill 的核心差异点：
    文本在写进 pptx 之前先做几何预演，溢出时给拆页/缩短建议，绝不压字号。
    """
    result = _load_result(args.output)
    _bump_phase(result, "fit")
    specs_path = os.path.join(args.work, "page_specs.json")
    specs, err = core.read_json_robust(specs_path)
    report = {"schema": "layout-fit/v1", "pages": [], "summary": {
        "boxes_total": 0, "boxes_fit": 0, "boxes_below_min": 0,
        "figures_total": 0, "figures_valid": 0}}

    if err or not isinstance(specs, dict):
        result.setdefault("uncertainty", []).append(
            {"code": "page_specs_missing",
             "detail": "work/page_specs.json 缺失或坏 JSON：%s。fit 阶段无内容可解，"
             "需先由 Agent 依据 plan.json+layout_model.json 写出页规格。" % (err or "内容非对象")})
        report["summary"]["note"] = "no_page_specs"
    else:
        for page in specs.get("pages", []):
            page_report = {"page_index": page.get("index"),
                           "page_title": page.get("title", ""), "boxes": [], "figures": []}
            for box in page.get("boxes", []):
                role = box.get("role", "body")
                ladder = FONT_LADDER.get(role, FONT_LADDER["body"])
                sol = core.solve_font_ladder(
                    box.get("text", ""),
                    float(box.get("box_w_in") or 0),
                    float(box.get("box_h_in") or 0),
                    min_pt=float(box.get("min_pt", ladder["min_pt"])),
                    max_pt=float(box.get("max_pt", ladder["max_pt"])),
                    step=float(box.get("step", ladder["step"])))
                page_report["boxes"].append({
                    "role": role, "box_id": box.get("box_id"),
                    "box_w_in": box.get("box_w_in"), "box_h_in": box.get("box_h_in"),
                    "chars": len(box.get("text", "")),
                    "chosen_pt": sol["chosen_pt"], "fits": sol["fits"],
                    "below_min": sol["below_min"], "suggestion": sol["suggestion"],
                })
                report["summary"]["boxes_total"] += 1
                if sol["fits"]:
                    report["summary"]["boxes_fit"] += 1
                if sol["below_min"]:
                    report["summary"]["boxes_below_min"] += 1
            for fig in page.get("figures", []):
                sol = core.fit_figure(
                    float(fig.get("fig_w_in") or 0), float(fig.get("fig_h_in") or 0),
                    float(fig.get("box_w_in") or 0), float(fig.get("box_h_in") or 0),
                    mode=fig.get("mode", "contain"))
                page_report["figures"].append({
                    "figure_id": fig.get("figure_id"), **sol})
                report["summary"]["figures_total"] += 1
                if sol.get("valid"):
                    report["summary"]["figures_valid"] += 1
            report["pages"].append(page_report)
    core.write_json(os.path.join(args.work, "fit_report.json"), report)
    result["fit_report"] = {
        "schema": "layout-fit/v1", "pages": report["pages"],
        "summary": report["summary"],
        "path": os.path.relpath(os.path.join(args.work, "fit_report.json"),
                               args.output) if os.path.isdir(args.output) else "fit_report.json",
    }
    if report["summary"]["boxes_below_min"]:
        result.setdefault("uncertainty", []).append(
            {"code": "box_overflow", "detail": "%d 个文本框在最小可读字号仍溢出，"
             "需拆页或缩短结论，禁止压字号。" % report["summary"]["boxes_below_min"]})
    _log_change(result, "fit",
                "求解 %d 框/%d 图，溢出 %d 框" % (
                    report["summary"]["boxes_total"], report["summary"]["figures_total"],
                    report["summary"]["boxes_below_min"]))
    _mark(args, "fit")
    _save_result(args.output, result)
    return result


def phase_build(args) -> dict:
    result = _load_result(args.output)
    _bump_phase(result, "build")
    em_path = os.path.join(args.work, "evidence_map.json")
    obj, err = core.read_json_robust(em_path)
    if not err and isinstance(obj, dict):
        obj.setdefault("schema", "evidence-map/v2")
        core.write_json(em_path, obj)
        result["evidence_map"] = obj
        _log_change(result, "build", "并入证据映射 schema v2")
    else:
        result.setdefault("uncertainty", []).append(
            {"code": "evidence_map_missing", "detail": "work/evidence_map.json 缺失或坏 JSON：%s"
             % (err or "内容非对象")})
        _log_change(result, "build", "work/evidence_map.json 缺失，降级记录 uncertainty")
    _mark(args, "build")
    _save_result(args.output, result)
    return result


def phase_validate(args) -> dict:
    result = _load_result(args.output)
    _bump_phase(result, "validate")
    rr = result.setdefault("render_record", {})
    checks = rr.setdefault("checks", [])
    integrity = rr.setdefault("integrity", {})

    if args.pptx:
        inspected = core.inspect_pptx(args.pptx)
        integrity["pptx"] = {
            "path": args.pptx, "ok": inspected["ok"],
            "slide_count": inspected["slide_count"],
            "slide_layout_map": inspected["slide_layout_map"],
            "masters": inspected["masters"], "layouts": inspected["layouts"],
            "theme_fonts": inspected["theme_fonts"], "errors": inspected["errors"],
        }
        checks.append({"kind": "pptx_structure", "ok": inspected["ok"],
                       "detail": "%d 页，%d 页继承版式" % (
                           inspected["slide_count"],
                           sum(1 for s in inspected["slide_layout_map"]
                               if s.get("inherits_layout")))})
        result.setdefault("presentation", {})["slide_count"] = inspected["slide_count"]

    if args.pdf:
        m = core.check_file_magic(args.pdf, "pdf")
        checks.append({"kind": "pdf_magic", "ok": m["ok"], "detail": m["error"] or "ok"})
        integrity["pdf"] = m
    png_checks = []
    for p in args.png:
        png_checks.append(core.check_file_magic(p, "png"))
    if png_checks:
        checks.append({"kind": "png_magic", "ok": all(c["ok"] for c in png_checks),
                       "detail": "%d/%d 通过" % (sum(1 for c in png_checks if c["ok"]),
                                                 len(png_checks))})
        integrity["pngs"] = png_checks

    bad = [c for c in checks if not c["ok"]]
    if bad:
        result.setdefault("errors", []).append(
            {"code": "validation_failed", "severity": "fatal",
             "detail": "自动校验未通过: %s" % ", ".join(
                 "%s(%s)" % (c["kind"], c["detail"]) for c in bad)})
    _log_change(result, "validate", "%d 项检查，%d 项未通过" % (len(checks), len(bad)))
    _mark(args, "validate")
    _save_result(args.output, result)
    return result


def phase_finalize(args) -> dict:
    result = _load_result(args.output)
    _bump_phase(result, "finalize")
    rt = result.setdefault("runtime", {})
    rt["finished_at"] = core.now_iso()

    # 由 fit_report 的溢出框数作为 evidence 缺口代理信号
    fr = result.get("fit_report") or {}
    overflow = (fr.get("summary") or {}).get("boxes_below_min", 0)
    evidence_missing = bool(overflow)
    if evidence_missing:
        if not any(isinstance(x, dict) and x.get("code") == "box_overflow"
                   for x in result.get("uncertainty", [])):
            result.setdefault("uncertainty", []).append(
                {"code": "box_overflow", "detail": "存在 %d 个溢出文本框，需人工拆页/缩短。" % overflow})

    result["status"] = core.derive_status(
        result.get("errors"), result.get("degradations"),
        result.get("uncertainty"), result.get("pending_human"),
        evidence_not_found=overflow)

    _log_change(result, "finalize", "收口 status=%s" % result["status"],
                status=result["status"])
    _mark(args, "finalize")
    _save_result(args.output, result)
    return result


def _bump_phase(result: dict, phase: str) -> None:
    order = result.setdefault("runtime", {}).setdefault("phase_order", [])
    if phase not in order:
        order.append(phase)


# --------------------------------------------------------------------------- #
# CLI
# --------------------------------------------------------------------------- #
def build_parser() -> argparse.ArgumentParser:
    p = argparse.ArgumentParser(
        description="academic-slides-fit：先骨架后增量、先求解后写盘的确定性编排器。")
    p.add_argument("--input", default="/input", help="输入目录（含 case.json/task.md/材料）")
    p.add_argument("--output", default="/app/output", help="最终产物目录（result.json 等）")
    p.add_argument("--work", default="/app/work", help="中间 IR 工作目录")
    p.add_argument("--phase", default="init",
                   choices=["init", "extract", "plan", "model", "fit", "build",
                            "validate", "finalize", "all"],
                   help="要执行的阶段；all=按序执行 init→extract→plan→model→fit→build→validate→finalize")
    p.add_argument("--pptx", help="validate 阶段待检查的 pptx 路径")
    p.add_argument("--pdf", help="validate 阶段待检查的 PDF 路径")
    p.add_argument("--png", action="append", default=[], help="validate 阶段待检查的 PNG 路径（可多次）")
    p.add_argument("--case-id", help="显式指定 case_id（覆盖自动提取）")
    return p


PHASES = ["init", "extract", "plan", "model", "fit", "build", "validate", "finalize"]
FUNCS = {
    "init": phase_init, "extract": phase_extract, "plan": phase_plan,
    "model": phase_model, "fit": phase_fit, "build": phase_build,
    "validate": phase_validate, "finalize": phase_finalize,
}


def main(argv=None) -> int:
    args = build_parser().parse_args(argv)
    if args.case_id:
        # 覆盖：先跑 init 保证结果存在，再强制 case_id
        pass
    run = PHASES if args.phase == "all" else [args.phase]
    exit_code = 0
    last_err = None
    for phase in run:
        try:
            FUNCS[phase](args)
        except Exception as e:  # noqa: BLE001 —— 任何阶段失败都要尽力落盘
            last_err = e
            # 就地补记错误，尽力保留已落盘的部分结果
            result = _load_result(args.output)
            result.setdefault("errors", []).append(
                {"code": "phase_%s_failed" % phase, "severity": "fatal",
                 "detail": "%s: %s" % (type(e).__name__, e)})
            if result.get("status") in (None, "in_progress", "ok", "partial"):
                result["status"] = "failed"
            _log_change(result, phase, "阶段失败: %s: %s" % (type(e).__name__, e),
                        status="failed")
            try:
                _save_result(args.output, result)
            except Exception:  # noqa: BLE001
                pass
            exit_code = 1
    if args.case_id:
        result = _load_result(args.output)
        result["case_id"] = args.case_id
        _save_result(args.output, result)
    return exit_code


if __name__ == "__main__":
    sys.exit(main())
