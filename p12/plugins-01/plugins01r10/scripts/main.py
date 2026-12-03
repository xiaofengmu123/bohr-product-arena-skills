# -*- coding: utf-8 -*-
"""research-evidence-workbench: deterministic pipeline, standard-library-only.

Usage (from the skill root):
    python3 -B scripts/main.py
    python3 -B scripts/main.py --input /input --output /app/output --work /app/work
    python3 -B scripts/main.py --mode finalize

The pipeline writes a legal partial result FIRST, then fills it in. Any later
failure therefore never leaves /app/output without a valid result.json.
"""
import argparse
import json
import re
import sys
import time
import traceback
from datetime import datetime, timezone
from pathlib import Path

import extract

DEFAULT_CONTRACT = {
    "summary": None,
    "key_findings": [],
    "fact_table": [],
    "output_files": [],
}

CASE_ID_PATTERN = None  # lazy
KNOWN_CASE_ID_KEYS = ("case_id", "id", "challenge_id", "task_id")

# Keys whose contract value we know how to fill; anything else stays null/[].
_LISTISH = {"key_findings", "fact_table", "evidence_map", "output_files",
            "sources", "uncertainty", "change_log", "pending_human", "errors",
            "degradations", "materials"}


def now_iso():
    return datetime.now(timezone.utc).astimezone().isoformat(timespec="seconds")


def log(change_log, step, note):
    change_log.append({"step": step, "at": now_iso(), "note": note})


def parse_args():
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument("--input", default="/input")
    p.add_argument("--output", default="/app/output")
    p.add_argument("--work", default="/app/work")
    p.add_argument("--mode", choices=["all", "finalize"], default="all")
    p.add_argument("--limit-facts", type=int, default=500)
    return p.parse_args()


def _read_case(input_dir, errors, degradations):
    """Load /input/case.json; return (case_data, case_id, contract_spec, err)."""
    path = Path(input_dir) / "case.json"
    case_data, err = extract.load_json(path) if path.is_file() else (None, "case.json_missing")
    case_id = "unknown"
    contract = dict(DEFAULT_CONTRACT)
    if err:
        errors.append("case.json: %s" % err)
    if isinstance(case_data, dict):
        for key in KNOWN_CASE_ID_KEYS:
            if isinstance(case_data.get(key), str) and case_data[key].strip():
                case_id = case_data[key].strip()
                break
        if isinstance(case_data.get("output_contract"), dict):
            contract = dict(case_data["output_contract"])
            log_contract = "output_contract found in case.json, keys preserved"
        else:
            log_contract = "no output_contract; using documented default"
    return case_data, case_id, contract, err


def _read_task(input_dir, errors, degradations):
    path = Path(input_dir) / "task.md"
    if not path.is_file():
        errors.append("task.md_missing")
        return ""
    text, err = extract.safe_read_text(path)
    if err:
        degradations.append("task.md: %s" % err)
    return text or ""


def _fallback_case_id(task_text):
    for pat in (r"challenge[-_ ]?id[:：]\s*([A-Za-z0-9_-]+)",
                r"\bchallenge-[a-f0-9]{6,}\b",
                r"#\s*(.+)"):
        m = re.search(pat, task_text)
        if m:
            return m.group(1) if m.groups() else m.group(0)
    return "unknown"


def write_skeleton(outdir, case_id, start):
    """Write a minimal legal result.json before any heavy work."""
    outdir.mkdir(parents=True, exist_ok=True)
    skeleton = {
        "case_id": case_id,
        "status": "partial",
        "sources": [],
        "uncertainty": ["pipeline_in_progress"],
        "change_log": [{"step": "skeleton", "at": now_iso(),
                        "note": "legal partial result written before analysis"}],
        "runtime": {"seconds": round(time.time() - start, 3)},
        "errors": [],
        "degradations": [],
        "pending_human": [],
    }
    for key, default in DEFAULT_CONTRACT.items():
        skeleton.setdefault(key, default)
    _write_json(outdir / "result.json", skeleton)


def _write_json(path, obj):
    tmp = path.with_suffix(path.suffix + ".tmp")
    tmp.write_text(json.dumps(obj, ensure_ascii=False, indent=2) + "\n",
                   encoding="utf-8")
    tmp.replace(path)


def _fill_contract(contract_spec, computed):
    filled = {}
    for key, default in contract_spec.items():
        if key in computed:
            filled[key] = computed[key]
        elif isinstance(default, list):
            filled[key] = []
        else:
            filled[key] = None
    # ensure our standard computed fields also survive even if contract renames
    return filled


def deterministic_summary(facts, materials, warnings):
    if not materials and not facts:
        return "无可用材料：未能从输入中发现可读文本，无法抽取任何可核验事实。"
    if facts:
        n_unit = sum(1 for f in facts if f["unit"])
        return ("共从 %d 份材料中识别 %d 条可核验事实（其中 %d 条含数值单位）。"
                "结论性综合需由模型在 analysis.md 中完成并标注证据锚点，本摘要不做推断。"
                % (len(materials), len(facts), n_unit))
    return "已发现 %d 份材料，但未抽取到可核验事实；请人工核对材料格式与内容。" % len(materials)


def format_fact(f):
    if f["kind"] in ("numeric", "percent") and f["unit"]:
        return "%s %s — %s (%s)" % (f["value"], f["unit"], f["quote"], f["locator"])
    if f["kind"] in ("doi", "url", "citation", "year"):
        head = f["value"] or f["quote"][:80]
        return "[%s] %s (%s)" % (f["kind"], head, f["locator"])
    return "%s (%s)" % (f["quote"], f["locator"])


def _material_line(m):
    parts = ["`%s`" % m.get("path", "?"), "role=%s" % m.get("role", "material")]
    if m.get("bytes") is not None:
        parts.append("%dB" % m["bytes"])
    if m.get("facts"):
        parts.append("%d facts" % m["facts"])
    if m.get("paragraphs"):
        parts.append("%d paragraphs" % m["paragraphs"])
    return "- " + "，".join(parts)


def write_analysis(facts, materials, summary, outdir, issues):
    lines = ["# 材料证据化摘要", "", summary, "",
             "## 材料清单", ""]
    if materials:
        for m in materials:
            lines.append(_material_line(m))
    else:
        lines.append("- （无）")
    lines += ["", "## 数值/来源事实表", "",
              "| kind | value | unit | quote | locator |",
              "| --- | --- | --- | --- | --- |"]
    for f in facts[:200]:
        quote = f["quote"].replace("|", "\\|").replace("\n", " ")
        lines.append("| %s | %s | %s | %s | `%s` |" % (
            f["kind"], f["value"] or "", f["unit"] or "", quote, f["locator"]))
    lines += ["", "## 待人工核对", ""]
    if issues:
        for w in issues:
            lines.append("- %s" % w)
    else:
        lines.append("- （无）")
    lines.append("")
    (outdir / "analysis.md").write_text("\n".join(lines), encoding="utf-8")
    return "analysis.md"


def collect_material_texts(input_dir, case_data, task_text, errors, degradations):
    """Return (material_meta, all_facts, warnings)."""
    paths, warnings = extract.discover_materials(input_dir)
    material_meta = []
    all_facts = []

    # task.md itself is context, not primary evidence, but record it.
    if task_text.strip():
        material_meta.append({
            "path": "task.md", "role": "task_instructions",
            "bytes": len(task_text.encode("utf-8", errors="replace")),
        })

    # case.json textual fields as evidence
    if isinstance(case_data, dict):
        case_bytes = 0
        for label, text in extract.iter_text_fields(case_data):
            case_bytes += len(text.encode("utf-8", errors="replace"))
            facts = extract.extract_facts(text, label, limit=100)
            all_facts.extend(facts)
        material_meta.append({
            "path": "case.json", "role": "case_material",
            "bytes": case_bytes or None,
            "facts": sum(1 for f in all_facts if f["locator"].startswith("case.json")),
        })

    for p in paths:
        rel = extract.relative_posix(p, input_dir)
        text, err = extract.safe_read_text(p)
        if err:
            degradations.append("%s: %s" % (rel, err))
            if text is None:
                continue
        facts = extract.extract_facts(text, rel, limit=400)
        all_facts.extend(facts)
        material_meta.append({
            "path": rel, "role": "material", "bytes": len(text.encode("utf-8", errors="replace")),
            "paragraphs": len(extract.split_paragraphs(text)), "facts": len(facts),
        })

    if len(all_facts) > extract.MAX_FACTS_TOTAL:
        all_facts = all_facts[:extract.MAX_FACTS_TOTAL]
        degradations.append("fact_count_capped_at_%d" % extract.MAX_FACTS_TOTAL)
    return material_meta, all_facts, warnings


def build_result(args, mode):
    start = time.time()
    outdir = Path(args.output)
    workdir = Path(args.work)
    outdir.mkdir(parents=True, exist_ok=True)
    workdir.mkdir(parents=True, exist_ok=True)

    errors, degradations, pending = [], [], []
    change_log = []
    log(change_log, "start", "mode=%s" % mode)

    case_data, case_id, contract_spec, case_err = _read_case(
        args.input, errors, degradations)
    task_text = _read_task(args.input, errors, degradations)
    if case_id == "unknown":
        case_id = _fallback_case_id(task_text)
    log(change_log, "input", "case_id=%s contract_keys=%s"
        % (case_id, ",".join(contract_spec.keys()) or "(none)"))

    # 1) Legal partial result first (skeleton), within the first minutes.
    write_skeleton(outdir, case_id, start)

    # 2) Extract evidence.
    material_meta, facts, warnings = collect_material_texts(
        args.input, case_data, task_text, errors, degradations)
    facts = facts[:args.limit_facts]

    evidence_map = facts
    _write_json(outdir / "evidence_map.json",
                {"case_id": case_id, "facts": evidence_map})

    # 3) Model-written analysis (if present) wins over deterministic fallback.
    analysis_path = outdir / "analysis.md"
    if mode == "finalize" and analysis_path.is_file():
        model_text, _ = extract.safe_read_text(analysis_path)
        summary = model_text.strip().split("\n", 1)[0][:300] if model_text else None
        if not summary:
            summary = deterministic_summary(facts, material_meta, warnings)
    else:
        summary = deterministic_summary(facts, material_meta, warnings)
        write_analysis(facts, material_meta, summary, outdir, warnings + degradations)

    key_findings = [format_fact(f) for f in facts[:50]]
    output_files = [p for p in ("result.json", "analysis.md")
                    if (outdir / p).is_file()]
    if (outdir / "evidence_map.json").is_file():
        output_files.append("evidence_map.json")

    sources = material_meta
    uncertainty = []
    if not facts:
        uncertainty.append({"item": "facts", "reason": "no verifiable facts extracted",
                            "suggestion": "check input encoding / material format"})
    if not any(s.get("role") == "material" for s in material_meta):
        uncertainty.append({"item": "materials", "reason": "no standalone material files",
                            "suggestion": "supply material files under /input"})
    if case_err:
        uncertainty.append({"item": "case.json", "reason": case_err,
                            "suggestion": "fix case.json or accept default contract"})

    # 4) Determine honest status. `input_error` is reserved for the unhandled-
    # exception fallback; an empty dir / unreadable material is still a legal,
    # evidence-less result and must be `insufficient_evidence`.
    if facts:
        status = "ok"
    elif not any(s.get("role") == "material" for s in material_meta):
        status = "insufficient_evidence"
    else:
        status = "partial"

    computed = {
        "summary": summary,
        "key_findings": key_findings,
        "fact_table": evidence_map,
        "output_files": output_files,
    }
    contract_filled = _fill_contract(contract_spec, computed)

    runtime = {
        "seconds": round(time.time() - start, 3),
        "facts": len(facts),
        "materials": len(material_meta),
        "mode": mode,
    }

    result = {"case_id": case_id, "status": status}
    result.update(contract_filled)
    result.update({
        "sources": sources,
        "uncertainty": uncertainty,
        "change_log": change_log,
        "runtime": runtime,
        "errors": errors,
        "degradations": degradations,
        "pending_human": pending,
    })
    log(change_log, "finish", "status=%s facts=%d" % (status, len(facts)))
    _write_json(outdir / "result.json", result)
    return result


def main(argv=None):
    args = parse_args()
    try:
        result = build_result(args, args.mode)
    except Exception:  # noqa: BLE001 - always leave a legal result
        tb = traceback.format_exc()
        try:
            outdir = Path(args.output)
            outdir.mkdir(parents=True, exist_ok=True)
            if not (outdir / "result.json").is_file():
                write_skeleton(outdir, "unknown", time.time())
            try:
                obj = json.loads((outdir / "result.json").read_text(encoding="utf-8"))
            except Exception:  # noqa: BLE001
                obj = {}
            obj["status"] = "input_error"
            obj.setdefault("errors", []).append("unhandled_exception")
            obj.setdefault("degradations", []).append(tb[:2000])
            _write_json(outdir / "result.json", obj)
        except Exception:  # noqa: BLE001
            pass
        print(tb, file=sys.stderr)
        return 2
    print("status=%s case_id=%s facts=%d runtime=%ss"
          % (result["status"], result["case_id"],
             result.get("runtime", {}).get("facts", 0),
             result.get("runtime", {}).get("seconds", 0)))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
