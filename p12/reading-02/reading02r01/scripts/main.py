# -*- coding: utf-8 -*-
"""main.py — 科研图表解析 Skill 入口（仅标准库）。

职责：
1. 发现输入：扫描 /input 下 case.json、task.md、图片（PNG/JPEG 魔数）、
   PDF、表格文件，不假设固定文件名或键名。
2. 读入 case.json（utf-8-sig、容错），提取 case_id 与 output_contract。
3. 立即落盘一版合法 result.json 骨架（先 partial，再做增量改进）。
4. 对每张图做确定性像素分析，写 chart_structure.json / tables.json / report.md。
5. --verify 模式：对照 contract 与 evidence_map 自检，非 0 退出码表示有缺口。

用法（相对路径）：
    python3 -B scripts/main.py --input /input --output /app/output --work /app/work
    python3 -B scripts/main.py --verify --input /input --output /app/output
"""

from __future__ import annotations

import argparse
import os
import sys
import time
import traceback
from typing import Any, Dict, List, Optional, Tuple

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))

from chart_core import (  # noqa: E402
    PNG_MAGIC, JPEG_MAGIC, STATUS_VALUES, safe_json_loads, read_text_file,
    atomic_write_json, atomic_write_text, load_raster, image_stats,
    find_axis_lines, find_ticks, find_scale_bar, validate_evidence_map,
    new_evidence_map,
)

# 单文件大小上限（超过即跳过并记录 degradation）
MAX_FILE_BYTES = 2 * 1024 * 1024

PDF_MAGIC = b"%PDF-"


def log(msg: str) -> None:
    sys.stderr.write(f"[main] {msg}\n")


# ---------------------------------------------------------------------------
# 输入发现
# ---------------------------------------------------------------------------

def sniff_file(path: str) -> str:
    """按魔数识别文件类别。"""
    try:
        with open(path, "rb") as fh:
            head = fh.read(16)
    except OSError:
        return "unreadable"
    if head.startswith(PNG_MAGIC):
        return "image"
    if head.startswith(JPEG_MAGIC):
        return "image"
    if head.startswith(PDF_MAGIC):
        return "pdf"
    return "text"


def discover_inputs(input_dir: str) -> Dict[str, Any]:
    """递归扫描输入目录，返回发现清单。"""
    found: Dict[str, Any] = {
        "case_json": None, "task_md": None,
        "images": [], "pdfs": [], "tables": [], "other": [],
        "errors": [],
    }
    if not os.path.isdir(input_dir):
        found["errors"].append(f"input dir not found: {input_dir}")
        return found
    for root, _dirs, files in os.walk(input_dir):
        for name in sorted(files):
            full = os.path.join(root, name)
            rel = os.path.relpath(full, input_dir)
            try:
                size = os.path.getsize(full)
            except OSError as exc:
                found["errors"].append(f"{rel}: stat failed {exc}")
                continue
            if size > MAX_FILE_BYTES:
                found["errors"].append(f"{rel}: {size} bytes exceeds {MAX_FILE_BYTES}, skipped")
                continue
            kind = sniff_file(full)
            base = os.path.basename(name).lower()
            if base == "case.json" and found["case_json"] is None:
                found["case_json"] = {"path": full, "rel": rel, "size": size}
            elif base == "task.md" and found["task_md"] is None:
                found["task_md"] = {"path": full, "rel": rel, "size": size}
            elif kind == "image":
                found["images"].append({"path": full, "rel": rel, "size": size})
            elif kind == "pdf":
                found["pdfs"].append({"path": full, "rel": rel, "size": size})
            elif kind == "text" and base.endswith((".csv", ".tsv", ".txt", ".json", ".md")):
                found["tables"].append({"path": full, "rel": rel, "size": size})
            else:
                found["other"].append({"path": full, "rel": rel, "size": size})
    return found


# ---------------------------------------------------------------------------
# case.json 解析与 contract
# ---------------------------------------------------------------------------

def parse_case(case_path: Optional[str]) -> Dict[str, Any]:
    """解析 case.json；坏 JSON 时返回降级结构。"""
    if not case_path or not os.path.isfile(case_path):
        return {"ok": False, "error": "case.json missing"}
    text, err = read_text_file(case_path)
    if err and not text:
        return {"ok": False, "error": err}
    obj, jerr = safe_json_loads(text)
    if jerr is not None:
        return {"ok": False, "error": f"case.json invalid: {jerr}"}
    if not isinstance(obj, dict):
        return {"ok": False, "error": "case.json root is not object"}
    return {"ok": True, "data": obj}


def contract_fields(case_data: Optional[Dict[str, Any]]) -> Dict[str, Any]:
    """提取 output_contract；缺省为 {"answer": None}；未知键原样保留。"""
    if isinstance(case_data, dict):
        contract = case_data.get("output_contract")
        if isinstance(contract, dict) and contract:
            return dict(contract)
    return {"answer": None}


def contract_default(key: str, sample: Any) -> Any:
    """给 contract 字段补缺省值：None 或空容器。"""
    if isinstance(sample, list):
        return []
    if isinstance(sample, dict):
        return {}
    return None


def case_id_of(case_data: Optional[Dict[str, Any]], fallback: str = "unknown") -> str:
    if isinstance(case_data, dict):
        for k in ("case_id", "id", "armiId", "caseId"):
            v = case_data.get(k)
            if isinstance(v, str) and v:
                return v
            if isinstance(v, (int, float)):
                return str(v)
    return fallback


# ---------------------------------------------------------------------------
# 结果骨架
# ---------------------------------------------------------------------------

def timestamp() -> str:
    import datetime
    return datetime.datetime.now(datetime.timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")


def build_skeleton(case_data: Optional[Dict[str, Any]], contract: Dict[str, Any],
                   case_ok: bool, case_error: Optional[str]) -> Dict[str, Any]:
    """构建 result.json 骨架（先 partial，字段齐全，之后增量填充）。"""
    case_id = case_id_of(case_data)
    fields: Dict[str, Any] = {}
    for key in contract:
        fields[key] = contract_default(key, contract[key])
    status = "input_error" if not case_ok else "partial"
    result = {
        "case_id": case_id,
        "status": status,
    }
    result.update(fields)
    result.update({
        "sources": [],
        "evidence_map": new_evidence_map(),
        "uncertainty": {
            "not_reported": [], "conflicts": [], "low_confidence": [],
        },
        "pending_human": [],
        "errors": [] if case_ok else [case_error or "case.json unavailable"],
        "degradations": [],
        "limitations": [],
        "runtime": {
            "start": timestamp(),
            "python": sys.version.split()[0],
            "command": " ".join(sys.argv),
        },
        "change_log": [],
        "artifacts": {},
    })
    result["change_log"].append({
        "ts": timestamp(), "event": "skeleton_written",
        "detail": "partial result skeleton; contract fields nulled",
    })
    return result


# ---------------------------------------------------------------------------
# 图像与表格登记
# ---------------------------------------------------------------------------

def analyze_images(images: List[Dict[str, Any]]) -> Dict[str, Any]:
    """对每张图做像素级候选分析；全部标注 heuristic。"""
    out: Dict[str, Any] = {"images": [], "errors": []}
    for img in images:
        entry = dict(img)
        try:
            ras, fmt = load_raster(img["path"])
            stats = image_stats(ras)
            axes = find_axis_lines(ras)
            ticks = []
            for ax in axes[:4]:
                ts = find_ticks(ras, ax)
                if ts:
                    ticks.append({"axis": ax, "count": len(ts), "ticks": ts[:24]})
            scalebars = find_scale_bar(ras)
            entry.update({
                "format": fmt,
                "width": stats["width"], "height": stats["height"],
                "color_mode": stats.get("color_mode"),
                "mean_luminance": stats.get("mean_luminance"),
                "axis_candidates": axes[:12],
                "tick_candidates": ticks,
                "scalebar_candidates": scalebars,
                "analysis": "heuristic-only; visual/OCR read is authoritative",
            })
        except Exception as exc:
            entry.update({"error": f"{exc.__class__.__name__}: {exc}"})
            out["errors"].append({"rel": img["rel"], "error": str(exc)})
        out["images"].append(entry)
    return out


def register_tables(tables: List[Dict[str, Any]]) -> Dict[str, Any]:
    """登记表格文件（文本/CSV 读取；PDF 内表格由 pdf-text-tool 另行提取）。"""
    out: Dict[str, Any] = {"tables": [], "errors": []}
    for tb in tables:
        entry = dict(tb)
        text, err = read_text_file(tb["path"])
        entry["preview"] = text[:2000] if text else None
        if err:
            entry["error"] = err
            out["errors"].append({"rel": tb["rel"], "error": err})
        out["tables"].append(entry)
    return out


# ---------------------------------------------------------------------------
# 主流程
# ---------------------------------------------------------------------------

def run(args: argparse.Namespace) -> int:
    start = time.time()
    os.makedirs(args.output, exist_ok=True)
    os.makedirs(args.work, exist_ok=True)

    found = discover_inputs(args.input)
    case = parse_case(found["case_json"]["path"] if found["case_json"] else None)
    case_data = case.get("data") if case.get("ok") else None
    contract = contract_fields(case_data)
    skeleton = build_skeleton(case_data, contract, case.get("ok"), case.get("error"))

    # 立即落盘骨架（阶段 0：先 partial，异常只做增量标注）
    atomic_write_json(os.path.join(args.output, "result.json"), skeleton)
    log(f"skeleton written: {os.path.join(args.output, 'result.json')}")

    # 阶段 1：确定性图像/表格分析
    img_report = analyze_images(found["images"])
    tbl_report = register_tables(found["tables"])
    # sources = 材料来源登记；quote 取逐字文件名作为材料标识，
    # 逐条结论的逐字引文在 evidence_map.claims 中回填。
    skeleton["sources"] = [{
        "locator": f"input:{img['rel']}", "quote": img["rel"],
        "type": "image_registration", "page": None,
    } for img in found["images"]]
    skeleton["sources"] += [{
        "locator": f"input:{tb['rel']}", "quote": tb["rel"],
        "type": "table_file_registration", "page": None,
    } for tb in found["tables"]]

    structure = {
        "case_id": skeleton["case_id"],
        "input_dir": args.input,
        "discovered": {
            "case_json": found["case_json"]["rel"] if found["case_json"] else None,
            "task_md": found["task_md"]["rel"] if found["task_md"] else None,
            "image_count": len(found["images"]),
            "pdf_count": len(found["pdfs"]),
            "table_file_count": len(found["tables"]),
        },
        "images": img_report["images"],
        "tables": tbl_report["tables"],
        "discovery_errors": found["errors"] + img_report["errors"] + tbl_report["errors"],
    }
    atomic_write_json(os.path.join(args.output, "chart_structure.json"), structure)

    manifest = {
        "input_dir": args.input, "output_dir": args.output, "work_dir": args.work,
        "case_id": skeleton["case_id"],
        "images": found["images"], "pdfs": found["pdfs"], "tables": found["tables"],
    }
    atomic_write_json(os.path.join(args.work, "manifest.json"), manifest)

    # 缺材料诚实降级
    if not found["images"] and not found["pdfs"] and not found["tables"]:
        skeleton["status"] = "insufficient_evidence"
        skeleton["uncertainty"]["not_reported"].append(
            "no image/pdf/table material found under /input")
        skeleton["limitations"].append("no_material")
    elif not found["images"]:
        skeleton["status"] = "partial"
        skeleton["uncertainty"]["not_reported"].append(
            "no raster image found; only table/pdf material present")

    skeleton["runtime"]["seconds"] = round(time.time() - start, 2)
    skeleton["artifacts"] = {
        "result": "result.json",
        "structure": "chart_structure.json",
        "manifest": os.path.join(args.work, "manifest.json"),
    }
    skeleton["change_log"].append({
        "ts": timestamp(), "event": "structure_written",
        "detail": f"{len(found['images'])} image(s), {len(found['tables'])} table file(s) registered",
    })
    atomic_write_json(os.path.join(args.output, "result.json"), skeleton)

    report = build_report(skeleton, structure)
    atomic_write_text(os.path.join(args.output, "report.md"), report)

    log(f"status={skeleton['status']} images={len(found['images'])} tables={len(found['tables'])}")
    return 0


def build_report(result: Dict[str, Any], structure: Dict[str, Any]) -> str:
    lines = ["# 科研图表解析报告（骨架）", ""]
    lines.append(f"- case_id: `{result.get('case_id')}`")
    lines.append(f"- status: `{result.get('status')}`")
    lines.append(f"- 图像数量: {structure['discovered']['image_count']}")
    lines.append(f"- 表格文件数量: {structure['discovered']['table_file_count']}")
    lines.append("")
    lines.append("## 待办（增量改进阶段填写）")
    lines.append("")
    lines.append("- [ ] 逐图完成视觉读图：坐标轴类型/单位/刻度/图例/系列/数据点/误差线/显著性标记/比例尺/子图编号")
    lines.append("- [ ] 逐条结论回填 evidence_map（locator + 逐字 quote）")
    lines.append("- [ ] 回填 output_contract 全部字段")
    lines.append("- [ ] 未报告/冲突/低置信项写入 uncertainty")
    lines.append("")
    lines.append("本文件为确定性骨架输出，不包含任何编造的数值结论。")
    return "\n".join(lines) + "\n"


# ---------------------------------------------------------------------------
# 校验模式
# ---------------------------------------------------------------------------

def verify(args: argparse.Namespace) -> int:
    problems: List[str] = []
    result_path = os.path.join(args.output, "result.json")
    if not os.path.isfile(result_path):
        print(f"FAIL: {result_path} missing")
        return 1
    obj, jerr = safe_json_loads(read_text_file(result_path)[0])
    if jerr is not None:
        print(f"FAIL: result.json invalid JSON: {jerr}")
        return 1
    if not isinstance(obj, dict):
        print("FAIL: result.json root not object")
        return 1
    for key in ("case_id", "status", "sources", "uncertainty", "change_log"):
        if key not in obj:
            problems.append(f"result.json missing top-level field '{key}'")
    if obj.get("status") not in STATUS_VALUES:
        problems.append(f"status not in {STATUS_VALUES}")
    # contract 字段回填检查
    case = parse_case(found_json(args.input))
    contract = contract_fields(case.get("data") if case.get("ok") else None)
    for key in contract:
        if key not in obj:
            problems.append(f"contract field '{key}' missing from result.json")
    # evidence_map 校验
    em_problems = validate_evidence_map(obj.get("evidence_map", {}))
    problems.extend(em_problems)
    if problems:
        for p in problems:
            print(f"FAIL: {p}")
        return 1
    print("PASS: result.json contract, evidence_map and required fields valid")
    return 0


def found_json(input_dir: str) -> Optional[str]:
    f = discover_inputs(input_dir)
    return f["case_json"]["path"] if f["case_json"] else None


def main(argv: Optional[List[str]] = None) -> int:
    parser = argparse.ArgumentParser(
        description="科研图表解析 Skill 入口（标准库）")
    parser.add_argument("--input", default="/input")
    parser.add_argument("--output", default="/app/output")
    parser.add_argument("--work", default="/app/work")
    parser.add_argument("--verify", action="store_true",
                        help="校验 result.json 契约与 evidence_map，非 0 退出码表示有缺口")
    args = parser.parse_args(argv)
    try:
        if args.verify:
            return verify(args)
        return run(args)
    except Exception as exc:  # 兜底：任何异常都不留空产物
        traceback.print_exc(file=sys.stderr)
        try:
            os.makedirs(args.output, exist_ok=True)
            minimal = {
                "case_id": "unknown", "status": "input_error",
                "errors": [f"unhandled: {exc.__class__.__name__}: {exc}"],
                "limitations": ["unhandled_exception"],
                "sources": [], "uncertainty": {"not_reported": [], "conflicts": [], "low_confidence": []},
                "pending_human": [], "change_log": [{"ts": timestamp(), "event": "crash_guard"}],
                "runtime": {"seconds": 0},
            }
            atomic_write_json(os.path.join(args.output, "result.json"), minimal)
        except Exception:
            pass
        return 2


if __name__ == "__main__":
    sys.exit(main())
