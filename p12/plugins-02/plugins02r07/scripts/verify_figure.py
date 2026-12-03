#!/usr/bin/env python3
"""Cross-check figure-panel-to-source-image crop mappings (PERIKLES/OMERO.figure style).

Standard-library only. Accepts a CSV or JSON mapping file and emits a per-panel
verification sheet plus a summary for a collaborator to check.

CSV columns (case-insensitive): panel, source, x, y, width, height
  - or a single `region` column as "x,y,width,height"
  - optional source_width / source_height for bounds checking
JSON: a list of objects {panel, source, x, y, width, height} (region may be a
  list [x,y,w,h] or a string "x,y,w,h").
"""
from __future__ import annotations

import argparse
import csv
import io
import json
import re
import sys
from pathlib import Path

PANEL_KEYS = ("panel", "figure_panel", "panel_id", "图", "小图", "panel_name")
SOURCE_KEYS = ("source", "source_image", "source_path", "原图", "源图", "source_file")
X_KEYS = ("x", "crop_x", "left")
Y_KEYS = ("y", "crop_y", "top")
W_KEYS = ("width", "w", "crop_w", "crop_width")
H_KEYS = ("height", "h", "crop_h", "crop_height")
REGION_KEYS = ("region", "crop", "crop_region", "裁剪区域", "区域")
SRCW_KEYS = ("source_width", "src_width", "原图宽", "source_w")
SRCH_KEYS = ("source_height", "src_height", "原图高", "source_h")


def read_text(path: Path) -> str:
    raw = path.read_bytes()
    for enc in ("utf-8-sig", "utf-8", "latin-1"):
        try:
            return raw.decode(enc)
        except UnicodeDecodeError:
            continue
    return raw.decode("utf-8", errors="replace")


def _pick(rec: dict, keys: tuple[str, ...]):
    for k in keys:
        if k in rec and str(rec[k]).strip() != "":
            return str(rec[k]).strip()
    return None


def _num(s: str | None) -> float | None:
    if s is None:
        return None
    try:
        return float(str(s).strip())
    except ValueError:
        return None


def parse_region(value: str | list) -> tuple[float, float, float, float] | None:
    if isinstance(value, (list, tuple)):
        parts = [str(v) for v in value]
    else:
        parts = re.split(r"[,x×\s]+", str(value).strip())
    parts = [p for p in parts if p != ""]
    if len(parts) != 4:
        return None
    nums = [_num(p) for p in parts]
    if any(n is None for n in nums):
        return None
    return tuple(nums)  # type: ignore[return-value]


def load_mapping(path: Path) -> list[dict]:
    text = read_text(path)
    if path.suffix.lower() == ".json":
        data = json.loads(text)
        if isinstance(data, dict):
            data = data.get("panels") or data.get("mappings") or data.get("figures") or []
        return [dict(x) for x in data if isinstance(x, dict)]
    # CSV
    reader = csv.DictReader(io.StringIO(text))
    out = []
    for row in reader:
        rec = {}
        for k, v in row.items():
            if k is None:
                continue
            key = str(k).strip()
            rec[key] = (v or "").strip()
            # header may carry BOM; csv module strips it for DictReader keys on utf-8-sig
        out.append(rec)
    return out


def normalize(rec: dict) -> dict:
    panel = _pick(rec, PANEL_KEYS)
    source = _pick(rec, SOURCE_KEYS)
    region_val = _pick(rec, REGION_KEYS)
    if region_val is not None:
        region = parse_region(region_val)
    else:
        x, y, w, h = _pick(rec, X_KEYS), _pick(rec, Y_KEYS), _pick(rec, W_KEYS), _pick(rec, H_KEYS)
        nums = (_num(x), _num(y), _num(w), _num(h))
        region = tuple(nums) if all(n is not None for n in nums) else None
    src_w = _num(_pick(rec, SRCW_KEYS))
    src_h = _num(_pick(rec, SRCH_KEYS))
    return {"panel": panel, "source": source, "region": region, "source_size": (src_w, src_h)}


def check(rec: dict) -> dict:
    status = "ok"
    problems = []
    if not rec.get("source"):
        status = "missing_source"
        problems.append("no source image linked")
    if rec.get("region") is None:
        if status == "ok":
            status = "invalid_region"
        problems.append("crop region missing or not parseable")
    else:
        x, y, w, h = rec["region"]
        if w <= 0 or h <= 0:
            if status == "ok":
                status = "invalid_region"
            problems.append(f"non-positive size ({w}x{h})")
        if x < 0 or y < 0:
            status = "out_of_bounds"
            problems.append(f"negative origin ({x},{y})")
        sw, sh = rec.get("source_size") or (None, None)
        if sw is not None and sh is not None:
            if x + w > sw or y + h > sh:
                status = "out_of_bounds"
                problems.append(f"region ({x},{y},{w},{h}) exceeds source ({sw}x{sh})")
    return {"panel": rec.get("panel"), "source": rec.get("source"),
            "region": list(rec["region"]) if rec.get("region") else None,
            "status": status, "problems": problems}


def write_outputs(results: list[dict], out_dir: Path) -> None:
    out_dir.mkdir(parents=True, exist_ok=True)
    counts: dict[str, int] = {}
    for r in results:
        counts[r["status"]] = counts.get(r["status"], 0) + 1

    summary = {
        "total_panels": len(results),
        "status_counts": counts,
        "ok": counts.get("ok", 0),
        "panels": results,
    }
    (out_dir / "summary.json").write_text(
        json.dumps(summary, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")

    lines = ["# 配图裁剪核对表", "",
             "逐幅小图核对「稿中小图 ↔ 原图裁剪区域」的链接是否完整、是否越界。", ""]
    for r in results:
        icon = "✅" if r["status"] == "ok" else "⚠️"
        region = ", ".join(str(int(n)) if float(n).is_integer() else str(n) for n in r["region"]) if r["region"] else "—"
        lines.append(f"## {icon} {r['panel'] or '(未命名)'} — {r['status']}")
        lines.append("")
        lines.append("| 项目 | 内容 |")
        lines.append("| --- | --- |")
        lines.append(f"| 原图 | {_md(r.get('source'))} |")
        lines.append(f"| 裁剪区域 | {_md(region)} |")
        lines.append(f"| 核对状态 | {r['status']} |")
        lines.append(f"| 问题 | {_md('；'.join(r['problems']) or '无')} |")
        lines.append("| 合作者批注 | （留空） |")
        lines.append("")
    (out_dir / "verification.md").write_text("\n".join(lines), encoding="utf-8")


def _md(s: str) -> str:
    return str(s or "").replace("|", "\\|").replace("\n", " ")


def main(argv: list[str] | None = None) -> int:
    p = argparse.ArgumentParser(prog="verify_figure.py", description=__doc__.splitlines()[0])
    p.add_argument("--mapping", required=True, help="CSV or JSON mapping file")
    p.add_argument("--output-dir", default="/app/output", help="output dir (default /app/output)")
    args = p.parse_args(argv)

    raw = load_mapping(Path(args.mapping))
    if not raw:
        print("error: no mapping rows parsed", file=sys.stderr)
        return 2

    results = []
    seen = {}
    for rec in raw:
        norm = normalize(rec)
        panel = norm.get("panel") or "(未命名)"
        if panel in seen:
            seen[panel] += 1
        else:
            seen[panel] = 1
        r = check(norm)
        results.append(r)

    # Mark duplicates after the fact.
    for r in results:
        panel = r["panel"] or "(未命名)"
        if seen[panel] > 1 and r["status"] == "ok":
            r["status"] = "duplicate_panel"
            r["problems"].append(f"panel '{panel}' appears {seen[panel]} times")

    write_outputs(results, Path(args.output_dir))
    print(json.dumps({"action": "verify_figure", "total": len(results),
                      "ok": sum(1 for r in results if r["status"] == "ok"),
                      "issues": sum(1 for r in results if r["status"] != "ok")}, ensure_ascii=False))
    return 0


if __name__ == "__main__":
    sys.exit(main())
