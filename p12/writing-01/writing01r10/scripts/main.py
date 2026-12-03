#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""main.py — fact-ledger-writing Skill 的统一入口（纯标准库）。

在 Skill 根目录（/skills/weekly-skill）用相对路径调用：

  python3 scripts/main.py init      --input /input --output /app/output --work /app/work
  python3 scripts/main.py scaffold  --plan /app/work/plan.json --ledger /app/work/ledger.json \\
                                    --output /app/output/manuscript.md
  python3 scripts/main.py audit     --draft /app/output/manuscript.md --ledger /app/work/ledger.json \\
                                    --biblio /app/work/bibliography.json --plan /app/work/plan.json \\
                                    --result /app/output/result.json --work /app/work
  python3 scripts/main.py selfcheck

职责边界：本脚本只做骨架落盘、骨架组装与确定性审计；科研内容（事实抽取、正文撰写）
由执行 Agent 依据 SKILL.md 完成。任何子命令不生成虚构数据。
"""
from __future__ import annotations

import argparse
import json
import os
import sys
import time
from types import SimpleNamespace

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)

import core  # noqa: E402
import audit  # noqa: E402


def do_init(args):
    t0 = time.time()
    files, skipped, scan_errs = core.scan_input(args.input)
    case_obj, case_path, case_errs = core.load_case(args.input)
    case_abs = os.path.abspath(case_path) if case_path else None
    files = [f for f in files if os.path.abspath(f.get("abs", "")) != case_abs]

    result = core.result_skeleton(case_obj, case_path)
    all_errs = list(scan_errs) + list(case_errs)

    if case_path is not None and case_obj is None:
        result["status"] = "input_error"
        all_errs.append("case contract exists but is unreadable")
        core.log_change(result, "init", "unreadable case contract -> input_error")
    elif case_obj is None:
        if files:
            result["status"] = "input_error"
            all_errs.append("materials present but no readable case contract")
            core.log_change(result, "init", "materials without contract -> input_error")
        else:
            result["status"] = "insufficient_evidence"
            all_errs.append("empty input: no materials and no case contract")
            core.log_change(result, "init", "empty input -> insufficient_evidence")
    elif not files:
        result["status"] = "insufficient_evidence"
        core.log_change(result, "init", "contract present but no materials -> insufficient_evidence")
    else:
        result["status"] = "partial"
        core.log_change(result, "init", "skeleton written; materials=%d skipped=%d" % (len(files), len(skipped)))

    result["errors"] = list(all_errs)
    result["degradations"] = list(all_errs)
    result["runtime"]["seconds"] = round(time.time() - t0, 1)

    # 关键产物先落盘：即使后续写盘失败也留下合法 result.json
    core.write_json(os.path.join(args.output, "result.json"), result)

    work_writes = [
        ("materials.json", {"schema": core.SCHEMA["material_index"], "files": files,
                            "skipped": skipped, "errors": all_errs, "case_path": case_path}),
        ("ledger.json", core.empty_ledger()),
        ("bibliography.json", core.empty_bibliography()),
        ("plan.json", core.empty_plan()),
    ]
    for name, obj in work_writes:
        try:
            core.write_json(os.path.join(args.work, name), obj)
        except OSError as exc:
            all_errs.append("write failed %s: %s" % (name, exc))
            result["errors"] = list(all_errs)
            core.write_json(os.path.join(args.output, "result.json"), result)

    return {"case_id": result["case_id"], "status": result["status"],
            "materials": len(files), "skipped": len(skipped),
            "contract_fields": core.contract_fields(case_obj), "errors": all_errs}


def scaffold_text(plan, ledger):
    lines = ["# %s" % (plan.get("title") or "Untitled manuscript"), "",
             "<!-- 骨架由 fact-ledger-writing 生成；保留标题层级与 [S:]/[C:] 标记并填充正文，缺失处写 [缺失]/[待确认]。 -->", ""]
    facts_by_id = {c.get("id"): c for c in ledger.get("claims", []) if isinstance(c, dict)}
    for s in plan.get("sections", []):
        if not isinstance(s, dict):
            continue
        heading = s.get("title") or s.get("id") or "Section"
        lines.append("## " + heading)
        lines.append("")
        assigned = [f for f in (s.get("facts") or []) if f in facts_by_id]
        if assigned:
            lines.append("<!-- 本节省略应承载事实：%s -->" % ", ".join(assigned))
        lines.append("")
        lines.append("")
    figs = plan.get("figure_ids") or []
    tabs = plan.get("table_ids") or []
    if figs or tabs:
        lines.append("## 图表")
        lines.append("")
        for i, fid in enumerate(figs, 1):
            lines.append("**Figure %d**（%s）：<!-- 图注：挂 [S:] 标记并注明来源 -->" % (i, fid))
            lines.append("")
        for i, tid in enumerate(tabs, 1):
            lines.append("**Table %d**（%s）：<!-- 表注：挂 [S:] 标记并注明来源 -->" % (i, tid))
            lines.append("")
    if plan.get("declarations"):
        lines.append("## 声明与数据可得性")
        lines.append("")
        for d in plan.get("declarations", []):
            name = d if isinstance(d, str) else (d.get("title") or d.get("id") or d.get("name"))
            if name:
                lines.append("**%s**：<!-- 填写内容；缺失处写 [缺失] -->" % name)
                lines.append("")
    return "\n".join(lines) + "\n"


def do_scaffold(args):
    plan, perrs = core.read_json(args.plan, core.empty_plan())
    ledger, lerrs = core.read_json(args.ledger, core.empty_ledger())
    core.write_text(args.output, scaffold_text(plan, ledger))
    return {"output": args.output, "sections": len(plan.get("sections", [])),
            "errors": list(perrs) + list(lerrs)}


def do_audit(args):
    t0 = time.time()
    draft = core.read_text(args.draft) or ""
    ledger, _ = core.read_json(args.ledger, core.empty_ledger())
    biblio, _ = core.read_json(args.biblio, core.empty_bibliography())
    plan, _ = core.read_json(args.plan, core.empty_plan())
    result, _ = core.read_json(args.result, None)
    if not isinstance(result, dict):
        result = core.result_skeleton(None, args.result)

    report = audit.run_audit(draft, ledger, biblio, plan)
    core.write_json(os.path.join(args.work, "audit_report.json"), report)

    if os.path.isfile(args.draft) and draft.strip():
        result["deliverable"] = "manuscript.md"
    elif not result.get("deliverable"):
        result["deliverable"] = None

    result = audit.merge_report(result, ledger, biblio, plan, report, t0)
    core.write_json(args.result, result)
    return {"status": result["status"], "errors": len(report["errors"]),
            "warnings": len(report["warnings"]), "notes": len(report["notes"]),
            "flags": len(report["flags"])}


def do_selfcheck():
    import shutil
    import tempfile
    problems = []
    base = tempfile.mkdtemp(prefix="fldg-selftest-")
    try:
        inp = os.path.join(base, "input")
        out = os.path.join(base, "output")
        work = os.path.join(base, "work")
        os.makedirs(os.path.join(inp, "materials"))

        case = {"id": "demo-case", "output_contract": {"deliverable": "string", "fact_source_map": "list", "version_limits": "object"}}
        core.write_json(os.path.join(inp, "case.json"), case)
        core.write_text(os.path.join(inp, "materials", "notes.md"),
                        "## demo material\n\nThe measured latency was 12.3 ms (n=40).\n")

        r = do_init(SimpleNamespace(input=inp, output=out, work=work))
        if r["status"] != "partial":
            problems.append("init status %s != partial" % r["status"])
        result, _ = core.read_json(os.path.join(out, "result.json"), None)
        if not isinstance(result, dict) or result.get("case_id") != "demo-case":
            problems.append("init result.json missing case_id")

        ledger, _ = core.read_json(os.path.join(work, "ledger.json"), core.empty_ledger())
        ledger["claims"] = [{
            "id": "S1", "type": "number", "text": "measured latency 12.3 ms, n=40",
            "locator": "materials/notes.md#L3", "quote": "measured latency was 12.3 ms (n=40)",
            "citations": ["C1"], "section": "results", "status": "confirmed",
        }]
        core.write_json(os.path.join(work, "ledger.json"), ledger)

        biblio, _ = core.read_json(os.path.join(work, "bibliography.json"), core.empty_bibliography())
        biblio["entries"] = [{"key": "C1", "authors": "Doe, J.", "year": "2024", "title": "Example",
                              "journal": "J. Demo", "volume": "1", "issue": "2", "pages": "3-4",
                              "doi": "unknown", "source_locator": "materials/notes.md#L1"}]
        core.write_json(os.path.join(work, "bibliography.json"), biblio)

        plan, _ = core.read_json(os.path.join(work, "plan.json"), core.empty_plan())
        plan["title"] = "Demo paper"
        plan["sections"] = [
            {"id": "abstract", "title": "Abstract", "required": True, "facts": ["S1"]},
            {"id": "results", "title": "Results", "required": True, "facts": ["S1"]},
        ]
        plan["declarations"] = ["data_availability"]
        core.write_json(os.path.join(work, "plan.json"), plan)

        r = do_scaffold(SimpleNamespace(plan=os.path.join(work, "plan.json"),
                                        ledger=os.path.join(work, "ledger.json"),
                                        output=os.path.join(out, "manuscript.md")))
        draft = core.read_text(os.path.join(out, "manuscript.md")) or ""
        if "Abstract" not in draft or "Results" not in draft:
            problems.append("scaffold missing sections")

        draft = ("# Demo paper\n\n## Abstract\n\nWe measured 12.3 ms [S:S1] in n=40 [S:S1]. See [C:C1].\n\n"
                 "## Results\n\nLatency was 12.3 ms [S:S1].\n\n"
                 "## 声明与数据可得性\n\n**data availability**: [缺失]\n")
        core.write_text(os.path.join(out, "manuscript.md"), draft)

        r = do_audit(SimpleNamespace(draft=os.path.join(out, "manuscript.md"),
                                     ledger=os.path.join(work, "ledger.json"),
                                     biblio=os.path.join(work, "bibliography.json"),
                                     plan=os.path.join(work, "plan.json"),
                                     result=os.path.join(out, "result.json"),
                                     work=work))
        if r["errors"] != 0:
            problems.append("audit errors=%d" % r["errors"])
        result, _ = core.read_json(os.path.join(out, "result.json"), None)
        if result.get("status") != "complete":
            problems.append("expected complete, got %s" % result.get("status"))

        inp2 = os.path.join(base, "empty")
        os.makedirs(inp2)
        r2 = do_init(SimpleNamespace(input=inp2, output=os.path.join(base, "out2"),
                                     work=os.path.join(base, "work2")))
        if r2["status"] != "insufficient_evidence":
            problems.append("empty input status %s" % r2["status"])

        inp3 = os.path.join(base, "bad")
        os.makedirs(inp3)
        core.write_text(os.path.join(inp3, "case.json"), "{not valid json")
        r3 = do_init(SimpleNamespace(input=inp3, output=os.path.join(base, "out3"),
                                     work=os.path.join(base, "work3")))
        res3, _ = core.read_json(os.path.join(base, "out3", "result.json"), None)
        if not isinstance(res3, dict):
            problems.append("bad json produced no valid result.json")
        elif res3.get("status") != "input_error":
            problems.append("bad json status %s" % res3.get("status"))
    finally:
        shutil.rmtree(base, ignore_errors=True)
    return {"ok": not problems, "problems": problems}


def main(argv=None) -> int:
    ap = argparse.ArgumentParser(prog="main.py", description="fact-ledger-writing Skill：台账先行、组装成稿、静态审计")
    sub = ap.add_subparsers(dest="cmd", required=True)

    p_init = sub.add_parser("init", help="落盘 result.json 骨架 + 三份中间表示")
    p_init.add_argument("--input", default="/input")
    p_init.add_argument("--output", default="/app/output")
    p_init.add_argument("--work", default="/app/work")

    p_sc = sub.add_parser("scaffold", help="由 draft-plan 生成结构完整的稿件骨架")
    p_sc.add_argument("--plan", required=True)
    p_sc.add_argument("--ledger", required=True)
    p_sc.add_argument("--output", required=True)

    p_au = sub.add_parser("audit", help="台账/文献/稿件/章节四层校验并合并到 result.json")
    p_au.add_argument("--draft", required=True)
    p_au.add_argument("--ledger", required=True)
    p_au.add_argument("--biblio", required=True)
    p_au.add_argument("--plan", required=True)
    p_au.add_argument("--result", required=True)
    p_au.add_argument("--work", default="/app/work")

    sub.add_parser("selfcheck", help="最小夹具自检，退出码 0 表示通过")

    args = ap.parse_args(argv)
    try:
        if args.cmd == "init":
            r = do_init(args)
        elif args.cmd == "scaffold":
            r = do_scaffold(args)
        elif args.cmd == "audit":
            r = do_audit(args)
        elif args.cmd == "selfcheck":
            rep = do_selfcheck()
            print(json.dumps(rep, ensure_ascii=False, indent=2))
            return 0 if rep.get("ok") else 1
        print(json.dumps(r, ensure_ascii=False, indent=2))
        return 0
    except Exception as exc:  # noqa: BLE001
        print(json.dumps({"ok": False, "error": str(exc)}, ensure_ascii=False))
        return 2


if __name__ == "__main__":
    sys.exit(main())
