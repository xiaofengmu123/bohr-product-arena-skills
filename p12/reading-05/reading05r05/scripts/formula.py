#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""formula.py — MathML→LaTeX 转换、符号提取、结构输出与 LaTeX lint（仅标准库）。

子命令：
  extract --input DIR --output DIR --work DIR
        从 XML/HTML 提取 MathML `math` 与 `tex-math` 节点，还原 LaTeX 与符号候选，
        产出 structure.json / formulas.md / full_text.md。PDF 仅记录提示，交由
        Harness 的 pdf-text-tool / ocr-tool 处理。
  convert FILE
        把单个含 MathML 的 XML/HTML 文件中的全部公式转成 LaTeX 打印到 stdout。
  vars LATEX_OR_FILE
        提取 LaTeX 字符串中的符号 token（希腊字母、拉丁单字母、mathrm 多字符名）。
  lint LATEX_OR_FILE [--against OTHER]
        检查 LaTeX 括号平衡、\\begin/\\end 配对；--against 时对比两串符号多重集。

原则：确定性、无随机、无第三方依赖；MathML 逐节点还原，保留 source ID 作证据 locator。
"""
import argparse
import datetime
import json
import os
import re
import sys
from xml.etree import ElementTree as ET

DEFAULT_INPUT = "/input"
DEFAULT_OUTPUT = "/app/output"
DEFAULT_WORK = "/app/work"
MAX_FILE_BYTES = 8 * 1024 * 1024
MAX_RAW = 4000  # structure.json 中保留的逐字 MathML 长度上限

# ---------------------------------------------------------------------------
# 字符映射
# ---------------------------------------------------------------------------
GREEK = {
    "α": "\\alpha", "β": "\\beta", "γ": "\\gamma", "δ": "\\delta",
    "ε": "\\varepsilon", "ϵ": "\\epsilon", "ζ": "\\zeta", "η": "\\eta",
    "θ": "\\theta", "ϑ": "\\vartheta", "ι": "\\iota", "κ": "\\kappa",
    "λ": "\\lambda", "μ": "\\mu", "ν": "\\nu", "ξ": "\\xi",
    "π": "\\pi", "ϖ": "\\varpi", "ρ": "\\rho", "ϱ": "\\varrho",
    "σ": "\\sigma", "ς": "\\varsigma", "τ": "\\tau", "υ": "\\upsilon",
    "φ": "\\varphi", "ϕ": "\\phi", "χ": "\\chi", "ψ": "\\psi", "ω": "\\omega",
    "Γ": "\\Gamma", "Δ": "\\Delta", "Θ": "\\Theta", "Λ": "\\Lambda",
    "Ξ": "\\Xi", "Π": "\\Pi", "Σ": "\\Sigma", "Υ": "\\Upsilon",
    "Φ": "\\Phi", "Ψ": "\\Psi", "Ω": "\\Omega",
}
GREEK_REV = {v: k for k, v in GREEK.items()}

OPERATORS = {
    "≤": "\\leq", "≥": "\\geq", "≠": "\\neq", "≈": "\\approx",
    "×": "\\times", "·": "\\cdot", "±": "\\pm", "∓": "\\mp",
    "→": "\\rightarrow", "←": "\\leftarrow", "↔": "\\leftrightarrow",
    "⇒": "\\Rightarrow", "⇐": "\\Leftarrow", "⇔": "\\Leftrightarrow",
    "∞": "\\infty", "∂": "\\partial", "∇": "\\nabla", "∑": "\\sum",
    "∏": "\\prod", "∫": "\\int", "∬": "\\iint", "∭": "\\iiint",
    "∈": "\\in", "∉": "\\notin", "⊂": "\\subset", "⊃": "\\supset",
    "⊆": "\\subseteq", "⊇": "\\supseteq", "∪": "\\cup", "∩": "\\cap",
    "∀": "\\forall", "∃": "\\exists", "∝": "\\propto", "∼": "\\sim",
    "≃": "\\simeq", "≅": "\\cong", "≡": "\\equiv", "∥": "\\parallel",
    "⊥": "\\perp", "∠": "\\angle", "∘": "\\circ", "⊕": "\\oplus",
    "⊗": "\\otimes", "∅": "\\emptyset", "−": "-", "∣": "\\mid",
    "ℏ": "\\hbar", "ℓ": "\\ell", "ℝ": "\\mathbb{R}", "ℤ": "\\mathbb{Z}",
    "ℕ": "\\mathbb{N}", "ℂ": "\\mathbb{C}", "ℚ": "\\mathbb{Q}",
    "⟨": "\\langle", "⟩": "\\rangle", "≪": "\\ll", "≫": "\\gg",
    "∴": "\\therefore", "∵": "\\because", "÷": "\\div", "∗": "*",
    "⋆": "\\star", "…": "\\ldots", "⋯": "\\cdots", "⋮": "\\vdots",
    "⋱": "\\ddots", "⋅": "\\cdot", "⊤": "\\top", "⊥": "\\bot",
    "⊗": "\\otimes", "⊙": "\\odot", "†": "^{\\dagger}",
}
FUNCTIONS = {
    "sin", "cos", "tan", "cot", "sec", "csc", "sinh", "cosh", "tanh",
    "log", "ln", "exp", "lim", "min", "max", "sup", "inf", "det", "gcd",
    "arg", "Re", "Im", "Pr", "dim", "ker", "rank", "tr",
}
ACCENTS = {
    "¯": "\\overline", "\u203e": "\\overline", "\u0304": "\\overline",
    "\u0305": "\\overline", "\u0332": "\\underline", "˙": "\\dot",
    "¨": "\\ddot", "^": "\\hat", "~": "\\tilde", "\u0302": "\\hat",
    "\u0303": "\\tilde", "→": "\\overrightarrow", "←": "\\overleftarrow",
    "\u20d7": "\\vec", "⏞": "\\overbrace", "⏟": "\\underbrace",
}
FENCE = {
    "(": "(", ")": ")", "[": "[", "]": "]", "{": "\\{", "}": "\\}",
    "|": "|", "‖": "\\|", "⌈": "\\lceil", "⌉": "\\rceil",
    "⌊": "\\lfloor", "⌋": "\\rfloor", "⟨": "\\langle", "⟩": "\\rangle",
}
# 结构/算子命令，符号提取时排除
STRUCTURAL = {
    "frac", "sqrt", "text", "mathrm", "operatorname", "left", "right",
    "begin", "end", "cdot", "times", "div", "leq", "geq", "neq", "approx",
    "ldots", "cdots", "vdots", "ddots", "sum", "int", "prod", "partial",
    "nabla", "infty", "to", "rightarrow", "leftarrow", "Rightarrow",
    "in", "notin", "subset", "subseteq", "supset", "supseteq", "cup",
    "cap", "forall", "exists", "propto", "sim", "simeq", "cong", "equiv",
    "parallel", "perp", "bot", "top", "angle", "circ", "pm", "mp",
    "lim", "sin", "cos", "tan", "cot", "sec", "csc", "sinh", "cosh",
    "tanh", "log", "ln", "exp", "min", "max", "sup", "inf", "det", "gcd",
    "arg", "overset", "underset", "underbrace", "overbrace", "overline",
    "underline", "vec", "prime", "hbar", "ell", "therefore", "because",
    "oplus", "otimes", "odot", "star", "mid", "langle", "rangle", "ll",
    "gg", "begin", "end", "limits", "nolimits", "quad", "qquad", "dfrac",
    "tfrac", "operatorname", "text", "displaystyle", "rm", "it", "bf",
}

ID_ATTRS = ("id", "xml:id", "xrid", "rid", "source", "source-id",
            "source_id", "refid", "ref-id", "alt", "key")


# ---------------------------------------------------------------------------
# 基础工具
# ---------------------------------------------------------------------------
def _local(tag):
    return tag.rsplit("}", 1)[-1] if isinstance(tag, str) and "}" in tag else tag


def _now():
    return datetime.datetime.now(datetime.timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")


def _needs_braces(s):
    s = (s or "").strip()
    if not s:
        return True
    if re.fullmatch(r"\\[a-zA-Z]+", s):
        return False
    if len(s) == 1:
        return False
    return True


def _sup(base, exp):
    b = "{" + base + "}" if _needs_braces(base) else base
    return b + "^{" + exp + "}"


def _sub(base, sub):
    b = "{" + base + "}" if _needs_braces(base) else base
    return b + "_{" + sub + "}"


def _escape_text(t):
    return (t or "").replace("\\", "\\textbackslash{}").replace("_", "\\_")


def _child_local_text(elem, name):
    for c in elem:
        if _local(c.tag) == name and (c.text or "").strip():
            return (c.text or "").strip()
    return None


# ---------------------------------------------------------------------------
# MathML → LaTeX
# ---------------------------------------------------------------------------
def _conv_mi(elem):
    t = (elem.text or "").strip()
    if not t:
        return ""
    if len(t) == 1 and t in GREEK:
        return GREEK[t]
    if t in FUNCTIONS:
        return "\\" + t
    if len(t) == 1:
        return OPERATORS.get(t, t)
    if re.fullmatch(r"[a-zA-Z]+", t):
        return "\\mathrm{" + t + "}"
    return "\\mathrm{" + _escape_text(t) + "}"


def _conv_mo(elem):
    t = (elem.text or "").strip()
    if not t:
        return ""
    if t in OPERATORS:
        return OPERATORS[t]
    if t in FUNCTIONS:
        return "\\" + t
    if len(t) > 1 and re.fullmatch(r"[a-zA-Z]+", t):
        return "\\operatorname{" + t + "}"
    return t


def _conv_node(elem):
    if elem is None:
        return ""
    tag = _local(elem.tag)
    kids = list(elem)
    if tag == "mi":
        return _conv_mi(elem)
    if tag == "mn":
        return (elem.text or "").strip()
    if tag == "mo":
        return _conv_mo(elem)
    if tag == "mtext":
        return "\\text{" + _escape_text(elem.text or "") + "}"
    if tag == "mrow":
        return "".join(_conv_node(k) for k in kids)
    if tag == "mfrac":
        num = _conv_node(kids[0]) if len(kids) > 0 else ""
        den = _conv_node(kids[1]) if len(kids) > 1 else ""
        return "\\frac{" + num + "}{" + den + "}"
    if tag == "msup":
        b = _conv_node(kids[0]) if len(kids) > 0 else ""
        e = _conv_node(kids[1]) if len(kids) > 1 else ""
        return _sup(b, e)
    if tag == "msub":
        b = _conv_node(kids[0]) if len(kids) > 0 else ""
        s = _conv_node(kids[1]) if len(kids) > 1 else ""
        return _sub(b, s)
    if tag == "msubsup":
        b = _conv_node(kids[0]) if len(kids) > 0 else ""
        s = _conv_node(kids[1]) if len(kids) > 1 else ""
        p = _conv_node(kids[2]) if len(kids) > 2 else ""
        return _sup(_sub(b, s), p)
    if tag == "msqrt":
        return "\\sqrt{" + "".join(_conv_node(k) for k in kids) + "}"
    if tag == "mroot":
        body = _conv_node(kids[0]) if len(kids) > 0 else ""
        idx = _conv_node(kids[1]) if len(kids) > 1 else ""
        return "\\sqrt[" + idx + "]{" + body + "}"
    if tag == "mover":
        base = _conv_node(kids[0]) if len(kids) > 0 else ""
        over_raw = (kids[1].text or "").strip() if len(kids) > 1 else ""
        if over_raw in ACCENTS:
            return ACCENTS[over_raw] + "{" + base + "}"
        over = _conv_node(kids[1]) if len(kids) > 1 else ""
        return "\\overset{" + over + "}{" + base + "}"
    if tag == "munder":
        base_raw = (kids[0].text or "").strip() if len(kids) > 0 else ""
        if base_raw in FUNCTIONS:
            under = _conv_node(kids[1]) if len(kids) > 1 else ""
            return "\\" + base_raw + "_{" + under + "}"
        base = _conv_node(kids[0]) if len(kids) > 0 else ""
        under = _conv_node(kids[1]) if len(kids) > 1 else ""
        return "\\underset{" + under + "}{" + base + "}"
    if tag == "munderover":
        base = _conv_node(kids[0]) if len(kids) > 0 else ""
        under = _conv_node(kids[1]) if len(kids) > 1 else ""
        over = _conv_node(kids[2]) if len(kids) > 2 else ""
        return "\\overset{" + over + "}{\\underset{" + under + "}{" + base + "}}"
    if tag == "mfenced":
        open_c = FENCE.get(elem.get("open", "("), "(")
        close_c = FENCE.get(elem.get("close", ")"), ")")
        inner = "".join(_conv_node(k) for k in kids)
        return "\\left" + open_c + inner + "\\right" + close_c
    if tag == "mtable":
        return _conv_matrix(elem)
    if tag in ("mtr", "mlabeledtr", "mtd"):
        return "".join(_conv_node(k) for k in kids)
    if tag in ("mstyle", "mpadded", "mphantom", "menclose", "merror",
               "mprescripts", "none"):
        return "".join(_conv_node(k) for k in kids)
    if tag == "mspace":
        return "\\;"
    if tag == "semantics":
        return "".join(_conv_node(k) for k in kids)
    if tag in ("annotation", "annotation-xml"):
        return (elem.text or "").strip()
    # 未知节点：按文档序拼接文本与子节点
    out = [elem.text or ""]
    for k in kids:
        out.append(_conv_node(k))
        out.append(k.tail or "")
    return "".join(out)


def _conv_matrix(elem):
    rows = []
    for tr in elem:
        if _local(tr.tag) in ("mtr", "mlabeledtr"):
            cells = []
            for td in tr:
                if _local(td.tag) in ("mtd", "mtr", "mlabeledtr"):
                    cells.append(_conv_node(td))
            if cells:
                rows.append(cells)
    if not rows:
        return ""
    body = " \\\\ ".join(" & ".join(r) for r in rows)
    open_c = elem.get("open")
    close_c = elem.get("close")
    env = "matrix"
    if open_c in ("[",) or close_c in ("]",):
        env = "bmatrix"
    elif open_c in ("{",) or close_c in ("}",):
        env = "Bmatrix"
    elif open_c in ("|",) or close_c in ("|",):
        env = "vmatrix"
    elif open_c in ("‖",) or close_c in ("‖",):
        env = "Vmatrix"
    return "\\begin{" + env + "}" + body + "\\end{" + env + "}"


def mathml_to_latex(elem):
    """把 MathML 元素转成 LaTeX；优先取内嵌 TeX annotation。"""
    for ann in elem.iter():
        if _local(ann.tag) == "annotation":
            enc = (ann.get("encoding") or "").lower()
            if enc in ("application/x-tex", "text/tex", "latex",
                       "application/x-latex", "tex"):
                txt = (ann.text or "").strip()
                if txt:
                    return txt
    return _conv_node(elem)


def latex_vars(latex):
    """提取符号 token：希腊命令、mathbb/mathcal/mathbf 字母、单字母、mathrm 名。

    返回去重后的符号列表（保序），含 display 名。启发式：供 Agent 生成变量表，
    不替代语义判断。
    """
    out = []
    seen = set()
    # 1) \mathrm{...} / \text{...} 内多字符名
    for m in re.finditer(r"\\(mathrm|text|operatorname)\{([^{}]+)\}", latex):
        name = m.group(2).strip()
        if name and re.fullmatch(r"[a-zA-Z]+", name):
            key = "m:" + name
            if key not in seen:
                seen.add(key)
                out.append({"latex": m.group(0), "display": name,
                            "kind": "named"})
    # 2) \mathbb{...} / \mathcal{...} / \mathbf{...}
    for m in re.finditer(r"\\(mathbb|mathcal|mathbf|mathit|mathrm)\{([^{}])\}", latex):
        ch = m.group(2)
        key = m.group(1) + ":" + ch
        if key not in seen:
            seen.add(key)
            out.append({"latex": m.group(0), "display": ch,
                        "kind": "styled-letter"})
    # 3) 希腊命令
    for m in re.finditer(r"\\([a-zA-Z]+)", latex):
        cmd = "\\" + m.group(1)
        if cmd in GREEK_REV and cmd not in STRUCTURAL:
            key = cmd
            if key not in seen:
                seen.add(key)
                out.append({"latex": cmd, "display": GREEK_REV[cmd],
                            "kind": "greek"})
    # 4) 单字母（排除命令名内部的字母；保留命令参数花括号里的字母）
    stripped = re.sub(r"\\(?:text|mathrm|operatorname|mathbb|mathcal|mathbf)"
                      r"\{[^{}]*\}", " ", latex)
    stripped = re.sub(r"\\[a-zA-Z]+", " ", stripped)
    for ch in re.findall(r"[A-Za-z]", stripped):
        key = "l:" + ch
        if key not in seen:
            seen.add(key)
            out.append({"latex": ch, "display": ch, "kind": "latin"})
    return out


# ---------------------------------------------------------------------------
# 提取：XML/HTML → structure.json / formulas.md / full_text.md
# ---------------------------------------------------------------------------
def _source_id(elem):
    for attr in ID_ATTRS:
        v = elem.get(attr)
        if v:
            return v
    for k, v in elem.attrib.items():
        if _local(k) == "id" and v:
            return v
    return None


def collect_math(root):
    """返回 [(elem, path, tag, label, source_id)]。path 为紧凑元素路径。"""
    found = []

    def rec(elem, path, label):
        tag = _local(elem.tag)
        if tag == "disp-formula":
            lab = _child_local_text(elem, "label")
            if lab is not None:
                label = lab
        if tag in ("math", "tex-math"):
            found.append((elem, path, tag, label, _source_id(elem)))
            return
        seen = {}
        for child in list(elem):
            ctag = _local(child.tag)
            seen[ctag] = seen.get(ctag, 0) + 1
            rec(child, "%s/%s[%d]" % (path, ctag, seen[ctag]), label)

    rec(root, "", None)
    return found


def _text_linear(root):
    """按文档序生成带公式占位符的线性文本，供变量定义检索。"""
    out = []

    def walk(elem):
        tag = _local(elem.tag)
        if tag == "math":
            out.append("[[EQ: " + mathml_to_latex(elem) + "]]")
            return
        if tag == "tex-math":
            out.append("[[EQ: " + (elem.text or "").strip() + "]]")
            return
        if elem.text and elem.text.strip():
            out.append(elem.text)
        for child in elem:
            walk(child)
            if child.tail and child.tail.strip():
                out.append(child.tail)
        if tag in ("p", "title", "caption", "abstract", "td", "th", "li",
                   "sec", "disp-formula", "label"):
            out.append("\n")

    walk(root)
    text = "".join(out)
    text = re.sub(r"[ \t]+", " ", text)
    text = re.sub(r"\n[ \t]*\n+", "\n\n", text)
    return text.strip()


def _parse_xml(path):
    try:
        size = os.stat(path).st_size
    except OSError:
        return None, "stat_failed"
    if size > MAX_FILE_BYTES:
        return None, "too_large"
    try:
        return ET.parse(path), None
    except (ET.ParseError, OSError, ValueError) as exc:
        return None, "parse_error:%s" % exc


def _scan_materials(input_dir):
    """发现 XML/HTML/PDF 材料，返回分类记录。"""
    items = []
    if not os.path.isdir(input_dir):
        return items
    for cur, _dirs, names in os.walk(input_dir):
        for n in sorted(names):
            full = os.path.join(cur, n)
            ext = os.path.splitext(n)[1].lower()
            kind = None
            if ext in (".xml",):
                kind = "xml"
            elif ext in (".html", ".htm", ".xhtml"):
                kind = "html"
            else:
                try:
                    with open(full, "rb") as fh:
                        head = fh.read(8)
                    if head.startswith(b"%PDF-"):
                        kind = "pdf"
                except OSError:
                    continue
            if kind:
                items.append({"name": n, "path": full,
                              "relpath": os.path.relpath(full, input_dir),
                              "kind": kind})
    return items


def cmd_extract(args):
    os.makedirs(args.output, exist_ok=True)
    os.makedirs(args.work, exist_ok=True)
    materials = _scan_materials(args.input)
    xmls = [m for m in materials if m["kind"] in ("xml", "html")]
    pdfs = [m for m in materials if m["kind"] == "pdf"]

    formulas = []
    full_texts = []
    notes = []
    degradations = []

    for m in xmls:
        tree, err = _parse_xml(m["path"])
        if err:
            degradations.append({"file": m["relpath"], "error": err})
            continue
        root = tree.getroot()
        found = collect_math(root)
        for i, (elem, path, tag, label, sid) in enumerate(found, 1):
            latex = mathml_to_latex(elem)
            locator = ("%s#%s" % (m["relpath"], sid)) if sid \
                else (("%s:%s" % (m["relpath"], path)) if path
                      else m["relpath"])
            raw = ET.tostring(elem, encoding="unicode")
            formulas.append({
                "id": sid or ("f%d" % len(formulas)),
                "locator": locator,
                "file": m["relpath"],
                "display": tag == "math" and (
                    elem.get("display") not in (None, "inline")),
                "label": label,
                "source_id": sid,
                "element": tag,
                "latex": latex,
                "raw_mathml": raw[:MAX_RAW],
                "symbols": latex_vars(latex),
            })
        full_texts.append({
            "file": m["relpath"],
            "text": _text_linear(root),
        })

    if not xmls and not pdfs:
        notes.append("no xml/html/pdf material found under input")

    structure = {
        "generated_at": _now(),
        "materials": [{"name": m["name"], "relpath": m["relpath"],
                       "kind": m["kind"]} for m in materials],
        "formula_count": len(formulas),
        "formulas": formulas,
        "pdf_hint": [{"file": p["relpath"],
                      "note": "PDF: use pdf-text-tool; scanned pages -> "
                              "pdf-render-tool + ocr-tool; mark source=ocr"}
                     for p in pdfs],
        "notes": notes,
    }
    _write_json(os.path.join(args.output, "structure.json"), structure)
    _write_json(os.path.join(args.work, "extraction.json"),
                {"generated_at": _now(), "formula_count": len(formulas),
                 "degradations": degradations, "notes": notes})

    with open(os.path.join(args.output, "formulas.md"), "w",
              encoding="utf-8") as fh:
        fh.write("# 公式清单（按发现顺序）\n\n")
        if not formulas:
            fh.write("未发现 MathML/tex-math 公式节点。\n")
        for i, f in enumerate(formulas, 1):
            fh.write("## %d. %s\n\n" % (i, f["label"] or f["id"]))
            fh.write("- locator: `%s`\n" % f["locator"])
            fh.write("- element: `%s`; display: %s\n" % (f["element"],
                                                         f["display"]))
            fh.write("\n```latex\n%s\n```\n\n" % f["latex"])
            if f["symbols"]:
                syms = ", ".join(s["display"] or s["latex"]
                                 for s in f["symbols"])
                fh.write("- 符号候选: %s\n\n" % syms)

    with open(os.path.join(args.output, "full_text.md"), "w",
              encoding="utf-8") as fh:
        fh.write("# 材料线性文本（公式以 [[EQ: ...]] 占位）\n\n")
        for ft in full_texts:
            fh.write("## %s\n\n%s\n\n" % (ft["file"], ft["text"]))

    print("formula extract: materials=%d xml=%d pdf=%d formulas=%d degradations=%d"
          % (len(materials), len(xmls), len(pdfs), len(formulas),
             len(degradations)))
    for d in degradations:
        print("  degrade: %s -> %s" % (d["file"], d["error"]), file=sys.stderr)
    return 0


# ---------------------------------------------------------------------------
# convert / vars / lint
# ---------------------------------------------------------------------------
def _read_latex_arg(arg):
    """arg 为文件路径则读文件，否则当作 LaTeX 字符串。"""
    if os.path.isfile(arg):
        with open(arg, "r", encoding="utf-8", errors="replace") as fh:
            return fh.read()
    return arg


def cmd_convert(args):
    tree, err = _parse_xml(args.file)
    if err:
        print("convert: %s" % err, file=sys.stderr)
        return 1
    found = collect_math(tree.getroot())
    if not found:
        print("convert: no math/tex-math nodes found", file=sys.stderr)
        return 0
    for i, (elem, path, tag, label, sid) in enumerate(found, 1):
        latex = mathml_to_latex(elem)
        print("EQ%d [%s] %s" % (i, label or sid or path.lstrip("/"),
                                latex))
    return 0


def _check_braces(s):
    stack = []
    pairs = {"}": "{", ")": "(", "]": "["}
    errs = []
    for i, ch in enumerate(s):
        if ch in "{([":
            stack.append((ch, i))
        elif ch in "})]":
            if not stack or stack[-1][0] != pairs[ch]:
                errs.append("mismatched %r at char %d" % (ch, i))
            else:
                stack.pop()
    for ch, i in stack:
        errs.append("unclosed %r at char %d" % (ch, i))
    return errs


def _check_envs(s):
    begins = re.findall(r"\\begin\{([^{}]+)\}", s)
    ends = re.findall(r"\\end\{([^{}]+)\}", s)
    errs = []
    for b in begins:
        if b not in ends:
            errs.append("\\begin{%s} without \\end" % b)
    for e in ends:
        if e not in begins:
            errs.append("\\end{%s} without \\begin" % e)
    return errs


def _symbol_multiset(latex):
    ms = {}
    for sym in latex_vars(latex):
        key = sym["display"]
        ms[key] = ms.get(key, 0) + 1
    return ms


def cmd_lint(args):
    latex = _read_latex_arg(args.latex)
    errs = _check_braces(latex) + _check_envs(latex)
    for e in errs:
        print("  [ERR] %s" % e)
    if not errs:
        print("lint: braces/envs OK (%d chars)" % len(latex))
    if args.against:
        other = _read_latex_arg(args.against)
        a = _symbol_multiset(latex)
        b = _symbol_multiset(other)
        only_a = {k: a[k] - b.get(k, 0) for k in a if a[k] > b.get(k, 0)}
        only_b = {k: b[k] - a.get(k, 0) for k in b if b[k] > a.get(k, 0)}
        if only_a or only_b:
            print("lint: symbol-set mismatch")
            if only_a:
                print("  only in left : %s" % only_a)
            if only_b:
                print("  only in right: %s" % only_b)
            return 1
        print("lint: symbol multisets match")
    return 1 if errs else 0


def cmd_vars(args):
    latex = _read_latex_arg(args.latex)
    syms = latex_vars(latex)
    for s in syms:
        print("%-12s %-8s %s" % (s["latex"], s["display"], s["kind"]))
    print("vars: %d distinct symbol token(s)" % len(syms))
    return 0


def _write_json(path, obj):
    tmp = path + ".tmp"
    with open(tmp, "w", encoding="utf-8") as fh:
        json.dump(obj, fh, ensure_ascii=False, indent=2)
        fh.write("\n")
    os.replace(tmp, path)


def main(argv=None):
    ap = argparse.ArgumentParser(
        description="MathML→LaTeX 转换、符号提取与结构输出（仅标准库）")
    sub = ap.add_subparsers(dest="cmd", required=True)

    p = sub.add_parser("extract", help="从 XML/HTML 提取公式结构与全文")
    p.add_argument("--input", default=DEFAULT_INPUT)
    p.add_argument("--output", default=DEFAULT_OUTPUT)
    p.add_argument("--work", default=DEFAULT_WORK)
    p.set_defaults(func=cmd_extract)

    p = sub.add_parser("convert", help="单文件 MathML→LaTeX 打印到 stdout")
    p.add_argument("file")
    p.set_defaults(func=cmd_convert)

    p = sub.add_parser("vars", help="提取 LaTeX 字符串中的符号 token")
    p.add_argument("latex")
    p.set_defaults(func=cmd_vars)

    p = sub.add_parser("lint", help="检查 LaTeX 括号/环境/符号一致性")
    p.add_argument("latex")
    p.add_argument("--against", help="对比另一串 LaTeX 的符号多重集")
    p.set_defaults(func=cmd_lint)

    args = ap.parse_args(argv)
    return args.func(args)


if __name__ == "__main__":
    sys.exit(main())
