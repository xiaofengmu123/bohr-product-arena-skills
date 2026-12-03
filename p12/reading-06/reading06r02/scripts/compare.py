#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""compare.py — 结果比较与差异归因：把论文值与复现值按事前容差对齐并判定。

输入 JSON 数组（每行一个指标）。字段：
  id            必需，指标标识
  metric        可选，指标名（缺省用 id）
  paper_value   论文声明值（数值或 null）
  repro_value   复现值（数值或 null）
  unit          可选，单位
  tolerance_abs 绝对容差（数值或 null）
  tolerance_rel 相对容差（数值或 null，按 |paper_value| 计算）
  locator       证据定位（页码/区块/表格/日志行）
  quote         逐字原文
  basis         取值依据: paper_stated | code_inferred | self_set | log

判定：within_tolerance / outside_tolerance / tolerance_unspecified /
      paper_unreported / not_reproduced / unreported / incomparable。

用法：
    python3 -B scripts/compare.py --spec /app/work/compare_spec.json --output /app/work/compare_result.json
    python3 -B scripts/compare.py --init /app/work/compare_spec.json
"""
import argparse
import json
import sys
from pathlib import Path

BASIS_ENUM = ("paper_stated", "code_inferred", "self_set", "log", "other")
VERDICT_LABEL = {
    "within_tolerance": "容差内",
    "outside_tolerance": "超出容差",
    "tolerance_unspecified": "未声明容差",
    "paper_unreported": "论文未报告",
    "not_reproduced": "未复现",
    "unreported": "双方均未报告",
    "incomparable": "不可比较",
}


def _num(value):
    if value is None or value == "":
        return None
    try:
        return float(value)
    except (TypeError, ValueError):
        return None


def classify(row):
    paper = _num(row.get("paper_value"))
    repro = _num(row.get("repro_value"))
    if paper is None and repro is None:
        return "unreported", None
    if paper is None:
        return "paper_unreported", None
    if repro is None:
        return "not_reproduced", None

    diff = repro - paper
    abs_err = abs(diff)
    rel_err = abs_err / abs(paper) if paper != 0 else None

    tol_abs = _num(row.get("tolerance_abs"))
    tol_rel = _num(row.get("tolerance_rel"))
    allowed = None
    if tol_abs is not None:
        allowed = tol_abs
    if tol_rel is not None and paper != 0:
        rel_bound = tol_rel * abs(paper)
        allowed = rel_bound if allowed is None else max(allowed, rel_bound)

    if allowed is None:
        verdict = "tolerance_unspecified"
    elif abs_err <= allowed:
        verdict = "within_tolerance"
    else:
        verdict = "outside_tolerance"

    metrics = {
        "diff": diff,
        "abs_err": abs_err,
        "rel_err": rel_err,
        "tolerance_allowed": allowed,
    }
    return verdict, metrics


def suggest_attribution(verdict, basis):
    if verdict == "within_tolerance":
        return "numerical_fluctuation_within_tolerance"
    if verdict == "outside_tolerance":
        return "methodical_difference_or_unmatched_setting"
    if verdict == "tolerance_unspecified":
        return "tolerance_not_declared_ahead_of_run"
    if verdict == "not_reproduced":
        return "repro_value_missing_or_run_failed"
    if verdict == "paper_unreported":
        return "paper_does_not_report_this_value"
    return "no_comparable_evidence"


def process(spec):
    if not isinstance(spec, list):
        raise ValueError("对比规格必须是 JSON 数组")
    rows = []
    counts = {}
    for i, row in enumerate(spec):
        if not isinstance(row, dict):
            raise ValueError("第 %d 行不是对象" % i)
        rid = str(row.get("id") or "row_%d" % i)
        verdict, metrics = classify(row)
        out = {
            "id": rid,
            "metric": str(row.get("metric") or rid),
            "paper_value": _num(row.get("paper_value")),
            "repro_value": _num(row.get("repro_value")),
            "unit": row.get("unit"),
            "basis": row.get("basis") if row.get("basis") in BASIS_ENUM else "other",
            "verdict": verdict,
            "verdict_label": VERDICT_LABEL.get(verdict, verdict),
            "attribution": suggest_attribution(verdict, row.get("basis")),
            "locator": row.get("locator"),
            "quote": row.get("quote"),
        }
        if metrics:
            out.update(metrics)
        rows.append(out)
        counts[verdict] = counts.get(verdict, 0) + 1
    return {"rows": rows, "summary": counts}


def to_markdown(result):
    lines = [
        "| id | metric | paper | repro | verdict | abs_err | rel_err | locator |",
        "|---|---|---|---|---|---|---|---|",
    ]
    for r in result["rows"]:
        def cell(v):
            if v is None:
                return ""
            if isinstance(v, float):
                return ("%.6g" % v)
            return str(v)
        lines.append("| %s | %s | %s | %s | %s | %s | %s | %s |" % (
            cell(r["id"]), cell(r["metric"]), cell(r["paper_value"]),
            cell(r["repro_value"]), r["verdict"], cell(r.get("abs_err")),
            cell(r.get("rel_err")), cell(r["locator"]),
        ))
    return "\n".join(lines) + "\n"


TEMPLATE = [{
    "id": "metric_name",
    "metric": "",
    "paper_value": None,
    "repro_value": None,
    "unit": "",
    "tolerance_abs": None,
    "tolerance_rel": None,
    "locator": "",
    "quote": "",
    "basis": "paper_stated",
}]


def main(argv=None):
    ap = argparse.ArgumentParser(
        description="按事前容差对齐论文值与复现值并判定差异")
    ap.add_argument("--spec", help="对比规格 JSON 路径")
    ap.add_argument("--output", help="结果 JSON 输出路径；缺省输出到 stdout")
    ap.add_argument("--init", action="store_true", help="生成空对比模板")
    ap.add_argument("target", nargs="?", default=None,
                    help="对比规格路径（--init 时为目标模板路径）")
    args = ap.parse_args(argv)
    spec_path = args.spec or args.target

    if args.init:
        if not spec_path:
            print("--init 需要提供模板路径（--spec 或位置参数）", file=sys.stderr)
            return 2
        p = Path(spec_path)
        p.parent.mkdir(parents=True, exist_ok=True)
        p.write_text(json.dumps(TEMPLATE, ensure_ascii=False, indent=2) + "\n",
                     encoding="utf-8")
        print("template written:", p)
        return 0

    if not spec_path:
        print("需要提供对比规格 JSON 路径（--spec 或位置参数）", file=sys.stderr)
        return 2
    text = Path(spec_path).read_text(encoding="utf-8-sig")
    try:
        spec = json.loads(text)
    except ValueError as exc:
        print("bad spec JSON:", type(exc).__name__, file=sys.stderr)
        return 2
    try:
        result = process(spec)
    except ValueError as exc:
        print("spec error:", exc, file=sys.stderr)
        return 2

    payload = json.dumps(result, ensure_ascii=False, indent=2) + "\n"
    if args.output:
        p = Path(args.output)
        p.parent.mkdir(parents=True, exist_ok=True)
        p.write_text(payload, encoding="utf-8")
        md_path = p.with_suffix(".md")
        md_path.write_text(to_markdown(result), encoding="utf-8")
        print("compare written:", p, "and", md_path)
        print("summary:", json.dumps(result["summary"], ensure_ascii=False))
    else:
        print(payload, end="")
    return 0


if __name__ == "__main__":
    sys.exit(main())
