# -*- coding: utf-8 -*-
"""main.py — Skill 入口与命令行编排（薄层，逻辑在 core_impl.py）。

子命令：
  bootstrap  阶段0：发现输入、读契约、写 result.json 骨架 + plan.json + manifest.json
  layout     阶段1：消费 work/blocks.jsonl，还原阅读顺序，写 full_text.md 与 document_model.json
  import-blocks  把 Harness JSON（页/块列表）归一化成 work/blocks.jsonl
  import-text    把无坐标纯文本归一化成 work/blocks.jsonl（降级路径）
  finalize   阶段2：读 work/fields.json + 结构，合并字段与证据，写最终 result.json
  verify     阶段3：校验 result.json 契约，退出码非 0 表示需修复
  run        便捷：若 work/blocks.jsonl 已存在，顺序执行 layout+finalize+verify（复现用）

一律用相对路径调用：python3 -B scripts/main.py <subcommand> --input /input --output /app/output --work /app/work
"""

from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path

import core_impl as ci


def _arg_parser():
    p = argparse.ArgumentParser(
        prog="main.py",
        description="科研文献 PDF 结构化解析 Skill（确定性与可复核中间表示）",
    )
    p.add_argument("--input", default="/input", help="输入目录（默认 /input）")
    p.add_argument("--output", default="/app/output", help="输出目录（默认 /app/output）")
    p.add_argument("--work", default="/app/work", help="工作目录（默认 /app/work）")
    return p


def _add_io_args(parser):
    parser.add_argument("--input", default="/input", help="输入目录（默认 /input）")
    parser.add_argument("--output", default="/app/output", help="输出目录（默认 /app/output）")
    parser.add_argument("--work", default="/app/work", help="工作目录（默认 /app/work）")
    return parser


def _subparser(parser):
    sub = parser.add_subparsers(dest="command", required=True)

    for name, help_ in (
        ("bootstrap", "阶段0：写骨架 + plan.json + manifest.json"),
        ("layout", "阶段1：blocks.jsonl -> 阅读顺序 + 结构模型"),
        ("finalize", "阶段2：fields.json -> 最终 result.json"),
        ("verify", "阶段3：契约自检"),
        ("run", "layout+finalize+verify 串联（复现）"),
    ):
        _add_io_args(sub.add_parser(name, help=help_))

    ib = _add_io_args(sub.add_parser("import-blocks", help="把 Harness JSON 归一化成 blocks.jsonl"))
    ib.add_argument("--file", required=True, help="Harness 输出 JSON 路径")
    it = _add_io_args(sub.add_parser("import-text", help="把纯文本降级为 blocks.jsonl"))
    it.add_argument("--file", required=True, help="纯文本文件路径")
    return sub


def _ensure_dirs(args):
    Path(args.output).mkdir(parents=True, exist_ok=True)
    Path(args.work).mkdir(parents=True, exist_ok=True)


def cmd_bootstrap(args):
    _ensure_dirs(args)
    files, ferrs = ci.walk_input(args.input)
    case_obj, case_path, cerrs = ci.extract_case(args.input)
    contract, case_id, xerrs = ci.extract_contract(case_obj)
    task_text = ""
    task_path = Path(args.input) / "task.md"
    if task_path.exists():
        task_text = ci.read_text(task_path)
    else:
        xerrs.append("missing_task_md")

    errors = list(dict.fromkeys(ferrs + cerrs + xerrs))
    limitations = []
    for e in errors:
        limitations.append(f"bootstrap:{e}")

    has_pdf = any(f["kind"] == "pdf" and not f["skipped"] for f in files)
    has_material = has_pdf or any(
        f["kind"] == "image" and not f["skipped"] for f in files
    )

    if case_obj is None and case_path is None:
        status = "input_error"
        reason = "case.json 缺失"
    elif case_obj is None:
        status = "input_error"
        reason = "case.json 坏 JSON/坏编码，契约未知"
    elif not contract:
        status = "input_error"
        reason = "output_contract 为空"
    elif not has_material:
        status = "insufficient_evidence"
        reason = "输入目录无可用 PDF/图片材料"
    else:
        status = "partial"
        reason = "骨架已落盘，等待提取与字段填写"

    plan = ci.build_plan(case_id, contract, files, task_text, errors)
    skeleton = ci.make_skeleton(case_id, contract, status, reason, errors, limitations)

    ci.write_json(Path(args.output) / "result.json", skeleton)
    ci.write_json(Path(args.work) / "plan.json", plan)
    manifest = {
        "schema_version": ci.SCHEMA_VERSION,
        "case_id": case_id,
        "contract": contract,
        "status": status,
        "created_at": ci.now_iso(),
        "input": args.input,
        "output": args.output,
        "work": args.work,
    }
    ci.write_json(Path(args.work) / "manifest.json", manifest)
    print(f"bootstrap: status={status} case_id={case_id!r} contract={contract}")
    print(f"  result.json -> {args.output}/result.json")
    print(f"  plan.json -> {args.work}/plan.json")
    return 0


def cmd_import_blocks(args):
    _ensure_dirs(args)
    errors = []
    raw, errs = ci.load_json(args.file)
    errors.extend(errs)
    if raw is None:
        ci.write_json(
            Path(args.work) / "import_errors.json",
            {"errors": errors},
        )
        print("import-blocks: 输入 JSON 不可解析", file=sys.stderr)
        return 1
    blocks = ci.import_blocks_json(raw, errors)
    if not blocks:
        ci.write_json(Path(args.work) / "import_errors.json", {"errors": errors})
        print("import-blocks: 未归一化出任何块", file=sys.stderr)
        return 1
    with open(Path(args.work) / "blocks.jsonl", "w", encoding="utf-8") as f:
        for b in blocks:
            f.write(
                json.dumps(
                    {
                        "page": b["page"],
                        "x0": b["x0"],
                        "top": b["top"],
                        "x1": b["x1"],
                        "bottom": b["bottom"],
                        "text": b["text"],
                        "source": b.get("source", "pdf-text"),
                    },
                    ensure_ascii=False,
                )
                + "\n"
            )
    print(f"import-blocks: {len(blocks)} blocks -> work/blocks.jsonl")
    return 0


def cmd_import_text(args):
    _ensure_dirs(args)
    errors = []
    text = ci.read_text(args.file)
    blocks = ci.import_plain_text(text, errors)
    if not blocks:
        ci.write_json(Path(args.work) / "import_errors.json", {"errors": errors})
        print("import-text: 文本为空", file=sys.stderr)
        return 1
    with open(Path(args.work) / "blocks.jsonl", "w", encoding="utf-8") as f:
        for b in blocks:
            f.write(
                json.dumps(
                    {
                        "page": b["page"],
                        "x0": b["x0"],
                        "top": b["top"],
                        "x1": b["x1"],
                        "bottom": b["bottom"],
                        "text": b["text"],
                        "source": b.get("source", "plain-text"),
                    },
                    ensure_ascii=False,
                )
                + "\n"
            )
    print(f"import-text: {len(blocks)} lines -> work/blocks.jsonl (source=plain-text)")
    return 0


def cmd_layout(args):
    _ensure_dirs(args)
    plan, perrs = ci.load_json(Path(args.work) / "plan.json")
    manifest, merrs = ci.load_json(Path(args.work) / "manifest.json")
    case_id = ""
    if isinstance(manifest, dict):
        case_id = manifest.get("case_id", "")
    if isinstance(plan, dict):
        case_id = case_id or plan.get("case_id", "")
    blocks, berrs, _meta = ci.load_blocks(args.work)
    if not blocks:
        # 无块：更新骨架为 insufficient_evidence，仍写合法产物
        _degrade_skeleton(args, berrs)
        print("layout: 无可用 blocks.jsonl，骨架已降级", file=sys.stderr)
        return 1
    ordered, margin_blocks, layout_info = ci.reading_order(blocks)
    structure = ci.build_structure(ordered, margin_blocks, layout_info, case_id)
    figure_model = ci.build_figure_model(structure, case_id)
    full_text = ci.render_full_text_md(ordered, margin_blocks, structure)

    ci.write_text(Path(args.output) / "full_text.md", full_text)
    ci.write_json(Path(args.output) / "document_model.json", structure)
    ci.write_json(Path(args.output) / "figure_model.json", figure_model)
    ci.write_json(
        Path(args.work) / "layout_meta.json",
        {"layout": layout_info, "errors": berrs + layout_info.get("errors", [])},
    )
    # 关键中间表示：带 locator 的有序块（正文+页眉页脚），供 finalize 逐字取证
    with open(Path(args.work) / "ordered_blocks.jsonl", "w", encoding="utf-8") as f:
        for b in ordered + margin_blocks:
            f.write(
                json.dumps(
                    {
                        "page": b["page"],
                        "x0": b["x0"],
                        "top": b["top"],
                        "x1": b["x1"],
                        "bottom": b["bottom"],
                        "text": b["text"],
                        "source": b.get("source", "pdf-text"),
                        "zone": b.get("zone"),
                        "locator": b["locator"],
                    },
                    ensure_ascii=False,
                )
                + "\n"
            )
    print(
        f"layout: {len(ordered)} body blocks, {len(margin_blocks)} margin, "
        f"{len(structure.get('sections', []))} sections, "
        f"{len(structure.get('tables', []))} tables, "
        f"{len(structure.get('figures', []))} figures"
    )
    print(f"  full_text.md / document_model.json / figure_model.json -> {args.output}")
    return 0


def _degrade_skeleton(args, errors):
    out = Path(args.output) / "result.json"
    result, errs = ci.load_json(out)
    if not isinstance(result, dict):
        return
    result["status"] = "insufficient_evidence"
    result.setdefault("degradations", []).append("no_text_blocks")
    for e in errors:
        if e not in result.setdefault("errors", []):
            result["errors"].append(e)
    result.setdefault("limitations", []).append("no_extractable_text_layer_or_missing_blocks")
    result.setdefault("change_log", []).append(
        {"t": ci.now_iso(), "step": "layout", "event": "degraded_no_blocks", "detail": "no blocks"}
    )
    ci.write_json(out, result)


def cmd_finalize(args):
    _ensure_dirs(args)
    result, rerrs = ci.load_json(Path(args.output) / "result.json")
    plan, perrs = ci.load_json(Path(args.work) / "plan.json")
    fields_obj, ferrs = ci.load_json(Path(args.work) / "fields.json")
    structure, serrs = ci.load_json(Path(args.output) / "document_model.json")
    if not isinstance(result, dict):
        print("finalize: 缺 result.json（先 bootstrap）", file=sys.stderr)
        return 1
    if not isinstance(plan, dict):
        print("finalize: 缺 plan.json（先 bootstrap）", file=sys.stderr)
        return 1
    if not isinstance(fields_obj, dict):
        print("finalize: 缺 work/fields.json（Agent 阶段2 填写）", file=sys.stderr)
        return 1
    fields = fields_obj.get("fields", {})
    blocks_index = ci.index_by_locator(_load_all_blocks(args.work))
    evidence, field_status, notes = ci.build_evidence_map(fields, blocks_index, structure)
    result = ci.finalize_result(result, fields, evidence, field_status, ci._clock)
    result["errors"] = list(
        dict.fromkeys(rerrs + perrs + ferrs + serrs + notes)
    )
    ci.write_json(Path(args.output) / "result.json", result)
    ci.write_json(
        Path(args.output) / "evidence_map.json",
        {"schema_version": ci.SCHEMA_VERSION, "case_id": result.get("case_id"), "evidence": evidence, "notes": notes},
    )
    ci.write_text(Path(args.output) / "report.md", ci.render_report_md(result, structure or {}))
    print(f"finalize: status={result['status']} fields={len(evidence)}")
    print(f"  result.json / evidence_map.json / report.md -> {args.output}")
    return 0


def _load_all_blocks(work_dir):
    """优先读取带 locator 的有序块；否则退回原始 blocks 并现场赋 locator。"""
    ordered_path = Path(work_dir) / "ordered_blocks.jsonl"
    if ordered_path.exists():
        blocks = []
        for line in ordered_path.read_text(encoding="utf-8").splitlines():
            line = line.strip()
            if not line:
                continue
            try:
                blocks.append(json.loads(line))
            except json.JSONDecodeError:
                continue
        if blocks:
            return blocks
    raw, _e, _m = ci.load_blocks(work_dir)
    if raw:
        ordered, margin, _info = ci.reading_order(raw)
        return ordered + margin
    return raw


def cmd_verify(args):
    _ensure_dirs(args)
    result, rerrs = ci.load_json(Path(args.output) / "result.json")
    plan, perrs = ci.load_json(Path(args.work) / "plan.json")
    case_obj, _cp, cerrs = ci.extract_case(args.input)
    issues = []
    issues.extend(rerrs)
    issues.extend(perrs)
    issues.extend(cerrs)
    if not isinstance(result, dict):
        issues.append("missing_result_json")
    else:
        ok, vi = ci.verify_result(result, plan or {}, case_obj)
        issues.extend(vi)
    issues = sorted(set(issues))
    if issues:
        for i in issues:
            print(f"verify: ISSUE {i}")
        return 1
    print("verify: ok")
    return 0


def cmd_run(args):
    for cmd in (cmd_layout, cmd_finalize, cmd_verify):
        rc = cmd(args)
        if rc != 0 and cmd is not cmd_verify:
            print(f"run: {cmd.__name__} failed rc={rc}", file=sys.stderr)
            return rc
        if cmd is cmd_verify:
            return rc
    return 0


def main(argv=None):
    parser = _arg_parser()
    _subparser(parser)
    args = parser.parse_args(argv)
    dispatch = {
        "bootstrap": cmd_bootstrap,
        "layout": cmd_layout,
        "finalize": cmd_finalize,
        "verify": cmd_verify,
        "run": cmd_run,
        "import-blocks": cmd_import_blocks,
        "import-text": cmd_import_text,
    }
    fn = dispatch.get(args.command)
    if fn is None:
        parser.print_help()
        return 2
    try:
        return fn(args)
    except Exception as e:  # 最外层兜底：任何异常都不留崩溃，写最小合法产物
        _ensure_dirs(args)
        try:
            out = Path(args.output) / "result.json"
            result, _ = ci.load_json(out)
            if not isinstance(result, dict):
                result = ci.make_skeleton("", [], "input_error", "crash_guard", [str(e)], [str(e)])
            else:
                result["status"] = "partial" if result.get("status") != "input_error" else "input_error"
                result.setdefault("errors", []).append(f"uncaught:{e}")
                result.setdefault("degradations", []).append("crash_guard")
                result.setdefault("change_log", []).append(
                    {"t": ci.now_iso(), "step": args.command, "event": "uncaught", "detail": str(e)}
                )
            ci.write_json(out, result)
        except Exception:
            pass
        print(f"main: uncaught error in {args.command}: {e}", file=sys.stderr)
        return 1


if __name__ == "__main__":
    sys.exit(main())
