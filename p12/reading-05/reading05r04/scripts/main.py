#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""main.py — sci-formula-reasoning 主入口（纯 Python 标准库）。

子命令：
  bootstrap   阶段 0：扫描输入、写 manifest.json 与 result.json 骨架（前 3 分钟必跑）。
  extract     阶段 1-2：解析 MathML 公式、还原 PDF 阅读顺序、生成结构/全文/公式表。
  recompute   阶段 2：对已填 verification 条目做数值代入复算（算得回）。
  verify      阶段 3：校验 result.json 是否满足输出契约，退出码 0=通过。

调用示例（相对路径，从 /skills/weekly-skill 运行）：
  python3 -B scripts/main.py bootstrap --input /input --output /app/output --work /app/work
  python3 -B scripts/main.py extract   --input /input --output /app/output --work /app/work
  python3 -B scripts/main.py recompute --output /app/output/result.json
  python3 -B scripts/main.py verify    --input /input/case.json --output /app/output/result.json
"""

from __future__ import annotations

import argparse
import json
import os
import re
import sys

# 保证可从任意工作目录 import 同目录模块。
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))

import core_impl as core  # noqa: E402


# ---------------------------------------------------------------------------
# 子命令：bootstrap
# ---------------------------------------------------------------------------

def cmd_bootstrap(args) -> int:
    manifest = core.discover_inputs(args.input)
    work = args.work
    output = args.output
    os.makedirs(work, exist_ok=True)
    os.makedirs(output, exist_ok=True)

    # 读取 case.json（容错）。
    case_obj = None
    case_error = None
    if manifest["case_json"]:
        case_obj, case_error = core.read_json_tolerant(manifest["case_json"])

    # 读取 task.md（容错）。
    task_text = None
    if manifest["task_md"]:
        task_text, _ = core.read_text_tolerant(manifest["task_md"])

    # case_id 判定顺序：case.json.id / case_id / challenge_id -> task.md 中的 challenge_id -> "unknown"。
    case_id = None
    if isinstance(case_obj, dict):
        case_id = case_obj.get("id") or case_obj.get("case_id") or case_obj.get("challenge_id")
    if not case_id and task_text:
        m = re.search(r"challenge_id[：:]\s*`?([A-Za-z0-9_-]+)", task_text)
        if m:
            case_id = m.group(1)
    if not case_id and manifest["case_json"]:
        case_id = os.path.splitext(os.path.basename(manifest["case_json"]))[0]
    if not case_id:
        case_id = "unknown"

    contract_fields = core.default_contract_fields(case_obj)

    # 状态判定（诚实降级，不编造）。
    # 顺序：先看输入目录是否存在，再看 case.json 是否坏，再看是否有科研材料。
    input_dir_missing = any("input_dir_missing" in e for e in manifest["errors"])
    no_material = not manifest["pdfs"] and not manifest["xmls"]
    if input_dir_missing:
        status = "input_error"
        degradations = [{"code": "input_dir_missing", "detail": "input directory not found or unreadable"}]
    elif case_error:
        status = "input_error"
        degradations = [{"code": "bad_case_json", "detail": case_error}]
    elif no_material:
        status = "insufficient_evidence"
        degradations = [{"code": "no_material", "detail": "no PDF or XML material found"}]
        if manifest["case_json"] is None:
            degradations.append({"code": "missing_case_json", "detail": "case.json not found"})
    elif manifest["case_json"] is None:
        status = "partial"
        degradations = [{"code": "missing_case_json", "detail": "case.json not found; default contract applied"}]
    else:
        status = "partial"
        degradations = []

    result = core.build_skeleton(case_id, contract_fields, status=status)
    for item in manifest["skipped"]:
        result["degradations"].append({"code": "skipped_file", "detail": item["reason"], "path": item["path"]})
    for msg in manifest["errors"]:
        result["errors"].append(msg)
    result["degradations"].extend(degradations)
    core.append_change_log(result, "bootstrap", "skeleton written; case_id=%s" % case_id)

    # manifest 落盘。
    manifest_out = {
        "case_id": case_id,
        "case_json": manifest["case_json"],
        "task_md": manifest["task_md"],
        "pdfs": manifest["pdfs"],
        "xmls": manifest["xmls"],
        "images": manifest["images"],
        "texts": manifest["texts"],
        "skipped": manifest["skipped"],
        "input_errors": manifest["errors"],
        "case_error": case_error,
        "generated_at": core.now_iso(),
    }
    try:
        core.write_json_atomic(os.path.join(work, "manifest.json"), manifest_out)
        core.write_json_atomic(os.path.join(output, "result.json"), result)
    except OSError as exc:
        # 写盘失败：尽力最小降级。
        print("[bootstrap] write failure: %s" % exc, file=sys.stderr)
        minimal = {"case_id": case_id, "status": "input_error",
                   "limitations": ["write_failure"], "errors": [str(exc)]}
        try:
            core.write_json_atomic(os.path.join(output, "result.json"), minimal)
        except OSError:
            pass
        return 1

    print(json.dumps({
        "case_id": case_id,
        "status": status,
        "contract_fields": list(contract_fields.keys()),
        "pdfs": len(manifest["pdfs"]),
        "xmls": len(manifest["xmls"]),
        "skipped": len(manifest["skipped"]),
    }, ensure_ascii=False))
    return 0


# ---------------------------------------------------------------------------
# 子命令：extract
# ---------------------------------------------------------------------------

def _load_manifest_or_discover(args):
    manifest_path = os.path.join(args.work, "manifest.json")
    manifest, err = core.read_json_tolerant(manifest_path)
    if err:
        manifest = core.discover_inputs(args.input)
        manifest["case_error"] = None
        manifest["case_json"] = manifest.get("case_json")
        manifest["case_id"] = None
    return manifest


def _detect_xmls(manifest):
    """区分 source-formulas.xml（公式节点子集）与 publisher-source.xml（元数据）。"""
    formula_xml = None
    publisher_xml = None
    for path in manifest.get("xmls", []):
        base = os.path.basename(path).lower()
        if "source-formulas" in base or "formula" in base:
            formula_xml = path
        elif "publisher-source" in base or "publisher" in base:
            publisher_xml = path
    if formula_xml is None:
        for path in manifest.get("xmls", []):
            base = os.path.basename(path).lower()
            if "source" in base:
                formula_xml = path
                break
    if formula_xml is None and publisher_xml is not None:
        formula_xml = publisher_xml
    if formula_xml is None and manifest.get("xmls"):
        formula_xml = manifest["xmls"][0]
    return formula_xml, publisher_xml


def _load_result(output_dir):
    result_path = os.path.join(output_dir, "result.json")
    result, err = core.read_json_tolerant(result_path)
    if err or not isinstance(result, dict):
        result = core.build_skeleton("unknown", {"answer": None}, status="partial")
        result["errors"].append("result.json missing or invalid during extract: %s" % (err or "missing"))
    return result


def _detect_sections(text):
    """从正文提取章节标题（启发式，仅定位辅助）。"""
    sections = []
    for line in text.splitlines():
        line = line.strip()
        if not line:
            continue
        if re.match(r"^\d+(\.\d+)*\.?\s+\S", line) and len(line) < 120:
            sections.append(line)
        elif re.match(r"^(Abstract|Introduction|Methods|Results|Discussion|Conclusion|References|Appendix|Acknowledg)", line, re.I):
            sections.append(line)
    return sections


def cmd_extract(args) -> int:
    manifest = _load_manifest_or_discover(args)
    work = args.work
    output = args.output
    os.makedirs(work, exist_ok=True)
    os.makedirs(output, exist_ok=True)

    formula_xml, publisher_xml = _detect_xmls(manifest)

    # 1) 解析 MathML 公式。
    formulas, formula_errors = [], []
    if formula_xml:
        formulas, formula_errors = core.parse_formula_xml(formula_xml)

    # 2) 元数据（publisher-source.xml）。
    metadata, meta_errors = {}, []
    if publisher_xml:
        metadata, meta_errors = core.extract_publisher_metadata(publisher_xml)

    # 3) PDF 文本块（blocks.jsonl 由 Agent 用 pdf-text-tool 写入；缺省时读 pdf_text.txt）。
    blocks, block_errors = [], []
    blocks_path = os.path.join(work, "blocks.jsonl")
    if os.path.isfile(blocks_path):
        blocks, block_errors = core.parse_blocks_jsonl(blocks_path)
    else:
        for cand in ("pdf_text.txt", "full_text.txt"):
            p = os.path.join(work, cand)
            if os.path.isfile(p):
                text, err = core.read_text_tolerant(p)
                if not err and text:
                    for i, line in enumerate(text.splitlines()):
                        if line.strip():
                            blocks.append({"page": 1, "x0": 0.0, "top": float(i), "x1": 0.0,
                                           "bottom": float(i), "text": line})
                break

    ordered = core.sort_reading_order(blocks)
    core.assign_sequence(ordered)
    full_text = core.blocks_to_text(ordered) if ordered else ""

    # 4) 结构文件与全文。
    structure = {
        "sections": _detect_sections(full_text),
        "formulas": [{"source_id": f["source_id"], "latex": f["latex"],
                      "variables": f["variables"], "warnings": f["warnings"]} for f in formulas],
        "metadata": metadata,
        "formula_source": formula_xml,
        "publisher_source": publisher_xml,
        "block_count": len(ordered),
    }

    formulas_out = {
        "generated_at": core.now_iso(),
        "count": len(formulas),
        "formulas": formulas,
    }

    try:
        core.write_json_atomic(os.path.join(work, "formulas.json"), formulas_out)
        core.write_json_atomic(os.path.join(output, "structure.json"), structure)
    except OSError as exc:
        print("[extract] write failure: %s" % exc, file=sys.stderr)
        return 1

    if full_text:
        try:
            with open(os.path.join(output, "full_text.md"), "w", encoding="utf-8") as fh:
                fh.write("# Full text (reading order)\n\n")
                fh.write(full_text)
                fh.write("\n")
        except OSError as exc:
            print("[extract] full_text write failure: %s" % exc, file=sys.stderr)

    # 5) 更新 result.json（只增量，不覆盖 Agent 已填字段）。
    result = _load_result(output)
    mo = result.setdefault("main_outputs", {})
    mo["formulas"] = [{"source_id": f["source_id"], "latex": f["latex"],
                       "variables": f["variables"], "warnings": f["warnings"]} for f in formulas]
    mo["metadata"] = metadata

    # 诚实降级：无公式表示时显式标记，不反推、不填零。
    if not formulas:
        result.setdefault("uncertainty", {})["missing_formula_representation"] = True
        result.setdefault("limitations", []).append({
            "code": "missing_formula_representation",
            "detail": "no MathML formula nodes found in provided XML; derivation/recalculation "
                      "requiring formula objects must be reported partial/insufficient_evidence",
        })
    if not blocks:
        result.setdefault("limitations", []).append({
            "code": "no_text_layer",
            "detail": "no PDF text blocks found; consider pdf-render-tool + ocr-tool",
        })

    for e in formula_errors + meta_errors + block_errors:
        result.setdefault("errors", []).append(e)

    core.append_change_log(result, "extract",
                           "parsed %d formulas, %d text blocks" % (len(formulas), len(ordered)))
    try:
        core.write_json_atomic(os.path.join(output, "result.json"), result)
    except OSError as exc:
        print("[extract] result write failure: %s" % exc, file=sys.stderr)
        return 1

    # 6) report.md 人类可读摘要。
    _write_report(output, result, structure, formula_errors, meta_errors, block_errors)

    print(json.dumps({
        "formulas": len(formulas),
        "text_blocks": len(ordered),
        "sections": len(structure["sections"]),
        "missing_formula_representation": not formulas,
    }, ensure_ascii=False))
    return 0


def _write_report(output_dir, result, structure, formula_errors, meta_errors, block_errors):
    lines = [
        "# 解析报告（可复核摘要）",
        "",
        "- case_id: %s" % result.get("case_id"),
        "- status: %s" % result.get("status"),
        "- 公式数: %d" % len(structure["formulas"]),
        "- 文本块数: %d" % structure.get("block_count", 0),
        "- 章节标题数: %d" % len(structure.get("sections", [])),
        "",
        "## 已提取公式",
    ]
    for f in structure["formulas"]:
        sid = f["source_id"] or "(无来源ID)"
        lines.append("- `%s` [%s] 变量=%s" % (f["latex"], sid, ",".join(f["variables"]) or "无"))
    if not structure["formulas"]:
        lines.append("- （无 MathML 公式节点；见 limitations）")
    lines.append("")
    lines.append("## 元数据")
    meta = structure.get("metadata", {}) or {}
    lines.append("- title: %s" % (meta.get("title") or "未识别"))
    lines.append("- journal: %s" % (meta.get("journal") or "未识别"))
    lines.append("- doi: %s" % (meta.get("doi") or "未识别"))
    lines.append("- authors: %s" % (", ".join(meta.get("authors", [])) or "未识别"))
    lines.append("")
    lines.append("## 章节")
    for s in structure.get("sections", [])[:40]:
        lines.append("- %s" % s)
    if not structure.get("sections"):
        lines.append("- （未识别）")
    lines.append("")
    lines.append("## 缺口与错误")
    for e in formula_errors + meta_errors + block_errors + result.get("errors", []):
        lines.append("- [error] %s" % e)
    for l in result.get("limitations", []):
        lines.append("- [limitation:%s] %s" % (l.get("code"), l.get("detail")))
    if not (formula_errors + meta_errors + block_errors + result.get("errors", []) + result.get("limitations", [])):
        lines.append("- （无）")
    lines.append("")
    try:
        with open(os.path.join(output_dir, "report.md"), "w", encoding="utf-8") as fh:
            fh.write("\n".join(lines))
            fh.write("\n")
    except OSError:
        pass


# ---------------------------------------------------------------------------
# 子命令：recompute（"算得回"的机械复算）
# ---------------------------------------------------------------------------

def cmd_recompute(args) -> int:
    """对 result.json 中已填写的 verification 条目做代入复算。

    每个 verification 条目需由 Agent 预先填好：
      {formula_id, expression(纯算术式), substitutions{dict}, expected_value(float|null),
       expected_source(locator), note}
    本命令用 safe_eval_numeric 复算，写回 computed / error / match / tolerance。
    不做科学判断：expression 的忠实翻译由 Agent 负责并保留证据。
    """
    result_path = args.output
    result, err = core.read_json_tolerant(result_path)
    if err or not isinstance(result, dict):
        print("[recompute] FAIL: cannot load result.json: %s" % (err or "not an object"))
        return 1

    mo = result.get("main_outputs", {})
    verifications = mo.get("verification") if isinstance(mo, dict) else None
    if not isinstance(verifications, list):
        print("[recompute] no verification entries to recompute")
        return 0

    tolerance = float(getattr(args, "tolerance", 1e-9))
    n_done = 0
    n_error = 0
    for item in verifications:
        if not isinstance(item, dict):
            n_error += 1
            continue
        expression = item.get("expression")
        substitutions = item.get("substitutions") or {}
        if not expression:
            item["error"] = "missing_expression"
            n_error += 1
            continue
        value, eval_err = core.safe_eval_numeric(str(expression), substitutions)
        item["computed"] = value
        item["error"] = eval_err
        expected = item.get("expected_value")
        if eval_err is None and expected is not None:
            try:
                diff = abs(value - float(expected))
                item["abs_error"] = diff
                item["match"] = diff <= tolerance
            except (TypeError, ValueError):
                item["match"] = None
                item["abs_error"] = None
        else:
            item["match"] = None
        n_done += 1

    core.append_change_log(result, "recompute",
                           "recomputed %d verification entries (%d errors)" % (n_done, n_error))
    try:
        core.write_json_atomic(result_path, result)
    except OSError as exc:
        print("[recompute] write failure: %s" % exc, file=sys.stderr)
        return 1
    print(json.dumps({"recomputed": n_done, "errors": n_error}, ensure_ascii=False))
    return 0


# ---------------------------------------------------------------------------
# 子命令：verify
# ---------------------------------------------------------------------------

def cmd_verify(args) -> int:
    result_path = args.output
    result, err = core.read_json_tolerant(result_path)
    errors: list[str] = []
    warnings: list[str] = []

    if err or not isinstance(result, dict):
        print("[verify] FAIL: cannot load result.json: %s" % (err or "not an object"))
        return 1

    # 硬性检查（缺即 FAIL）。
    def _require(cond, msg):
        if not cond:
            errors.append(msg)

    _require(result.get("case_id"), "missing case_id")
    status = result.get("status")
    _require(status in core.VALID_STATUSES, "invalid status: %r" % status)
    _require(isinstance(result.get("sources"), list), "sources must be a list")
    _require(isinstance(result.get("pending_human"), list), "pending_human must be a list")
    _require(isinstance(result.get("limitations"), list), "limitations must be a list")
    _require(isinstance(result.get("change_log"), list) and len(result["change_log"]) > 0,
             "change_log must be a non-empty list")
    unc = result.get("uncertainty")
    _require(isinstance(unc, dict), "uncertainty must be an object")
    if isinstance(unc, dict):
        for key in ("not_reported", "conflicts", "low_confidence"):
            _require(isinstance(unc.get(key), list), "uncertainty.%s must be a list" % key)

    # output_contract 字段：与 case.json 比对（读不到 case.json 时按已存在字段自检）。
    contract_fields = {}
    case_path = getattr(args, "case", None)
    if case_path and os.path.isfile(case_path):
        case_obj, _ = core.read_json_tolerant(case_path)
        contract_fields = core.default_contract_fields(case_obj)
    else:
        # 无法读到 contract 时，只要求 main_outputs 存在。
        _require(isinstance(result.get("main_outputs"), dict), "main_outputs must be an object")
    for field in contract_fields:
        _require(field in result, "missing contract field: %s" % field)

    # 证据溯源：每个 source 必须有 locator 与逐字 quote。
    for i, src in enumerate(result.get("sources", [])):
        if not isinstance(src, dict):
            errors.append("sources[%d] not an object" % i)
            continue
        if not str(src.get("locator", "")).strip():
            errors.append("sources[%d] missing locator" % i)
        if not str(src.get("quote", "")).strip():
            errors.append("sources[%d] missing verbatim quote" % i)

    # 一致性（警告不阻断）。
    if status == "ok" and isinstance(unc, dict) and unc.get("not_reported"):
        warnings.append("status=ok but uncertainty.not_reported is non-empty")
    if isinstance(unc, dict) and unc.get("missing_formula_representation"):
        if status == "ok":
            warnings.append("missing_formula_representation=True but status=ok; expected partial/insufficient_evidence")
        if not any(l.get("code") == "missing_formula_representation" for l in result.get("limitations", [])):
            warnings.append("missing_formula_representation=True but no matching limitation entry")

    # 报告。
    if errors:
        print("[verify] FAIL (%d error(s)):" % len(errors))
        for e in errors:
            print("  - " + e)
        return 1
    print("[verify] PASS")
    for w in warnings:
        print("[verify] WARN: " + w)
    return 0


# ---------------------------------------------------------------------------
# CLI
# ---------------------------------------------------------------------------

def build_parser():
    parser = argparse.ArgumentParser(
        prog="main.py",
        description="sci-formula-reasoning 入口：bootstrap / extract / verify")
    sub = parser.add_subparsers(dest="command", required=True)

    p_boot = sub.add_parser("bootstrap", help="阶段0：写骨架")
    p_boot.add_argument("--input", default="/input")
    p_boot.add_argument("--output", default="/app/output")
    p_boot.add_argument("--work", default="/app/work")
    p_boot.set_defaults(func=cmd_bootstrap)

    p_ext = sub.add_parser("extract", help="阶段1-2：解析公式与正文")
    p_ext.add_argument("--input", default="/input")
    p_ext.add_argument("--output", default="/app/output")
    p_ext.add_argument("--work", default="/app/work")
    p_ext.set_defaults(func=cmd_extract)

    p_ver = sub.add_parser("verify", help="阶段3：校验 result.json")
    p_ver.add_argument("--input", default="/input/case.json", dest="case")
    p_ver.add_argument("--output", default="/app/output/result.json", dest="output")
    p_ver.set_defaults(func=cmd_verify)

    p_rec = sub.add_parser("recompute", help="数值核验复算（算得回）")
    p_rec.add_argument("--output", default="/app/output/result.json", dest="output")
    p_rec.add_argument("--tolerance", type=float, default=1e-9)
    p_rec.set_defaults(func=cmd_recompute)
    return parser


def main(argv=None):
    parser = build_parser()
    args = parser.parse_args(argv)
    return args.func(args)


if __name__ == "__main__":
    sys.exit(main())
