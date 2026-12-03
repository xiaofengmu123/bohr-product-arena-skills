"""Evidence extraction: verbatim quotes with locators.

Standard library only. Every extracted fact carries a `locator` of the form
`<relative/path>#L<line>` and a `quote` copied from that source line; nothing
is invented. Detection is heuristic by design: it is a reproducible scaffold
for the Agent to verify against the originals.
"""
from __future__ import annotations

import re

DOI_RE = re.compile(r"\b10\.\d{4,9}/[-._;()/:A-Za-z0-9]+")
YEAR_RE = re.compile(r"\b(?:19|20)\d{2}\b")
CITE_RE = re.compile(r"\[[0-9,\-\u2013\s]{1,12}\]")

UNIT = (
    r"(µg|μg|mg|kg|mL|ml|kHz|MHz|GHz|mM|uM|μM|nM|mol|°C|℃|"
    r"nm|µm|μm|eV|Hz|kb|Mb|Gb|fold|倍|%|g|L|l|M|s|min|h|K|J|W|bp|×|x)"
)
NUMERIC_RE = re.compile(
    r"(?<![\w.])([-+]?\d+(?:\.\d+)?)\s*" + UNIT + r"(?![A-Za-z0-9])",
    re.IGNORECASE,
)

DIFFICULTY_KEYWORDS = [
    "困难", "难点", "瓶颈", "漏掉", "遗漏", "漏", "引入错误", "出错",
    "错误", "耗时", "费时", "人工", "手动", "反复", "每次", "卡在",
    "无法", "难以", "不准确", "不可靠", "不一致", "脱节", "断裂",
    "麻烦", "费劲", "重翻", "重新翻", "difficult", "bottleneck",
    "error-prone", "manual", "tedious", "time-consuming", "repeatedly",
    "inconsistent", "missing", "tedious",
]

RESEARCH_KEYWORDS = [
    "研究", "课题", "目标", "目的", "方法", "假设", "问题", "数据",
    "样本", "分析", "实验", "文献", "综述", "史料", "访谈", "科研",
    "research", "objective", "aim", "method", "study", "hypothesis",
    "dataset", "analysis", "experiment",
]

_QUOTE_MAX = 240


def split_sentences(text):
    """Lightweight sentence splitter for Chinese and English punctuation."""
    if not text:
        return []
    return [
        s.strip()
        for s in re.split(r"(?<=[。！？；.!?;])\s*|\n+", text)
        if s.strip()
    ]


def _quote(line):
    line = line.strip()
    return line if len(line) <= _QUOTE_MAX else line[:_QUOTE_MAX] + "…"


def extract_from_line(rel, lineno, line):
    """Extract DOI / year / numeric / citation evidence from one source line."""
    found = []
    line_s = line if isinstance(line, str) else ""
    if not line_s.strip():
        return found
    for m in DOI_RE.finditer(line_s):
        found.append({
            "kind": "doi", "value": m.group(0),
            "locator": f"{rel}#L{lineno}", "quote": _quote(line_s),
        })
    for m in YEAR_RE.finditer(line_s):
        found.append({
            "kind": "year", "value": m.group(0),
            "locator": f"{rel}#L{lineno}", "quote": _quote(line_s),
        })
    for m in NUMERIC_RE.finditer(line_s):
        found.append({
            "kind": "numeric", "value": m.group(1), "unit": m.group(2),
            "locator": f"{rel}#L{lineno}", "quote": _quote(line_s),
        })
    for m in CITE_RE.finditer(line_s):
        found.append({
            "kind": "citation", "value": m.group(0),
            "locator": f"{rel}#L{lineno}", "quote": _quote(line_s),
        })
    return found


def build_evidence_map(text_items):
    """Return (evidence_list, stats) for all text items."""
    evidence = []
    for item in text_items:
        rel = item["rel"]
        for lineno, line in enumerate(item["text"].splitlines(), 1):
            evidence.extend(extract_from_line(rel, lineno, line))
    stats = {}
    for e in evidence:
        stats[e["kind"]] = stats.get(e["kind"], 0) + 1
    return evidence, stats


def find_matching_lines(text_items, keywords):
    """Return lines whose text contains any keyword, with locator and quote.

    Used to surface candidate statements about the research question and the
    specific difficulty. The caller must treat these as candidates, not as
    conclusions.
    """
    out = []
    for item in text_items:
        rel = item["rel"]
        for lineno, line in enumerate(item["text"].splitlines(), 1):
            stripped = line.strip()
            if not stripped:
                continue
            hits = [kw for kw in keywords if kw in stripped]
            if hits:
                out.append({
                    "locator": f"{rel}#L{lineno}",
                    "quote": _quote(line),
                    "matched": hits,
                })
    return out


def candidate_conflicts(evidence):
    """Group numeric evidence by unit and flag repeated distinct values.

    This is only a screening heuristic: repeated occurrences of the same unit
    with different magnitudes are listed as `candidate_conflicts` so the Agent
    can decide whether they are genuine `source_conflict` entries. It does not
    assert that a conflict exists.
    """
    groups = {}
    for e in evidence:
        if e["kind"] != "numeric":
            continue
        groups.setdefault(e["unit"], []).append(e)
    candidates = []
    for unit, items in sorted(groups.items()):
        values = sorted({it["value"] for it in items})
        if len(values) > 1:
            candidates.append({
                "unit": unit,
                "distinct_values": values,
                "count": len(items),
                "locators": [it["locator"] for it in items],
            })
    return candidates
