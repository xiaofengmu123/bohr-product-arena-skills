#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""selftest.py — 最小夹具全流程自检（退出码 0 = 通过）。

覆盖：正常建表全流程 + 空目录 + 坏 JSON + 缺输入 三种降级场景，
均须写合法 result.json、不抛异常、状态诚实。
"""
from __future__ import annotations

import json
import os
import sys
import tempfile

HERE = os.path.dirname(os.path.abspath(__file__))
if HERE not in sys.path:
    sys.path.insert(0, HERE)

import core_impl  # noqa: E402

for _stream in (sys.stdout, sys.stderr):
    try:
        _stream.reconfigure(encoding="utf-8", errors="replace")
    except (AttributeError, ValueError, OSError):
        pass


def _check(name, cond, detail=""):
    return {"name": name, "ok": bool(cond), "detail": detail}


def run_happy_path():
    tmp = tempfile.mkdtemp(prefix="term_happy_")
    inp, out, work = (os.path.join(tmp, d) for d in ("input", "output", "work"))
    core_impl.ensure_dir(inp)
    core_impl.write_json(os.path.join(inp, "case.json"), {
        "id": "happy-case", "task": "正常建表",
        "output_contract": dict(core_impl.DEFAULT_OUTPUT_CONTRACT),
    })
    core_impl.write_text(os.path.join(inp, "task.md"), "# 正常任务\n")
    boot = core_impl.bootstrap_result(inp, out, work)
    ok = boot["case_id"] == "happy-case"

    core_impl.write_json(os.path.join(out, "terms.json"), {
        "T01": {"term_id": "T01", "zh": "比表面积", "en": "specific surface area",
                "sub_domain": "孔结构表征", "definition_zh": "单位质量固体总表面积。",
                "definition_en": "Total surface area per unit mass.",
                "usage_boundary": "粉体/多孔材料", "aliases_zh": [], "aliases_en": ["SSA"],
                "evidence_ids": ["E01"], "status": "collected", "review_status": "pending_review"}})
    core_impl.write_json(os.path.join(out, "sources.json"), {
        "SRC01": {"source_id": "SRC01", "type": "paper", "title": "示例",
                  "authors": "甲", "year": 2026, "journal": "刊", "doi": None,
                  "locator_base": "source-cards/SRC01.md", "read_scope": "abstract", "status": "read"}})
    core_impl.write_json(os.path.join(out, "evidence.json"), {
        "E01": {"evidence_id": "E01", "source_id": "SRC01", "term_ids": ["T01"],
                "quote": "比表面积指单位质量固体总表面积。",
                "locator": "source-cards/SRC01.md#L1", "read_scope": "abstract",
                "concept_match": "match", "note": ""}})
    core_impl.write_json(os.path.join(out, "pending.json"), [])
    core_impl.write_json(os.path.join(out, "changes.json"), [])
    core_impl.write_json(os.path.join(out, "run-log.json"), {
        "case_id": "happy-case", "started_at": core_impl.now_iso(),
        "finished_at": core_impl.now_iso(),
        "steps": [{"ts": core_impl.now_iso(), "step": "evidence", "note": "自检"}],
        "tools_used": ["selftest"], "unfinished": [], "notes": []})
    core_impl.write_text(os.path.join(out, "summary.md"),
                         "# 摘要\n适用范围：夹具。核验：通过。待补证：无。\n")

    ev = core_impl.validate_evidence_cmd(out, os.path.join(work, "material_index.json"), work)
    chk = core_impl.check_consistency(out, os.path.join(work, "material_index.json"), work,
                                      result_path=os.path.join(out, "result.json"))
    merged = core_impl.merge_reports(os.path.join(out, "result.json"), out, work)
    final, err = core_impl.read_json(os.path.join(out, "result.json"))
    keys_ok = err is None and all(k in final for k in core_impl.DEFAULT_OUTPUT_CONTRACT) and \
        all(k in final for k in core_impl.FIXED_FIELDS)
    return _check("happy_path", ok and ev["ok"] and chk["ok"]
                  and merged["status"] == "complete" and keys_ok,
                  "ev_err=%s chk_err=%s status=%s" % (ev.get("errors"), chk.get("errors"),
                                                       merged["status"]))


def run_empty_input():
    tmp = tempfile.mkdtemp(prefix="term_empty_")
    inp, out, work = (os.path.join(tmp, d) for d in ("input", "output", "work"))
    core_impl.ensure_dir(inp)
    boot = core_impl.bootstrap_result(inp, out, work)
    r, err = core_impl.read_json(os.path.join(out, "result.json"))
    return _check("empty_input", err is None and r.get("status") == "insufficient_evidence",
                  "status=%s" % (r or {}).get("status"))


def run_bad_json():
    tmp = tempfile.mkdtemp(prefix="term_badjson_")
    inp, out, work = (os.path.join(tmp, d) for d in ("input", "output", "work"))
    core_impl.ensure_dir(inp)
    core_impl.write_text(os.path.join(inp, "case.json"), "{ not valid json ")
    boot = core_impl.bootstrap_result(inp, out, work)
    r, err = core_impl.read_json(os.path.join(out, "result.json"))
    return _check("bad_json", err is None and r.get("status") in ("input_error", "partial"),
                  "status=%s" % (r or {}).get("status"))


def run_missing_input():
    tmp = tempfile.mkdtemp(prefix="term_noinput_")
    out, work = (os.path.join(tmp, d) for d in ("output", "work"))
    boot = core_impl.bootstrap_result(os.path.join(tmp, "nonexistent"), out, work)
    r, err = core_impl.read_json(os.path.join(out, "result.json"))
    return _check("missing_input", err is None and r.get("status") == "insufficient_evidence",
                  "status=%s" % (r or {}).get("status"))


def main():
    checks = [
        run_happy_path(),
        run_empty_input(),
        run_bad_json(),
        run_missing_input(),
    ]
    report = {"ok": all(c["ok"] for c in checks), "checks": checks}
    print(json.dumps(report, ensure_ascii=False, indent=2))
    return 0 if report["ok"] else 1


if __name__ == "__main__":
    sys.exit(main())
