#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""slides-01 命令行入口。子命令为「可选单次工具」，不要求串成流水线：

  scaffold    立即落盘一版合法 partial result 骨架（前 3 分钟必须执行）
  inspect     扫描 /input，打印材料清单与 output_contract 键名
  validate    校验 draft.json 的证据溯源 / result.json 的契约完整
  build-pptx  由 draft.json 生成可编辑 pptx（提供模板则继承其 master/layout/theme）
  pdf-pages   近似统计 PDF 页数（核对「源文件页数 == 导出 PDF 页数」）
  finalize    合并骨架 + draft + 产物信息，幂等回填 result.json，并写 report.md
  checkpoint  写预算台账 work/state.json（时间/请求阶段预算，本版侧重点）
  state       打印 work/state.json

退出码约定：0=成功；1=业务性失败（输入缺失/校验不过，已写 errors）；2=意外异常。
"""

from __future__ import annotations

import argparse
import json
import sys
import time
from pathlib import Path

import core_impl as core

for _stream in (sys.stdout, sys.stderr):
    try:
        _stream.reconfigure(encoding="utf-8", errors="replace")
    except (AttributeError, ValueError):
        pass

DEFAULT_INPUT = Path("/input")
DEFAULT_WORK = Path("/app/work")
DEFAULT_OUTPUT = Path("/app/output")


def _path_of(dest: str) -> Path:
    p = Path(dest)
    return p if p.is_absolute() else (Path.cwd() / p)


def _load_case(input_root: Path) -> tuple:
    case, err = core.read_json(input_root / "case.json")
    if err:
        return {}, [f"case.json unavailable: {err}"]
    if not isinstance(case, dict):
        return {}, ["case.json is not an object"]
    return case, []


def _emit(obj) -> None:
    print(json.dumps(obj, ensure_ascii=False))


def cmd_scaffold(args) -> int:
    input_root = _path_of(args.input) if getattr(args, "input", None) else DEFAULT_INPUT
    output = _path_of(args.output) if getattr(args, "output", None) else DEFAULT_OUTPUT
    case, errs = _load_case(input_root)
    status = getattr(args, "status", None) or "partial"
    result = core.scaffold_result(case, status=status)
    for e in errs:
        result.setdefault("errors", []).append(e)
    core.ensure_dir(output)
    ok = core.write_json(output / "result.json", result)
    _emit({
        "ok": ok,
        "case_id": result.get("case_id"),
        "status": result.get("status"),
        "output": str(output / "result.json"),
    })
    return 0 if ok else 1


def cmd_inspect(args) -> int:
    input_root = _path_of(args.input) if getattr(args, "input", None) else DEFAULT_INPUT
    case, errs = _load_case(input_root)
    case_id, keys, degraded = core.discover_contract(case)
    items = core.inventory_input(input_root)
    templates = [i["path"] for i in items if i["kind"] == "pptx_template"]
    pdfs = [i["path"] for i in items if i["kind"] == "pdf"]
    _emit({
        "case_id": case_id,
        "output_contract_keys": keys,
        "contract_degraded": degraded,
        "materials": items,
        "templates": templates,
        "pdfs": pdfs,
        "errors": errs,
    })
    return 0


def cmd_validate(args) -> int:
    draft_path = _path_of(args.draft)
    result_path = _path_of(args.result) if getattr(args, "result", None) else None
    draft, err = core.read_json(draft_path)
    if err:
        _emit({"ok": False, "errors": [err]})
        return 1
    findings = core.validate_draft(draft)
    if result_path and Path(result_path).is_file():
        res, rerr = core.read_json(Path(result_path))
        if rerr is None and isinstance(res, dict):
            _, keys, _ = core.discover_contract(
                {"output_contract": res.get("output_contract")} if res.get("output_contract") else {}
            )
            findings += core.validate_result(res, keys)
    errors = [f for f in findings if f["level"] == "error"]
    _emit({"ok": not errors, "findings": findings})
    return 0 if not errors else 1


def cmd_build(args) -> int:
    draft_path = _path_of(args.draft)
    out_path = _path_of(args.out)
    template = _path_of(args.template) if getattr(args, "template", None) else None
    draft, err = core.read_json(draft_path)
    if err:
        _emit({"ok": False, "errors": [err]})
        return 1
    findings = core.validate_draft(draft)
    if any(f["level"] == "error" for f in findings):
        _emit({"ok": False, "errors": findings})
        return 1
    ok, err2, info = core.build_pptx(draft, out_path, template_path=template)
    if not ok:
        _emit({"ok": False, "errors": [err2]})
        return 1
    valid = core.validate_pptx(out_path)
    _emit({
        "ok": valid,
        "slides": info.get("slides"),
        "inherited_template": info.get("inherited_template"),
        "template": info.get("template"),
        "pptx_valid": valid,
        "output": str(out_path),
    })
    return 0 if valid else 1


def cmd_pdfpages(args) -> int:
    n = core.pdf_page_count(_path_of(args.pdf))
    _emit({"pages": n, "valid": n >= 0})
    return 0


def cmd_finalize(args) -> int:
    output = _path_of(args.output) if getattr(args, "output", None) else DEFAULT_OUTPUT
    input_root = _path_of(args.input) if getattr(args, "input", None) else DEFAULT_INPUT
    work = _path_of(args.work) if getattr(args, "work", None) else DEFAULT_WORK
    draft_path = _path_of(args.draft) if getattr(args, "draft", None) else None
    pptx_path = _path_of(args.pptx) if getattr(args, "pptx", None) else None
    pdf_path = _path_of(args.pdf) if getattr(args, "pdf", None) else None

    case, case_errs = _load_case(input_root)
    result_path = output / "result.json"
    if result_path.is_file():
        result, err = core.read_json(result_path)
        result = result if isinstance(result, dict) else core.scaffold_result(case)
    else:
        result = core.scaffold_result(case)
    for e in case_errs:
        result.setdefault("errors", []).append(e)

    # 记录信封字段初始值（幂等：不覆盖已填充的非占位值）
    result.setdefault("sources", [])
    result.setdefault("uncertainty", [])
    result.setdefault("pending_human", [])
    result.setdefault("change_log", [])
    result.setdefault("errors", [])
    result.setdefault("degradations", [])
    result.setdefault("evidence_map", [])

    _, contract_keys, degraded = core.discover_contract(case)
    for k in contract_keys:
        result.setdefault(k, core.placeholder_for(k))
    if degraded:
        result.setdefault("degradations", [])
        msg = "output_contract missing or unparseable; fallback keys used"
        if msg not in result["degradations"]:
            result["degradations"].append(msg)

    slides = []
    draft = {}
    if draft_path and Path(draft_path).is_file():
        draft, derr = core.read_json(Path(draft_path))
        if derr is None and isinstance(draft, dict):
            slides = draft.get("slides") or []
            # 契约键按名字回填（只覆盖占位值，已填值不动）
            _fill_contract(result, contract_keys, slides, draft, pptx_path, pdf_path, output)
            result["evidence_map"] = _evidence_map(slides)
            meta = draft.get("meta") or {}
            if isinstance(meta, dict):
                if meta.get("title"):
                    result.setdefault("title", meta["title"])
                if meta.get("slide_limit"):
                    result.setdefault("slide_limit", meta["slide_limit"])

    # 来源清点（仅当 sources 为空时写入）
    if not result["sources"]:
        result["sources"] = [
            i["path"] for i in core.inventory_input(input_root) if not i["skipped"]
        ]

    products = []
    if pptx_path:
        products.append(str(pptx_path))
    if pdf_path:
        products.append(str(pdf_path))
    report_path = output / "report.md"
    core.build_report(result, draft, products + [str(report_path)], report_path)

    result["runtime"] = {
        "seconds": int(time.time()) if False else 0,
        "state": "finalized",
        "note": "wall-clock 由平台原生轨迹记录；此处保留确定性值 0",
    }
    result["change_log"].append({
        "step": "finalize",
        "slides": len(slides),
        "products": [str(p) for p in products],
        "report": str(report_path),
    })

    # 诚实状态：材料缺失/无页/有错误分别降级
    missing_material = not [i for i in core.inventory_input(input_root) if i["kind"] in ("pdf", "text", "json") and not i["skipped"]]
    err_findings = core.validate_draft(draft) if draft else []
    errors = [f for f in err_findings if f["level"] == "error"]
    result["status"] = core.compute_status(slides, errors, missing_material)

    ok = core.write_json(result_path, result)
    _emit({
        "ok": ok,
        "case_id": result.get("case_id"),
        "status": result.get("status"),
        "slides": len(slides),
        "output": str(result_path),
    })
    return 0 if ok else 1


def _fill_contract(result, keys, slides, draft, pptx_path, pdf_path, output) -> None:
    """按语义把产物写进契约键；只覆盖占位值，绝不覆盖已填内容。"""
    content_map = _content_map(slides)
    for k in keys:
        cur = result.get(k)
        if not core._is_placeholder(cur):
            continue
        kl = k.lower()
        if any(h in kl for h in ("editable", "source", "pptx", "presentation")) and pptx_path:
            result[k] = str(pptx_path)
        elif any(h in kl for h in ("export", "artifact", "pdf", "preview", "render")) and pdf_path:
            result[k] = str(pdf_path)
        elif any(h in kl for h in ("content_map", "outline", "slides", "pages")):
            result[k] = content_map
        elif any(h in kl for h in ("evidence", "trace", "mapping")):
            result[k] = _evidence_map(slides)
        elif any(h in kl for h in ("compliance", "checks")):
            result[k] = [{"level": "info", "item": "见 report.md 与 evidence_map 逐页核验"}]
        elif any(h in kl for h in ("exception", "limit", "degradation")):
            result[k] = result.get("degradations", [])
        elif any(h in kl for h in ("sources", "references")):
            result[k] = result.get("sources", [])
        else:
            result[k] = None


def _content_map(slides) -> list:
    return [
        {
            "page_id": s.get("index"),
            "role": s.get("role"),
            "title": s.get("title"),
            "claim": s.get("claim"),
            "bullets": s.get("bullets") or [],
            "figure_refs": s.get("figure_refs") or [],
            "speaker_notes": s.get("speaker_notes") or [],
        }
        for s in slides
    ]


def _evidence_map(slides) -> list:
    out = []
    for s in slides:
        out.append({
            "page_id": s.get("index"),
            "role": s.get("role"),
            "claim": s.get("claim"),
            "numeric_inference": bool(s.get("numeric_inference")),
            "evidence": s.get("evidence") or [],
        })
    return out


def cmd_checkpoint(args) -> int:
    work = _path_of(args.work) if getattr(args, "work", None) else DEFAULT_WORK
    output = _path_of(args.output) if getattr(args, "output", None) else DEFAULT_OUTPUT
    core.ensure_dir(work)
    result_exists = (output / "result.json").is_file()
    state = core.checkpoint_state(
        int(getattr(args, "phase", 0)),
        int(getattr(args, "seconds", 0)),
        int(getattr(args, "requests", 0)),
        result_exists,
        note=getattr(args, "note", ""),
    )
    ok = core.write_json(work / "state.json", state)
    _emit({"ok": ok, "state": state, "output": str(work / "state.json")})
    return 0 if ok else 1


def cmd_state(args) -> int:
    work = _path_of(args.work) if getattr(args, "work", None) else DEFAULT_WORK
    state, err = core.read_json(work / "state.json")
    if err:
        _emit({"ok": False, "errors": [err]})
        return 1
    _emit({"ok": True, "state": state})
    return 0


def build_parser() -> argparse.ArgumentParser:
    p = argparse.ArgumentParser(prog="main.py", description="slides-01 Skill 工具集")
    sub = p.add_subparsers(dest="command")

    sp = sub.add_parser("scaffold", help="落盘 partial result 骨架")
    sp.add_argument("--input", default="/input")
    sp.add_argument("--output", default="/app/output")
    sp.add_argument("--status", default="partial")

    sp = sub.add_parser("inspect", help="扫描输入并打印契约键名")
    sp.add_argument("--input", default="/input")

    sp = sub.add_parser("validate", help="校验 draft / result")
    sp.add_argument("--draft", required=True)
    sp.add_argument("--result", default=None)

    sp = sub.add_parser("build-pptx", help="由 draft 生成可编辑 pptx")
    sp.add_argument("--draft", required=True)
    sp.add_argument("--out", required=True)
    sp.add_argument("--template", default=None)

    sp = sub.add_parser("pdf-pages", help="近似统计 PDF 页数")
    sp.add_argument("--pdf", required=True)

    sp = sub.add_parser("finalize", help="幂等合并写回 result.json + report.md")
    sp.add_argument("--input", default="/input")
    sp.add_argument("--output", default="/app/output")
    sp.add_argument("--work", default="/app/work")
    sp.add_argument("--draft", default=None)
    sp.add_argument("--pptx", default=None)
    sp.add_argument("--pdf", default=None)

    sp = sub.add_parser("checkpoint", help="写预算台账 state.json")
    sp.add_argument("--phase", required=True, type=int)
    sp.add_argument("--seconds", default=0, type=int)
    sp.add_argument("--requests", default=0, type=int)
    sp.add_argument("--note", default="")
    sp.add_argument("--work", default="/app/work")
    sp.add_argument("--output", default="/app/output")

    sp = sub.add_parser("state", help="读取预算台账")
    sp.add_argument("--work", default="/app/work")

    return p


def main(argv=None) -> int:
    parser = build_parser()
    args = parser.parse_args(argv)
    if not getattr(args, "command", None):
        parser.print_help()
        return 0
    handlers = {
        "scaffold": cmd_scaffold,
        "inspect": cmd_inspect,
        "validate": cmd_validate,
        "build-pptx": cmd_build,
        "pdf-pages": cmd_pdfpages,
        "finalize": cmd_finalize,
        "checkpoint": cmd_checkpoint,
        "state": cmd_state,
    }
    try:
        return handlers[args.command](args)
    except Exception as e:  # noqa: BLE001
        print(json.dumps({"ok": False, "errors": [f"unexpected: {e}"]}, ensure_ascii=False))
        return 2


if __name__ == "__main__":
    sys.exit(main())
