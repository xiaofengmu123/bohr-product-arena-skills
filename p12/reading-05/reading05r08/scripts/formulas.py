#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""formulas.py — MathML/公式结构化：公式→LaTeX、变量表、符号一致性、数值核验。

子命令:
  parse-xml  --xml <file> --out <dir>           解析 publisher/source XML 的 MathML 节点
  convert    --mml <string|@file>               把单个 MathML 字符串转 LaTeX（@ 前缀表示读文件）
  symbols    --xml <file> --out <file>          生成变量表（首次定义位置 + 全部出现位置）
  check      --expr <s> --values <json> [--expected <num>]  安全数值代入核验
  consistency --symbols <file> [--out <file>]   符号一致性与括号平衡检查

只用 Python 标准库；确定性输出，无随机成分；不解释公式科学含义，只做结构保真。
"""
import argparse
import ast
import json
import math
import os
import sys
import xml.etree.ElementTree as ET

# ---------------------------------------------------------------------------
# Unicode 符号 → LaTeX
# ---------------------------------------------------------------------------
GREEK = {
    "α": "\\alpha", "β": "\\beta", "γ": "\\gamma", "δ": "\\delta", "ε": "\\epsilon",
    "ζ": "\\zeta", "η": "\\eta", "θ": "\\theta", "ι": "\\iota",
    "κ": "\\kappa", "λ": "\\lambda", "μ": "\\mu", "ν": "\\nu", "ξ": "\\xi",
    "π": "\\pi", "ρ": "\\rho", "σ": "\\sigma", "τ": "\\tau", "υ": "\\upsilon",
    "φ": "\\phi", "χ": "\\chi", "ψ": "\\psi", "ω": "\\omega",
    "Γ": "\\Gamma", "Δ": "\\Delta", "Θ": "\\Theta", "Λ": "\\Lambda", "Ξ": "\\Xi",
    "Π": "\\Pi", "Σ": "\\Sigma", "Υ": "\\Upsilon", "Φ": "\\Phi", "Ψ": "\\Psi",
    "Ω": "\\Omega",
}

OPERATORS = {
    "∑": "\\sum", "∫": "\\int", "∏": "\\prod", "∐": "\\coprod", "∂": "\\partial",
    "∇": "\\nabla", "∞": "\\infty", "×": "\\times", "·": "\\cdot", "÷": "\\div",
    "±": "\\pm", "∓": "\\mp", "≤": "\\leq", "≥": "\\geq", "≠": "\\neq",
    "≈": "\\approx", "≡": "\\equiv", "∝": "\\propto", "≃": "\\simeq", "≅": "\\cong",
    "→": "\\to", "←": "\\leftarrow", "↦": "\\mapsto", "⇒": "\\Rightarrow",
    "⇔": "\\Leftrightarrow", "∈": "\\in", "∉": "\\notin", "⊂": "\\subset",
    "⊆": "\\subseteq", "⊃": "\\supset", "∪": "\\cup", "∩": "\\cap", "∖": "\\setminus",
    "∧": "\\land", "∨": "\\lor", "¬": "\\neg", "∀": "\\forall", "∃": "\\exists",
    "⊗": "\\otimes", "⊕": "\\oplus", "⊙": "\\odot", "∘": "\\circ", "•": "\\bullet",
    "∥": "\\parallel", "⊥": "\\perp", "∅": "\\emptyset", "ℕ": "\\mathbb{N}",
    "ℝ": "\\mathbb{R}", "ℤ": "\\mathbb{Z}", "ℂ": "\\mathbb{C}", "ℚ": "\\mathbb{Q}",
    "ℏ": "\\hbar", "ℓ": "\\ell", "√": "\\sqrt", "…": "\\ldots", "⋯": "\\cdots",
    "⟨": "\\langle", "⟩": "\\rangle", "‖": "\\|", "′": "'", "″": "''",
    "−": "-", "‐": "-", "’": "'",
}

FENCE_OPEN = {"(": "(", "[": "[", "{": "\\{", "⟨": "\\langle", "〈": "\\langle", "|": "|", "‖": "\\|"}
FENCE_CLOSE = {")": ")", "]": "]", "}": "\\}", "⟩": "\\rangle", "〉": "\\rangle", "|": "|", "‖": "\\|"}

MATHVARIANTS = {
    "bold": "\\mathbf", "bold-italic": "\\boldsymbol", "normal": "\\mathrm",
    "double-struck": "\\mathbb", "fraktur": "\\mathfrak", "script": "\\mathcal",
    "sans-serif": "\\mathsf", "monospace": "\\mathtt",
}

MO_ATOMIC = {
    "+": "+", "-": "-", "=": "=", "<": "<", ">": ">", "/": "/", "*": "\\ast",
    "!": "!", "?": "?", ":": ":", ";": "\\;", ",": "\\,", ".": ".",
}


def local(tag):
    return tag.split("}")[-1]


def text_of(elem):
    return "".join(elem.itertext()).strip()


def children(elem):
    return [c for c in elem if isinstance(c.tag, str)]


def is_greek_char(ch):
    return ch in GREEK


def wrap_variant(body, glyph, mv):
    if not mv or mv == "italic":
        return body
    cmd = MATHVARIANTS.get(mv)
    if not cmd:
        return body
    if mv == "bold" and is_greek_char(glyph):
        return "\\boldsymbol{%s}" % GREEK.get(glyph, glyph)
    if glyph in GREEK or glyph in OPERATORS:
        return "%s{%s}" % (cmd, glyph)
    return "%s{%s}" % (cmd, body)


# ---------------------------------------------------------------------------
# MathML → LaTeX
# ---------------------------------------------------------------------------
def mml_to_latex(elem):
    tag = local(elem.tag)
    kids = children(elem)

    if tag == "mi":
        t = text_of(elem)
        glyph = t
        if t in GREEK:
            body = GREEK[t]
        elif t in OPERATORS:
            body = OPERATORS[t]
        elif len(t) == 1 and t.isascii() and t.isalpha():
            body = t
        else:
            body = "\\mathrm{%s}" % t
        return wrap_variant(body, glyph, elem.get("mathvariant"))

    if tag == "mn":
        return text_of(elem)

    if tag == "mo":
        t = text_of(elem)
        if elem.get("fence") == "true" or t in FENCE_OPEN or t in FENCE_CLOSE:
            if t in FENCE_OPEN:
                return FENCE_OPEN[t]
            if t in FENCE_CLOSE:
                return FENCE_CLOSE[t]
        if t in OPERATORS:
            return OPERATORS[t]
        if t in MO_ATOMIC:
            return MO_ATOMIC[t]
        # 未知运算符：保持原文符号，避免丢项
        return t if t else ""

    if tag == "mtext":
        return "\\text{%s}" % text_of(elem)

    if tag == "mspace":
        width = elem.get("width", "")
        if width and "thin" in width:
            return "\\,"
        if width and "thick" in width:
            return "\\;"
        return "\\;"

    if tag in ("mrow", "mstyle", "semantics", "math", "annotation-xml"):
        return "".join(mml_to_latex(c) for c in kids)

    if tag == "mfrac":
        if len(kids) < 2:
            return "\\frac{}{}"
        return "\\frac{%s}{%s}" % (mml_to_latex(kids[0]), mml_to_latex(kids[1]))

    if tag == "msqrt":
        return "\\sqrt{%s}" % "".join(mml_to_latex(c) for c in kids)

    if tag == "mroot":
        if len(kids) < 2:
            return "\\sqrt{%s}" % (mml_to_latex(kids[0]) if kids else "")
        return "\\sqrt[%s]{%s}" % (mml_to_latex(kids[1]), mml_to_latex(kids[0]))

    if tag == "msup":
        if len(kids) < 2:
            return mml_to_latex(kids[0]) if kids else ""
        return "%s^{%s}" % (mml_to_latex(kids[0]), mml_to_latex(kids[1]))

    if tag == "msub":
        if len(kids) < 2:
            return mml_to_latex(kids[0]) if kids else ""
        return "%s_{%s}" % (mml_to_latex(kids[0]), mml_to_latex(kids[1]))

    if tag == "msubsup":
        if len(kids) < 3:
            return "".join(mml_to_latex(c) for c in kids)
        return "%s_{%s}^{%s}" % (mml_to_latex(kids[0]), mml_to_latex(kids[1]), mml_to_latex(kids[2]))

    if tag == "mover":
        if len(kids) < 2:
            return mml_to_latex(kids[0]) if kids else ""
        return "%s^{%s}" % (mml_to_latex(kids[0]), mml_to_latex(kids[1]))

    if tag == "munder":
        if len(kids) < 2:
            return mml_to_latex(kids[0]) if kids else ""
        return "%s_{%s}" % (mml_to_latex(kids[0]), mml_to_latex(kids[1]))

    if tag == "munderover":
        if len(kids) < 3:
            return "".join(mml_to_latex(c) for c in kids)
        return "%s_{%s}^{%s}" % (mml_to_latex(kids[0]), mml_to_latex(kids[1]), mml_to_latex(kids[2]))

    if tag == "mfenced":
        op = elem.get("open", "(")
        cl = elem.get("close", ")")
        sep = elem.get("separators", ",")
        seps = list(sep)
        parts = []
        for i, c in enumerate(kids):
            parts.append(mml_to_latex(c))
            if i < len(kids) - 1:
                s = seps[min(i, len(seps) - 1)] if seps else ","
                parts.append(s if s != "," else ",\\,")
        return "\\left%s %s \\right%s" % (op, " ".join(parts), cl)

    if tag == "mtable":
        rows = []
        ncols = 0
        for r in kids:
            rtag = local(r.tag)
            cells = children(r) if rtag == "mtr" else children(r)[1:] if rtag == "mlabeledtr" and children(r) else children(r)
            cells = [c for c in cells if local(c.tag) == "mtd"]
            ncols = max(ncols, len(cells))
            rows.append(" & ".join(mml_to_latex(c) for c in cells))
        colspec = "c" * max(ncols, 1)
        body = " \\\\ ".join(rows)
        return "\\begin{array}{%s} %s \\end{array}" % (colspec, body)

    if tag == "mlabeledtr":
        # 标签列（公式编号）另作记录，正文只取内容列
        cells = kids
        return " ".join(mml_to_latex(c) for c in cells[1:]) if len(cells) > 1 else ""

    if tag == "mphantom":
        return "\\phantom{%s}" % "".join(mml_to_latex(c) for c in kids)

    if tag == "menclose":
        notation = elem.get("notation", "")
        inner = "".join(mml_to_latex(c) for c in kids)
        if notation == "box":
            return "\\boxed{%s}" % inner
        return inner

    if tag == "annotation":
        return ""

    # 未知标签：递归拼接子节点，不静默丢弃
    if kids:
        return "".join(mml_to_latex(c) for c in kids)
    return text_of(elem)


# ---------------------------------------------------------------------------
# 符号收集与定位
# ---------------------------------------------------------------------------
def collect_mi(root, formula_id):
    """收集公式内的 mi 符号及其路径。"""
    out = []

    def _walk(node, prefix):
        if not isinstance(node.tag, str):
            return
        tag = local(node.tag)
        if tag == "mi":
            glyph = text_of(node)
            if glyph:
                out.append({
                    "glyph": glyph,
                    "mathvariant": node.get("mathvariant"),
                    "path": "/".join(prefix),
                    "formula": formula_id,
                })
            return
        counts = {}
        for c in node:
            if not isinstance(c.tag, str):
                continue
            ctag = local(c.tag)
            counts[ctag] = counts.get(ctag, 0) + 1
            _walk(c, prefix + [("%s[%d]" % (ctag, counts[ctag]))])

    _walk(root, ["math"])
    return out


def collect_mn(root, formula_id):
    out = []
    for mn in root.iter():
        if not isinstance(mn.tag, str):
            continue
        if local(mn.tag) == "mn":
            v = text_of(mn)
            if v:
                out.append({"value": v, "formula": formula_id})
    return out


def _label_of(elem):
    """优先取 label/number 属性，其次取子节点 <label> 文本。"""
    val = elem.get("label") or elem.get("number")
    if val:
        return val
    for c in elem:
        if isinstance(c.tag, str) and local(c.tag) == "label":
            t = text_of(c)
            if t:
                return t
    return None


def iter_math_trees(xml_root):
    """返回 (formula_id, math_elem, label) 生成器。

    递归遍历并追踪最近的 formula/equation 祖先，避免同一 math 被重复产出；
    math 自身属性优先，否则继承祖先 formula 的 id/label。
    """
    FORMULA_TAGS = ("formula", "disp-formula", "inline-formula", "equation", "math")

    def walk(elem, anc_id, anc_label):
        if not isinstance(elem.tag, str):
            return
        tag = local(elem.tag)
        fid = elem.get("id") or elem.get("source-id") or elem.get("sourceId")
        lab = _label_of(elem)
        if tag == "math":
            yield (fid or anc_id), elem, (lab or anc_label)
            return  # 不深入 math 内部，避免重复收集
        if tag in FORMULA_TAGS:
            anc_id = fid or anc_id
            anc_label = lab or anc_label
        for c in elem:
            yield from walk(c, anc_id, anc_label)

    yield from walk(xml_root, None, None)


# ---------------------------------------------------------------------------
# 解析主流程
# ---------------------------------------------------------------------------
def parse_xml_file(xml_path):
    try:
        tree = ET.parse(xml_path)
    except (ET.ParseError, OSError) as e:
        return None, "xml_parse_error: %s" % e
    root = tree.getroot()
    formulas = []
    seen_ids = {}
    count = 0
    for fid, m, label in iter_math_trees(root):
        count += 1
        eid = fid or ("formula-%d" % count)
        if eid in seen_ids:
            eid = "%s#%d" % (eid, seen_ids[eid] + 1)
        seen_ids[eid] = seen_ids.get(eid, 0) + 1
        latex = mml_to_latex(m)
        symbols = collect_mi(m, eid)
        numbers = collect_mn(m, eid)
        formulas.append({
            "id": eid,
            "label": label,
            "latex": latex,
            "raw_mathml": ET.tostring(m, encoding="unicode")[:4000],
            "symbol_count": len(symbols),
            "numbers": numbers,
            "symbols": symbols,
        })
    return formulas, None


def build_symbol_table(formulas):
    """符号 → 首次定义位置 + 全部出现位置 + 字面形式（返回列表，键可 JSON 序列化）。"""
    table = {}
    for f in formulas:
        for s in f.get("symbols", []):
            key = "%s|%s" % (s["glyph"], s.get("mathvariant") or "")
            if key not in table:
                table[key] = {
                    "glyph": s["glyph"],
                    "mathvariant": s.get("mathvariant"),
                    "first_occurrence": "%s::%s" % (s["formula"], s["path"]),
                    "occurrences": [],
                }
            table[key]["occurrences"].append("%s::%s" % (s["formula"], s["path"]))
    return list(table.values())


def consistency_checks(symbols_list):
    """返回符号一致性检查结果。输入为符号记录列表。"""
    checks = []
    glyphs = {}
    for rec in symbols_list:
        glyphs.setdefault(rec["glyph"], []).append(rec)
    # 1) 同一字面符号出现多个 mathvariant → 可能标量/向量歧义
    for glyph, recs in glyphs.items():
        variants = {r["mathvariant"] for r in recs}
        if len(variants) > 1:
            checks.append({
                "type": "variant_ambiguity",
                "glyph": glyph,
                "variants": sorted(str(v) for v in variants),
                "advice": "同一字面符号出现多种字体，检查是否标量/向量/集合混用，需回原文确认定义",
            })
    # 2) 括号/花括号平衡（在 LaTeX 层做，调用方传入 formulas 时另算）
    return checks


def check_latex_balance(formulas):
    out = []
    for f in formulas:
        latex = f.get("latex", "")
        for op, cl, name in (("{", "}", "brace"), ("(", ")", "paren"), ("[", "]", "bracket")):
            diff = latex.count(op) - latex.count(cl)
            if diff != 0:
                out.append({
                    "type": "unbalanced_%s" % name,
                    "formula": f.get("id"),
                    "delta": diff,
                    "latex": latex,
                    "advice": "%s 括号不平衡（delta=%d），回原文核对层级，禁止手工合并或丢项" % (name, diff),
                })
    return out


# ---------------------------------------------------------------------------
# 安全数值核验
# ---------------------------------------------------------------------------
BINOPS = {
    ast.Add: lambda a, b: a + b, ast.Sub: lambda a, b: a - b,
    ast.Mult: lambda a, b: a * b, ast.Div: lambda a, b: a / b,
    ast.Pow: lambda a, b: a ** b, ast.Mod: lambda a, b: a % b,
    ast.FloorDiv: lambda a, b: a // b,
}
UNARY = {ast.USub: lambda a: -a, ast.UAdd: lambda a: +a}
FUNCS = {
    "sqrt": math.sqrt, "exp": math.exp, "log": math.log, "log10": math.log10,
    "ln": math.log, "sin": math.sin, "cos": math.cos, "tan": math.tan,
    "asin": math.asin, "acos": math.acos, "atan": math.atan,
    "abs": abs, "min": min, "max": max, "floor": math.floor, "ceil": math.ceil,
}
CONSTS = {"pi": math.pi, "e": math.e, "tau": math.tau, "inf": math.inf}


def safe_eval(expr, values):
    tree = ast.parse(expr, mode="eval")

    def ev(node):
        if isinstance(node, ast.Expression):
            return ev(node.body)
        if isinstance(node, ast.Constant):
            v = node.value
            if isinstance(v, (int, float, complex)):
                return v
            raise ValueError("non-numeric constant")
        if isinstance(node, ast.Name):
            if node.id in values:
                return values[node.id]
            if node.id in CONSTS:
                return CONSTS[node.id]
            raise ValueError("unknown symbol: %s" % node.id)
        if isinstance(node, ast.BinOp):
            op = BINOPS.get(type(node.op))
            if op is None:
                raise ValueError("op not allowed: %s" % type(node.op).__name__)
            return op(ev(node.left), ev(node.right))
        if isinstance(node, ast.UnaryOp):
            op = UNARY.get(type(node.op))
            if op is None:
                raise ValueError("unary not allowed")
            return op(ev(node.operand))
        if isinstance(node, ast.Call):
            if not isinstance(node.func, ast.Name) or node.func.id not in FUNCS:
                raise ValueError("func not allowed")
            args = [ev(a) for a in node.args]
            return FUNCS[node.func.id](*args)
        raise ValueError("node not allowed: %s" % type(node).__name__)

    return ev(tree)


def numeric_check(expr, values, expected):
    try:
        computed = safe_eval(expr, values)
    except Exception as e:  # noqa: BLE001
        return {"expr": expr, "values": values, "expected": expected,
                "ok": False, "error": "evaluate_failed: %s" % e}
    rec = {"expr": expr, "values": values, "expected": expected, "computed": computed}
    if expected is None:
        rec["ok"] = True
        rec["note"] = "no_expected_given"
        return rec
    try:
        expected = float(expected)
    except (TypeError, ValueError):
        rec["ok"] = False
        rec["error"] = "expected_not_numeric"
        return rec
    diff = computed - expected
    rel = abs(diff) / max(abs(expected), 1e-300)
    rec["absolute_error"] = diff
    rec["relative_error"] = rel
    rec["sign_mismatch"] = (computed * expected < 0)
    rec["order_of_magnitude_error"] = bool(rel > 10 and abs(diff) > 1e-9)
    rec["ok"] = rel <= 1e-6
    if rec["sign_mismatch"]:
        rec["error"] = "sign_mismatch"
    elif rec["order_of_magnitude_error"]:
        rec["error"] = "order_of_magnitude_error"
    elif not rec["ok"]:
        rec["error"] = "numeric_disagreement"
    return rec


# ---------------------------------------------------------------------------
# CLI
# ---------------------------------------------------------------------------
def main(argv=None):
    ap = argparse.ArgumentParser(
        description="MathML 公式 → LaTeX / 变量表 / 一致性 / 数值核验",
        epilog="示例: python3 -B scripts/formulas.py parse-xml --xml /input/artifacts/source-formulas.xml --out /app/work",
    )
    sub = ap.add_subparsers(dest="cmd", required=True)

    p_parse = sub.add_parser("parse-xml", help="解析 XML 的 MathML 节点 → structure.json + symbols.json")
    p_parse.add_argument("--xml", required=True)
    p_parse.add_argument("--out", default=".")

    p_conv = sub.add_parser("convert", help="单个 MathML 字符串转 LaTeX（@ 前缀表示读文件）")
    p_conv.add_argument("--mml", required=True)

    p_sym = sub.add_parser("symbols", help="生成变量表")
    p_sym.add_argument("--xml", required=True)
    p_sym.add_argument("--out", default="symbols.json")

    p_chk = sub.add_parser("check", help="安全数值代入核验")
    p_chk.add_argument("--expr", required=True)
    p_chk.add_argument("--values", required=True, help='JSON 对象，如 {"a":2,"b":3}')
    p_chk.add_argument("--expected", default=None)

    p_con = sub.add_parser("consistency", help="符号一致性与括号平衡检查")
    p_con.add_argument("--symbols", required=True)
    p_con.add_argument("--out", default=None)

    args = ap.parse_args(argv)

    if args.cmd == "parse-xml":
        formulas, err = parse_xml_file(args.xml)
        if err:
            print(json.dumps({"ok": False, "error": err}, ensure_ascii=False, indent=2))
            return 1
        symbols = build_symbol_table(formulas)
        balance = check_latex_balance(formulas)
        os.makedirs(args.out, exist_ok=True)
        structure_path = os.path.join(args.out, "structure.json")
        symbols_path = os.path.join(args.out, "symbols.json")
        structure = {
            "source": args.xml,
            "formula_count": len(formulas),
            "formulas": formulas,
            "balance_checks": balance,
        }
        with open(structure_path, "w", encoding="utf-8") as f:
            json.dump(structure, f, ensure_ascii=False, indent=2)
        with open(symbols_path, "w", encoding="utf-8") as f:
            json.dump({"symbols": symbols, "consistency": consistency_checks(symbols)}, f, ensure_ascii=False, indent=2)
        print(json.dumps({
            "ok": True, "formula_count": len(formulas),
            "symbol_count": len(symbols),
            "balance_checks": balance,
            "structure": structure_path, "symbols": symbols_path,
        }, ensure_ascii=False, indent=2))
        return 0

    if args.cmd == "convert":
        src = args.mml
        if src.startswith("@"):
            with open(src[1:], "r", encoding="utf-8") as f:
                src = f.read()
        try:
            root = ET.fromstring(src)
        except ET.ParseError as e:
            print(json.dumps({"ok": False, "error": "mml_parse_error: %s" % e}, ensure_ascii=False, indent=2))
            return 1
        # 若根不是 math，找 math 子节点
        if local(root.tag) != "math":
            m = next((c for c in root.iter() if isinstance(c.tag, str) and local(c.tag) == "math"), root)
        else:
            m = root
        print(json.dumps({"ok": True, "latex": mml_to_latex(m)}, ensure_ascii=False, indent=2))
        return 0

    if args.cmd == "symbols":
        formulas, err = parse_xml_file(args.xml)
        if err:
            print(json.dumps({"ok": False, "error": err}, ensure_ascii=False, indent=2))
            return 1
        symbols = build_symbol_table(formulas)
        with open(args.out, "w", encoding="utf-8") as f:
            json.dump({"symbols": symbols, "consistency": consistency_checks(symbols)}, f, ensure_ascii=False, indent=2)
        print(json.dumps({"ok": True, "symbol_count": len(symbols), "out": args.out}, ensure_ascii=False, indent=2))
        return 0

    if args.cmd == "check":
        try:
            values = json.loads(args.values)
        except ValueError as e:
            print(json.dumps({"ok": False, "error": "values_bad_json: %s" % e}, ensure_ascii=False, indent=2))
            return 1
        rec = numeric_check(args.expr, values, args.expected)
        print(json.dumps(rec, ensure_ascii=False, indent=2))
        return 0 if rec.get("ok") else 1

    if args.cmd == "consistency":
        with open(args.symbols, "r", encoding="utf-8") as f:
            data = json.load(f)
        symbols = data.get("symbols", data)
        checks = consistency_checks(symbols)
        if args.out:
            with open(args.out, "w", encoding="utf-8") as f:
                json.dump({"checks": checks}, f, ensure_ascii=False, indent=2)
        print(json.dumps({"ok": True, "check_count": len(checks), "checks": checks}, ensure_ascii=False, indent=2))
        return 0

    ap.print_help()
    return 1


if __name__ == "__main__":
    sys.exit(main())
