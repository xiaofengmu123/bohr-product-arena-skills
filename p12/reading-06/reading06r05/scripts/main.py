"""main.py — sci-repro-verify 主入口（纯标准库）。

用法（相对路径）：
  python3 -B scripts/main.py bootstrap --input /input --output /app/output --work /app/work
  python3 -B scripts/main.py extract   --input /input --output /app/output --work /app/work
  python3 -B scripts/main.py set-field --output /app/output --field answer --value "0.92" \
      --status reported --locator p3.col1.b2 --quote "accuracy 0.92"
  python3 -B scripts/main.py annotate  --output /app/output --kind limitation --text "..."
  python3 -B scripts/main.py verify    --input /input/case.json --output /app/output/result.json [--relaxed]
  python3 -B scripts/main.py run       --input /input --output /app/output --work /app/work

无子命令时默认执行 run（bootstrap + extract + relaxed verify）。
"""
from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path

try:
    import core_impl as core
except ImportError:  # 运行目录不在 scripts/ 时的兜底
    sys.path.insert(0, str(Path(__file__).resolve().parent))
    import core_impl as core

VERSION = core.VERSION

_ANNOTATE_TARGETS = {
    "not_reported": ("uncertainty", "not_reported"),
    "conflict": ("uncertainty", "conflicts"),
    "low_confidence": ("uncertainty", "low_confidence"),
    "pending_human": ("pending_human", None),
    "limitation": ("limitations", None),
    "degradation": ("degradations", None),
    "error": ("errors", None),
}


def _parse_value(raw):
    if raw is None:
        return None
    s = raw.strip()
    if s == "":
        return None
    try:
        return json.loads(s)
    except Exception:  # noqa: BLE001
        return raw


def _add_io(p):
    p.add_argument("--input", default="/input")
    p.add_argument("--output", default="/app/output")
    p.add_argument("--work", default="/app/work")


def cmd_bootstrap(args):
    input_dir = Path(args.input)
    output_dir = Path(args.output)
    work_dir = Path(args.work)
    output_dir.mkdir(parents=True, exist_ok=True)
    work_dir.mkdir(parents=True, exist_ok=True)

    files, discover_status = core.discover_input_files(input_dir)
    case_json_path = input_dir / "case.json"
    case_json = {}

    if discover_status == "missing":
        result_status, err_msg = "insufficient_evidence", f"input directory not found: {input_dir}"
    elif not files:
        result_status, err_msg = "insufficient_evidence", "input directory empty"
    elif not case_json_path.exists():
        result_status, err_msg = "input_error", "case.json not found"
    else:
        cj = core.read_json_tolerant(case_json_path)
        if not (cj["ok"] and isinstance(cj["data"], dict)):
            result_status, err_msg = "input_error", f"case.json invalid: {cj['error']}"
        else:
            case_json = cj["data"]
            material = [f for f in files
                        if f["rel"] not in {"case.json", "task.md"}
                        and f["kind"] in {"pdf", "image", "text"}]
            if not material:
                result_status, err_msg = "insufficient_evidence", "no research material found (only case.json/task.md)"
            else:
                result_status, err_msg = "partial", None

    case_id = core.extract_case_id(case_json)
    contract = core.extract_contract(case_json)
    result = core.make_skeleton(case_id, contract)
    result["status"] = result_status
    if err_msg:
        result["errors"].append(err_msg)

    manifest = {
        "input_dir": str(input_dir),
        "output_dir": str(output_dir),
        "work_dir": str(work_dir),
        "case_id": case_id,
        "contract_fields": contract,
        "discover_status": discover_status,
        "files": files,
    }
    core.write_json(work_dir / "manifest.json", manifest)
    core.append_change_log(result, "bootstrap",
                           f"discover={discover_status} files={len(files)} contract={contract}")
    core.write_json(output_dir / "result.json", result)
    core.write_text(
        output_dir / "report.md",
        "# 复现报告（骨架）\n\n"
        f"- case_id：{case_id}\n"
        f"- status：{result_status}\n"
        f"- 契约字段：{', '.join(contract) or '（无）'}\n"
        f"- 输入文件：{len(files)} 个\n\n"
        "> 阶段 1–2 由 Agent 增量填充；本文件先落盘，保证中途异常不丢产物。\n",
    )
    print(f"bootstrap ok: case_id={case_id} status={result_status} contract_fields={contract}")
    return 0


def cmd_extract(args):
    input_dir = Path(args.input)
    output_dir = Path(args.output)
    work_dir = Path(args.work)
    work_dir.mkdir(parents=True, exist_ok=True)

    files, _ = core.discover_input_files(input_dir)
    pdfs = [f for f in files if f["kind"] == "pdf" and not f["skipped"]]
    skipped = [f for f in files if f["skipped"]]
    extractions, parts = [], []
    for f in pdfs:
        r = core.extract_pdf_text(f["path"], work_dir)
        extractions.append({"path": f["rel"], "method": r["method"], "ok": r["ok"], "error": r["error"]})
        if r["ok"] and r["text"]:
            parts.append(f"\n\n===== {f['rel']} =====\n\n{r['text']}")

    full_text = "".join(parts).strip()
    core.write_text(work_dir / "full_text.md", full_text if full_text else "（无可用文字层或未发现 PDF）\n")
    structure = {
        "pdfs": pdfs,
        "extractions": extractions,
        "skipped_large": skipped,
        "note": "structure.json 为文字层机械初稿；多栏阅读顺序、表格行列、公式结构由 Agent 阶段 1 依据 pdf-text-tool 逐页块坐标补充。",
    }
    core.write_json(work_dir / "structure.json", structure)

    result = core.load_result(output_dir / "result.json")
    if result is not None:
        methods = sorted({(e["method"] or "none") for e in extractions})
        if not pdfs and not skipped:
            result.setdefault("degradations", []).append(
                "未发现 PDF；材料可能为图片/文本，改用 pdf-text-tool/ocr-tool 或直接读取文本")
        elif any(not e["ok"] for e in extractions):
            result.setdefault("degradations", []).append(
                f"部分 PDF 文字层提取失败 methods={methods}；见 work/structure.json")
        if skipped:
            result.setdefault("degradations", []).append(
                f"{len(skipped)} 个文件超过 2MB 上限被跳过")
        core.append_change_log(result, "extract", f"pdfs={len(pdfs)} methods={methods}")
        core.write_json(output_dir / "result.json", result)
    print(f"extract ok: pdfs={len(pdfs)} methods={sorted({e['method'] or 'none' for e in extractions})}")
    return 0


def cmd_set_field(args):
    result_path = Path(args.output) / "result.json"
    result = core.load_result(result_path)
    if result is None:
        print("error: result.json 不存在或非法，先运行 bootstrap", file=sys.stderr)
        return 2
    result[args.field] = _parse_value(args.value)
    fs = result.setdefault("field_status", {}).setdefault(
        args.field, {"status": "pending", "evidence": [], "note": None})
    fs["status"] = args.status
    if args.note:
        fs["note"] = args.note
    if args.quote:
        src = {"locator": args.locator or "unspecified", "quote": args.quote}
        if args.page:
            src["page"] = args.page
        if args.src_type:
            src["type"] = args.src_type
        idx = len(result.setdefault("sources", []))
        result["sources"].append(src)
        fs.setdefault("evidence", []).append(idx)
    core.append_change_log(result, "set_field", f"{args.field} status={args.status}")
    core.write_json(result_path, result)
    print(f"set-field ok: {args.field} status={args.status}")
    return 0


def cmd_annotate(args):
    result_path = Path(args.output) / "result.json"
    result = core.load_result(result_path)
    if result is None:
        print("error: result.json 不存在或非法，先运行 bootstrap", file=sys.stderr)
        return 2
    if args.kind not in _ANNOTATE_TARGETS:
        print(f"error: kind 必须是 {sorted(_ANNOTATE_TARGETS)}", file=sys.stderr)
        return 2
    container, subkey = _ANNOTATE_TARGETS[args.kind]
    if subkey:
        item = {"text": args.text, "field": args.field or None, "at": core.now_iso()}
        result.setdefault("uncertainty", {}).setdefault(subkey, []).append(item)
    else:
        result.setdefault(container, []).append(args.text)
    core.append_change_log(result, "annotate", f"{args.kind}: {args.text[:80]}")
    core.write_json(result_path, result)
    print(f"annotate ok: {args.kind}")
    return 0


def cmd_verify(args):
    code, errors, warnings = core.verify_result(args.input, args.output, relaxed=args.relaxed)
    for e in errors:
        print(f"ERROR: {e}")
    for w in warnings:
        print(f"WARN: {w}")
    if code == 0:
        print("verify ok")
    else:
        print(f"verify failed: {len(errors)} error(s)")
    return code


def cmd_run(args):
    c1 = cmd_bootstrap(args)
    if c1 != 0:
        return c1
    c2 = cmd_extract(args)
    if c2 != 0:
        return c2
    code, errors, warnings = core.verify_result(
        str(Path(args.input) / "case.json"),
        str(Path(args.output) / "result.json"),
        relaxed=True,
    )
    for e in errors:
        print(f"ERROR: {e}")
    for w in warnings:
        print(f"WARN: {w}")
    result = core.load_result(Path(args.output) / "result.json")
    status = result.get("status") if result else None
    print(f"run done: status={status} relaxed_verify={'pass' if code == 0 else 'fail'}")
    return 0 if code == 0 else 1


def build_parser():
    parser = argparse.ArgumentParser(prog="main.py", description="sci-repro-verify 论文复现 Skill 主脚本")
    parser.add_argument("--version", action="version", version=f"%(prog)s {VERSION}")
    sub = parser.add_subparsers(dest="command")

    p_boot = sub.add_parser("bootstrap", help="阶段0：扫描输入并落盘 result.json 骨架 + manifest.json")
    _add_io(p_boot)

    p_extract = sub.add_parser("extract", help="阶段1：机械提取 PDF 文字层到 work/full_text.md 与 structure.json")
    _add_io(p_extract)

    p_set = sub.add_parser("set-field", help="阶段2：填一个 output_contract 字段并登记证据")
    p_set.add_argument("--output", default="/app/output")
    p_set.add_argument("--field", required=True)
    p_set.add_argument("--value", required=True)
    p_set.add_argument("--status", required=True, choices=sorted(core.FINAL_FIELD_STATES))
    p_set.add_argument("--locator")
    p_set.add_argument("--quote")
    p_set.add_argument("--page")
    p_set.add_argument("--src-type", dest="src_type")
    p_set.add_argument("--note")

    p_ann = sub.add_parser("annotate", help="阶段2：登记不确定/待人工/限制/错误条目")
    p_ann.add_argument("--output", default="/app/output")
    p_ann.add_argument("--kind", required=True, choices=sorted(_ANNOTATE_TARGETS))
    p_ann.add_argument("--text", required=True)
    p_ann.add_argument("--field")

    p_ver = sub.add_parser("verify", help="阶段3：校验 result.json 与契约")
    p_ver.add_argument("--input", required=True)
    p_ver.add_argument("--output", required=True)
    p_ver.add_argument("--relaxed", action="store_true")

    p_run = sub.add_parser("run", help="一键：bootstrap+extract+verify(relaxed)")
    _add_io(p_run)
    return parser


def main(argv=None):
    parser = build_parser()
    args = parser.parse_args(argv)
    if args.command is None:
        args = parser.parse_args(["run"])
    handlers = {
        "bootstrap": cmd_bootstrap,
        "extract": cmd_extract,
        "set-field": cmd_set_field,
        "annotate": cmd_annotate,
        "verify": cmd_verify,
        "run": cmd_run,
    }
    return handlers[args.command](args)


if __name__ == "__main__":
    sys.exit(main())
