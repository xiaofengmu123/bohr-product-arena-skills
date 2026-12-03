#!/usr/bin/env python3
"""core_impl.py — shared, deterministic implementation for the deep-research skill.

Standard library only. Kept as a separate module so ``main.py`` stays a thin CLI
and the runtime behavior is testable in isolation. The key design choice of this
package is *structured intermediate representations*: the model writes
``plan.json``, ``figure_model.json``, ``evidence_cards.jsonl`` and ``trace.jsonl``
under the work directory, and the deterministic functions below consume those
files to assemble ``result.json``, ``evidence_map.json`` and ``report.md`` with
verbatim-quote verification against the actual source material.
"""

import copy
import json
import os
import re
import subprocess
import tempfile
import time

STATUS_OK = "ok"
STATUS_PARTIAL = "partial"
STATUS_INSUFFICIENT = "insufficient_evidence"
STATUS_INPUT_ERROR = "input_error"
STATUSES = (STATUS_OK, STATUS_PARTIAL, STATUS_INSUFFICIENT, STATUS_INPUT_ERROR)

TEXT_EXT = (
    ".md", ".txt", ".csv", ".json", ".jsonl", ".xml", ".html", ".htm",
    ".tex", ".bib", ".rst", ".yaml", ".yml", ".log", ".tsv", ".pdf",
)
_SIZE_CAP = 2 * 1024 * 1024  # 2MB text-read cap, matching the runtime contract

DEFAULT_RESULT = {
    "case_id": "",
    "status": STATUS_PARTIAL,
    "research_product": {
        "type": "synthesis",      # synthesis | screening | trend | proposal
        "question": "",
        "summary": "",
        "conclusions": [],
    },
    "evidence_matrix": [],
    "uncertainty": {
        "conflicts": [],          # {id, source_a, source_b, issue, resolution}
        "biases": [],
        "gaps": [],
        "undetermined": [],
    },
    "sources": [],
    "change_log": [],
    "limitations": [],
    "errors": [],
    "degradations": [],
    "pending_human": [],
    "runtime_seconds": 0,
}


# --------------------------------------------------------------------------- #
# time / io helpers
# --------------------------------------------------------------------------- #
def epoch_now():
    return time.time()


def iso_now():
    return time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime())


def ensure_dir(path):
    if path and not os.path.isdir(path):
        os.makedirs(path, exist_ok=True)


def write_text(path, text):
    """UTF-8 write with best-effort atomic replace. Returns list of error strings."""
    try:
        ensure_dir(os.path.dirname(path) or ".")
        tmp = path + ".tmp"
        with open(tmp, "w", encoding="utf-8") as fh:
            fh.write(text)
        os.replace(tmp, path)
        return []
    except OSError as exc:
        return ["write_text failed for %s: %s" % (path, exc)]


def write_json(path, obj):
    try:
        return write_text(path, json.dumps(obj, ensure_ascii=False, indent=2))
    except (TypeError, ValueError) as exc:
        return ["write_json failed for %s: %s" % (path, exc)]


def read_text(path, cap=_SIZE_CAP):
    """Read a text file with encoding fallbacks. Returns str or None."""
    if not path or not os.path.isfile(path):
        return None
    size = os.path.getsize(path)
    n = min(size, cap)
    for enc in ("utf-8-sig", "utf-8", "gb18030"):
        try:
            with open(path, "r", encoding=enc, errors="strict") as fh:
                return fh.read(n)
        except (UnicodeDecodeError, UnicodeError):
            continue
        except OSError:
            return None
    try:
        with open(path, "r", encoding="utf-8", errors="replace") as fh:
            return fh.read(n)
    except OSError:
        return None


def load_json(path):
    """Tolerant JSON load. Returns (obj, errors, degradations)."""
    errs, degs = [], []
    if not path or not os.path.isfile(path):
        return None, ["missing file: %s" % path], []
    size = os.path.getsize(path)
    if size > _SIZE_CAP:
        degs.append("file %s exceeds %d bytes; JSON parse may be truncated"
                    % (path, _SIZE_CAP))
    data = read_text(path)
    if data is None:
        return None, ["unreadable file: %s" % path], degs
    try:
        return json.loads(data), errs, degs
    except ValueError as exc:
        errs.append("json parse failed for %s: %s" % (path, exc))
        return None, errs, degs


# --------------------------------------------------------------------------- #
# input discovery
# --------------------------------------------------------------------------- #
def discover_input(input_dir):
    inv = {
        "input_dir": input_dir,
        "exists": os.path.isdir(input_dir),
        "total_files": 0,
        "case_json": None,
        "task_md": None,
        "materials": [],
        "other": [],
    }
    if not inv["exists"]:
        return inv
    for root, _dirs, files in os.walk(input_dir):
        for name in sorted(files):
            path = os.path.join(root, name)
            rel = os.path.relpath(path, input_dir).replace(os.sep, "/")
            try:
                size = os.path.getsize(path)
            except OSError:
                size = -1
            rec = {"path": rel, "size": size}
            low = name.lower()
            if low == "case.json":
                inv["case_json"] = path
            elif low == "task.md":
                inv["task_md"] = path
            elif low.endswith(TEXT_EXT):
                inv["materials"].append(rec)
            else:
                inv["other"].append(rec)
            inv["total_files"] += 1
    return inv


# --------------------------------------------------------------------------- #
# case_id / output_contract
# --------------------------------------------------------------------------- #
def extract_case_id(obj):
    if not isinstance(obj, dict):
        return ""
    for key in ("case_id", "caseId", "id", "armiId", "armi_id"):
        if key in obj and isinstance(obj[key], (str, int)):
            return str(obj[key])
    return ""


def _default_for(descriptor):
    """Map a contract field descriptor to its empty default value."""
    if isinstance(descriptor, str):
        t = descriptor.strip().lower()
    elif isinstance(descriptor, dict):
        if "default" in descriptor:
            return copy.deepcopy(descriptor["default"])
        t = str(descriptor.get("type", "")).strip().lower()
    else:
        t = ""
    if t in ("array", "list"):
        return []
    if t in ("object", "dict", "map"):
        return {}
    if t in ("string", "str", "text"):
        return ""
    if t in ("number", "int", "integer", "float", "numeric"):
        return 0
    if t in ("bool", "boolean"):
        return False
    return None


def _walk_schema(props, prefix, out):
    for key, desc in props.items():
        path = (prefix + "." + key) if prefix else key
        if isinstance(desc, dict):
            t = str(desc.get("type", "")).lower()
            if t == "object" and isinstance(desc.get("properties"), dict):
                _walk_schema(desc["properties"], path, out)
                continue
            if t == "array" and isinstance(desc.get("items"), dict):
                out[path] = []
                continue
        out[path] = _default_for(desc)


def build_contract(case_obj):
    """Extract output_contract (any common alias) and normalize to flat defaults.

    Returns ``{field_path: default_value}`` where a JSON-schema-like nested
    object is flattened to dotted paths so every leaf can be filled verbatim.
    """
    if not isinstance(case_obj, dict):
        return {}
    spec = None
    for key in ("output_contract", "outputContract", "output_schema",
                "outputSchema", "result_schema", "resultSchema"):
        if key in case_obj:
            spec = case_obj[key]
            break
    if spec is None:
        return {}
    out = {}
    if isinstance(spec, dict):
        props = spec.get("properties")
        fields = spec.get("fields")
        if isinstance(props, dict):
            _walk_schema(props, "", out)
        elif isinstance(fields, dict):
            _walk_schema(fields, "", out)
        elif isinstance(fields, list):
            for item in fields:
                _absorb_field(item, out)
        else:
            for key, desc in spec.items():
                if isinstance(desc, dict) and isinstance(desc.get("properties"), dict):
                    _walk_schema(desc["properties"], key, out)
                else:
                    out[key] = _default_for(desc)
    elif isinstance(spec, list):
        for item in spec:
            _absorb_field(item, out)
    return out


def _absorb_field(item, out):
    if isinstance(item, str):
        out[item] = None
    elif isinstance(item, dict):
        name = item.get("name") or item.get("field") or item.get("id")
        if name:
            out[name] = _default_for(item)


def set_nested(obj, path, value):
    parts = path.split(".")
    cur = obj
    for part in parts[:-1]:
        if not isinstance(cur.get(part), dict):
            cur[part] = {}
        cur = cur[part]
    cur[parts[-1]] = value


# --------------------------------------------------------------------------- #
# skeleton / merge
# --------------------------------------------------------------------------- #
def new_skeleton(case_id, contract, note=""):
    result = copy.deepcopy(DEFAULT_RESULT)
    result["case_id"] = case_id or ""
    for field, default in (contract or {}).items():
        set_nested(result, field, default)
    for key in ("status", "sources", "uncertainty", "change_log"):
        if key not in result:
            result[key] = copy.deepcopy(DEFAULT_RESULT[key])
    result.setdefault("change_log", []).append({
        "ts": iso_now(), "action": "skeleton", "detail": note or "initial skeleton",
    })
    return result


def deep_merge(base, payload):
    for key, value in payload.items():
        if isinstance(value, dict) and isinstance(base.get(key), dict):
            deep_merge(base[key], value)
        else:
            base[key] = copy.deepcopy(value)
    return base


# --------------------------------------------------------------------------- #
# structured intermediate representations
# --------------------------------------------------------------------------- #
def new_plan():
    return {
        "schema_version": "1.0",
        "research_question": "",
        "facets": {
            "population": None, "mechanism": None, "method": None,
            "time_range": None, "comparison": None, "evidence_requirement": None,
        },
        "subquestions": [],       # {id, text, facet, dependencies[], status}
        "dependencies": [],       # {from, to, type: evidence_feed|constraint}
        "stop_policy": (
            "stop a subquestion when: (a) it has >=1 supporting or conflicting "
            "evidence card, or (b) two consecutive search actions add no new "
            "distinct source for it, or (c) the 900s / 64-request budget is reached."
        ),
    }


def new_figure_model():
    return {
        "schema_version": "1.0",
        "figures": [],   # {id, source, locator, caption, extracted_claims[]}
        "tables": [],    # {id, source, locator, caption, header[], rows[][]}
        "extractions": [],  # {id, kind, source, locator, value, unit, note}
    }


def read_jsonl(path):
    out = []
    if not path or not os.path.isfile(path):
        return out
    try:
        with open(path, "r", encoding="utf-8") as fh:
            for line in fh:
                line = line.strip()
                if not line:
                    continue
                try:
                    out.append(json.loads(line))
                except ValueError:
                    continue
    except OSError:
        pass
    return out


# --------------------------------------------------------------------------- #
# verbatim quote verification (evidence provenance)
# --------------------------------------------------------------------------- #
_WS = re.compile(r"\s+")


def _norm(text):
    return _WS.sub(" ", (text or "")).strip()


def extract_source_text(path):
    """Return (text, error) for a material path; text is None if unavailable."""
    if not path or not os.path.isfile(path):
        return None, "source file not found: %s" % path
    low = path.lower()
    if low.endswith(".pdf"):
        stem = path[:-4]
        for cand in (stem + ".txt", stem + ".md", stem + ".pdf.txt"):
            if os.path.isfile(cand):
                text = read_text(cand)
                if text:
                    return text, None
        tmp = None
        try:
            with tempfile.NamedTemporaryFile(suffix=".txt", delete=False) as tf:
                tmp = tf.name
            subprocess.run(
                ["pdftotext", path, tmp],
                check=True, capture_output=True, timeout=60,
            )
            text = read_text(tmp)
            if text:
                return text, None
            return None, "pdftotext produced empty text for %s" % path
        except Exception as exc:  # noqa: BLE001 — any tool failure degrades gracefully
            return None, "pdftotext unavailable/failed: %s" % exc
        finally:
            if tmp and os.path.isfile(tmp):
                try:
                    os.remove(tmp)
                except OSError:
                    pass
    return read_text(path), None


def verify_quote(evidence, input_dir):
    quote = (evidence.get("quote") or "").strip()
    source = evidence.get("source") or ""
    if not quote:
        return {"status": "unverifiable", "detail": "empty quote"}
    if not source:
        return {"status": "unverifiable", "detail": "missing source"}
    if re.match(r"^https?://", source, re.IGNORECASE):
        return {"status": "unverifiable", "detail": "external URL; local check skipped"}
    full = os.path.join(input_dir, source.replace("/", os.sep))
    text, err = extract_source_text(full)
    if text is None:
        return {"status": "unverifiable", "detail": err or "source text unavailable"}
    if _norm(quote) in _norm(text):
        return {"status": "verified", "detail": ""}
    return {"status": "failed", "detail": "quote not found verbatim in %s" % source}


# --------------------------------------------------------------------------- #
# evidence map / consistency
# --------------------------------------------------------------------------- #
def build_evidence_map(result, input_dir):
    emap = {
        "schema_version": "1.0",
        "generated_at": iso_now(),
        "conclusion_index": [],
        "subquestion_index": [],
        "source_index": [],
        "quote_integrity": {"verified": [], "failed": [], "unverifiable": [],
                            "total": 0},
        "orphan_evidence": [],
        "dangling_conclusion_refs": [],
    }
    rp = result.get("research_product") or {}
    conclusions = rp.get("conclusions") if isinstance(rp, dict) else []
    conclusions = conclusions or []
    for c in conclusions:
        if isinstance(c, dict):
            emap["conclusion_index"].append({
                "id": c.get("id"), "text": c.get("text", ""),
                "evidence_ids": c.get("evidence_ids", []),
            })
    evidence = result.get("evidence_matrix") or []
    ev_by_id = {}
    for e in evidence:
        if not isinstance(e, dict):
            continue
        eid = e.get("id")
        ev_by_id[eid] = e
        sq = e.get("subquestion")
        if sq and sq not in emap["subquestion_index"]:
            emap["subquestion_index"].append(sq)
        src = e.get("source")
        if src:
            hit = next((s for s in emap["source_index"] if s["source"] == src), None)
            if hit is None:
                hit = {"source": src, "count": 0}
                emap["source_index"].append(hit)
            hit["count"] += 1
        if not (e.get("quote") and str(e["quote"]).strip()):
            emap["orphan_evidence"].append(eid)
        else:
            verdict = verify_quote(e, input_dir)
            emap["quote_integrity"]["total"] += 1
            emap["quote_integrity"][verdict["status"]].append(
                {"id": eid, "detail": verdict["detail"]})
    for c in conclusions:
        if isinstance(c, dict):
            for ev in c.get("evidence_ids", []):
                if ev not in ev_by_id:
                    emap["dangling_conclusion_refs"].append(
                        {"conclusion": c.get("id"), "missing_evidence": ev})
    return emap


# --------------------------------------------------------------------------- #
# validation / selfcheck
# --------------------------------------------------------------------------- #
def validate(result, input_dir, work_dir=None):
    report = {"ok": True, "checks": [], "errors": []}

    def check(name, passed, detail=""):
        report["checks"].append({"name": name, "passed": bool(passed),
                                 "detail": detail})
        if not passed:
            report["ok"] = False
            report["errors"].append(name)

    check("case_id_present", bool(result.get("case_id")),
          "case_id=%r" % result.get("case_id"))
    check("status_valid", result.get("status") in STATUSES,
          "status=%r" % result.get("status"))

    rp = result.get("research_product")
    check("research_product", isinstance(rp, dict) and rp.get("question") is not None,
          "research_product present")
    conclusions = rp.get("conclusions", []) if isinstance(rp, dict) else []
    conclusions = conclusions or []
    check("conclusions_nonempty", isinstance(conclusions, list) and len(conclusions) > 0,
          "conclusions=%d" % len(conclusions))

    evidence = result.get("evidence_matrix") or []
    bad = []
    for e in evidence:
        if not isinstance(e, dict):
            continue
        loc = e.get("locator") or {}
        if not (isinstance(loc, dict) and loc.get("unit_type") and loc.get("unit_id")):
            bad.append("locator:%s" % e.get("id"))
        if not (e.get("quote") and str(e["quote"]).strip()):
            bad.append("quote:%s" % e.get("id"))
    check("evidence_locator_quote", not bad,
          "rows missing locator/quote: %s" % bad)

    ev_ids = {e.get("id") for e in evidence if isinstance(e, dict)}
    dangling = []
    for c in conclusions:
        if isinstance(c, dict):
            for ev in c.get("evidence_ids", []):
                if ev not in ev_ids:
                    dangling.append(ev)
    check("conclusion_refs_resolve", not dangling,
          "dangling evidence_ids=%s" % dangling)

    unc = result.get("uncertainty") or {}
    for key in ("conflicts", "biases", "gaps", "undetermined"):
        check("uncertainty.%s" % key, key in unc, "present" if key in unc else "missing")
    check("sources_list", isinstance(result.get("sources"), list), "sources list")
    check("change_log_list", isinstance(result.get("change_log"), list), "change_log list")

    emap = build_evidence_map(result, input_dir)
    failed = emap["quote_integrity"]["failed"]
    check("quote_integrity_verified", len(failed) == 0,
          "failed quotes=%s" % [f["id"] for f in failed])

    if work_dir:
        cards = read_jsonl(os.path.join(work_dir, "evidence_cards.jsonl"))
        card_ids = {c.get("id") for c in cards if isinstance(c, dict)}
        if card_ids:
            missing = sorted(card_ids - ev_ids)
            extra = sorted(ev_ids - card_ids)
            check("matrix_matches_cards", not missing,
                  "cards missing from evidence_matrix=%s" % missing)
            if extra:
                check("cards_cover_matrix", True,
                      "matrix ids not in cards (manual additions)=%s" % extra)

    report["evidence_map"] = emap
    return report


# --------------------------------------------------------------------------- #
# report / aggregation
# --------------------------------------------------------------------------- #
def aggregate_work(work_dir):
    agg = {"trace_steps": 0, "evidence_cards": 0, "subquestions": 0,
           "figures": 0, "tables": 0, "plan_found": False}
    plan = os.path.join(work_dir, "plan.json")
    if os.path.isfile(plan):
        obj, _, _ = load_json(plan)
        if isinstance(obj, dict):
            agg["plan_found"] = True
            agg["subquestions"] = len(obj.get("subquestions") or [])
    fm = os.path.join(work_dir, "figure_model.json")
    if os.path.isfile(fm):
        obj, _, _ = load_json(fm)
        if isinstance(obj, dict):
            agg["figures"] = len(obj.get("figures") or [])
            agg["tables"] = len(obj.get("tables") or [])
    for name, key in (("trace.jsonl", "trace_steps"),
                      ("evidence_cards.jsonl", "evidence_cards")):
        path = os.path.join(work_dir, name)
        if os.path.isfile(path):
            try:
                with open(path, "r", encoding="utf-8") as fh:
                    agg[key] = sum(1 for line in fh if line.strip())
            except OSError:
                pass
    return agg


def build_report(result, emap, agg):
    lines = ["# 深度研究产物报告", "",
             "- case_id: `%s`" % (result.get("case_id") or "(空)"),
             "- status: `%s`" % result.get("status"),
             "- runtime_seconds: %s" % result.get("runtime_seconds"),
             ""]
    rp = result.get("research_product") or {}
    lines += ["## 研究问题", "", str(rp.get("question") or "(未填)"), "",
              "## 综合结论", "", str(rp.get("summary") or "(未填)"), ""]
    conclusions = rp.get("conclusions") or []
    if conclusions:
        lines += ["### 结论清单", ""]
        for c in conclusions:
            if isinstance(c, dict):
                lines.append("- [%s] %s（证据: %s，强度: %s）"
                             % (c.get("id"), c.get("text"),
                                ", ".join(c.get("evidence_ids") or []),
                                c.get("strength")))
        lines.append("")
    evidence = result.get("evidence_matrix") or []
    if evidence:
        lines += ["## 证据矩阵（locator + 逐字 quote）", ""]
        lines.append("| id | 子问题 | 来源 | locator | 判断 | quote |")
        lines.append("|---|---|---|---|---|---|")
        for e in evidence:
            if isinstance(e, dict):
                loc = e.get("locator") or {}
                lines.append("| %s | %s | %s | %s %s | %s | %s |"
                             % (e.get("id"), e.get("subquestion"), e.get("source"),
                                loc.get("unit_type"), loc.get("unit_id"),
                                e.get("judgment"),
                                (e.get("quote") or "")[:80]))
        lines.append("")
    qi = emap.get("quote_integrity") or {}
    lines += ["## 逐字回源校验", "",
              "- verified: %d" % len(qi.get("verified") or []),
              "- failed: %d" % len(qi.get("failed") or []),
              "- unverifiable: %d" % len(qi.get("unverifiable") or []), ""]
    unc = result.get("uncertainty") or {}
    for key, label in (("conflicts", "冲突证据"), ("biases", "偏倚"),
                       ("gaps", "研究空白"), ("undetermined", "无法确定项")):
        items = unc.get(key) or []
        lines += ["## %s" % label, ""]
        if items:
            for it in items:
                lines.append("- %s" % (json.dumps(it, ensure_ascii=False)
                                       if not isinstance(it, str) else it))
        else:
            lines.append("（无）")
        lines.append("")
    ph = result.get("pending_human") or []
    lines += ["## 待人工确认", ""]
    lines += (["- %s" % x for x in ph] if ph else ["（无）"]) + [""]
    lines += ["## 中间表示统计", "",
              "- 子问题: %s" % agg.get("subquestions"),
              "- 工具调用记录: %s" % agg.get("trace_steps"),
              "- 证据卡: %s" % agg.get("evidence_cards"),
              "- 图/表抽取: %s / %s" % (agg.get("figures"), agg.get("tables")), ""]
    lim = result.get("limitations") or []
    if lim:
        lines += ["## 局限", ""] + ["- %s" % x for x in lim] + [""]
    return "\n".join(lines)
