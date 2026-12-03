#!/usr/bin/env python3
"""Merge two reviewers' literature-screening decisions and list disagreements.

Standard-library only. Accepts CSV or Markdown tables.

Usage:
    python3 scripts/merge_screen.py --combined screen.csv --output-dir /app/output
    python3 scripts/merge_screen.py --a reviewer_a.csv --b reviewer_b.md --output-dir /app/output

Recognized columns (case-insensitive; Chinese aliases accepted):
    id        : id, article_id, no, 编号, 文献编号
    title     : title, 标题, 题名
    abstract  : abstract, 摘要
    decision_a: decision_a, include_a, decision1, 甲, 审稿人a, 筛选a
    decision_b: decision_b, include_b, decision2, 乙, 审稿人b, 筛选b
    reason_a  : reason_a, reason1, 甲理由, 理由a, note_a
    reason_b  : reason_b, reason2, 乙理由, 理由b, note_b
"""
from __future__ import annotations

import argparse
import csv
import io
import json
import re
import sys
from pathlib import Path

COLUMN_ALIASES = {
    "id": ["id", "article_id", "articleid", "no", "编号", "文献编号", "文献号"],
    "title": ["title", "标题", "题名"],
    "abstract": ["abstract", "摘要", "abstracts"],
    "decision_a": ["decision_a", "decisiona", "include_a", "includea", "decision1", "甲", "审稿人a", "筛选a", "判断a"],
    "decision_b": ["decision_b", "decisionb", "include_b", "includeb", "decision2", "乙", "审稿人b", "筛选b", "判断b"],
    "reason_a": ["reason_a", "reasona", "reason1", "甲理由", "理由a", "note_a", "说明a"],
    "reason_b": ["reason_b", "reasonb", "reason2", "乙理由", "理由b", "note_b", "说明b"],
    "decision": ["decision", "判定", "判断", "筛选结果"],
    "reason": ["reason", "理由", "说明", "note"],
}

INCLUDE_TOKENS = {"include", "includes", "included", "留", "保留", "入选", "是", "yes", "y", "1", "in", "accept", "纳入"}
EXCLUDE_TOKENS = {"exclude", "excludes", "excluded", "排除", "剔除", "否", "no", "n", "0", "out", "reject", "不纳入"}
UNCERTAIN_TOKENS = {"uncertain", "maybe", "待定", "不确定", "?", "？", "discuss", "讨论"}


def read_text(path: Path) -> str:
    raw = path.read_bytes()
    for enc in ("utf-8-sig", "utf-8", "latin-1"):
        try:
            return raw.decode(enc)
        except UnicodeDecodeError:
            continue
    return raw.decode("utf-8", errors="replace")


def normalize_decision(value: str | None) -> str:
    if value is None:
        return ""
    v = str(value).strip().lower()
    if not v:
        return ""
    if v in INCLUDE_TOKENS:
        return "include"
    if v in EXCLUDE_TOKENS:
        return "exclude"
    if v in UNCERTAIN_TOKENS:
        return "uncertain"
    # Substring match for combined Chinese phrases like "建议保留".
    for tok in ("保留", "纳入", "入选"):
        if tok in v:
            return "include"
    for tok in ("排除", "剔除", "不纳入"):
        if tok in v:
            return "exclude"
    for tok in ("待定", "不确定", "讨论"):
        if tok in v:
            return "uncertain"
    return "unknown:" + v


def map_columns(header: list[str]) -> dict[str, int]:
    mapping: dict[str, int] = {}
    for idx, name in enumerate(header):
        norm = re.sub(r"[\s*_\-：:]", "", str(name)).lower()
        for key, aliases in COLUMN_ALIASES.items():
            if key in mapping:
                continue
            if norm in {re.sub(r"[\s*_\-：:]", "", a).lower() for a in aliases}:
                mapping[key] = idx
    return mapping


def parse_csv(path: Path) -> list[dict]:
    text = read_text(path)
    reader = csv.reader(io.StringIO(text))
    rows = [r for r in reader if any(c.strip() for c in r)]
    if not rows:
        return []
    header = [c.strip() for c in rows[0]]
    mapping = map_columns(header)
    records = []
    for r in rows[1:]:
        rec = {}
        for key, idx in mapping.items():
            rec[key] = r[idx].strip() if idx < len(r) else ""
        records.append(rec)
    return records


def parse_markdown(path: Path) -> list[dict]:
    text = read_text(path)
    lines = text.splitlines()
    # Locate a table: header line with pipes, then a separator line of dashes.
    for i, line in enumerate(lines):
        if "|" not in line:
            continue
        if i + 1 >= len(lines):
            continue
        sep = lines[i + 1]
        if not re.fullmatch(r"[\s|:\-]+", sep):
            continue
        if "-" not in sep:
            continue
        header = [c.strip() for c in line.strip().strip("|").split("|")]
        mapping = map_columns(header)
        records = []
        for data_line in lines[i + 2:]:
            if "|" not in data_line:
                break
            cells = [c.strip() for c in data_line.strip().strip("|").split("|")]
            rec = {}
            for key, idx in mapping.items():
                rec[key] = cells[idx].strip() if idx < len(cells) else ""
            if rec.get("id"):
                records.append(rec)
        return records
    return []


def load_records(path: Path) -> list[dict]:
    if path.suffix.lower() == ".md":
        return parse_markdown(path)
    return parse_csv(path)


def extract_decision(rec: dict, key: str) -> str:
    val = rec.get(key, "")
    return normalize_decision(val)


def build_combined(a_recs: list[dict], b_recs: list[dict], combined_recs: list[dict] | None) -> list[dict]:
    rows: dict[str, dict] = {}

    def put(rec: dict, side: str):
        rid = (rec.get("id") or "").strip()
        if not rid:
            return
        row = rows.setdefault(rid, {"id": rid})
        row.setdefault("title", rec.get("title", ""))
        row.setdefault("abstract", rec.get("abstract", ""))
        row[f"decision_{side}"] = rec.get(f"decision_{side}") or rec.get("decision", "")
        row[f"reason_{side}"] = rec.get(f"reason_{side}") or rec.get("reason", "")

    if combined_recs is not None:
        for rec in combined_recs:
            rid = (rec.get("id") or "").strip()
            if not rid:
                continue
            row = rows.setdefault(rid, {"id": rid})
            for k in ("title", "abstract", "decision_a", "decision_b", "reason_a", "reason_b"):
                if k not in row and rec.get(k):
                    row[k] = rec[k]
    else:
        for rec in a_recs:
            put(rec, "a")
        for rec in b_recs:
            put(rec, "b")
    return list(rows.values())


def merge(rows: list[dict]) -> dict:
    agreements = []
    disagreements = []
    uncertain = []
    for row in rows:
        da = normalize_decision(row.get("decision_a"))
        db = normalize_decision(row.get("decision_b"))
        if not da and not db:
            continue
        entry = {
            "id": row.get("id", ""),
            "title": row.get("title", ""),
            "abstract": row.get("abstract", ""),
            "decision_a": da, "reason_a": row.get("reason_a", ""),
            "decision_b": db, "reason_b": row.get("reason_b", ""),
        }
        if "unknown" in da or "unknown" in db:
            uncertain.append(entry)
        elif da == db:
            entry["agreement"] = "agree"
            agreements.append(entry)
        else:
            entry["agreement"] = "disagree"
            disagreements.append(entry)
    total = len(agreements) + len(disagreements)
    rate = round(len(agreements) / total, 4) if total else None
    return {
        "total": total,
        "agreement": len(agreements),
        "disagreement": len(disagreements),
        "agreement_rate": rate,
        "agreements": agreements,
        "disagreements": disagreements,
        "uncertain": uncertain,
        "rows": rows,
    }


def write_outputs(summary: dict, out_dir: Path) -> None:
    out_dir.mkdir(parents=True, exist_ok=True)
    # summary.json
    summary_out = {k: v for k, v in summary.items() if k != "rows"}
    summary_out["disagreement_ids"] = [d["id"] for d in summary_out["disagreements"]]
    (out_dir / "summary.json").write_text(
        json.dumps(summary_out, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")

    # consensus.csv
    fieldnames = ["id", "title", "decision_a", "reason_a", "decision_b", "reason_b",
                  "agreement", "final_decision", "final_note"]
    with (out_dir / "consensus.csv").open("w", newline="", encoding="utf-8-sig") as f:
        w = csv.DictWriter(f, fieldnames=fieldnames, extrasaction="ignore")
        w.writeheader()
        for row in summary["rows"]:
            da = normalize_decision(row.get("decision_a"))
            db = normalize_decision(row.get("decision_b"))
            agree = "agree" if (da == db and da not in ("", "unknown")) else "disagree"
            w.writerow({
                "id": row.get("id", ""), "title": row.get("title", ""),
                "decision_a": da, "reason_a": row.get("reason_a", ""),
                "decision_b": db, "reason_b": row.get("reason_b", ""),
                "agreement": agree, "final_decision": "", "final_note": "",
            })

    # disagreements.md
    lines = ["# 文献筛选分歧清单（需讨论）", "",
             "仅列两位筛选人意见不同的文献。`final_decision` 与 `final_note` 由讨论后回填。", ""]
    for d in summary["disagreements"]:
        lines.append(f"## {d['id']} — {d.get('title', '')}".rstrip())
        lines.append("")
        lines.append("| 项目 | 内容 |")
        lines.append("| --- | --- |")
        lines.append(f"| 甲判定 | {_md(d.get('decision_a'))} |")
        lines.append(f"| 甲理由 | {_md(d.get('reason_a'))} |")
        lines.append(f"| 乙判定 | {_md(d.get('decision_b'))} |")
        lines.append(f"| 乙理由 | {_md(d.get('reason_b'))} |")
        lines.append(f"| 摘要 | {_md(d.get('abstract'))} |")
        lines.append("| 最终决定 | （待讨论） |")
        lines.append("")
    (out_dir / "disagreements.md").write_text("\n".join(lines), encoding="utf-8")


def _md(s: str) -> str:
    return str(s or "").replace("|", "\\|").replace("\n", " ")


def main(argv: list[str] | None = None) -> int:
    p = argparse.ArgumentParser(prog="merge_screen.py", description=__doc__.splitlines()[0])
    p.add_argument("--combined", help="single CSV/MD with both reviewers' columns")
    p.add_argument("--a", help="reviewer A decision file")
    p.add_argument("--b", help="reviewer B decision file")
    p.add_argument("--output-dir", default="/app/output", help="output dir (default /app/output)")
    args = p.parse_args(argv)

    combined = load_records(Path(args.combined)) if args.combined else None
    a_recs = load_records(Path(args.a)) if args.a else []
    b_recs = load_records(Path(args.b)) if args.b else []

    if combined is None and not (a_recs and b_recs):
        print("error: provide --combined, or both --a and --b", file=sys.stderr)
        return 2

    rows = build_combined(a_recs, b_recs, combined)
    if not rows:
        print("error: no records with an id column were parsed", file=sys.stderr)
        return 2

    summary = merge(rows)
    write_outputs(summary, Path(args.output_dir))
    print(json.dumps({
        "action": "merge_screen", "total": summary["total"],
        "agreement": summary["agreement"], "disagreement": summary["disagreement"],
        "agreement_rate": summary["agreement_rate"],
    }, ensure_ascii=False))
    return 0


if __name__ == "__main__":
    sys.exit(main())
