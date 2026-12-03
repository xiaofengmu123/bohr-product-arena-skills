#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""main: 科研公式解析与数学推理 Skill 的确定性编排入口（仅标准库）。

职责：发现输入 -> 读取 case.json/task.md -> 立即落盘 partial 骨架 ->
抽取公式目录 -> 符号清点/一致性/数值核验 -> 回填 output_contract ->
写 result.json 及可编辑产物 -> 自检。

用法：
  python3 -B scripts/main.py --input /input --output /app/output --work /app/work
  python3 -B scripts/main.py --help
  python3 -B scripts/main.py selftest          # 跑自检，退出码 0=通过
"""

import argparse
import datetime
import json
import os
import sys

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import formula_core as fc

DEFAULT_INPUT = "/input"
DEFAULT_OUTPUT = "/app/output"
DEFAULT_WORK = "/app/work"
MAX_FILE_BYTES = 2 * 1024 * 1024

_STATUS = ("ok", "partial", "insufficient_evidence", "input_error")


def now_iso():
    return datetime.datetime.now(datetime.timezone.utc).isoformat()


# ---------------------------------------------------------------------------
# 输入发现与容错读取
# ---------------------------------------------------------------------------
def read_text_tolerant(path):
    for enc in ("utf-8-sig", "utf-8", "latin-1"):
        try:
            with open(path, "r", encoding=enc) as fh:
                return fh.read(), None
        except (UnicodeDecodeError, UnicodeError):
            continue
        except OSError as exc:
            return None, str(exc)
    return None, "bad encoding"


def read_json_tolerant(path):
    text, err = read_text_tolerant(path)
    if err:
        return None, err
    try:
        return json.loads(text), None
    except (ValueError, TypeError) as exc:
        return None, "bad json: %s" % exc


def discover(input_dir):
    """扫描输入目录，返回 [ {path, name, kind, size, reason} ]，超限跳过。"""
    files = []
    if not os.path.isdir(input_dir):
        return files, ["input dir not found: %s" % input_dir]
    for root, _dirs, names in os.walk(input_dir):
        for name in sorted(names):
            p = os.path.join(root, name)
            try:
                size = os.path.getsize(p)
            except OSError:
                continue
            rel = os.path.relpath(p, input_dir).replace(os.sep, "/")
            entry = {"path": p, "name": name, "rel": rel, "size": size, "kind": "other"}
            if size > MAX_FILE_BYTES:
                entry["kind"] = "skipped"
                entry["reason"] = "size > 2MB"
                files.append(entry)
                continue
            entry["kind"] = sniff_kind(p)
            files.append(entry)
    return files, []


def sniff_kind(path):
    try:
        with open(path, "rb") as fh:
            head = fh.read(16)
    except OSError:
        return "other"
    if head.startswith(b"%PDF-"):
        return "pdf"
    if head.startswith(b"\x89PNG"):
        return "image"
    if head.startswith(b"\xff\xd8"):
        return "image"
    if head.startswith(b"<?xml") or b"<math" in head or b"<article" in head:
        return "xml"
    return "text"


def pick(files, kind):
    return [f for f in files if f["kind"] == kind]


def find_case(files):
    for f in files:
        if f["name"].lower() in ("case.json",) or f["rel"].lower().endswith("case.json"):
            return f
    return None


def find_task(files):
    for f in files:
        if f["name"].lower() in ("task.md",) or f["rel"].lower().endswith("task.md"):
            return f
    return None


def find_xml(files):
    return [f for f in files if f["kind"] == "xml" or f["name"].lower().endswith(".xml")]


# ---------------------------------------------------------------------------
# 骨架
# ---------------------------------------------------------------------------
def empty_contract():
    return {"answer": None}


def get_case_id(case, case_file):
    for key in ("case_id", "id", "caseId", "armiId"):
        if isinstance(case, dict) and case.get(key):
            return str(case[key])
    if case_file:
        return os.path.splitext(os.path.basename(case_file["path"]))[0]
    return "unknown"


def get_contract(case):
    if isinstance(case, dict) and isinstance(case.get("output_contract"), dict):
        return case["output_contract"]
    return empty_contract()


def skeleton(case_id, contract, errors=None, degradations=None):
    return {
        "case_id": case_id,
        "status": "insufficient_evidence",
        "task": "公式解析与数学推理",
        "formulas": [],
        "variables": [],
        "derivation": [],
        "verification": [],
        "answer": None,
        "sources": [],
        "uncertainty": {"not_reported": [], "conflicts": [], "low_confidence": []},
        "pending_human": [],
        "errors": errors or [],
        "degradations": degradations or [],
        "limitations": [],
        "runtime": {"started_at": now_iso(), "budget_seconds": 900, "budget_requests": 64},
        "change_log": [{"at": now_iso(), "action": "bootstrap", "note": "落盘 partial 骨架"}],
        "_contract_keys": list(contract.keys()),
    }


# ---------------------------------------------------------------------------
# 抽取
# ---------------------------------------------------------------------------
def extract_all(xml_files):
    formulas, errors = [], []
    for f in xml_files:
        text, err = read_text_tolerant(f["path"])
        if err:
            errors.append("无法读取 %s: %s" % (f["rel"], err))
            continue
        origin = "source-formulas" if "source-formula" in f["rel"].lower() else "publisher-xml"
        items, item_errs = fc.extract_formulas(text, origin=origin, path=f["rel"])
        formulas.extend(items)
        errors.extend(item_errs)
    # 去重：同一 latex 与 locator 只保留一次（tex-math 优先）
    seen, dedup = set(), []
    for it in formulas:
        key = (it["latex"], it["locator"])
        if key in seen:
            continue
        seen.add(key)
        dedup.append(it)
    return dedup, errors


def build_variables(formulas, agent_fills):
    variables = agent_fills.get("variables") or []
    if not variables:
        inventory = fc.inventory_from_latex([f["latex"] for f in formulas])
        variables = [
            {"symbol": i["symbol"], "latex": i["latex"], "name": None,
             "unit": None, "range": None, "definition": None,
             "kind": "auto", "evidence": None, "locator": None}
            for i in inventory
        ]
    return variables


def default_answer(formulas):
    if len(formulas) == 1:
        return formulas[0]
    if formulas:
        return {"formula_count": len(formulas), "formulas": formulas}
    return None


# ---------------------------------------------------------------------------
# 契约回填
# ---------------------------------------------------------------------------
_ARTIFACT = {
    "formula": lambda r: r["formulas"][0] if len(r["formulas"]) == 1 else r["formulas"],
    "formulas": lambda r: r["formulas"],
    "formulacatalog": lambda r: r["formulas"],
    "variables": lambda r: r["variables"],
    "variabletable": lambda r: r["variables"],
    "symboltable": lambda r: r["variables"],
    "symbols": lambda r: r["variables"],
    "derivation": lambda r: r["derivation"],
    "derivations": lambda r: r["derivation"],
    "derivationsteps": lambda r: r["derivation"],
    "verification": lambda r: r["verification"],
    "checks": lambda r: r["verification"],
    "numericalcheck": lambda r: r["verification"],
    "answer": lambda r: r["answer"],
}


def _norm(key):
    return "".join(ch for ch in key.lower() if ch.isalnum())


def fill_contract(result, contract, agent_fills):
    """把 output_contract 的全部键原样回填到顶层；未知键保留、缺值降级。"""
    for key, spec in contract.items():
        nk = _norm(key)
        if nk in _ARTIFACT:
            result[key] = _ARTIFACT[nk](result)
        elif isinstance(agent_fills, dict) and key in agent_fills:
            result[key] = agent_fills[key]
        elif isinstance(spec, list):
            result[key] = []
        elif isinstance(spec, dict):
            result[key] = {}
        else:
            result[key] = None
    return result


def deep_merge(base, override):
    if not isinstance(base, dict) or not isinstance(override, dict):
        return override
    out = dict(base)
    for k, v in override.items():
        if k in out and isinstance(out[k], dict) and isinstance(v, dict):
            out[k] = deep_merge(out[k], v)
        else:
            out[k] = v
    return out


# ---------------------------------------------------------------------------
# 状态判定与结果定稿
# ---------------------------------------------------------------------------
def decide_status(result, formulas, n_inputs, case_ok, agent_filled):
    if not n_inputs:
        return "insufficient_evidence"
    if not case_ok:
        return "input_error"
    if result.get("errors"):
        if not formulas:
            return "input_error"
        return "partial"
    if not formulas:
        return "insufficient_evidence"
    if not agent_filled:
        # 脚本骨架已产出，变量定义/推导/核验待 Agent 阶段 2 回填
        return "partial"
    if result["uncertainty"]["not_reported"] or result["uncertainty"]["conflicts"]:
        return "partial"
    return "ok"


def finalize(result, formulas, variables, checks, cross, agent_fills):
    result["formulas"] = formulas
    result["variables"] = variables
    result["verification"] = checks
    result["answer"] = default_answer(formulas)
    # 不确定性
    unc = result["uncertainty"]
    for s in cross.get("undefined_symbols", []):
        unc["not_reported"].append(
            {"field": "variable:%s" % s["symbol"], "reason": "符号在公式中出现但未在原文找到定义",
             "occurrences": s.get("occurrences")})
    for d in cross.get("duplicate_symbols", []):
        unc["conflicts"].append({"field": "variable:%s" % d["symbol"],
                                 "reason": "同一符号出现多个定义，需人工裁决"})
    for defn in fc.extract_definitions(result.get("extracted_text", "") or ""):
        unc["low_confidence"].append({"field": "variable:%s" % defn["symbol"],
                                      "reason": "启发式抽取的定义待核验"})
    # 派生步骤与证据由 Agent 提供
    result["derivation"] = agent_fills.get("derivation") or []
    result["sources"] = agent_fills.get("sources") or _formula_sources(formulas)
    result["pending_human"] = agent_fills.get("pending_human") or _pending(unc, formulas)
    return result


def _formula_sources(formulas):
    return [{"locator": f["locator"], "quote": f["latex"], "type": "formula",
             "source_id": f["source_id"], "source_file": f["source_file"]}
            for f in formulas]


def _pending(unc, formulas):
    pend = []
    if not formulas:
        pend.append({"item": "formulas", "reason": "输入中未发现可解析的公式表示（MathML/TeX）",
                     "action": "检查是否仅有扫描件，改用 OCR 或标记 insufficient_evidence"})
    for item in unc["not_reported"]:
        pend.append({"item": item["field"], "reason": item["reason"],
                     "action": "回到原文定位该符号定义并回填"})
    return pend


# ---------------------------------------------------------------------------
# 落盘
# ---------------------------------------------------------------------------
def write_json(path, obj):
    with open(path, "w", encoding="utf-8") as fh:
        json.dump(obj, fh, ensure_ascii=False, indent=2)
        fh.write("\n")


def write_outputs(result, formulas, cross, output_dir):
    os.makedirs(output_dir, exist_ok=True)
    result["change_log"].append({"at": now_iso(), "action": "finalize", "note": "定稿"})
    write_json(os.path.join(output_dir, "result.json"), result)
    # 结构产物
    structure = {"formulas": result["formulas"], "variables": result["variables"],
                 "verification": result["verification"], "derivation": result["derivation"],
                 "paragraphs": result.get("paragraphs", []),
                 "crosscheck": cross, "contract_keys": result.get("_contract_keys", [])}
    write_json(os.path.join(output_dir, "structure.json"), structure)
    # 公式目录（人类可读）
    lines = ["# 公式目录", "", "> 本文件由 scripts/main.py 生成，可直接编辑后作为核验依据。", ""]
    for i, f in enumerate(formulas, 1):
        lines.append("## %d. `%s`" % (i, f.get("locator") or "?"))
        lines.append("")
        lines.append("```latex")
        lines.append(f["latex"])
        lines.append("```")
        lines.append("- 来源: `%s`（%s / %s）" % (
            f.get("source_file") or "?", f.get("origin") or "?", f.get("kind") or "?"))
        lines.append("")
    with open(os.path.join(output_dir, "formulas.md"), "w", encoding="utf-8") as fh:
        fh.write("\n".join(lines))
    # 摘要
    report = ["# 运行报告", "", "- case_id: `%s`" % result.get("case_id"),
              "- status: `%s`" % result.get("status"),
              "- 公式数: %d" % len(formulas),
              "- 变量数: %d" % len(result.get("variables") or []),
              "- 未定义符号: %d" % len(result.get("uncertainty", {}).get("not_reported", [])),
              "- 冲突: %d" % len(result.get("uncertainty", {}).get("conflicts", [])),
              "", "## 限制", ""]
    for lim in result.get("limitations") or []:
        report.append("- %s" % lim)
    report.append("")
    with open(os.path.join(output_dir, "report.md"), "w", encoding="utf-8") as fh:
        fh.write("\n".join(report))
    return result


# ---------------------------------------------------------------------------
# 自检 / 校验
# ---------------------------------------------------------------------------
def verify(result):
    issues = []
    if not isinstance(result, dict):
        return ["result 不是对象"]
    if not result.get("case_id"):
        issues.append("缺 case_id")
    if result.get("status") not in _STATUS:
        issues.append("非法 status: %r" % result.get("status"))
    for field in ("sources", "uncertainty", "change_log"):
        if field not in result:
            issues.append("缺字段 %s" % field)
    if not isinstance(result.get("sources"), list):
        issues.append("sources 不是数组")
    if not isinstance(result.get("change_log"), list) or not result.get("change_log"):
        issues.append("change_log 为空或非数组")
    unc = result.get("uncertainty") or {}
    for key in ("not_reported", "conflicts", "low_confidence"):
        if key not in unc or not isinstance(unc.get(key), list):
            issues.append("uncertainty.%s 缺失或非数组" % key)
    return issues


# ---------------------------------------------------------------------------
# 主流程
# ---------------------------------------------------------------------------
def run(input_dir, output_dir, work_dir):
    os.makedirs(output_dir, exist_ok=True)
    os.makedirs(work_dir, exist_ok=True)
    files, discover_errs = discover(input_dir)
    case_file = find_case(files)
    task_file = find_task(files)

    case, case_err = (read_json_tolerant(case_file["path"]) if case_file else (None, "缺 case.json"))
    case_ok = isinstance(case, dict) and not case_err
    contract = get_contract(case) if case_ok else empty_contract()
    case_id = get_case_id(case, case_file)

    errors = list(discover_errs)
    degradations = []
    for f in files:
        if f.get("kind") == "skipped":
            degradations.append("跳过 %s: %s" % (f["rel"], f.get("reason", "超限")))
    if case_err:
        errors.append("case.json: %s" % case_err)
    if case is None:
        errors.append("case.json 不存在或无法解析")

    # 阶段 0：立即落盘骨架
    result = skeleton(case_id, contract, errors=errors, degradations=degradations)
    write_json(os.path.join(output_dir, "result.json"), result)

    # Agent 手填（若存在）
    agent_fills = {}
    agent_path = os.path.join(work_dir, "agent_fills.json")
    if os.path.isfile(agent_path):
        af, aerr = read_json_tolerant(agent_path)
        if aerr:
            errors.append("agent_fills.json: %s" % aerr)
        elif isinstance(af, dict):
            agent_fills = af

    # 抽取
    xml_files = find_xml(files)
    formulas, extract_errs = extract_all(xml_files)
    errors.extend(extract_errs)

    # 正文文本（供启发式定义抽取），排除 task_file 避免重复
    extracted_text = ""
    for f in files:
        if (f["kind"] == "text" and f["name"].lower().endswith((".md", ".txt"))
                and not (task_file and os.path.abspath(f["path"]) == os.path.abspath(task_file["path"]))):
            t, _ = read_text_tolerant(f["path"])
            extracted_text += (t or "") + "\n"
    if task_file:
        t, _ = read_text_tolerant(task_file["path"])
        extracted_text += (t or "") + "\n"
    # 从出版商 XML 抽取段落（带 locator），供变量定义溯源
    paragraphs = []
    for f in xml_files:
        text, _ = read_text_tolerant(f["path"])
        paras, perr = fc.extract_paragraphs(text)
        paragraphs.extend(paras)
        errors.extend(perr)
    result["paragraphs"] = paragraphs
    extracted_text += "\n".join(p["text"] for p in paragraphs) + "\n"
    result["extracted_text"] = extracted_text[:200000]

    # 变量 / 核验 / 一致性
    variables = build_variables(formulas, agent_fills)
    checks = fc.run_checks(agent_fills.get("checks") or [])
    inventory = fc.inventory_from_latex([f["latex"] for f in formulas])
    cross = fc.crosscheck(variables, inventory, [f["latex"] for f in formulas])

    # 定稿 -> 契约回填（先定稿，使 formulas/variables/answer 等已就位）
    result = finalize(result, formulas, variables, checks, cross, agent_fills)
    fill_contract(result, contract, agent_fills)
    result["status"] = decide_status(result, formulas, len(files), case_ok, bool(agent_fills))

    if formulas and not agent_fills:
        result["pending_human"].append({
            "item": "agent_fills",
            "reason": "脚本已完成公式抽取骨架；变量定义/推导步骤/数值核验待按 SKILL.md 阶段 2 回填",
            "action": "写 /app/work/agent_fills.json 后重跑 scripts/main.py 合并",
        })

    # Agent 覆盖（深合并，Agent 优先级）
    if agent_fills:
        keep = {"_contract_keys", "change_log", "runtime", "case_id", "status"}
        overrides = {k: v for k, v in agent_fills.items() if k not in keep}
        result = deep_merge(result, overrides)
        result["case_id"] = case_id or result.get("case_id")

    # 未填充的契约字段记入 pending_human
    for key in contract:
        if result.get(key) is None:
            result["uncertainty"]["not_reported"].append(
                {"field": "contract:%s" % key, "reason": "output_contract 字段未能自动填充"})
            result["pending_human"].append(
                {"item": "contract:%s" % key, "reason": "需按 task.md 手动回填",
                 "action": "依据材料填写并附 locator+quote"})

    result["_contract_keys"] = list(contract.keys())
    result["change_log"].append({"at": now_iso(), "action": "extract",
                                 "note": "抽取公式 %d 条" % len(formulas)})
    write_outputs(result, formulas, cross, output_dir)

    # 校验
    issues = verify(result)
    if issues:
        result["errors"].extend("verify: " + i for i in issues)
        if result["status"] == "ok":
            result["status"] = "partial"
        write_json(os.path.join(output_dir, "result.json"), result)
    return result, issues


def selftest():
    failures = fc.selftest_core()
    # main 在空输入目录上的降级
    import tempfile
    with tempfile.TemporaryDirectory() as tmp:
        out = os.path.join(tmp, "out")
        work = os.path.join(tmp, "work")
        res, issues = run(tmp, out, work)
        if os.path.isfile(os.path.join(out, "result.json")):
            with open(os.path.join(out, "result.json"), encoding="utf-8") as fh:
                r = json.load(fh)
            if r.get("status") != "insufficient_evidence" or not r.get("case_id"):
                failures.append("empty input not degraded to insufficient_evidence")
        else:
            failures.append("empty input did not write result.json")
    # 合成案例：source-formulas.xml
    with tempfile.TemporaryDirectory() as tmp:
        os.makedirs(os.path.join(tmp, "artifacts"), exist_ok=True)
        with open(os.path.join(tmp, "case.json"), "w", encoding="utf-8") as fh:
            json.dump({"case_id": "c-t1", "output_contract": {
                "formulas": [], "variable_table": [], "answer": None}}, fh)
        with open(os.path.join(tmp, "artifacts", "source-formulas.xml"), "w",
                  encoding="utf-8") as fh:
            fh.write('<math id="f1"><mfrac><mn>1</mn><mn>2</mn></mfrac>'
                     '<mi>m</mi><msup><mi>v</mi><mn>2</mn></msup></math>')
        out = os.path.join(tmp, "out")
        res, issues = run(tmp, out, os.path.join(tmp, "work"))
        with open(os.path.join(out, "result.json"), encoding="utf-8") as fh:
            r = json.load(fh)
        if not r.get("formulas"):
            failures.append("synthetic case extracted no formulas")
        if r.get("status") not in ("partial", "ok"):
            failures.append("synthetic case bad status: %s" % r.get("status"))
        if issues:
            failures.append("synthetic case verify failed: %s" % issues)
    return failures


def main(argv=None):
    ap = argparse.ArgumentParser(description="科研公式解析与数学推理 Skill 编排入口")
    ap.add_argument("command", nargs="?", default="run", choices=("run", "selftest", "verify"))
    ap.add_argument("--input", default=DEFAULT_INPUT, help="输入目录（默认 %s）" % DEFAULT_INPUT)
    ap.add_argument("--output", default=DEFAULT_OUTPUT, help="输出目录（默认 %s）" % DEFAULT_OUTPUT)
    ap.add_argument("--work", default=DEFAULT_WORK, help="工作目录（默认 %s）" % DEFAULT_WORK)
    args = ap.parse_args(argv)

    if args.command == "selftest":
        failures = selftest()
        if failures:
            print("selftest FAILED (%d)" % len(failures))
            for f in failures:
                print("  -", f)
            return 1
        print("selftest ok")
        return 0

    result, issues = run(args.input, args.output, args.work)
    if args.command == "verify":
        if issues:
            for i in issues:
                print("issue:", i)
            return 1
        print("verify ok")
        return 0
    print("status=%s formulas=%d issues=%d" % (
        result.get("status"), len(result.get("formulas") or []), len(issues)))
    return 0


if __name__ == "__main__":
    sys.exit(main())
