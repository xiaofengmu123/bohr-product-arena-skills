#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""main.py — academic-slides-ir 的确定性编排入口（纯 Python 标准库）。

设计主线是「结构化中间表示（IR）＋可复核重放」。init 阶段即落盘一份合法的
partial result.json 与全部 IR 骨架；之后 extract/plan/model/build/validate/finalize
只做增量填充。任何一步失败都保留已落盘的部分结果，重复运行幂等（未知键保留、
change_log 去重、各阶段只重算自己负责的字段）。

IR 链（每条指向 /app/work/ 下的 JSON）：
  input_inventory → extract_index → plan → {figure_model, layout_model}
    → page_specs → pptx → render_record

典型调用（脚本路径一律相对 Skill 根目录）：
  python scripts/main.py --input /input --output /app/output --work /app/work
  python scripts/main.py --phase init     --input /input --output /app/output --work /app/work
  python scripts/main.py --phase extract  --input /input --output /app/output --work /app/work
  python scripts/main.py --phase plan     --input /input --output /app/output --work /app/work
  python scripts/main.py --phase model    --input /input --output /app/output --work /app/work
  python scripts/main.py --phase build    --input /input --output /app/output --work /app/work
  python scripts/main.py --phase validate --input /input --output /app/output --work /app/work \
      --pptx /app/output/deck.pptx --pdf /app/output/deck.pdf --png /app/output/s1.png
  python scripts/main.py --phase finalize --input /input --output /app/output --work /app/work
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

# 规范契约骨架；若 case.json 自带 output_contract，则以其键为准并补齐这些字段。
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
    "intermediate": {
        "input_inventory": None, "extract_index": None, "plan": None,
        "figure_model": None, "layout_model": None, "page_specs": None,
    },
}

# IR 名称 → work 目录下的文件名。
IR_FILES = {
    "input_inventory": "input_inventory.json",
    "extract_index": "extract_index.json",
    "plan": "plan.json",
    "figure_model": "figure_model.json",
    "layout_model": "layout_model.json",
    "evidence_map": "evidence_map.json",
    "page_specs": "page_specs.json",
}

# 空 IR 骨架 schema（init 时落盘，供 Agent 按 schema 填充）。
IR_SKELETON = {
    "input_inventory": {"schema": "ir/input-inventory/v1", "case_json": None,
                        "task_md": None, "materials": [], "templates": []},
    "extract_index": {"schema": "ir/extract-index/v1", "files": []},
    "plan": {"schema": "ir/plan/v1", "deck_title": None, "audience": None,
             "slide_budget": None, "pages": []},
    "figure_model": {"schema": "ir/figure-model/v1", "figures": []},
    "layout_model": {"schema": "ir/layout-model/v1", "template_file": None,
                     "masters": [], "layouts": [], "theme_fonts": None,
                     "theme_colors": None},
    "evidence_map": {"schema": "evidence-map/v2", "pages": []},
    "page_specs": {"schema": "ir/page-specs/v1", "pages": []},
}

LIST_KEYS = ("sources", "uncertainty", "pending_human", "errors",
             "degradations", "change_log")


def _load_json(path: str) -> dict:
    obj, _ = core.read_json_robust(path)
    return obj if isinstance(obj, dict) else {}


def _load_result(output: str) -> dict:
    return _load_json(os.path.join(output, "result.json"))


def _save_result(output: str, obj: dict) -> None:
    core.write_json(os.path.join(output, "result.json"), obj)


def _load_work(args, name: str) -> dict:
    fname = IR_FILES.get(name, name)
    return _load_json(os.path.join(args.work, fname))


def _save_work(args, name: str, obj: dict) -> str:
    fname = IR_FILES.get(name, name)
    path = os.path.join(args.work, fname)
    core.write_json(path, obj)
    return path


def _mark_phase(args, phase: str) -> None:
    st = _load_json(os.path.join(args.work, "state.json"))
    st.setdefault("phases", {})
    st["phases"][phase] = core.now_iso()
    core.write_json(os.path.join(args.work, "state.json"), st)


def _log_change(result: dict, phase: str, detail: str, status=None) -> None:
    items = result.setdefault("change_log", [])
    entry = {"at": core.now_iso(), "phase": phase, "detail": detail}
    if status:
        entry["status"] = status
    if items and items[-1].get("phase") == phase and items[-1].get("detail") == detail:
        return  # 幂等：相同阶段重复运行不重复记账
    items.append(entry)


def _merge_list(dst: list, src: list) -> list:
    out = list(dst or [])
    for item in src or []:
        if item not in out:
            out.append(item)
    return out


def _init_skeletons(result: dict, contract: dict) -> None:
    """补齐契约骨架；未知键保留，空值填默认。"""
    for key in contract:
        if key not in result:
            result[key] = None
    for key, skeleton in CANONICAL.items():
        if result.get(key) is None:
            result[key] = json.loads(json.dumps(skeleton))
        elif isinstance(result[key], dict) and isinstance(skeleton, dict):
            for sub, default in skeleton.items():
                result[key].setdefault(sub, default)


def _source_entries(inv: dict) -> list:
    src = []
    if inv.get("case_json"):
        src.append({"rel": "case.json", "path": inv["case_json"], "kind": "data"})
    if inv.get("task_md"):
        src.append({"rel": "task.md", "path": inv["task_md"], "kind": "markdown"})
    for m in inv.get("materials", []):
        src.append({"rel": m["rel"], "path": m["path"], "kind": m["kind"],
                    "size_bytes": m.get("size_bytes")})
    for t in inv.get("templates", []):
        src.append({"rel": t["rel"], "path": t["path"], "kind": t["kind"],
                    "size_bytes": t.get("size_bytes")})
    return src


def _publish_ir(result: dict, args, name: str) -> None:
    """把 work 下 IR 文件的相对路径回填 result.intermediate[name]。"""
    fname = IR_FILES.get(name, name)
    path = os.path.join(args.work, fname)
    rel = os.path.relpath(path, args.output).replace("\\", "/") if os.path.isfile(path) else None
    result.setdefault("intermediate", {})[name] = rel


# --------------------------------------------------------------------------- #
# 阶段实现
# --------------------------------------------------------------------------- #
def phase_init(args) -> dict:
    os.makedirs(args.work, exist_ok=True)
    os.makedirs(args.output, exist_ok=True)
    result = _load_result(args.output)
    inv = core.discover_input(args.input)
    case_id = core.find_case_id(args.input, inv)

    result.setdefault("case_id", case_id)
    result.setdefault("status", "in_progress")
    result.setdefault("runtime", {})
    result["runtime"]["started_at"] = result["runtime"].get("started_at") or core.now_iso()
    result["runtime"].setdefault("phase_order", [])
    if "init" not in result["runtime"]["phase_order"]:
        result["runtime"]["phase_order"].append("init")

    contract = core.read_output_contract(inv)
    # 坏 case.json：记录错误并降级，继续用规范契约。
    if inv.get("case_json"):
        _obj, cerr = core.read_json_robust(inv["case_json"])
        if cerr:
            result.setdefault("errors", []).append(
                {"code": "bad_case_json", "detail": "%s: %s" % (inv["case_json"], cerr)})
            result.setdefault("degradations", []).append(
                {"code": "bad_case_json", "detail": "沿用规范契约继续处理"})
    if not contract:
        contract = json.loads(json.dumps(CANONICAL))
    _init_skeletons(result, contract)

    # sources 与 input_inventory。
    result["sources"] = _source_entries(inv)
    inv_obj = {"schema": "ir/input-inventory/v1", "case_json": inv.get("case_json"),
               "task_md": inv.get("task_md"), "materials": inv.get("materials"),
               "templates": inv.get("templates")}
    _save_work(args, "input_inventory", inv_obj)
    _publish_ir(result, args, "input_inventory")

    # 落盘空 IR 骨架（仅当文件不存在；不覆盖 Agent 已写内容）。
    for name, skeleton in IR_SKELETON.items():
        path = os.path.join(args.work, IR_FILES[name])
        if not os.path.isfile(path):
            core.write_json(path, skeleton)

    # 模板候选记入 render_record。
    if inv.get("templates"):
        result.setdefault("render_record", {})["template_file"] = inv["templates"][0]["path"]
    # 无输入时的诚实状态。
    if not inv.get("materials") and not inv.get("templates"):
        result.setdefault("uncertainty", []).append(
            {"code": "no_input_materials", "detail": "未在输入目录发现材料/模板文件"})
    _log_change(result, "init", "落盘 partial result 与 IR 骨架")
    _save_result(args.output, result)
    _mark_phase(args, "init")
    return result


def phase_extract(args) -> dict:
    result = _load_result(args.output)
    inv = core.discover_input(args.input)
    extract_dir = os.path.join(args.work, "extracted")
    os.makedirs(extract_dir, exist_ok=True)

    pdfs = [m for m in inv.get("materials", []) if m.get("kind") == "pdf"]
    index = {"schema": "ir/extract-index/v1", "files": []}
    for pdf in pdfs:
        base = os.path.splitext(os.path.basename(pdf["path"]))[0]
        txt_path = os.path.join(extract_dir, base + ".txt")
        if not os.path.isfile(txt_path) or os.path.getsize(txt_path) == 0:
            ran = core.run_tool(["pdftotext", "-layout", pdf["path"], txt_path])
            if not ran.get("ok"):
                result.setdefault("degradations", []).append(
                    {"code": "pdftotext_unavailable",
                     "detail": "pdf-text-tool 未产出/不可用，文本由 Agent 提取后写回 work/extracted",
                     "file": pdf["rel"]})
        if os.path.isfile(txt_path):
            text, _ = core.read_text_robust(txt_path)
            if text:
                pages = re.split(r"\f", text)  # pdftotext 用换页符分页
                index["files"].append({"source": pdf["path"], "extracted": txt_path,
                                       "page_count": len([p for p in pages if p.strip()]),
                                       "char_count": len(text)})
    # 兼容 Agent 手动放入的 txt 文本材料。
    for m in inv.get("materials", []):
        if m.get("kind") == "text" and m["path"].lower().endswith(".txt"):
            text, _ = core.read_text_robust(m["path"])
            if text:
                index["files"].append({"source": m["path"], "extracted": m["path"],
                                       "page_count": None, "char_count": len(text)})
    _save_work(args, "extract_index", index)
    _publish_ir(result, args, "extract_index")
    _log_change(result, "extract", "提取文本并生成 extract_index（%d 个文件）" % len(index["files"]))
    _save_result(args.output, result)
    _mark_phase(args, "extract")
    return result


def _append_phase(result: dict, phase: str) -> None:
    result.setdefault("runtime", {}).setdefault("phase_order", [])
    if phase not in result["runtime"]["phase_order"]:
        result["runtime"]["phase_order"].append(phase)


def phase_plan(args) -> dict:
    result = _load_result(args.output)
    plan = _load_work(args, "plan")
    if not plan.get("schema"):
        plan["schema"] = "ir/plan/v1"
    # 归一：page_plan 直接从 plan.pages 派生（含 notes/refs）。
    pages = plan.get("pages", [])
    page_plan = []
    for p in pages:
        page_plan.append({
            "index": p.get("index"), "title": p.get("title"),
            "claim": p.get("claim"), "claim_type": p.get("claim_type"),
            "layout": p.get("layout"), "figure_refs": p.get("figure_refs", []),
            "notes": p.get("notes", ""), "refs": p.get("refs", []),
        })
    _save_work(args, "plan", plan)
    result.setdefault("presentation", {})["page_plan"] = page_plan
    if pages:
        result["presentation"]["slide_count"] = len(pages)
    _publish_ir(result, args, "plan")
    _append_phase(result, "plan")
    _log_change(result, "plan", "校验并归一 plan（%d 页）" % len(pages))
    _save_result(args.output, result)
    _mark_phase(args, "plan")
    return result


def phase_model(args) -> dict:
    result = _load_result(args.output)
    for name in ("figure_model", "layout_model"):
        obj = _load_work(args, name)
        if not obj.get("schema"):
            obj["schema"] = IR_SKELETON[name]["schema"]
        _save_work(args, name, obj)
        _publish_ir(result, args, name)
    _append_phase(result, "model")
    _log_change(result, "model", "校验并归一 figure_model/layout_model")
    _save_result(args.output, result)
    _mark_phase(args, "model")
    return result


def phase_build(args) -> dict:
    """把 IR 组装进契约：evidence_map / page_plan / render_record 基础字段。"""
    result = _load_result(args.output)
    plan = _load_work(args, "plan")
    ev = _load_work(args, "evidence_map")
    fig = _load_work(args, "figure_model")
    lay = _load_work(args, "layout_model")
    specs = _load_work(args, "page_specs")

    if ev.get("pages"):
        result.setdefault("evidence_map", {})["pages"] = ev["pages"]
        result["evidence_map"]["schema"] = "evidence-map/v2"
    if plan.get("pages"):
        result.setdefault("presentation", {})["page_plan"] = [
            {"index": p.get("index"), "title": p.get("title"),
             "claim": p.get("claim"), "claim_type": p.get("claim_type"),
             "layout": p.get("layout"), "figure_refs": p.get("figure_refs", []),
             "notes": p.get("notes", ""), "refs": p.get("refs", [])}
            for p in plan["pages"]]
        result["presentation"]["slide_count"] = len(plan["pages"])
    if fig.get("figures"):
        result.setdefault("render_record", {})["media"] = [
            {"figure": f.get("id"), "source": f.get("source"),
             "aspect": f.get("aspect"), "container": f.get("container")}
            for f in fig["figures"]]
    if lay.get("layouts"):
        result.setdefault("render_record", {})["layouts_used"] = lay["layouts"]
    if lay.get("template_file"):
        result.setdefault("render_record", {})["template_file"] = lay["template_file"]

    for name in ("plan", "figure_model", "layout_model", "evidence_map", "page_specs"):
        _publish_ir(result, args, name)
    _append_phase(result, "build")
    _log_change(result, "build", "由 IR 组装 presentation/evidence_map/render_record")
    _save_result(args.output, result)
    _mark_phase(args, "build")
    return result


def phase_validate(args) -> dict:
    result = _load_result(args.output)
    rr = result.setdefault("render_record", {})
    if not isinstance(rr, dict):
        rr = {}
        result["render_record"] = rr
    integrity = rr.setdefault("integrity", {})
    if not isinstance(integrity, dict):
        integrity = {}
        rr["integrity"] = integrity
    checks = integrity.setdefault("checks", [])

    pptx = args.pptx or (result.get("presentation") or {}).get("pptx_path")
    pdf = args.pdf or (result.get("presentation") or {}).get("pdf_path")
    pngs = list(args.png) if args.png else (result.get("presentation") or {}).get("png_paths", [])

    if pptx and os.path.isfile(pptx):
        insp = core.pptx_inspect(pptx)
        integrity["pptx"] = {"ok": insp["ok"], "slide_count": len(insp["slides"]),
                             "slide_layout_map": insp["slide_layout_map"],
                             "masters": insp["masters"], "layouts": insp["layouts"],
                             "theme": insp["theme"], "errors": insp["errors"]}
        if insp["ok"]:
            (result.setdefault("presentation", {}))["slide_count"] = len(insp["slides"])
            rr["integrity"] = integrity
        warnings = core.overflow_heuristic(insp["slides"])
        if warnings:
            integrity["overflow_warnings"] = warnings
            for w in warnings:
                result.setdefault("uncertainty", []).append(
                    {"code": "text_overflow_heuristic", "page": w["page_index"],
                     "detail": "%s（shape %d，估算 ratio %.2f，需人工核视觉）"
                     % (w["detail"], w["shape_index"], w["ratio"])})
    else:
        checks.append({"check": "pptx", "ok": False, "detail": "pptx 缺失或路径无效"})

    pdf_ok = core.magic_check(pdf, "pdf")
    integrity["pdf"] = pdf_ok
    integrity["pngs"] = [core.magic_check(p, "png") for p in pngs]
    checks.append({"check": "pdf_magic", "ok": pdf_ok["ok"], "detail": pdf_ok["detail"]})
    for p in pngs:
        m = core.magic_check(p, "png")
        checks.append({"check": "png_magic", "file": p, "ok": m["ok"], "detail": m["detail"]})

    rr["checks"] = _merge_list(rr.get("checks", []), checks)
    if not pdf_ok["ok"]:
        result.setdefault("uncertainty", []).append(
            {"code": "pdf_export_missing", "detail": "未生成可用 PDF 预览，记录为缺失"})
    _append_phase(result, "validate")
    _log_change(result, "validate", "执行 pptx 结构/魔数/溢出检查")
    _save_result(args.output, result)
    _mark_phase(args, "validate")
    return result


def phase_finalize(args) -> dict:
    result = _load_result(args.output)
    # 导出记录：从 result 汇总 exports，供他人重放。
    rr = result.setdefault("render_record", {})
    pres = result.get("presentation") or {}
    exports = rr.setdefault("exports", [])
    for key, label in (("pptx_path", "pptx"), ("pdf_path", "pdf")):
        val = pres.get(key)
        if val and {"file": val, "kind": label} not in exports:
            exports.append({"file": val, "kind": label, "at": core.now_iso()})
    for p in pres.get("png_paths", []) or []:
        if {"file": p, "kind": "png"} not in exports:
            exports.append({"file": p, "kind": "png", "at": core.now_iso()})

    result["status"] = core.status_from(result, fallback="ok")
    result["runtime"]["finished_at"] = core.now_iso()
    result.setdefault("change_log", []).append(
        {"at": core.now_iso(), "phase": "finalize", "detail": "finalize status=%s" % result["status"]})
    _save_result(args.output, result)
    _mark_phase(args, "finalize")
    return result


# --------------------------------------------------------------------------- #
# 参数与入口
# --------------------------------------------------------------------------- #
def build_parser() -> argparse.ArgumentParser:
    ap = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    ap.add_argument("--phase", choices=["init", "extract", "plan", "model",
                                        "build", "validate", "finalize"],
                    default="init", help="要执行的阶段（默认 init）")
    ap.add_argument("--input", default="/input")
    ap.add_argument("--output", default="/app/output")
    ap.add_argument("--work", default="/app/work")
    ap.add_argument("--pptx", default=None)
    ap.add_argument("--pdf", default=None)
    ap.add_argument("--png", action="append", default=None)
    return ap


PHASES = {
    "init": phase_init, "extract": phase_extract, "plan": phase_plan,
    "model": phase_model, "build": phase_build, "validate": phase_validate,
    "finalize": phase_finalize,
}


def main(argv=None) -> int:
    args = build_parser().parse_args(argv)
    try:
        PHASES[args.phase](args)
        return 0
    except BaseException as exc:  # noqa: BLE001 — 任何异常都尽量落盘部分结果
        try:
            result = _load_result(args.output)
            result.setdefault("errors", []).append(
                {"code": "phase_error", "phase": args.phase, "detail": "%s: %s" % (type(exc).__name__, exc)})
            result.setdefault("change_log", []).append(
                {"at": core.now_iso(), "phase": args.phase,
                 "detail": "phase_error: %s" % exc, "status": "failed"})
            os.makedirs(args.output, exist_ok=True)
            _save_result(args.output, result)
        except BaseException:
            pass
        sys.stderr.write("phase %s failed: %s\n" % (args.phase, exc))
        return 1


if __name__ == "__main__":
    sys.exit(main())
