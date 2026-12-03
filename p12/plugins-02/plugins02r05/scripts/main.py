#!/usr/bin/env python3
"""research-collab-reconcile: entry point.

Discovers collaboration materials under /input, routes to the matching
scenario (literature screening or figure linkage), writes editable
artifacts and a result.json to /app/output. Standard library only.

Usage:
    python -B scripts/main.py [--input DIR] [--output DIR] [--work DIR]
"""

import argparse
import csv
import io
import json
import os
import sys
import time

# Ensure sibling modules importable whether run as `python scripts/main.py`
# or `python main.py` from inside scripts/.
_here = os.path.dirname(os.path.abspath(__file__))
if _here not in sys.path:
    sys.path.insert(0, _here)

import reconcile  # noqa: E402
import figurelink  # noqa: E402

ALLOWED_STATUS = ("ok", "partial", "insufficient_evidence", "input_error")
MATERIAL_EXTS = (".csv", ".tsv", ".json", ".md", ".txt")
MAX_FILES = 200


def _as_text(value):
    if value is None:
        return ""
    if isinstance(value, (dict, list)):
        return json.dumps(value, ensure_ascii=False)
    return str(value).strip()


def discover_files(input_dir):
    """Return sorted list of material files under input_dir (never raises)."""
    found = []
    for root, _dirs, files in os.walk(input_dir):
        for name in files:
            if name.lower().endswith(MATERIAL_EXTS) and name.lower() != "case.json":
                found.append(os.path.join(root, name))
        if len(found) >= MAX_FILES:
            break
    return sorted(found)


def load_case(input_dir):
    """Load case.json tolerantly; return (data, case_id, error)."""
    path = os.path.join(input_dir, "case.json")
    if not os.path.isfile(path):
        return {}, "unknown", "case.json 缺失"
    try:
        size = os.path.getsize(path)
        if size > 2 * 1024 * 1024:
            return {}, "unknown", "case.json 超 2MB，跳过"
        with open(path, "r", encoding="utf-8-sig") as fh:
            text = fh.read()
    except (OSError, UnicodeDecodeError) as exc:
        return {}, "unknown", "case.json 读取失败: %s" % exc
    try:
        data = json.loads(text)
    except json.JSONDecodeError as exc:
        return {}, "unknown", "case.json 不是合法 JSON: %s" % exc
    if not isinstance(data, dict):
        return {}, "unknown", "case.json 顶层不是对象"
    case_id = _as_text(data.get("case_id") or data.get("id") or "unknown")
    if case_id == "unknown" and os.path.basename(input_dir):
        case_id = os.path.basename(input_dir.rstrip("/\\"))
    return data, case_id, None


def infer_scenario(case_data, screener_records, figure_records):
    declared = _as_text(case_data.get("scenario") or case_data.get("type") or "")
    d = declared.strip().lower()
    if "figure" in d or "image" in d or "图" in d or "panel" in d:
        return "figure_verification"
    if "screen" in d or "review" in d or "筛选" in d or "merge" in d or "reconcile" in d:
        return "literature_reconciliation"
    if reconcile.detect(screener_records):
        return "literature_reconciliation"
    if figurelink.detect(figure_records):
        return "figure_verification"
    return "unknown"


def _read_task(input_dir):
    path = os.path.join(input_dir, "task.md")
    if os.path.isfile(path):
        try:
            with open(path, "r", encoding="utf-8-sig") as fh:
                return fh.read()
        except (OSError, UnicodeDecodeError):
            return ""
    return ""


def build_evidence_screening(merged):
    """Evidence map for scenario A: disagreement reasons with locator+quote."""
    ev = []
    for row in merged["disagreements"]:
        for item in row.get("reasons", []):
            ev.append({
                "claim": "文献 %s 存在筛选分歧" % row["record_id"],
                "locator": item["locator"],
                "quote": item["reason"] or "(无理由，仅判断 %s)" % item["decision"],
            })
    return ev


def build_evidence_figure(checked):
    ev = []
    for c in checked:
        ev.append({
            "claim": "配图 %s 的原图/裁剪标注" % c["panel"],
            "locator": c["locator"],
            "quote": "source=%s; crop=%s" % (c["source"] or "(缺)", c["crop"] or "(缺)"),
        })
    return ev


def write_md_merge(output_dir, merged):
    path = os.path.join(output_dir, "merge_report.md")
    lines = ["# 文献筛选合并报告", "",
             "## 汇总", ""]
    for key, val in merged["counts"].items():
        lines.append("- %s: %s" % (key, val))
    lines += ["", "## 分歧条目（需双方讨论）", ""]
    if merged["disagreements"]:
        lines.append("| 文献编号 | 成员A判断 | 成员A理由 | 成员B判断 | 成员B理由 |")
        lines.append("| --- | --- | --- | --- | --- |")
        for row in merged["disagreements"]:
            reasons = {it["screener"]: it for it in row.get("reasons", [])}
            keys = list(reasons.keys())
            a = reasons.get(keys[0], {}) if keys else {}
            b = reasons.get(keys[1], {}) if len(keys) > 1 else {}
            lines.append("| %s | %s | %s | %s | %s |" % (
                row["record_id"],
                a.get("decision", ""), a.get("reason", ""),
                b.get("decision", ""), b.get("reason", "")))
    else:
        lines.append("（无分歧）")
    lines += ["", "## 全部条目", ""]
    lines.append("| 文献编号 | 最终判断 | 状态 |")
    lines.append("| --- | --- | --- |")
    for row in merged["merged"]:
        lines.append("| %s | %s | %s |" % (row["record_id"], row["final_decision"], row["status"]))
    with open(path, "w", encoding="utf-8") as fh:
        fh.write("\n".join(lines) + "\n")
    return path


def write_csv_disagreements(output_dir, merged):
    path = os.path.join(output_dir, "disagreements.csv")
    with open(path, "w", encoding="utf-8-sig", newline="") as fh:
        writer = csv.writer(fh)
        writer.writerow(["record_id", "screener", "decision", "reason", "locator"])
        for row in merged["disagreements"]:
            for item in row.get("reasons", []):
                writer.writerow([row["record_id"], item["screener"], item["decision"],
                                 item["reason"], item["locator"]])
    return path


def write_md_figure(output_dir, verified):
    path = os.path.join(output_dir, "figure_check.md")
    lines = ["# 配图溯源核对表", "", "## 汇总", ""]
    for key, val in verified["counts"].items():
        lines.append("- %s: %s" % (key, val))
    lines += ["", "## 逐图核对", ""]
    lines.append("| 配图 | 原图 | 裁剪区域 | 状态 | 问题 |")
    lines.append("| --- | --- | --- | --- | --- |")
    for c in verified["checked"]:
        lines.append("| %s | %s | %s | %s | %s |" % (
            c["panel"], c["source"] or "(缺)", c["crop"] or "(缺)",
            c["status"], "; ".join(c["problems"])))
    with open(path, "w", encoding="utf-8") as fh:
        fh.write("\n".join(lines) + "\n")
    return path


def write_json(path, payload):
    with open(path, "w", encoding="utf-8") as fh:
        json.dump(payload, fh, ensure_ascii=False, indent=2)
    return path


def fill_output_contract(result, case_data):
    """Passthrough any output_contract keys declared in case.json."""
    contract = case_data.get("output_contract")
    if not isinstance(contract, dict):
        return
    for key, value in contract.items():
        if key not in result:
            result[key] = None if value is None else ([] if isinstance(value, list) else None)
    result["_output_contract_keys"] = sorted(contract.keys())


def main(argv=None):
    started = time.time()
    parser = argparse.ArgumentParser(
        description="科研协作插件：合并筛选结果或核对配图溯源")
    parser.add_argument("--input", default="/input", help="输入目录")
    parser.add_argument("--output", default="/app/output", help="输出目录")
    parser.add_argument("--work", default="/app/work", help="临时工作目录")
    args = parser.parse_args(argv)

    os.makedirs(args.output, exist_ok=True)
    os.makedirs(args.work, exist_ok=True)

    change_log = []
    errors, degradations, uncertainty, pending_human = [], [], [], []
    sources, evidence_map, artifacts = [], [], []
    summary = {}

    case_data, case_id, case_err = load_case(args.input)
    if case_err:
        errors.append(case_err)
    change_log.append("读取 case.json，case_id=%s" % case_id)

    files = discover_files(args.input)
    if os.path.isfile(os.path.join(args.input, "case.json")) and \
            os.path.join(args.input, "case.json") not in files:
        files = [os.path.join(args.input, "case.json")] + files

    screener_records, figure_records = [], []
    screener_metas, figure_metas = [], []
    for path in files:
        base = os.path.basename(path).lower()
        if base == "case.json":
            continue
        screener_rec, screener_meta = reconcile.parse_records_file(path)
        figure_rec, figure_meta = figurelink.parse_records_file(path)
        if screener_meta.get("error"):
            degradations.append("%s: %s" % (base, screener_meta["error"]))
        if figure_meta.get("error"):
            degradations.append("%s: %s" % (base, figure_meta["error"]))
        if screener_rec:
            screener_records.extend(screener_rec)
            screener_metas.append(screener_meta)
            sources.append({"file": path, "role": screener_meta.get("role", "screener"),
                            "records": screener_meta["records"]})
        if figure_rec and not reconcile.detect(screener_rec):
            figure_records.extend(figure_rec)
            figure_metas.append(figure_meta)
            sources.append({"file": path, "role": "figure_link",
                            "records": figure_meta["records"]})

    change_log.append("发现 %d 个材料文件，解析出筛选记录 %d 条、配图记录 %d 条"
                      % (len(files), len(screener_records), len(figure_records)))

    scenario = infer_scenario(case_data, screener_records, figure_records)

    # Declared materials in case.json (fallback roles).
    declared_materials = case_data.get("materials")
    if isinstance(declared_materials, list):
        for item in declared_materials:
            if isinstance(item, dict):
                sources.append({"file": item.get("path"), "role": item.get("role", "unknown"),
                                "declared": True})

    if scenario == "literature_reconciliation" and screener_records:
        merged = reconcile.reconcile(screener_records, screener_metas)
        summary = dict(merged["counts"])
        summary["scenario"] = "literature_reconciliation"
        md_path = write_md_merge(args.output, merged)
        csv_path = write_csv_disagreements(args.output, merged)
        json_path = write_json(os.path.join(args.output, "merge.json"),
                               {"counts": merged["counts"], "merged": merged["merged"]})
        artifacts = ["merge_report.md", "disagreements.csv", "merge.json"]
        evidence_map = build_evidence_screening(merged)
        change_log.append("执行文献筛选合并：%s" % ", ".join(
            "%s=%s" % (k, v) for k, v in merged["counts"].items()))
        if merged["counts"]["single"]:
            pending_human.append("有 %d 条记录仅一方筛选，需另一方补筛"
                                 % merged["counts"]["single"])
        if merged["counts"]["disagreements"]:
            pending_human.append("有 %d 条分歧需双方讨论后定最终决定"
                                 % merged["counts"]["disagreements"])
        if not merged["counts"]["disagreements"] and not merged["counts"]["single"]:
            status = "ok"
        elif merged["counts"]["disagreements"]:
            status = "ok"  # disagreement listing is the deliverable
        else:
            status = "partial"
        task_text = _read_task(args.input)
        uncertainty.append("理由为成员原文转述，未做语义合并" if not task_text else
                           "理由为成员原文转述，未做语义合并")

    elif scenario == "figure_verification" and figure_records:
        verified = figurelink.verify(figure_records, figure_metas, args.input)
        summary = dict(verified["counts"])
        summary["scenario"] = "figure_verification"
        md_path = write_md_figure(args.output, verified)
        json_path = write_json(os.path.join(args.output, "figure_check.json"),
                               {"counts": verified["counts"], "checked": verified["checked"]})
        artifacts = ["figure_check.md", "figure_check.json"]
        evidence_map = build_evidence_figure(verified["checked"])
        change_log.append("执行配图溯源核对：%s" % ", ".join(
            "%s=%s" % (k, v) for k, v in verified["counts"].items()))
        if verified["counts"]["missing_source"] or verified["counts"]["missing_file"]:
            pending_human.append("有配图未标注原图或原图文件缺失，需制图者补充")
        if verified["counts"]["missing_crop"]:
            pending_human.append("有配图未标注裁剪区域，需制图者补充")
        status = "ok" if not pending_human else "partial"

    else:
        scenario = "unknown"
        status = "insufficient_evidence"
        summary = {"scenario": "unknown", "records": 0}
        pending_human.append("未识别到可合并的筛选记录或可核对的配图记录，请确认材料文件")
        uncertainty.append("材料缺失或格式无法识别")
        change_log.append("无可用交接材料，输出 insufficient_evidence")

    result = {
        "case_id": case_id,
        "status": status,
        "scenario": scenario,
        "summary": summary,
        "artifacts": artifacts,
        "evidence_map": evidence_map,
        "sources": sources,
        "uncertainty": uncertainty,
        "change_log": change_log,
        "errors": errors,
        "degradations": degradations,
        "pending_human": pending_human,
        "runtime": {
            "seconds": round(time.time() - started, 3),
            "python": sys.version.split()[0],
        },
    }
    fill_output_contract(result, case_data)

    result_path = write_json(os.path.join(args.output, "result.json"), result)
    print(json.dumps({"case_id": case_id, "status": status, "scenario": scenario,
                      "result": result_path, "artifacts": artifacts},
                     ensure_ascii=False))
    return 0


if __name__ == "__main__":
    sys.exit(main())
