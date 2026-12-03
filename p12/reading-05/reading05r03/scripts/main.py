#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""main.py — 公式与结构确定性提取、可编辑产物生成（仅标准库）。

职责
----
1. 复用 bootstrap 的输入发现，读取 /app/work/manifest.json；
2. 解析 artifacts/*.xml 中的 MathML 公式，转为 LaTeX，提取结构特征与符号/数值清单；
3. 汇总纯文本 / TeX / JSON 材料为按阅读顺序的 full_text.md；
4. 写出 /app/output/{full_text.md, structure.json}；
5. 更新 result.json：status、artifacts、limitations、change_log、runtime.content_hash；
6. 缺公式表示时诚实降级为 partial/insufficient_evidence，不反推、不补 0；
7. 确定性：排序遍历、稳定编号、无随机成分，同输入两次运行产物一致。

用法
----
    python3 -B scripts/main.py --input /input --output /app/output --work /app/work
"""

from __future__ import annotations

import argparse
import json
import os
import re
import sys
import xml.etree.ElementTree as ET

from bootstrap import (
    SCHEMA_VERSION,
    scan_input,
    read_bytes,
    decode_text,
    write_json,
    write_text,
    eprint,
    content_hash,
    load_json,
    pick_named,
    build_skeleton,
    compute_status,
)

# ---------------------------------------------------------------------------
# MathML -> LaTeX 符号映射
# ---------------------------------------------------------------------------
GREEK = {
    "α": "\\alpha", "β": "\\beta", "γ": "\\gamma", "δ": "\\delta",
    "ε": "\\epsilon", "ζ": "\\zeta", "η": "\\eta", "θ": "\\theta",
    "ι": "\\iota", "κ": "\\kappa", "λ": "\\lambda", "μ": "\\mu",
    "ν": "\\nu", "ξ": "\\xi", "π": "\\pi", "ρ": "\\rho",
    "σ": "\\sigma", "τ": "\\tau", "υ": "\\upsilon", "φ": "\\phi",
    "χ": "\\chi", "ψ": "\\psi", "ω": "\\omega",
    "Γ": "\\Gamma", "Δ": "\\Delta", "Θ": "\\Theta", "Λ": "\\Lambda",
    "Ξ": "\\Xi", "Π": "\\Pi", "Σ": "\\Sigma", "Υ": "\\Upsilon",
    "Φ": "\\Phi", "Ψ": "\\Psi", "Ω": "\\Omega",
    "ϵ": "\\varepsilon", "ϕ": "\\varphi", "ϑ": "\\vartheta",
    "ℏ": "\\hbar", "ℓ": "\\ell",
}

OPERATORS = {
    "∑": "\\sum", "∏": "\\prod", "∫": "\\int", "∬": "\\iint",
    "∭": "\\iiint", "∂": "\\partial", "∇": "\\nabla",
    "±": "\\pm", "∓": "\\mp", "×": "\\times", "÷": "\\div",
    "·": "\\cdot", "∘": "\\circ", "∞": "\\infty",
    "≤": "\\le", "≥": "\\ge", "≠": "\\ne", "≈": "\\approx",
    "≅": "\\cong", "≡": "\\equiv", "∼": "\\sim", "∝": "\\propto",
    "∈": "\\in", "∉": "\\notin", "⊂": "\\subset", "⊆": "\\subseteq",
    "⊃": "\\supset", "⊇": "\\supseteq", "∪": "\\cup", "∩": "\\cap",
    "∅": "\\emptyset", "→": "\\to", "←": "\\leftarrow",
    "↔": "\\leftrightarrow", "⇒": "\\Rightarrow", "⇔": "\\Leftrightarrow",
    "∧": "\\land", "∨": "\\lor", "¬": "\\neg",
    "∀": "\\forall", "∃": "\\exists", "…": "\\ldots", "⋯": "\\cdots",
    "′": "'", "″": "''", "‖": "\\Vert", "⊥": "\\perp", "∠": "\\angle",
    "⟨": "\\langle", "⟩": "\\rangle", "√": "\\sqrt",
}

FUNC_NAMES = {
    "sin": "\\sin", "cos": "\\cos", "tan": "\\tan", "cot": "\\cot",
    "sec": "\\sec", "csc": "\\csc", "log": "\\log", "ln": "\\ln",
    "exp": "\\exp", "min": "\\min", "max": "\\max", "lim": "\\lim",
    "sup": "\\sup", "inf": "\\inf", "det": "\\det", "gcd": "\\gcd",
    "mod": "\\bmod", "arg": "\\arg", "dim": "\\dim", "deg": "\\deg",
}

ACCENTS = {
    "→": "\\vec", "->": "\\vec", "→": "\\vec", "\u00af": "\\bar",
    "\u0304": "\\bar", "^": "\\hat", "\u0302": "\\hat", "~": "\\tilde",
    "\u0303": "\\tilde", "\u02d9": "\\dot", "\u00a8": "\\ddot",
    "\u00b4": "\\acute",
}

BIG_OPS = {"\\sum", "\\prod", "\\int", "\\bigcup", "\\bigcap", "\\bigoplus", "\\bigotimes"}


def local(tag):
    return tag.rsplit("}", 1)[-1].lower()


def itext(node):
    return "".join(node.itertext()).strip()


def mi_to_latex(text):
    t = text.strip()
    if not t:
        return ""
    if len(t) == 1:
        return GREEK.get(t, OPERATORS.get(t, t))
    if t in FUNC_NAMES:
        return FUNC_NAMES[t]
    return "\\mathrm{%s}" % t


def mo_to_latex(t):
    t = t.strip()
    if not t:
        return ""
    if t in OPERATORS:
        return OPERATORS[t]
    if t in "()[],;:+-=<>/*!?|.":
        return t
    esc = {"{": "\\{", "}": "\\}", "&": "\\&", "%": "\\%", "#": "\\#", "_": "\\_", "$": "\\$"}
    return esc.get(t, t)


def fence_char(c):
    return {"{": "\\{", "}": "\\}"}.get(c, c)


def map_accent(s):
    return ACCENTS.get(s.strip())


def join_children(children, feats, depth):
    return "".join(mathml_to_latex(c, feats, depth) for c in children)


def child_latex(child, feats, depth):
    if child is None:
        return ""
    return mathml_to_latex(child, feats, depth)


def mathml_to_latex(node, feats, depth=0):
    """把 MathML 子树转成 LaTeX，同时累积结构特征（feats 为可变 dict）。"""
    tag = local(node.tag)
    depth += 1
    feats["max_depth"] = max(feats["max_depth"], depth)
    children = list(node)
    text = itext(node)

    if tag == "math":
        body = join_children(children, feats, depth)
        display = node.get("display") in ("block", "display") or node.get("mode") == "display"
        if display:
            feats["has_display"] = True
            return "\\[" + body + "\\]"
        return "$" + body + "$"

    if tag == "mrow":
        return join_children(children, feats, depth)

    if tag == "mfrac":
        feats["has_fraction"] = True
        num = child_latex(children[0], feats, depth) if children else ""
        den = child_latex(children[1], feats, depth) if len(children) > 1 else ""
        return "\\frac{%s}{%s}" % (num, den)

    if tag == "msqrt":
        feats["has_root"] = True
        return "\\sqrt{%s}" % join_children(children, feats, depth)

    if tag == "mroot":
        feats["has_root"] = True
        if len(children) >= 2:
            return "\\sqrt[%s]{%s}" % (
                child_latex(children[1], feats, depth),
                child_latex(children[0], feats, depth),
            )
        return "\\sqrt{%s}" % join_children(children, feats, depth)

    if tag == "msup":
        feats["has_script"] = True
        base = child_latex(children[0], feats, depth) if children else ""
        sup = child_latex(children[1], feats, depth) if len(children) > 1 else ""
        return base + "^{" + sup + "}"

    if tag == "msub":
        feats["has_script"] = True
        base = child_latex(children[0], feats, depth) if children else ""
        sub = child_latex(children[1], feats, depth) if len(children) > 1 else ""
        return base + "_{" + sub + "}"

    if tag in ("msubsup", "mmultiscripts"):
        feats["has_script"] = True
        base = child_latex(children[0], feats, depth) if children else ""
        sub = child_latex(children[1], feats, depth) if len(children) > 1 else ""
        sup = child_latex(children[2], feats, depth) if len(children) > 2 else ""
        return base + "_{" + sub + "}^{" + sup + "}"

    if tag == "mfenced":
        feats["has_fence"] = True
        op = node.get("open", "(")
        cl = node.get("close", ")")
        body = join_children(children, feats, depth)
        return "\\left%s %s \\right%s" % (fence_char(op), body, fence_char(cl))

    if tag == "mtable":
        feats["has_matrix"] = True
        rows = []
        for tr in children:
            if local(tr.tag) != "mtr":
                continue
            cells = [child_latex(c, feats, depth) for c in list(tr)]
            rows.append(" & ".join(cells))
        return "\\begin{matrix} " + " \\\\ ".join(rows) + " \\end{matrix}"

    if tag in ("mtr", "mtd"):
        return join_children(children, feats, depth)

    if tag == "mover":
        feats["has_accent"] = True
        base = child_latex(children[0], feats, depth) if children else ""
        over = join_children(children[1:], feats, depth) if len(children) > 1 else ""
        accent = map_accent(over)
        if accent:
            return accent + "{" + base + "}"
        return "\\overset{%s}{%s}" % (over, base)

    if tag == "munder":
        base = child_latex(children[0], feats, depth) if children else ""
        under = join_children(children[1:], feats, depth) if len(children) > 1 else ""
        if base in BIG_OPS:
            return base + "_{" + under + "}"
        return "\\underset{%s}{%s}" % (under, base)

    if tag == "munderover":
        base = child_latex(children[0], feats, depth) if children else ""
        under = child_latex(children[1], feats, depth) if len(children) > 1 else ""
        over = child_latex(children[2], feats, depth) if len(children) > 2 else ""
        if base in BIG_OPS:
            return base + "_{" + under + "}^{" + over + "}"
        return "\\underset{%s}{\\overset{%s}{%s}}" % (under, over, base)

    if tag == "mphantom":
        return "\\phantom{%s}" % join_children(children, feats, depth)

    if tag == "mspace":
        return "\\;"

    if tag in ("menclose", "mpadded", "mstyle", "merror", "semantics"):
        return join_children(children, feats, depth)

    if tag == "mi":
        return mi_to_latex(text)

    if tag == "mn":
        return text

    if tag == "mo":
        return mo_to_latex(text)

    if tag == "mtext":
        return "\\text{%s}" % text

    if tag in ("annotation", "annotation-xml"):
        encoding = (node.get("encoding") or "").lower()
        if "tex" in encoding:
            return itext(node)
        return ""

    # 未知节点：下降处理子节点
    if children:
        return join_children(children, feats, depth)
    return ""


def collect_tokens(node, out):
    tag = local(node.tag)
    if tag == "mi":
        t = itext(node)
        if t:
            out["symbols"].add(t)
    elif tag == "mn":
        t = itext(node)
        if t:
            out["numbers"].add(t)
    for child in node:
        collect_tokens(child, out)


def fresh_features():
    return {
        "has_fraction": False,
        "has_script": False,
        "has_root": False,
        "has_accent": False,
        "has_matrix": False,
        "has_fence": False,
        "has_display": False,
        "max_depth": 0,
        "brace_balance": 0,
    }


def line_of(text, needle):
    """返回 needle 在 text 中的 1-based 行号；找不到返回 0。"""
    idx = text.find(needle)
    if idx < 0:
        return 0
    return text.count("\n", 0, idx) + 1


def locate_line(raw, elem, fid):
    """定位公式所在行：优先按 id 属性字面量，再按整体序列化，最后回退 0。"""
    for key, val in elem.attrib.items():
        if key.rsplit("}", 1)[-1] in ("id", "xml:id") and val:
            line = line_of(raw, f'{key.rsplit("}", 1)[-1]}="{val}"')
            if line:
                return line
    serialized = ET.tostring(elem, encoding="unicode")
    line = line_of(raw, serialized)
    if line:
        return line
    if fid.startswith("F-"):
        line = line_of(raw, "<math")
        if line:
            return line
    return 0


def parse_xml_formulas(relpath, raw):
    """解析单个 XML 文件里的所有 <math> 节点，返回公式条目列表。"""
    try:
        root = ET.fromstring(raw)
    except ET.ParseError as exc:
        return [], [{"relpath": relpath, "note": f"xml_parse_error: {exc}"}]
    entries = []
    index = 0
    for elem in root.iter():
        if local(elem.tag) != "math":
            continue
        index += 1
        fid = elem.get("id") or elem.get("xml:id")
        if not fid:
            for d in elem.iter():
                candidate = d.get("id") or d.get("xml:id")
                if candidate:
                    fid = candidate
                    break
        if not fid:
            fid = "F-%04d" % index
        serialized = ET.tostring(elem, encoding="unicode")
        feats = fresh_features()
        latex = mathml_to_latex(elem, feats)
        feats["brace_balance"] = latex.count("{") - latex.count("}")
        tokens = {"symbols": set(), "numbers": set()}
        collect_tokens(elem, tokens)
        fline = locate_line(raw, elem, fid)
        entries.append({
            "formula_id": fid,
            "source": relpath,
            "line": fline,
            "locator": f"{relpath}:L{fline}",
            "latex": latex,
            "mathml": serialized[:2000],
            "features": {
                k: v for k, v in feats.items()
            },
            "symbols": sorted(tokens["symbols"]),
            "numbers": sorted(tokens["numbers"]),
        })
    return entries, []


def build_structure(files, errors, degradations):
    """扫描全部材料，返回 (structure, formulas, text_files)。"""
    formulas = []
    text_files = []
    for f in files:
        if f["kind"] != "xml":
            continue
        raw = read_bytes(f["abspath"])
        if raw is None:
            errors.append(f"{f['relpath']}: unreadable")
            continue
        try:
            text = decode_text(raw)
        except Exception as exc:  # noqa: BLE001
            degradations.append(f"{f['relpath']}: decode_failed {exc}")
            continue
        entries, errs = parse_xml_formulas(f["relpath"], text)
        formulas.extend(entries)
        for e in errs:
            degradations.append(f"{e['relpath']}: {e['note']}")
    for f in files:
        if f["kind"] in ("text",) and f["relpath"].split("/")[-1].lower() != "task.md":
            raw = read_bytes(f["abspath"])
            if raw is not None:
                text_files.append({"relpath": f["relpath"], "text": decode_text(raw)})

    # 符号 -> 出现位置（确定性）
    symbol_map = {}
    for f_ in formulas:
        for sym in f_["symbols"]:
            symbol_map.setdefault(sym, []).append({
                "formula_id": f_["formula_id"],
                "locator": f_["locator"],
            })
    symbols = [{"symbol": s, "occurrences": symbol_map[s]} for s in sorted(symbol_map)]

    structure = {
        "schema_version": SCHEMA_VERSION,
        "has_formula_representation": bool(formulas),
        "formula_count": len(formulas),
        "formulas": formulas,
        "symbols": symbols,
        "text_files": [{"relpath": t["relpath"], "chars": len(t["text"])} for t in text_files],
    }
    return structure, formulas, text_files


def build_full_text(text_files):
    parts = []
    for t in text_files:
        parts.append(f"## [source: {t['relpath']}]\n\n{t['text']}\n")
    return "\n".join(parts)


def load_result(path):
    obj, err = load_json(path)
    return obj if isinstance(obj, dict) else {}, err


def main(argv=None):
    parser = argparse.ArgumentParser(description="Extract formulas and structures deterministically")
    parser.add_argument("--input", default="/input")
    parser.add_argument("--output", default="/app/output")
    parser.add_argument("--work", default="/app/work")
    args = parser.parse_args(argv)

    input_root = os.path.abspath(args.input)
    os.makedirs(args.work, exist_ok=True)
    os.makedirs(args.output, exist_ok=True)

    files, skipped = scan_input(input_root)
    errors, degradations = [], []

    structure, formulas, text_files = build_structure(files, errors, degradations)
    full_text = build_full_text(text_files)

    # 写可编辑产物
    write_text(os.path.join(args.output, "full_text.md"), full_text)
    write_json(os.path.join(args.output, "structure.json"), structure)

    result_path = os.path.join(args.output, "result.json")
    result, err = load_result(result_path)
    if not isinstance(result, dict) or "case_id" not in result:
        # bootstrap 未运行或 result.json 损坏：确定性重建骨架，保证任何顺序都出合法产物
        if err:
            degradations.append(f"result.json absent or invalid; rebuilt skeleton ({err})")
        case_file = pick_named(files, ["case.json"])
        case, cerr = (load_json(case_file["abspath"]) if case_file else (None, "case.json not found"))
        if cerr:
            errors.append(cerr)
        contract = (case.get("output_contract")
                    if isinstance(case, dict) and isinstance(case.get("output_contract"), dict)
                    else {"answer": None})
        excluded = {"case.json", "task.md"}
        materials = [f for f in files if f["relpath"].split("/")[-1].lower() not in excluded]
        result = build_skeleton(case, contract, files, skipped, errors, degradations)
        result["status"] = compute_status(isinstance(case, dict), bool(materials))

    # 诚实状态：有公式表示 -> ok；有文字材料 -> partial；否则保留骨架状态
    if formulas:
        new_status = "ok"
    elif text_files:
        new_status = "partial"
    else:
        new_status = result.get("status", "insufficient_evidence")
    if result.get("status") not in ("input_error",):
        result["status"] = new_status
    else:
        new_status = result["status"]

    if not formulas:
        degradations.append("no_formula_representation: MathML/TeX formulas absent; "
                            "derivations and numeric checks must be marked partial/not_reported")

    # 更新 runtime（确定性摘要，同输入同值）
    result.setdefault("runtime", {})
    result["runtime"]["schema_version"] = SCHEMA_VERSION
    result["runtime"]["content_hash"] = content_hash(files)
    result["runtime"]["deterministic"] = True
    result["runtime"]["skipped_files"] = skipped

    # 汇总 artifacts 与 change_log
    artifacts = [
        {"path": "result.json", "kind": "json", "note": "main result (required)"},
        {"path": "structure.json", "kind": "json", "note": "formulas, features, symbols, text inventory"},
        {"path": "full_text.md", "kind": "markdown", "note": "plain-text reading order corpus"},
    ]
    result["artifacts"] = artifacts
    result["errors"] = list(dict.fromkeys((result.get("errors") or []) + errors))
    result["degradations"] = list(dict.fromkeys((result.get("degradations") or []) + degradations))
    result["limitations"] = (result.get("limitations") or []) + [
        d for d in degradations if d not in (result.get("limitations") or [])
    ]

    change_log = result.get("change_log") or []
    if not any(e.get("stage") == "extract" for e in change_log):
        change_log.append({
            "seq": max([e.get("seq", -1) for e in change_log] + [-1]) + 1,
            "stage": "extract",
            "note": f"extracted {len(formulas)} formulas from {len(files)} input files",
        })
    result["change_log"] = change_log

    write_json(result_path, result)
    print(f"[main] status={new_status} formulas={len(formulas)} "
          f"symbols={len(structure['symbols'])} files={len(files)}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
