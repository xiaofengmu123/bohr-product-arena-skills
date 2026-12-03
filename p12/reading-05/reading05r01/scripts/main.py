#!/usr/bin/env python3
"""main.py — 公式解析与数学推理 Skill 主入口。

用法：
  python3 -B scripts/main.py --input /input --output /app/output --work /app/work

设计要点：
- 先落盘一版 result.json 骨架（status=partial），再增量补充；任何异常都不留空产物。
- 只用标准库；确定性布局；可安全重复运行（幂等，保留已写骨架的 change_log 语义）。
- 证据溯源：每个公式/变量/推导/核验结论都带 locator + 逐字 quote，写入 evidence_map。
"""
from __future__ import annotations

import argparse
import json
import os
import sys
import time
import traceback

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))

import mathml  # noqa: E402

MAX_TEXT_BYTES = 8 * 1024 * 1024  # 8MB，超出跳过并记录

RESERVED_KEYS = {
    "case_id", "status", "sources", "evidence_map", "uncertainty",
    "pending_human", "change_log", "errors", "degradations",
    "limitations", "runtime", "artifacts",
}

DEFAULT_CONTRACT = ["answer"]


def now_iso():
    return time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime())


def log(msg):
    sys.stderr.write("[sci-math] %s\n" % msg)


def read_text(path, limit=MAX_TEXT_BYTES):
    """容错读取文本：utf-8-sig，坏编码降级 latin-1；超限返回 None。"""
    try:
        size = os.path.getsize(path)
    except OSError:
        return None, "stat_error"
    if size > limit:
        return None, "too_large"
    for enc in ("utf-8-sig", "utf-8", "latin-1"):
        try:
            with open(path, "r", encoding=enc) as f:
                return f.read(), enc
        except (UnicodeDecodeError, UnicodeError):
            continue
    return None, "decode_error"


def read_bytes(path):
    with open(path, "rb") as f:
        return f.read()


def sniff_kind(path):
    """按魔数/扩展名识别文件类型。"""
    name = os.path.basename(path).lower()
    ext = os.path.splitext(name)[1]
    if name == "case.json":
        return "case_json"
    if name == "task.md":
        return "task_md"
    if ext == ".xml":
        return "xml"
    if ext == ".pdf":
        return "pdf"
    if ext in (".png", ".jpg", ".jpeg", ".gif", ".webp", ".tif", ".tiff"):
        return "image"
    if ext in (".md", ".txt"):
        return "text"
    if ext == ".json":
        return "json"
    # 魔数兜底
    try:
        head = read_bytes(path)[:8]
    except OSError:
        return "unknown"
    if head.startswith(b"%PDF-"):
        return "pdf"
    if head.startswith(b"\x89PNG") or head.startswith(b"\xff\xd8"):
        return "image"
    if head.startswith(b"<?xml") or head.startswith(b"<"):
        return "xml"
    return "other"


def discover(input_dir):
    """扫描输入目录，返回文件清单（确定性排序）。"""
    files = []
    if not os.path.isdir(input_dir):
        return files
    for root, _dirs, names in os.walk(input_dir):
        for n in names:
            p = os.path.join(root, n)
            rel = os.path.relpath(p, input_dir).replace("\\", "/")
            try:
                size = os.path.getsize(p)
            except OSError:
                size = -1
            files.append({
                "path": p,
                "rel": rel,
                "size": size,
                "kind": sniff_kind(p),
            })
    files.sort(key=lambda x: x["rel"])
    return files


def parse_json(text):
    """容错解析 JSON；失败返回 (None, err)。"""
    try:
        return json.loads(text), None
    except (json.JSONDecodeError, ValueError) as e:
        return None, str(e)


def extract_contract(case_data):
    """从 case.json 提取 output_contract 字段名列表与原始规格。"""
    if not isinstance(case_data, dict):
        return DEFAULT_CONTRACT, {}
    oc = case_data.get("output_contract")
    if isinstance(oc, dict):
        fields = [k for k in oc.keys()]
        return (fields if fields else DEFAULT_CONTRACT), oc
    if isinstance(oc, list):
        fields = [str(x) for x in oc if str(x).strip()]
        return (fields if fields else DEFAULT_CONTRACT), oc
    if isinstance(oc, str) and oc.strip():
        return [oc.strip()], oc
    return DEFAULT_CONTRACT, oc


def contract_field_type(name):
    """按字段名启发式推断应填的内容类型。"""
    n = name.lower()
    if any(k in n for k in ("formula", "latex", "equation", "math", "eq")):
        return "formulas"
    if any(k in n for k in ("variable", "symbol", "notation", "table")):
        return "variables"
    if any(k in n for k in ("deriv", "proof", "step", "reason")):
        return "derivations"
    if any(k in n for k in ("verif", "check", "numer", "eval", "substitut", "compute")):
        return "verifications"
    if any(k in n for k in ("answer", "result", "conclusion", "summary")):
        return "summary"
    return "summary"


def build_skeleton(case_id, fields):
    """构造 result.json 骨架：契约字段缺值 null，状态 partial。"""
    result = {
        "case_id": case_id if case_id is not None else "",
        "status": "partial",
        "sources": [],
        "evidence_map": {
            "formulas": {},
            "variables": {},
            "derivations": {},
            "verifications": {},
        },
        "uncertainty": {
            "not_reported": [],
            "conflicts": [],
            "low_confidence": [],
        },
        "pending_human": [],
        "change_log": [{
            "t": now_iso(),
            "event": "skeleton",
            "detail": "initial partial result skeleton",
        }],
        "errors": [],
        "degradations": [],
        "limitations": [],
        "runtime": {},
        "artifacts": {},
    }
    for f in fields:
        result[f] = None
    return result


def atomic_write(path, text):
    d = os.path.dirname(path)
    os.makedirs(d, exist_ok=True)
    tmp = path + ".tmp"
    with open(tmp, "w", encoding="utf-8") as f:
        f.write(text)
    os.replace(tmp, path)


def write_json(path, obj):
    atomic_write(path, json.dumps(obj, ensure_ascii=False, indent=2))


def read_json_file(path):
    text, err = read_text(path)
    if text is None:
        return None, err or "read_error"
    return parse_json(text)


def log_change(result, event, detail):
    result.setdefault("change_log", []).append({
        "t": now_iso(), "event": event, "detail": detail,
    })
    return result


def make_source(locator, quote, kind, page=None):
    return {
        "locator": locator,
        "quote": quote,
        "type": kind,
        **({"page": page} if page is not None else {}),
    }


def add_source(result, locator, quote, kind, page=None):
    for s in result["sources"]:
        if s["locator"] == locator:
            return
    result["sources"].append(make_source(locator, quote, kind, page))


def classify_definition(context):
    """启发式判断变量定义语境类型。"""
    if not context:
        return "not_found"
    low = context.lower()
    markers = [" is ", " denotes ", " represents ", " defined ", " where ",
               " with ", " := ", " = ", "namely", " denotes", "given by",
               "is the", "is a", "let ", "defined by", "corresponds"]
    if any(m in low for m in markers):
        return "original_definition"
    return "context_inference"


def find_xml_files(files):
    return [f for f in files if f["kind"] == "xml"]


def run_pipeline(input_dir, output_dir, work_dir, patch_path=None,
                 verify_path=None):
    """完整流水线。返回 result dict；绝不抛异常到调用方。"""
    os.makedirs(output_dir, exist_ok=True)
    os.makedirs(work_dir, exist_ok=True)

    result = None
    try:
        files = discover(input_dir)

        # ---- 阶段 0：读 case/task，落盘骨架 ----
        case_path = os.path.join(input_dir, "case.json")
        case_data = None
        case_error = None
        if os.path.isfile(case_path):
            text, err = read_text(case_path)
            if text is None:
                case_error = "case.json read failed: %s" % (err or "?")
            else:
                case_data, case_error = parse_json(text)

        case_id = None
        if isinstance(case_data, dict):
            case_id = case_data.get("case_id") or case_data.get("id")
        fields, contract_spec = extract_contract(case_data)

        result = build_skeleton(case_id, fields)
        if case_error:
            result["errors"].append(case_error)
            result["status"] = "input_error"
        if not files:
            result["status"] = "insufficient_evidence"
            result["uncertainty"]["not_reported"].append(
                "no input files found under %s" % input_dir)

        # 先写骨架（满足"前 3 分钟内先落盘"）
        write_json(os.path.join(output_dir, "result.json"), result)

        task_text = ""
        task_path = os.path.join(input_dir, "task.md")
        if os.path.isfile(task_path):
            t, err = read_text(task_path)
            if t is not None:
                task_text = t

        # ---- 阶段 1：公式提取 ----
        xml_files = find_xml_files(files)
        publisher_index = {}
        formulas = []
        xml_errors = []

        # 优先解析 publisher-source.xml（建立原文索引）
        for f in xml_files:
            if "publisher-source" in f["rel"]:
                text, err = read_text(f["path"])
                if text is None:
                    xml_errors.append("%s: %s" % (f["rel"], err or "read failed"))
                    continue
                idx, errs = mathml.build_publisher_index(text, f["rel"])
                publisher_index.update(idx)
                xml_errors.extend(errs)

        # 公式目录优先 source-formulas.xml；缺省时兜底解析其他 XML
        formula_files = [f for f in xml_files if "source-formulas" in f["rel"]]
        if not formula_files:
            formula_files = list(xml_files)
        for f in formula_files:
            text, err = read_text(f["path"])
            if text is None:
                xml_errors.append("%s: %s" % (f["rel"], err or "read failed"))
                continue
            fs, errs = mathml.parse_formula_xml(text, f["rel"])
            formulas.extend(fs)
            xml_errors.extend(errs)

        # 去重（按 locator）
        seen = set()
        dedup = []
        for fo in formulas:
            key = fo["locator"]
            if key not in seen:
                seen.add(key)
                dedup.append(fo)
        formulas = dedup

        # ---- 阶段 2：变量定义溯源 ----
        # 用 publisher-source.xml 的去标签纯文本做符号定位（quote 为干净原文）
        publisher_texts = {}
        for f in files:
            if f["kind"] in ("xml", "text", "json"):
                if f["rel"] == "case.json" or f["rel"] == "task.md":
                    continue
                t, err = read_text(f["path"])
                if t is not None and "publisher" in f["rel"]:
                    publisher_texts[f["rel"]] = mathml.xml_to_plain_text(t)

        variables = {}
        for fo in formulas:
            for sym in fo["symbols"]:
                key = sym["symbol"]
                if key in variables:
                    variables[key]["occurrences"].append(fo["formula_id"])
                    continue
                defs = []
                for fname, txt in publisher_texts.items():
                    cands = mathml.locate_symbol_in_text(sym["symbol"], txt, fname)
                    for c in cands:
                        c["status"] = classify_definition(c["quote"])
                    defs.extend(cands)
                # 优先 original_definition
                defs.sort(key=lambda c: 0 if c["status"] == "original_definition"
                          else (1 if c["status"] == "context_inference" else 2))
                variables[key] = {
                    "symbol": sym["symbol"],
                    "latex": sym["latex"],
                    "ascii": sym["ascii"],
                    "occurrences": [fo["formula_id"]],
                    "definition_candidates": defs[:8],
                    "definition": defs[0] if defs else None,
                    "definition_status": defs[0]["status"] if defs else "not_found",
                }

        # ---- 阶段 3：推导依赖（共享符号）----
        derivations = []
        sym_to_formulas = {}
        for fo in formulas:
            for sym in fo["symbols"]:
                sym_to_formulas.setdefault(sym["symbol"], []).append(fo["formula_id"])
        for sym, fids in sym_to_formulas.items():
            uniq = sorted(set(fids))
            if len(uniq) >= 2:
                derivations.append({
                    "symbol": sym,
                    "from": uniq[0],
                    "to": uniq[1:],
                    "relation": "shared_symbol",
                    "assumption": None,  # 需 Agent 从原文补假设/近似
                })

        # ---- 阶段 4：数值核验（可选，来自 bindings.json）----
        verifications = {}
        bindings_file = verify_path or os.path.join(work_dir, "bindings.json")
        if os.path.isfile(bindings_file):
            bdata, berr = read_json_file(bindings_file)
            if berr:
                result["errors"].append("bindings.json: %s" % berr)
            elif isinstance(bdata, dict):
                for v in bdata.get("verifications", []):
                    fid = v.get("formula_id")
                    fo = next((x for x in formulas if x["formula_id"] == fid), None)
                    if fo is None:
                        result["errors"].append("verification target not found: %s" % fid)
                        continue
                    out = mathml.verify(fo, v.get("bindings", {}),
                                        v.get("expected"), v.get("tolerance", 1e-6))
                    out["evidence"] = {
                        "locator": fo["locator"],
                        "quote": fo["quote"],
                    }
                    verifications[fid] = out

        # ---- 阶段 5：evidence_map 与 sources ----
        em = result["evidence_map"]
        for fo in formulas:
            em["formulas"][fo["formula_id"]] = {
                "formula_id": fo["formula_id"],
                "locator": fo["locator"],
                "quote": fo["quote"],
                "source_kind": "mathml",
                "latex": fo["latex"],
                "python_expr": fo["python_expr"],
                "evaluable": fo["evaluable"],
                "symbols": fo["symbols"],
                "linked_source_id": publisher_index.get(fo["formula_id"], {}).get("locator"),
            }
            add_source(result, fo["locator"], fo["quote"], "formula")
        for key, var in variables.items():
            em["variables"][key] = {
                "symbol": var["symbol"],
                "latex": var["latex"],
                "occurrences": var["occurrences"],
                "definition_status": var["definition_status"],
                "definition": var["definition"],
                "definition_candidates": var["definition_candidates"],
            }
            if var["definition"]:
                add_source(result, var["definition"]["locator"],
                           var["definition"]["quote"], "variable_definition")
            if var["definition_status"] == "not_found":
                result["uncertainty"]["not_reported"].append(
                    "no in-text definition found for symbol %s" % var["symbol"])
            elif var["definition_status"] == "context_inference":
                result["uncertainty"]["low_confidence"].append(
                    "symbol %s definition inferred from context, not explicit" % var["symbol"])
        for d in derivations:
            did = "deriv-%s" % d["symbol"]
            em["derivations"][did] = {
                "symbol": d["symbol"],
                "from": d["from"],
                "to": d["to"],
                "relation": d["relation"],
                "assumption": d["assumption"],
                "evidence": [
                    em["formulas"][fid] if fid in em["formulas"] else None
                    for fid in ([d["from"]] + d["to"])
                ],
            }
        for fid, v in verifications.items():
            em["verifications"][fid] = v

        # ---- 阶段 6：自动填契约字段 ----
        for field in fields:
            ft = contract_field_type(field)
            if ft == "formulas":
                result[field] = [
                    {
                        "formula_id": fo["formula_id"],
                        "locator": fo["locator"],
                        "quote": fo["quote"],
                        "latex": fo["latex"],
                        "python_expr": fo["python_expr"],
                        "evaluable": fo["evaluable"],
                    } for fo in formulas
                ]
            elif ft == "variables":
                result[field] = [
                    {
                        "symbol": v["symbol"],
                        "latex": v["latex"],
                        "definition": v["definition"],
                        "definition_status": v["definition_status"],
                    } for v in variables.values()
                ]
            elif ft == "derivations":
                result[field] = derivations
            elif ft == "verifications":
                result[field] = list(verifications.values())
            else:  # summary
                result[field] = {
                    "formula_count": len(formulas),
                    "variable_count": len(variables),
                    "derivation_count": len(derivations),
                    "verification_count": len(verifications),
                    "formulas": em["formulas"],
                    "variables": em["variables"],
                    "derivations": em["derivations"],
                    "verifications": em["verifications"],
                }

        # ---- 状态与降级 ----
        if case_error:
            result["status"] = "input_error"
        elif not formulas and not files:
            result["status"] = "insufficient_evidence"
        elif not formulas:
            # 有输入但无公式表示（如 C02 缺失分支）
            result["status"] = "insufficient_evidence"
            result["limitations"].append(
                "no MathML formula representation found; derivation/recalculation "
                "of missing objects is not possible without fabricating data")
            result["uncertainty"]["not_reported"].append(
                "formula catalog empty: source-formulas.xml / math nodes absent")
        elif xml_errors:
            result["status"] = "partial"
            result["degradations"].extend(xml_errors)
        else:
            result["status"] = "ok"

        for e in xml_errors:
            result["degradations"].append(e)

        # ---- 应用补丁（Agent 精修）----
        if patch_path and os.path.isfile(patch_path):
            ptext, perr = read_text(patch_path)
            if ptext is not None:
                pobj, perr2 = parse_json(ptext)
                if pobj is None:
                    result["errors"].append("patch.json: %s" % (perr2 or perr))
                elif isinstance(pobj, dict):
                    for k, val in pobj.items():
                        if k == "change_log":
                            continue
                        result[k] = val
                    log_change(result, "patch_applied",
                               "merged %d fields from patch.json" % len(pobj))
            else:
                result["errors"].append("patch.json read failed: %s" % (perr or "?"))

        # ---- 运行时信息 ----
        result["runtime"] = {
            "input_dir": input_dir,
            "output_dir": output_dir,
            "work_dir": work_dir,
            "files_discovered": [f["rel"] for f in files],
            "formula_count": len(formulas),
            "variable_count": len(variables),
            "derivation_count": len(derivations),
            "verification_count": len(verifications),
            "completed_at": now_iso(),
        }
        # 落盘去标签纯文本，供 locator 的字符偏移核验
        full_text = "\n\n".join(
            "===== %s =====\n%s" % (name, txt)
            for name, txt in sorted(publisher_texts.items()))
        atomic_write(os.path.join(output_dir, "full_text.txt"), full_text)

        result["artifacts"] = {
            "formulas": "formulas.md",
            "variables": "variables.md",
            "report": "report.md",
            "full_text": "full_text.txt",
        }
        log_change(result, "finalize",
                   "status=%s formulas=%d variables=%d" % (
                       result["status"], len(formulas), len(variables)))

        # ---- 可编辑产物 ----
        write_artifacts(output_dir, result, formulas, variables, derivations)

        # ---- 最终落盘 ----
        write_json(os.path.join(output_dir, "result.json"), result)
        return result

    except Exception as e:  # 兜底：绝不崩溃，尽力写最小合法产物
        try:
            if result is None:
                result = build_skeleton(None, DEFAULT_CONTRACT)
            result["status"] = result.get("status") or "partial"
            result.setdefault("errors", []).append(
                "pipeline exception: %s\n%s" % (e, traceback.format_exc()))
            result.setdefault("limitations", []).append("unexpected runtime error; see errors")
            write_json(os.path.join(output_dir, "result.json"), result)
        except Exception:
            pass
        return result


def write_artifacts(output_dir, result, formulas, variables, derivations):
    lines = []
    lines.append("# 公式目录（可编辑）\n")
    lines.append("> 由 main.py 自动生成，可按需人工修改后通过 --patch 合并。\n")
    if not formulas:
        lines.append("_未发现 MathML 公式表示（缺失分支）。_\n")
    for fo in formulas:
        lines.append("## %s\n" % fo["formula_id"])
        lines.append("- locator: `%s`" % fo["locator"])
        lines.append("- LaTeX: $%s$" % fo["latex"].replace("$", "\\$"))
        lines.append("- 可数值核验: %s" % ("是" if fo["evaluable"] else "否"))
        lines.append("- 原文 MathML 引用：\n")
        lines.append("```xml")
        lines.append(fo["quote"])
        lines.append("```\n")
    atomic_write(os.path.join(output_dir, "formulas.md"), "\n".join(lines))

    lines = []
    lines.append("# 变量表（可编辑）\n")
    lines.append("> 符号定义、单位、取值范围需 Agent 按原文补齐；此处给出自动溯源候选。\n")
    if not variables:
        lines.append("_未提取到符号。_\n")
    for key in sorted(variables.keys()):
        v = variables[key]
        lines.append("## %s（%s）\n" % (v["symbol"], v["latex"]))
        lines.append("- 出现于公式: %s" % ", ".join(v["occurrences"]))
        lines.append("- 定义状态: `%s`" % v["definition_status"])
        d = v["definition"]
        if d:
            lines.append("- 定义定位: `%s`" % d["locator"])
            lines.append("- 原文片段: %s" % d["quote"])
        lines.append("")
    atomic_write(os.path.join(output_dir, "variables.md"), "\n".join(lines))

    lines = []
    lines.append("# 报告\n")
    lines.append("- case_id: `%s`" % result.get("case_id", ""))
    lines.append("- status: `%s`" % result.get("status", "partial"))
    lines.append("- 公式数: %d" % len(formulas))
    lines.append("- 变量数: %d" % len(variables))
    lines.append("- 推导依赖: %d" % len(derivations))
    lines.append("- 数值核验: %d" % len(result["evidence_map"]["verifications"]))
    if result.get("limitations"):
        lines.append("\n## 限制与降级\n")
        for x in result["limitations"]:
            lines.append("- %s" % x)
    if result.get("pending_human"):
        lines.append("\n## 待人工接管\n")
        for x in result["pending_human"]:
            lines.append("- %s" % x)
    lines.append("")
    atomic_write(os.path.join(output_dir, "report.md"), "\n".join(lines))


def main(argv=None):
    p = argparse.ArgumentParser(
        description="公式解析与数学推理：MathML→LaTeX、变量溯源、数值核验、证据映射")
    p.add_argument("--input", default="/input", help="输入目录（默认 /input）")
    p.add_argument("--output", default="/app/output", help="产物目录（默认 /app/output）")
    p.add_argument("--work", default="/app/work", help="工作目录（默认 /app/work）")
    p.add_argument("--patch", default=None, help="可选：合并的补丁 JSON（Agent 精修字段）")
    p.add_argument("--verify", default=None, help="可选：核验绑定 JSON 路径（默认 /app/work/bindings.json）")
    args = p.parse_args(argv)

    result = run_pipeline(args.input, args.output, args.work,
                          patch_path=args.patch, verify_path=args.verify)
    out_path = os.path.join(args.output, "result.json")
    if result is not None and os.path.isfile(out_path):
        print(json.dumps({"ok": True, "status": result.get("status"),
                          "output": out_path}, ensure_ascii=False))
        return 0
    print(json.dumps({"ok": False, "output": out_path}, ensure_ascii=False))
    return 1


if __name__ == "__main__":
    sys.exit(main())
