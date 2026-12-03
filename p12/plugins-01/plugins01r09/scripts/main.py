#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""research-evidence-workspace pipeline.

Turns raw research materials into a verifiable evidence workspace:

  corpus.md          -> material inventory + verbatim excerpts (locator-tagged)
  evidence_map.json  -> deterministic evidence candidates (locator + quote)
  comparison.md      -> cross-source metric table (>=2 sources, conflicts flagged)
  research_note.md   -> evidence-tagged draft template (no fabricated claims)
  result.json        -> contract-complete result with honest status

Usage:
  python3 -B scripts/main.py [--input /input] [--output /app/output]
                             [--work /app/work] [--phase all|skeleton|extract|finalize]
                             [--max-file-mb 2] [--seed 0]

Pure standard library. Exit code 0 even for empty input (writes a valid
``insufficient_evidence`` result); non-zero only for unrecoverable I/O.
"""
import argparse
import json
import os
import sys
import time

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import evidence as ev  # noqa: E402

DEFAULT_CONTRACT_FIELDS = ["products", "evidence_map", "sources"]
SCRIPT_OWNED_KEYS = {
    "case_id", "status", "task", "artifacts", "evidence_map", "sources",
    "uncertainty", "change_log", "pending_human", "errors", "degradations",
    "runtime", "output_contract",
}
PRODUCT_KEYS = {"products", "artifacts", "files", "outputs", "output_files", "output"}
EVIDENCE_KEYS = {"evidence_map", "evidence", "evidences", "evidence_list"}
EXCERPT_CHAR_CAP = 10000


# --------------------------------------------------------------------------- #
# contract backfill
# --------------------------------------------------------------------------- #
def default_for_schema(spec):
    if isinstance(spec, str):
        t = spec.lower()
    elif isinstance(spec, dict):
        t = str(spec.get("type", "")).lower()
        if t == "array":
            return []
        if t == "object":
            return {}
        if "enum" in spec and isinstance(spec["enum"], list) and spec["enum"]:
            return None
        props = spec.get("properties")
        if isinstance(props, dict):
            return {k: default_for_schema(v) for k, v in props.items()}
        return None
    else:
        return None
    if t in ("array", "list"):
        return []
    if t in ("object", "dict", "map"):
        return {}
    return None


def contract_fields(contract):
    """Return field-name -> default value inferred from the contract.

    Accepts: None, a JSON-Schema-like object, a flat {field: schema} dict,
    a list of field names, or a list of {name/key/field: ...} objects.
    """
    fields = {}
    if contract is None:
        return {f: [] for f in DEFAULT_CONTRACT_FIELDS}
    if isinstance(contract, dict):
        props = contract.get("properties")
        if isinstance(props, dict):
            for k, spec in props.items():
                fields[k] = default_for_schema(spec)
        else:
            for k, spec in contract.items():
                if k in ("type", "$schema", "description", "required"):
                    continue
                fields[k] = default_for_schema(spec)
    elif isinstance(contract, list):
        for item in contract:
            if isinstance(item, dict):
                name = item.get("name") or item.get("key") or item.get("field")
                if name:
                    fields[name] = default_for_schema(item)
            elif isinstance(item, str):
                fields[item] = None
    return fields


def _non_trivial(v):
    return v is not None and v != [] and v != {} and v != "" and v is not False


def fill_contract_values(result, case, evidence_items, artifact_paths):
    """Smart-fill contract fields; always expose evidence_map + products."""
    declared = {k.lower(): k for k in case["contract_fields"]}
    for key, default in case["contract_fields"].items():
        low = key.lower()
        if low in EVIDENCE_KEYS:
            if isinstance(default, list):
                result[key] = evidence_items
            elif isinstance(default, dict):
                result[key] = {"file": "evidence_map.json", "count": len(evidence_items)}
            else:
                result[key] = "evidence_map.json"
        elif low in PRODUCT_KEYS:
            if isinstance(default, list):
                result[key] = sorted(artifact_paths.values())
            elif isinstance(default, dict):
                result[key] = dict(artifact_paths)
            else:
                result[key] = (next(iter(artifact_paths.values()))
                               if artifact_paths else None)
    if not any(k in EVIDENCE_KEYS for k in declared):
        result["evidence_map"] = evidence_items
    if not any(k in PRODUCT_KEYS for k in declared):
        result["products"] = sorted(artifact_paths.values())


# --------------------------------------------------------------------------- #
# input discovery
# --------------------------------------------------------------------------- #
def discover_case(inp, max_bytes):
    case = {
        "case_id": "unknown",
        "title": None,
        "task_text": None,
        "task_summary": None,
        "contract": None,
        "contract_fields": {},
        "sources": [],
        "degradations": [],
        "errors": [],
        "input_dir_missing": False,
        "input_dir_empty": False,
        "sources_read": 0,
        "material_files": [],
    }
    if not os.path.isdir(inp):
        case["input_dir_missing"] = True
        case["errors"].append("input_dir_missing: %s" % inp)
        case["contract_fields"] = contract_fields(None)
        return case

    all_files = []
    for dirpath, dirnames, filenames in os.walk(inp):
        dirnames[:] = sorted(dirnames)
        for fn in filenames:
            all_files.append(os.path.join(dirpath, fn))
    if not all_files:
        case["input_dir_empty"] = True
        case["contract_fields"] = contract_fields(None)
        return case

    case_path = os.path.join(inp, "case.json")
    if os.path.isfile(case_path):
        data, issue = ev.load_json(case_path, max_bytes)
        if data is not None:
            case["case_id"] = (
                data.get("id") or data.get("case_id") or data.get("challenge_id")
                or data.get("challengeId")
            )
            case["title"] = data.get("title") or data.get("title_zh")
            case["contract"] = data.get("output_contract")
            for key in ("content", "abstract"):
                if data.get(key):
                    case["task_text"] = str(data[key])
                    break
            case["sources"].append({
                "id": "case", "path": ev.rel_to(inp, case_path),
                "type": "case.json", "encoding": "json",
                "size": os.path.getsize(case_path), "issue": issue,
            })
        else:
            case["errors"].append("case.json: %s" % issue)
            case["degradations"].append({"kind": "case_json", "detail": issue})
    else:
        case["degradations"].append({"kind": "case_json", "detail": "missing"})

    task_path = os.path.join(inp, "task.md")
    if os.path.isfile(task_path):
        res = ev.read_text(task_path, max_bytes)
        if res["text"] is not None:
            case["task_text"] = res["text"]
            case["task_summary"] = ev.truncate(
                " ".join(ev.norm_text(res["text"]).split()), 500)
            case["sources"].append({
                "id": "task", "path": ev.rel_to(inp, task_path),
                "type": "task.md", "encoding": res["encoding"],
                "size": os.path.getsize(task_path), "issue": res["issue"],
            })
            if res["issue"]:
                case["degradations"].append({"kind": "task_encoding", "detail": res["issue"]})
        else:
            case["degradations"].append({"kind": "task_md", "detail": res["issue"]})

    for path in ev.iter_text_files(inp):
        if path not in (case_path, task_path):
            case["material_files"].append(path)

    if not case["case_id"] or case["case_id"] == "unknown":
        case["case_id"] = "case-" + ev.stable_id(
            case["task_text"] or os.path.basename(inp.rstrip(os.sep)), 10)

    case["contract_fields"] = contract_fields(case["contract"])
    return case


# --------------------------------------------------------------------------- #
# result.json handling
# --------------------------------------------------------------------------- #
def build_skeleton(case, args, t0):
    result = {
        "case_id": case["case_id"],
        "status": "in_progress",
        "task": {"title": case["title"], "summary": case["task_summary"]},
        "artifacts": {},
        "evidence_map": [],
        "sources": case["sources"],
        "uncertainty": [],
        "change_log": [],
        "pending_human": [],
        "errors": case["errors"],
        "degradations": case["degradations"],
        "runtime": {
            "start_utc": ev.utcnow(),
            "duration_s": round(time.time() - t0, 3),
            "python": sys.version.split()[0],
            "seed": args.seed,
        },
        "output_contract": case["contract"],
    }
    for key, val in case["contract_fields"].items():
        result[key] = val
    return result


def write_result(result, outdir, event=None, contract_keys=None):
    contract_keys = set(contract_keys or {})
    path = os.path.join(outdir, "result.json")
    if event:
        result.setdefault("change_log", []).append({"ts": ev.utcnow(), "event": event})
    existing = None
    if os.path.exists(path):
        try:
            with open(path, "r", encoding="utf-8") as fh:
                existing = json.load(fh)
        except Exception:
            existing = None
    final = dict(result)
    if isinstance(existing, dict):
        old_log = existing.get("change_log")
        if isinstance(old_log, list):
            merged, seen = [], set()
            for e in old_log + result.get("change_log", []):
                key = (e.get("ts"), e.get("event"))
                if key in seen:
                    continue
                seen.add(key)
                merged.append(e)
            final["change_log"] = merged
        for k, v in existing.items():
            if k in contract_keys:
                if _non_trivial(v):
                    final[k] = v
            elif k not in SCRIPT_OWNED_KEYS:
                final[k] = v
    tmp = path + ".tmp"
    with open(tmp, "w", encoding="utf-8") as fh:
        json.dump(final, fh, ensure_ascii=False, indent=2)
    os.replace(tmp, path)
    return path


# --------------------------------------------------------------------------- #
# material reading + product builders
# --------------------------------------------------------------------------- #
def read_material_sources(case, args):
    sources, degradations, texts = [], [], {}
    for idx, path in enumerate(case["material_files"], start=1):
        res = ev.read_text(path, args.max_file_bytes)
        src_id = "S%d" % idx
        rel = ev.rel_to(args.input, path)
        sources.append({
            "id": src_id, "path": rel,
            "type": os.path.splitext(path)[1].lstrip(".").lower(),
            "encoding": res["encoding"], "size": os.path.getsize(path),
            "issue": res["issue"],
        })
        if res["issue"]:
            degradations.append({"kind": "material", "file": rel, "detail": res["issue"]})
        if res["text"] is not None:
            texts[src_id] = res["text"]
            case["sources_read"] += 1
    case["sources"].extend(sources)
    case["degradations"].extend(degradations)
    return texts


def build_corpus(case, texts, outdir):
    lines = [
        "# 材料清单（Corpus Index）", "",
        "- case_id: `%s`" % case["case_id"],
        "- 生成时间: %s" % ev.utcnow(),
        "- 说明: 本清单只做逐字摘录与定位，不产生任何结论。", "",
        "## 材料总览", "",
        "| id | 文件 | 类型 | 编码 | 大小(B) | 状态 |",
        "|---|---|---|---|---|---|",
    ]
    for s in case["sources"]:
        status = "ok" if not s.get("issue") else ("降级: " + str(s.get("issue")))
        lines.append("| %s | %s | %s | %s | %s | %s |" % (
            s["id"], s["path"], s["type"], s.get("encoding") or "-",
            s.get("size", 0), status))
    lines += ["", "## 逐字摘录", ""]
    for src_id in sorted(texts):
        meta = next((s for s in case["sources"] if s.get("id") == src_id), None)
        path = meta["path"] if meta else src_id
        text = texts[src_id]
        if text is None:
            lines.append("### %s `%s`\n\n- 未读取（见总览状态）。\n" % (src_id, path))
            continue
        lines.append("### %s `%s`\n\n```text\n%s\n```\n" % (
            src_id, path, ev.truncate(text, EXCERPT_CHAR_CAP)))
    path = os.path.join(outdir, "corpus.md")
    with open(path, "w", encoding="utf-8") as fh:
        fh.write("\n".join(lines))
    return path


def build_evidence_map(case, texts, outdir):
    items, kv_items = [], []
    for src_id in sorted(texts):
        text = texts[src_id]
        meta = next((s for s in case["sources"] if s.get("id") == src_id), None)
        locator = meta["path"] if meta else src_id
        for cand in ev.extract_candidates(text, locator, src_id):
            cand.update({"source": src_id, "claim": None, "status": "candidate",
                         "confidence": None, "conflict": False})
            items.append(cand)
        for kv in ev.extract_kv(text, locator, src_id):
            kv.update({"source": src_id, "status": "candidate", "conflict": False})
            kv_items.append(kv)
    conflicts = ev.detect_conflicts(kv_items)
    conflicted_ids = set()
    for c in conflicts:
        for v in c["variants"]:
            conflicted_ids.update(v["items"])
    for kv in kv_items:
        if kv["id"] in conflicted_ids:
            kv["conflict"] = True
    data = {
        "case_id": case["case_id"],
        "generated_utc": ev.utcnow(),
        "count": len(items) + len(kv_items),
        "items": items,
        "kv_items": kv_items,
        "conflicts": conflicts,
    }
    path = os.path.join(outdir, "evidence_map.json")
    with open(path, "w", encoding="utf-8") as fh:
        json.dump(data, fh, ensure_ascii=False, indent=2)
    return path, data


def build_comparison(case, data, outdir):
    if len([s for s in case["sources"] if str(s["id"]).startswith("S")]) < 2:
        return None
    groups = {}
    for kv in data["kv_items"]:
        key = ev.norm_metric(kv.get("metric"))
        groups.setdefault(key, []).append(kv)
    rows = []
    for key in sorted(groups):
        grp = groups[key]
        if len(grp) < 2:
            continue
        label = grp[0].get("metric") or key
        conflict = "是" if any(g["conflict"] for g in grp) else "—"
        for g in sorted(grp, key=lambda x: (x["source"], x["id"])):
            rows.append((label, g["source"], g["value"], conflict, g["id"], g["locator"]))
    lines = [
        "# 指标对照表（Comparison）", "",
        "- case_id: `%s`" % case["case_id"],
        "- 生成时间: %s" % ev.utcnow(),
        "- 冲突标记由脚本启发式给出，最终判定需回到原文逐字核对。", "",
        "| 指标 | 来源 | 数值(原文) | 冲突 | 证据ID | 定位 |",
        "|---|---|---|---|---|---|",
    ]
    for label, src, value, conflict, eid, loc in rows:
        lines.append("| %s | %s | %s | %s | %s | %s |" % (
            label, src, value.replace("|", "\\|"), conflict, eid, loc))
    if not rows:
        lines.append("| （无） | — | — | — | — | — |")
        lines.append("")
        lines.append("未发现 `metric: value` 形式的键值对；"
                     "逐字证据见 research_note.md 与 evidence_map.json，"
                     "跨来源对照需由 Agent 依据证据 ID 补写。")
    path = os.path.join(outdir, "comparison.md")
    with open(path, "w", encoding="utf-8") as fh:
        fh.write("\n".join(lines))
    return path


def build_note(case, data, outdir):
    lines = [
        "# 研究笔记底稿（证据溯源版）", "",
        "- case_id: `%s`" % case["case_id"],
        "- 生成时间: %s" % ev.utcnow(),
        "- 规则: 正文任何论断必须标注证据编号 `[E..]` 或 `[K..]`；"
        "未在 evidence_map.json 中找到对应逐字 quote 的内容不得保留。", "",
        "## 逐条证据", "",
    ]
    for it in data["items"]:
        lines.append("- `[%s]` %s —— `%s`" % (it["id"], it["quote"], it["locator"]))
    lines += ["", "## 键值证据（metric: value）", ""]
    for kv in data["kv_items"]:
        flag = " [冲突]" if kv["conflict"] else ""
        lines.append("- `[%s]` %s: %s%s —— `%s`" % (
            kv["id"], kv["metric"], kv["value"], flag, kv["locator"]))
    lines += [
        "", "## 待综合问题（研究者/Agent 填写，结论必须引用证据ID）",
        "", "- （问题一）", "- （问题二）", "",
        "## 不确定项（填入 uncertainty，避免在底稿中保留无出处论断）", "",
    ]
    path = os.path.join(outdir, "research_note.md")
    with open(path, "w", encoding="utf-8") as fh:
        fh.write("\n".join(lines))
    return path


def decide_status(case, n_evidence):
    if case.get("input_dir_missing"):
        return "input_error"
    if case.get("input_dir_empty"):
        return "insufficient_evidence"
    if n_evidence == 0:
        if case["sources_read"] == 0:
            return "input_error" if case["errors"] else "insufficient_evidence"
        return "insufficient_evidence"
    if case["degradations"]:
        return "partial"
    return "ok"


def status_notes(case, n_evidence, conflict_count):
    """Honest pending_human / uncertainty notes derived from the state."""
    if case.get("input_dir_missing"):
        return (["输入目录缺失，请确认 /input 已挂载并包含 case.json 与 task.md"], [])
    if case.get("input_dir_empty"):
        return (["输入目录为空，未发现任何材料；请补充 case.json、task.md 与 materials 后重跑"], [])
    if n_evidence == 0:
        return (["未抽取到含数值/单位的证据候选；请确认材料为可读文本（PDF/图片需先转文本）"], [])
    pending = ["复核 evidence_map.json 中所有 status=candidate 的条目并补写 claim/confidence"]
    uncertainty = []
    if conflict_count:
        uncertainty.append({
            "kind": "source_conflict", "count": conflict_count,
            "note": "comparison.md 中标记的冲突需人工复核，见 evidence_map.json conflicts",
        })
    return pending, uncertainty


# --------------------------------------------------------------------------- #
# phases
# --------------------------------------------------------------------------- #
def load_evidence_items(outdir):
    em_path = os.path.join(outdir, "evidence_map.json")
    if not os.path.isfile(em_path):
        return [], 0
    try:
        with open(em_path, "r", encoding="utf-8") as fh:
            em = json.load(fh)
    except Exception:
        return [], 0
    items = em.get("items", []) + em.get("kv_items", [])
    count = int(em.get("count") or len(items))
    return items, count


def scan_artifacts(outdir):
    mapping = {
        "corpus.md": "corpus", "evidence_map.json": "evidence_map",
        "comparison.md": "comparison", "research_note.md": "research_note",
    }
    artifacts = {}
    for name, key in mapping.items():
        if os.path.isfile(os.path.join(outdir, name)):
            artifacts[key] = name
    return artifacts


def run_phase(case, args, t0, phase):
    outdir = args.output
    os.makedirs(outdir, exist_ok=True)
    result = build_skeleton(case, args, t0)
    write_result(result, outdir, event="skeleton", contract_keys=case["contract_fields"])

    if phase == "skeleton":
        return result, 0

    texts = read_material_sources(case, args)
    corpus_path = build_corpus(case, texts, outdir)
    evidence_path, evidence_data = build_evidence_map(case, texts, outdir)
    comparison_path = build_comparison(case, evidence_data, outdir)
    note_path = build_note(case, evidence_data, outdir)

    artifacts = {
        "corpus": ev.rel_to(outdir, corpus_path),
        "evidence_map": ev.rel_to(outdir, evidence_path),
        "research_note": ev.rel_to(outdir, note_path),
    }
    if comparison_path:
        artifacts["comparison"] = ev.rel_to(outdir, comparison_path)

    evidence_items = evidence_data["items"] + evidence_data["kv_items"]

    result["status"] = decide_status(case, evidence_data["count"])
    result["artifacts"] = artifacts
    result["sources"] = case["sources"]
    result["errors"] = case["errors"]
    result["degradations"] = case["degradations"]
    result["runtime"]["duration_s"] = round(time.time() - t0, 3)
    result["pending_human"], result["uncertainty"] = status_notes(
        case, evidence_data["count"], len(evidence_data["conflicts"]))
    fill_contract_values(result, case, evidence_items, artifacts)
    write_result(result, outdir, event="extract", contract_keys=case["contract_fields"])

    if phase == "extract":
        return result, 0
    return finalize(case, args, t0, result)


def finalize(case, args, t0, prev=None):
    outdir = args.output
    if prev is None:
        result = build_skeleton(case, args, t0)
        read_material_sources(case, args)
    else:
        result = prev

    evidence_items, count = load_evidence_items(outdir)
    artifacts = scan_artifacts(outdir)

    conflict_count = sum(
        1 for it in evidence_items if isinstance(it, dict) and it.get("conflict"))
    result["status"] = decide_status(case, count)
    result["artifacts"] = artifacts
    result["sources"] = case["sources"]
    result["errors"] = case["errors"]
    result["degradations"] = case["degradations"]
    result["runtime"]["duration_s"] = round(time.time() - t0, 3)
    result["pending_human"], result["uncertainty"] = status_notes(
        case, count, conflict_count)
    fill_contract_values(result, case, evidence_items, artifacts)
    write_result(result, outdir, event="finalize", contract_keys=case["contract_fields"])
    return result, 0


def main(argv=None):
    parser = argparse.ArgumentParser(
        description="research-evidence-workspace: 把科研材料沉淀为可复核证据工作台")
    parser.add_argument("--input", default="/input")
    parser.add_argument("--output", default="/app/output")
    parser.add_argument("--work", default="/app/work")
    parser.add_argument("--phase", default="all",
                        choices=["all", "skeleton", "extract", "finalize"])
    parser.add_argument("--max-file-mb", type=float, default=2.0)
    parser.add_argument("--seed", type=int, default=0)
    args = parser.parse_args(argv)

    max_bytes = int(args.max_file_mb * 1024 * 1024)
    args.max_file_bytes = max_bytes
    os.makedirs(args.output, exist_ok=True)
    os.makedirs(args.work, exist_ok=True)
    t0 = time.time()

    case = discover_case(args.input, max_bytes)

    if args.phase in ("all", "skeleton", "extract"):
        result, rc = run_phase(case, args, t0, args.phase)
        if rc != 0:
            return rc
        if args.phase == "all":
            print(json.dumps({"case_id": result["case_id"], "status": result["status"]},
                             ensure_ascii=False))
        return 0
    result, rc = finalize(case, args, t0)
    print(json.dumps({"case_id": result["case_id"], "status": result["status"]},
                     ensure_ascii=False))
    return rc


if __name__ == "__main__":
    sys.exit(main())
