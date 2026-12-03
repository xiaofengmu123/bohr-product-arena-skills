# -*- coding: utf-8 -*-
"""
main.py: 薄编排层（thin orchestrator）。

职责：
- 解析 --input / --output / --work / --stage 参数（缺省指向 /input、/app/output、/app/work）；
- 阶段 0 立即落盘 result.json 骨架；
- 按 stage 调用 core_impl 中的确定性逻辑；
- 每个阶段结束后立即校验本阶段输出，再进入下一阶段（校验顺序内插）；
- 任何异常都降级到最小合法产物，绝不留下空产物。

阶段（stage）：
  bootstrap   发现输入、解析 case、写 result.json 骨架 + work/manifest.json
  layout      读 work/blocks.jsonl → 构造 canonical IR（document.json）+ full_text.md + structure.json
  assemble    读 work/fields.json + document.json → 装配 result.json 并逐字回查 evidence
  verify      最终校验契约与证据，写 report.md；退出码 0 表示通过
  all         默认：bootstrap → layout → assemble → verify（缺中间文件时诚实跳过）
"""

import argparse
import os
import sys

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))

import core_impl as ci  # noqa: E402


def _paths(args):
    i = args.input or "/input"
    o = args.output or "/app/output"
    w = args.work or "/app/work"
    return i, o, w


def _load_state(work_dir):
    manifest = ci.read_json(os.path.join(work_dir, "manifest.json"), {})
    return manifest


def _save_state(work_dir, manifest):
    ci.atomic_write_json(os.path.join(work_dir, "manifest.json"), manifest)


def stage_bootstrap(input_dir, output_dir, work_dir):
    disc = ci.discover_inputs(input_dir)
    case_path = os.path.join(input_dir, disc["case_json"]) if disc["case_json"] else None
    parsed = ci.parse_case(case_path)
    case_id = parsed["case_id"]
    contract = parsed["contract"]
    error = parsed["error"]
    has_material = bool(disc["pdfs"] or disc["images"] or disc["texts"])
    result = ci.make_skeleton(case_id, contract, error)
    if error == "case_json_bad":
        result["status"] = "input_error"
    elif not has_material:
        result["status"] = "insufficient_evidence"
        result["errors"].append("no_material_found")
    elif error == "case_json_missing":
        # 有材料但无 case.json：仍按默认契约处理，status=partial
        result["status"] = "partial"
        result["degradations"].append("case_json_missing")
    # 写骨架（阶段 0 硬性要求：先落一版合法 partial）
    ci.atomic_write_json(os.path.join(output_dir, "result.json"), result)
    manifest = {
        "schema_version": ci.SCHEMA_VERSION,
        "input_dir": input_dir,
        "output_dir": output_dir,
        "work_dir": work_dir,
        "case_id": case_id,
        "contract": contract,
        "discovery": disc,
        "has_material": has_material,
        "case_error": error,
        "stages": {"bootstrap": "done"},
        "errors": list(result["errors"]),
    }
    _save_state(work_dir, manifest)
    return result, manifest


def stage_layout(input_dir, output_dir, work_dir, manifest):
    blocks, src_name, errs = ci.load_blocks(work_dir)
    degradations = list(manifest.get("errors", []))
    if not blocks:
        manifest["stages"]["layout"] = "skipped_no_blocks"
        manifest.setdefault("degradations", []).append("no_blocks_file: pdf-text-tool 输出缺失")
        _save_state(work_dir, manifest)
        return None, manifest
    ordered, header_footer, page_meta = ci.build_layout(blocks)
    items, structure = ci.build_structure(ordered, header_footer, page_meta)
    document = ci.build_document(work_dir, ordered, items, structure, page_meta,
                                 degradations + errs)
    ci.atomic_write_json(os.path.join(work_dir, "document.json"), document)
    ci.atomic_write_json(os.path.join(output_dir, "structure.json"), structure)
    ci.atomic_write_text(os.path.join(output_dir, "full_text.md"),
                         ci.render_full_text(ordered, header_footer))
    manifest["stages"]["layout"] = "done"
    manifest["block_source"] = src_name
    manifest["layout_stats"] = structure["statistics"]
    _save_state(work_dir, manifest)
    return document, manifest


def stage_assemble(input_dir, output_dir, work_dir, manifest):
    result = ci.read_json(os.path.join(output_dir, "result.json"), {})
    document = ci.read_json(os.path.join(work_dir, "document.json"), {})
    fields = ci.read_json(os.path.join(work_dir, "fields.json"), {})
    contract = manifest.get("contract") or {}
    if not isinstance(result, dict) or "case_id" not in result:
        result = ci.make_skeleton(manifest.get("case_id"), contract)
    ci.assemble_fields(result, fields, document)
    has_material = bool(manifest.get("has_material"))
    input_error = manifest.get("case_error") == "case_json_bad"
    result["status"] = ci.determine_status(result, contract, has_material, input_error,
                                            manifest.get("degradations", []))
    if "runtime" not in result:
        result["runtime"] = {
            "schema_version": ci.SCHEMA_VERSION, "python": sys.version.split()[0],
            "budget_seconds": 900, "budget_requests": 64, "response_tokens": 16384,
        }
    ci.touch_change_log(result, "assemble", "fields_assembled",
                        "装配 %d 个契约字段" % len([k for k in contract
                                              if k not in ci.RESERVED_KEYS]))
    # 保留已有 limitations/degradations
    if manifest.get("degradations"):
        result["degradations"] = manifest["degradations"]
    ci.atomic_write_json(os.path.join(output_dir, "result.json"), result)
    manifest["stages"]["assemble"] = "done"
    _save_state(work_dir, manifest)
    return result, manifest


def stage_verify(input_dir, output_dir, work_dir, manifest):
    result = ci.read_json(os.path.join(output_dir, "result.json"), {})
    contract = manifest.get("contract") or {}
    hard_fail = []   # 结构不合法 → 退出码 1
    problems = []    # 值级软问题 → 报告但退出码 0
    if not isinstance(result, dict):
        hard_fail.append("result_json_not_object")
    else:
        for meta in ("case_id", "status", "sources", "uncertainty", "change_log"):
            if meta not in result:
                hard_fail.append("missing_meta:" + meta)
        for k in contract:
            if k not in ci.RESERVED_KEYS and k not in result:
                hard_fail.append("missing_contract_field:" + k)
        if not result.get("case_id"):
            problems.append("case_id_is_null")
        for s in result.get("sources", []):
            if not s.get("locator") or not s.get("quote"):
                problems.append("source_without_locator_or_quote")
                break
    low_conf = result.get("uncertainty", {}).get("low_confidence", [])
    report = {
        "case_id": result.get("case_id"),
        "status": result.get("status"),
        "contract_fields": [k for k in contract if k not in ci.RESERVED_KEYS],
        "hard_fail": hard_fail,
        "problems": problems,
        "low_confidence_count": len(low_conf),
        "not_reported": result.get("uncertainty", {}).get("not_reported", []),
        "conflicts": result.get("uncertainty", {}).get("conflicts", []),
        "verified": not hard_fail,
    }
    ci.atomic_write_json(os.path.join(output_dir, "report.json"), report)
    ci.atomic_write_text(os.path.join(output_dir, "report.md"), _render_report(report, result))
    manifest["stages"]["verify"] = "done"
    _save_state(work_dir, manifest)
    return report, manifest


def _render_report(report, result):
    lines = ["# 解析报告", "",
             "- case_id: `%s`" % (report.get("case_id") or ""),
             "- status: `%s`" % (report.get("status") or ""),
             "- 契约字段: %s" % ", ".join(report.get("contract_fields") or []),
             "- 自检通过: %s" % ("是" if report.get("verified") else "否"),
             ""]
    if report.get("hard_fail"):
        lines += ["## 结构问题（需修复）", ""]
        lines += ["- " + p for p in report["hard_fail"]]
        lines.append("")
    if report.get("problems"):
        lines += ["## 值级问题（软提醒）", ""]
        lines += ["- " + p for p in report["problems"]]
        lines.append("")
    if report.get("not_reported"):
        lines += ["## 未报告字段", "", "、".join(report["not_reported"]), ""]
    if report.get("conflicts"):
        lines += ["## 冲突项", ""]
        for c in report["conflicts"]:
            lines.append("- `%s` @ %s: %s" % (c.get("field"), c.get("locator"), c.get("quote")))
        lines.append("")
    if report.get("low_confidence_count"):
        lines += ["## 低置信/未逐字命中", "",
                  "- 数量: %d（见 result.json 的 uncertainty.low_confidence）" % report["low_confidence_count"], ""]
    lines += ["## 变更记录", ""]
    for e in result.get("change_log", []):
        lines.append("- %s [%s] %s" % (e.get("at"), e.get("stage"), e.get("action")))
    return "\n".join(lines) + "\n"


def run_pipeline(args):
    input_dir, output_dir, work_dir = _paths(args)
    os.makedirs(output_dir, exist_ok=True)
    os.makedirs(work_dir, exist_ok=True)
    stage = args.stage or "all"
    manifest = _load_state(work_dir)

    if stage in ("bootstrap", "all"):
        _, manifest = stage_bootstrap(input_dir, output_dir, work_dir)

    if stage in ("layout", "all"):
        if manifest.get("stages", {}).get("bootstrap") == "done" or stage == "layout":
            stage_layout(input_dir, output_dir, work_dir, manifest)
        elif stage == "all":
            # bootstrap 未完成时（理论上不会发生）仍然尝试
            stage_bootstrap(input_dir, output_dir, work_dir)

    if stage in ("assemble", "all"):
        stage_assemble(input_dir, output_dir, work_dir, manifest)

    if stage in ("verify", "all"):
        report, manifest = stage_verify(input_dir, output_dir, work_dir, manifest)
        if report.get("verified"):
            return 0
        return 1
    return 0


def main(argv=None):
    ap = argparse.ArgumentParser(
        prog="main.py",
        description="科研文献 PDF 解析 Skill 的确定性流水线（IR 为中心，校验内插）")
    ap.add_argument("--input", default="/input", help="输入目录（默认 /input）")
    ap.add_argument("--output", default="/app/output", help="输出目录（默认 /app/output）")
    ap.add_argument("--work", default="/app/work", help="工作目录（默认 /app/work）")
    ap.add_argument("--stage", default="all",
                    choices=["bootstrap", "layout", "assemble", "verify", "all"],
                    help="只运行指定阶段（默认 all）")
    args = ap.parse_args(argv)
    try:
        return run_pipeline(args)
    except Exception as exc:  # 最后防线：不留下空产物
        _, output_dir, _ = _paths(args)
        os.makedirs(output_dir, exist_ok=True)
        out_path = os.path.join(output_dir, "result.json")
        existing = ci.read_json(out_path)
        if not isinstance(existing, dict) or "case_id" not in existing:
            ci.atomic_write_json(out_path, {
                "case_id": None, "status": "input_error",
                "errors": ["unhandled_exception:" + repr(exc)],
                "limitations": ["pipeline_crashed"], "change_log": [],
            })
        else:
            ci.touch_change_log(existing, "fatal", "exception",
                                "unhandled_exception:" + repr(exc))
            ci.atomic_write_json(out_path, existing)
        return 2


if __name__ == "__main__":
    sys.exit(main())
