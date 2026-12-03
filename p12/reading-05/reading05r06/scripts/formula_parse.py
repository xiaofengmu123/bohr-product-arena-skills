#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""formula_parse.py — MathML/XML formula parsing, safe numeric verification.

Subcommands
  parse     Discover XML under --input, extract every MathML <math> node, and
            write formula_model.json + symbol_table.json (scaffold) +
            verification_model.json (scaffold) under --output.
  verify    Evaluate one arithmetic expression against recorded values using a
            whitelisted AST evaluator (no eval, no arbitrary code), then append
            the record to verification_model.json.
            Spec via --spec path, or inline --expr/--values/--expected.

Pure standard library. Formula conversion is deterministic.
"""
import argparse
import ast
import datetime
import html.entities
import json
import math
import os
import re
import sys
import xml.etree.ElementTree as ET

MAX_FILE_BYTES = 2 * 1024 * 1024
DEFAULT_INPUT = "/input"
DEFAULT_OUTPUT = "/app/output"


def now_iso():
    return datetime.datetime.now(datetime.timezone.utc).isoformat().replace("+00:00", "Z")


def local(tag):
    return tag.split("}", 1)[-1]


# ---- entity handling -------------------------------------------------------
def build_entity_map():
    mapping = {}
    for name, value in getattr(html.entities, "html5", {}).items():
        # html5 keys come both with and without the trailing semicolon;
        # normalize to the bare name so "&alpha;" resolves via "alpha".
        if isinstance(value, str) and len(value) == 1:
            mapping[name.rstrip(";")] = value
    # Supplementary math/greek spellings sometimes present in publisher XML.
    extra = {
        "varepsilon": "\u03b5", "vartheta": "\u03d1", "varpi": "\u03d6",
        "varrho": "\u03f1", "varsigma": "\u03c2", "varphi": "\u03c6",
        "plusmn": "\u00b1", "sdot": "\u22c5", "leq": "\u2264", "geq": "\u2265",
        "ne": "\u2260", "approx": "\u2248", "equiv": "\u2261", "notin": "\u2209",
        "subseteq": "\u2286", "forall": "\u2200", "exists": "\u2203",
        "rightarrow": "\u2192", "leftarrow": "\u2190", "leftrightarrow": "\u2194",
        "Rightarrow": "\u21d2", "Leftrightarrow": "\u21d4", "emptyset": "\u2205",
        "propto": "\u221d", "angle": "\u2220", "perp": "\u22a5", "parallel": "\u2225",
        "cong": "\u2245", "oplus": "\u2295", "otimes": "\u2297", "deg": "\u00b0",
        "prime": "\u2032", "infin": "\u221e",
    }
    mapping.update(extra)
    return mapping


ENTITY_MAP = build_entity_map()
_NAMED_ENTITY = re.compile(r"&([A-Za-z][A-Za-z0-9]*);")
_DOCTYPE = re.compile(r"<!DOCTYPE[^>]*>", re.IGNORECASE)


def resolve_entities(text):
    text = _DOCTYPE.sub("", text)

    def repl(m):
        return ENTITY_MAP.get(m.group(1), m.group(0))
    return _NAMED_ENTITY.sub(repl, text)


def read_xml_text(path):
    try:
        with open(path, "rb") as fh:
            data = fh.read(MAX_FILE_BYTES + 1)
    except OSError as exc:
        return None, "read_error:%s" % exc
    if len(data) > MAX_FILE_BYTES:
        return None, "too_large"
    if data.startswith(b"\xef\xbb\xbf"):
        data = data[3:]
    return resolve_entities(data.decode("utf-8", errors="replace")), "ok"


# ---- MathML to LaTeX -------------------------------------------------------
GREEK = {
    "\u03b1": r"\alpha", "\u03b2": r"\beta", "\u03b3": r"\gamma", "\u03b4": r"\delta",
    "\u03b5": r"\varepsilon", "\u03b6": r"\zeta", "\u03b7": r"\eta", "\u03b8": r"\theta",
    "\u03b9": r"\iota", "\u03ba": r"\kappa", "\u03bb": r"\lambda", "\u03bc": r"\mu",
    "\u03bd": r"\nu", "\u03be": r"\xi", "\u03bf": "o", "\u03c0": r"\pi", "\u03c1": r"\rho",
    "\u03c3": r"\sigma", "\u03c4": r"\tau", "\u03c5": r"\upsilon", "\u03c6": r"\varphi",
    "\u03c7": r"\chi", "\u03c8": r"\psi", "\u03c9": r"\omega",
    "\u0393": r"\Gamma", "\u0394": r"\Delta", "\u0398": r"\Theta", "\u039b": r"\Lambda",
    "\u039e": r"\Xi", "\u03a0": r"\Pi", "\u03a3": r"\Sigma", "\u03a5": r"\Upsilon",
    "\u03a6": r"\Phi", "\u03a8": r"\Psi", "\u03a9": r"\Omega",
    "\u03d1": r"\vartheta", "\u03d6": r"\varpi", "\u03f1": r"\varrho", "\u03c2": r"\varsigma",
}
MO = {
    "\u2211": r"\sum", "\u222b": r"\int", "\u220f": r"\prod", "\u2210": r"\coprod",
    "\u2202": r"\partial", "\u2207": r"\nabla", "\u00b1": r"\pm", "\u2213": r"\mp",
    "\u00d7": r"\times", "\u00f7": r"\div", "\u22c5": r"\cdot", "\u22c6": r"\star",
    "\u2217": r"\ast", "\u2264": r"\leq", "\u2265": r"\geq", "\u2260": r"\neq",
    "\u2248": r"\approx", "\u2261": r"\equiv", "\u2208": r"\in", "\u2209": r"\notin",
    "\u2282": r"\subset", "\u2286": r"\subseteq", "\u2283": r"\supset", "\u2287": r"\supseteq",
    "\u2200": r"\forall", "\u2203": r"\exists", "\u2227": r"\land", "\u2228": r"\lor",
    "\u00ac": r"\neg", "\u2192": r"\to", "\u2190": r"\leftarrow", "\u2194": r"\leftrightarrow",
    "\u21d2": r"\Rightarrow", "\u21d4": r"\Leftrightarrow", "\u221e": r"\infty",
    "\u2205": r"\emptyset", "\u221d": r"\propto", "\u2218": r"\circ", "\u2223": r"\mid",
    "\u2225": r"\parallel", "\u22a5": r"\perp", "\u2220": r"\angle", "\u2295": r"\oplus",
    "\u2297": r"\otimes", "\u2245": r"\cong", "\u223c": r"\sim", "\u2243": r"\simeq",
    "\u226a": r"\ll", "\u226b": r"\gg", "\u222a": r"\cup", "\u2229": r"\cap",
    "\u00b0": r"^\circ", "\u2032": r"^\prime", "\u2026": r"\dots", "\u22ef": r"\cdots",
    "\u22ee": r"\vdots", "\u22f1": r"\ddots",
}
FUNC_NAMES = {"sin", "cos", "tan", "cot", "sec", "csc", "log", "ln", "lg", "exp",
              "lim", "max", "min", "det", "gcd", "dim", "ker", "arg", "sinh",
              "cosh", "tanh", "coth", "arcsin", "arccos", "arctan", "Re", "Im",
              "sup", "inf", "mod"}
ACCENT = {"\u00af": r"\bar", "^": r"\hat", "\u2192": r"\vec", "\u02d9": r"\dot",
          "\u00a8": r"\ddot", "~": r"\tilde", "_": r"\underline"}


def text_of(elem):
    return "".join(elem.itertext())


def map_text(s):
    out = []
    for ch in s:
        out.append(GREEK.get(ch, ch))
    return "".join(out)


def mi_latex(elem):
    s = text_of(elem).strip()
    variant = (elem.get("mathvariant") or "").lower()
    if s in FUNC_NAMES:
        return "\\" + s
    if len(s) == 1:
        mapped = map_text(s)
        if mapped.startswith("\\"):
            return mapped
        if variant in ("normal", "upright", "monospace"):
            return r"\mathrm{%s}" % mapped
        if variant == "bold":
            return r"\mathbf{%s}" % mapped
        return mapped
    return r"\mathrm{%s}" % map_text(s)


def mathml_to_latex(elem):
    tag = local(elem.tag)
    if tag in ("annotation", "annotation-xml", "mprescripts", "none"):
        return ""
    if tag == "semantics":
        kids = list(elem)
        return "".join(mathml_to_latex(c) for c in kids[:1])
    if tag in ("math", "mrow", "mstyle", "merror", "maction", "menclose"):
        return "".join(mathml_to_latex(c) for c in elem)
    if tag == "mphantom":
        return r"\phantom{%s}" % "".join(mathml_to_latex(c) for c in elem)
    if tag == "mpadded":
        return "".join(mathml_to_latex(c) for c in elem)
    if tag == "mi":
        return mi_latex(elem)
    if tag == "mn":
        return text_of(elem).strip()
    if tag == "mo":
        return MO.get(text_of(elem).strip(), text_of(elem).strip())
    if tag == "mtext":
        return r"\text{%s}" % text_of(elem).replace("\\", " ")
    if tag == "mspace":
        return r"\quad"
    if tag == "msup":
        kids = list(elem)
        if len(kids) >= 2:
            return "{%s}^{%s}" % (mathml_to_latex(kids[0]), mathml_to_latex(kids[1]))
        return "".join(mathml_to_latex(c) for c in elem)
    if tag == "msub":
        kids = list(elem)
        if len(kids) >= 2:
            return "{%s}_{%s}" % (mathml_to_latex(kids[0]), mathml_to_latex(kids[1]))
        return "".join(mathml_to_latex(c) for c in elem)
    if tag == "msubsup":
        kids = list(elem)
        parts = [mathml_to_latex(kids[0]) if kids else ""]
        if len(kids) >= 2:
            parts.append("_{%s}" % mathml_to_latex(kids[1]))
        if len(kids) >= 3:
            parts.append("^{%s}" % mathml_to_latex(kids[2]))
        return "".join(parts)
    if tag == "munderover":
        kids = list(elem)
        parts = [mathml_to_latex(kids[0]) if kids else ""]
        if len(kids) >= 2:
            parts.append("_{%s}" % mathml_to_latex(kids[1]))
        if len(kids) >= 3:
            parts.append("^{%s}" % mathml_to_latex(kids[2]))
        return "".join(parts)
    if tag == "munder":
        kids = list(elem)
        if len(kids) >= 2:
            return "{%s}_{%s}" % (mathml_to_latex(kids[0]), mathml_to_latex(kids[1]))
        return "".join(mathml_to_latex(c) for c in elem)
    if tag == "mover":
        kids = list(elem)
        if len(kids) == 2:
            accent = text_of(kids[1]).strip()
            if accent in ACCENT:
                return "%s{%s}" % (ACCENT[accent], mathml_to_latex(kids[0]))
            return r"\overline{%s}" % mathml_to_latex(kids[0])
        return "".join(mathml_to_latex(c) for c in elem)
    if tag == "mfrac":
        kids = list(elem)
        if len(kids) >= 2:
            if elem.get("linethickness") == "0":
                return r"\binom{%s}{%s}" % (mathml_to_latex(kids[0]), mathml_to_latex(kids[1]))
            return r"\frac{%s}{%s}" % (mathml_to_latex(kids[0]), mathml_to_latex(kids[1]))
        return "".join(mathml_to_latex(c) for c in elem)
    if tag == "msqrt":
        return r"\sqrt{%s}" % "".join(mathml_to_latex(c) for c in elem)
    if tag == "mroot":
        kids = list(elem)
        if len(kids) >= 2:
            return r"\sqrt[%s]{%s}" % (mathml_to_latex(kids[1]), mathml_to_latex(kids[0]))
        return "".join(mathml_to_latex(c) for c in elem)
    if tag == "mfenced":
        open_ch = elem.get("open", "(")
        close_ch = elem.get("close", ")")
        body = "".join(mathml_to_latex(c) for c in elem)
        return r"\left%s %s \right%s" % (open_ch, body, close_ch)
    if tag == "mtable":
        rows = []
        for tr in elem:
            rows.append(" & ".join(mathml_to_latex(td) for td in tr))
        return r"\begin{matrix} %s \end{matrix}" % r" \\ ".join(rows)
    if tag in ("mtr", "mlabeledtr", "mtd"):
        return "".join(mathml_to_latex(c) for c in elem)
    return "".join(mathml_to_latex(c) for c in elem)


def structure_tree(elem, path="math"):
    children = []
    for i, child in enumerate(elem):
        children.append(structure_tree(child, "%s/%s[%d]" % (path, local(child.tag), i + 1)))
    node = {"tag": local(elem.tag), "path": path}
    text = text_of(elem).strip()
    if text and not children:
        node["text"] = text
    if elem.get("mathvariant"):
        node["mathvariant"] = elem.get("mathvariant")
    if elem.get("id"):
        node["id"] = elem.get("id")
    if children:
        node["children"] = children
    return node


def validate_structure(math_elem):
    problems = []
    for elem in math_elem.iter():
        t = local(elem.tag)
        if t == "mfrac" and len(list(elem)) != 2:
            problems.append("mfrac arity=%d" % len(list(elem)))
        if t == "msqrt" and len(list(elem)) != 1:
            problems.append("msqrt child count=%d" % len(list(elem)))
    return problems


# ---- discovery -------------------------------------------------------------
def find_math_nodes(root):
    """Return [(math_elem, enclosing_source_id_or_None), ...] via one DFS."""
    out = []

    def walk(elem, anc_ids):
        cur = anc_ids + ([elem.get("id")] if elem.get("id") else [])
        if local(elem.tag) == "math":
            out.append((elem, cur[-1] if cur else None))
        for child in list(elem):
            walk(child, cur)
    walk(root, [])
    return out


def parse_file(path):
    text, status = read_xml_text(path)
    if status != "ok":
        return None, status, []
    try:
        root = ET.fromstring(text)
    except ET.ParseError as exc:
        return None, "parse_error:%s" % exc, []
    return root, "ok", find_math_nodes(root)


# ---- symbol extraction -----------------------------------------------------
def extract_symbols(math_elem, source_id):
    results = []

    def walk(node, path, role):
        t = local(node.tag)
        children = list(node)
        if t == "mi":
            s = text_of(node).strip()
            if s:
                results.append({
                    "symbol": s,
                    "latex": mi_latex(node),
                    "role": role,
                    "path": path,
                    "locator": "%s#%s" % (source_id, path.split("/", 1)[-1]),
                    "definition": None, "unit": None, "range": None,
                    "first_locator": "%s#%s" % (source_id, path.split("/", 1)[-1]),
                    "provenance": None, "quote": None,
                })
        for i, child in enumerate(children):
            child_role = role
            if t == "msup":
                child_role = "base" if i == 0 else "superscript"
            elif t == "msub":
                child_role = "base" if i == 0 else "subscript"
            elif t == "msubsup":
                child_role = ["base", "subscript", "superscript"][i] if i < 3 else "base"
            elif t == "mfrac":
                child_role = "numerator" if i == 0 else "denominator"
            elif t in ("munder", "mover", "munderover"):
                child_role = "base" if i == 0 else "limit"
            walk(child, "%s/%s[%d]" % (path, local(child.tag), i + 1), child_role)

    walk(math_elem, "math", "base")
    return results


def dedup_symbols(symbols):
    seen = {}
    for s in symbols:
        seen.setdefault((s["symbol"], s["role"]), s)
    return list(seen.values())


# ---- safe numeric evaluator ------------------------------------------------
SAFE_CONSTS = {"pi": math.pi, "e": math.e, "tau": math.tau, "inf": math.inf, "nan": math.nan}
SAFE_FUNCS = {
    "sqrt": math.sqrt, "abs": abs, "fabs": math.fabs, "min": min, "max": max,
    "round": round, "floor": math.floor, "ceil": math.ceil, "trunc": math.trunc,
    "sin": math.sin, "cos": math.cos, "tan": math.tan, "asin": math.asin,
    "acos": math.acos, "atan": math.atan, "atan2": math.atan2, "sinh": math.sinh,
    "cosh": math.cosh, "tanh": math.tanh, "exp": math.exp, "log": math.log,
    "log10": math.log10, "log2": math.log2, "pow": math.pow, "gamma": math.gamma,
    "erf": math.erf, "degrees": math.degrees, "radians": math.radians,
    "hypot": math.hypot,
}
_BINOPS = {
    ast.Add: lambda a, b: a + b, ast.Sub: lambda a, b: a - b,
    ast.Mult: lambda a, b: a * b, ast.Div: lambda a, b: a / b,
    ast.FloorDiv: lambda a, b: a // b, ast.Mod: lambda a, b: a % b,
    ast.Pow: lambda a, b: a ** b,
}
_UNARYOPS = {ast.UAdd: lambda a: +a, ast.USub: lambda a: -a}


def _eval_node(node, values):
    if isinstance(node, ast.Constant):
        if isinstance(node.value, bool):
            return float(node.value)
        if isinstance(node.value, (int, float)):
            return node.value
        raise ValueError("unsupported constant: %r" % node.value)
    if isinstance(node, ast.Name):
        if node.id in values:
            return values[node.id]
        if node.id in SAFE_CONSTS:
            return SAFE_CONSTS[node.id]
        raise ValueError("unknown variable: %s" % node.id)
    if isinstance(node, ast.BinOp):
        op = _BINOPS.get(type(node.op))
        if op is None:
            raise ValueError("unsupported operator: %s" % type(node.op).__name__)
        return op(_eval_node(node.left, values), _eval_node(node.right, values))
    if isinstance(node, ast.UnaryOp):
        op = _UNARYOPS.get(type(node.op))
        if op is None:
            raise ValueError("unsupported unary op")
        return op(_eval_node(node.operand, values))
    if isinstance(node, ast.Call):
        if not isinstance(node.func, ast.Name) or node.func.id not in SAFE_FUNCS:
            raise ValueError("unsupported function call")
        if node.keywords:
            raise ValueError("keyword arguments not allowed")
        return SAFE_FUNCS[node.func.id](*[_eval_node(a, values) for a in node.args])
    raise ValueError("unsupported expression node: %s" % type(node).__name__)


def safe_eval(expr, values):
    tree = ast.parse(expr, mode="eval")
    return _eval_node(tree.body, values)


# ---- subcommands -----------------------------------------------------------
def find_xml_files(root):
    out = []
    if not os.path.isdir(root):
        return out
    for dirpath, _dirnames, filenames in os.walk(root):
        for name in sorted(filenames):
            if name.lower().endswith(".xml"):
                out.append(os.path.join(dirpath, name))
    return out


def write_json(path, obj):
    with open(path, "w", encoding="utf-8") as fh:
        json.dump(obj, fh, ensure_ascii=False, indent=2, sort_keys=True)
        fh.write("\n")


def cmd_parse(args):
    os.makedirs(args.output, exist_ok=True)
    xml_files = find_xml_files(args.input)
    formulas = []
    symbols = []
    errors = []
    for path in xml_files:
        rel = os.path.relpath(path, args.input).replace("\\", "/")
        root, status, math_nodes = parse_file(path)
        if status != "ok":
            errors.append({"file": rel, "error": status})
            continue
        for i, (math_elem, enclosing_id) in enumerate(math_nodes):
            source_id = enclosing_id or "%s#math%d" % (rel, i + 1)
            latex = mathml_to_latex(math_elem).strip()
            problems = validate_structure(math_elem)
            syms = extract_symbols(math_elem, source_id)
            formulas.append({
                "source_id": source_id,
                "file": rel,
                "latex": latex,
                "structure": structure_tree(math_elem),
                "validation": {"problems": problems, "balanced": not problems},
                "symbol_count": len(syms),
            })
            symbols.extend(syms)

    formula_model = {
        "schema": "formula-model/1.0",
        "created_at": now_iso(),
        "formula_count": len(formulas),
        "formulas": formulas,
        "errors": errors,
    }
    symbol_table = {
        "schema": "symbol-table/1.0",
        "created_at": now_iso(),
        "symbols": dedup_symbols(symbols),
        "legend": {
            "provenance": "source(原文定义) | context(上下文推断) | common(常识补充)",
            "fill_rule": "definition/unit/range 由 Agent 依据原文回填，并附 locator+quote；后两类不得伪装成原文定义",
        },
    }
    verification_model = {"schema": "verification-model/1.0", "created_at": now_iso(), "records": []}

    write_json(os.path.join(args.output, "formula_model.json"), formula_model)
    write_json(os.path.join(args.output, "symbol_table.json"), symbol_table)
    write_json(os.path.join(args.output, "verification_model.json"), verification_model)

    if args.merge_result:
        merge_into_result(args.output, formulas, symbols)
    print("parse ok: files=%d formulas=%d symbols=%d errors=%d"
          % (len(xml_files), len(formulas), len(symbol_table["symbols"]), len(errors)))
    return 0


def cmd_verify(args):
    os.makedirs(args.output, exist_ok=True)
    if args.spec:
        with open(args.spec, "r", encoding="utf-8") as fh:
            spec = json.load(fh)
    else:
        if args.expr is None:
            print("verify: need --spec or --expr", file=sys.stderr)
            return 2
        spec = {
            "formula_id": args.formula_id or "manual",
            "expression": args.expr,
            "values": json.loads(args.values) if args.values else {},
            "expected": args.expected,
        }
    expr = spec.get("expression")
    values = spec.get("values") or {}
    expected = spec.get("expected")
    formula_id = spec.get("formula_id", "manual")
    note = spec.get("note", "")

    try:
        actual = safe_eval(expr, values)
    except (ValueError, ZeroDivisionError, OverflowError) as exc:
        record = {
            "formula_id": formula_id, "expression": expr, "values": values,
            "expected": expected, "actual": None, "match": False,
            "error_type": "evaluation_error", "error": str(exc), "note": note, "t": now_iso(),
        }
    else:
        match = False
        abs_error = rel_error = None
        error_type = "no_expected"
        if expected is not None:
            try:
                exp_f = float(expected)
                abs_error = abs(actual - exp_f)
                rel_error = abs_error / (abs(exp_f) or 1.0)
                tolerance = float(spec.get("tolerance", 1e-9))
                match = abs_error <= tolerance
                error_type = None if match else "mismatch"
            except (TypeError, ValueError, OverflowError):
                error_type = "mismatch"
        record = {
            "formula_id": formula_id, "expression": expr, "values": values,
            "expected": expected, "actual": actual, "match": match,
            "abs_error": abs_error, "rel_error": rel_error, "error_type": error_type,
            "note": note, "t": now_iso(),
        }

    vm_path = os.path.join(args.output, "verification_model.json")
    vm = {"schema": "verification-model/1.0", "created_at": now_iso(), "records": []}
    if os.path.isfile(vm_path):
        try:
            with open(vm_path, "r", encoding="utf-8") as fh:
                vm = json.load(fh)
        except (ValueError, OSError):
            pass
    vm.setdefault("records", []).append(record)
    write_json(vm_path, vm)
    print("verify ok: %s match=%s actual=%s expected=%s"
          % (formula_id, record["match"], record["actual"], record["expected"]))
    return 0 if record["match"] else 1


def merge_into_result(outdir, formulas, symbols):
    result_path = os.path.join(outdir, "result.json")
    if not os.path.isfile(result_path):
        return
    try:
        with open(result_path, "r", encoding="utf-8") as fh:
            result = json.load(fh)
    except (ValueError, OSError):
        return
    result["formulas"] = [f["latex"] for f in formulas]
    result["variables"] = [
        {"symbol": s["symbol"], "latex": s["latex"], "role": s["role"],
         "locator": s["locator"], "definition": None, "unit": None,
         "range": None, "provenance": None}
        for s in symbols
    ]
    result["artifacts"] = result.get("artifacts") or {}
    result["artifacts"].update({
        "formula_model": "formula_model.json",
        "symbol_table": "symbol_table.json",
        "verification_model": "verification_model.json",
    })
    result["change_log"] = result.get("change_log") or []
    result["change_log"].append({
        "t": now_iso(), "step": "formula_parse",
        "detail": "extracted %d formulas, %d symbols" % (len(formulas), len(symbols)),
    })
    write_json(result_path, result)


def main(argv=None):
    ap = argparse.ArgumentParser(description="MathML formula parsing and numeric verification.")
    sub = ap.add_subparsers(dest="cmd")

    p_parse = sub.add_parser("parse", help="extract MathML formulas from XML")
    p_parse.add_argument("--input", default=DEFAULT_INPUT)
    p_parse.add_argument("--output", default=DEFAULT_OUTPUT)
    p_parse.add_argument("--merge-result", action="store_true",
                         help="fold formulas/symbols into result.json")

    p_verify = sub.add_parser("verify", help="safe numeric substitution check")
    p_verify.add_argument("--output", default=DEFAULT_OUTPUT)
    p_verify.add_argument("--spec", help="JSON spec: expression/values/expected/tolerance")
    p_verify.add_argument("--expr", help="arithmetic expression (stdlib-safe subset)")
    p_verify.add_argument("--values", help="JSON object of variable values")
    p_verify.add_argument("--expected", type=float, help="expected numeric value")
    p_verify.add_argument("--formula-id", help="formula identifier label")

    args = ap.parse_args(argv)
    if args.cmd == "parse":
        return cmd_parse(args)
    if args.cmd == "verify":
        return cmd_verify(args)
    ap.print_help()
    return 0


if __name__ == "__main__":
    sys.exit(main())
