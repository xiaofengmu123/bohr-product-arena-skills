#!/usr/bin/env python3
"""deep-research-agent runtime CLI (Python 3 standard library only).

Subcommands:
  discover                      print the /input inventory as JSON
  skeleton                      write an early valid result.json + run_state.json
  merge --payload FILE          deep-merge a JSON payload into result.json
  finalize                      assemble work files into result.json + report.md + evidence_map.json
  selfcheck                     validate result.json and print the coverage checklist

Common options (defaults match the runtime contract):
  --input  INPUT_DIR    default /input
  --output OUTPUT_DIR   default /app/output
  --work   WORK_DIR     default /app/work
"""

import argparse
import json
import os
import sys
import time

STATUS_OK = "ok"
STATUS_PARTIAL = "partial"
STATUS_INSUFFICIENT = "insufficient_evidence"
STATUS_INPUT_ERROR = "input_error"
ALL_STATUS = (STATUS_OK, STATUS_PARTIAL, STATUS_INSUFFICIENT, STATUS_INPUT_ERROR)

CONTRACT_KEYS = ("output_contract", "output_schema", "result_schema",
                 "outputContract", "outputSchema", "resultSchema")
MAX_TEXT_BYTES = 2 * 1024 * 1024

TEXT_EXTS = {".md", ".txt", ".csv", ".tsv", ".json", ".jsonl", ".xml",
             ".html", ".htm", ".tex", ".bib", ".yaml", ".yml", ".rst"}
BINARY_EXTS = {".pdf", ".docx", ".pptx", ".xlsx", ".png", ".jpg", ".jpeg",
               ".gif", ".svg", ".webp", ".tif", ".tiff", ".zip"}

DEFAULT_SYNTHESIS = {
    "research_product": {
        "type": "synthesis",
        "question": "",
        "summary": "",
        "conclusions": [],
    },
    "uncertainty": {"conflicts": [], "biases": [], "gaps": [], "undetermined": []},
    "sources": [],
    "pending_human": [],
    "limitations": [],
}


def add_common(parser, suppress_default=False):
    if suppress_default:
        parser.add_argument("--input", default=argparse.SUPPRESS)
        parser.add_argument("--output", default=argparse.SUPPRESS)
        parser.add_argument("--work", default=argparse.SUPPRESS)
        return
    parser.add_argument("--input", default=os.environ.get("INPUT_DIR", "/input"))
    parser.add_argument("--output", default=os.environ.get("OUTPUT_DIR", "/app/output"))
    parser.add_argument("--work", default=os.environ.get("WORK_DIR", "/app/work"))


def out_path(args, name):
    return os.path.join(args.output, name)


def work_path(args, name):
    return os.path.join(args.work, name)


def epoch_now():
    return time.time()


def iso_now():
    return time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime())


# --------------------------------------------------------------------------- #
# I/O helpers (robust decoding, JSON, atomic-ish writes)
# --------------------------------------------------------------------------- #

def ensure_dir(path):
    try:
        os.makedirs(path, exist_ok=True)
    except OSError as exc:
        return ["cannot create directory %s: %s" % (path, exc)]
    return []


def read_text_bytes(path):
    """Return (text, error, degraded)."""
    err, deg = None, False
    try:
        with open(path, "rb") as fh:
            data = fh.read()
    except OSError as exc:
        return None, "cannot read %s: %s" % (path, exc), False
    if len(data) > MAX_TEXT_BYTES:
        data = data[:MAX_TEXT_BYTES]
        deg = True
    for enc in ("utf-8-sig", "utf-8", "gb18030", "latin-1"):
        try:
            return data.decode(enc), err, deg
        except (UnicodeDecodeError, LookupError):
            continue
    return data.decode("latin-1", errors="replace"), "undecodable bytes in %s" % path, deg


def load_json(path):
    """Return (obj_or_None, errors, degradations)."""
    text, err, deg = read_text_bytes(path)
    errors, degradations = [], []
    if err:
        errors.append(err)
        return None, errors, degradations
    if deg:
        degradations.append("truncated to %d bytes: %s" % (MAX_TEXT_BYTES, path))
    if text is None:
        errors.append("no text read from %s" % path)
        return None, errors, degradations
    try:
        obj = json.loads(text)
    except ValueError as exc:
        errors.append("bad JSON in %s: %s" % (path, exc))
        return None, errors, degradations
    return obj, errors, degradations


def write_json(path, obj):
    """Write JSON (UTF-8, no BOM). Return list of errors."""
    try:
        ensure_dir(os.path.dirname(path))
        tmp = path + ".tmp"
        with open(tmp, "w", encoding="utf-8") as fh:
            json.dump(obj, fh, ensure_ascii=False, indent=2)
            fh.write("\n")
        os.replace(tmp, path)
        return []
    except OSError as exc:
        return ["cannot write %s: %s" % (path, exc)]


# --------------------------------------------------------------------------- #
# Input discovery and contract handling
# --------------------------------------------------------------------------- #

def discover_input(input_dir):
    inv = {"exists": os.path.isdir(input_dir), "case_json": None, "task_md": None,
           "materials": [], "files": [], "total_files": 0}
    if not inv["exists"]:
        return inv
    for root, dirs, files in os.walk(input_dir):
        dirs[:] = sorted(d for d in dirs if d not in (".git", "__pycache__"))
        for name in sorted(files):
            path = os.path.join(root, name)
            rel = os.path.relpath(path, input_dir).replace(os.sep, "/")
            try:
                size = os.path.getsize(path)
            except OSError:
                size = -1
            base = name.lower()
            if base == "case.json" and inv["case_json"] is None:
                kind = "case_json"
                inv["case_json"] = rel
            elif base == "task.md" and inv["task_md"] is None:
                kind = "task_md"
                inv["task_md"] = rel
            else:
                ext = os.path.splitext(base)[1]
                kind = "material" if (ext in TEXT_EXTS or ext in BINARY_EXTS) else "other"
                if kind == "material":
                    inv["materials"].append(rel)
            inv["files"].append({"path": rel, "size": size, "kind": kind})
            inv["total_files"] += 1
    return inv


def extract_case_id(obj):
    if not isinstance(obj, dict):
        return ""
    for key in ("case_id", "caseId", "id", "armiId"):
        if isinstance(obj.get(key), str) and obj[key]:
            return obj[key]
    return ""


def find_contract(obj):
    """Return (contract_dict, key) from a case.json object, or ({}, None)."""
    if not isinstance(obj, dict):
        return {}, None
    for key in CONTRACT_KEYS:
        if isinstance(obj.get(key), dict):
            return obj[key], key
    return {}, None


def schema_default(value):
    """Fill a JSON-schema-ish contract with null/[] defaults, keeping structure."""
    if isinstance(value, dict):
        if "default" in value:
            return value["default"]
        if value.get("type") == "object" and isinstance(value.get("properties"), dict):
            return {k: schema_default(v) for k, v in value["properties"].items()}
        if value.get("type") == "array":
            return []
        if "properties" in value and isinstance(value["properties"], dict):
            return {k: schema_default(v) for k, v in value["properties"].items()}
        return {k: schema_default(v) for k, v in value.items()}
    if isinstance(value, list):
        return []
    return None


def build_contract_defaults(contract):
    """Turn a contract schema into a default-filled instance."""
    if not isinstance(contract, dict):
        return {}
    return {k: schema_default(v) for k, v in contract.items()}


def new_skeleton(case_id, contract, note="skeleton"):
    result = build_contract_defaults(contract)
    std = {
        "case_id": case_id,
        "status": STATUS_PARTIAL,
        "research_product": dict(DEFAULT_SYNTHESIS["research_product"]),
        "decomposition": [],
        "search_plan": {"stages": [], "global_stop": ""},
        "tool_calls": [],
        "evidence_matrix": [],
        "uncertainty": dict(DEFAULT_SYNTHESIS["uncertainty"]),
        "sources": [],
        "change_log": [{"ts": iso_now(), "action": "skeleton", "detail": note}],
        "pending_human": [],
        "limitations": [],
        "errors": [],
        "degradations": [],
        "runtime_seconds": 0,
    }
    for key, value in std.items():
        result.setdefault(key, value)
    return result


def deep_merge(dst, src):
    """Recursively merge src into dst; dicts merge, everything else replaces."""
    for key, value in src.items():
        if isinstance(value, dict) and isinstance(dst.get(key), dict):
            deep_merge(dst[key], value)
        else:
            dst[key] = value
    return dst


# --------------------------------------------------------------------------- #
# Subcommand implementations
# --------------------------------------------------------------------------- #

def cmd_discover(args):
    print(json.dumps(discover_input(args.input), ensure_ascii=False, indent=2))


def cmd_skeleton(args):
    errs = ensure_dir(args.output) + ensure_dir(args.work)
    inv = discover_input(args.input)
    case_obj, load_errs, load_degs = None, [], []
    if inv.get("case_json"):
        case_obj, load_errs, load_degs = load_json(os.path.join(args.input, inv["case_json"]))
    case_id = extract_case_id(case_obj)
    contract, contract_key = find_contract(case_obj)

    summary = {"case_id": case_id, "contract_key": contract_key,
               "contract_fields": sorted(contract.keys()) if contract else [],
               "wrote": False, "already_exists": False, "errors": [], "degradations": []}

    result_path = out_path(args, "result.json")
    if os.path.exists(result_path):
        summary["already_exists"] = True
        existing, e2, _ = load_json(result_path)
        if not isinstance(existing, dict):
            result = new_skeleton(case_id, contract, note="repaired unreadable result.json")
            errs.extend(write_json(result_path, result))
            summary["wrote"] = True
    else:
        note = "skeleton before research begins"
        result = new_skeleton(case_id, contract, note=note)
        result["errors"] = list(load_errs)
        result["degradations"] = list(load_degs)
        if not inv["exists"] or inv["total_files"] == 0:
            result["status"] = STATUS_INSUFFICIENT
            result.setdefault("limitations", []).append(
                "no case.json/task.md/materials found under %s" % args.input)
        elif inv.get("case_json") and not isinstance(case_obj, dict):
            result["status"] = STATUS_INPUT_ERROR
            result.setdefault("limitations", []).append(
                "case.json present but unparseable; contract fields fall back to defaults")
        errs.extend(write_json(result_path, result))
        summary["wrote"] = not errs

    state = {"case_id": case_id, "contract_key": contract_key, "contract": contract,
             "inventory": inv, "started_at": epoch_now(),
             "input_dir": args.input, "output_dir": args.output, "work_dir": args.work}
    errs.extend(write_json(work_path(args, "run_state.json"), state))
    summary["errors"].extend(errs)
    summary["degradations"].extend(load_degs)
    print(json.dumps(summary, ensure_ascii=False, indent=2))


def _load_state(args):
    obj, _, _ = load_json(work_path(args, "run_state.json"))
    return obj if isinstance(obj, dict) else {}


def cmd_merge(args):
    payload, perrs, pdegs = load_json(args.payload)
    if not isinstance(payload, dict):
        print(json.dumps({"ok": False, "errors": perrs or ["payload not a JSON object"],
                          "degradations": pdegs}, ensure_ascii=False, indent=2))
        return
    result_path = out_path(args, "result.json")
    result, _e, _d = load_json(result_path)
    if not isinstance(result, dict):
        state = _load_state(args)
        result = new_skeleton(state.get("case_id", ""), state.get("contract", {}),
                              note="created during merge")
    result = deep_merge(result, payload)
    result.setdefault("change_log", []).append({
        "ts": iso_now(), "action": "merge",
        "detail": "merged payload %s" % os.path.basename(args.payload)})
    errs = write_json(result_path, result)
    print(json.dumps({"ok": not errs, "errors": errs,
                      "degradations": pdegs + _d}, ensure_ascii=False, indent=2))


def read_jsonl(path):
    """Return (list_of_objects, errors). Bad lines are skipped and recorded."""
    items, errors = [], []
    text, err, _ = read_text_bytes(path)
    if err:
        return items, [err]
    if text is None:
        return items, ["cannot read %s" % path]
    for lineno, line in enumerate(text.splitlines(), 1):
        line = line.strip()
        if not line:
            continue
        try:
            obj = json.loads(line)
        except ValueError as exc:
            errors.append("bad JSON line %d in %s: %s" % (lineno, path, exc))
            continue
        if isinstance(obj, dict):
            items.append(obj)
        else:
            errors.append("non-object line %d in %s" % (lineno, path))
    return items, errors


def cmd_finalize(args):
    errs = ensure_dir(args.output) + ensure_dir(args.work)
    result_path = out_path(args, "result.json")
    result, _e, _d = load_json(result_path)
    if not isinstance(result, dict):
        state = _load_state(args)
        result = new_skeleton(state.get("case_id", ""), state.get("contract", {}),
                              note="created during finalize")
    state = _load_state(args)
    started = float(state.get("started_at", epoch_now()))

    # -- assemble from work files ------------------------------------------- #
    decomp, de, _dd = load_json(work_path(args, "decomposition.json"))
    plan, pe, _pd = load_json(work_path(args, "search_plan.json"))
    synthesis, se, _sd = load_json(work_path(args, "synthesis.json"))
    cards, ce = read_jsonl(work_path(args, "evidence_cards.jsonl"))
    calls, te = read_jsonl(work_path(args, "tool_calls.jsonl"))
    errs.extend(de + pe + se + ce + te)

    if isinstance(decomp, dict):
        result["decomposition"] = decomp.get("subquestions", [])
    if isinstance(plan, dict):
        result["search_plan"] = plan
    if isinstance(synthesis, dict):
        result = deep_merge(result, synthesis)
    if cards:
        result["evidence_matrix"] = cards
    if calls:
        result["tool_calls"] = calls

    # -- consistency pass ---------------------------------------------------- #
    conclusions = (result.get("research_product") or {}).get("conclusions") or []
    matrix = result.get("evidence_matrix") or []
    if result.get("status") == STATUS_OK and (not conclusions or not matrix):
        result["status"] = STATUS_PARTIAL
        result.setdefault("limitations", []).append(
            "status downgraded from ok: conclusions/evidence_matrix incomplete")

    result.setdefault("runtime_seconds", round(max(0.0, epoch_now() - started), 1))
    result.setdefault("change_log", []).append({
        "ts": iso_now(), "action": "finalize",
        "detail": "assembled report + evidence_map from work files"})

    emap = build_evidence_map(result, args.input)
    report = build_report(result, emap)

    errs.extend(write_json(result_path, result))
    errs.extend(write_json(out_path(args, "evidence_map.json"), emap))
    errs.extend(write_text(out_path(args, "selfcheck.md"), selfcheck_md(result, emap)))
    if report is not None:
        errs.extend(write_text(out_path(args, "report.md"), report))
    print(json.dumps({"ok": not errs, "errors": errs}, ensure_ascii=False, indent=2))


def write_text(path, text):
    try:
        ensure_dir(os.path.dirname(path))
        with open(path, "w", encoding="utf-8") as fh:
            fh.write(text)
        return []
    except OSError as exc:
        return ["cannot write %s: %s" % (path, exc)]


# --------------------------------------------------------------------------- #
# Evidence map (three-way index + verbatim quote check)
# --------------------------------------------------------------------------- #

def _norm(text):
    return " ".join((text or "").split())


def build_evidence_map(result, input_dir):
    matrix = result.get("evidence_matrix") or []
    conclusions = (result.get("research_product") or {}).get("conclusions") or []
    decomp = result.get("decomposition") or []
    sources = result.get("sources") or []

    by_conclusion, by_subquestion, by_source = {}, {}, {}
    for row in matrix:
        rid = row.get("id")
        if rid:
            for cid in row.get("conclusion_ids") or []:
                by_conclusion.setdefault(cid, []).append(rid)
            by_subquestion.setdefault(row.get("subquestion") or "?", []).append(rid)
            by_source.setdefault(row.get("source") or "?", []).append(rid)

    verified, failed, unchecked = [], [], []
    for row in matrix:
        rid = row.get("id")
        quote = row.get("quote")
        source = row.get("source")
        if not quote:
            unchecked.append(rid)
            continue
        text, err, _ = _load_source_text(source, input_dir, sources)
        if text is None:
            unchecked.append(rid)
            continue
        if _norm(quote) and _norm(quote) in _norm(text):
            verified.append(rid)
        else:
            failed.append(rid)

    concl_ids = [c.get("id") for c in conclusions if isinstance(c, dict)]
    orphan = [r.get("id") for r in matrix if not (r.get("conclusion_ids"))]
    dangling = sorted(set(
        cid for cid in by_conclusion.keys()
        if cid not in concl_ids))

    return {
        "by_conclusion": by_conclusion,
        "by_subquestion": by_subquestion,
        "by_source": by_source,
        "quote_integrity": {"verified": verified, "failed": failed, "unchecked": unchecked},
        "orphan_evidence": orphan,
        "dangling_refs": dangling,
        "subquestion_count": len(decomp),
        "evidence_count": len(matrix),
        "conclusion_count": len(concl_ids),
    }


def _load_source_text(source, input_dir, sources):
    """Resolve a source label to a readable text file and return its text."""
    if not source:
        return None, "no source", False
    candidates = [source]
    for s in sources:
        if isinstance(s, dict) and s.get("path"):
            candidates.append(s["path"])
    for cand in candidates:
        if not cand:
            continue
        p = os.path.join(input_dir, cand.replace("/", os.sep))
        if os.path.isfile(p) and os.path.splitext(p)[1].lower() in TEXT_EXTS:
            return read_text_bytes(p)
    return None, "source not a readable text file: %s" % source, False


# --------------------------------------------------------------------------- #
# Report and selfcheck
# --------------------------------------------------------------------------- #

def build_report(result, emap):
    rp = result.get("research_product") or {}
    unc = result.get("uncertainty") or {}
    lines = [
        "# 深度研究报告",
        "",
        "## 研究问题",
        (rp.get("question") or "（未填写）"),
        "",
        "## 综合结论",
        (rp.get("summary") or "（未填写）"),
        "",
        "## 结论清单",
    ]
    for c in rp.get("conclusions") or []:
        if isinstance(c, dict):
            lines.append("- **%s**（%s）%s — 证据: %s" % (
                c.get("id", "?"), c.get("strength", "inferred"),
                c.get("text", ""), ", ".join(c.get("evidence_ids") or [])))
    lines += ["", "## 子问题拆解"]
    for sq in result.get("decomposition") or []:
        if isinstance(sq, dict):
            lines.append("- **%s** %s（依赖: %s）" % (
                sq.get("id", "?"), sq.get("question", ""),
                ", ".join(sq.get("depends_on") or []) or "无"))
    lines += ["", "## 证据矩阵（%d 条）" % emap.get("evidence_count", 0)]
    for row in result.get("evidence_matrix") or []:
        if isinstance(row, dict):
            loc = row.get("locator") or {}
            lines.append("- **%s** %s → `%s %s`：%s" % (
                row.get("id", "?"), row.get("source", "?"),
                loc.get("unit_type", "?"), loc.get("unit_id", "?"),
                (row.get("claim") or "")[:160]))
    lines += ["", "## 不确定性"]
    for key in ("conflicts", "biases", "gaps", "undetermined"):
        vals = unc.get(key) or []
        lines.append("- **%s**（%d 条）" % (key, len(vals)))
    lines += ["", "## 研究空白与待人工", ""]
    for item in result.get("pending_human") or []:
        lines.append("- %s" % item)
    for item in unc.get("gaps") or []:
        if isinstance(item, str):
            lines.append("- %s" % item)
    lines += ["", "## 运行状态", "- case_id: %s" % result.get("case_id", ""),
              "- status: %s" % result.get("status", ""),
              "- runtime_seconds: %s" % result.get("runtime_seconds", 0)]
    return "\n".join(lines) + "\n"


def _coverage_checks(result, emap):
    """Return a list of (label, ok_bool, detail)."""
    rp = result.get("research_product") or {}
    concl = rp.get("conclusions") or []
    matrix = result.get("evidence_matrix") or []
    decomp = result.get("decomposition") or []
    plan = result.get("search_plan") or {}
    unc = result.get("uncertainty") or {}
    conf = unc.get("conflicts") or []

    checks = []

    dep_ok = len(decomp) >= 2 and any(
        isinstance(s, dict) and s.get("depends_on") for s in decomp)
    checks.append(("问题拆解", dep_ok,
                   "subquestions=%d, with dependencies=%s" % (
                       len(decomp), dep_ok)))

    stages = plan.get("stages") or []
    plan_ok = bool(stages) and bool(plan.get("global_stop"))
    checks.append(("检索计划", plan_ok,
                   "stages=%d, global_stop=%s" % (len(stages), bool(plan.get("global_stop")))))

    loc_ok = all(isinstance(r, dict) and r.get("quote")
                 and isinstance(r.get("locator"), dict)
                 and r.get("locator", {}).get("unit_type")
                 and r.get("locator", {}).get("unit_id") for r in matrix)
    checks.append(("证据回链", bool(matrix) and loc_ok,
                   "evidence=%d, all rows have locator+quote=%s" % (len(matrix), loc_ok)))

    ref_ok = bool(matrix) and not emap.get("dangling_refs") and bool(
        emap.get("quote_integrity", {}).get("verified"))
    checks.append(("逐字回源", ref_ok,
                   "verified=%s failed=%s dangling=%s" % (
                       len(emap.get("quote_integrity", {}).get("verified", [])),
                       len(emap.get("quote_integrity", {}).get("failed", [])),
                       len(emap.get("dangling_refs", [])))))

    conf_ok = all(isinstance(c, dict) and c.get("source_a") and c.get("source_b")
                  and c.get("issue") for c in conf) if conf else True
    checks.append(("冲突证据", conf_ok,
                   "conflicts=%d, all have source_a/source_b/issue=%s" % (
                       len(conf), conf_ok)))

    syn_ok = bool(concl) and bool(rp.get("question")) and bool(rp.get("summary"))
    checks.append(("综合结论", syn_ok,
                   "question=%s summary=%s conclusions=%d" % (
                       bool(rp.get("question")), bool(rp.get("summary")), len(concl))))

    gap_ok = bool(unc.get("gaps")) or bool(result.get("pending_human"))
    checks.append(("研究空白", gap_ok,
                   "gaps=%d pending_human=%d" % (
                       len(unc.get("gaps") or []), len(result.get("pending_human") or []))))

    return checks


def selfcheck_md(result, emap):
    lines = ["# 自检报告", "", "| 项目 | 结果 | 说明 |", "|---|---|---|"]
    for label, ok, detail in _coverage_checks(result, emap):
        lines.append("| %s | %s | %s |" % (label, "PASS" if ok else "FAIL", detail))
    lines += ["", "## 输入状态",
              "- case_id: %s" % result.get("case_id", ""),
              "- status: %s" % result.get("status", ""),
              "- errors: %d" % len(result.get("errors") or []),
              "- degradations: %d" % len(result.get("degradations") or []),
              "- limitations: %d" % len(result.get("limitations") or [])]
    return "\n".join(lines) + "\n"


def cmd_selfcheck(args):
    result_path = out_path(args, "result.json")
    result, errs, _ = load_json(result_path)
    problems = list(errs)

    if not isinstance(result, dict):
        problems.append("result.json is not a JSON object")
        result = {}
    else:
        if result.get("status") not in ALL_STATUS:
            problems.append("invalid status: %r" % result.get("status"))
        for key in ("case_id", "research_product", "evidence_matrix", "uncertainty",
                    "sources", "change_log"):
            if key not in result:
                problems.append("missing required key: %s" % key)
        state = _load_state(args)
        contract = state.get("contract") or {}
        for key in contract:
            if key not in result:
                problems.append("missing contract field: %s" % key)

    emap = build_evidence_map(result, args.input)
    checks = _coverage_checks(result, emap)
    for label, ok, detail in checks:
        if not ok:
            problems.append("%s: %s" % (label, detail))

    write_text(out_path(args, "selfcheck.md"), selfcheck_md(result, emap))
    print(json.dumps({
        "valid": not problems,
        "problems": problems,
        "checks": [{"item": l, "pass": ok, "detail": d} for l, ok, d in checks],
        "quote_integrity": emap.get("quote_integrity", {}),
    }, ensure_ascii=False, indent=2))
    if problems:
        sys.exit(1)


# --------------------------------------------------------------------------- #
# CLI
# --------------------------------------------------------------------------- #

def main(argv=None):
    parser = argparse.ArgumentParser(description="deep-research-agent runtime CLI")
    add_common(parser)
    sub = parser.add_subparsers(dest="cmd", required=True)
    for name, fn in (("discover", cmd_discover), ("skeleton", cmd_skeleton),
                     ("finalize", cmd_finalize), ("selfcheck", cmd_selfcheck)):
        p = sub.add_parser(name)
        add_common(p, suppress_default=True)
        p.set_defaults(fn=fn)
    pm = sub.add_parser("merge")
    add_common(pm, suppress_default=True)
    pm.add_argument("--payload", required=True)
    pm.set_defaults(fn=cmd_merge)

    args = parser.parse_args(argv)
    args.fn(args)
    return 0


if __name__ == "__main__":
    sys.exit(main())
