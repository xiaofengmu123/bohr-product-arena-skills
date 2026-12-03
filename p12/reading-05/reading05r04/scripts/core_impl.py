#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""core_impl.py — sci-formula-reasoning 的共享实现（纯 Python 标准库）。

本模块只做确定性的、可复核的机械转换，不做科学判断：
- MathML -> LaTeX 的结构化转换（保留分式、上下标、括号层级、希腊字母、单位）。
- 公式变量候选提取。
- PDF 文本块（JSONL）的版面阅读顺序还原。
- 安全的数值表达式求值（仅允许数字运算，供数值核验复算）。
- 输入发现、容错 JSON 读取、原子写盘、时间戳等基础能力。

约定：任何"语义"结论（变量定义、推导是否成立、单位归属）由 Agent 结合原文证据
填写，本模块只保证"认得准"的结构化表达与"算得回"的复算执行。
"""

from __future__ import annotations

import ast
import datetime as _dt
import hashlib
import json
import math
import os
import re
import tempfile
import xml.etree.ElementTree as ET

# ---------------------------------------------------------------------------
# 1. 常量表
# ---------------------------------------------------------------------------

# Unicode 数学字符 -> LaTeX 命令（覆盖科研论文常见字符集）。
UNICODE_TO_LATEX = {
    # 希腊字母（小写）
    "α": r"\alpha", "β": r"\beta", "γ": r"\gamma", "δ": r"\delta",
    "ε": r"\varepsilon", "ζ": r"\zeta", "η": r"\eta", "θ": r"\theta",
    "ι": r"\iota", "κ": r"\kappa", "λ": r"\lambda", "μ": r"\mu",
    "ν": r"\nu", "ξ": r"\xi", "ο": r"\omicron", "π": r"\pi",
    "ρ": r"\rho", "ς": r"\varsigma", "σ": r"\sigma", "τ": r"\tau",
    "υ": r"\upsilon", "φ": r"\varphi", "χ": r"\chi", "ψ": r"\psi",
    "ω": r"\omega",
    # 希腊字母（大写）
    "Γ": r"\Gamma", "Δ": r"\Delta", "Θ": r"\Theta", "Λ": r"\Lambda",
    "Ξ": r"\Xi", "Π": r"\Pi", "Σ": r"\Sigma", "Υ": r"\Upsilon",
    "Φ": r"\Phi", "Ψ": r"\Psi", "Ω": r"\Omega",
    # 运算符与关系
    "∞": r"\infty", "∂": r"\partial", "∇": r"\nabla", "∑": r"\sum",
    "∏": r"\prod", "∐": r"\coprod", "∫": r"\int", "∬": r"\iint",
    "∭": r"\iiint", "∮": r"\oint", "√": r"\sqrt", "±": r"\pm",
    "∓": r"\mp", "×": r"\times", "÷": r"\div", "⋅": r"\cdot",
    "·": r"\cdot", "∗": r"\ast", "∘": r"\circ", "•": r"\bullet",
    "⊕": r"\oplus", "⊗": r"\otimes", "≤": r"\leq", "≥": r"\geq",
    "≠": r"\neq", "≈": r"\approx", "≡": r"\equiv", "≃": r"\simeq",
    "≅": r"\cong", "∼": r"\sim", "≪": r"\ll", "≫": r"\gg",
    "→": r"\rightarrow", "←": r"\leftarrow", "↔": r"\leftrightarrow",
    "⇒": r"\Rightarrow", "⇐": r"\Leftarrow", "⇔": r"\Leftrightarrow",
    "∈": r"\in", "∉": r"\notin", "∋": r"\ni", "⊂": r"\subset",
    "⊃": r"\supset", "⊆": r"\subseteq", "⊇": r"\supseteq",
    "∪": r"\cup", "∩": r"\cap", "∅": r"\emptyset", "∀": r"\forall",
    "∃": r"\exists", "∄": r"\nexists", "∥": r"\parallel",
    "⊥": r"\perp", "∠": r"\angle", "∝": r"\propto", "∧": r"\land",
    "∨": r"\lor", "¬": r"\neg", "…": r"\ldots", "⋯": r"\cdots",
    "⋮": r"\vdots", "⋱": r"\ddots", "′": r"^{\prime}",
    "″": r"^{\prime\prime}", "ℏ": r"\hbar", "ℓ": r"\ell",
    "ℜ": r"\Re", "ℑ": r"\Im", "½": r"\frac{1}{2}",
    "¼": r"\frac{1}{4}", "¾": r"\frac{3}{4}",
    "ª": r"", "º": r"",  # 常见上标指示，转义为空由调用方处理
}

# 多字母函数名：<mi>/<mo> 中出现的函数应转为运算符形式（不斜体）。
FUNCTION_NAMES = {
    "sin": r"\sin", "cos": r"\cos", "tan": r"\tan", "cot": r"\cot",
    "sec": r"\sec", "csc": r"\csc", "arcsin": r"\arcsin",
    "arccos": r"\arccos", "arctan": r"\arctan", "sinh": r"\sinh",
    "cosh": r"\cosh", "tanh": r"\tanh", "coth": r"\coth",
    "log": r"\log", "ln": r"\ln", "lg": r"\lg", "exp": r"\exp",
    "lim": r"\lim", "sup": r"\sup", "inf": r"\inf", "min": r"\min",
    "max": r"\max", "det": r"\det", "dim": r"\dim", "gcd": r"\gcd",
    "mod": r"\mod", "arg": r"\arg", "deg": r"\deg", "ker": r"\ker",
    "Tr": r"\operatorname{Tr}", "Re": r"\operatorname{Re}",
    "Im": r"\operatorname{Im}", "Var": r"\operatorname{Var}",
    "Cov": r"\operatorname{Cov}", "Pr": r"\Pr", "E": r"\mathbb{E}",
}

# 特殊标识符：不按常识自动改写；上下文中"虚数单位 i / 微分 d"是否 upright 由
# 源 MathML 的 mathvariant 属性决定（见 _identifier），缺失时不加猜测。
SPECIAL_IDENTIFIERS = {}

# 上下标中的度数符号。
DEGREE_LATEX = r"^{\circ}"

# 括号映射（<mfenced> 或独立 <mo> 用）。
BRACKET_MAP = {
    "(": r"\left(", ")": r"\right)", "[": r"\left[", "]": r"\right]",
    "{": r"\{", "}": r"\}", "|": r"|", "‖": r"\|",
}

# 图片 / PDF / XML 魔数。
MAGIC_PDF = b"%PDF-"
MAGIC_PNG = b"\x89PNG\r\n\x1a\n"
MAGIC_JPEG = b"\xff\xd8\xff"
MAGIC_GIF87 = b"GIF87a"
MAGIC_GIF89 = b"GIF89a"

# 单文件大小上限（字节），超出跳过并记录。
MAX_FILE_BYTES = 2 * 1024 * 1024

# 结果合法状态。
VALID_STATUSES = ("ok", "partial", "insufficient_evidence", "input_error")

# 证据层级（"讲得清"的分层依据）。
EVIDENCE_TIERS = (
    "source_defined",       # 原文明确定义：有 locator + 逐字 quote
    "context_inferred",     # 上下文推断：记录推断依据与不确定点
    "common_knowledge",     # 常识/标准记号：不冒充原文事实
    "not_reported",         # 未报告：写入 uncertainty.not_reported
)


# ---------------------------------------------------------------------------
# 2. 基础工具
# ---------------------------------------------------------------------------

def now_iso() -> str:
    """返回 UTC ISO8601 时间戳（秒级），确定性可复核。"""
    return _dt.datetime.now(_dt.timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")


def read_json_tolerant(path: str):
    """读取 JSON，容忍 BOM/编码差异；返回 (obj, error)。

    解析失败时返回 (None, 错误字符串)，绝不抛异常。
    """
    try:
        with open(path, "rb") as fh:
            raw = fh.read()
    except OSError as exc:
        return None, "read_error: %s" % exc
    for enc in ("utf-8-sig", "utf-8", "latin-1"):
        try:
            text = raw.decode(enc)
            obj = json.loads(text)
            return obj, None
        except UnicodeDecodeError:
            continue
        except json.JSONDecodeError as exc:
            return None, "json_decode_error: %s" % exc
    return None, "decode_error: no compatible encoding"


def read_text_tolerant(path: str, limit: int = MAX_FILE_BYTES):
    """读取文本（utf-8-sig 优先），返回 (text, error)。"""
    try:
        with open(path, "rb") as fh:
            raw = fh.read(limit + 1)
    except OSError as exc:
        return None, "read_error: %s" % exc
    if len(raw) > limit:
        return None, "file_too_large"
    for enc in ("utf-8-sig", "utf-8", "latin-1"):
        try:
            return raw.decode(enc), None
        except UnicodeDecodeError:
            continue
    return None, "decode_error: no compatible encoding"


def write_json_atomic(path: str, obj) -> str:
    """原子写 JSON：先写临时文件再 rename，避免留下半截产物。

    返回写入的绝对路径；异常向上抛出由调用方降级处理。
    """
    directory = os.path.dirname(os.path.abspath(path))
    os.makedirs(directory, exist_ok=True)
    payload = json.dumps(obj, ensure_ascii=False, indent=2, sort_keys=False)
    fd, tmp = tempfile.mkstemp(prefix=".tmp-", suffix=".json", dir=directory)
    try:
        with os.fdopen(fd, "w", encoding="utf-8") as fh:
            fh.write(payload)
            fh.write("\n")
        os.replace(tmp, path)
    except BaseException:
        try:
            os.unlink(tmp)
        except OSError:
            pass
        raise
    return os.path.abspath(path)


def append_change_log(result: dict, event: str, detail: str) -> None:
    """在 result['change_log'] 追加一条记录（保持确定性）。"""
    log = result.setdefault("change_log", [])
    if not isinstance(log, list):
        log = result["change_log"] = []
    log.append({"ts": now_iso(), "event": event, "detail": detail})
    result.setdefault("runtime", {})["last_update"] = now_iso()


def file_magic(path: str) -> str:
    """返回文件魔数类型标签：pdf/image/xml/text/other/empty。"""
    try:
        with open(path, "rb") as fh:
            head = fh.read(8)
    except OSError:
        return "unreadable"
    if not head:
        return "empty"
    if head.startswith(MAGIC_PDF):
        return "pdf"
    if head.startswith(MAGIC_PNG) or head.startswith(MAGIC_JPEG) or head.startswith(MAGIC_GIF87) or head.startswith(MAGIC_GIF89):
        return "image"
    text = head.decode("latin-1", errors="replace")
    if text.lstrip().startswith("<?xml") or text.lstrip().startswith("<"):
        return "xml"
    if b"\x00" not in head:
        return "text"
    return "binary"


# ---------------------------------------------------------------------------
# 3. 输入发现
# ---------------------------------------------------------------------------

def discover_inputs(input_dir: str):
    """扫描输入目录，返回 dict 清单（不假设固定文件名/键名）。

    返回：{
      "input_dir": ...,
      "case_json": path 或 None,
      "task_md": path 或 None,
      "pdfs": [path...],
      "xmls": [path...],
      "images": [path...],
      "texts": [path...],
      "skipped": [{path, reason}...],
      "errors": [str...],
    }
    """
    manifest = {
        "input_dir": os.path.abspath(input_dir),
        "case_json": None,
        "task_md": None,
        "pdfs": [],
        "xmls": [],
        "images": [],
        "texts": [],
        "skipped": [],
        "errors": [],
    }
    if not os.path.isdir(input_dir):
        manifest["errors"].append("input_dir_missing: %s" % input_dir)
        return manifest
    for root, _dirs, files in os.walk(input_dir):
        for name in sorted(files):
            path = os.path.join(root, name)
            try:
                size = os.path.getsize(path)
            except OSError as exc:
                manifest["errors"].append("stat_error: %s %s" % (path, exc))
                continue
            if size > MAX_FILE_BYTES:
                manifest["skipped"].append({"path": path, "reason": "too_large_%dB" % size})
                continue
            magic = file_magic(path)
            low = name.lower()
            if low == "case.json":
                manifest["case_json"] = path
            elif low == "task.md":
                manifest["task_md"] = path
            elif magic == "pdf":
                manifest["pdfs"].append(path)
            elif magic == "xml":
                manifest["xmls"].append(path)
            elif magic == "image":
                manifest["images"].append(path)
            elif magic == "text":
                manifest["texts"].append(path)
            else:
                manifest["skipped"].append({"path": path, "reason": "unrecognized_magic_%s" % magic})
    return manifest


def local_name(tag: str) -> str:
    """去掉 XML 命名空间前缀，得到本地标签名。"""
    return tag.rsplit("}", 1)[-1]


def iter_elements(root):
    """深度优先遍历（含根），供 MathML 子节点发现。"""
    yield root
    for child in root:
        yield from iter_elements(child)


# ---------------------------------------------------------------------------
# 4. MathML -> LaTeX 转换
# ---------------------------------------------------------------------------

class MathMLConverter:
    """将 presentation MathML 子树转换为结构化 LaTeX。

    保留：分式(mfrac)、上下标(msup/msub/msubsup/munder/mover/munderover)、
    根号(msqrt/mroot)、括号层级(mfenced/mo)、矩阵(mtable)、希腊字母与单位。
    """

    def __init__(self):
        self.warnings: list[str] = []

    # ---- 公开入口 ----
    def convert(self, node) -> str:
        self.warnings = []
        latex = self._convert(node)
        return self._postprocess(latex)

    def extract_variables(self, node) -> list[str]:
        """收集 <mi> 中的候选变量符号（去重、保序），排除函数名。"""
        seen: list[str] = []
        for el in iter_elements(node):
            if local_name(el.tag) != "mi":
                continue
            text = self._normalize_text(el.text)
            if not text:
                continue
            if text in FUNCTION_NAMES or text in SPECIAL_IDENTIFIERS:
                continue
            # 仅收集单字符标识符（变量典型形态）或明确字母串。
            if len(text) == 1 and (text.isalpha() or text in UNICODE_TO_LATEX):
                if text not in seen:
                    seen.append(text)
        return seen

    # ---- 内部 ----
    def _convert(self, node) -> str:
        tag = local_name(node.tag)
        handler = getattr(self, "_h_" + tag, None)
        if handler is not None:
            return handler(node)
        # 未知元素：递归其子节点（尽力保留内容，不静默丢弃）。
        parts = [self._convert(c) for c in node if self._convert(c).strip()]
        return "".join(parts)

    def _children(self, node) -> list:
        return [c for c in node]

    def _normalize_text(self, text) -> str:
        if not text:
            return ""
        return re.sub(r"\s+", " ", text).strip()

    def _h_math(self, node) -> str:
        return "".join(self._convert(c) for c in node)

    def _h_mrow(self, node) -> str:
        return "".join(self._convert(c) for c in node)

    def _h_mstyle(self, node) -> str:
        return "".join(self._convert(c) for c in node)

    def _h_merror(self, node) -> str:
        self.warnings.append("merror element encountered; content kept verbatim")
        return "".join(self._convert(c) for c in node)

    def _h_semantics(self, node) -> str:
        # 优先取 presentation 分支（第一个子元素）。
        for c in node:
            if local_name(c.tag) not in ("annotation", "annotation-xml"):
                return self._convert(c)
        return ""

    def _h_mi(self, node) -> str:
        text = self._normalize_text(node.text)
        variant = node.get("mathvariant")
        return self._identifier(text, variant)

    def _h_mn(self, node) -> str:
        return self._normalize_text(node.text)

    def _h_mo(self, node) -> str:
        text = self._normalize_text(node.text)
        if text in FUNCTION_NAMES:
            return FUNCTION_NAMES[text]
        if text in BRACKET_MAP:
            return BRACKET_MAP[text]
        if text in UNICODE_TO_LATEX:
            return UNICODE_TO_LATEX[text]
        if text in ("+", "-", "=", "<", ">", "/", ":", ";", ","):
            return text
        # 其余运算符按 Unicode 逐字符映射。
        return "".join(UNICODE_TO_LATEX.get(ch, ch) for ch in text)

    def _h_mtext(self, node) -> str:
        text = self._normalize_text(node.text)
        if not text:
            return ""
        return r"\text{" + text.replace("}", r"\}") + "}"

    def _h_ms(self, node) -> str:
        return self._normalize_text(node.text)

    def _h_mspace(self, node) -> str:
        width = node.get("width", "")
        if "quad" in width:
            return r"\quad"
        return r"\,"

    def _h_mfrac(self, node) -> str:
        kids = self._children(node)
        if len(kids) != 2:
            self.warnings.append("mfrac with %d children (expected 2)" % len(kids))
            return "".join(self._convert(c) for c in kids)
        return r"\frac{%s}{%s}" % (self._convert(kids[0]), self._convert(kids[1]))

    def _h_msqrt(self, node) -> str:
        return r"\sqrt{%s}" % "".join(self._convert(c) for c in node)

    def _h_mroot(self, node) -> str:
        kids = self._children(node)
        if len(kids) != 2:
            self.warnings.append("mroot with %d children (expected 2)" % len(kids))
            return r"\sqrt{%s}" % self._convert(kids[0]) if kids else ""
        return r"\sqrt[%s]{%s}" % (self._convert(kids[1]), self._convert(kids[0]))

    def _h_msup(self, node) -> str:
        kids = self._children(node)
        if len(kids) != 2:
            self.warnings.append("msup with %d children" % len(kids))
            return "".join(self._convert(c) for c in kids)
        return r"{%s}^{%s}" % (self._convert(kids[0]), self._convert(kids[1]))

    def _h_msub(self, node) -> str:
        kids = self._children(node)
        if len(kids) != 2:
            self.warnings.append("msub with %d children" % len(kids))
            return "".join(self._convert(c) for c in kids)
        return r"{%s}_{%s}" % (self._convert(kids[0]), self._convert(kids[1]))

    def _h_msubsup(self, node) -> str:
        kids = self._children(node)
        if len(kids) != 3:
            self.warnings.append("msubsup with %d children" % len(kids))
            return "".join(self._convert(c) for c in kids)
        return r"{%s}_{%s}^{%s}" % (self._convert(kids[0]), self._convert(kids[1]), self._convert(kids[2]))

    def _h_mover(self, node) -> str:
        kids = self._children(node)
        if len(kids) != 2:
            return "".join(self._convert(c) for c in kids)
        base = self._convert(kids[0])
        accent = self._normalize_text(kids[1].text or self._convert(kids[1]))
        accent = self._convert(kids[1])
        mapping = {
            "ˆ": r"\hat{%s}", "^": r"\hat{%s}", "¯": r"\bar{%s}",
            "~": r"\tilde{%s}", "→": r"\vec{%s}", "⇒": r"\overrightarrow{%s}",
            "‾": r"\overline{%s}", "_": r"\underline{%s}",
        }
        key = self._normalize_text(kids[1].text) or accent
        for token, template in mapping.items():
            if token in key:
                return template % base
        return r"{%s}^{%s}" % (base, accent)

    def _h_munder(self, node) -> str:
        kids = self._children(node)
        if len(kids) != 2:
            return "".join(self._convert(c) for c in kids)
        return r"{%s}_{%s}" % (self._convert(kids[0]), self._convert(kids[1]))

    def _h_munderover(self, node) -> str:
        kids = self._children(node)
        if len(kids) != 3:
            return "".join(self._convert(c) for c in kids)
        return r"{%s}_{%s}^{%s}" % (self._convert(kids[0]), self._convert(kids[1]), self._convert(kids[2]))

    def _h_mfenced(self, node) -> str:
        open_ch = node.get("open", "(")
        close_ch = node.get("close", ")")
        seps = list(node.get("separators", ",") or ",")
        kids = self._children(node)
        parts = []
        for idx, child in enumerate(kids):
            parts.append(self._convert(child))
            if idx < len(kids) - 1:
                sep = seps[min(idx, len(seps) - 1)]
                parts.append(" " + sep + " ")
        inner = "".join(parts)
        left = BRACKET_MAP.get(open_ch, open_ch)
        right = BRACKET_MAP.get(close_ch, close_ch)
        return left + " " + inner + " " + right

    def _h_mtable(self, node) -> str:
        rows = []
        for row in node:
            if local_name(row.tag) not in ("mtr", "mlabeledtr"):
                continue
            cells = []
            for cell in row:
                if local_name(cell.tag) != "mtd":
                    continue
                cells.append(self._convert(cell))
            rows.append(" & ".join(cells))
        body = r" \\ ".join(rows)
        return r"\begin{matrix} " + body + r" \end{matrix}"

    def _h_mtr(self, node) -> str:
        return "".join(self._convert(c) for c in node)

    def _h_mlabeledtr(self, node) -> str:
        return "".join(self._convert(c) for c in node)

    def _h_mtd(self, node) -> str:
        return "".join(self._convert(c) for c in node)

    def _h_mphantom(self, node) -> str:
        return r"\phantom{%s}" % "".join(self._convert(c) for c in node)

    def _h_annotation(self, node) -> str:
        return ""

    def _h_annotation_xml(self, node) -> str:
        return ""

    def _h_mpadded(self, node) -> str:
        return "".join(self._convert(c) for c in node)

    def _h_mglyph(self, node) -> str:
        alt = node.get("alt", "")
        return self._identifier(alt) if alt else ""

    def _h_none(self, node) -> str:
        return ""

    # ---- 标识符处理 ----
    def _identifier(self, text: str, variant: str | None = None) -> str:
        """把 <mi> 标识符转 LaTeX；忠实还原 mathvariant，不按常识猜测。

        单字符且无 mathvariant -> 原样（数学模式默认斜体，与源一致）。
        mathvariant=normal/upright -> \\mathrm；bold -> \\mathbf；double-struck -> \\mathbb。
        多字符 -> \\mathrm（避免被排版成连乘），除非是已知函数名。
        """
        text = (text or "").strip()
        if not text:
            return ""
        if text in FUNCTION_NAMES:
            return FUNCTION_NAMES[text]
        variant = (variant or "").strip().lower()
        wrapper = None
        if variant in ("normal", "upright", "rm", "roman"):
            wrapper = r"\mathrm"
        elif variant in ("bold", "bf"):
            wrapper = r"\mathbf"
        elif variant in ("double-struck", "blackboard", "bb"):
            wrapper = r"\mathbb"
        elif variant in ("script", "cal"):
            wrapper = r"\mathcal"
        if len(text) == 1 and wrapper is None:
            if text in UNICODE_TO_LATEX:
                return UNICODE_TO_LATEX[text]
            return text
        if len(text) == 1 and wrapper is not None:
            return wrapper + "{%s}" % (UNICODE_TO_LATEX.get(text, text))
        # 多字符标识符：无 wrapper 时按直立处理（避免连乘误读）。
        if wrapper is None:
            wrapper = r"\mathrm"
        return wrapper + "{" + text.replace("}", r"\}") + "}"

    # ---- 后处理 ----
    def _postprocess(self, latex: str) -> str:
        # 度数符号：文本中残留的 ° 转上标。
        latex = latex.replace("\u00b0", DEGREE_LATEX)
        # 常见空白清理。
        latex = re.sub(r"\s+", " ", latex).strip()
        # 去除无内容的花括号堆叠（保守清理，避免破坏结构）。
        latex = latex.replace("{}{}", "")
        return latex


# ---------------------------------------------------------------------------
# 5. 公式节点发现与解析
# ---------------------------------------------------------------------------

SOURCE_ID_ATTRS = ("id", "data-id", "data-source-id", "source-id", "sourceId", "rid", "xref", "xml:id")


def parse_formula_xml(path: str):
    """解析 source-formulas.xml（或 publisher-source.xml）中的 MathML 公式节点。

    返回 (formulas, errors)：formulas 为 [{
        "source_id", "latex", "mathml", "variables", "warnings"
    }]；errors 为字符串列表。不抛异常。
    """
    formulas: list = []
    errors: list = []
    text, err = read_text_tolerant(path)
    if err:
        return formulas, [err]
    try:
        root = ET.fromstring(text)
    except ET.ParseError as exc:
        return formulas, ["xml_parse_error: %s" % exc]

    converter = MathMLConverter()
    seen_math = 0
    for el in iter_elements(root):
        if local_name(el.tag) != "math":
            continue
        seen_math += 1
        source_id = None
        for attr in SOURCE_ID_ATTRS:
            if el.get(attr):
                source_id = el.get(attr)
                break
        if source_id is None and el.get("id"):
            source_id = el.get("id")
        latex = converter.convert(el)
        # 保留原始 MathML 文本片段（截断，避免体积过大）。
        mathml_raw = ET.tostring(el, encoding="unicode")
        formulas.append({
            "source_id": source_id,
            "latex": latex,
            "mathml": mathml_raw[:4000],
            "variables": converter.extract_variables(el),
            "warnings": list(converter.warnings),
        })
    if seen_math == 0:
        errors.append("no_math_elements_found")
    return formulas, errors


def extract_publisher_metadata(path: str):
    """从 publisher-source.xml 提取轻量元数据（标题/期刊/DOI/作者，尽力而为）。

    返回 dict；找不到的键为 null。仅作定位辅助，不作为科学结论。
    """
    meta = {"title": None, "journal": None, "doi": None, "authors": []}
    text, err = read_text_tolerant(path)
    if err:
        return meta, [err]
    patterns = {
        "title": [r"<article-title[^>]*>(.*?)</article-title>",
                   r"<title[^>]*>(.*?)</title>"],
        "journal": [r"<journal-title[^>]*>(.*?)</journal-title>"],
        "doi": [r'<article-id[^>]*pub-id-type="doi"[^>]*>(.*?)</article-id>',
                 r"<doi[^>]*>(.*?)</doi>"],
    }
    for key, pats in patterns.items():
        for pat in pats:
            m = re.search(pat, text, flags=re.S | re.I)
            if m:
                meta[key] = re.sub(r"<[^>]+>", "", m.group(1)).strip()
                break
    # 作者：contrib 内的 surname / given-names。
    for m in re.finditer(r"<contrib[^>]*>.*?</contrib>", text, flags=re.S | re.I):
        block = m.group(0)
        surname = re.search(r"<surname[^>]*>(.*?)</surname>", block, flags=re.S | re.I)
        given = re.search(r"<given-names[^>]*>(.*?)</given-names>", block, flags=re.S | re.I)
        if surname:
            name = (given.group(1).strip() + " " if given else "") + surname.group(1).strip()
            meta["authors"].append(re.sub(r"<[^>]+>", "", name).strip())
    return meta, []


# ---------------------------------------------------------------------------
# 6. PDF 文本块与阅读顺序
# ---------------------------------------------------------------------------

def parse_blocks_jsonl(path: str):
    """读取 pdf-text-tool 输出的 JSONL 块（{page,x0,top,x1,bottom,text}）。

    返回 (blocks, errors)。容忍字段缺省与空文件。字段缺省按 0 处理。
    """
    blocks: list = []
    errors: list = []
    text, err = read_text_tolerant(path)
    if err:
        return blocks, [err]
    for lineno, line in enumerate(text.splitlines(), 1):
        line = line.strip()
        if not line:
            continue
        try:
            obj = json.loads(line)
        except json.JSONDecodeError as exc:
            errors.append("line_%d_json_error: %s" % (lineno, exc))
            continue
        if not isinstance(obj, dict):
            errors.append("line_%d_not_object" % lineno)
            continue
        text_content = obj.get("text") or obj.get("content") or ""
        if not str(text_content).strip():
            continue
        blocks.append({
            "page": _to_int(obj.get("page"), 1),
            "x0": _to_float(obj.get("x0"), 0.0),
            "top": _to_float(obj.get("top"), 0.0),
            "x1": _to_float(obj.get("x1"), 0.0),
            "bottom": _to_float(obj.get("bottom"), 0.0),
            "text": str(text_content),
        })
    return blocks, errors


def _to_int(value, default):
    try:
        return int(value)
    except (TypeError, ValueError):
        return default


def _to_float(value, default):
    try:
        return float(value)
    except (TypeError, ValueError):
        return default


def sort_reading_order(blocks: list):
    """版面阅读顺序还原：分页 -> 分栏 -> 栏内自上而下。

    分栏采用 x0 中位数聚类（单栏/双栏论文的稳健处理）。返回新列表（不修改原对象）。
    注：这是"排得对"的确定性启发式，异常版面由 Agent 复核并标注 low_confidence。
    """
    if not blocks:
        return []
    by_page: dict = {}
    for b in blocks:
        by_page.setdefault(b["page"], []).append(b)
    ordered: list = []
    for page in sorted(by_page):
        page_blocks = by_page[page]
        cols = _split_columns(page_blocks)
        for col_blocks in cols:
            col_blocks.sort(key=lambda b: (b["top"], b["x0"]))
            ordered.extend(col_blocks)
    return ordered


def _split_columns(page_blocks):
    """按 x0 分布切分为左右栏；无法切分时返回单栏。"""
    if len(page_blocks) < 3:
        return [page_blocks]
    x0s = sorted(b["x0"] for b in page_blocks)
    lo = x0s[len(x0s) // 3]
    hi = x0s[(2 * len(x0s)) // 3]
    gap = hi - lo
    if gap <= 0:
        return [page_blocks]
    # 若中位数跨度明显大于栏宽，判定为双栏；边界取 x0 分布的最大间隙。
    threshold = _largest_gap_midpoint(x0s)
    if threshold is None:
        return [page_blocks]
    left = [b for b in page_blocks if b["x0"] < threshold]
    right = [b for b in page_blocks if b["x0"] >= threshold]
    if left and right and abs(len(left) - len(right)) <= max(2, len(page_blocks) // 2):
        return [left, right]
    return [page_blocks]


def _largest_gap_midpoint(x0s):
    """返回相邻 x0 最大间隙的中点；无显著间隙返回 None。"""
    best_gap, best_mid = 0.0, None
    for a, b in zip(x0s, x0s[1:]):
        gap = b - a
        if gap > best_gap:
            best_gap, best_mid = gap, (a + b) / 2.0
    # 仅当最大间隙超过整体跨度的 12% 才视为真实分栏。
    span = (x0s[-1] - x0s[0]) if x0s else 0.0
    if span > 0 and best_gap > span * 0.12:
        return best_mid
    return None


def blocks_to_text(ordered_blocks) -> str:
    """把有序块拼成可读文本（页边界加标记）。"""
    lines: list = []
    current_page = None
    for b in ordered_blocks:
        if b["page"] != current_page:
            current_page = b["page"]
            lines.append("\n\n[Page %s]\n" % current_page)
        lines.append(b["text"])
    return "\n".join(lines)


def locator_for_block(b) -> str:
    """生成块定位符（页码.栏号.块序号），与 quote 一起用于证据溯源。"""
    return "p%d.b%d" % (b["page"], b.get("_seq", 0))


def assign_sequence(ordered_blocks):
    """给有序块编号（栏内序号），写入 _seq 与 _col。"""
    col_counter: dict = {}
    for b in ordered_blocks:
        key = (b["page"], b.get("_col", 0))
        col_counter[key] = col_counter.get(key, 0) + 1
        b["_seq"] = col_counter[key]


# ---------------------------------------------------------------------------
# 7. 安全数值求值（"算得回"）
# ---------------------------------------------------------------------------

_BIN_OPS = {
    ast.Add: "add", ast.Sub: "sub", ast.Mult: "mul", ast.Div: "truediv",
    ast.Pow: "pow", ast.Mod: "mod", ast.FloorDiv: "floordiv",
}
_UNARY_OPS = {ast.UAdd: "uadd", ast.USub: "usub"}


def safe_eval_numeric(expression: str, variables: dict | None = None, tolerance: float = 1e-9):
    """安全求值纯数值表达式（+,-,*,/,**,//,%,括号,单目正负,变量名）。

    仅允许 ast 中的数值与变量节点，禁止属性访问/调用/下标等任意代码执行。
    返回 (value, error)。value 为 float 或 None。
    """
    variables = variables or {}
    if not isinstance(expression, str) or not expression.strip():
        return None, "empty_expression"
    try:
        tree = ast.parse(expression.strip(), mode="eval")
    except SyntaxError as exc:
        return None, "syntax_error: %s" % exc

    def _eval(node):
        if isinstance(node, ast.Constant):
            if isinstance(node.value, bool) or not isinstance(node.value, (int, float)):
                return None, "non_numeric_constant"
            return float(node.value), None
        if hasattr(ast, "Num") and isinstance(node, ast.Num):  # 兼容旧版本 Python
            return float(node.n), None
        if isinstance(node, ast.Name):
            if node.id not in variables:
                return None, "undefined_variable: %s" % node.id
            try:
                return float(variables[node.id]), None
            except (TypeError, ValueError):
                return None, "non_numeric_variable: %s" % node.id
        if isinstance(node, ast.BinOp):
            if type(node.op) not in _BIN_OPS:
                return None, "disallowed_binop: %s" % type(node.op).__name__
            left, err = _eval(node.left)
            if err:
                return None, err
            right, err = _eval(node.right)
            if err:
                return None, err
            op = _BIN_OPS[type(node.op)]
            try:
                if op == "add":
                    return left + right, None
                if op == "sub":
                    return left - right, None
                if op == "mul":
                    return left * right, None
                if op == "truediv":
                    if right == 0:
                        return None, "division_by_zero"
                    return left / right, None
                if op == "floordiv":
                    if right == 0:
                        return None, "division_by_zero"
                    return left // right, None
                if op == "mod":
                    if right == 0:
                        return None, "modulo_by_zero"
                    return left % right, None
                if op == "pow":
                    return left ** right, None
            except (OverflowError, ZeroDivisionError, ValueError) as exc:
                return None, "arithmetic_error: %s" % exc
        if isinstance(node, ast.UnaryOp):
            if type(node.op) not in _UNARY_OPS:
                return None, "disallowed_unaryop: %s" % type(node.op).__name__
            val, err = _eval(node.operand)
            if err:
                return None, err
            return (val if type(node.op) is ast.UAdd else -val), None
        return None, "disallowed_node: %s" % type(node).__name__

    return _eval(tree.body)


# ---------------------------------------------------------------------------
# 8. 骨架构造
# ---------------------------------------------------------------------------

def default_contract_fields(case_obj) -> dict:
    """从 case.json 提取 output_contract 字段名（原样键名）。

    缺 output_contract 时缺省为 {"answer": None}。未知键保留。
    """
    if isinstance(case_obj, dict):
        contract = case_obj.get("output_contract")
        if isinstance(contract, dict):
            fields = {}
            for key in contract:
                fields[key] = None
            return fields if fields else {"answer": None}
        if isinstance(contract, list):
            fields = {str(k): None for k in contract}
            return fields if fields else {"answer": None}
    return {"answer": None}


def build_skeleton(case_id: str, contract_fields: dict, status: str = "partial"):
    """构造 result.json 骨架（阶段 0 先落盘，后续只做增量改进）。"""
    if status not in VALID_STATUSES:
        status = "partial"
    result = {
        "case_id": str(case_id) if case_id else None,
        "status": status,
    }
    # output_contract 全部字段原样铺到顶层。
    for key in contract_fields:
        result[key] = contract_fields[key]
    result["main_outputs"] = {
        "formulas": [],
        "variable_table": [],
        "derivation_steps": [],
        "verification": [],
    }
    result["sources"] = []
    result["uncertainty"] = {
        "not_reported": [],
        "conflicts": [],
        "low_confidence": [],
        "unverifiable": [],
        "missing_formula_representation": False,
    }
    result["pending_human"] = []
    result["limitations"] = []
    result["degradations"] = []
    result["errors"] = []
    result["change_log"] = []
    result["runtime"] = {"started_at": now_iso(), "last_update": now_iso()}
    return result
