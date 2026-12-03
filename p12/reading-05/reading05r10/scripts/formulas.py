#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""MathML -> Formula IR -> LaTeX / symbol table / structural & numeric checks.

Pure standard library. The Formula IR is the canonical intermediate
representation consumed by every downstream step (variable table,
derivation, numeric replay, evidence linkage).  Nothing here guesses
scientific meaning: symbols are tagged with a *provenance* slot that the
caller must fill from the source document, never silently.

Design intent (differentiated from PDF-layout skills):
  * parse the *structural* MathML (fractions, sub/superscripts, roots,
    matrices) instead of reconstructing layout from page coordinates;
  * keep a deterministic, re-runnable converter so identical input yields
    identical output;
  * split "structure recognised" (this module) from "meaning explained"
    (left to the agent, which must attach evidence).
"""
from __future__ import annotations

import ast
import math
import os
import re

# --------------------------------------------------------------------------
# Named-entity -> Unicode.  Applied at the whole-file text level before XML
# parsing so that ElementTree never sees an undefined entity.  Standard XML
# entities (amp/lt/gt/quot/apos) are intentionally left to the parser.
# --------------------------------------------------------------------------
ENTITY_MAP = {
    # Greek lower
    "alpha": "\u03b1", "beta": "\u03b2", "gamma": "\u03b3", "delta": "\u03b4",
    "epsilon": "\u03b5", "varepsilon": "\u03b5", "zeta": "\u03b6", "eta": "\u03b7",
    "theta": "\u03b8", "vartheta": "\u03d1", "iota": "\u03b9", "kappa": "\u03ba",
    "lambda": "\u03bb", "mu": "\u03bc", "nu": "\u03bd", "xi": "\u03be",
    "omicron": "\u03bf", "pi": "\u03c0", "varpi": "\u03d6", "rho": "\u03c1",
    "varrho": "\u03f1", "sigma": "\u03c3", "varsigma": "\u03c2", "tau": "\u03c4",
    "upsilon": "\u03c5", "phi": "\u03d5", "varphi": "\u03c6", "chi": "\u03c7",
    "psi": "\u03c8", "omega": "\u03c9",
    # Greek upper
    "Gamma": "\u0393", "Delta": "\u0394", "Theta": "\u0398", "Lambda": "\u039b",
    "Xi": "\u039e", "Pi": "\u03a0", "Sigma": "\u03a3", "Upsilon": "\u03a5",
    "Phi": "\u03a6", "Psi": "\u03a8", "Omega": "\u03a9",
    # operators / relations
    "times": "\u00d7", "div": "\u00f7", "plusmn": "\u00b1", "mp": "\u2213",
    "minus": "\u2212", "sdot": "\u22c5", "middot": "\u00b7", "cdot": "\u22c5",
    "le": "\u2264", "leq": "\u2264", "ge": "\u2265", "geq": "\u2265",
    "ne": "\u2260", "neq": "\u2260", "approx": "\u2248", "cong": "\u2245",
    "equiv": "\u2261", "prop": "\u221d", "propto": "\u221d", "sim": "\u223c",
    "simeq": "\u2243", "in": "\u2208", "notin": "\u2209", "ni": "\u220b",
    "subset": "\u2282", "superset": "\u2283", "subseteq": "\u2286",
    "supseteq": "\u2287", "cup": "\u222a", "cap": "\u2229",
    "empty": "\u2205", "emptyset": "\u2205", "setminus": "\u2216",
    "sum": "\u2211", "prod": "\u220f", "coprod": "\u2210", "int": "\u222b",
    "iint": "\u222c", "iiint": "\u222d", "oint": "\u222e",
    "bigcup": "\u22c3", "bigcap": "\u22c2",
    "rarr": "\u2192", "rightarrow": "\u2192", "larr": "\u2190",
    "leftarrow": "\u2190", "harr": "\u2194", "leftrightarrow": "\u2194",
    "rArr": "\u21d2", "Rightarrow": "\u21d2", "lArr": "\u21d0",
    "Leftarrow": "\u21d0", "hArr": "\u21d4", "Leftrightarrow": "\u21d4",
    "mapsto": "\u21a6", "uarr": "\u2191", "uparrow": "\u2191",
    "darr": "\u2193", "downarrow": "\u2193", "longrightarrow": "\u27f6",
    "longleftarrow": "\u27f5", "longleftrightarrow": "\u27f7",
    "Longrightarrow": "\u27f9",
    # misc
    "infin": "\u221e", "infty": "\u221e", "partial": "\u2202", "nabla": "\u2207",
    "surd": "\u221a", "radic": "\u221a", "hbar": "\u210f", "ell": "\u2113",
    "Re": "\u211c", "Im": "\u2111", "wp": "\u2118", "angle": "\u2220",
    "parallel": "\u2225", "perp": "\u22a5", "deg": "\u00b0", "prime": "\u2032",
    "Prime": "\u2033", "hellip": "\u2026", "cdots": "\u22ef",
    "vdots": "\u22ee", "ddots": "\u22f1", "wedge": "\u2227", "vee": "\u2228",
    "neg": "\u00ac", "oplus": "\u2295", "otimes": "\u2297", "odot": "\u2299",
    "forall": "\u2200", "exist": "\u2203", "exists": "\u2203",
    "nexists": "\u2204", "lang": "\u27e8", "rang": "\u27e9",
    "langle": "\u27e8", "rangle": "\u27e9", "Vert": "\u2016", "vert": "\u007c",
}

# Unicode char -> LaTeX for single-char identifiers.
MI_GREEK = {
    "\u03b1": "\\alpha", "\u03b2": "\\beta", "\u03b3": "\\gamma",
    "\u03b4": "\\delta", "\u03b5": "\\varepsilon", "\u03f5": "\\epsilon",
    "\u03b6": "\\zeta", "\u03b7": "\\eta", "\u03b8": "\\theta",
    "\u03d1": "\\vartheta", "\u03b9": "\\iota", "\u03ba": "\\kappa",
    "\u03bb": "\\lambda", "\u03bc": "\\mu", "\u03bd": "\\nu", "\u03be": "\\xi",
    "\u03bf": "o", "\u03c0": "\\pi", "\u03d6": "\\varpi", "\u03c1": "\\rho",
    "\u03f1": "\\varrho", "\u03c3": "\\sigma", "\u03c2": "\\varsigma",
    "\u03c4": "\\tau", "\u03c5": "\\upsilon", "\u03d5": "\\phi",
    "\u03c6": "\\varphi", "\u03c7": "\\chi", "\u03c8": "\\psi", "\u03c9": "\\omega",
    "\u0393": "\\Gamma", "\u0394": "\\Delta", "\u0398": "\\Theta",
    "\u039b": "\\Lambda", "\u039e": "\\Xi", "\u03a0": "\\Pi", "\u03a3": "\\Sigma",
    "\u03a5": "\\Upsilon", "\u03a6": "\\Phi", "\u03a8": "\\Psi", "\u03a9": "\\Omega",
}

# Unicode char -> LaTeX for operators.
MO_MAP = {
    "\u00d7": "\\times", "\u00f7": "\\div", "\u00b1": "\\pm", "\u2213": "\\mp",
    "\u2212": "-", "\u22c5": "\\cdot", "\u00b7": "\\cdot", "\u2264": "\\leq",
    "\u2265": "\\geq", "\u2260": "\\neq", "\u2248": "\\approx", "\u2245": "\\cong",
    "\u2261": "\\equiv", "\u221d": "\\propto", "\u223c": "\\sim", "\u2243": "\\simeq",
    "\u2208": "\\in", "\u2209": "\\notin", "\u220b": "\\ni", "\u2282": "\\subset",
    "\u2283": "\\supset", "\u2286": "\\subseteq", "\u2287": "\\supseteq",
    "\u222a": "\\cup", "\u2229": "\\cap", "\u2205": "\\emptyset",
    "\u2216": "\\setminus", "\u2211": "\\sum", "\u220f": "\\prod",
    "\u2210": "\\coprod", "\u222b": "\\int", "\u222c": "\\iint", "\u222d": "\\iiint",
    "\u222e": "\\oint", "\u22c3": "\\bigcup", "\u22c2": "\\bigcap",
    "\u2192": "\\rightarrow", "\u2190": "\\leftarrow", "\u2194": "\\leftrightarrow",
    "\u21d2": "\\Rightarrow", "\u21d0": "\\Leftarrow", "\u21d4": "\\Leftrightarrow",
    "\u21a6": "\\mapsto", "\u2191": "\\uparrow", "\u2193": "\\downarrow",
    "\u27f6": "\\longrightarrow", "\u27f5": "\\longleftarrow",
    "\u27f7": "\\longleftrightarrow", "\u27f9": "\\Longrightarrow",
    "\u221e": "\\infty", "\u2202": "\\partial", "\u2207": "\\nabla",
    "\u221a": "\\sqrt", "\u210f": "\\hbar", "\u2113": "\\ell", "\u211c": "\\Re",
    "\u2111": "\\Im", "\u2118": "\\wp", "\u2220": "\\angle", "\u2225": "\\parallel",
    "\u22a5": "\\perp", "\u00b0": "^{\\circ}", "\u2032": "\\prime",
    "\u2033": "\\prime\\prime", "\u2026": "\\ldots", "\u22ef": "\\cdots",
    "\u22ee": "\\vdots", "\u22f1": "\\ddots", "\u2227": "\\wedge", "\u2228": "\\vee",
    "\u00ac": "\\neg", "\u2295": "\\oplus", "\u2297": "\\otimes", "\u2299": "\\odot",
    "\u2200": "\\forall", "\u2203": "\\exists", "\u2204": "\\nexists",
    "\u27e8": "\\langle", "\u27e9": "\\rangle", "\u2016": "\\|",
}

# Multi-character identifiers treated as operator names (rendered \sin, \log, ...).
OP_NAMES = {
    "sin", "cos", "tan", "cot", "sec", "csc", "log", "ln", "lg", "exp", "lim",
    "liminf", "limsup", "max", "min", "arg", "det", "dim", "gcd", "inf", "sup",
    "mod", "Pr", "sinh", "cosh", "tanh", "coth", "arcsin", "arccos", "arctan",
    "deg", "dim", "hom", "ker", "rank", "span", "Tr",
}

STRUCT_TAGS = {
    "mfrac", "msup", "msub", "msubsup", "msqrt", "mroot", "mtable",
    "mover", "munder", "munderover", "mmultiscripts", "mfenced",
}
FORMULA_TAGS = {"math", "disp-formula", "inline-formula", "formula"}
_ID_ATTRS = ("id", "source_id", "source-id", "sourceId", "xml:id", "data-source-id")

_ENTITY_RE = re.compile(r"&([A-Za-z][A-Za-z0-9]*);")
_XML_BAD = re.compile(r"[\x00-\x08\x0b\x0c\x0e-\x1f]")
_UNRESOLVED: list = []


def local(tag: str) -> str:
    return tag.rsplit("}", 1)[-1]


def replace_entities(text: str) -> str:
    """Replace named MathML/ISO entities with Unicode; record unknowns."""
    global _UNRESOLVED
    _UNRESOLVED = []

    def _rep(m):
        name = m.group(1)
        if name in ("amp", "lt", "gt", "quot", "apos"):
            return m.group(0)
        if name in ENTITY_MAP:
            return ENTITY_MAP[name]
        _UNRESOLVED.append(name)
        return name  # keep the identifier text so nothing silently vanishes

    return _ENTITY_RE.sub(_rep, text)


def sanitize_xml(text: str) -> str:
    return _XML_BAD.sub("", text)


def parse_xml_text(text: str):
    text = sanitize_xml(replace_entities(text))
    return ET_fromstring(text)


def ET_fromstring(text: str):
    from xml.etree import ElementTree as ET
    return ET.fromstring(text)


def load_xml(path: str):
    with open(path, "r", encoding="utf-8-sig", errors="replace") as f:
        text = f.read()
    return parse_xml_text(text), replace_entities(text)


# --------------------------------------------------------------------------
# MathML -> LaTeX
# --------------------------------------------------------------------------
def _text_content(elem) -> str:
    return "".join(elem.itertext()).strip()


def _child_latex(elem) -> str:
    out = []
    t = elem.text or ""
    if t.strip():
        out.append(t)
    for c in elem:
        out.append(to_latex(c))
        tail = c.tail or ""
        if tail.strip():
            out.append(tail)
    return "".join(out)


def _escape_text(s: str) -> str:
    return s.replace("\\", "\\textbackslash ").replace("{", "\\{").replace("}", "\\}")


def to_latex(elem) -> str:
    tag = local(elem.tag)
    if tag in ("mi", "mn", "mo", "mtext", "annotation", "annotation-xml"):
        pass
    if tag == "mi":
        s = _text_content(elem)
        if not s:
            return ""
        if len(s) == 1:
            if s in MI_GREEK:
                return MI_GREEK[s]
            return s
        if s in OP_NAMES:
            return "\\" + s
        if s.replace(" ", "").isalpha():
            return "\\mathit{" + s + "}"
        return "\\mathrm{" + s + "}"
    if tag == "mn":
        return _text_content(elem)
    if tag == "mo":
        s = _text_content(elem)
        if not s:
            return ""
        if len(s) == 1 and s in MO_MAP:
            return MO_MAP[s]
        if s in MO_MAP:
            return MO_MAP[s]
        return s
    if tag == "mtext":
        return "\\text{" + _text_content(elem) + "}"
    if tag in ("annotation", "annotation-xml"):
        return ""
    if tag == "mspace":
        return "\\quad"
    if tag == "mfrac":
        kids = list(elem)
        num = to_latex(kids[0]) if len(kids) > 0 else ""
        den = to_latex(kids[1]) if len(kids) > 1 else ""
        return "\\frac{" + num + "}{" + den + "}"
    if tag == "msqrt":
        return "\\sqrt{" + _child_latex(elem) + "}"
    if tag == "mroot":
        kids = list(elem)
        base = to_latex(kids[0]) if len(kids) > 0 else ""
        idx = to_latex(kids[1]) if len(kids) > 1 else ""
        return "\\sqrt[" + idx + "]{" + base + "}"
    if tag == "msup":
        kids = list(elem)
        base = to_latex(kids[0]) if len(kids) > 0 else ""
        sup = to_latex(kids[1]) if len(kids) > 1 else ""
        return base + "^{" + sup + "}"
    if tag == "msub":
        kids = list(elem)
        base = to_latex(kids[0]) if len(kids) > 0 else ""
        sub = to_latex(kids[1]) if len(kids) > 1 else ""
        return base + "_{" + sub + "}"
    if tag == "msubsup":
        kids = list(elem)
        base = to_latex(kids[0]) if len(kids) > 0 else ""
        sub = to_latex(kids[1]) if len(kids) > 1 else ""
        sup = to_latex(kids[2]) if len(kids) > 2 else ""
        return base + "_{" + sub + "}^{" + sup + "}"
    if tag == "mover":
        kids = list(elem)
        base = to_latex(kids[0]) if len(kids) > 0 else ""
        over = _text_content(kids[1]) if len(kids) > 1 else ""
        if over in ("\u00af", "\u203e", "\u005f", "\u2015"):
            return "\\overline{" + base + "}"
        if over in ("\u2192", "\u27f6"):
            return "\\vec{" + base + "}"
        if over == "^":
            return "\\hat{" + base + "}"
        if over == "~":
            return "\\tilde{" + base + "}"
        return "\\overset{" + (to_latex(kids[1]) if len(kids) > 1 else "") + "}{" + base + "}"
    if tag == "munder":
        kids = list(elem)
        base = to_latex(kids[0]) if len(kids) > 0 else ""
        under = _text_content(kids[1]) if len(kids) > 1 else ""
        if under in ("\u00af", "\u203e", "\u2015"):
            return "\\underline{" + base + "}"
        return "\\underset{" + (to_latex(kids[1]) if len(kids) > 1 else "") + "}{" + base + "}"
    if tag == "munderover":
        kids = list(elem)
        base = to_latex(kids[0]) if len(kids) > 0 else ""
        under = to_latex(kids[1]) if len(kids) > 1 else ""
        over = to_latex(kids[2]) if len(kids) > 2 else ""
        return "\\underset{" + under + "}{\\overset{" + over + "}{" + base + "}}"
    if tag == "mfenced":
        open_c = elem.get("open", "(")
        close_c = elem.get("close", ")")
        sep = elem.get("separators", ",")
        inner = sep.join(to_latex(c) for c in elem)
        return "\\left" + open_c + " " + inner + " \\right" + close_c
    if tag in ("mtable", "matrix"):
        rows = []
        for row in elem:
            if local(row.tag) in ("mtr", "mlabeledtr"):
                cells = list(row)
                if local(row.tag) == "mlabeledtr" and cells:
                    cells = cells[1:]
                rows.append(" & ".join(to_latex(c) for c in cells))
        body = " \\\\ ".join(rows)
        return "\\begin{matrix}" + body + "\\end{matrix}"
    if tag in ("mtr", "mlabeledtr", "mtd"):
        return _child_latex(elem)
    if tag == "mmultiscripts":
        kids = list(elem)
        base = to_latex(kids[0]) if kids else ""
        i = 1
        while i + 1 < len(kids):
            if local(kids[i].tag) == "mprescripts":
                break
            sub = to_latex(kids[i])
            sup = to_latex(kids[i + 1])
            base += "_{" + sub + "}^{" + sup + "}"
            i += 2
        return base
    if tag == "mphantom":
        return "\\phantom{" + _child_latex(elem) + "}"
    if tag == "menclose":
        return "\\overline{" + _child_latex(elem) + "}"
    if tag == "maction":
        kids = list(elem)
        return to_latex(kids[0]) if kids else ""
    if tag == "semantics":
        kids = list(elem)
        return to_latex(kids[0]) if kids else ""
    if tag == "merror":
        return _child_latex(elem)
    if tag in ("mstyle", "mpadded", "mrow", "math", "disp-formula", "inline-formula",
               "formula", "semantics", "mrow"):
        return _child_latex(elem)
    # unknown: keep children
    return _child_latex(elem)


# --------------------------------------------------------------------------
# Symbol extraction with structural role path
# --------------------------------------------------------------------------
def _parent_map(elem):
    return {id(c): p for p in elem.iter() for c in p}


def _child_index(p, c):
    try:
        return list(p).index(c)
    except ValueError:
        return -1


def _role_path(e, root, parents) -> str:
    parts = []
    cur = e
    while cur is not None and cur is not root:
        p = parents.get(id(cur))
        if p is None:
            break
        pt = local(p.tag)
        idx = _child_index(p, cur)
        if pt == "msup" and idx == 1:
            parts.append("superscript")
        elif pt == "msub" and idx == 1:
            parts.append("subscript")
        elif pt == "mfrac":
            parts.append("numerator" if idx == 0 else "denominator")
        elif pt == "msubsup":
            parts.append("subscript" if idx == 1 else "superscript")
        elif pt == "mroot" and idx == 1:
            parts.append("root-index")
        elif pt == "mover" and idx == 1:
            parts.append("over")
        elif pt == "munder" and idx == 1:
            parts.append("under")
        cur = p
    parts.reverse()
    return ".".join(parts) if parts else "base"


def extract_symbols(elem):
    parents = _parent_map(elem)
    out = []
    seen = set()
    for e in elem.iter():
        tag = local(e.tag)
        if tag not in ("mi", "mn", "mtext"):
            continue
        token = _text_content(e)
        if not token:
            continue
        role = _role_path(e, elem, parents)
        key = (token, role)
        if key in seen:
            continue
        seen.add(key)
        out.append({
            "token": token,
            "kind": tag,
            "role": role,
            # provenance must be filled from the source by the agent:
            "provenance": "unresolved",
            "definition": None,
            "unit": None,
            "value_range": None,
            "definition_locator": None,
        })
    return out


# --------------------------------------------------------------------------
# Structural checks
# --------------------------------------------------------------------------
def brace_balance(latex: str):
    """Return list of problems for unbalanced braces in LaTeX (escaped braces skipped)."""
    depth = 0
    problems = []
    i = 0
    n = len(latex)
    while i < n:
        ch = latex[i]
        if ch == "\\" and i + 1 < n:
            i += 2
            continue
        if ch == "{":
            depth += 1
        elif ch == "}":
            depth -= 1
            if depth < 0:
                problems.append("unexpected '}' at offset %d" % i)
                depth = 0
        i += 1
    if depth > 0:
        problems.append("%d unclosed '{'" % depth)
    return problems


def structure_counts(latex: str):
    return {
        "fractions": latex.count("\\frac"),
        "superscripts": latex.count("^{"),
        "subscripts": latex.count("_{"),
        "roots": latex.count("\\sqrt"),
        "matrices": latex.count("\\begin{matrix}"),
        "greek_letters": sum(1 for c in latex if c in MI_GREEK),
    }


# --------------------------------------------------------------------------
# Formula discovery in a parsed XML tree
# --------------------------------------------------------------------------
def _contains_struct(elem) -> bool:
    for e in elem.iter():
        if local(e.tag) in STRUCT_TAGS:
            return True
    return False


def _source_id(elem, parents) -> str:
    cur = elem
    while cur is not None:
        for attr in _ID_ATTRS:
            if cur.get(attr):
                return cur.get(attr)
        cur = parents.get(id(cur))
    return None


def find_formulas(root):
    parents = _parent_map(root)
    candidates = [e for e in root.iter() if local(e.tag) in FORMULA_TAGS]
    if candidates:
        # keep only topmost formula elements (a <disp-formula> wrapping a <math>
        # should be counted once, not twice)
        tag_ids = {id(e) for e in candidates}
        candidates = [e for e in candidates
                      if not any(id(a) in tag_ids for a in _ancestors(e, parents))]
    if not candidates:
        struct_elems = [e for e in root.iter() if _contains_struct(e)]
        struct_ids = {id(e) for e in struct_elems}
        # topmost structural elements (no structural ancestor)
        candidates = [e for e in struct_elems
                      if not any(id(a) in struct_ids for a in _ancestors(e, parents))]
    return candidates, parents


def _ancestors(e, parents):
    cur = parents.get(id(e))
    while cur is not None:
        yield cur
        cur = parents.get(id(cur))


def process_xml_text(text, basename="formulas.xml"):
    """Parse XML text into a list of Formula IR dicts."""
    root = parse_xml_text(text)
    candidates, parents = find_formulas(root)
    formulas = []
    for cand in candidates:
        latex = to_latex(cand).strip()
        if not latex:
            continue
        sid = _source_id(cand, parents) or ("f%d" % len(formulas))
        formulas.append({
            "source_id": sid,
            "locator": basename + "#" + str(sid),
            "kind": "display" if "disp" in local(cand.tag) else "inline",
            "latex": latex,
            "symbols": extract_symbols(cand),
            "structure": structure_counts(latex),
            "brace_problems": brace_balance(latex),
            "dependencies": [],  # cross-formula references filled by the agent
        })
    return formulas


def process_xml_file(path: str):
    with open(path, "r", encoding="utf-8-sig", errors="replace") as f:
        text = f.read()
    return process_xml_text(text, os.path.basename(path)), replace_entities(text)


def xml_to_plain_text(text: str) -> str:
    """Strip XML markup to plain text for definition search (best effort)."""
    t = re.sub(r"<!\[CDATA\[(.*?)\]\]>", r"\1", text, flags=re.S)
    t = re.sub(r"<[^>]+>", " ", t)
    t = replace_entities(t)
    return re.sub(r"\s+", " ", t).strip()


# --------------------------------------------------------------------------
# Safe numeric evaluation (standard library, whitelisted AST)
# --------------------------------------------------------------------------
_ALLOWED_FUNCS = {
    "sqrt": math.sqrt, "log": math.log, "ln": math.log, "log10": math.log10,
    "log2": math.log2, "exp": math.exp, "sin": math.sin, "cos": math.cos,
    "tan": math.tan, "asin": math.asin, "acos": math.acos, "atan": math.atan,
    "abs": abs, "fabs": math.fabs, "floor": math.floor, "ceil": math.ceil,
    "round": round, "min": min, "max": max, "pow": pow, "fmod": math.fmod,
    "sinh": math.sinh, "cosh": math.cosh, "tanh": math.tanh,
    "degrees": math.degrees, "radians": math.radians,
    "atan2": math.atan2, "hypot": math.hypot, "log1p": math.log1p,
    "expm1": math.expm1, "erf": math.erf, "erfc": math.erfc, "gamma": math.gamma,
}
_ALLOWED_CONSTANTS = {
    "pi": math.pi, "e": math.e, "tau": math.tau, "inf": math.inf, "nan": math.nan,
}


class _Evaluator(ast.NodeVisitor):
    def __init__(self, variables):
        self.variables = variables or {}

    def visit_Expression(self, node):
        return self.visit(node.body)

    def visit_Constant(self, node):
        if isinstance(node.value, (int, float)):
            return node.value
        raise ValueError("non-numeric constant: %r" % node.value)

    visit_Num = visit_Constant  # Python <3.8 fallback

    def visit_Name(self, node):
        if node.id in self.variables:
            return self.variables[node.id]
        if node.id in _ALLOWED_CONSTANTS:
            return _ALLOWED_CONSTANTS[node.id]
        raise ValueError("undefined variable: %r" % node.id)

    def visit_UnaryOp(self, node):
        v = self.visit(node.operand)
        op = type(node.op)
        if op is ast.USub:
            return -v
        if op is ast.UAdd:
            return +v
        raise ValueError("unsupported unary operator")

    def visit_BinOp(self, node):
        left = self.visit(node.left)
        right = self.visit(node.right)
        op = type(node.op)
        if op is ast.Add:
            return left + right
        if op is ast.Sub:
            return left - right
        if op is ast.Mult:
            return left * right
        if op is ast.Div:
            return left / right
        if op is ast.FloorDiv:
            return left // right
        if op is ast.Mod:
            return left % right
        if op is ast.Pow:
            return left ** right
        raise ValueError("unsupported binary operator")

    def visit_Call(self, node):
        if not isinstance(node.func, ast.Name) or node.func.id not in _ALLOWED_FUNCS:
            raise ValueError("disallowed function call: %r" % ast.dump(node.func))
        args = [self.visit(a) for a in node.args]
        return _ALLOWED_FUNCS[node.func.id](*args)

    def generic_visit(self, node):
        raise ValueError("unsupported syntax node: %s" % type(node).__name__)


def eval_math(expr, variables=None):
    """Safely evaluate an infix expression; returns dict with value or error."""
    try:
        tree = ast.parse(expr, mode="eval")
        value = _Evaluator(variables).visit(tree)
        return {"ok": True, "value": value, "expr": expr, "variables": variables or {}}
    except Exception as exc:  # noqa: BLE001 - report any parse/eval failure honestly
        return {"ok": False, "error": "%s: %s" % (type(exc).__name__, exc),
                "expr": expr, "variables": variables or {}}


_LATEX_TO_INFIX = [
    (re.compile(r"\\frac\{([^{}]*)\}\{([^{}]*)\}"), r"((\1)/(\2))"),
    (re.compile(r"\\sqrt\{([^{}]*)\}"), r"sqrt(\1)"),
    (re.compile(r"\\times"), "*"),
    (re.compile(r"\\cdot"), "*"),
    (re.compile(r"\\left|\\right"), ""),
    (re.compile(r"([A-Za-z])\^\{([^{}]*)\}"), r"\1**\2"),
    (re.compile(r"\\mathrm\{([^{}]*)\}"), r"\1"),
]


def latex_to_infix_basic(latex):
    """Best-effort LaTeX -> infix for numeric replay; only handles a small,
    documented subset. Anything else is returned unchanged so the agent can
    rewrite it manually instead of silently guessing."""
    s = latex
    for pat, rep in _LATEX_TO_INFIX:
        s = pat.sub(rep, s)
    return s


def verify_result(result):
    """Return a list of human-readable problems in a result.json dict."""
    problems = []
    if not isinstance(result, dict):
        return ["result is not a JSON object"]
    if not result.get("case_id"):
        problems.append("missing case_id")
    if result.get("status") not in ("ok", "partial", "insufficient_evidence", "input_error"):
        problems.append("invalid or missing status")
    if not isinstance(result.get("sources"), list):
        problems.append("sources must be a list")
    for item in result.get("sources", []):
        if not isinstance(item, dict) or "locator" not in item or "quote" not in item:
            problems.append("each source needs locator + quote")
            break
    unc = result.get("uncertainty")
    if not isinstance(unc, dict):
        problems.append("uncertainty must be an object")
    else:
        for key in ("not_reported", "conflicts", "low_confidence"):
            if key not in unc or not isinstance(unc[key], list):
                problems.append("uncertainty.%s must be a list" % key)
    if not isinstance(result.get("change_log"), list):
        problems.append("change_log must be a list")
    for f in result.get("formulas", []):
        if isinstance(f, dict) and f.get("latex"):
            bp = brace_balance(f["latex"])
            if bp:
                problems.append("unbalanced braces in formula %s: %s"
                                % (f.get("source_id", "?"), "; ".join(bp)))
    return problems


if __name__ == "__main__":
    # Minimal CLI: convert one XML file, print JSON. Kept for manual checks.
    import json
    import sys
    if len(sys.argv) < 2 or sys.argv[1] in ("-h", "--help"):
        print("usage: formulas.py <mathml.xml> [more.xml ...]")
        print("  Converts MathML formulas to Formula IR JSON on stdout.")
        sys.exit(0 if len(sys.argv) >= 2 else 2)
    out = {}
    for path in sys.argv[1:]:
        if not os.path.exists(path):
            out[path] = {"error": "not found"}
            continue
        try:
            formulas, _ = process_xml_file(path)
            out[path] = formulas
        except Exception as exc:  # noqa: BLE001
            out[path] = {"error": "%s: %s" % (type(exc).__name__, exc)}
    print(json.dumps(out, ensure_ascii=False, indent=2))
