"""lit_utils.py — 文献翻译工作流的确定性辅助函数（仅 Python 标准库）。

供 main.py 调用，也可被 agent 直接 import 做分段、抽取与自检。
所有函数无网络、无随机数、固定排序，重复运行结果一致。
"""
from __future__ import annotations

import hashlib
import json
import os
import re
from datetime import datetime, timezone

ENCODINGS = ["utf-8-sig", "utf-8", "gb18030", "latin-1"]
MAX_QUOTE = 4000

VALID_STATUS = {"ok", "partial", "insufficient_evidence", "input_error"}


def utcnow_iso() -> str:
    return datetime.now(timezone.utc).replace(microsecond=0).isoformat()


# ---------------------------------------------------------------------------
# 文本读取
# ---------------------------------------------------------------------------
def read_text_file(path, max_bytes: int = 2_000_000):
    """读取文本文件，返回 (text, encoding, note_or_None)。逐级容错编码。"""
    try:
        st = os.stat(path)
    except OSError as exc:
        return None, None, {"error": "stat_failed", "detail": str(exc)}
    if st.st_size > max_bytes:
        return None, None, {"error": "file_too_large", "size": st.st_size, "max_bytes": max_bytes}
    try:
        with open(path, "rb") as fh:
            raw = fh.read()
    except OSError as exc:
        return None, None, {"error": "read_failed", "detail": str(exc)}
    for enc in ENCODINGS:
        try:
            return raw.decode(enc), enc, None
        except (UnicodeDecodeError, LookupError):
            continue
    try:
        return raw.decode("utf-8", errors="replace"), "utf-8-lossy", {"error": "decoding_lossy"}
    except Exception as exc:  # noqa: BLE001
        return None, None, {"error": "decode_failed", "detail": str(exc)}


def robust_json_load(path):
    """读取 JSON，返回 (obj, notes)。BOM/坏编码/坏 JSON 都降级而不抛异常。"""
    text, enc, note = read_text_file(path, max_bytes=8_000_000)
    notes = []
    if text is None:
        return None, [note]
    if note:
        notes.append({"encoding": enc, "note": note})
    cleaned = text.lstrip("\ufeff").strip()
    if not cleaned:
        return None, notes + [{"error": "empty_file"}]
    try:
        return json.loads(cleaned), notes
    except json.JSONDecodeError as exc:
        return None, notes + [{"error": "json_parse_failed", "detail": str(exc)}]


def normalize_newlines(text: str) -> str:
    return text.replace("\r\n", "\n").replace("\r", "\n")


# ---------------------------------------------------------------------------
# 分段
# ---------------------------------------------------------------------------
_EXPLICIT_HEADINGS = {
    "abstract", "introduction", "background", "method", "methods",
    "materials", "materials and methods", "results", "results and discussion",
    "discussion", "conclusion", "conclusions", "references", "bibliography",
    "appendix", "appendices", "acknowledgement", "acknowledgments",
    "acknowledgements", "keywords", "abbreviations", "summary", "highlights",
    "nomenclature", "supplementary", "supporting information",
}


def is_heading(line: str) -> bool:
    s = line.strip()
    if not s:
        return False
    s = re.sub(r"^#{1,6}\s*", "", s)  # 去掉 Markdown 标题标记
    if re.match(r"^\d+(?:\.\d+){0,3}\s+[A-Za-z\u4e00-\u9fff]", s):
        return True
    if re.match(r"^[IVX]+\.\s+[A-Za-z\u4e00-\u9fff]", s):
        return True
    head = re.sub(r"[:：.\s]+$", "", s).lower()
    if head in _EXPLICIT_HEADINGS:
        return True
    if head.startswith("table ") or head.startswith("figure "):
        return True
    if len(s) <= 60 and s.isupper():
        return True
    return False


def join_wrapped_lines(lines):
    """合并同一自然段内被 PDF 软换行拆开的行；处理英文行尾连字符。"""
    parts = []
    for ln in lines:
        if parts and parts[-1].endswith("-") and re.search(r"[a-zA-Z]$", parts[-1][:-1]):
            parts[-1] = parts[-1][:-1] + ln
        else:
            parts.append(ln)
    return " ".join(parts)


def split_paragraphs(text: str, join_wrapped: bool = True):
    """按空行切段；join_wrapped=True 时把同一段内的软换行合并为一行。"""
    text = normalize_newlines(text)
    raw = [p.strip("\n").strip() for p in re.split(r"\n\s*\n", text)]
    raw = [p for p in raw if p]
    if not join_wrapped:
        return raw
    out = []
    for para in raw:
        lines = [ln.strip() for ln in para.split("\n")]
        lines = [ln for ln in lines if ln]
        if not lines:
            continue
        if len(lines) == 1:
            out.append(para)
            continue
        if all(len(ln) < 300 for ln in lines) and not any(is_heading(ln) for ln in lines):
            out.append(join_wrapped_lines(lines))
        else:
            out.append("\n".join(lines))
    return out


def make_segment_plan(paragraphs, source_id: str):
    plan = {
        "source_id": source_id,
        "created_at": utcnow_iso(),
        "segment_count": len(paragraphs),
        "segments": [],
    }
    for i, para in enumerate(paragraphs, 1):
        quote = para if len(para) <= MAX_QUOTE else para[:MAX_QUOTE]
        plan["segments"].append({
            "seg_id": f"seg-{i:04d}",
            "para_index": i,
            "locator": f"{source_id}#para{i}",
            "char_len": len(para),
            "source_quote": quote,
            "quote_truncated": len(para) > MAX_QUOTE,
            "sha256": hashlib.sha256(para.encode("utf-8")).hexdigest(),
        })
    return plan


# ---------------------------------------------------------------------------
# 抽取（供术语与自检）
# ---------------------------------------------------------------------------
NUMBER_RE = re.compile(
    r"(?<![\w^])[-+]?(?:\d{1,3}(?:,\d{3})+|\d+)(?:\.\d+)?(?:[eE][-+]?\d+)?(?:%|‰|°)?"
)
FORMULA_RE = re.compile(
    r"(\$[^$]+\$|\\frac|\\sum|\\int|\\sqrt|\\times|\\cdot|=\s*[-+]?\d|Eq\.?\s*\(?\d+\)?)"
)
CITE_BRACKET_RE = re.compile(r"\[\d+(?:\s*[,;–-]\s*\d+)*\]")
CITE_AUTHOR_YEAR_RE = re.compile(
    r"\b[A-Z][A-Za-z'’\-]+(?:\s+(?:et\s+al\.?|and|&|与|和))?\s*[A-Za-z'’\-]*\s*\(?\d{4}[a-z]?\)?"
)
FIG_TABLE_RE = re.compile(r"\b(?:Fig(?:ure)?s?\.?|Table)\s+\d+(?:[a-z])?\b", re.IGNORECASE)
PAGE_MARK_RE = re.compile(r"\[\[page\s+(\d+)\]\]", re.IGNORECASE)
NEG_SRC_RE = re.compile(
    r"\b(?:not|no|never|neither|nor|cannot|can\s*not|without|absent|absence|none|"
    r"non[- ]|lack\s+of|lack\s*ing|failed\s+to|unable\s+to|does\s+not|do\s+not|"
    r"did\s+not|is\s+not|are\s+not|was\s+not|were\s+not)\b",
    re.IGNORECASE,
)
NEG_TRG_RE = re.compile(
    r"(?:不|无|未|非|没有|未能|无法|缺少|缺乏|否认|否|不能|不会|不得|避免|排除|抑制)"
)


def extract_numbers(text: str):
    return [m.group(0).replace(",", "") for m in NUMBER_RE.finditer(text)]


def extract_citation_markers(text: str):
    bracket = [m.group(0) for m in CITE_BRACKET_RE.finditer(text)]
    authoryear = [m.group(0).strip() for m in CITE_AUTHOR_YEAR_RE.finditer(text)]
    return {"bracket": bracket, "author_year": authoryear}


def extract_formula_markers(text: str):
    return [m.group(0) for m in FORMULA_RE.finditer(text)]


def extract_figure_table_markers(text: str):
    return [m.group(0) for m in FIG_TABLE_RE.finditer(text)]


_CN_TABLE_EXCL = set("代格面现达明决报发演示扬白率描性")
_CN_FIG_EXCL = set("地意试企版蓝视力")


def extract_figure_table_numbers(text: str):
    """返回 (kind, number) 集合，kind 为 'fig' 或 'table'，跨中英。"""
    out = set()
    for m in re.finditer(r"\b(Fig(?:ure)?s?\.?|Table)\s+(\d+)(?:[a-z])?\b", text, re.IGNORECASE):
        kind = "fig" if m.group(1).lower().startswith("fig") else "table"
        out.add((kind, m.group(2)))
    for m in re.finditer(r"(图|表)\s*(\d+)(?:[a-z])?", text):
        kind = "fig" if m.group(1) == "图" else "table"
        num = m.group(2)
        if m.start() > 0:
            prev = text[m.start() - 1]
            if kind == "table" and prev in _CN_TABLE_EXCL:
                continue
            if kind == "fig" and prev in _CN_FIG_EXCL:
                continue
        out.add((kind, num))
    return sorted(out)


def extract_equation_numbers(text: str):
    """返回方程编号集合，跨中英（Eq. (3) 与 式（3）视为一致）。"""
    nums = set()
    for m in re.finditer(r"\bEq(?:uation)?s?\.?\s*\(?\s*(\d+(?:[.\-–]\d+)?)\s*\)?", text, re.IGNORECASE):
        nums.add(m.group(1))
    for m in re.finditer(r"\b式\s*[\(（]?\s*(\d+(?:[.\-–]\d+)?)\s*[\)）]?", text):
        nums.add(m.group(1))
    return sorted(nums)


def extract_pages(text: str):
    return [int(m.group(1)) for m in PAGE_MARK_RE.finditer(text)]


_STOP = {
    "THE", "AND", "OF", "FOR", "WITH", "NOT", "THIS", "THAT", "FROM", "ARE",
    "WAS", "HAD", "HAS", "ITS", "OUR", "THEIR", "THESE", "THOSE", "BUT",
    "WHICH", "WHILE", "WHERE", "WHEN", "CAN", "MAY", "ALL", "ONE", "TWO",
    "THREE", "VIA", "DUE", "THAN", "INTO", "ALSO", "MORE", "MOST", "SOME",
}

_LOWER_STOP_HEAD = {
    "the", "a", "an", "of", "in", "on", "with", "for", "to", "and", "or",
    "is", "are", "was", "were", "be", "been", "being", "has", "have", "had",
    "by", "at", "as", "we", "they", "it", "this", "that", "these", "those",
    "our", "their", "his", "her", "its", "from", "not", "no", "but", "while",
    "when", "where", "which", "also", "using", "used", "after", "before",
    "between", "during", "than", "then", "may", "can", "should", "would",
    "could", "via", "due", "into", "onto", "over", "under", "per", "through",
    "thus", "hence", "therefore", "however", "although", "because", "since",
}


def extract_term_candidates(text: str, max_terms: int = 200):
    """启发式抽取候选术语，作为人工锁定译名的种子列表。"""
    text = re.sub(r"<!--.*?-->", " ", text, flags=re.DOTALL)  # 去掉文件标记注释
    freq = {}
    # 1) 每个单词都首字母大写的多词短语（用空格/制表符，不跨行）
    multi = re.compile(r"\b[A-Z][a-z0-9\-]{1,}(?:[ \t]+[A-Z][a-z0-9\-]{1,}){1,5}\b")
    for m in multi.finditer(text):
        term = m.group(0).strip()
        if len(term) < 4 or term.upper() in _STOP:
            continue
        freq[term] = freq.get(term, 0) + 1
    # 2) 出现至少 2 次的单个大写词（抑制句首噪音）
    single = re.compile(r"\b[A-Z][a-z0-9\-]{3,}\b")
    wf = {}
    for m in single.finditer(text):
        term = m.group(0).strip()
        if term.upper() in _STOP or len(term) < 4:
            continue
        wf[term] = wf.get(term, 0) + 1
    for term, c in wf.items():
        if c >= 2:
            freq[term] = freq.get(term, 0) + c
    # 3) 连词符化合物（如 state-of-the-art）
    hyp = re.compile(r"\b[a-zA-Z][a-zA-Z0-9]*(?:-[a-zA-Z0-9]+)+\b")
    for m in hyp.finditer(text):
        term = m.group(0).strip()
        if 4 <= len(term) <= 40:
            freq[term] = freq.get(term, 0) + 1
    # 4) 出现至少 2 次的小写 bigram/trigram（滑动窗口，过滤功能词）
    words = re.findall(r"[a-z][a-z0-9\-]*", text)
    gram_freq = {}
    for n in (2, 3):
        for i in range(len(words) - n + 1):
            gram = " ".join(words[i:i + n])
            if len(gram) < 8 or len(gram) > 40:
                continue
            if words[i] in _LOWER_STOP_HEAD:
                continue
            if any(w in _LOWER_STOP_HEAD for w in words[i + 1:i + n]):
                continue
            gram_freq[gram] = gram_freq.get(gram, 0) + 1
    for gram, c in gram_freq.items():
        if c >= 2:
            freq[gram] = freq.get(gram, 0) + c
    ranked = sorted(freq.items(), key=lambda kv: (-kv[1], kv[0]))[:max_terms]
    return [{"source_term": t, "frequency": c, "suggested_translation": None} for t, c in ranked]


# ---------------------------------------------------------------------------
# 自检
# ---------------------------------------------------------------------------
def check_number_preservation(src: str, trg: str):
    s = extract_numbers(src)
    t = extract_numbers(trg)
    missing = sorted(set(x for x in s if x not in t))
    return {
        "src_count": len(s),
        "trg_count": len(t),
        "missing": missing,
        "note": "仅做逐字保留比对；数量级差异/单位换算/舍入需人工确认",
    }


def check_negation(src: str, trg: str):
    s = NEG_SRC_RE.findall(src)
    t = NEG_TRG_RE.findall(trg)
    return {
        "src_negations": len(s),
        "trg_negations": len(t),
        "missing": bool(s) and not t,
        "note": "按否定词数量粗检；译法等价由人工确认",
    }


def check_citation_preservation(src: str, trg: str):
    s = extract_citation_markers(src)
    t = extract_citation_markers(trg)
    return {
        "missing_bracket": [x for x in s["bracket"] if x not in t["bracket"]],
        "missing_author_year": [x for x in s["author_year"] if x not in t["author_year"]],
    }


def check_figure_table(src: str, trg: str):
    """比对图表编号（图/表 + 数字），跨语言等价：Figure 1 与 图 1 视为一致。"""
    s = extract_figure_table_numbers(src)
    t = extract_figure_table_numbers(trg)
    return {
        "src": s,
        "trg": t,
        "missing": sorted(set(s) - set(t)),
    }


def check_formula(src: str, trg: str):
    """比对公式编号；公式本身以 LaTeX 保形优先，等价变换需人工确认。"""
    s = extract_equation_numbers(src)
    t = extract_equation_numbers(trg)
    return {
        "src_eq_numbers": s,
        "trg_eq_numbers": t,
        "missing": sorted(set(s) - set(t)),
        "note": "仅比对方程编号；公式本身以 LaTeX 保形优先，等价变换需人工确认",
    }


def segment_self_check(seg: dict, translation: str):
    src = seg.get("source_quote") or ""
    return {
        "seg_id": seg.get("seg_id"),
        "locator": seg.get("locator"),
        "numbers": check_number_preservation(src, translation),
        "negations": check_negation(src, translation),
        "citations": check_citation_preservation(src, translation),
        "figures_tables": check_figure_table(src, translation),
        "formulas": check_formula(src, translation),
    }


def extract_source_blocks(md_text: str):
    parts = []
    for m in re.finditer(r"\*\*原文\*\*[：:]\s*(.*?)(?=\n\*\*|$|\n##\s)", md_text, re.DOTALL):
        parts.append(m.group(1).strip())
    return "\n".join(parts)


def extract_target_blocks(md_text: str):
    parts = []
    for m in re.finditer(r"\*\*译文\*\*[：:]\s*(.*?)(?=\n\*\*|$|\n##\s)", md_text, re.DOTALL):
        parts.append(m.group(1).strip())
    return "\n".join(parts)


def check_terminology_usage(term_entries, translation_md: str):
    """检查术语表译名是否真的出现在译文（而非只出现在原文）中。"""
    src_text = extract_source_blocks(translation_md)
    trg_text = extract_target_blocks(translation_md)
    issues = []
    for e in term_entries:
        src = e.get("source_term") or ""
        trg = e.get("target_term") or ""
        if not src or not trg:
            continue
        src_hits = src_text.count(src) if src_text else 0
        trg_hits = trg_text.count(trg) if trg_text else 0
        if src_hits > 0 and trg_hits == 0:
            issues.append({
                "source_term": src,
                "target_term": trg,
                "problem": "target_term_not_found_in_translation",
                "src_occurrences": src_hits,
            })
    return {"checked": len(term_entries), "issues": issues, "target_chars": len(trg_text or "")}
