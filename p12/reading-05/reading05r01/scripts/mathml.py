#!/usr/bin/env python3
"""mathml.py — MathML 公式解析核心（仅标准库）。

职责：
- 从 source-formulas.xml / publisher-source.xml 中提取公式节点；
- MathML → LaTeX（保留分式、上下标、根式、矩阵、希腊字母与运算符）；
- MathML → Python 可求值表达式（用于"算得回"的数值代入核验）；
- 变量（符号）提取与在原文中的定义/语境定位；
- 安全的 AST 求值器。

所有函数都是纯函数、无随机成分，重复运行结果一致。
"""
from __future__ import annotations

import ast
import html
import re
import unicodedata
from xml.etree import ElementTree as ET

MATHML_NS = "http://www.w3.org/1998/Math/MathML"

# 希腊字母：Unicode → LaTeX
GREEK = {
    "\u03b1": "\\alpha", "\u03b2": "\\beta", "\u03b3": "\\gamma",
    "\u03b4": "\\delta", "\u03b5": "\\varepsilon", "\u03f5": "\\epsilon",
    "\u03b6": "\\zeta", "\u03b7": "\\eta", "\u03b8": "\\theta",
    "\u03d1": "\\vartheta", "\u03b9": "\\iota", "\u03ba": "\\kappa",
    "\u03bb": "\\lambda", "\u03bc": "\\mu", "\u03bd": "\\nu",
    "\u03be": "\\xi", "\u03bf": "o", "\u03c0": "\\pi",
    "\u03d6": "\\varpi", "\u03c1": "\\rho", "\u03f1": "\\varrho",
    "\u03c3": "\\sigma", "\u03c2": "\\varsigma", "\u03c4": "\\tau",
    "\u03c5": "\\upsilon", "\u03c6": "\\varphi", "\u03d5": "\\phi",
    "\u03c7": "\\chi", "\u03c8": "\\psi", "\u03c9": "\\omega",
    "\u0393": "\\Gamma", "\u0394": "\\Delta", "\u0398": "\\Theta",
    "\u039b": "\\Lambda", "\u039e": "\\Xi", "\u03a0": "\\Pi",
    "\u03a3": "\\Sigma", "\u03a5": "\\Upsilon", "\u03a6": "\\Phi",
    "\u03a8": "\\Psi", "\u03a9": "\\Omega",
}

# 希腊字母 → ASCII（用于 Python 变量名）
GREEK_ASCII = {
    "\u03b1": "alpha", "\u03b2": "beta", "\u03b3": "gamma",
    "\u03b4": "delta", "\u03b5": "varepsilon", "\u03f5": "epsilon",
    "\u03b6": "zeta", "\u03b7": "eta", "\u03b8": "theta",
    "\u03d1": "vartheta", "\u03b9": "iota", "\u03ba": "kappa",
    "\u03bb": "lambda", "\u03bc": "mu", "\u03bd": "nu",
    "\u03be": "xi", "\u03bf": "o", "\u03c0": "pi",
    "\u03d6": "varpi", "\u03c1": "rho", "\u03f1": "varrho",
    "\u03c3": "sigma", "\u03c2": "varsigma", "\u03c4": "tau",
    "\u03c5": "upsilon", "\u03c6": "varphi", "\u03d5": "phi",
    "\u03c7": "chi", "\u03c8": "psi", "\u03c9": "omega",
}

# 运算符：Unicode → LaTeX
OPS = {
    "+": "+", "-": "-", "\u2212": "-", "\u00d7": "\\times",
    "\u22c5": "\\cdot", "\u00b7": "\\cdot", "\u00f7": "\\div",
    "=": "=", "\u2260": "\\neq", "<": "<", ">": ">",
    "\u2264": "\\leq", "\u2265": "\\geq", "\u00b1": "\\pm",
    "\u2213": "\\mp", "\u221d": "\\propto", "\u2192": "\\rightarrow",
    "\u2190": "\\leftarrow", "\u2194": "\\leftrightarrow",
    "\u21d2": "\\Rightarrow", "\u21d0": "\\Leftarrow",
    "\u21d4": "\\Leftrightarrow", "\u2248": "\\approx", "\u223c": "\\sim",
    "\u2243": "\\simeq", "\u2261": "\\equiv", "\u2245": "\\cong",
    "\u2208": "\\in", "\u2209": "\\notin", "\u2282": "\\subset",
    "\u2286": "\\subseteq", "\u2283": "\\supset", "\u2287": "\\supseteq",
    "\u222a": "\\cup", "\u2229": "\\cap", "\u2205": "\\emptyset",
    "\u221e": "\\infty", "\u2211": "\\sum", "\u220f": "\\prod",
    "\u222b": "\\int", "\u2202": "\\partial", "\u2207": "\\nabla",
    "\u2032": "'", "\u00b0": "^\\circ", "\u2016": "\\Vert",
    "\u27e8": "\\langle", "\u27e9": "\\rangle", "\u2026": "\\ldots",
    "\u22ef": "\\cdots", "\u22ee": "\\vdots", "\u22f1": "\\ddots",
    "\u2297": "\\otimes", "\u2295": "\\oplus", "\u00ac": "\\neg",
    "\u2227": "\\wedge", "\u2228": "\\vee", "\u2200": "\\forall",
    "\u2203": "\\exists", "\u2113": "\\ell", "\u210f": "\\hbar",
    "\u0127": "\\hbar", "\u226a": "\\ll", "\u226b": "\\gg",
    "\u223c": "\\sim", "\u2248": "\\approx", "\u22a5": "\\perp",
    "\u2225": "\\parallel", "\u2254": ":=", "\u2261": "\\equiv",
    "\u2192": "\\to", "\u22c5": "\\cdot",
}

# 常见函数名（mi 多字符时输出为 \sin 等）
FUNCS = {
    "sin", "cos", "tan", "cot", "sec", "csc", "arcsin", "arccos",
    "arctan", "sinh", "cosh", "tanh", "coth", "log", "ln", "lg",
    "exp", "lim", "max", "min", "sup", "inf", "det", "gcd", "mod",
    "Re", "Im", "arg", "dim", "ker", "deg", "tr", "diag", "rank",
    "sgn", "sign", "erf", "erfc", "Gamma", "Pr", "E", "Var", "Cov",
}

# 数值核验时允许调用的函数
_ALLOWED_CALLS = {
    "sqrt", "sin", "cos", "tan", "asin", "acos", "atan", "sinh",
    "cosh", "tanh", "log", "log10", "exp", "abs", "fabs", "min",
    "max", "pow", "floor", "ceil", "round",
}

_ACCENT_OPS = {
    "\u00af": "overline", "\u005e": "widehat", "\u007e": "tilde",
    "\u2192": "vec", "\u02d9": "dot", "\u00a8": "ddot",
    "\u005f": "bar", "\u02c6": "hat", "\u02dc": "tilde",
    "\u203e": "overline", "\u20d7": "vec", "\u2192": "vec",
}


def local(tag):
    """去掉 XML 命名空间前缀，返回本地元素名。"""
    if isinstance(tag, str) and "}" in tag:
        return tag.rsplit("}", 1)[1]
    return tag


def _tex_escape(text):
    return (text.replace("\\", "\\textbackslash{}")
                .replace("{", "\\{")
                .replace("}", "\\}")
                .replace("&", "\\&")
                .replace("%", "\\%")
                .replace("$", "\\$")
                .replace("#", "\\#")
                .replace("_", "\\_"))


def symbol_to_latex(ch):
    """单个字符 → LaTeX 符号。"""
    if ch in GREEK:
        return GREEK[ch]
    if ch in OPS:
        return OPS[ch]
    # 数学字母数字字符（斜体/粗体/手写体）规范化为 ASCII
    norm = unicodedata.normalize("NFKD", ch)
    ascii_only = "".join(c for c in norm if not unicodedata.combining(c))
    if len(ascii_only) == 1 and (ascii_only.isalpha() or ascii_only.isdigit()):
        return ascii_only
    return "\\text{%s}" % _tex_escape(ch)


def symbol_to_ascii(ch):
    """单个字符 → ASCII 标识符（供 Python 求值/变量名使用）。"""
    if ch in GREEK_ASCII:
        return GREEK_ASCII[ch]
    norm = unicodedata.normalize("NFKD", ch)
    ascii_only = "".join(c for c in norm if not unicodedata.combining(c))
    if ascii_only and ascii_only[0].isalpha():
        return ascii_only
    return "v" + str(ord(ch))


def _child_text(elem):
    return "".join(elem.itertext())


def _elems(node):
    return [c for c in list(node)]


def mi_to_latex(text):
    t = text.strip()
    if t == "":
        return ""
    if len(t) == 1:
        return symbol_to_latex(t)
    if t in FUNCS:
        return "\\" + t
    # 多字符标识符按正体处理，避免误拼
    return "\\mathrm{%s}" % _tex_escape(t)


def mo_to_latex(text):
    t = text.strip()
    if t in OPS:
        return OPS[t]
    if t in ("(", ")", "[", "]", "{", "}"):
        return t
    return "\\text{%s}" % _tex_escape(t)


def mathml_to_latex(node):
    """MathML 节点 → LaTeX。"""
    if node is None:
        return ""
    tag = local(node.tag)
    children = _elems(node)

    if tag == "math":
        return "".join(mathml_to_latex(c) for c in children)
    if tag == "mrow":
        return "".join(mathml_to_latex(c) for c in children)
    if tag == "mi":
        return mi_to_latex(_child_text(node))
    if tag == "mn":
        return _child_text(node).strip()
    if tag == "mo":
        return mo_to_latex(_child_text(node))
    if tag == "mtext":
        return "\\text{%s}" % _tex_escape(_child_text(node))
    if tag == "mspace":
        width = node.get("width", "")
        return "\\quad" if width in ("1em", "2em", "thickmathspace") else "\\,"
    if tag == "mfrac":
        if len(children) >= 2:
            return "\\frac{%s}{%s}" % (mathml_to_latex(children[0]),
                                       mathml_to_latex(children[1]))
        return "".join(mathml_to_latex(c) for c in children)
    if tag == "msqrt":
        return "\\sqrt{%s}" % "".join(mathml_to_latex(c) for c in children)
    if tag == "mroot":
        if len(children) >= 2:
            return "\\sqrt[%s]{%s}" % (mathml_to_latex(children[1]),
                                       mathml_to_latex(children[0]))
        return "".join(mathml_to_latex(c) for c in children)
    if tag == "msup":
        base = mathml_to_latex(children[0]) if children else ""
        exp = mathml_to_latex(children[1]) if len(children) > 1 else ""
        return "{%s}^{%s}" % (base, exp)
    if tag == "msub":
        base = mathml_to_latex(children[0]) if children else ""
        sub = mathml_to_latex(children[1]) if len(children) > 1 else ""
        return "{%s}_{%s}" % (base, sub)
    if tag == "msubsup":
        base = mathml_to_latex(children[0]) if children else ""
        sub = mathml_to_latex(children[1]) if len(children) > 1 else ""
        sup = mathml_to_latex(children[2]) if len(children) > 2 else ""
        return "{%s}_{%s}^{%s}" % (base, sub, sup)
    if tag == "mover":
        base = mathml_to_latex(children[0]) if children else ""
        over = _child_text(children[1]) if len(children) > 1 else ""
        acc = _ACCENT_OPS.get(over.strip(), None)
        if acc:
            return "\\%s{%s}" % (acc, base)
        return "\\overset{%s}{%s}" % (mathml_to_latex(children[1]) if len(children) > 1 else "",
                                      base)
    if tag == "munder":
        base = mathml_to_latex(children[0]) if children else ""
        under = mathml_to_latex(children[1]) if len(children) > 1 else ""
        if base.startswith("\\sum") or base.startswith("\\prod") or base.startswith("\\int"):
            return "%s_{%s}" % (base, under)
        return "\\underset{%s}{%s}" % (under, base)
    if tag == "munderover":
        base = mathml_to_latex(children[0]) if children else ""
        under = mathml_to_latex(children[1]) if len(children) > 1 else ""
        over = mathml_to_latex(children[2]) if len(children) > 2 else ""
        return "%s_{%s}^{%s}" % (base, under, over)
    if tag == "mfenced":
        op = node.get("open", "(")
        cl = node.get("close", ")")
        sep = node.get("separators", ",")
        inner = "".join(mathml_to_latex(c) for c in children)
        return "\\left%s %s \\right%s" % (op, inner, cl)
    if tag == "mtable":
        rows = []
        for c in children:
            if local(c.tag) == "mtr":
                cells = [mathml_to_latex(d) for d in _elems(c)]
                rows.append(" & ".join(cells))
        return "\\begin{matrix} %s \\end{matrix}" % " \\\\ ".join(rows)
    if tag in ("mstyle", "menclose", "semantics", "mpadded", "mphantom",
               "merror", "mrow", "mphantom"):
        return "".join(mathml_to_latex(c) for c in children)
    if tag in ("maligngroup", "malignmark", "none"):
        return ""
    # 未知元素：递归子节点
    return "".join(mathml_to_latex(c) for c in children)


# ---------------------------------------------------------------------------
# MathML → Python 可求值表达式
# ---------------------------------------------------------------------------

def _tokenize_children(node):
    """把 mrow 子节点转为 (kind, text) 列表，用于插入隐式乘法。"""
    tokens = []
    for c in _elems(node):
        t = local(c.tag)
        if t == "mo":
            op = _child_text(c).strip()
            if op in ("+", "-", "*", "/", "=", "\u2212", "\u00d7", "\u00f7"):
                tokens.append(("op", {"+": "+", "-": "-", "\u2212": "-",
                                     "*": "*", "\u00d7": "*", "/": "/",
                                     "\u00f7": "/", "=": "=="}.get(op, op)))
                continue
            # 其他运算符视为不可求值
            tokens.append(("op", None))
            continue
        py = mathml_to_python(c)
        if py is None:
            tokens.append(("val", None))
        else:
            tokens.append(("val", py))
    return tokens


def _join_tokens(tokens):
    """合并 token 序列，相邻 value 之间插入 *。返回 None 表示不可求值。"""
    out = []
    prev_val = False
    for kind, text in tokens:
        if text is None:
            return None
        if kind == "op":
            # 若操作符是 '==' 等，仍按表达式连接
            out.append(text)
            prev_val = False
        else:
            if prev_val:
                out.append("*")
            out.append(text)
            prev_val = True
    return "".join(out)


def mathml_to_python(node):
    """MathML 节点 → Python 表达式字符串；不可求值时返回 None。"""
    if node is None:
        return None
    tag = local(node.tag)
    children = _elems(node)

    if tag == "math":
        return _join_tokens(_tokenize_children(node)) if children else None
    if tag == "mrow":
        return _join_tokens(_tokenize_children(node))
    if tag == "mi":
        return symbol_to_ascii(_child_text(node).strip())
    if tag == "mn":
        try:
            float(_child_text(node).strip())
            return _child_text(node).strip()
        except ValueError:
            return None
    if tag == "mo":
        op = _child_text(node).strip()
        return {"+": "+", "-": "-", "\u2212": "-", "*": "*",
                "\u00d7": "*", "/": "/", "\u00f7": "/",
                "=": "=="}.get(op, None)
    if tag == "mfrac":
        num = mathml_to_python(children[0]) if len(children) > 0 else None
        den = mathml_to_python(children[1]) if len(children) > 1 else None
        if num is None or den is None:
            return None
        return "((%s)/(%s))" % (num, den)
    if tag == "msqrt":
        inner = mathml_to_python(children[0]) if children else None
        return ("sqrt(%s)" % inner) if inner is not None else None
    if tag == "mroot":
        base = mathml_to_python(children[0]) if children else None
        idx = mathml_to_python(children[1]) if len(children) > 1 else None
        if base is None or idx is None:
            return None
        return "((%s)**(1.0/(%s)))" % (base, idx)
    if tag == "msup":
        base = mathml_to_python(children[0]) if children else None
        exp = mathml_to_python(children[1]) if len(children) > 1 else None
        if base is None or exp is None:
            return None
        return "((%s)**(%s))" % (base, exp)
    if tag in ("msub", "msubsup", "munder", "mover", "munderover", "mtable"):
        # 下标/矩阵/累加等不作自动求值
        return None
    if tag == "mfenced":
        parts = [mathml_to_python(c) for c in children]
        if any(p is None for p in parts):
            return None
        return "(" + "*".join(parts) + ")"
    if tag in ("mtext", "mspace", "mstyle", "menclose", "semantics",
               "mpadded", "mphantom"):
        return mathml_to_python(children[0]) if children else None
    return None


# ---------------------------------------------------------------------------
# 变量（符号）提取
# ---------------------------------------------------------------------------

def extract_symbols(node, path=""):
    """递归提取公式中的符号（mi），返回变量记录列表。"""
    symbols = []
    stack = [(node, path)]

    def step(elem, p, role="var"):
        tag = local(elem.tag)
        kids = _elems(elem)
        if tag == "mi":
            txt = _child_text(elem).strip()
            if txt:
                symbols.append({
                    "symbol": txt,
                    "latex": mi_to_latex(txt),
                    "ascii": symbol_to_ascii(txt),
                    "role": role,
                    "locator": p,
                })
            return
        for i, c in enumerate(kids):
            ct = local(c.tag)
            if ct == "msub":
                # 第二个元素子节点是下标符号
                sub_kids = _elems(c)
                step(sub_kids[0], p + "/msub[1]", "base") if sub_kids else None
                if len(sub_kids) > 1:
                    step(sub_kids[1], p + "/msub[2]", "subscript")
            elif ct == "msup":
                sup_kids = _elems(c)
                step(sup_kids[0], p + "/msup[1]", "base") if sup_kids else None
                if len(sup_kids) > 1:
                    step(sup_kids[1], p + "/msup[2]", "superscript")
            elif ct == "msubsup":
                ss_kids = _elems(c)
                step(ss_kids[0], p + "/msubsup[1]", "base") if ss_kids else None
                if len(ss_kids) > 1:
                    step(ss_kids[1], p + "/msubsup[2]", "subscript")
                if len(ss_kids) > 2:
                    step(ss_kids[2], p + "/msubsup[3]", "superscript")
            else:
                step(c, p + "/" + ct, role)

    step(node, path)
    return symbols


# ---------------------------------------------------------------------------
# 公式目录与身份识别
# ---------------------------------------------------------------------------

def _identity(elem):
    """取元素可用的 id / 来源属性。"""
    for attr in ("id", "source", "source-id", "source_id", "refid",
                 "formula-id", "equation-id", "{http://www.w3.org/XML/1998/namespace}id"):
        v = elem.get(attr)
        if v:
            return v
    return None


def _context_text(parent, maxlen=240):
    """取父元素文本上下文，用于变量定义定位。"""
    if parent is None:
        return ""
    text = " ".join("".join(parent.itertext()).split())
    return text[:maxlen]


def parse_formula_xml(xml_text, filename):
    """解析含 MathML 的 XML，返回公式记录列表。"""
    formulas = []
    try:
        root = ET.fromstring(xml_text)
    except ET.ParseError:
        return formulas, ["XML parse error: %s" % filename]

    # 建立 parent map，便于向上回溯 id
    parent_map = {}
    for p in root.iter():
        for c in list(p):
            parent_map[c] = p

    for idx, node in enumerate(root.iter()):
        if local(node.tag) != "math":
            continue
        ident = _identity(node)
        if not ident:
            p = parent_map.get(node)
            while p is not None:
                ident = _identity(p)
                if ident:
                    break
                p = parent_map.get(p)
        latex = mathml_to_latex(node)
        py_expr = mathml_to_python(node)
        symbols = extract_symbols(node, "%s::math[%d]" % (filename, idx + 1))
        formulas.append({
            "formula_id": ident or "math[%d]" % (idx + 1),
            "source_file": filename,
            "locator": "%s::math[%d]" % (filename, idx + 1),
            "quote": ET.tostring(node, encoding="unicode"),
            "latex": latex,
            "python_expr": py_expr,
            "evaluable": py_expr is not None,
            "symbols": symbols,
        })
    return formulas, []


def build_publisher_index(xml_text, filename):
    """解析出版商 XML，建立 id → 公式节点及上下文索引。"""
    index = {}
    try:
        root = ET.fromstring(xml_text)
    except ET.ParseError:
        return index, ["XML parse error: %s" % filename]

    parent_map = {}
    for p in root.iter():
        for c in list(p):
            parent_map[c] = p

    for node in root.iter():
        tag = local(node.tag)
        if tag == "math":
            ident = _identity(node)
            parent = parent_map.get(node)
            if not ident and parent is not None:
                ident = _identity(parent)
            if ident:
                index[ident] = {
                    "locator": "%s::math[%s]" % (filename, ident),
                    "quote": ET.tostring(node, encoding="unicode"),
                    "latex": mathml_to_latex(node),
                    "context": _context_text(parent),
                }
    return index, []


def xml_to_plain_text(xml_text):
    """把 XML 转成去标签纯文本（保留实体解码），供符号定义溯源使用。

    返回的 offset 为纯文本中的字符偏移；该纯文本同时由 main.py 落盘为
    full_text.txt，便于人工核验 locator。
    """
    t = re.sub(r"<\?.*?\?>", " ", xml_text, flags=re.S)
    t = re.sub(r"<!--.*?-->", " ", t, flags=re.S)
    t = re.sub(r"<!\[CDATA\[(.*?)\]\]>", r"\1", t, flags=re.S)
    t = re.sub(r"<[^>]+>", " ", t)
    t = html.unescape(t)
    return re.sub(r"\s+", " ", t).strip()


def locate_symbol_in_text(symbol, text, filename):
    """在原文文本中定位符号，返回候选语境列表（供变量定义溯源）。"""
    if not symbol or symbol.strip() == "":
        return []
    candidates = []
    pos = 0
    limit = 8
    while True:
        i = text.find(symbol, pos)
        if i < 0 or len(candidates) >= limit:
            break
        start = max(0, i - 120)
        end = min(len(text), i + 160)
        snippet = text[start:end].strip()
        candidates.append({
            "symbol": symbol,
            "locator": "%s::text[%d]" % (filename, i),
            "quote": snippet,
            "char_offset": i,
        })
        pos = i + 1
    return candidates


# ---------------------------------------------------------------------------
# 安全数值求值
# ---------------------------------------------------------------------------

class _MathEvalError(Exception):
    pass


def _eval_node(node, bindings):
    import math as _m
    if isinstance(node, ast.Expression):
        return _eval_node(node.body, bindings)
    if isinstance(node, ast.Constant):
        if isinstance(node.value, (int, float)):
            return node.value
        raise _MathEvalError("unsupported constant")
    if isinstance(node, ast.Name):
        if node.id in bindings:
            return bindings[node.id]
        raise _MathEvalError("undefined variable: %s" % node.id)
    if isinstance(node, ast.BinOp):
        left = _eval_node(node.left, bindings)
        right = _eval_node(node.right, bindings)
        op = type(node.op)
        if op is ast.Add:
            return left + right
        if op is ast.Sub:
            return left - right
        if op is ast.Mult:
            return left * right
        if op is ast.Div:
            if right == 0:
                raise _MathEvalError("division by zero")
            return left / right
        if op is ast.Pow:
            return left ** right
        raise _MathEvalError("unsupported binop")
    if isinstance(node, ast.UnaryOp):
        operand = _eval_node(node.operand, bindings)
        if isinstance(node.op, ast.UAdd):
            return operand
        if isinstance(node.op, ast.USub):
            return -operand
        raise _MathEvalError("unsupported unaryop")
    if isinstance(node, ast.Call):
        fname = getattr(node.func, "id", None)
        if fname not in _ALLOWED_CALLS:
            raise _MathEvalError("disallowed call: %s" % fname)
        args = [_eval_node(a, bindings) for a in node.args]
        return getattr(_m, fname)(*args)
    raise _MathEvalError("unsupported node: %s" % type(node).__name__)


def evaluate(expr, bindings):
    """安全求值 Python 表达式，返回数值；失败抛 _MathEvalError。"""
    tree = ast.parse(expr, mode="eval")
    return _eval_node(tree, bindings)


def verify(formula, bindings, expected=None, tolerance=1e-6):
    """对一条公式做数值代入核验（"算得回"）。

    支持两种形式：
    - 表达式：直接求值，与 expected 比较；
    - 等式（含 ==）：拆分左/右两侧，求值右侧，与 expected 或左侧变量绑定值比较。

    返回字典：{status, computed, expected, abs_error, rel_error,
    within_tolerance, lhs, rhs, error, reason}
    """
    result = {
        "formula_id": formula.get("formula_id"),
        "latex": formula.get("latex"),
        "evaluable": formula.get("evaluable"),
        "bindings": dict(bindings),
    }
    expr = formula.get("python_expr")
    if not formula.get("evaluable") or not expr:
        result["status"] = "not_evaluable"
        result["reason"] = ("formula contains subscripts/limits/matrices "
                            "or unparsable structure")
        return result

    lhs = None
    rhs = None
    if "==" in expr:
        lhs, rhs = expr.split("==", 1)
        lhs = lhs.strip()
        rhs = rhs.strip()
        result["lhs"] = lhs
        result["rhs"] = rhs
        eval_expr = rhs
        # 左侧若是绑定中的变量，其值即期望值
        if expected is None and lhs.isidentifier() and lhs in bindings:
            expected = bindings[lhs]
    else:
        eval_expr = expr

    try:
        computed = evaluate(eval_expr, bindings)
    except _MathEvalError as e:
        result["status"] = "evaluation_failed"
        result["error"] = str(e)
        return result

    result["computed"] = computed
    result["status"] = "ok"
    if expected is not None:
        result["expected"] = expected
        try:
            abs_err = abs(computed - expected)
            rel_err = abs_err / abs(expected) if expected != 0 else abs_err
            result["abs_error"] = abs_err
            result["rel_error"] = rel_err
            result["within_tolerance"] = (abs_err <= tolerance or
                                          rel_err <= tolerance)
            result["status"] = "matched" if result["within_tolerance"] else "mismatch"
        except (TypeError, ZeroDivisionError):
            result["status"] = "comparison_failed"
    return result
