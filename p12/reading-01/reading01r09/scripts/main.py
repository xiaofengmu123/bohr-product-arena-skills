#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""sci-pdf-read-lite 主脚本：确定性科研 PDF 结构化解析管线。

子命令：
  bootstrap  扫描输入目录，读取 case.json/task.md，立即落盘 result.json 骨架
  layout     对逐页文本块(bbox)还原多栏阅读顺序，写 reading_order.json / full_text.md / structure.json
  verify     对照 case.json 的 output_contract 自检 result.json 结构

设计约束：仅用标准库；无随机成分；重复运行结果一致；任何中途异常不留空产物。
"""
from __future__ import annotations

import argparse
import json
import os
import re
import sys
from datetime import datetime, timezone

DEFAULT_INPUT = "/input"
DEFAULT_OUTPUT = "/app/output"
DEFAULT_WORK = "/app/work"
MAX_FILE_BYTES = 2 * 1024 * 1024
ALLOWED_STATUS = {"ok", "partial", "insufficient_evidence", "input_error"}

PDF_MAGIC = b"%PDF-"
PNG_MAGIC = b"\x89PNG\r\n\x1a\n"
JPEG_MAGIC = b"\xff\xd8\xff"

HEADER_FRACTION = 0.08
FOOTER_FRACTION = 0.92
SPAN_FRACTION = 0.62
COLUMN_GAP_FRACTION = 0.12


# --------------------------------------------------------------------------
# 基础工具
# --------------------------------------------------------------------------
def now_iso() -> str:
    return datetime.now(timezone.utc).isoformat(timespec="seconds")


def read_text_safe(path: str):
    """按 utf-8-sig 读文本，坏编码降级为 latin-1，读不到返回 (None, error)。"""
    try:
        with open(path, "r", encoding="utf-8-sig") as f:
            return f.read(), None
    except UnicodeDecodeError:
        try:
            with open(path, "r", encoding="latin-1") as f:
                return f.read(), None
        except OSError as e:
            return None, str(e)
    except OSError as e:
        return None, str(e)


def load_json_safe(path: str):
    """读 JSON，返回 (data|None, error|None)。坏 JSON 不抛异常。"""
    text, err = read_text_safe(path)
    if err is not None:
        return None, err
    try:
        return json.loads(text), None
    except json.JSONDecodeError as e:
        return None, "bad_json: %s" % e


def write_json_atomic(path: str, data) -> None:
    os.makedirs(os.path.dirname(path), exist_ok=True)
    tmp = path + ".tmp"
    with open(tmp, "w", encoding="utf-8") as f:
        json.dump(data, f, ensure_ascii=False, indent=2)
    os.replace(tmp, path)


def read_magic(path: str, n: int = 8) -> bytes:
    try:
        with open(path, "rb") as f:
            return f.read(n)
    except OSError:
        return b""


def scan_input(input_dir: str):
    """扫描输入目录：识别 PDF/图片/文本，跳过 >MAX_FILE_BYTES 文件。返回 (files, degradations)。"""
    files = {"pdf": [], "image": [], "text": [], "json": [], "other": []}
    degradations = []
    if not os.path.isdir(input_dir):
        return files, ["input_dir_missing:%s" % input_dir]
    for root, _dirs, names in os.walk(input_dir):
        for name in sorted(names):
            p = os.path.join(root, name)
            try:
                size = os.path.getsize(p)
            except OSError as e:
                degradations.append("stat_failed:%s:%s" % (p, e))
                continue
            if size > MAX_FILE_BYTES:
                degradations.append("oversize_skipped:%s:%d" % (p, size))
                continue
            head = read_magic(p, 8)
            if head.startswith(PDF_MAGIC):
                files["pdf"].append(p)
            elif head.startswith(PNG_MAGIC) or head.startswith(JPEG_MAGIC):
                files["image"].append(p)
            elif name.endswith(".json"):
                files["json"].append(p)
            elif name.endswith((".md", ".txt", ".csv")):
                files["text"].append(p)
            else:
                files["other"].append(p)
    return files, degradations


def append_change_log(result: dict, event: str, detail: str = "") -> None:
    log = result.setdefault("change_log", [])
    log.append({"t": now_iso(), "event": event, "detail": detail})


def fill_contract_fields(result: dict, output_contract) -> None:
    """把 output_contract 的键原样铺到 result.json 顶层，缺值给 null/[]；未知键保留。"""
    if isinstance(output_contract, dict):
        for k, v in output_contract.items():
            if k not in result:
                result[k] = _default_for_contract(v)
    else:
        result.setdefault("answer", None)


def _default_for_contract(v):
    if isinstance(v, list):
        return []
    if isinstance(v, dict):
        return {}
    return None


def base_result(case_id, status="partial") -> dict:
    return {
        "case_id": case_id,
        "status": status,
        "artifacts": {},
        "sources": [],
        "uncertainty": {"not_reported": [], "conflicts": [], "low_confidence": []},
        "pending_human": [],
        "change_log": [],
        "errors": [],
        "degradations": [],
        "limitations": [],
        "runtime": {"started_at": now_iso()},
    }


# --------------------------------------------------------------------------
# bootstrap：阶段 0 骨架
# --------------------------------------------------------------------------
def cmd_bootstrap(args) -> int:
    os.makedirs(args.output, exist_ok=True)
    os.makedirs(args.work, exist_ok=True)
    files, degradations = scan_input(args.input)

    case_path = os.path.join(args.input, "case.json")
    case_data, case_err = load_json_safe(case_path)

    status = "partial"
    case_ok = True
    errors = []
    limitations = []

    if case_err is not None and os.path.exists(case_path):
        status = "input_error"
        case_ok = False
        errors.append("case_json:%s" % case_err)
        case_data = {}
    elif case_data is None:
        status = "input_error"
        case_ok = False
        errors.append("case_json:missing")
        case_data = {}

    case_id = ""
    if isinstance(case_data, dict) and isinstance(case_data.get("case_id"), str):
        case_id = case_data["case_id"]
    elif isinstance(case_data, dict) and isinstance(case_data.get("id"), str):
        case_id = case_data["id"]
    else:
        case_id = "unknown"

    result = base_result(case_id, status)
    result["errors"].extend(errors)
    result["degradations"].extend(degradations)

    contract = case_data.get("output_contract") if isinstance(case_data, dict) else None
    fill_contract_fields(result, contract)

    if case_ok and not files["pdf"]:
        result["status"] = "insufficient_evidence"
        result["uncertainty"]["not_reported"].append("no_pdf_found_in_input")
        limitations.append("no_pdf_found")

    task_text, _task_err = read_text_safe(os.path.join(args.input, "task.md"))
    if task_text is None:
        result["uncertainty"]["not_reported"].append("task_md_missing")

    result["runtime"]["updated_at"] = now_iso()
    result["limitations"].extend(limitations)
    append_change_log(result, "bootstrap",
                      "files=%d pdf=%d img=%d degr=%d" % (
                          sum(len(v) for v in files.values()), len(files["pdf"]),
                          len(files["image"]), len(degradations)))

    write_json_atomic(os.path.join(args.output, "result.json"), result)
    manifest = {
        "input": args.input,
        "output": args.output,
        "work": args.work,
        "files": {k: [os.path.relpath(p, args.input) for p in v] for k, v in files.items()},
        "output_contract": contract,
        "case_id": case_id,
        "written_at": now_iso(),
    }
    write_json_atomic(os.path.join(args.work, "manifest.json"), manifest)
    print("bootstrap: status=%s case_id=%s pdf=%d" % (result["status"], case_id, len(files["pdf"])))
    return 0


# --------------------------------------------------------------------------
# layout：阶段 1 阅读顺序
# --------------------------------------------------------------------------
def read_blocks(path: str):
    blocks, page_dims = [], {}
    with open(path, "r", encoding="utf-8-sig") as f:
        for i, line in enumerate(f, 1):
            line = line.strip()
            if not line or line.startswith("#"):
                continue
            try:
                obj = json.loads(line)
            except json.JSONDecodeError:
                continue
            if isinstance(obj, dict) and "text" not in obj and ("width" in obj or "height" in obj):
                page_dims[int(obj.get("page", 0))] = (
                    float(obj.get("width", 0)), float(obj.get("height", 0)))
                continue
            if isinstance(obj, dict) and "page" in obj and "text" in obj:
                blocks.append(obj)
    return blocks, page_dims


def classify(blocks, W, H):
    header, footer, span, cols = [], [], [], []
    for b in blocks:
        top = float(b.get("top", 0))
        bottom = float(b.get("bottom", 0))
        width = float(b.get("x1", 0)) - float(b.get("x0", 0))
        if H and top < HEADER_FRACTION * H:
            header.append(b)
        elif H and bottom > FOOTER_FRACTION * H:
            footer.append(b)
        elif W and width >= SPAN_FRACTION * W:
            span.append(b)
        else:
            cols.append(b)
    return header, footer, span, cols


def assign_columns(cols, W):
    """按块中心 x 聚类分栏：找中心 x 最大间隙，超过阈值则切两栏。返回 [(栏号, 块), ...]。"""
    centers = sorted({(float(b.get("x0", 0)) + float(b.get("x1", 0))) / 2.0 for b in cols})
    boundary = None
    if len(centers) >= 2:
        gaps = [(centers[i + 1] - centers[i], centers[i], centers[i + 1])
                for i in range(len(centers) - 1)]
        max_gap, lo, hi = max(gaps, key=lambda g: g[0])
        if W and max_gap >= COLUMN_GAP_FRACTION * W:
            boundary = (lo + hi) / 2.0
    pairs = []
    for b in cols:
        c = (float(b.get("x0", 0)) + float(b.get("x1", 0))) / 2.0
        pairs.append((0 if (boundary is None or c < boundary) else 1, b))
    return pairs


def order_page(page, header, footer, span, pairs):
    """列优先阅读顺序：页眉 → 顶部通栏(题名/摘要) → 左栏 → 中段通栏(宽图表) → 右栏 → 页脚。"""
    by_top = lambda b: (float(b.get("top", 0)), float(b.get("x0", 0)))
    left = sorted([b for (c, b) in pairs if c == 0], key=by_top)
    right = sorted([b for (c, b) in pairs if c == 1], key=by_top)
    span_sorted = sorted(span, key=by_top)
    header_sorted = sorted(header, key=by_top)
    footer_sorted = sorted(footer, key=by_top)

    first_col_top = min([float(b.get("top", 0)) for b in left + right], default=0.0)
    top_span = [s for s in span_sorted if float(s.get("top", 0)) < first_col_top]
    mid_span = [s for s in span_sorted if float(s.get("top", 0)) >= first_col_top]

    out = []
    for b in header_sorted:
        out.append((b, "h", "page_header"))
    for b in top_span:
        out.append((b, "s", "body"))
    for b in left:
        out.append((b, "0", "body"))
    for b in mid_span:
        out.append((b, "s", "body"))
    for b in right:
        out.append((b, "1", "body"))
    for b in footer_sorted:
        out.append((b, "f", "page_footer"))

    if mid_span:
        issues = ["page %s: %d wide mid-page block(s) placed between columns (approximation)"
                  % (page, len(mid_span))]
    else:
        issues = []
    return out, issues


def emit_records(ordered):
    records = []
    for seq, (b, col, btype) in enumerate(ordered, 1):
        page = int(b.get("page", 0))
        records.append({
            "locator": "p%d.c%s.b%02d" % (page, col, seq),
            "page": page,
            "col": col,
            "type": btype,
            "x0": b.get("x0"),
            "top": b.get("top"),
            "x1": b.get("x1"),
            "bottom": b.get("bottom"),
            "text": b.get("text", ""),
        })
    return records


SECTION_RE = re.compile(
    r"^\s*(?:(\d+(?:\.\d+){0,3})[\.\s]+|(?:abstract|introduction|methods?|"
    r"materials?(?:\s+and\s+methods)?|results?|discussion|conclusion|"
    r"acknowledg?ments?|references|supplementary?|appendix)\b)",
    re.IGNORECASE)
CAPTION_RE = re.compile(r"^\s*(?:fig(?:ure)?\.?\s*\d+|table\s*\d+|"
                        r"(?:eq|eqn|equation)\.?\s*\d+)", re.IGNORECASE)


def build_structure(records):
    sections = []
    captions = []
    for r in records:
        t = r["text"].strip()
        if SECTION_RE.match(t):
            sections.append({"locator": r["locator"], "heading": t[:120]})
        if CAPTION_RE.match(t):
            captions.append({"locator": r["locator"], "caption": t[:200], "type": t.split()[0].lower()})
    return {"sections": sections, "captions": captions}


def cmd_layout(args) -> int:
    blocks_path = args.blocks or os.path.join(args.work, "blocks.jsonl")
    if not os.path.exists(blocks_path):
        print("layout: blocks file not found: %s" % blocks_path)
        return 1
    blocks, page_dims = read_blocks(blocks_path)
    if not blocks:
        print("layout: no blocks parsed")
        return 1

    records, all_issues = [], []
    by_page = {}
    for b in blocks:
        by_page.setdefault(int(b.get("page", 0)), []).append(b)
    for page in sorted(by_page):
        page_blocks = by_page[page]
        W = page_dims.get(page, (0, 0))[0] or max(float(b.get("x1", 0)) for b in page_blocks)
        H = page_dims.get(page, (0, 0))[1] or max(float(b.get("bottom", 0)) for b in page_blocks)
        header, footer, span, cols = classify(page_blocks, W, H)
        pairs = assign_columns(cols, W)
        ordered, issues = order_page(page, header, footer, span, pairs)
        records.extend(emit_records(ordered))
        all_issues.extend(issues)

    structure = build_structure(records)
    os.makedirs(args.work, exist_ok=True)
    os.makedirs(args.output, exist_ok=True)
    write_json_atomic(os.path.join(args.output, "reading_order.json"),
                      {"records": records, "issues": all_issues})
    write_json_atomic(os.path.join(args.output, "structure.json"), structure)

    parts = []
    prev_page = None
    for r in records:
        if r["page"] != prev_page:
            parts.append("--- page %d ---" % r["page"])
            prev_page = r["page"]
        parts.append(r["text"])
    with open(os.path.join(args.output, "full_text.md"), "w", encoding="utf-8") as f:
        f.write("\n\n".join(parts) + "\n")

    result_path = os.path.join(args.output, "result.json")
    result = load_json_safe(result_path)[0] if os.path.exists(result_path) else None
    if result is None:
        result = base_result("unknown", "partial")
    result.setdefault("artifacts", {})
    result["artifacts"]["full_text.md"] = "full_text.md"
    result["artifacts"]["structure.json"] = "structure.json"
    result["artifacts"]["reading_order.json"] = "reading_order.json"
    result["runtime"]["updated_at"] = now_iso()
    if all_issues:
        result["uncertainty"].setdefault("low_confidence", []).extend(all_issues)
    append_change_log(result, "layout",
                      "blocks=%d records=%d sections=%d captions=%d issues=%d" % (
                          len(blocks), len(records), len(structure["sections"]),
                          len(structure["captions"]), len(all_issues)))
    write_json_atomic(result_path, result)
    print("layout: records=%d sections=%d captions=%d issues=%d" % (
        len(records), len(structure["sections"]), len(structure["captions"]), len(all_issues)))
    return 0


# --------------------------------------------------------------------------
# verify：阶段 3 自检
# --------------------------------------------------------------------------
def cmd_verify(args) -> int:
    case_path = args.case or os.path.join(args.input, "case.json")
    result_path = args.result or os.path.join(args.output, "result.json")

    failures, warnings = [], []

    result, err = load_json_safe(result_path)
    if err is not None:
        print("verify: FAIL result.json unreadable: %s" % err)
        return 1
    if not isinstance(result, dict):
        print("verify: FAIL result.json not an object")
        return 1

    case_data, _ = load_json_safe(case_path) or (None, None)
    contract = case_data.get("output_contract") if isinstance(case_data, dict) else None

    def check(cond, msg, critical=True):
        if cond:
            print("  [ok] %s" % msg)
        elif critical:
            failures.append(msg)
            print("  [FAIL] %s" % msg)
        else:
            warnings.append(msg)
            print("  [warn] %s" % msg)

    check(isinstance(result.get("case_id"), str) and result["case_id"], "case_id 非空字符串")
    check(result.get("status") in ALLOWED_STATUS, "status 合法")
    if isinstance(contract, dict):
        missing = [k for k in contract if k not in result]
        check(not missing, "output_contract 字段齐全 (缺:%s)" % missing)
    else:
        check("answer" in result, "缺省契约字段 answer 存在")
    check(isinstance(result.get("sources"), list), "sources 为数组")
    src_bad = [i for i, s in enumerate(result.get("sources", []))
               if not isinstance(s, dict) or not s.get("locator") or not s.get("quote")]
    check(not src_bad, "每条 source 含 locator+quote (坏:%s)" % src_bad)
    u = result.get("uncertainty")
    check(isinstance(u, dict) and all(k in u for k in ("not_reported", "conflicts", "low_confidence")),
          "uncertainty 三数组齐全")
    check(isinstance(result.get("change_log"), list), "change_log 为数组")
    check(isinstance(result.get("pending_human"), list), "pending_human 为数组")

    print("verify: %d failures, %d warnings" % (len(failures), len(warnings)))
    return 1 if failures else 0


# --------------------------------------------------------------------------
# CLI
# --------------------------------------------------------------------------
def build_parser():
    p = argparse.ArgumentParser(prog="main.py", description="确定性科研 PDF 解析管线")
    sub = p.add_subparsers(dest="cmd", required=True)
    for name in ("bootstrap", "layout", "verify"):
        sp = sub.add_parser(name)
        sp.add_argument("--input", default=DEFAULT_INPUT)
        sp.add_argument("--output", default=DEFAULT_OUTPUT)
        sp.add_argument("--work", default=DEFAULT_WORK)
        if name == "layout":
            sp.add_argument("--blocks", default=None, help="blocks.jsonl 路径，缺省 $WORK/blocks.jsonl")
        if name == "verify":
            sp.add_argument("--case", default=None)
            sp.add_argument("--result", default=None)
    return p


def main(argv=None) -> int:
    args = build_parser().parse_args(argv)
    if args.cmd == "bootstrap":
        return cmd_bootstrap(args)
    if args.cmd == "layout":
        return cmd_layout(args)
    if args.cmd == "verify":
        return cmd_verify(args)
    return 2


if __name__ == "__main__":
    sys.exit(main())
