#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""main.py — sci-text-bilingual-editor 入口（薄调度层，实现见 core.py）。

子命令：
  init      建材料索引 + partial result.json（前 3 分钟内先落盘）
  inspect   打印材料清单与工具探测（含 /input/case.json 的 output_contract）
  extract   抽取指定 SVG/文本材料的全部文字（带 locator，逐字输出）
  apply     按 /app/work/edit_spec.json 应用文字修正与中英双语改写
  export    把 SVG 导出为 PNG/PDF 并测量参数
  finalize  合并 evidence/uncertainty，写终版 result.json 并置 status
  selfcheck 只复检产物与契约，不重做

默认（无子命令）：打印帮助并退出 0；不会静默覆盖已有产物。
"""
from __future__ import annotations

import argparse
import hashlib
import json
import sys
import traceback
from pathlib import Path

HERE = Path(__file__).resolve().parent
if str(HERE) not in sys.path:
    sys.path.insert(0, str(HERE))

import core as C  # noqa: E402

PKG_ROOT = HERE.parent

for _stream in (sys.stdout, sys.stderr):
    try:
        _stream.reconfigure(encoding="utf-8", errors="replace")
    except (AttributeError, ValueError):
        pass

# 派生题包时可改这三处
TASK_LABEL = "文字修正与中英双语排版（graphics-04）"
EDITABLE_NAME = "figure_bilingual.svg"
PNG_NAME = "figure_bilingual.png"
PDF_NAME = "figure_bilingual.pdf"


# --------------------------------------------------------------------------- #
# 子命令
# --------------------------------------------------------------------------- #
def cmd_init(args) -> int:
    C.step("init")
    input_root, work, output = C.resolve_dirs(args)
    case = C.load_case(input_root)
    case_error = bool(C._STATE["errors"])
    materials = C.discover_materials(input_root)
    keys = C.contract_keys(case)
    C.write_json(work / "index.json", {
        "case_id": case.get("case_id") or "unknown-case",
        "input_root": str(input_root),
        "materials": materials,
        "contract_keys": keys,
        "task_label": TASK_LABEL,
        "generated_at": C.now_iso(),
    })
    C.write_json(work / "edit_spec.skeleton.json", {
        "kind": "text_correction_bilingual",
        "source_ref": "",
        "layout": {"width": 1600, "height": 1000},
        "items": [],
        "terminology": [],
    })
    payload = {
        "case_id": case.get("case_id") or "unknown-case",
        "status": "partial",
        "primary_outputs": [],
    }
    result, missing = C.fill_contract(keys, payload)
    env = C.envelope(result.get("case_id"), keys, missing, case_error)
    env["sources"] = materials
    for k, v in env.items():
        result.setdefault(k, v)
    result.setdefault("uncertainty", [])
    result.setdefault("pending_human", [])
    result.setdefault("change_log", [])
    C.write_json(output / "result.json", result)
    C.persist_change(work, "init", f"材料 {len(materials)} 个，契约键 {len(keys)} 个")
    print(json.dumps({
        "stage": "init", "case_id": result.get("case_id"),
        "materials": len(materials), "contract_keys": keys,
        "contract_missing": missing,
        "next": "先 inspect/extract 读文字，写 work/edit_spec.json，再 apply/export/finalize",
    }, ensure_ascii=False))
    return 0


def cmd_inspect(args) -> int:
    C.step("inspect")
    input_root, work, _output = C.resolve_dirs(args)
    case = C.load_case(input_root)
    materials = C.discover_materials(input_root)
    keys = C.contract_keys(case)
    print(json.dumps({
        "case_id": case.get("case_id") or "unknown-case",
        "task_instruction": case.get("task_instruction") or case.get("description"),
        "output_contract": case.get("output_contract"),
        "contract_keys": keys,
        "materials": materials,
        "tool_rasterizer": C._find_rasterizer()[0],
    }, ensure_ascii=False, indent=2))
    return 0


def cmd_extract(args) -> int:
    C.step("extract")
    input_root, work, _output = C.resolve_dirs(args)
    index, err = C.read_json(work / "index.json")
    if err or not isinstance(index, dict):
        index = {"materials": C.discover_materials(input_root)}
        C.degrade("index.json 缺失，extract 阶段临时重建材料索引")
    materials = index.get("materials", [])
    if args.source:
        materials = [m for m in materials if m.get("source_id") == args.source]
    out = {"extracted": [], "ocr_needed": [], "warnings": []}
    for m in materials:
        rel = m.get("rel_path", "")
        path = input_root / rel
        if not path.is_file():
            continue
        entry = {"source_id": m.get("source_id"), "rel_path": rel,
                 "kind": m.get("kind")}
        if m.get("kind") == "svg":
            res = C.extract_svg_texts(path)
            entry.update(res)
            if not res.get("ok"):
                out["warnings"].append(f"{rel}: {res.get('error')}")
        elif m.get("kind") == "text":
            try:
                entry["text"] = C.read_text(path)
            except OSError as exc:
                entry["text"] = ""
                out["warnings"].append(f"{rel}: 读取失败 {exc}")
        elif m.get("kind") == "pdf":
            entry["text"] = _pdftotext(path)
            if not entry["text"]:
                out["ocr_needed"].append(rel)
        elif m.get("kind") == "image":
            entry["ocr_needed"] = True
            out["ocr_needed"].append(rel)
        out["extracted"].append(entry)
    C.write_json(work / "extraction_report.json", out)
    C.persist_change(work, "extract", f"抽取 {len(out['extracted'])} 个材料，OCR 需求 {len(out['ocr_needed'])} 个")
    # 打印便于模型直接读的逐字文字
    for entry in out["extracted"]:
        print(f"\n===== [{entry.get('source_id')}] {entry.get('rel_path')} =====")
        for it in entry.get("items", []):
            print(f"[{entry.get('source_id')}|{it.get('id')}] {it.get('text')}")
        if entry.get("text"):
            print(entry["text"])
        if entry.get("ocr_needed") or entry.get("kind") in ("image",):
            print(f"[OCR 需要] {entry.get('rel_path')}：栅格图，纯标准库无法读取文字")
    print(json.dumps({"stage": "extract", "count": len(out["extracted"]),
                      "ocr_needed": out["ocr_needed"],
                      "report": str(work / "extraction_report.json")},
                     ensure_ascii=False))
    return 0


def _pdftotext(path: Path) -> str:
    try:
        import shutil
        exe = shutil.which("pdftotext")
        if not exe:
            return ""
        proc = subprocess_run([exe, str(path), "-"])
        return proc.stdout if proc else ""
    except Exception:  # noqa: BLE001
        return ""


def subprocess_run(args):
    import subprocess
    try:
        proc = subprocess.run(args, capture_output=True, timeout=120)
        return proc.stdout.decode("utf-8", errors="replace")
    except Exception:  # noqa: BLE001
        return ""


def cmd_apply(args) -> int:
    C.step("apply")
    input_root, work, output = C.resolve_dirs(args)
    edit_spec, err = C.read_json(work / "edit_spec.json")
    if err or not isinstance(edit_spec, dict):
        print(json.dumps({"ok": False, "error": f"edit_spec.json 不可用: {err}"},
                         ensure_ascii=False))
        return 2
    src_ref = edit_spec.get("source_ref") or args.source
    if not src_ref:
        print(json.dumps({"ok": False, "error": "edit_spec.source_ref 未指定源 SVG"},
                         ensure_ascii=False))
        return 2
    svg_path = _resolve_source(input_root, src_ref)
    if svg_path is None:
        print(json.dumps({"ok": False, "error": f"找不到源 SVG: {src_ref}"},
                         ensure_ascii=False))
        return 2
    out_path = output / EDITABLE_NAME
    res = C.apply_edits(svg_path, edit_spec, out_path)
    C.write_json(work / "apply_report.json", res)
    C.persist_change(work, "apply", f"应用 {res.get('applied', 0)} 条修正，跳过 {res.get('skipped', 0)} 条")
    if res.get("ok"):
        inv = C.svg_inventory(out_path)
        res["text_count"] = inv.get("text_count")
        res["layers"] = inv.get("layers")
    print(json.dumps(res, ensure_ascii=False))
    return 0 if res.get("ok") else 1


def _resolve_source(input_root: Path, src_ref: str) -> Path | None:
    """src_ref 可以是 S2 这样的 source_id，或 figure.svg 这样的相对路径。"""
    if src_ref.startswith("S") and src_ref[1:].isdigit():
        for m in C.discover_materials(input_root):
            if m.get("source_id") == src_ref:
                return input_root / m.get("rel_path", "")
        return None
    candidate = input_root / src_ref
    if candidate.is_file():
        return candidate
    # 也接受不带 /input 前缀的绝对路径
    p = Path(src_ref)
    if p.is_file():
        return p
    return None


def cmd_export(args) -> int:
    C.step("export")
    input_root, work, output = C.resolve_dirs(args)
    svg_path = output / EDITABLE_NAME
    if not svg_path.is_file():
        print(json.dumps({"ok": False, "error": f"SVG 不存在: {svg_path}"},
                         ensure_ascii=False))
        return 2
    texts = []
    inv = C.svg_inventory(svg_path)
    texts = inv.get("texts", [])
    png_res = C.export_png(svg_path, output / PNG_NAME, work)
    pdf_res = C.export_pdf(svg_path, output / PDF_NAME, texts)
    C.write_json(work / "export_report.json", {"png": png_res, "pdf": pdf_res})
    C.persist_change(work, "export", f"PNG engine={png_res.get('engine')}, PDF engine={pdf_res.get('engine')}")
    print(json.dumps({"ok": True, "png": png_res, "pdf": pdf_res}, ensure_ascii=False))
    return 0


def cmd_finalize(args) -> int:
    C.step("finalize")
    input_root, work, output = C.resolve_dirs(args)
    case = C.load_case(input_root)
    case_error = bool(C._STATE["errors"])
    keys = C.contract_keys(case)
    materials = C.discover_materials(input_root)
    edit_spec, _spec_err = C.read_json(work / "edit_spec.json")
    if not isinstance(edit_spec, dict):
        edit_spec = {}
    apply_report, _ap_err = C.read_json(work / "apply_report.json")
    if not isinstance(apply_report, dict):
        apply_report = {}
    export_report, _ex_err = C.read_json(work / "export_report.json")
    if not isinstance(export_report, dict):
        export_report = {}

    svg_path = output / EDITABLE_NAME
    png_path = output / PNG_NAME
    pdf_path = output / PDF_NAME
    svg_sha = ""
    if svg_path.is_file():
        svg_sha = hashlib.sha256(svg_path.read_bytes()).hexdigest()
    inv = C.svg_inventory(svg_path) if svg_path.is_file() else {"text_count": 0, "layers": []}

    content_map = _content_map_from_spec(edit_spec)
    checks = []
    for it in content_map:
        checks.append({
            "id": f"edit-{it.get('id')}", "required": "locator+quote 齐备且修正可定位",
            "measured": it.get("confidence", "inferred"),
            "verdict": "pass" if it.get("locator") and it.get("quote") else "fail",
        })
    for it in C.compute_checks(output, {
        "editable_source": {"path": EDITABLE_NAME},
        "export_artifact": {"png": {"path": PNG_NAME}, "pdf": {"path": PDF_NAME}},
        "content_map": content_map,
    }, inv.get("texts", [])):
        checks.append(it)

    payload = {
        "case_id": case.get("case_id") or "unknown-case",
        "primary_outputs": [
            {"path": EDITABLE_NAME, "kind": "svg", "editable": True},
            {"path": PNG_NAME, "kind": "png"},
            {"path": PDF_NAME, "kind": "pdf"},
        ],
        "editable_source": {
            "path": EDITABLE_NAME, "format": "svg", "editable": True,
            "layers": inv.get("layers", []), "text_count": inv.get("text_count", 0),
            "sha256": svg_sha,
        },
        "export_artifact": {
            "png": {"path": PNG_NAME,
                    "width": (export_report.get("png") or {}).get("width", 0),
                    "height": (export_report.get("png") or {}).get("height", 0),
                    "engine": (export_report.get("png") or {}).get("engine", "unknown"),
                    "fallback": (export_report.get("png") or {}).get("fallback", False)},
            "pdf": {"path": PDF_NAME,
                    "pages": (export_report.get("pdf") or {}).get("pages", 0),
                    "engine": (export_report.get("pdf") or {}).get("engine", "unknown")},
        },
        "content_map": content_map,
        "compliance_checks": checks,
        "exceptions": _exceptions(export_report),
    }

    # status 判定
    fail_count = sum(1 for c in checks if c.get("verdict") == "fail")
    applied = int(apply_report.get("applied", 0) or 0)
    if case_error and not case.get("case_id"):
        status = "input_error"
    elif fail_count == 0 and applied > 0:
        status = "ok"
    elif applied > 0 or not _STATE["errors"]:
        status = "partial"
    else:
        status = "insufficient_evidence"
    payload["status"] = status

    C.persist_change(work, "finalize", f"status={status}, applied={applied}, fail={fail_count}")
    result, missing = C.fill_contract(keys, payload)
    env = C.envelope(result.get("case_id"), keys, missing, case_error)
    env["sources"] = materials
    env["uncertainty"] = C.build_uncertainty(edit_spec, materials)
    env["pending_human"] = _pending_human(edit_spec)
    log, _log_err = C.read_json(work / "change_log.json")
    if isinstance(log, list) and log:
        env["change_log"] = log
    for k, v in env.items():
        if k not in result:
            result[k] = v
        elif isinstance(result[k], list) and isinstance(v, list):
            result[k].extend(v)
    for k in ("sources", "uncertainty", "pending_human", "change_log",
              "errors", "degradations"):
        result.setdefault(k, [])
    if not isinstance(result.get("status"), str) or result.get("status") not in C.ALLOWED_STATUS:
        result["status"] = "partial"
    C.write_json(output / "result.json", result)
    print(json.dumps({
        "stage": "finalize", "status": result.get("status"),
        "applied": applied, "checks_fail": fail_count,
        "contract_missing": missing,
        "uncertainty": len(result.get("uncertainty", [])),
        "pending_human": len(result.get("pending_human", [])),
        "output": str(output),
    }, ensure_ascii=False))
    return 0


def _content_map_from_spec(edit_spec: dict) -> list:
    out = []
    items = edit_spec.get("items", []) if isinstance(edit_spec, dict) else []
    for it in items:
        if not isinstance(it, dict):
            continue
        out.append({
            "id": it.get("id") or it.get("svg_id") or "t?",
            "kind": "text_edit",
            "original": it.get("original") or it.get("text"),
            "corrected_zh": it.get("corrected_zh") or it.get("zh"),
            "corrected_en": it.get("corrected_en") or it.get("en"),
            "error_kind": it.get("error_kind"),
            "confidence": it.get("confidence") or "inferred",
            "locator": it.get("locator"),
            "quote": it.get("quote") or it.get("original") or it.get("text"),
            "evidence_id": it.get("evidence_id") or f"ev_{it.get('id') or '?'}",
            "layout_mode": it.get("layout_mode", "stack"),
        })
    return out


def _exceptions(export_report: dict) -> list:
    out = []
    png = export_report.get("png") or {}
    pdf = export_report.get("pdf") or {}
    if png.get("fallback"):
        out.append({"item": PNG_NAME, "reason": "无 SVG 光栅化器，白底兜底",
                    "impact": "PNG 无文字内容层，仅保证格式合法"})
    if pdf.get("engine") == "stdlib-text-layer":
        out.append({"item": PDF_NAME, "reason": "纯标准库文本层兜底",
                    "impact": "非矢量渲染，中文字形未嵌入（仅 ASCII 文本层）"})
    for d in C._STATE["degradations"]:
        out.append({"item": "runtime", "reason": d, "impact": "见 degradation 说明"})
    if not out:
        out.append({"item": "none", "reason": "无降级", "impact": "全部产物完整"})
    return out


def _pending_human(edit_spec: dict) -> list:
    out = []
    items = edit_spec.get("items", []) if isinstance(edit_spec, dict) else []
    for it in items:
        if not isinstance(it, dict):
            continue
        if (it.get("confidence") in ("not_verifiable", "uncertain")):
            out.append({
                "id": it.get("id") or it.get("svg_id"),
                "original": it.get("original") or it.get("text"),
                "reason": it.get("reason") or "证据不足，需人工确认是否修正",
            })
    return out


def cmd_selfcheck(args) -> int:
    C.step("selfcheck")
    input_root, work, output = C.resolve_dirs(args)
    case = C.load_case(input_root)
    keys = C.contract_keys(case)
    result, err = C.read_json(output / "result.json")
    items = []

    def add(level, cid, detail):
        items.append({"level": level, "id": cid, "detail": detail})

    if err:
        add("FAIL", "result.json", err)
    elif not isinstance(result, dict):
        add("FAIL", "result.json", "不是 JSON 对象")
    else:
        missing = [k for k in keys if k not in result]
        add("PASS" if not missing else "FAIL", "contract.keys",
            "契约键齐全" if not missing else f"缺键: {missing}")
        if result.get("case_id") != case.get("case_id"):
            add("WARN", "case_id", "result.case_id 与输入不一致")
        add("PASS" if result.get("status") in C.ALLOWED_STATUS else "FAIL",
            "status", f"status={result.get('status')!r}")
        ed = result.get("editable_source") or {}
        svg_path = output / str(ed.get("path", "")) if isinstance(ed, dict) else None
        if svg_path and svg_path.is_file() and svg_path.stat().st_size > 0:
            add("PASS", "editable_source", f"{ed.get('path')} 存在且非空")
        else:
            add("FAIL", "editable_source", "可编辑源文件缺失或为空")
        ex = result.get("export_artifact") or {}
        if isinstance(ex, dict):
            png = output / str((ex.get("png") or {}).get("path", ""))
            pdf = output / str((ex.get("pdf") or {}).get("path", ""))
            add("PASS" if C._png_size(png)[0] > 0 else "FAIL", "export.png",
                f"PNG 尺寸 {C._png_size(png)}")
            add("PASS" if C._pdf_page_count(pdf) >= 1 else "FAIL", "export.pdf",
                f"PDF 页数 {C._pdf_page_count(pdf)}")
        cm = result.get("content_map") or []
        no_ev = [c.get("id") for c in cm if isinstance(c, dict)
                 and (not c.get("locator") or not c.get("quote"))]
        add("PASS" if not no_ev else "FAIL", "content_map.evidence",
            "证据齐全" if not no_ev else f"缺证据项: {no_ev[:3]}")
    report = {"checked_at": C.now_iso(), "items": items,
              "pass": sum(1 for i in items if i["level"] == "PASS"),
              "warn": sum(1 for i in items if i["level"] == "WARN"),
              "fail": sum(1 for i in items if i["level"] == "FAIL")}
    C.write_json(work / "selfcheck.json", report)
    for it in items:
        print(f"[{it['level']}] {it['id']}: {it['detail']}")
    print(json.dumps({"stage": "selfcheck", "pass": report["pass"],
                      "warn": report["warn"], "fail": report["fail"]},
                     ensure_ascii=False))
    return 0


# --------------------------------------------------------------------------- #
# 入口
# --------------------------------------------------------------------------- #
def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        prog="main.py",
        description=f"{TASK_LABEL}：先抽取图稿文字，再修正并做中英双语重排。")
    sub = parser.add_subparsers(dest="cmd")

    def common(p):
        p.add_argument("--input", default=None, help="输入目录（默认 /input）")
        p.add_argument("--work", default=None, help="工作目录（默认 /app/work）")
        p.add_argument("--output", default=None, help="产物目录（默认 /app/output）")

    p_init = sub.add_parser("init", help="建索引并写 partial result.json")
    common(p_init)
    p_ins = sub.add_parser("inspect", help="打印材料与契约概览")
    common(p_ins)
    p_ext = sub.add_parser("extract", help="抽取 SVG/文本材料中的文字")
    common(p_ext)
    p_ext.add_argument("--source", default=None, help="只看某个 source_id，如 S2")
    p_app = sub.add_parser("apply", help="按 edit_spec.json 应用修正")
    common(p_app)
    p_app.add_argument("--source", default=None, help="源 SVG 的 source_id 或相对路径")
    p_exp = sub.add_parser("export", help="SVG → PNG/PDF")
    common(p_exp)
    p_fin = sub.add_parser("finalize", help="写终版 result.json")
    common(p_fin)
    p_sel = sub.add_parser("selfcheck", help="只复检产物，不重做")
    common(p_sel)
    return parser


def emergency(args, tb: str) -> None:
    input_root, work, output = Path("/input"), Path("/app/work"), Path("/app/output")
    try:
        input_root, work, output = C.resolve_dirs(args)
    except Exception:  # noqa: BLE001
        pass
    case = {}
    try:
        case = C.load_case(input_root)
    except Exception:  # noqa: BLE001
        pass
    case = case if isinstance(case, dict) else {}
    keys = C.contract_keys(case) if case else list(C.PROFILE_ROOTS)
    result = {k: C.default_value(k) for k in keys}
    result["case_id"] = case.get("case_id") or "unknown-case"
    result["status"] = "input_error"
    result["errors"] = list(C._STATE["errors"]) + [
        f"未捕获异常: {tb.strip().splitlines()[-1] if tb.strip() else 'unknown'}"]
    result["degradations"] = list(C._STATE["degradations"])
    result["uncertainty"] = [{"item": "脚本异常", "reason": "执行中断",
                              "impact": "产物不完整", "mitigation": "查看 errors 字段"}]
    result["pending_human"] = ["脚本异常，需人工检查"]
    result["sources"] = C.discover_materials(input_root)
    result["change_log"] = list(C._STATE["changes"])
    result["runtime"] = {"profile": "artifact-text-bilingual", "emergency": True}
    try:
        C.write_json(output / "result.json", result)
    except Exception:  # noqa: BLE001
        pass
    print(json.dumps({"stage": "emergency", "status": "input_error",
                      "error": tb.strip().splitlines()[-1] if tb.strip() else "unknown"},
                     ensure_ascii=False))


def main(argv=None) -> int:
    argv = list(sys.argv[1:] if argv is None else argv)
    parser = build_parser()
    try:
        args = parser.parse_args(argv)
    except SystemExit:
        return 0
    if not getattr(args, "cmd", None):
        parser.print_help()
        return 0
    handlers = {
        "init": cmd_init, "inspect": cmd_inspect, "extract": cmd_extract,
        "apply": cmd_apply, "export": cmd_export, "finalize": cmd_finalize,
        "selfcheck": cmd_selfcheck,
    }
    try:
        return handlers[args.cmd](args)
    except BaseException:
        emergency(args, traceback.format_exc())
        return 0


if __name__ == "__main__":
    sys.exit(main())
