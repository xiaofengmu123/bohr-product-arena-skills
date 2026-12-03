#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""formulas.py — 阶段 1/2：公式提取、MathML→LaTeX 保真还原、变量清单、数值核验。

用法:
    python3 -B scripts/formulas.py --input /input --output /app/output --work /app/work
    [--definitions work/definitions.json] [--substitutions work/substitutions.json]
    [--expected work/expected.json]

输入自动发现（不假设固定文件名）: 优先 artifacts/*.xml 的 MathML 节点
    (publisher-source.xml / source-formulas.xml)；无 XML 时退化为 LaTeX/文本扫描。
输出（增量，不覆盖 bootstrap 已写字段）: result.json 的 parsed/sources/uncertainty/
    change_log，work/structure.json，output/full_formulas.md。

诚实性: 变量定义默认 provenance=not_reported；脚本自带的常见记法仅作
    provenance=assumed 的「常识补充提示」，绝不冒充原文定义。
"""

from __future__ import annotations

import argparse
import ast
import datetime
import json
import math
import operator
import os
import re
import sys
import xml.etree.ElementTree as ET

VERSION = "2.0.0"
ALLOWED_STATUS = ("ok", "partial", "insufficient_evidence", "input_error")

# ---- 字符映射 ----
GREEK = {
    "α": "\\alpha", "β": "\\beta", "γ": "\\gamma", "δ": "\\delta",
    "ε": "\\varepsilon", "ϵ": "\\epsilon", "ζ": "\\zeta", "η": "\\eta",
    "θ": "\\theta", "ϑ": "\\vartheta", "ι": "\\iota", "κ": "\\kappa",
    "λ": "\\lambda", "μ": "\\mu", "ν": "\\nu", "ξ": "\\xi", "ο": "o",
    "π": "\\pi", "ϖ": "\\varpi", "ρ": "\\rho", "ϱ": "\\varrho",
    "σ": "\\sigma", "ς": "\\varsigma", "τ": "\\tau", "υ": "\\upsilon",
    "φ": "\\varphi", "ϕ": "\\phi", "χ": "\\chi", "ψ": "\\psi", "ω": "\\omega",
    "Γ": "\\Gamma", "Δ": "\\Delta", "Θ": "\\Theta", "Λ": "\\Lambda",
    "Ξ": "\\Xi", "Π": "\\Pi", "Σ": "\\Sigma", "Υ": "\\Upsilon",
    "Φ": "\\Phi", "Ψ": "\\Psi", "Ω": "\\Omega",
}

NAMED_FUNCS = {
    "sin": "\\sin", "cos": "\\cos", "tan": "\\tan", "cot": "\\cot",
    "sec": "\\sec", "csc": "\\csc", "arcsin": "\\arcsin", "arccos": "\\arccos",
    "arctan": "\\arctan", "sinh": "\\sinh", "cosh": "\\cosh", "tanh": "\\tanh",
    "ln": "\\ln", "log": "\\log", "lg": "\\lg", "exp": "\\exp",
    "lim": "\\lim", "sup": "\\sup", "inf": "\\inf", "max": "\\max",
    "min": "\\min", "det": "\\det", "gcd": "\\gcd", "arg": "\\arg",
    "dim": "\\dim", "ker": "\\ker", "mod": "\\bmod",
}

UNICODE_OPS = {
    "∑": "\\sum", "∫": "\\int", "∬": "\\iint", "∭": "\\iiint",
    "∮": "\\oint", "∏": "\\prod", "∐": "\\coprod",
    "∂": "\\partial", "∇": "\\nabla",
    "×": "\\times", "·": "\\cdot", "÷": "\\div", "∗": "\\ast",
    "±": "\\pm", "∓": "\\mp",
    "≤": "\\leq", "≥": "\\geq", "≪": "\\ll", "≫": "\\gg",
    "≠": "\\neq", "≈": "\\approx", "∼": "\\sim", "≃": "\\simeq",
    "≅": "\\cong", "≡": "\\equiv", "∝": "\\propto",
    "∞": "\\infty", "→": "\\to", "←": "\\leftarrow", "↔": "\\leftrightarrow",
    "⇒": "\\Rightarrow", "⇐": "\\Leftarrow", "⇔": "\\Leftrightarrow",
    "∈": "\\in", "∉": "\\notin", "⊂": "\\subset", "⊆": "\\subseteq",
    "⊃": "\\supset", "⊇": "\\supseteq", "∪": "\\cup", "∩": "\\cap",
    "∅": "\\emptyset", "∀": "\\forall", "∃": "\\exists",
    "∧": "\\land", "∨": "\\lor", "¬": "\\neg",
    "∘": "\\circ", "⊕": "\\oplus", "⊗": "\\otimes", "⊙": "\\odot",
    "⟨": "\\langle", "⟩": "\\rangle", "∥": "\\parallel", "⊥": "\\perp",
    "′": "'", "″": "''", "‴": "'''", "†": "\\dagger", "‡": "\\ddagger",
    "√": "\\sqrt{}", "−": "-", "–": "-", "—": "-",
}

ASCII_OPS = {
    "<": "\\lt", ">": "\\gt", "|": "\\mid", "‖": "\\parallel",
}

MATHVARIANTS = {
    "bold": ("\\mathbf{", "}"),
    "bold-italic": ("\\boldsymbol{", "}"),
    "italic": ("\\mathit{", "}"),
    "double-struck": ("\\mathbb{", "}"),
    "script": ("\\mathcal{", "}"),
    "fraktur": ("\\mathfrak{", "}"),
    "sans-serif": ("\\mathsf{", "}"),
    "monospace": ("\\mathtt{", "}"),
    "normal": ("\\mathrm{", "}"),
}

COMMON_HINTS = {
    # 常见记法提示，仅供 Agent 核对，绝不作为原文定义。
    "α": "角度/显著性水平等", "π": "圆周率", "e": "自然常数", "θ": "角度参数",
    "σ": "标准差", "μ": "均值/磁导率", "λ": "波长/特征值", "Δ": "差值/变化量",
    "Σ": "求和符号", "∫": "积分符号",
}


def _now_utc() -> str:
    return datetime.datetime.now(datetime.timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")


def _log(change_log, event, detail):
    change_log.append({"ts": _now_utc(), "event": event, "detail": detail})


def _read_json(path):
    with open(path, "r", encoding="utf-8-sig") as fh:
        return json.load(fh)


def _write_json(path, obj):
    with open(path, "w", encoding="utf-8") as fh:
        json.dump(obj, fh, ensure_ascii=False, indent=2)
        fh.write("\n")


def _write_text(path, text):
    with open(path, "w", encoding="utf-8") as fh:
        fh.write(text)


def _local_name(tag: str) -> str:
    return tag.rsplit("}", 1)[-1] if "}" in tag else tag


def _kids(elem):
    return [c for c in elem if hasattr(c, "tag") and isinstance(c.tag, str)]


def _text_of(elem) -> str:
    return "".join(elem.itertext())


def _escape_text(s: str) -> str:
    s = (s or "").replace("\\", "\\textbackslash{}")
    for ch, rep in (("{", "\\{"), ("}", "\\}"), ("$", "\\$"), ("&", "\\&"),
                    ("#", "\\#"), ("%", "\\%"), ("_", "\\_"), ("^", "\\^{}")):
        s = s.replace(ch, rep)
    return s


# ---- MathML -> LaTeX ----
def _mi_to_latex(elem) -> str:
    text = (elem.text or "").strip()
    mv = elem.get("mathvariant")
    inner = _identifier_to_latex(text)
    if mv and mv in MATHVARIANTS:
        left, right = MATHVARIANTS[mv]
        return left + _strip_outer_cmd(inner) + right
    return inner


def _strip_outer_cmd(s: str) -> str:
    """\\frac{a}{b} -> a 保留不了结构，这里只对简单命令解包。"""
    if s.startswith("\\") and s.endswith("}") and "{" in s:
        return s[s.index("{") + 1:-1]
    return s


def _identifier_to_latex(s: str) -> str:
    s = (s or "").strip()
    if not s:
        return "{}"
    if s in GREEK:
        return GREEK[s]
    if s in NAMED_FUNCS:
        return NAMED_FUNCS[s]
    if len(s) == 1:
        if s in UNICODE_OPS:
            return UNICODE_OPS[s]
        if s in ASCII_OPS:
            return ASCII_OPS[s]
        return s  # 单字符默认斜体变量
    if s.isdigit():
        return s
    # 多字符标识符用 upright，避免被读成逐字符乘积
    return "\\mathrm{" + _escape_text(s) + "}"


def _mo_to_latex(elem) -> str:
    text = (elem.text or "").strip()
    fence = elem.get("fence") == "true"
    if fence:
        d = text
        if d in ("(", ")"):
            return "\\left(" if d == "(" else "\\right)"
        if d in ("[", "]"):
            return "\\left[" if d == "[" else "\\right]"
        if d in ("{", "}"):
            return "\\left\\{" if d == "{" else "\\right\\}"
        if d == "|":
            return "\\left|" if elem.get("form") in ("prefix", None) else "\\right|"
    if text in UNICODE_OPS:
        return UNICODE_OPS[text]
    if text in ASCII_OPS:
        return ASCII_OPS[text]
    if text == "^":
        return "\\textasciicircum{}"
    if text == "_":
        return "\\_"
    if text in ("(", ")", "[", "]", ",", ";", ":", ".", "+", "-",
                "=", "/", "*", "'", "!", "?", "~"):
        return text
    if text in ("{", "}"):
        return "\\{" if text == "{" else "\\}"
    if text in ("\u2061", "\u2062", "\u2063", "\u2064"):
        return ""  # 不可见运算符
    if not text:
        return ""
    return "\\;{}" if text == "&InvisibleTimes;" else "{" + text + "}"


def _join(elem, sep: str = "") -> str:
    return sep.join(_mml(c) for c in _kids(elem))


def _delim(ch: str) -> str:
    if ch in (".", ""):
        return "."
    if ch == "{" or ch == "}":
        return "\\" + ch
    return ch


def _mfenced(elem) -> str:
    open_d = elem.get("open", "(")
    close_d = elem.get("close", ")")
    seps = elem.get("separators", ",")
    parts = [_mml(c) for c in _kids(elem)]
    body = ""
    for i, p in enumerate(parts):
        if i > 0:
            body += _sep_to_latex(seps[min(i - 1, len(seps) - 1)])
        body += p
    return "\\left" + _delim(open_d) + " " + body + " \\right" + _delim(close_d)


def _sep_to_latex(sep: str) -> str:
    if sep == ",":
        return ","
    if sep in (";", "|", ":"):
        return "\\ " + ("\\;" if sep == ";" else sep) + "\\ "
    return sep


def _table_to_latex(elem) -> str:
    rows = [c for c in _kids(elem) if _local_name(c.tag) in ("mtr", "mlabeledtr")]
    if not rows:
        return ""
    ncols = 0
    for r in rows:
        n = sum(1 for x in _kids(r) if _local_name(x.tag) == "mtd")
        ncols = max(ncols, n)
    ncols = max(ncols, 1)

    # 依据列对齐属性选择环境（保守默认 matrix；两列 left/right 对齐常见于分段函数 -> cases）
    env = "matrix"
    colspecs = elem.get("columnalign") or ""
    if ncols == 2 and re.search(r"(left|right)", colspecs):
        env = "cases"

    lines = []
    for r in rows:
        cells = [_mml(x) for x in _kids(r) if _local_name(x.tag) == "mtd"]
        cells += [""] * (ncols - len(cells))
        lines.append(" & ".join(cells) + " \\\\")
    return "\\begin{" + env + "}\n" + "\n".join(lines) + "\n\\end{" + env + "}"


def _content_apply(elem) -> str:
    ks = _kids(elem)
    if not ks:
        return "{}"
    head = ks[0]
    args = [_mml(k) for k in ks[1:]]
    name = _text_of(head).strip()
    htag = _local_name(head.tag)
    simple = {
        "plus": lambda a: " + ".join(a),
        "minus": lambda a: " - ".join(a) if len(a) > 1 else "-" + a[0],
        "times": lambda a: " \\times ".join(a),
        "divide": lambda a: "\\frac{" + a[0] + "}{" + (a[1] if len(a) > 1 else "1") + "}",
        "power": lambda a: a[0] + "^{" + (a[1] if len(a) > 1 else "1") + "}",
        "root": lambda a: "\\sqrt{" + (a[-1] if a else "") + "}",
        "eq": lambda a: " = ".join(a),
        "neq": lambda a: " \\neq ".join(a),
        "lt": lambda a: " \\lt ".join(a),
        "gt": lambda a: " \\gt ".join(a),
        "leq": lambda a: " \\leq ".join(a),
        "geq": lambda a: " \\geq ".join(a),
        "and": lambda a: " \\land ".join(a),
        "or": lambda a: " \\lor ".join(a),
    }
    if name in simple:
        return simple[name](args)
    if name in NAMED_FUNCS:
        return NAMED_FUNCS[name] + "\\left(" + ", ".join(args) + "\\right)"
    if htag in ("ci", "csymbol") and name:
        return "\\operatorname{" + _escape_text(name) + "}\\left(" + ", ".join(args) + "\\right)"
    # 通用前缀形式
    return "(" + _mml(head) + " " + " ".join(args) + ")"


def _mml(elem) -> str:
    tag = _local_name(elem.tag)

    if tag in ("math", "mrow", "mstyle", "mpadded"):
        return _join(elem)
    if tag in ("semantics",):
        # 优先取 presentation 子节点
        for c in _kids(elem):
            if _local_name(c.tag) in ("mrow", "mfrac", "msup", "msub", "mi", "mn",
                                       "mtable", "mstyle"):
                return _mml(c)
        return _join(elem)
    if tag == "annotation":
        enc = elem.get("encoding", "")
        if enc in ("application/x-tex", "text/x-tex", "LaTeX", "latex"):
            return (elem.text or "").strip()
        if _kids(elem):
            return _join(elem)
        return ""
    if tag == "annotation-xml":
        enc = elem.get("encoding", "")
        if enc in ("application/x-tex", "text/x-tex", "LaTeX", "latex"):
            return (elem.text or "").strip()
        return _join(elem)
    if tag == "mfrac":
        ks = _kids(elem)
        num = _mml(ks[0]) if ks else ""
        den = _mml(ks[1]) if len(ks) > 1 else ""
        return "\\frac{" + num + "}{" + den + "}"
    if tag == "msqrt":
        return "\\sqrt{" + _join(elem) + "}"
    if tag == "mroot":
        ks = _kids(elem)
        base = _mml(ks[0]) if ks else ""
        idx = _mml(ks[1]) if len(ks) > 1 else ""
        return "\\sqrt[" + idx + "]{" + base + "}"
    if tag == "msub":
        ks = _kids(elem)
        base = _mml(ks[0]) if ks else ""
        sub = _mml(ks[1]) if len(ks) > 1 else ""
        return "{" + base + "}_{" + sub + "}"
    if tag == "msup":
        ks = _kids(elem)
        base = _mml(ks[0]) if ks else ""
        sup = _mml(ks[1]) if len(ks) > 1 else ""
        return "{" + base + "}^{" + sup + "}"
    if tag == "msubsup":
        ks = _kids(elem)
        base = _mml(ks[0]) if ks else ""
        sub = _mml(ks[1]) if len(ks) > 1 else ""
        sup = _mml(ks[2]) if len(ks) > 2 else ""
        return "{" + base + "}_{" + sub + "}^{" + sup + "}"
    if tag == "munder":
        ks = _kids(elem)
        base = _mml(ks[0]) if ks else ""
        und = _mml(ks[1]) if len(ks) > 1 else ""
        return "\\underset{" + und + "}{" + base + "}"
    if tag == "mover":
        ks = _kids(elem)
        base = _mml(ks[0]) if ks else ""
        ovr = _mml(ks[1]) if len(ks) > 1 else ""
        return "\\overset{" + ovr + "}{" + base + "}"
    if tag == "munderover":
        ks = _kids(elem)
        base = _mml(ks[0]) if ks else ""
        und = _mml(ks[1]) if len(ks) > 1 else ""
        ovr = _mml(ks[2]) if len(ks) > 2 else ""
        return "\\underset{" + und + "}{\\overset{" + ovr + "}{" + base + "}}"
    if tag == "mtable":
        return _table_to_latex(elem)
    if tag == "mtr":
        return " & ".join(_mml(c) for c in _kids(elem))
    if tag in ("mtd", "mlabeledtr"):
        return _join(elem)
    if tag == "mfenced":
        return _mfenced(elem)
    if tag == "mi":
        return _mi_to_latex(elem)
    if tag == "mn":
        return (elem.text or "").strip()
    if tag == "mo":
        return _mo_to_latex(elem)
    if tag in ("mtext", "ms"):
        return "\\text{" + _escape_text(_text_of(elem)) + "}"
    if tag == "mspace":
        return "\\;"
    if tag == "mphantom":
        return "\\phantom{" + _join(elem) + "}"
    if tag == "apply":
        return _content_apply(elem)
    if tag == "ci":
        return _identifier_to_latex(_text_of(elem))
    if tag == "cn":
        return _text_of(elem).strip()
    if tag == "csymbol":
        return "\\mathrm{" + _escape_text(_text_of(elem)) + "}"
    if tag == "merror":
        return "\\text{?}"
    if tag == "none":
        return ""
    # 未知节点：递归子节点
    return _join(elem)


# ---- 数值核验：MathML -> Python 安全表达式 + AST 求值 ----
def _mfrac_py(elem, bindings):
    ks = _kids(elem)
    num = _mml_py(ks[0], bindings) if ks else "0"
    den = _mml_py(ks[1], bindings) if len(ks) > 1 else "1"
    return "(" + num + ")/(" + den + ")"


def _mml_py(elem, bindings):
    tag = _local_name(elem.tag)
    if tag == "mn":
        return (elem.text or "").strip().replace(",", "")
    if tag == "mi" or tag == "ci":
        sym = (elem.text or "").strip()
        if sym in bindings:
            return repr(bindings[sym])
        raise KeyError(f"未绑定的符号: {sym}")
    if tag == "mo":
        text = (elem.text or "").strip()
        m = {"+": "+", "-": "-", "×": "*", "·": "*", "÷": "/", "∗": "*", "/": "/",
             "−": "-"}
        if text in m:
            return m[text]
        if text in ("(", ")"):
            return text
        raise ValueError(f"不可计算的运算符: {text}")
    if tag in ("mrow", "mstyle", "math", "semantics"):
        return "".join(_mml_py(c, bindings) for c in _kids(elem))
    if tag == "mfrac":
        return _mfrac_py(elem, bindings)
    if tag == "msqrt":
        return "sqrt(" + "".join(_mml_py(c, bindings) for c in _kids(elem)) + ")"
    if tag == "mroot":
        ks = _kids(elem)
        idx = _mml_py(ks[1], bindings) if len(ks) > 1 else "2"
        base = _mml_py(ks[0], bindings) if ks else "0"
        return "pow(" + base + ", 1/(" + idx + "))"
    if tag == "msup":
        ks = _kids(elem)
        base = _mml_py(ks[0], bindings) if ks else "0"
        sup = _mml_py(ks[1], bindings) if len(ks) > 1 else "1"
        return "pow(" + base + ", " + sup + ")"
    if tag == "msub":
        # x_{i}：下标不参与数值，忽略下标只保留基
        ks = _kids(elem)
        return _mml_py(ks[0], bindings) if ks else "0"
    raise ValueError(f"节点不可数值化: {tag}")


_ALLOWED_FUNCS = {
    "sqrt": math.sqrt, "sin": math.sin, "cos": math.cos, "tan": math.tan,
    "exp": math.exp, "log": math.log, "log10": math.log10, "abs": abs,
    "pow": pow, "round": round,
}
_OPS = {
    ast.Add: operator.add, ast.Sub: operator.sub, ast.Mult: operator.mul,
    ast.Div: operator.truediv, ast.Pow: operator.pow, ast.Mod: operator.mod,
    ast.USub: operator.neg, ast.UAdd: operator.pos,
}


def _eval_node(node):
    if isinstance(node, ast.Constant) and isinstance(node.value, (int, float)):
        return node.value
    if isinstance(node, ast.UnaryOp) and type(node.op) in _OPS:
        return _OPS[type(node.op)](_eval_node(node.operand))
    if isinstance(node, ast.BinOp) and type(node.op) in _OPS:
        return _OPS[type(node.op)](_eval_node(node.left), _eval_node(node.right))
    if isinstance(node, ast.Call) and isinstance(node.func, ast.Name):
        name = node.func.id
        if name in _ALLOWED_FUNCS:
            args = [_eval_node(a) for a in node.args]
            return _ALLOWED_FUNCS[name](*args)
    raise ValueError("表达式包含不支持的节点")


def safe_eval(expr: str):
    expr = expr.replace("^", "**")
    tree = ast.parse(expr, mode="eval")
    return _eval_node(tree.body)


# ---- 变量提取 ----
def _collect_symbols(elem, formula_id, src, seen):
    tag = _local_name(elem.tag)
    if tag in ("mi", "ci"):
        text = (elem.text or "").strip()
        if text and text not in UNICODE_OPS:
            rec = seen.setdefault(text, {
                "symbol": text,
                "latex": _identifier_to_latex(text),
                "definition": None,
                "unit": None,
                "range": None,
                "provenance": "not_reported",
                "hint": COMMON_HINTS.get(text),
                "first_seen": [],
            })
            loc = src + "#" + formula_id
            if loc not in rec["first_seen"]:
                rec["first_seen"].append(loc)
    for c in _kids(elem):
        _collect_symbols(c, formula_id, src, seen)


# ---- 主流程 ----
def _find_xml_files(input_dir):
    out = []
    for root, dirs, names in os.walk(input_dir):
        dirs.sort()
        names.sort()
        for n in names:
            if n.lower().endswith((".xml", ".mml")):
                out.append(os.path.join(root, n))
    return out


def _extract_mathml_from_xml(path):
    """解析 XML，返回公式节点列表 [(formula_id, mml_element)]。容忍命名空间。"""
    try:
        tree = ET.parse(path)
    except ET.ParseError as exc:
        return None, [f"XML 解析失败 {os.path.basename(path)}: {exc}"]
    root = tree.getroot()
    found = []
    counter = 0
    for elem in root.iter():
        tag = _local_name(elem.tag)
        if tag == "math":
            counter += 1
            fid = elem.get("id") or elem.get("xml:id") or elem.get("source-id") or f"f{counter}"
            found.append((fid, elem))
    if not found:
        # 退而求其次：任何含 mfrac/msub/msup 的节点视为公式容器
        for elem in root.iter():
            tag = _local_name(elem.tag)
            if tag in ("mfrac", "msubsup", "msub", "msup", "mtable"):
                counter += 1
                fid = f"f{counter}"
                found.append((fid, elem))
                break
    return found, []


def _extract_latex_from_text(path):
    """无 MathML 时，从文本中扫描 LaTeX 公式作为兜底。"""
    try:
        with open(path, "r", encoding="utf-8-sig") as fh:
            text = fh.read()
    except (OSError, UnicodeDecodeError):
        return []
    formulas = []
    pat = re.compile(r"\$\$(.+?)\$\$|\\begin\{equation\*?\}(.+?)\\end\{equation\*?\}|\\\((.+?)\\\)", re.S)
    for i, m in enumerate(pat.finditer(text)):
        body = next((g for g in m.groups() if g is not None), "")
        body = body.strip()
        if body:
            formulas.append({"id": f"t{i + 1}", "latex": body, "source": os.path.basename(path),
                             "kind": "latex_text", "locator": f"{os.path.basename(path)}#L{m.start()}"})
    return formulas


def main(argv=None) -> int:
    ap = argparse.ArgumentParser(description="公式提取与数值核验")
    ap.add_argument("--input", default="/input")
    ap.add_argument("--output", default="/app/output")
    ap.add_argument("--work", default="/app/work")
    ap.add_argument("--definitions", default=None, help="变量定义 JSON（symbol -> 定义）")
    ap.add_argument("--substitutions", default=None, help="数值代入 JSON（symbol -> value）")
    ap.add_argument("--expected", default=None, help="期望值 JSON（formula_id -> expected）")
    args = ap.parse_args(argv)

    for d in (args.output, args.work):
        os.makedirs(d, exist_ok=True)

    result_path = os.path.join(args.output, "result.json")
    if os.path.isfile(result_path):
        try:
            result = _read_json(result_path)
        except (OSError, json.JSONDecodeError):
            result = None
    else:
        result = None
    if not isinstance(result, dict):
        result = {"case_id": "unknown", "status": "input_error", "change_log": []}

    change_log = result.get("change_log") or []
    sources = result.get("sources") or []
    uncertainty = result.get("uncertainty") or {"not_reported": [], "conflicts": [], "low_confidence": []}
    for key in ("not_reported", "conflicts", "low_confidence"):
        uncertainty.setdefault(key, [])
    parsed = result.setdefault("parsed", {
        "representation": "undetermined", "formulas": [], "variables": [],
        "derivation": {"steps": [], "assumptions": [], "boundaries": []},
        "verification": {"checked": [], "unchecked": [], "unit_issues": []}, "note": "",
    })
    _log(change_log, "formulas.start", "公式提取开始")

    formulas = []
    variables_seen = {}
    extraction_errors = []

    xml_files = _find_xml_files(args.input)
    mathml_found = False
    for xf in xml_files:
        nodes, errs = _extract_mathml_from_xml(xf)
        if errs:
            extraction_errors.extend(errs)
            continue
        if not nodes:
            continue
        mathml_found = True
        base = os.path.basename(xf)
        for fid, elem in nodes:
            latex = _mml(elem).strip()
            # 清理多余空白
            latex = re.sub(r"\s+", " ", latex).strip()
            formulas.append({
                "id": fid,
                "source": base,
                "kind": "mathml",
                "latex": latex,
                "locator": base + "#" + fid,
            })
            _collect_symbols(elem, fid, base, variables_seen)

    # 无 MathML 时退化为文本扫描
    if not mathml_found:
        for root, dirs, names in os.walk(args.input):
            for n in sorted(names):
                if n.lower().endswith((".md", ".txt", ".tex")):
                    formulas.extend(_extract_latex_from_text(os.path.join(root, n)))

    # ---- 变量定义合并 ----
    definitions = {}
    if args.definitions and os.path.isfile(args.definitions):
        try:
            definitions = _read_json(args.definitions) or {}
        except (OSError, json.JSONDecodeError) as exc:
            extraction_errors.append(f"definitions 解析失败: {exc}")

    for sym, rec in variables_seen.items():
        if sym in definitions and isinstance(definitions[sym], dict):
            d = definitions[sym]
            rec["definition"] = d.get("definition")
            rec["unit"] = d.get("unit")
            rec["range"] = d.get("range")
            prov = d.get("provenance", "inferred")
            # explicit 必须有来源与逐字引文，否则降级
            if prov == "explicit" and not (d.get("source_locator") and d.get("quote")):
                prov = "inferred"
            rec["provenance"] = prov
            rec["source_locator"] = d.get("source_locator")
            rec["quote"] = d.get("quote")
            if rec["definition"] is None:
                rec["provenance"] = "not_reported"
        else:
            if rec.get("hint"):
                rec["provenance"] = "assumed"  # 常识补充提示，非原文定义

    parsed["variables"] = list(variables_seen.values())
    parsed["formulas"] = formulas
    parsed["representation"] = "mathml" if mathml_found else ("latex_text" if formulas else "absent")

    # ---- 数值核验 ----
    substitutions = {}
    if args.substitutions and os.path.isfile(args.substitutions):
        try:
            substitutions = _read_json(args.substitutions) or {}
        except (OSError, json.JSONDecodeError) as exc:
            extraction_errors.append(f"substitutions 解析失败: {exc}")
    expected = {}
    if args.expected and os.path.isfile(args.expected):
        try:
            expected = _read_json(args.expected) or {}
        except (OSError, json.JSONDecodeError) as exc:
            extraction_errors.append(f"expected 解析失败: {exc}")

    checked = []
    unchecked = []
    unit_issues = []

    for f in formulas:
        if f["kind"] != "mathml":
            unchecked.append({"id": f["id"], "reason": "非 MathML 公式，未自动数值化"})
            continue
        # 找到对应 XML 节点重新数值化
        exp = expected.get(f["id"]) if isinstance(expected, dict) else None
        bindings = {k: v.get("value") if isinstance(v, dict) else v
                    for k, v in substitutions.items()}
        try:
            # 重新解析该公式节点
            node = None
            for xf in xml_files:
                nodes, _ = _extract_mathml_from_xml(xf)
                for fid, e in nodes:
                    if fid == f["id"]:
                        node = e
                        break
                if node is not None:
                    break
            if node is None:
                unchecked.append({"id": f["id"], "reason": "未定位到 MathML 节点"})
                continue
            expr = _mml_py(node, bindings)
            value = safe_eval(expr)
            record = {"id": f["id"], "expression": expr, "value": value,
                      "bindings": {k: v for k, v in bindings.items()}}
            if isinstance(exp, dict) and "value" in exp:
                tol = exp.get("tolerance") or 1e-6
                ev = exp["value"]
                match = isinstance(ev, (int, float)) and abs(value - ev) <= tol * max(1.0, abs(ev))
                record["expected"] = ev
                record["match"] = bool(match)
                record["residual"] = value - ev if isinstance(ev, (int, float)) else None
                # 数量级检查
                if isinstance(ev, (int, float)) and ev != 0 and value != 0:
                    ratio = abs(value / ev)
                    if ratio > 1e6 or ratio < 1e-6:
                        record["magnitude_issue"] = True
                        unit_issues.append({"id": f["id"], "detail": f"结果数量级偏离预期（比值 {ratio:.3e}）"})
                # 单位一致性（字符串级比较）
                if exp.get("unit"):
                    bindings_units = {k: (v.get("unit") if isinstance(v, dict) else None)
                                      for k, v in substitutions.items()}
                    if exp["unit"] not in [u for u in bindings_units.values() if u]:
                        unit_issues.append({"id": f["id"], "detail": f"预期单位 {exp['unit']} 未在代入单位中出现"})
            else:
                record["expected"] = None
                record["match"] = None
            checked.append(record)
        except (KeyError, ValueError, ZeroDivisionError, OverflowError, SyntaxError) as exc:
            unchecked.append({"id": f["id"], "reason": str(exc)})

    parsed["verification"] = {"checked": checked, "unchecked": unchecked, "unit_issues": unit_issues}

    # ---- 写入 sources / uncertainty 增量 ----
    for f in formulas:
        src = {"locator": f.get("locator", f.get("source", "")),
               "quote": f.get("latex", ""), "type": f.get("kind", "mathml")}
        if not any(s.get("locator") == src["locator"] for s in sources):
            sources.append(src)
    if not formulas:
        uncertainty["not_reported"].append(
            "未发现任何公式表示（无 MathML/LaTeX/文本公式），涉及推导或复算的结论需标 insufficient_evidence")
    if extraction_errors:
        uncertainty["low_confidence"].extend(extraction_errors)
    if not variables_seen:
        uncertainty["not_reported"].append("未提取到符号变量，变量表为空")

    result["parsed"] = parsed
    result["sources"] = sources
    result["uncertainty"] = uncertainty
    if result.get("status") not in ALLOWED_STATUS:
        result["status"] = "partial"

    _log(change_log, "formulas.done",
         f"提取公式 {len(formulas)} 条，变量 {len(variables_seen)} 个，核验 {len(checked)} 项")
    result["change_log"] = change_log

    # ---- 落盘 ----
    _write_json(result_path, result)
    _write_json(os.path.join(args.work, "structure.json"), {
        "representation": parsed["representation"],
        "formulas": formulas,
        "variables": parsed["variables"],
        "derivation": parsed["derivation"],
        "verification": parsed["verification"],
    })

    # 人类可读公式清单
    md = ["# 公式清单（按阅读顺序）\n",
          f"- 表示形式: {parsed['representation']}", f"- 公式数: {len(formulas)}\n"]
    for f in formulas:
        md.append(f"## {f['id']}  `{f.get('source', '')}`")
        md.append("```latex")
        md.append(f["latex"])
        md.append("```")
        md.append("")
    _write_text(os.path.join(args.output, "full_formulas.md"), "\n".join(md))

    print(f"[formulas] representation={parsed['representation']} formulas={len(formulas)} "
          f"variables={len(variables_seen)} checked={len(checked)}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
