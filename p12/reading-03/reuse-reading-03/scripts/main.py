#!/usr/bin/env python3
"""main.py — 文献翻译 Skill 脚手架（仅 Python 标准库，无第三方依赖）。

子命令（每次只用一个）：
  --discover   扫描输入目录，抽取 output_contract 与 case_id，立即落盘 result.json 骨架
  --dump-text  把文本类材料合并导出到 --source（默认 /app/work/source.txt）
  --segment    对 source.txt 分段，生成 segment_plan.json
  --terms      抽取候选术语，生成 term_candidates.json
  --verify     校验 result.json 契约完整性，并对 translation.md 做术语/证据自检
  --finalize   定稿校验，追加 change_log

所有命令退出码 0（问题写进报告，不让进程崩溃）。
"""
from __future__ import annotations

import argparse
import json
import os
import re
import sys

import lit_utils

DEFAULT_INPUT = "/input"
DEFAULT_OUTPUT = "/app/output"
DEFAULT_WORK = "/app/work"
DEFAULT_SOURCE = "/app/work/source.txt"

TEXT_EXTS = {".md", ".txt", ".tex", ".json", ".jsonl", ".csv", ".xml", ".html", ".rst", ".yaml", ".yml"}
DOC_EXTS = {".pdf", ".docx", ".pptx", ".xlsx", ".doc", ".ppt", ".xls"}
OCR_EXTS = {".png", ".jpg", ".jpeg", ".tif", ".tiff", ".bmp", ".gif", ".webp"}

RESERVED = {"case_id", "status", "sources", "uncertainty", "change_log", "errors", "degradations", "runtime"}

DEFAULT_CONTRACT = {
    "translation": "双语对照译文主结果（段落级对齐，指向 translation.md）",
    "terminology": "术语表（指向 terminology.json，含 source_term/target_term/note/first_occurrence/verified_in）",
    "evidence": "证据映射（指向 evidence_map.json，逐段 locator+quote+译法依据）",
    "untranslated": "未译/存疑标注清单",
    "notes": "译法依据、人工确认清单与限制说明",
}


# ---------------------------------------------------------------------------
# 基础工具
# ---------------------------------------------------------------------------
def ensure_dir(path):
    os.makedirs(path, exist_ok=True)
    return path


def walk_files(root):
    out = []
    if not os.path.isdir(root):
        return out
    for dirpath, dirnames, filenames in os.walk(root):
        dirnames.sort()
        for fn in sorted(filenames):
            out.append(os.path.join(dirpath, fn))
    return out


def classify(path):
    ext = os.path.splitext(path)[1].lower()
    if ext in TEXT_EXTS:
        return "text"
    if ext in DOC_EXTS:
        return "document"
    if ext in OCR_EXTS:
        return "image"
    return "other"


def write_json(directory, filename, obj):
    ensure_dir(directory)
    path = os.path.join(directory, filename)
    with open(path, "w", encoding="utf-8") as fh:
        json.dump(obj, fh, ensure_ascii=False, indent=2)
    return path


def emit(obj):
    print(json.dumps(obj, ensure_ascii=False, indent=2))


# ---------------------------------------------------------------------------
# 输入契约抽取
# ---------------------------------------------------------------------------
def normalize_contract(contract):
    """把 output_contract 规范化为 {field_name: spec}。spec 为 dict/str/None。"""
    if contract is None:
        return None
    if isinstance(contract, dict):
        return dict(contract)
    if isinstance(contract, list):
        out = {}
        for item in contract:
            if isinstance(item, str):
                out[item] = None
            elif isinstance(item, dict):
                name = item.get("name") or item.get("key") or item.get("field") or item.get("field_id")
                if name:
                    out[name] = item
        return out or None
    return None


def extract_contract_from_case(case_obj):
    if not isinstance(case_obj, dict):
        return None
    for key in ("output_contract", "outputContract", "outputs", "result_schema", "output_schema"):
        if key in case_obj and case_obj[key] is not None:
            c = normalize_contract(case_obj[key])
            if c:
                return c
    out = case_obj.get("output")
    if isinstance(out, dict):
        for key in ("contract", "fields", "schema"):
            c = normalize_contract(out.get(key))
            if c:
                return c
    return None


def extract_contract_from_md(text):
    if not text:
        return None
    # 1) JSON 代码块中含 output_contract 的对象
    for m in re.finditer(r"```(?:json)?\s*\n(.*?)```", text, re.DOTALL):
        try:
            obj = json.loads(m.group(1))
        except json.JSONDecodeError:
            continue
        if not isinstance(obj, dict):
            continue
        c = extract_contract_from_case(obj)
        if not c:
            c = normalize_contract(obj.get("output_contract"))
        if c:
            return c
    # 2) 行内 "output_contract": {...}
    m = re.search(r'"output_contract"\s*:\s*(\{.*?\})\s*[,}]', text, re.DOTALL)
    if m:
        try:
            return normalize_contract(json.loads(m.group(1)))
        except json.JSONDecodeError:
            pass
    # 3) YAML 风格 output_contract: 块（缩进键）
    m = re.search(r"output_contract\s*:\s*\n((?:\s{2,}.*\n?)+)", text)
    if m:
        keys = re.findall(r"^\s{2,}([A-Za-z0-9_\-]+)\s*:", m.group(1), re.M)
        if keys:
            return {k: None for k in keys}
    return None


def find_case_id(case_obj, case_path, task_text):
    if isinstance(case_obj, dict):
        for key in ("case_id", "id", "challenge_id", "challengeId", "caseId"):
            v = case_obj.get(key)
            if isinstance(v, (str, int)) and str(v).strip():
                return str(v).strip()
    if task_text:
        m = re.search(r"case[_-]?id[:：\s]+([A-Za-z0-9_\-]+)", task_text, re.I)
        if m:
            return m.group(1)
        m = re.search(r"challenge[_-]?id[:：\s]+([A-Za-z0-9_\-]+)", task_text, re.I)
        if m:
            return m.group(1)
    return os.path.basename(case_path or "") or "case"


def make_skeleton(case_id, contract):
    result = {
        "case_id": case_id,
        "status": "partial",
        "sources": [],
        "uncertainty": [],
        "change_log": [
            {
                "time": lit_utils.utcnow_iso(),
                "action": "skeleton_written",
                "reason": "前 3 分钟内先落盘合法结果骨架，之后仅增量改进",
            }
        ],
        "errors": [],
        "degradations": [],
        "runtime": {"tool": "literature-translation", "python": sys.version.split()[0]},
    }
    for field, spec in contract.items():
        if field in RESERVED:
            continue
        if isinstance(spec, dict):
            t = str(spec.get("type", "")).lower()
            if t in ("array", "list"):
                result[field] = []
            elif spec.get("default") is not None:
                result[field] = spec.get("default")
            else:
                result[field] = None
        else:
            result[field] = None
    return result


# ---------------------------------------------------------------------------
# 子命令
# ---------------------------------------------------------------------------
def cmd_discover(args):
    ensure_dir(args.output)
    ensure_dir(args.work)
    inventory = {
        "input_dir": args.input,
        "files": [],
        "materials": {"text": [], "document": [], "image": [], "other": []},
        "notes": [],
    }
    case_obj = None
    case_path = None
    task_text = None
    for path in walk_files(args.input):
        base = os.path.basename(path)
        kind = classify(path)
        rel = os.path.relpath(path, args.input)
        try:
            size = os.path.getsize(path)
        except OSError:
            size = -1
        inventory["files"].append({"path": path, "rel": rel, "kind": kind, "size": size})
        inventory["materials"][kind].append(rel)
        if base in ("case.json", "case.yaml", "case.yml"):
            case_path = path
            case_obj, notes = lit_utils.robust_json_load(path)
            inventory["notes"].extend(notes or [])
        elif base in ("task.md", "task.txt"):
            t, enc, note = lit_utils.read_text_file(path)
            if t:
                task_text = t
                inventory["notes"].append({"file": base, "encoding": enc})
            if note:
                inventory["notes"].append({"file": base, "note": note})
    contract = extract_contract_from_case(case_obj)
    if contract is None:
        contract = extract_contract_from_md(task_text)
    if contract is None:
        contract = dict(DEFAULT_CONTRACT)
        inventory["notes"].append({"note": "output_contract 未在输入中发现，采用文献翻译默认字段"})
    case_id = find_case_id(case_obj, case_path, task_text)
    write_json(args.output, "result.json", make_skeleton(case_id, contract))
    write_json(args.work, "inventory.json", inventory)
    write_json(args.work, "contract.json", {"case_id": case_id, "output_contract": contract})
    emit({
        "ok": True,
        "case_id": case_id,
        "contract_fields": list(contract.keys()),
        "material_text": inventory["materials"]["text"],
        "material_document": inventory["materials"]["document"],
        "material_image": inventory["materials"]["image"],
        "result": os.path.join(args.output, "result.json"),
    })
    return 0


def cmd_dump_text(args):
    ensure_dir(os.path.dirname(args.source) or ".")
    parts = []
    merged = []
    for path in sorted(walk_files(args.input)):
        if classify(path) != "text":
            continue
        if os.path.basename(path) in ("case.json", "task.md", "task.txt"):
            continue
        text, enc, _note = lit_utils.read_text_file(path)
        if text is None:
            continue
        rel = os.path.relpath(path, args.input)
        parts.append(f"\n\n<!-- FILE: {rel} (encoding={enc}) -->\n\n")
        parts.append(text)
        merged.append(rel)
    out = "".join(parts)
    if not out.strip():
        emit({
            "ok": False,
            "reason": "no_text_layer",
            "hint": "用平台 pdf-text-tool 抽取 PDF 文本（保留 [[page N]] 标记），或用 ocr-tool 处理扫描件，写入 /app/work/source.txt",
        })
        return 0
    with open(args.source, "w", encoding="utf-8") as fh:
        fh.write(out)
    emit({"ok": True, "output": args.source, "files_merged": merged, "chars": len(out)})
    return 0


def cmd_segment(args):
    ensure_dir(args.work)
    text, _enc, note = lit_utils.read_text_file(args.source)
    if text is None:
        emit({"ok": False, "error": "source_read_failed", "note": note})
        return 0
    paragraphs = lit_utils.split_paragraphs(text)
    # 去掉纯 HTML 注释段落（dump-text 生成的文件标记）
    paragraphs = [p for p in paragraphs if not re.match(r"^\s*<!--.*-->\s*$", p, re.DOTALL)]
    if not paragraphs:
        emit({"ok": False, "reason": "empty_source", "note": "source.txt 为空或只有空白"})
        return 0
    source_id = os.path.splitext(os.path.basename(args.source))[0] or "source"
    plan = lit_utils.make_segment_plan(paragraphs, source_id)
    out = write_json(args.work, "segment_plan.json", plan)
    emit({"ok": True, "segments": plan["segment_count"], "output": out, "note": "段界为启发式切分，须人工复核修正"})
    return 0


def cmd_terms(args):
    ensure_dir(args.work)
    text, _enc, note = lit_utils.read_text_file(args.source)
    if text is None:
        emit({"ok": False, "error": "source_read_failed", "note": note})
        return 0
    cands = lit_utils.extract_term_candidates(text)
    out = write_json(args.work, "term_candidates.json", {
        "source_file": args.source,
        "candidates": cands,
        "note": "候选为启发式抽取，须人工筛选并锁定唯一译名后写入 terminology.json",
    })
    emit({"ok": True, "candidates": len(cands), "output": out})
    return 0


def cmd_verify(args):
    report = {"checks": [], "failures": [], "warnings": [], "ok": True, "time": lit_utils.utcnow_iso()}
    rpath = os.path.join(args.output, "result.json")
    if not os.path.exists(rpath):
        report["ok"] = False
        report["failures"].append("result.json 不存在，先运行 --discover")
        write_json(args.work, "check_report.json", report)
        emit(report)
        return 0
    data, notes = lit_utils.robust_json_load(rpath)
    if data is None:
        report["ok"] = False
        report["failures"].append("result.json 不是合法 JSON: %s" % notes)
        write_json(args.work, "check_report.json", report)
        emit(report)
        return 0
    for key in ("case_id", "status", "sources", "uncertainty", "change_log"):
        if key not in data:
            report["failures"].append("缺少顶层键: %s" % key)
    if data.get("status") not in lit_utils.VALID_STATUS:
        report["failures"].append("status 取值非法: %r" % data.get("status"))
    # 契约字段
    cpath = os.path.join(args.work, "contract.json")
    cobj, _ = lit_utils.robust_json_load(cpath)
    contract = (cobj or {}).get("output_contract") if isinstance(cobj, dict) else None
    if not contract:
        contract = dict(DEFAULT_CONTRACT)
    for field in contract:
        if field not in data:
            report["failures"].append("output_contract 字段缺失: %s" % field)
        elif data[field] in (None, "", []):
            report["warnings"].append("output_contract 字段为空: %s" % field)
    # 术语与证据自检
    trans_path = os.path.join(args.output, "translation.md")
    term_path = os.path.join(args.output, "terminology.json")
    ev_path = os.path.join(args.output, "evidence_map.json")
    if os.path.exists(trans_path):
        trans_text, _enc, _n = lit_utils.read_text_file(trans_path)
        trans_text = trans_text or ""
        if os.path.exists(term_path):
            tobj, _ = lit_utils.robust_json_load(term_path)
            entries = (tobj or {}).get("entries", []) if isinstance(tobj, dict) else []
            tc = lit_utils.check_terminology_usage(entries, trans_text)
            report["checks"].append({"name": "terminology_usage", "result": tc})
            if tc["issues"]:
                report["warnings"].append("术语表译名未出现在译文的条目: %d" % len(tc["issues"]))
        else:
            report["warnings"].append("缺少 terminology.json")
    else:
        report["warnings"].append("缺少 translation.md")
    if os.path.exists(ev_path):
        evobj, _ = lit_utils.robust_json_load(ev_path)
        items = (evobj or {}).get("items", []) if isinstance(evobj, dict) else []
        report["checks"].append({"name": "evidence_items", "count": len(items)})
        if not items:
            report["warnings"].append("evidence_map.json 为空")
    else:
        report["warnings"].append("缺少 evidence_map.json")
    report["ok"] = not report["failures"]
    write_json(args.work, "check_report.json", report)
    emit(report)
    return 0


def cmd_finalize(args):
    rpath = os.path.join(args.output, "result.json")
    if not os.path.exists(rpath):
        emit({"ok": False, "error": "result.json 不存在，先运行 --discover"})
        return 0
    data, notes = lit_utils.robust_json_load(rpath)
    if data is None:
        emit({"ok": False, "error": "result.json 非法 JSON: %s" % notes})
        return 0
    now = lit_utils.utcnow_iso()
    if not isinstance(data.get("change_log"), list):
        data["change_log"] = []
    last = data["change_log"][-1].get("action") if data["change_log"] else None
    if last != "finalize":
        data["change_log"].append({
            "time": now,
            "action": "finalize",
            "reason": "定稿校验；status 依据证据诚实标注，不自动升级为 ok",
        })
    if data.get("status") not in lit_utils.VALID_STATUS:
        data["status"] = "partial"
    write_json(args.output, "result.json", data)
    emit({"ok": True, "finalized_at": now, "hint": "请再运行 --verify 确认最终状态"})
    return 0


# ---------------------------------------------------------------------------
# 入口
# ---------------------------------------------------------------------------
def build_parser():
    p = argparse.ArgumentParser(description="文献翻译 Skill 脚手架（仅标准库）")
    p.add_argument("--input", default=DEFAULT_INPUT, help="输入目录（默认 /input）")
    p.add_argument("--output", default=DEFAULT_OUTPUT, help="输出目录（默认 /app/output）")
    p.add_argument("--work", default=DEFAULT_WORK, help="工作目录（默认 /app/work）")
    p.add_argument("--source", default=DEFAULT_SOURCE, help="合并文本路径（默认 /app/work/source.txt）")
    p.add_argument("--discover", action="store_true", help="扫描输入并落盘 result.json 骨架")
    p.add_argument("--dump-text", action="store_true", help="合并文本类材料到 --source")
    p.add_argument("--segment", action="store_true", help="对 --source 分段生成 segment_plan.json")
    p.add_argument("--terms", action="store_true", help="抽取候选术语")
    p.add_argument("--verify", action="store_true", help="校验 result.json 与自检")
    p.add_argument("--finalize", action="store_true", help="定稿校验并追加 change_log")
    return p


def main(argv=None):
    parser = build_parser()
    args = parser.parse_args(argv)
    flags = [args.discover, args.dump_text, args.segment, args.terms, args.verify, args.finalize]
    if sum(bool(f) for f in flags) != 1:
        parser.print_help()
        return 2
    try:
        if args.discover:
            return cmd_discover(args)
        if args.dump_text:
            return cmd_dump_text(args)
        if args.segment:
            return cmd_segment(args)
        if args.terms:
            return cmd_terms(args)
        if args.verify:
            return cmd_verify(args)
        if args.finalize:
            return cmd_finalize(args)
    except Exception as exc:  # noqa: BLE001
        emit({"ok": False, "error": type(exc).__name__, "detail": str(exc)})
        return 0
    return 0


if __name__ == "__main__":
    sys.exit(main())
