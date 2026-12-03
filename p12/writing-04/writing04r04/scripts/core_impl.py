#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""core_impl.py — 语境判别 Skill 的共享实现（纯标准库）。

本模块不生成科研判断，只完成四类可复核的机械工作：
  1. 发现并解析输入（case.json / task.md / Word 材料 / 候选清单）；
  2. 从 Word（.docx）抽取正文与黄色高亮候选锚点，生成 material_index；
  3. 落盘 result.json 骨架（status=partial，每个候选为 PENDING 占位）；
  4. 证据溯源校验、一致性检查、报告合并与最小夹具自检。

约定：
  - 主产物 /app/output/result.json，中间产物 /app/work/；
  - 全部路径用 pathlib 处理，Linux 与 Windows 均可运行；
  - 只依赖 Python 标准库；坏输入不抛异常，写合法结果并记录原因。
"""
from __future__ import annotations

import hashlib
import json
import re
import tempfile
import time
import zipfile
from pathlib import Path
from xml.etree import ElementTree as ET

W_NS = "http://schemas.openxmlformats.org/wordprocessingml/2006/main"
NS = {"w": W_NS}

VERDICT_REVISE = "应修改"
VERDICT_KEEP = "应保留"
VERDICT_PENDING = "PENDING"
VALID_VERDICTS = (VERDICT_REVISE, VERDICT_KEEP)

UNRESOLVED_MARKERS = (
    "[无法解析]", "[待确认]", "[缺失]", "[冲突待确认]", "[待核]", "[未定位]", "[未报告]",
)

DEFAULT_CONTRACT = ["case_id", "result", "evidence", "status", "uncertainties"]

# 候选清单里常见键名的归一化（按出现顺序取值，取到即用）。
_ID_KEYS = ("id", "candidate_id", "cid", "候选编号", "编号", "num", "anchor_id")
_TEXT_KEYS = ("text", "anchor", "quote", "highlight", "expression", "原文", "表达", "锚点", "highlighted")
_FEAT_KEYS = ("feature", "type", "hit_feature", "特征", "命中特征")


def now_iso() -> str:
    return time.strftime("%Y-%m-%dT%H:%M:%S%z")


def normalize(text: str) -> str:
    """折叠空白并去除首尾空白，用于模糊匹配与逐字比对。"""
    if text is None:
        return ""
    return re.sub(r"\s+", " ", str(text)).strip()


def read_text(path: Path) -> tuple[str | None, str | None]:
    """按 utf-8-sig 优先读取，容忍 BOM 与常见坏编码；失败返回 (None, reason)。"""
    if not path.is_file():
        return None, f"文件不存在: {path}"
    try:
        raw = path.read_bytes()
    except OSError as e:
        return None, f"读取失败: {e}"
    if len(raw) > 8 * 1024 * 1024:
        return None, "文件超过 8MB 上限，已跳过"
    for enc in ("utf-8-sig", "utf-8", "gb18030", "latin-1"):
        try:
            return raw.decode(enc), None
        except (UnicodeDecodeError, LookupError):
            continue
    return raw.decode("utf-8", errors="replace"), None


def read_json(path: Path) -> tuple[dict | list | None, str | None]:
    text, err = read_text(path)
    if err:
        return None, err
    try:
        return json.loads(text), None
    except json.JSONDecodeError as e:
        return None, f"JSON 解析失败: {e}"


def sha256_file(path: Path) -> str:
    try:
        h = hashlib.sha256()
        with path.open("rb") as f:
            for chunk in iter(lambda: f.read(65536), b""):
                h.update(chunk)
        return h.hexdigest()
    except OSError:
        return ""


def _get_attr(elem: ET.Element, name: str) -> str | None:
    if name in elem.attrib:
        return elem.attrib[name]
    qn = "{%s}%s" % (W_NS, name)
    if qn in elem.attrib:
        return elem.attrib[qn]
    return None


def extract_docx(path: Path) -> tuple[list[dict] | None, str | None]:
    """抽取 .docx 正文段落与黄色/任意高亮 span。

    返回 (paragraphs, error)。paragraphs 元素结构：
      {"num": 段落序号, "text": 整段文本, "highlights": [{"text","color"}], "spans": [{"text","color"|null}]}
    只读 word/document.xml；高亮在 rPr/highlight 上（含 w:val 命名空间属性）。
    """
    try:
        with zipfile.ZipFile(path) as z:
            if "word/document.xml" not in z.namelist():
                return None, "不是有效 .docx（缺少 word/document.xml）"
            xml = z.read("word/document.xml")
    except (zipfile.BadZipFile, OSError) as e:
        return None, f"docx 读取失败: {e}"
    try:
        root = ET.fromstring(xml)
    except ET.ParseError as e:
        return None, f"document.xml 解析失败: {e}"

    paragraphs: list[dict] = []
    for pnum, p in enumerate(root.iter("{%s}p" % W_NS), 1):
        runs: list[dict] = []
        for r in p.iter("{%s}r" % W_NS):
            rpr = r.find("w:rPr", NS)
            color = None
            if rpr is not None:
                hl = rpr.find("w:highlight", NS)
                if hl is not None:
                    color = _get_attr(hl, "val") or "highlight"
            text = "".join((t.text or "") for t in r.iter("{%s}t" % W_NS))
            runs.append({"text": text, "color": color})

        full = "".join(r["text"] for r in runs)
        # 合并相邻同色高亮 run 为 span
        spans: list[dict] = []
        buf: list[str] = []
        cur_color: str | None = None
        for r in runs:
            if r["color"] is not None and r["text"].strip():
                if cur_color is None:
                    cur_color, buf = r["color"], [r["text"]]
                elif r["color"] == cur_color:
                    buf.append(r["text"])
                else:
                    spans.append({"text": "".join(buf), "color": cur_color})
                    cur_color, buf = r["color"], [r["text"]]
            else:
                if cur_color is not None:
                    spans.append({"text": "".join(buf), "color": cur_color})
                    cur_color, buf = None, []
        if cur_color is not None:
            spans.append({"text": "".join(buf), "color": cur_color})

        highlights = [{"text": s["text"], "color": s["color"]} for s in spans if s["color"] and s["color"] not in ("none", "no")]
        paragraphs.append({"num": pnum, "text": full, "spans": spans, "highlights": highlights})
    return paragraphs, None


_SENT_RE = re.compile(r"(?<=[。！？!?；;])")


def split_sentences(text: str) -> list[str]:
    return [p for p in _SENT_RE.split(text or "") if p.strip()]


def locate_anchor(paragraphs: list[dict], anchor: str) -> dict | None:
    """在段落正文中定位候选锚点，返回含 locator/quote/上下文的字典；找不到返回 None。"""
    needle = normalize(anchor)
    if not needle:
        return None
    for p in paragraphs:
        hay = normalize(p["text"])
        idx = hay.find(needle)
        if idx < 0:
            continue
        sents = split_sentences(p["text"])
        sent_i = -1
        for i, s in enumerate(sents):
            if needle in normalize(s):
                sent_i = i
                break
        return {
            "paragraph": p["num"],
            "locator": f"P{p['num']}",
            "quote": anchor,
            "context_before": sents[sent_i - 1].strip() if sent_i > 0 else "",
            "context_after": sents[sent_i + 1].strip() if sent_i + 1 < len(sents) else "",
            "sentence_index": sent_i,
            "paragraph_text": p["text"],
        }
    return None


def scan_input(input_dir: Path) -> dict:
    """递归发现 /input 下的材料文件，分类并附大小/哈希。"""
    found: dict[str, list[dict]] = {
        "docx": [], "doc": [], "json": [], "md": [], "txt": [], "pdf": [], "other": [],
    }
    if not input_dir.is_dir():
        return found
    for path in sorted(input_dir.rglob("*")):
        if not path.is_file():
            continue
        if any(part.startswith(".") for part in path.parts):
            continue
        ext = path.suffix.lower()
        item = {
            "name": path.name,
            "path": str(path),
            "size": path.stat().st_size if path.exists() else 0,
            "sha256": sha256_file(path),
        }
        key = {
            ".docx": "docx", ".doc": "doc", ".json": "json", ".md": "md",
            ".txt": "txt", ".pdf": "pdf", ".yaml": "txt", ".yml": "txt",
        }.get(ext, "other")
        found[key].append(item)
    return found


def _norm_candidate(item, default_id: str | None = None) -> dict:
    if isinstance(item, str):
        return {"id": default_id, "anchor": item.strip(), "source": "list"}
    if not isinstance(item, dict):
        return {"id": default_id, "anchor": str(item), "source": "list"}
    cid = None
    for k in _ID_KEYS:
        if k in item and item[k] not in (None, ""):
            cid = str(item[k])
            break
    text = None
    for k in _TEXT_KEYS:
        if k in item and item[k] not in (None, ""):
            text = str(item[k])
            break
    feature = None
    for k in _FEAT_KEYS:
        if k in item and item[k] not in (None, ""):
            feature = str(item[k])
            break
    return {
        "id": cid or default_id,
        "anchor": text or "",
        "feature": feature,
        "source": "list",
        "raw": {k: (v if not isinstance(v, (dict, list)) else "<omitted>") for k, v in item.items()},
    }


def extract_candidates_from_case(case: dict) -> list[dict]:
    """从 case.json 的多种可能结构中抽取候选清单（不假设固定键名）。"""
    out: list[dict] = []
    if not isinstance(case, dict):
        return out
    for key in ("candidates", "candidate_list", "候选", "candidateItems", "items", "anchors", "候选清单"):
        v = case.get(key)
        if isinstance(v, list):
            for i, item in enumerate(v, 1):
                out.append(_norm_candidate(item, default_id=f"{i}"))
    # 某些封装把候选放在 result.candidates 或 result[].id
    result = case.get("result")
    if isinstance(result, dict) and isinstance(result.get("candidates"), list):
        for i, item in enumerate(result["candidates"], 1):
            out.append(_norm_candidate(item, default_id=f"{i}"))
    elif isinstance(result, list):
        for i, item in enumerate(result, 1):
            out.append(_norm_candidate(item, default_id=f"{i}"))
    # 去重（按 id 优先，其次 anchor）
    seen: set[tuple[str, str]] = set()
    dedup: list[dict] = []
    for c in out:
        key = (c["id"] or "", normalize(c["anchor"]))
        if key in seen:
            continue
        seen.add(key)
        dedup.append(c)
    return dedup


def _find_case_json(files: dict, input_dir: Path) -> Path | None:
    for item in files["json"]:
        p = Path(item["path"])
        if p.name.lower() in ("case.json", "input.json", "task.json"):
            return p
    if files["json"]:
        return Path(files["json"][0]["path"])
    return None


def build_material_index(input_dir: Path, work_dir: Path) -> dict:
    """核心发现逻辑：扫描输入、解析材料、抽取候选，产出 material_index 结构。"""
    files = scan_input(input_dir)
    materials: list[dict] = []
    candidates: list[dict] = []
    gaps: list[str] = []
    warnings: list[str] = []
    documents: dict[str, str] = {}  # name -> 全文（供证据校验回查）

    case_json_path = _find_case_json(files, input_dir)
    case: dict = {}
    case_id = None
    contract = list(DEFAULT_CONTRACT)
    case_json_error = False
    if case_json_path is not None:
        case, err = read_json(case_json_path) or ({}, None)
        if err:
            warnings.append(f"case.json 读取失败: {err}")
            case = {}
            case_json_error = True
        if isinstance(case, dict):
            for k in ("id", "case_id", "challenge_id"):
                if case.get(k):
                    case_id = str(case[k])
                    break
            oc = case.get("output_contract")
            if isinstance(oc, dict):
                contract = [str(k) for k in oc.keys()]
            elif isinstance(oc, list):
                contract = [str(k) for k in oc]
            elif isinstance(oc, str) and oc.strip():
                contract = [oc.strip()]
        materials.append({
            "name": case_json_path.name if case_json_path else "case.json",
            "path": str(case_json_path) if case_json_path else "",
            "kind": "case_json",
            "parse_status": "ok" if case else "failed",
            "note": "" if case else "JSON 为空或无法解析",
        })

    if case_id is None:
        case_id = input_dir.name if input_dir.name and input_dir.name not in ("/", ".") else "unknown"

    # 解析 Word 材料（.docx 优先，多个则全部解析）
    docx_paragraphs_all: list[dict] = []
    docx_names: list[str] = []
    for item in files["docx"]:
        p = Path(item["path"])
        paragraphs, err = extract_docx(p)
        if paragraphs is None:
            warnings.append(f"{p.name}: {err}")
            materials.append({"name": p.name, "path": str(p), "kind": "docx", "parse_status": "failed", "note": err})
            gaps.append(f"{p.name} 无法解析: {err}")
            continue
        full_text = "\n".join(pp["text"] for pp in paragraphs)
        documents[p.name] = full_text
        docx_paragraphs_all.extend(paragraphs)
        docx_names.append(p.name)
        materials.append({
            "name": p.name, "path": str(p), "kind": "docx", "parse_status": "ok",
            "sha256": item["sha256"], "paragraphs": len(paragraphs),
            "highlights": sum(len(pp["highlights"]) for pp in paragraphs),
        })

    for item in files["doc"]:
        warnings.append(f"{item['name']}: 旧版 .doc 无法用标准库解析，标 [无法解析]")
        materials.append({"name": item["name"], "path": item["path"], "kind": "doc", "parse_status": "failed",
                          "note": "旧版 .doc 二进制格式，标准库不支持"})
        gaps.append(f"{item['name']} 为 .doc 旧格式，未解析")

    # 合并文本类材料（task.md / txt / 其他说明）
    for item in files["md"] + files["txt"]:
        p = Path(item["path"])
        text, err = read_text(p)
        if err:
            warnings.append(f"{p.name}: {err}")
            materials.append({"name": p.name, "path": str(p), "kind": "text", "parse_status": "failed", "note": err})
            continue
        documents[p.name] = text
        materials.append({"name": p.name, "path": str(p), "kind": "text", "parse_status": "ok",
                          "sha256": item["sha256"], "bytes": len(text.encode('utf-8', errors='replace'))})

    # 候选来源：所有 JSON 的清单（case.json 或独立候选清单文件）→ 高亮 span → 无（标缺口）
    list_candidates = extract_candidates_from_case(case)
    for item in files["json"]:
        jp = Path(item["path"])
        if case_json_path is not None and jp.resolve() == case_json_path.resolve():
            continue
        jdata, jerr = read_json(jp)
        if jerr or not isinstance(jdata, dict):
            continue
        extra = extract_candidates_from_case(jdata)
        if extra:
            list_candidates.extend(extra)
    # 按 id/锚点去重，保持顺序
    seen_c: set[tuple[str, str]] = set()
    dedup_c: list[dict] = []
    for c in list_candidates:
        key = (c["id"] or "", normalize(c["anchor"]))
        if key in seen_c:
            continue
        seen_c.add(key)
        dedup_c.append(c)
    list_candidates = dedup_c
    if list_candidates:
        for c in list_candidates:
            located = None
            if c["anchor"]:
                located = locate_anchor(docx_paragraphs_all, c["anchor"])
            if located:
                candidates.append({
                    "id": c["id"], "anchor": c["anchor"], "feature": c["feature"], "source": "case_list",
                    "locator": located["locator"], "quote": located["quote"],
                    "context_before": located["context_before"], "context_after": located["context_after"],
                    "sentence_index": located["sentence_index"],
                })
            else:
                candidates.append({
                    "id": c["id"], "anchor": c["anchor"], "feature": c["feature"], "source": "case_list",
                    "locator": "[未定位]", "quote": c["anchor"] or "[无锚点]",
                    "context_before": "", "context_after": "", "sentence_index": -1,
                })
                if c["anchor"]:
                    warnings.append(f"候选 {c['id']} 锚点 '{normalize(c['anchor'])[:40]}…' 未在正文中定位")
    elif docx_paragraphs_all:
        # 无清单时，把黄色高亮 span 作为候选（自动编号 <case_id>-<n>）
        n = 0
        for pp in docx_paragraphs_all:
            for h in pp["highlights"]:
                n += 1
                cid = f"{case_id}-{n}"
                located = locate_anchor([pp], h["text"])
                candidates.append({
                    "id": cid, "anchor": h["text"], "feature": None, "source": "docx_highlight",
                    "locator": located["locator"] if located else f"P{pp['num']}",
                    "quote": h["text"],
                    "context_before": located["context_before"] if located else "",
                    "context_after": located["context_after"] if located else "",
                    "sentence_index": located["sentence_index"] if located else -1,
                })
        if n == 0:
            warnings.append("正文无高亮且 case.json 无候选清单，候选集为空")
            gaps.append("未发现候选锚点：case.json 无 candidates，docx 无高亮")
    else:
        warnings.append("无 Word 材料且 case.json 无候选清单，候选集为空")
        gaps.append("未发现可解析的 Word 材料或候选清单")

    # 候选 id 缺失时自动补编号
    for i, c in enumerate(candidates, 1):
        if not c["id"]:
            c["id"] = f"{case_id}-{i}"
        elif str(c["id"]).isdigit():
            c["id"] = f"{case_id}-{c['id']}"

    return {
        "case_id": case_id,
        "input_dir": str(input_dir),
        "output_contract": contract,
        "materials": materials,
        "documents": documents,
        "docx_names": docx_names,
        "candidates": candidates,
        "gaps": gaps,
        "conflicts": [],
        "warnings": warnings,
        "case_json_error": case_json_error,
        "generated_at": now_iso(),
    }


def _seed_result_entry(c: dict) -> dict:
    return {
        "id": c["id"],
        "feature": c.get("feature") or "",
        "verdict": VERDICT_PENDING,
        "function": "",
        "evidence": {"locator": c.get("locator", "[未定位]"), "quote": c.get("quote", "")},
        "direction": "",
        "uncertainty": None,
    }


def bootstrap_result(input_dir: Path, output_dir: Path, work_dir: Path) -> dict:
    """Step 0：落盘 material_index、contract_meta 与 result.json 骨架（partial）。"""
    output_dir.mkdir(parents=True, exist_ok=True)
    work_dir.mkdir(parents=True, exist_ok=True)

    index = build_material_index(input_dir, work_dir)
    contract = index["output_contract"]

    if not index["candidates"]:
        status = "input_error" if index.get("case_json_error") else "insufficient_evidence"
    else:
        status = "partial"

    result: dict = {
        "case_id": index["case_id"],
        "result": [_seed_result_entry(c) for c in index["candidates"]],
        "evidence": [],
        "status": status,
        "uncertainties": [],
        "pending_human": [],
        "sources": [
            {"kind": m["kind"], "name": m["name"], "path": m["path"], "parse_status": m["parse_status"]}
            for m in index["materials"]
        ],
        "change_log": [{
            "ts": now_iso(), "step": "init",
            "note": f"骨架落盘：发现 {len(index['candidates'])} 个候选、{len(index['materials'])} 份材料；"
                    f"gap={len(index['gaps'])}，warning={len(index['warnings'])}",
        }],
        "errors": [],
        "degradations": [],
        "runtime": {"started_at": now_iso(), "finished_at": None},
    }

    # 把缺材料/缺候选/缺解析如实写入 uncertainties
    for g in index["gaps"]:
        result["uncertainties"].append({"kind": "gap", "detail": g})
    for w in index["warnings"]:
        result["degradations"].append({"kind": "warning", "detail": w})

    _write_json(work_dir / "material_index.json", index)
    _write_json(work_dir / "contract_meta.json", {
        "case_id": index["case_id"], "output_contract": contract,
        "default_contract": list(DEFAULT_CONTRACT), "generated_at": now_iso(),
    })
    _write_json(output_dir / "result.json", result)
    return {"ok": True, "case_id": index["case_id"], "candidates": len(index["candidates"]),
            "gaps": len(index["gaps"]), "warnings": len(index["warnings"]),
            "material_index": str(work_dir / "material_index.json"),
            "result": str(output_dir / "result.json")}


def _write_json(path: Path, obj) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(obj, ensure_ascii=False, indent=2), encoding="utf-8")


def load_result(result_path: Path) -> tuple[dict | None, str | None]:
    data, err = read_json(result_path)
    if err:
        return None, err
    if not isinstance(data, dict):
        return None, "result.json 顶层不是对象"
    return data, None


def _quote_verifiable(quote: str, documents: dict[str, str]) -> bool:
    q = normalize(quote)
    if not q or q in UNRESOLVED_MARKERS:
        return False
    for text in documents.values():
        if q in normalize(text):
            return True
    return False


def validate_evidence(result_path: Path, index_path: Path, work_dir: Path) -> dict:
    """证据溯源校验：每个判断有 locator+quote，quote 可回查到材料原文。"""
    result, err = load_result(result_path)
    if err:
        return {"ok": False, "error": err}
    index, ierr = read_json(index_path)
    if ierr or not isinstance(index, dict):
        return {"ok": False, "error": f"material_index 读取失败: {ierr or '非对象'}"}

    documents: dict[str, str] = index.get("documents", {})
    index_ids = {c["id"] for c in index.get("candidates", [])}
    entries = result.get("result", [])
    if not isinstance(entries, list):
        return {"ok": False, "error": "result.result 不是列表"}

    report = {
        "ok": True, "total": len(entries),
        "missing_ids": [], "dangling_ids": [], "duplicate_ids": [],
        "invalid_verdict": [], "missing_evidence": [], "unverifiable_quotes": [],
        "empty_fields": [], "notes": [],
    }
    seen: dict[str, int] = {}
    for i, e in enumerate(entries):
        if not isinstance(e, dict):
            report["missing_ids"].append(i)
            report["ok"] = False
            continue
        cid = str(e.get("id", ""))
        if cid in seen:
            report["duplicate_ids"].append(cid)
            report["ok"] = False
        seen[cid] = i
        if not cid:
            report["missing_ids"].append(i)
            report["ok"] = False
        elif cid not in index_ids:
            report["dangling_ids"].append(cid)
            report["ok"] = False
        verdict = e.get("verdict")
        if verdict not in VALID_VERDICTS:
            report["invalid_verdict"].append(f"{cid}:{verdict!r}")
            report["ok"] = False
        ev = e.get("evidence")
        if not isinstance(ev, dict) or not ev.get("locator") or not normalize(ev.get("quote", "")):
            report["missing_evidence"].append(cid)
            report["ok"] = False
        else:
            quote = ev.get("quote", "")
            if normalize(quote) in UNRESOLVED_MARKERS or (quote and not _quote_verifiable(quote, documents)):
                if not _quote_verifiable(quote, documents):
                    report["unverifiable_quotes"].append(cid)
        for field in ("feature", "function", "direction"):
            if not normalize(e.get(field, "")):
                report["empty_fields"].append(f"{cid}.{field}")
                report["ok"] = False

    _write_json(work_dir / "evidence_report.json", report)
    return report


def check_consistency(result_path: Path, index_path: Path | None, work_dir: Path) -> dict:
    """一致性检查：候选覆盖、二元判断、状态诚实、不确定项登记。"""
    result, err = load_result(result_path)
    if err:
        return {"ok": False, "error": err}
    index = {}
    if index_path:
        index, ierr = read_json(index_path)
        if ierr or not isinstance(index, dict):
            index = {}

    entries = result.get("result", [])
    if not isinstance(entries, list):
        return {"ok": False, "error": "result.result 不是列表"}
    index_ids = {c["id"] for c in index.get("candidates", [])} if index else None

    report = {
        "ok": True, "total": len(entries),
        "missing_candidates": [], "extra_candidates": [], "pending": [], "non_binary": [],
        "status": result.get("status"), "status_ok": True, "uncertainty_gap": [],
        "notes": [],
    }
    ids = [str(e.get("id", "")) for e in entries if isinstance(e, dict)]
    if index_ids is not None:
        report["missing_candidates"] = sorted(index_ids - set(ids))
        report["extra_candidates"] = sorted(set(ids) - index_ids)
        if report["missing_candidates"] or report["extra_candidates"]:
            report["ok"] = False

    n_pending = 0
    n_resolved = 0
    for e in entries:
        if not isinstance(e, dict):
            continue
        verdict = e.get("verdict")
        if verdict == VERDICT_PENDING:
            n_pending += 1
            report["pending"].append(e.get("id"))
        elif verdict in VALID_VERDICTS:
            n_resolved += 1
        else:
            report["non_binary"].append(f"{e.get('id')}:{verdict!r}")
            report["ok"] = False
        text_blob = json.dumps(e, ensure_ascii=False)
        for marker in ("[待确认]", "[缺失]", "[无法解析]", "[冲突待确认]", "[待核]"):
            if marker in text_blob:
                cid = e.get("id")
                if not any(u.get("detail") == f"{cid}: {marker}" for u in result.get("uncertainties", [])):
                    report["uncertainty_gap"].append(f"{cid}: {marker}")
                    report["ok"] = False

    status = result.get("status")
    # 状态诚实：只要存在 PENDING，就不得标 complete；无 PENDING 时 partial/complete 均属诚实。
    report["status_ok"] = True
    if n_pending > 0 and status == "complete":
        report["status_ok"] = False
        report["ok"] = False
        report["notes"].append(f"存在 {n_pending} 个 PENDING 但 status=complete，状态不诚实")
    elif n_pending > 0 and status not in ("partial", "insufficient_evidence", "input_error", "failed"):
        report["status_ok"] = False
        report["ok"] = False
    if len(entries) == 0 and status not in ("insufficient_evidence", "input_error", "failed"):
        report["status_ok"] = False
        report["ok"] = False

    _write_json(work_dir / "check_report.json", report)
    return report


def merge_reports(result_path: Path, work_dir: Path) -> dict:
    """Step 4：把 evidence/check 报告合并回 result.json，并回填 sources/uncertainty/change_log。"""
    result, err = load_result(result_path)
    if err:
        return {"ok": False, "error": err}
    ev = read_json(work_dir / "evidence_report.json")
    chk = read_json(work_dir / "check_report.json")
    ev = ev[0] if isinstance(ev, dict) else {}
    chk = chk[0] if isinstance(chk, dict) else {}

    issues: list[str] = []
    for key, label in (("missing_ids", "缺 id"), ("dangling_ids", "悬空 id"), ("duplicate_ids", "重复 id"),
                       ("invalid_verdict", "非法二元判断"), ("missing_evidence", "缺 locator/quote"),
                       ("unverifiable_quotes", "quote 不可回查"), ("empty_fields", "字段为空")):
        v = ev.get(key, [])
        if v:
            issues.append(f"{label}: {', '.join(map(str, v))}")
    for key, label in (("missing_candidates", "候选未覆盖"), ("extra_candidates", "越界候选"), ("non_binary", "非法二元值")):
        v = chk.get(key, [])
        if v:
            issues.append(f"{label}: {', '.join(map(str, v))}")

    result["change_log"] = result.get("change_log", [])
    result["change_log"].append({
        "ts": now_iso(), "step": "merge",
        "note": f"合并 evidence/check 报告；发现 {len(issues)} 类问题: {issues if issues else '无'}",
    })
    if not result.get("sources"):
        result["sources"] = []
    if ev.get("unverifiable_quotes"):
        for cid in ev["unverifiable_quotes"]:
            if not any(u.get("detail", "").startswith(f"{cid}:") and "不可回查" in u.get("detail", "") for u in result.get("uncertainties", [])):
                result.setdefault("uncertainties", []).append({"kind": "quote_unverifiable", "detail": f"{cid}: quote 未在材料原文中定位，需人工复核"})
    if chk.get("uncertainty_gap"):
        for item in chk["uncertainty_gap"]:
            if not any(u.get("detail") == item for u in result.get("uncertainties", [])):
                result.setdefault("uncertainties", []).append({"kind": "marker_unregistered", "detail": item})

    # 状态收口：无悬空/无缺 trace/无缺口/无 PENDING 才可提升为 complete
    pending = [e.get("id") for e in result.get("result", []) if isinstance(e, dict) and e.get("verdict") == VERDICT_PENDING]
    if not issues and not pending and not result.get("degradations"):
        result["status"] = "complete"
    elif not issues and not pending:
        result["status"] = "partial"

    result["runtime"]["finished_at"] = now_iso()
    _write_json(result_path, result)
    return {"ok": True, "status": result["status"], "issues": issues, "pending": pending}


def _make_fixture(work_dir: Path) -> tuple[Path, Path]:
    """构造最小夹具：一个带黄色高亮的 .docx 与一个 case.json。"""
    doc = (
        '<?xml version="1.0" encoding="UTF-8" standalone="yes"?>'
        '<w:document xmlns:w="http://schemas.openxmlformats.org/wordprocessingml/2006/main">'
        '<w:body>'
        '<w:p><w:r><w:t>研究表明，</w:t></w:r>'
        '<w:r><w:rPr><w:highlight w:val="yellow"/></w:rPr><w:t>相较于单一治疗，联合方案更有效</w:t></w:r>'
        '<w:r><w:t>。该结论仅适用于样本所覆盖的人群。</w:t></w:r></w:p>'
        '</w:body></w:document>'
    )
    ct = (
        '<?xml version="1.0" encoding="UTF-8" standalone="yes"?>'
        '<Types xmlns="http://schemas.openxmlformats.org/package/2006/content-types">'
        '<Default Extension="rels" ContentType="application/vnd.openxmlformats-package.relationships+xml"/>'
        '<Default Extension="xml" ContentType="application/xml"/>'
        '<Override PartName="/word/document.xml" '
        'ContentType="application/vnd.openxmlformats-officedocument.wordprocessingml.document.main+xml"/>'
        '</Types>'
    )
    rels = (
        '<?xml version="1.0" encoding="UTF-8" standalone="yes"?>'
        '<Relationships xmlns="http://schemas.openxmlformats.org/package/2006/relationships">'
        '<Relationship Id="rId1" '
        'Type="http://schemas.openxmlformats.org/officeDocument/2006/relationships/officeDocument" '
        'Target="word/document.xml"/></Relationships>'
    )
    docx = work_dir / "fixture.docx"
    with zipfile.ZipFile(docx, "w", zipfile.ZIP_DEFLATED) as z:
        z.writestr("[Content_Types].xml", ct)
        z.writestr("_rels/.rels", rels)
        z.writestr("word/document.xml", doc)

    case = work_dir / "case.json"
    case.write_text(json.dumps({
        "id": "C01",
        "output_contract": ["case_id", "result", "evidence", "status", "uncertainties"],
        "candidates": [{"id": "C01-1", "text": "相较于单一治疗，联合方案更有效"}],
    }, ensure_ascii=False), encoding="utf-8")
    return case, docx


def selfcheck() -> dict:
    """最小夹具全流程自检：init → 填判断 → evidence/check → merge。"""
    tmp = Path(tempfile.mkdtemp(prefix="ctxskill_selftest_"))
    try:
        fin = tmp / "input"
        fout = tmp / "output"
        fwork = tmp / "work"
        fin.mkdir(parents=True, exist_ok=True)
        case_src, docx_src = _make_fixture(tmp)
        (fin / "case.json").write_text(case_src.read_text(encoding="utf-8"), encoding="utf-8")
        (fin / "material.docx").write_bytes(docx_src.read_bytes())

        boot = bootstrap_result(fin, fout, fwork)
        if not boot.get("ok") or boot.get("candidates") != 1:
            return {"ok": False, "detail": f"bootstrap 失败: {boot}"}

        # 模拟 Agent 填写判断（保持逐字 quote 可回查）
        result, _ = load_result(fout / "result.json")
        result["result"][0]["verdict"] = VERDICT_KEEP
        result["result"][0]["feature"] = "程度比较结构"
        result["result"][0]["function"] = "限定证据强度的程度比较，承载结论边界"
        result["result"][0]["direction"] = "保留；不得改写为绝对优劣断言"
        _write_json(fout / "result.json", result)

        ev = validate_evidence(fout / "result.json", fwork / "material_index.json", fwork)
        chk = check_consistency(fout / "result.json", fwork / "material_index.json", fwork)
        if not ev.get("ok"):
            return {"ok": False, "detail": f"evidence 未通过: {ev}"}
        if not chk.get("ok"):
            return {"ok": False, "detail": f"check 未通过: {chk}"}
        merged = merge_reports(fout / "result.json", fwork)
        if not merged.get("ok") or merged.get("status") != "complete":
            return {"ok": False, "detail": f"merge 未通过: {merged}"}

        final, _ = load_result(fout / "result.json")
        assert final["case_id"] == "C01"
        assert final["result"][0]["verdict"] == VERDICT_KEEP
        return {"ok": True, "detail": f"全流程通过：{boot.get('candidates')} 候选，status={final['status']}",
                "case_id": final["case_id"]}
    except Exception as e:  # noqa: BLE001 —— 自检必须把异常转为结果，不让进程崩溃
        return {"ok": False, "detail": f"selfcheck 异常: {type(e).__name__}: {e}"}
    finally:
        import shutil
        shutil.rmtree(tmp, ignore_errors=True)
