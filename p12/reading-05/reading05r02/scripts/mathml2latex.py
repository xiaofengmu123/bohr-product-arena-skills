#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""mathml2latex.py -- deterministic MathML -> LaTeX conversion + formula inventory.

Scope: the "认得准" (recognise exactly) layer of a formula-reading Skill.
It turns publisher XML / MathML into structured, verifiable LaTeX without
losing fractions, sub/superscripts, roots, matrices, fences, large-operator
limits, accents, Greek letters, or units, and extracts the identifier/number
token stream that a variable table needs.

Design constraints:
  * standard library only (xml.etree.ElementTree, re, json, unicodedata, ast);
  * namespace-agnostic: matches elements by local name, so it accepts JATS/PMC
    ``<mml:math>``, ``<m:math>``, plain ``<math>`` and arbitrary prefixes;
  * deterministic: same input -> same output, no randomness, no network;
  * honest: unsupported notations are returned as-is with a note, never guessed.
"""

from __future__ import annotations

import argparse
import ast
import json
import os
import re
import sys
import unicodedata
from xml.etree import ElementTree as ET

MATHML_NS = "http://www.w3.org/1998/Math/MathML"

# --------------------------------------------------------------------------
# Symbol tables (Unicode codepoint -> LaTeX).  Keys are the exact codepoints
# found in publisher MathML so a Greek epsilon (U+03B5) maps to \\varepsilon
# while the lunate form (U+03F5) maps to \\epsilon -- never conflated.
# --------------------------------------------------------------------------

GREEK_LOWER = {
    "\u03b1": r"\alpha", "\u03b2": r"\beta", "\u03b3": r"\gamma",
    "\u03b4": r"\delta", "\u03b5": r"\varepsilon", "\u03f5": r"\epsilon",
    "\u03b6": r"\zeta", "\u03b7": r"\eta", "\u03b8": r"\theta",
    "\u03b9": r"\iota", "\u03ba": r"\kappa", "\u03bb": r"\lambda",
    "\u03bc": r"\mu", "\u03bd": r"\nu", "\u03be": r"\xi", "\u03bf": "o",
    "\u03c0": r"\pi", "\u03c1": r"\rho", "\u03c3": r"\sigma",
    "\u03c2": r"\varsigma", "\u03c4": r"\tau", "\u03c5": r"\upsilon",
    "\u03c6": r"\varphi", "\u03d5": r"\phi", "\u03c7": r"\chi",
    "\u03c8": r"\psi", "\u03c9": r"\omega",
}

GREEK_UPPER = {
    "\u0393": r"\Gamma", "\u0394": r"\Delta", "\u0398": r"\Theta",
    "\u039b": r"\Lambda", "\u039e": r"\Xi", "\u03a0": r"\Pi",
    "\u03a3": r"\Sigma", "\u03a5": r"\Upsilon", "\u03a6": r"\Phi",
    "\u03a8": r"\Psi", "\u03a9": r"\Omega",
}

OPERATOR_MAP = {
    # arithmetic / relations
    "\u2212": "-", "\u00d7": r"\times", "\u00b7": r"\cdot", "\u00f7": r"\div",
    "\u2213": r"\mp", "\u00b1": r"\pm", "\u2217": r"\ast", "\u22c6": r"\star",
    "\u2218": r"\circ", "\u2219": r"\bullet",
    "\u2264": r"\leq", "\u2265": r"\geq", "\u2260": r"\neq",
    "\u2248": r"\approx", "\u2261": r"\equiv", "\u223c": r"\sim",
    "\u2243": r"\simeq", "\u2245": r"\cong", "\u221d": r"\propto",
    "\u226a": r"\ll", "\u226b": r"\gg", "\u2272": r"\lesssim", "\u2273": r"\gtrsim",
    "\u2242": r"\eqsim", "\u2244": r"\nsim", "\u2262": r"\nequiv",
    # set / logic
    "\u2200": r"\forall", "\u2203": r"\exists", "\u2204": r"\nexists",
    "\u2205": r"\varnothing", "\u221e": r"\infty", "\u2202": r"\partial",
    "\u2207": r"\nabla", "\u2208": r"\in", "\u2209": r"\notin", "\u220b": r"\ni",
    "\u2282": r"\subset", "\u2283": r"\supset", "\u2286": r"\subseteq",
    "\u2287": r"\supseteq", "\u2284": r"\nsubset", "\u2285": r"\nsupset",
    "\u228a": r"\subsetneq", "\u228b": r"\supsetneq",
    "\u222a": r"\cup", "\u2229": r"\cap", "\u2294": r"\sqcup", "\u2293": r"\sqcap",
    "\u2227": r"\land", "\u2228": r"\lor", "\u00ac": r"\neg",
    # big operators (handled further in munder/munderover)
    "\u2211": r"\sum", "\u220f": r"\prod", "\u222b": r"\int",
    "\u222c": r"\iint", "\u222d": r"\iiint", "\u222e": r"\oint",
    "\u22c0": r"\bigwedge", "\u22c1": r"\bigvee", "\u22c2": r"\bigcap",
    "\u22c3": r"\bigcup", "\u2a00": r"\bigodot", "\u2a01": r"\bigoplus",
    "\u2a02": r"\bigotimes",
    # arrows
    "\u2192": r"\rightarrow", "\u2190": r"\leftarrow", "\u2194": r"\leftrightarrow",
    "\u21d2": r"\Rightarrow", "\u21d0": r"\Leftarrow", "\u21d4": r"\Leftrightarrow",
    "\u21a6": r"\mapsto", "\u27f6": r"\longrightarrow", "\u27f5": r"\longleftarrow",
    "\u21c4": r"\rightleftarrows", "\u2191": r"\uparrow", "\u2193": r"\downarrow",
    "\u21d1": r"\Uparrow", "\u21d3": r"\Downarrow",
    # misc
    "\u2220": r"\angle", "\u22a5": r"\perp", "\u2225": r"\parallel",
    "\u2226": r"\nparallel", "\u22a4": r"\top", "\u22a5": r"\bot",
    "\u2295": r"\oplus", "\u2297": r"\otimes", "\u2299": r"\odot",
    "\u22ef": r"\cdots", "\u22ee": r"\vdots", "\u22f1": r"\ddots",
    "\u2026": r"\ldots", "\u2016": r"\|",
    "\u2032": "'", "\u2033": "''", "\u2034": "'''",
    "\u2019": "'", "\u2018": "'", "\u2035": "'",
}

# Multi-character upright identifiers recognised as named functions.
FUNC_LATEX = {
    "sin": r"\sin", "cos": r"\cos", "tan": r"\tan", "cot": r"\cot",
    "sec": r"\sec", "csc": r"\csc", "arcsin": r"\arcsin", "arccos": r"\arccos",
    "arctan": r"\arctan", "sinh": r"\sinh", "cosh": r"\cosh", "tanh": r"\tanh",
    "coth": r"\coth", "ln": r"\ln", "log": r"\log", "lg": r"\lg", "exp": r"\exp",
    "lim": r"\lim", "sup": r"\sup", "inf": r"\inf", "max": r"\max",
    "min": r"\min", "arg": r"\arg", "det": r"\det", "gcd": r"\gcd",
    "lcm": r"\lcm", "ker": r"\ker", "deg": r"\deg", "dim": r"\dim",
    "hom": r"\hom", "pr": r"\Pr", "var": r"\operatorname{Var}",
    "cov": r"\operatorname{Cov}", "erf": r"\operatorname{erf}",
    "erfc": r"\operatorname{erfc}", "sign": r"\operatorname{sign}",
    "sgn": r"\operatorname{sgn}", "im": r"\operatorname{Im}",
    "re": r"\operatorname{Re}",
}

# Blackboard / calligraphic sets for single characters.
DOUBLE_STRUCK = {
    "N": r"\mathbb{N}", "Z": r"\mathbb{Z}", "Q": r"\mathbb{Q}",
    "R": r"\mathbb{R}", "C": r"\mathbb{C}", "P": r"\mathbb{P}",
}

# Accents / over-symbols used by <mover>/<munder>.
ACCENT_OVER = {
    "\u00af": r"\bar", "^": r"\hat", "~": r"\tilde", "\u02d9": r"\dot",
    "\u00a8": r"\ddot", "=": r"\overline", "\u2192": r"\vec",
    "\u23de": r"\overbrace", "\u23dc": r"\widehat", "\u23dc": r"\widetilde",
    "\u00b4": r"\acute", "\u02c7": r"\check", "\u02d8": r"\breve",
    "\u02da": r"\mathring", "\u02db": r"\mathrm{}",
}
ACCENT_UNDER = {
    "\u23df": r"\underbrace", "_": r"\underline",
}

# MathML mathvariant attribute -> LaTeX wrapper.
VARIANT_WRAP = {
    "normal": r"\mathrm", "bold": r"\mathbf", "italic": r"\mathit",
    "bold-italic": r"\boldsymbol", "double-struck": r"\mathbb",
    "fraktur": r"\mathfrak", "script": r"\mathcal", "sans-serif": r"\mathsf",
}

# Fence characters accepted by <mfenced open=/close=>.
FENCE_MAP = {
    "(": "(", ")": ")", "[": "[", "]": "]", "{": r"\{", "}": r"\}",
    "|": "|", "\u2225": r"\|", "\u27e8": r"\langle", "\u27e9": r"\rangle",
    "\u230a": r"\lfloor", "\u230b": r"\rfloor", "\u2308": r"\lceil",
    "\u2309": r"\rceil", ".": ".",
}


def local_name(tag) -> str:
    """Strip a namespace prefix/URI, returning the bare element name."""
    if not isinstance(tag, str):
        return ""
    return tag.rsplit("}", 1)[-1]


def _text(elem) -> str:
    return unicodedata.normalize("NFC", "".join(elem.itertext()).strip())


def _children(elem):
    """Direct element children, skipping comments/PIs and MathML annotations."""
    out = []
    for c in list(elem):
        if not isinstance(c.tag, str):
            continue
        ln = local_name(c.tag)
        if ln in ("annotation", "annotation-xml"):
            continue
        out.append(c)
    return out


def math_escape(s: str) -> str:
    """Escape characters that would break math mode, without touching commands."""
    return re.sub(r"([&%#_{}$])", r"\\\1", s)


def tex_escape(s: str) -> str:
    """Escape a literal text run for use inside \\text{...}."""
    s = s.replace("\\", r"\textbackslash{}")
    for ch in "_#$%&{}~^":
        s = s.replace(ch, "\\" + ch)
    return s


def _wrap_variant(s: str, mv: str) -> str:
    cmd = VARIANT_WRAP.get(mv)
    if not cmd:
        return s
    return "%s{%s}" % (cmd, s)


# --------------------------------------------------------------------------
# Recursive renderer: MathML element -> LaTeX string.
# --------------------------------------------------------------------------

def render(elem) -> str:
    tag = local_name(elem.tag)

    if tag == "math":
        return _render_children(elem)
    if tag in ("mrow", "mstyle", "mpadded", "mphantom"):
        return _render_children(elem)
    if tag == "semantics":
        ch = _children(elem)
        return render(ch[0]) if ch else ""

    if tag == "mi":
        return _render_mi(elem)
    if tag == "mn":
        return _render_mn(elem)
    if tag == "mo":
        return _render_mo(elem)
    if tag == "mtext":
        return r"\text{" + tex_escape(_text(elem)) + "}"
    if tag == "ms":
        return r"\text{" + tex_escape(_text(elem)) + "}"

    if tag == "mfrac":
        ch = _children(elem)
        if len(ch) < 2:
            return _render_children(elem)
        num, den = render(ch[0]), render(ch[1])
        if elem.get("bevelled") == "true":
            return "{%s}/{%s}" % (num, den)
        return r"\frac{%s}{%s}" % (num, den)

    if tag == "msqrt":
        return r"\sqrt{%s}" % _render_children(elem)
    if tag == "mroot":
        # MathML <mroot> children are (base, index): x-th root of base is wrong,
        # the correct mapping is sqrt[index]{base}.
        ch = _children(elem)
        if len(ch) >= 2:
            return r"\sqrt[%s]{%s}" % (render(ch[1]), render(ch[0]))
        return r"\sqrt{%s}" % _render_children(elem)

    if tag == "msup":
        ch = _children(elem)
        return "{%s}^{%s}" % (render(ch[0]) if ch else "", render(ch[1]) if len(ch) > 1 else "")
    if tag == "msub":
        ch = _children(elem)
        return "{%s}_{%s}" % (render(ch[0]) if ch else "", render(ch[1]) if len(ch) > 1 else "")
    if tag == "msubsup":
        ch = _children(elem)
        base = render(ch[0]) if ch else ""
        sub = render(ch[1]) if len(ch) > 1 else ""
        sup = render(ch[2]) if len(ch) > 2 else ""
        out = "{%s}" % base
        if sub:
            out += "_{%s}" % sub
        if sup:
            out += "^{%s}" % sup
        return out

    if tag == "mover":
        ch = _children(elem)
        base = render(ch[0]) if ch else ""
        over_txt = _text(ch[1]) if len(ch) > 1 else ""
        acc = ACCENT_OVER.get(over_txt)
        if acc:
            return "%s{%s}" % (acc, base)
        sup = render(ch[1]) if len(ch) > 1 else ""
        return "{%s}^{%s}" % (base, sup)

    if tag == "munder":
        ch = _children(elem)
        base = render(ch[0]) if ch else ""
        under_txt = _text(ch[1]) if len(ch) > 1 else ""
        acc = ACCENT_UNDER.get(under_txt)
        if acc:
            return "%s{%s}" % (acc, base)
        sub = render(ch[1]) if len(ch) > 1 else ""
        return "{%s}_{%s}" % (base, sub)

    if tag == "munderover":
        ch = _children(elem)
        base = render(ch[0]) if ch else ""
        sub = render(ch[1]) if len(ch) > 1 else ""
        sup = render(ch[2]) if len(ch) > 2 else ""
        out = "{%s}" % base
        if sub:
            out += "_{%s}" % sub
        if sup:
            out += "^{%s}" % sup
        return out

    if tag == "mfenced":
        return _render_mfenced(elem)

    if tag == "mtable":
        return _render_mtable(elem)
    if tag in ("mtr", "mlabeledtr", "mtd"):
        return _render_children(elem)

    if tag == "mspace":
        return _render_mspace(elem)

    if tag == "menclose":
        inner = _render_children(elem)
        notation = elem.get("notation", "") or ""
        if "radical" in notation:
            return r"\sqrt{%s}" % inner
        # Unsupported fancy notations: keep content, never invent a command.
        return inner

    # Unknown element: pass through children conservatively.
    return _render_children(elem)


def _render_children(elem) -> str:
    return "".join(render(c) for c in _children(elem))


def _render_mi(elem) -> str:
    s = _text(elem)
    if not s:
        return ""
    mv = (elem.get("mathvariant") or "").strip()
    if len(s) == 1:
        if s in GREEK_LOWER:
            return GREEK_LOWER[s]
        if s in GREEK_UPPER:
            return GREEK_UPPER[s]
        if mv:
            return _wrap_variant(s, mv)
        if s in DOUBLE_STRUCK and mv == "double-struck":
            return DOUBLE_STRUCK[s]
        return s  # single Latin letter: LaTeX math italic by default
    key = s.lower()
    if key in FUNC_LATEX:
        return FUNC_LATEX[key]
    if mv:
        return _wrap_variant(s, mv)
    # multi-character upright identifier (e.g. "cm", "CO2", "Re")
    return r"\mathrm{%s}" % s


def _render_mn(elem) -> str:
    s = _text(elem)
    # A decimal comma (rare) is preserved literally rather than reinterpreted.
    return s


def _render_mo(elem) -> str:
    s = _text(elem)
    if not s:
        return ""
    if s in OPERATOR_MAP:
        return OPERATOR_MAP[s]
    if s in ("\u2061", "\u2062"):  # invisible times / function application
        return r"\," if s == "\u2061" else ""
    if s == "\u2063":  # invisible separator
        return ";"
    if s in ("(", ")", "[", "]"):
        return s
    if s in ("{", "}"):
        return "\\" + s
    if s == "|":
        return "|"
    return math_escape(s)


def _render_mfenced(elem) -> str:
    open_t = FENCE_MAP.get(elem.get("open", "("), elem.get("open", "("))
    close_t = FENCE_MAP.get(elem.get("close", ")"), elem.get("close", ")"))
    seps = elem.get("separators", "") or ""
    parts = []
    for i, c in enumerate(_children(elem)):
        if i > 0 and seps:
            sep = seps[min(i - 1, len(seps) - 1)]
            sep_latex = {"|": "|", ";": ";", ",": ","}.get(sep, sep)
            parts.append(sep_latex)
        parts.append(render(c))
    return r"\left%s %s\right%s" % (open_t, " ".join(parts), close_t)


def _render_mtable(elem) -> str:
    rows = []
    for r in _children(elem):
        if local_name(r.tag) not in ("mtr", "mlabeledtr"):
            continue
        cells = [render(td) for td in _children(r) if local_name(td.tag) in ("mtd", "mtd")]
        rows.append(" & ".join(cells))
    if not rows:
        return ""
    return r"\begin{matrix}" + r" \\ ".join(rows) + r"\end{matrix}"


def _render_mspace(elem) -> str:
    w = elem.get("width", "") or ""
    m = re.match(r"^\s*([0-9.]+)\s*em", w)
    if m:
        v = float(m.group(1))
        if v >= 0.9:
            return r"\quad"
        if v >= 0.45:
            return r"\;"
        if v >= 0.27:
            return r"\:"
        return r"\,"
    return r"\quad"


def mml_to_latex(elem) -> str:
    """Public entry point: convert one <math> element to LaTeX."""
    return render(elem).strip()


# --------------------------------------------------------------------------
# Token stream + identifier extraction (supports variable tables).
# --------------------------------------------------------------------------

def iter_tokens(elem):
    """Yield (kind, text) in reading order for the leaf tokens of a formula.

    kind is one of mi/mn/mo/mtext/ms.  This is the raw material for symbol
    consistency checks and for building a variable table whose every entry can
    be located back to a formula index.
    """
    tag = local_name(elem.tag)
    if tag in ("mi", "mn", "mo", "mtext", "ms"):
        t = _text(elem)
        if t:
            yield (tag, t)
        return
    for c in _children(elem):
        yield from iter_tokens(c)


def identifiers(elem):
    return [t for k, t in iter_tokens(elem) if k == "mi"]


def numbers(elem):
    return [t for k, t in iter_tokens(elem) if k == "mn"]


def formula_signature(elem) -> dict:
    """Compact signature for cross-formula symbol consistency checks."""
    ids = identifiers(elem)
    return {
        "identifiers": sorted(set(ids)),
        "identifier_multiset": sorted(ids),
        "numbers": numbers(elem),
    }


def check_latex(latex: str) -> list:
    """Static sanity checks on generated LaTeX. Returns issue strings."""
    issues = []
    if latex.count("{") != latex.count("}"):
        issues.append("unbalanced_braces")
    if latex.count("[") != latex.count("]"):
        issues.append("unbalanced_brackets")
    if re.search(r"[_{^]\{\}", latex):
        issues.append("empty_script")
    if re.search(r"_[^\{]", latex):
        issues.append("ungrouped_subscript")
    if "  " in latex and "\\;" not in latex:
        issues.append("double_space")
    return issues


# --------------------------------------------------------------------------
# Safe numeric evaluation ("算得回" support).  Restricts to arithmetic only.
# --------------------------------------------------------------------------

_OPS = {
    ast.Add: lambda a, b: a + b,
    ast.Sub: lambda a, b: a - b,
    ast.Mult: lambda a, b: a * b,
    ast.Div: lambda a, b: a / b,
    ast.Pow: lambda a, b: a ** b,
}


def _eval_node(node):
    if isinstance(node, ast.Expression):
        return _eval_node(node.body)
    if isinstance(node, ast.Constant) and isinstance(node.value, (int, float)):
        return node.value
    if isinstance(node, ast.UnaryOp) and isinstance(node.op, (ast.USub, ast.UAdd)):
        v = _eval_node(node.operand)
        return -v if isinstance(node.op, ast.USub) else v
    if isinstance(node, ast.BinOp) and type(node.op) in _OPS:
        return _OPS[type(node.op)](_eval_node(node.left), _eval_node(node.right))
    raise ValueError("unsupported_expression")


def safe_arith(expr: str):
    """Evaluate a plain arithmetic expression; returns (value, error)."""
    try:
        tree = ast.parse(str(expr), mode="eval")
        return _eval_node(tree), None
    except ZeroDivisionError:
        return None, "division_by_zero"
    except Exception as exc:  # noqa: BLE001 - narrow enough after AST gate
        return None, "eval_error:%s" % exc


# --------------------------------------------------------------------------
# File-level parsing: find every <math> element, attach source identity.
# --------------------------------------------------------------------------

def _walk_math(elem, id_ctx=None):
    if not isinstance(elem.tag, str):
        return
    ln = local_name(elem.tag)
    own = None
    for attr in ("id", "label", "source-id", "sourceid", "data-source-id"):
        v = elem.get(attr)
        if v:
            own = v
            break
    ctx = own or id_ctx
    if ln == "math":
        yield elem, ctx, own
        return  # do not descend into annotation subtrees
    for c in list(elem):
        yield from _walk_math(c, ctx)


def parse_mathml_file(path: str) -> dict:
    """Parse one XML file, returning a formula inventory (see parse_dir)."""
    tree = ET.parse(path)
    root = tree.getroot()
    formulas = []
    for i, (m, src_id, own_label) in enumerate(_walk_math(root)):
        latex = mml_to_latex(m)
        sig = formula_signature(m)
        raw = ET.tostring(m, encoding="unicode").strip()
        truncated = len(raw) > 4000
        formulas.append({
            "index": i,
            "source_id": src_id,
            "own_label": own_label,
            "latex": latex,
            "identifiers": sig["identifiers"],
            "numbers": sig["numbers"],
            "token_count": sum(1 for _ in iter_tokens(m)),
            "latex_issues": check_latex(latex),
            "raw_mathml": raw[:4000],
            "raw_mathml_truncated": truncated,
        })
    return {"file": os.path.basename(path), "count": len(formulas), "formulas": formulas}


def parse_dir(files) -> list:
    """Parse a list of XML file paths; non-XML / unreadable files are reported."""
    results = []
    for path in files:
        rec = {"file": os.path.basename(path), "count": 0, "formulas": [], "error": None}
        try:
            rec = parse_mathml_file(path)
        except ET.ParseError as exc:
            rec["error"] = "xml_parse_error:%s" % exc
        except OSError as exc:
            rec["error"] = "read_error:%s" % exc
        results.append(rec)
    return results


# --------------------------------------------------------------------------
# Thin CLI for manual inspection and selftest reuse.
# --------------------------------------------------------------------------

def main(argv=None) -> int:
    ap = argparse.ArgumentParser(description="Convert MathML XML to LaTeX inventory.")
    ap.add_argument("xml", nargs="+", help="XML files to parse")
    ap.add_argument("--json", action="store_true", help="emit JSON inventory")
    args = ap.parse_args(argv)
    files = [os.path.abspath(p) for p in args.xml]
    results = parse_dir(files)
    if args.json:
        json.dump(results, sys.stdout, ensure_ascii=False, indent=2)
        sys.stdout.write("\n")
    else:
        for rec in results:
            print("## %s (%d formulas)" % (rec["file"], rec["count"]))
            if rec.get("error"):
                print("  error:", rec["error"])
            for f in rec["formulas"]:
                loc = f["source_id"] or ("math[%d]" % f["index"])
                print("  [%s] %s" % (loc, f["latex"]))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
