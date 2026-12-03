# -*- coding: utf-8 -*-
"""main.py — 科研 PDF 阅读 Skill 的确定性编排器（仅标准库）。

职责：发现输入 -> 立即落盘 partial 骨架 -> 提取/版式 -> 逐字段填值 ->
自检定稿。脚本是 result.json 的唯一写入者，保证重复运行结果一致。

子命令：
  bootstrap   读 /input，写合法 result.json 骨架 + work/manifest.json（阶段 0）
  discover    列出发现的输入文件与类型（辅助 Agent 定位材料）
  ingest      读 blocks.jsonl，跑 core_impl，写 full_text.md / structure.json /
              evidence_map.json，并把结构证据并入 result.json（阶段 1）
  apply       把 patch JSON 的字段值合并进 result.json 并更新 change_log（阶段 2）
  report      汇总 result.json 写 report.md（人类可读摘要）
  check       校验 result.json 契约，退出码 0/1（阶段 3）
  selftest    运行 scripts/selftest.py 的全量自检（提交前必跑）
"""

import argparse
import json
import os
import sys
import time
from datetime import datetime, timezone
from pathlib import Path

_HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(_HERE))
import core_impl  # noqa: E402

DEFAULT_INPUT = "/input"
DEFAULT_OUTPUT = "/app/output"
DEFAULT_WORK = "/app/work"

STATUSES = {"ok", "partial", "insufficient_evidence", "input_error"}
RESERVED = {"case_id", "status", "sources", "uncertainty", "pending_human",
            "change_log", "errors", "degradations", "limitations",
            "artifacts", "runtime", "report"}


def now_iso():
    return datetime.now(timezone.utc).astimezone().isoformat(timespec="seconds")


def read_json_safe(path):
    try:
        with open(path, "r", encoding="utf-8-sig", errors="replace") as fh:
            return json.load(fh)
    except Exception as exc:  # noqa: BLE001 —— 必须降级而非崩溃
        return {"__error__": str(exc)}


def read_text_safe(path):
    try:
        with open(path, "r", encoding="utf-8-sig", errors="replace") as fh:
            return fh.read()
    except Exception as exc:  # noqa: BLE001
        return ""


def write_text(path, text):
    p = Path(path)
    p.parent.mkdir(parents=True, exist_ok=True)
    with open(p, "w", encoding="utf-8") as fh:
        fh.write(text)


def write_json_atomic(path, obj):
    """先写临时文件再 os.replace，异常时不破坏旧产物。"""
    p = Path(path)
    p.parent.mkdir(parents=True, exist_ok=True)
    tmp = p.with_suffix(p.suffix + ".tmp")
    with open(tmp, "w", encoding="utf-8") as fh:
        json.dump(obj, fh, ensure_ascii=False, indent=2)
    os.replace(tmp, p)


def file_kind(path):
    """魔数识别：%PDF- 为 PDF，PNG/JPEG 魔数为图片，其余按文本/未知。"""
    try:
        with open(path, "rb") as fh:
            head = fh.read(8)
    except OSError:
        return "unreadable"
    if head.startswith(b"%PDF-"):
        return "pdf"
    if head.startswith(b"\x89PNG\r\n\x1a\n"):
        return "png"
    if head.startswith(b"\xff\xd8\xff"):
        return "jpeg"
    if head.startswith(b"GIF8"):
        return "gif"
    if head.startswith(b"\x00\x00\x01\x00") or head.startswith(b"II*\x00") or head.startswith(b"MM\x00*"):
        return "tiff"
    return "text-or-unknown"


def discover(input_dir):
    files = []
    root = Path(input_dir)
    if not root.exists():
        return files
    for path in sorted(root.rglob("*")):
        if not path.is_file():
            continue
        try:
            size = path.stat().st_size
        except OSError:
            size = -1
        files.append({"path": str(path), "rel": str(path.relative_to(root)),
                      "kind": file_kind(path), "bytes": size})
    return files


def default_contract(case):
    contract = case.get("output_contract") if isinstance(case, dict) else None
    if not isinstance(contract, dict) or not contract:
        return {"answer": None}
    return dict(contract)


def build_skeleton(case, errors, input_dir, output_dir, work_dir, task_text):
    case_id = None
    if isinstance(case, dict):
        case_id = case.get("case_id") or case.get("id") or case.get("armiId")
    if not case_id:
        case_id = "case-" + str(abs(hash(str(Path(input_dir)))))[:8]

    contract = default_contract(case)
    result = {"case_id": str(case_id), "status": "partial"}
    # 契约字段原样平铺到顶层；缺值给 null，保留未知键。
    for key, val in contract.items():
        if key in RESERVED:
            continue
        result[key] = None if val is None else val

    result.update({
        "sources": [],
        "uncertainty": {"not_reported": [], "conflicts": [], "low_confidence": []},
        "pending_human": [],
        "errors": list(errors),
        "degradations": [],
        "limitations": [],
        "artifacts": {
            "full_text": "full_text.md",
            "structure": "structure.json",
            "evidence_map": "evidence_map.json",
            "report": "report.md",
        },
        "runtime": {"started_at": now_iso(), "budget_seconds": 900,
                    "budget_requests": 64, "budget_tokens_per_response": 16384},
        "change_log": [{"t": now_iso(), "stage": "bootstrap",
                        "note": "partial 骨架落盘；契约字段=%s" % sorted(contract)}],
    })

    out = Path(output_dir)
    write_json_atomic(out / "result.json", result)
    manifest = {
        "case_id": result["case_id"], "input_dir": str(input_dir),
        "output_dir": str(output_dir), "work_dir": str(work_dir),
        "files": discover(input_dir), "contract_keys": sorted(contract),
    }
    Path(work_dir).mkdir(parents=True, exist_ok=True)
    write_json_atomic(Path(work_dir) / "manifest.json", manifest)
    return result


def load_result(output_dir):
    return read_json_safe(Path(output_dir) / "result.json")


def _append_change(result, stage, note):
    log = result.setdefault("change_log", [])
    if not isinstance(log, list):
        log = []
        result["change_log"] = log
    log.append({"t": now_iso(), "stage": stage, "note": note})
    return result


def cmd_bootstrap(args):
    input_dir = args.input or DEFAULT_INPUT
    output_dir = args.output or DEFAULT_OUTPUT
    work_dir = args.work or DEFAULT_WORK
    case = read_json_safe(Path(input_dir) / "case.json")
    errors = []
    if "__error__" in case:
        errors.append({"file": "case.json", "error": case["__error__"]})
        case = {}
    task_text = read_text_safe(Path(input_dir) / "task.md")
    build_skeleton(case, errors, input_dir, output_dir, work_dir, task_text)
    print(json.dumps({"case_id": load_result(output_dir).get("case_id"),
                      "status": "partial", "files": len(discover(input_dir))},
                     ensure_ascii=False))
    return 0


def cmd_discover(args):
    print(json.dumps(discover(args.input or DEFAULT_INPUT), ensure_ascii=False, indent=2))
    return 0


def cmd_ingest(args):
    output_dir = Path(args.output or DEFAULT_OUTPUT)
    work_dir = Path(args.work or DEFAULT_WORK)
    blocks_path = Path(args.blocks) if args.blocks else work_dir / "blocks.jsonl"
    result = load_result(output_dir)
    if "__error__" in result:
        result = {"case_id": "unknown", "status": "input_error", "change_log": []}

    if not blocks_path.exists():
        result.setdefault("degradations", []).append(
            {"stage": "ingest", "note": "blocks.jsonl 缺失，保留骨架"})
        result["status"] = "insufficient_evidence"
        _append_change(result, "ingest", "blocks.jsonl 缺失，未生成结构")
        write_json_atomic(output_dir / "result.json", result)
        print("ingest skipped: blocks.jsonl not found")
        return 1

    blocks, berrors = core_impl.load_blocks(str(blocks_path))
    structure, full_text, evidence = core_impl.process(blocks, berrors)

    write_text(output_dir / "full_text.md", full_text)
    write_json_atomic(output_dir / "structure.json", structure)
    write_json_atomic(output_dir / "evidence_map.json", evidence)

    result.setdefault("errors", []).extend(berrors)
    # 结构证据并入 sources，但保留逐字 quote 与 locator。
    structural = [e for e in evidence
                  if e.get("kind") in {"table", "equation", "heading"}]
    result["sources"] = list(result.get("sources", [])) + structural
    result["artifacts"] = {"full_text": "full_text.md",
                           "structure": "structure.json",
                           "evidence_map": "evidence_map.json",
                           "report": "report.md"}
    _append_change(result, "ingest",
                   "blocks=%d, paragraphs=%d, evidence=%d, errors=%d"
                   % (len(blocks), sum(len(p["paragraphs"]) for p in structure["pages"]),
                      len(evidence), len(berrors)))
    if berrors:
        result.setdefault("limitations", []).append("部分 blocks 行解析失败，见 errors")
    write_json_atomic(output_dir / "result.json", result)
    print(json.dumps({"blocks": len(blocks), "pages": len(structure["pages"]),
                      "evidence": len(evidence)}, ensure_ascii=False))
    return 0


def cmd_apply(args):
    output_dir = Path(args.output or DEFAULT_OUTPUT)
    patch = read_json_safe(args.patch)
    result = load_result(output_dir)
    if "__error__" in result:
        result = {"case_id": "unknown", "status": "input_error",
                  "sources": [], "uncertainty": {"not_reported": [], "conflicts": [],
                                                 "low_confidence": []},
                  "pending_human": [], "change_log": []}
    if "__error__" in patch:
        _append_change(result, "apply", "patch 读取失败: %s" % patch["__error__"])
        write_json_atomic(output_dir / "result.json", result)
        return 1

    # 契约字段：只接受顶层已知/未知字段，写回 result；保留未知键。
    for key, val in patch.items():
        if key in {"sources", "uncertainty", "pending_human", "change_log", "log_note"}:
            continue
        result[key] = val

    if isinstance(patch.get("sources"), list):
        result["sources"] = list(result.get("sources", [])) + patch["sources"]
    if isinstance(patch.get("pending_human"), list):
        result["pending_human"] = list(result.get("pending_human", [])) + patch["pending_human"]
    if isinstance(patch.get("uncertainty"), dict):
        u = result.setdefault("uncertainty",
                              {"not_reported": [], "conflicts": [], "low_confidence": []})
        for k in ("not_reported", "conflicts", "low_confidence"):
            if isinstance(patch["uncertainty"].get(k), list):
                u[k] = list(u.get(k, [])) + patch["uncertainty"][k]

    if isinstance(patch.get("status"), str) and patch["status"] in STATUSES:
        result["status"] = patch["status"]
    _append_change(result, "apply", patch.get("log_note", "字段增量更新"))
    write_json_atomic(output_dir / "result.json", result)
    return 0


def _fmt_sources(sources):
    return "\n".join("- `%s` %s" % (s.get("locator", "?"), (s.get("quote", "") or "")[:200])
                     for s in (sources or []))


def cmd_report(args):
    output_dir = Path(args.output or DEFAULT_OUTPUT)
    result = load_result(output_dir)
    if "__error__" in result:
        result = {"case_id": "unknown", "status": "input_error", "sources": [],
                  "uncertainty": {}, "pending_human": [], "change_log": []}
    lines = [
        "# report.md（人类可读摘要，运行时生成）",
        "",
        "- case_id: `%s`" % result.get("case_id"),
        "- status: `%s`" % result.get("status"),
        "- 契约字段: %s" % ", ".join(sorted(k for k in result
                                       if k not in RESERVED)) or "（无）",
        "- sources: %d 条" % len(result.get("sources", [])),
        "- pending_human: %d 条" % len(result.get("pending_human", [])),
        "",
        "## 证据定位（节选）",
        _fmt_sources(result.get("sources", [])),
        "",
        "## 不确定性",
        json.dumps(result.get("uncertainty", {}), ensure_ascii=False, indent=2),
        "",
        "## 变更记录",
    ]
    for c in result.get("change_log", []):
        lines.append("- [%s] %s: %s" % (c.get("t", "?"), c.get("stage", "?"), c.get("note", "")))
    write_text(output_dir / "report.md", "\n".join(lines) + "\n")
    print("report written")
    return 0


def check_contract(result):
    problems = []
    if not isinstance(result, dict):
        return ["result.json 不是对象"]
    if not result.get("case_id"):
        problems.append("缺 case_id")
    if result.get("status") not in STATUSES:
        problems.append("status 不在 %s" % sorted(STATUSES))
    if not isinstance(result.get("sources"), list):
        problems.append("sources 不是数组")
    if not isinstance(result.get("pending_human"), list):
        problems.append("pending_human 不是数组")
    if not isinstance(result.get("change_log"), list):
        problems.append("change_log 不是数组")
    u = result.get("uncertainty")
    if not isinstance(u, dict) or not all(k in u for k in
                                           ("not_reported", "conflicts", "low_confidence")):
        problems.append("uncertainty 三数组缺失")
    return problems


def cmd_check(args):
    output_dir = Path(args.output or DEFAULT_OUTPUT)
    result = load_result(output_dir)
    problems = check_contract(result)
    if problems:
        print("FAIL")
        for p in problems:
            print(" - " + p)
        return 1
    print("OK status=%s case_id=%s" % (result.get("status"), result.get("case_id")))
    return 0


def cmd_selftest(args):
    from selftest import run
    return run()


def _add_io(p):
    p.add_argument("--input", default=None, help="输入目录（默认 /input）")
    p.add_argument("--output", default=None, help="产物目录（默认 /app/output）")
    p.add_argument("--work", default=None, help="工作目录（默认 /app/work）")
    return p


def build_parser():
    p = _add_io(argparse.ArgumentParser(prog="main.py",
                                        description="科研 PDF 阅读 Skill 编排器"))
    sub = p.add_subparsers(dest="command", required=True)
    _add_io(sub.add_parser("bootstrap", help="落盘 result.json 骨架 + manifest"))
    _add_io(sub.add_parser("discover", help="列出发现的输入文件"))
    ing = _add_io(sub.add_parser("ingest", help="解析 blocks.jsonl 生成结构产物"))
    ing.add_argument("--blocks", default=None, help="blocks.jsonl 路径（默认 work/blocks.jsonl）")
    ap = _add_io(sub.add_parser("apply", help="合并字段 patch 到 result.json"))
    ap.add_argument("--patch", required=True, help="patch JSON 路径")
    _add_io(sub.add_parser("report", help="写 report.md"))
    _add_io(sub.add_parser("check", help="校验 result.json 契约"))
    _add_io(sub.add_parser("selftest", help="运行全量自检"))
    return p


def main(argv=None):
    args = build_parser().parse_args(argv)
    handlers = {
        "bootstrap": cmd_bootstrap, "discover": cmd_discover,
        "ingest": cmd_ingest, "apply": cmd_apply, "report": cmd_report,
        "check": cmd_check, "selftest": cmd_selftest,
    }
    return handlers[args.command](args)


if __name__ == "__main__":
    sys.exit(main())
