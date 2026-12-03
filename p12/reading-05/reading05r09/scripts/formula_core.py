#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""formula_core: 科研公式解析与数学推理的确定性核心（仅标准库）。

提供四类能力，全部无随机、可重复运行：
1. MathML -> LaTeX：保留分式、上下标、根式、希腊字母、括号层级与矩阵。
2. 公式目录抽取：从 publisher-source.xml（JATS）与 source-formulas.xml 提取公式节点，
   优先 tex-math，回退 MathML，记录 source-id / label / 来源文件。
3. 安全数值求值：递归下降解析器，白名单函数，用于"算得回"的代入核验。
4. 符号清点与一致性检查：从 LaTeX 提取符号清单，与变量表交叉核对。

仅依赖 xml.etree.ElementTree / re / math。
"""

import math
import re
import xml.etree.ElementTree as ET

__all__ = [
    "local", "mathml_to_latex", "extract_formulas",
    "safe_eval", "inventory_from_latex", "crosscheck",
    "run_checks", "extract_definitions", "selftest_core",
]

# ---------------------------------------------------------------------------
# 符号表
# ---------------------------------------------------------------------------
GREEK = {
    # 小写
    "α": r"\alpha", "β": r"\beta", "γ": r"\gamma", "δ": r"\delta",
    "ε": r"\varepsilon", "ϵ": r"\epsilon", "ζ": r"\zeta", "η": r"\eta",
    "θ": r"\theta", "ϑ": r"\vartheta", "ι": r"\iota", "κ": r"\kappa",
    "λ": r"\lambda", "μ": r"\mu", "ν": r"\nu", "ξ": r"\xi", "ο": "o",
    "π": r"\pi", "ϖ": r"\varpi", "ρ": r"\rho", "ϱ": r"\varrho",
    "σ": r"\sigma", "ς": r"\varsigma", "τ": r"\tau", "υ": r"\upsilon",
    "φ": r"\varphi", "ϕ": r"\phi", "χ": r"\chi", "ψ": r"\psi", "ω": r"\omega",
    # 大写
    "Γ": r"\Gamma", "Δ": r"\Delta", "Θ": r"\Theta", "Λ": r"\Lambda",
    "Ξ": r"\Xi", "Π": r"\Pi", "Σ": r"\Sigma", "Υ": r"\Upsilon",
    "Φ": r"\Phi", "Ψ": r"\Psi", "Ω": r"\Omega",
}

SUB_MAP = {
    "₀": "0", "₁": "1", "₂": "2", "₃": "3", "₄": "4",
    "₅": "5", "₆": "6", "₇": "7", "₈": "8", "₉": "9",
    "ᵢ": "i", "ⱼ": "j", "ₖ": "k", "ₙ": "n", "ₘ": "m",
}
SUP_MAP = {
    "⁰": "0", "¹": "1", "²": "2", "³": "3", "⁴": "4",
    "⁵": "5", "⁶": "6", "⁷": "7", "⁸": "8", "⁹": "9",
    "⁺": "+", "⁻": "-", "ⁿ": "n",
}

OPERATOR = {
    "(": "(", ")": ")", "[": "[", "]": "]", "{": r"\{", "}": r"\}",
    "⟨": r"\langle", "⟩": r"\rangle",
    "+": "+", "-": "-", "−": "-", "=": "=", "<": "<", ">": ">",
    "≤": r"\leq", "⩽": r"\leq", "≥": r"\geq", "⩾": r"\geq",
    "≠": r"\neq", "≈": r"\approx", "≡": r"\equiv", "∼": r"\sim",
    "∝": r"\propto", "∞": r"\infty",
    "×": r"\times", "·": r"\cdot", "⋅": r"\cdot", "÷": r"\div", "/": "/",
    "±": r"\pm", "∓": r"\mp",
    "∂": r"\partial", "∇": r"\nabla", "Δ": r"\Delta",
    "∑": r"\sum", "∏": r"\prod", "∫": r"\int", "∬": r"\iint", "∮": r"\oint",
    "→": r"\rightarrow", "←": r"\leftarrow", "↔": r"\leftrightarrow",
    "⇒": r"\Rightarrow", "⇐": r"\Leftarrow", "⇔": r"\Leftrightarrow",
    "∈": r"\in", "∉": r"\notin", "⊂": r"\subset", "⊆": r"\subseteq",
    "∪": r"\cup", "∩": r"\cap", "∧": r"\land", "∨": r"\lor", "¬": r"\neg",
    "∀": r"\forall", "∃": r"\exists", "∥": r"\parallel", "⊥": r"\perp",
    "∣": "|", "|": r"\mid",
    "°": r"^\circ", "′": "'", "″": "''",
    "…": r"\ldots", "⋯": r"\cdots",
    "⊕": r"\oplus", "⊗": r"\otimes",
    "‰": r"\permil", "·": r"\cdot",
    # 隐形算子与不可见字符：去掉，不产生歧义符号
    "\u2061": "", "\u2062": "", "\u2009": " ", "\u200b": "", "\u00a0": " ",
}

FUNCS = {
    "sin", "cos", "tan", "cot", "sec", "csc",
    "arcsin", "arccos", "arctan", "sinh", "cosh", "tanh", "coth",
    "exp", "ln", "log", "lg", "lim", "max", "min", "sup", "inf",
    "det", "gcd", "arg", "deg", "Re", "Im",
}

ACCENTS = {
    "\u00af": r"\bar", "\u0305": r"\bar", "\u0304": r"\bar",
    "^": r"\hat", "\u005e": r"\hat", "\u0302": r"\hat",
    "~": r"\tilde", "\u0303": r"\tilde",
    "\u2192": r"\overrightarrow", "\u20d7": r"\vec",
    "\u0307": r"\dot", "\u00a8": r"\ddot", "\u0308": r"\ddot",
}

_GREEK_REV = {v: k for k, v in GREEK.items()}


# ---------------------------------------------------------------------------
# 基础工具
# ---------------------------------------------------------------------------
def local(tag):
    """去掉 XML 命名空间前缀。"""
    return (tag or "").split("}")[-1]


def _txt(elem):
    return "".join(elem.itertext())


def _esc_text(s):
    return s.replace("\\", r"\textbackslash{}").replace("{", r"\{").replace(
        "}", r"\}").replace("_", r"\_").replace("%", r"\%").replace(
        "$", r"\$").replace("&", r"\&").replace("#", r"\#")


def _children(elem):
    return [c for c in elem]


# ---------------------------------------------------------------------------
# MathML -> LaTeX
# ---------------------------------------------------------------------------
def _is_atom(elem):
    return local(elem.tag) in {
        "mi", "mn", "mo", "mtext", "msup", "msub", "msubsup",
        "mover", "munder", "munderover", "mfenced", "msqrt", "mroot",
    }


def _wrap_base(elem, s):
    if _is_atom(elem):
        return s
    return "{%s}" % s


def render_mi(t):
    t = (t or "").strip()
    if not t:
        return ""
    if len(t) == 1:
        if t in GREEK:
            return GREEK[t]
        if t in SUB_MAP:
            return "_{%s}" % SUB_MAP[t]
        if t in SUP_MAP:
            return "^{%s}" % SUP_MAP[t]
        return t
    if t in FUNCS:
        return r"\operatorname{%s}" % t
    return r"\mathrm{%s}" % t


def render_mo(t):
    t = (t or "").strip()
    if t in OPERATOR:
        return OPERATOR[t]
    if t in ACCENTS:
        return ACCENTS[t]
    return t


def render_fenced(elem):
    op = elem.get("open", "(")
    cl = elem.get("close", ")")
    sep = elem.get("separators", ",")
    sep = sep[0] if sep else ","
    inner = sep.join(render(c) for c in _children(elem))
    return "%s%s%s" % (OPERATOR.get(op, op), inner, OPERATOR.get(cl, cl))


def render_table(elem):
    rows = []
    ncols = 0
    for tr in _children(elem):
        if local(tr.tag) in ("mtr", "mlabeledtr"):
            cells = [render(c) for c in _children(tr) if local(c.tag) == "mtd"]
            ncols = max(ncols, len(cells))
            rows.append(cells)
    if not rows:
        return ""
    colspec = "c" * max(1, ncols)
    lines = []
    for cells in rows:
        cells = cells + [""] * (ncols - len(cells))
        lines.append(" & ".join(cells))
    return r"\begin{array}{%s} %s \end{array}" % (colspec, r" \\ ".join(lines))


def render(elem):
    """递归渲染 MathML 节点为 LaTeX。异常时不抛，退回原文文本。"""
    try:
        return _render(elem)
    except Exception:
        return r"\text{<%s>}" % local(elem.tag)


def _render(elem):
    tag = local(elem.tag)
    if tag == "mrow":
        return "".join(render(c) for c in _children(elem))
    if tag == "mi":
        return render_mi(_txt(elem))
    if tag == "mn":
        return _txt(elem).strip()
    if tag == "mo":
        return render_mo(_txt(elem))
    if tag == "mtext":
        return r"\text{%s}" % _esc_text(_txt(elem))
    if tag == "mfrac":
        kids = _children(elem)
        num = render(kids[0]) if len(kids) > 0 else ""
        den = render(kids[1]) if len(kids) > 1 else ""
        return r"\frac{%s}{%s}" % (num, den)
    if tag == "msup":
        return _script(elem, "sup")
    if tag == "msub":
        return _script(elem, "sub")
    if tag == "msubsup":
        return _script(elem, "subsup")
    if tag == "msqrt":
        return r"\sqrt{%s}" % "".join(render(c) for c in _children(elem))
    if tag == "mroot":
        kids = _children(elem)
        if len(kids) >= 2:
            # MathML mroot 内容模型为 (base, index)
            return r"\sqrt[%s]{%s}" % (render(kids[1]), render(kids[0]))
        return r"\sqrt{%s}" % "".join(render(c) for c in _children(elem))
    if tag == "munder":
        return _script(elem, "under")
    if tag == "mover":
        return _script(elem, "over")
    if tag == "munderover":
        return _script(elem, "underover")
    if tag == "mfenced":
        return render_fenced(elem)
    if tag == "mtable":
        return render_table(elem)
    if tag == "mspace":
        return r"\;"
    if tag in ("mstyle", "mpadded", "mphantom", "menclose", "semantics",
               "mtr", "mtd", "mlabeledtr"):
        kids = _children(elem)
        if tag == "semantics":
            kids = [c for c in kids if local(c.tag) not in ("annotation", "annotation-xml")]
        return "".join(render(c) for c in kids)
    if tag in ("annotation", "annotation-xml", "maligngroup", "malignmark"):
        return ""
    # 未知标签：尽力渲染子节点
    return "".join(render(c) for c in _children(elem))


def _script(elem, kind):
    kids = _children(elem)
    if kind == "sup" and len(kids) >= 2:
        base = render(kids[0])
        return _wrap_base(kids[0], base) + "^{%s}" % render(kids[1])
    if kind == "sub" and len(kids) >= 2:
        base = render(kids[0])
        return _wrap_base(kids[0], base) + "_{%s}" % render(kids[1])
    if kind == "subsup" and len(kids) >= 3:
        base = render(kids[0])
        return (_wrap_base(kids[0], base) + "_{%s}^{%s}"
                % (render(kids[1]), render(kids[2])))
    if kind == "under" and len(kids) >= 2:
        return r"\underset{%s}{%s}" % (render(kids[1]), render(kids[0]))
    if kind == "over" and len(kids) >= 2:
        accent = _txt(kids[1]).strip()
        if accent in ACCENTS:
            return r"%s{%s}" % (ACCENTS[accent], render(kids[0]))
        return r"\overset{%s}{%s}" % (render(kids[1]), render(kids[0]))
    if kind == "underover" and len(kids) >= 3:
        return r"\overset{%s}{\underset{%s}{%s}}" % (
            render(kids[2]), render(kids[1]), render(kids[0]))
    # 结构不完整：尽力渲染
    return "".join(render(c) for c in kids)


def mathml_to_latex(xml_text):
    """把一段 MathML（字符串）转成 LaTeX。"""
    root = ET.fromstring(xml_text)
    if local(root.tag) == "math":
        return render(root).strip()
    # 根不是 math：找第一个 math 后代
    for m in root.iter():
        if local(m.tag) == "math":
            return render(m).strip()
    return render(root).strip()


# ---------------------------------------------------------------------------
# 公式目录抽取（JATS / source-formulas）
# ---------------------------------------------------------------------------
def _build_parent_map(root):
    parent = {}
    for p in root.iter():
        for c in p:
            parent[c] = p
    return parent


def _find_id(el, parent):
    ID_KEYS = {"id", "source-id", "source_id", "formula-id", "formulaid",
               "srcid", "xml:id", "xlink:href"}
    node = el
    while node is not None:
        for k, v in node.attrib.items():
            if local(k).lower() in ID_KEYS:
                return v
        node = parent.get(node)
    return None


def _find_label(el):
    for k, v in el.attrib.items():
        if local(k).lower() in ("label", "xlink:label"):
            return v
    for child in el:
        if local(child.tag) == "label":
            return _txt(child).strip()
    return None


def _make_item(el, latex, kind, idx, parent, origin, path):
    pid = _find_id(el, parent)
    label = _find_label(el)
    loc = label or pid or ("idx:%d" % idx)
    return {
        "id": pid,
        "source_id": pid,
        "kind": kind,
        "locator": loc,
        "label": label,
        "latex": latex,
        "page": None,
        "source_file": path,
        "origin": origin,
    }


def extract_formulas(xml_text, origin="xml", path=None):
    """抽取公式节点，返回 (items, errors)。

    优先 tex-math（JATS 原始 LaTeX），回退 mml:math 转换；再补足孤立 math 节点。
    """
    items, errors = [], []
    try:
        root = ET.fromstring(xml_text)
    except ET.ParseError as exc:
        return [], ["XML parse error: %s" % exc]
    parent = _build_parent_map(root)
    processed = set()
    # 第一遍：disp-formula / inline-formula 为一个公式单元
    for idx, el in enumerate(list(root.iter())):
        t = local(el.tag)
        if t not in ("disp-formula", "inline-formula"):
            continue
        latex, kind = None, None
        for tm in el.iter():
            if local(tm.tag) == "tex-math":
                candidate = (tm.text or "").strip()
                if candidate:
                    latex, kind = candidate, "tex-math"
                    break
        if latex is None:
            for m in el.iter():
                if local(m.tag) == "math":
                    processed.add(id(m))
                    candidate = render(m).strip()
                    if candidate:
                        latex, kind = candidate, "mathml"
                        break
        if latex:
            items.append(_make_item(el, latex, kind, idx, parent, origin, path))
    # 第二遍：孤立 math（不在 disp/inline-formula 内）
    for idx, m in enumerate(root.iter()):
        if local(m.tag) == "math" and id(m) not in processed:
            latex = render(m).strip()
            if latex:
                items.append(_make_item(m, latex, "mathml", idx, parent, origin, path))
    # 第三遍：孤立 tex-math
    for idx, tm in enumerate(root.iter()):
        if local(tm.tag) == "tex-math":
            latex = (tm.text or "").strip()
            if latex and not any(it["latex"] == latex for it in items):
                items.append(_make_item(tm, latex, "tex-math", idx, parent, origin, path))
    return items, errors


def extract_paragraphs(xml_text):
    """抽取 JATS 正文段落/标题，带 locator，供变量定义溯源。返回 (items, errors)。"""
    items, errors = [], []
    try:
        root = ET.fromstring(xml_text)
    except ET.ParseError as exc:
        return [], ["XML parse error (paragraphs): %s" % exc]
    parent = _build_parent_map(root)
    seen = set()
    for el in root.iter():
        t = local(el.tag)
        if t not in ("p", "title", "sec-title", "caption", "abstract", "label"):
            continue
        text = " ".join(_txt(el).split())
        if not text or text in seen:
            continue
        seen.add(text)
        loc = _find_id(el, parent) or _find_label(el) or ("idx:%d" % len(items))
        items.append({"text": text, "locator": loc, "kind": t})
    return items, errors


# ---------------------------------------------------------------------------
# 安全数值求值（递归下降，白名单函数）
# ---------------------------------------------------------------------------
_NUM_RE = re.compile(r"(?:\d+\.\d*|\.\d+|\d+)(?:[eE][+-]?\d+)?")
_ID_RE = re.compile(r"[A-Za-z_][A-Za-z0-9_]*")

_FUNC_MAP = {
    "sin": math.sin, "cos": math.cos, "tan": math.tan,
    "asin": math.asin, "acos": math.acos, "atan": math.atan,
    "sinh": math.sinh, "cosh": math.cosh, "tanh": math.tanh,
    "exp": math.exp, "ln": math.log, "log": math.log,
    "log10": math.log10, "log2": math.log2,
    "sqrt": math.sqrt, "abs": abs, "fabs": math.fabs,
    "floor": math.floor, "ceil": math.ceil,
    "min": min, "max": max, "pow": pow,
}

_CONSTANTS = {"pi": math.pi, "Pi": math.pi, "e": math.e, "E": math.e}


def _tokenize(expr):
    tokens = []
    i, n = 0, len(expr)
    while i < n:
        c = expr[i]
        if c.isspace():
            i += 1
            continue
        m = _NUM_RE.match(expr, i)
        if m:
            tokens.append(("num", float(m.group(0))))
            i = m.end()
            continue
        m = _ID_RE.match(expr, i)
        if m:
            tokens.append(("id", m.group(0)))
            i = m.end()
            continue
        if c in "+-*/^(),=":
            tokens.append((c, c))
            i += 1
            continue
        raise ValueError("无法识别的字符 %r (位置 %d)" % (c, i))
    tokens.append((None, None))
    return tokens


def safe_eval(expr, env=None):
    """安全求值算术/初等函数表达式；变量由 env 提供。"""
    env = dict(env or {})
    tokens = _tokenize(expr.replace("**", "^"))
    pos = [0]

    def peek():
        return tokens[pos[0]]

    def take():
        tok = tokens[pos[0]]
        pos[0] += 1
        return tok

    def parse_expr():
        v = parse_term()
        while peek()[0] in ("+", "-"):
            op = take()[0]
            r = parse_term()
            v = v + r if op == "+" else v - r
        return v

    def parse_term():
        v = parse_power()
        while peek()[0] in ("*", "/"):
            op = take()[0]
            r = parse_power()
            v = v * r if op == "*" else v / r
        return v

    def parse_power():
        v = parse_unary()
        if peek()[0] == "^":
            take()
            r = parse_power()  # 右结合
            v = v ** r
        return v

    def parse_unary():
        if peek()[0] in ("+", "-"):
            op = take()[0]
            v = parse_unary()
            return v if op == "+" else -v
        return parse_atom()

    def parse_atom():
        kind, val = peek()
        if kind == "(":
            take()
            v = parse_expr()
            if peek()[0] != ")":
                raise ValueError("缺少右括号")
            take()
            return v
        if kind == "id":
            take()
            if peek()[0] == "(":
                take()
                args = []
                if peek()[0] != ")":
                    args.append(parse_expr())
                    while peek()[0] == ",":
                        take()
                        args.append(parse_expr())
                if peek()[0] != ")":
                    raise ValueError("函数 %s 缺少右括号" % val)
                take()
                fn = _FUNC_MAP.get(val)
                if fn is None:
                    raise ValueError("未知函数 %s" % val)
                return fn(*args)
            if val in env:
                return env[val]
            if val in _CONSTANTS:
                return _CONSTANTS[val]
            raise ValueError("未定义变量 %s" % val)
        if kind == "num":
            take()
            return val
        raise ValueError("意外 token %r" % (val,))

    result = parse_expr()
    if pos[0] < len(tokens) - 1:
        raise ValueError("表达式末尾存在未解析内容")
    return result


# ---------------------------------------------------------------------------
# 符号清点与一致性检查
# ---------------------------------------------------------------------------
_GREEK_CMDS = set(GREEK.values())


def inventory_from_latex(latexes):
    """从 LaTeX 列表提取符号清单（启发式，供 Agent 覆盖/补全）。"""
    counts = {}
    for s in latexes:
        for m in re.finditer(r"\\[A-Za-z]+", s):
            cmd = m.group(0)
            if cmd in _GREEK_CMDS:
                sym = _GREEK_REV[cmd]
                counts[sym] = counts.get(sym, 0) + 1
        for m in re.finditer(r"(?<![\\A-Za-z0-9])([A-Za-z])(?![A-Za-z])", s):
            sym = m.group(1)
            counts[sym] = counts.get(sym, 0) + 1
    out = []
    for sym in sorted(counts, key=lambda k: (-counts[k], k)):
        out.append({
            "symbol": sym,
            "latex": GREEK.get(sym, sym),
            "occurrences": counts[sym],
            "definition": None,
            "kind": "auto",
        })
    return out


def _sym_in_latex(sym, latex):
    if sym in GREEK:
        return GREEK[sym] in latex
    return sym in latex


def crosscheck(variables, inventory, formula_latexes):
    """变量表 vs 公式符号清单：给出未定义、未使用、重复三种问题。"""
    report = {"undefined_symbols": [], "unused_variables": [], "duplicate_symbols": []}
    defined = {}
    for v in variables or []:
        sym = (v.get("symbol") or "").strip()
        if not sym:
            continue
        if sym in defined:
            report["duplicate_symbols"].append(
                {"symbol": sym, "first": defined[sym], "second": v})
        else:
            defined[sym] = v
    combined = " ".join(formula_latexes or [])
    for item in inventory or []:
        if item["symbol"] not in defined:
            report["undefined_symbols"].append(
                {"symbol": item["symbol"], "occurrences": item.get("occurrences")})
    for sym, v in defined.items():
        if not _sym_in_latex(sym, combined):
            report["unused_variables"].append({"symbol": sym, "variable": v})
    return report


# ---------------------------------------------------------------------------
# 数值核验
# ---------------------------------------------------------------------------
def run_checks(checks):
    """对可计算公式做代入复算，返回结果列表。"""
    results = []
    for c in checks or []:
        expr = c.get("expression")
        values = c.get("values") or {}
        expected = c.get("expected")
        tol = c.get("tolerance", 1e-9)
        item = {
            "formula_id": c.get("formula_id"),
            "expression": expr,
            "status": "error",
        }
        if not expr:
            item["error"] = "缺少 expression"
            results.append(item)
            continue
        try:
            lhs = rhs = expr
            if "=" in expr:
                lhs, rhs = expr.split("=", 1)
            computed = safe_eval(rhs, values)
            item["lhs"] = lhs.strip()
            item["computed"] = computed
            if expected is not None:
                exp_val = float(expected)
                denom = abs(exp_val) if exp_val else 1.0
                rel = abs(computed - exp_val) / denom
                item["expected"] = exp_val
                item["relative_error"] = rel
                item["status"] = "ok" if rel <= tol else "mismatch"
                if item["status"] == "mismatch":
                    lo = math.log10(abs(computed) + 1e-300)
                    hi = math.log10(abs(exp_val) + 1e-300)
                    item["order_of_magnitude_diff"] = round(abs(lo - hi), 2)
                    if abs(lo - hi) >= 1.0:
                        item["note"] = "疑似单位或数量级错误（相差约 %s 个数量级）" % round(abs(lo - hi), 1)
            else:
                item["status"] = "computed_only"
        except Exception as exc:
            item["error"] = str(exc)
        results.append(item)
    return results


# ---------------------------------------------------------------------------
# 文本中的变量定义启发式（供 Agent 覆盖）
# ---------------------------------------------------------------------------
_DEF_PATTERNS = [
    (re.compile(r"(?:where|with)\s+([A-Za-z])\s+(?:is|denotes|represents|stands for)\s+(.{3,120})"), "definition"),
    (re.compile(r"\b([A-Za-z])\s+(?:is|denotes|represents)\s+(?:the\s+)?(.{3,120})"), "contextual"),
    (re.compile(r"其中[，,]?\s*([A-Za-z])\s*(?:为|是|表示|代表)\s*(.{2,120})"), "definition"),
]


def extract_definitions(text):
    """从正文片段中启发式抽取"符号=含义"，标注为低置信，供人工核验。"""
    out = []
    seen = set()
    for line in (text or "").splitlines():
        for pat, kind in _DEF_PATTERNS:
            for m in pat.finditer(line):
                sym, desc = m.group(1), m.group(2).strip(" ,.;，。；")
                key = (sym, desc[:40])
                if key in seen:
                    continue
                seen.add(key)
                out.append({
                    "symbol": sym,
                    "definition": desc,
                    "kind": kind,
                    "evidence_quote": line.strip()[:300],
                    "confidence": "low",
                })
    return out


# ---------------------------------------------------------------------------
# 自检（供 selftest.py 调用）
# ---------------------------------------------------------------------------
def selftest_core():
    failures = []
    # 1) MathML 转换
    mml = ('<math xmlns="http://www.w3.org/1998/Math/MathML">'
           '<mi>E</mi><mo>=</mo><mfrac><mn>1</mn><mn>2</mn></mfrac>'
           '<mi>m</mi><msup><mi>v</mi><mn>2</mn></msup></math>')
    got = mathml_to_latex(mml)
    if r"\frac{1}{2}" not in got or "v^{2}" not in got:
        failures.append("mfrac/msup 转换: %s" % got)
    # 2) 希腊字母与上下标
    mml2 = ('<math><msub><mi>x</mi><mi>i</mi></msub>'
            '<mo>+</mo><msup><mi>y</mi><mi>α</mi></msup></math>')
    got2 = mathml_to_latex(mml2)
    if "x_{i}" not in got2 or r"\alpha" not in got2:
        failures.append("希腊/下标转换: %s" % got2)
    # 1b) mroot：内容模型为 (base, index)
    mml3 = ('<math><mroot><mrow><mn>1</mn><mo>+</mo><mi>x</mi></mrow>'
            '<mn>3</mn></mroot></math>')
    got3 = mathml_to_latex(mml3)
    if r"\sqrt[3]{1+x}" not in got3:
        failures.append("mroot 转换: %s" % got3)
    # 3) 数值求值
    if abs(safe_eval("0.5*m*v^2", {"m": 2.0, "v": 3.0}) - 9.0) > 1e-12:
        failures.append("safe_eval 幂/乘")
    if abs(safe_eval("sqrt(3^2+4^2)") - 5.0) > 1e-12:
        failures.append("safe_eval sqrt")
    try:
        safe_eval("os.system('x')")
        failures.append("safe_eval 未拒绝非法函数")
    except ValueError:
        pass
    # 4) 公式目录抽取
    jats = ('<article><disp-formula id="eq1"><label>(1)</label>'
            '<tex-math>E = mc^2</tex-math>'
            '<mml:math xmlns:mml="http://www.w3.org/1998/Math/MathML">'
            '<mml:mi>E</mml:mi><mml:mo>=</mml:mo><mml:mi>m</mml:mi>'
            '<mml:msup><mml:mi>c</mml:mi><mml:mn>2</mml:mn></mml:msup>'
            '</mml:math></disp-formula></article>')
    items, errs = extract_formulas(jats, origin="test", path="t.xml")
    if errs or not items:
        failures.append("extract_formulas 空: %s" % errs)
    elif items[0]["latex"] != "E = mc^2" or items[0]["source_id"] != "eq1":
        failures.append("extract_formulas 内容: %s" % items[0])
    # 5) 坏 XML 降级
    items_bad, errs_bad = extract_formulas("<math><mi>x</math>", origin="test")
    if not errs_bad or items_bad:
        failures.append("坏 XML 未降级")
    return failures
