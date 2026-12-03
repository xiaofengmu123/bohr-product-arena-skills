#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""main.py — 确定性编排入口（仅 Python 标准库）。

按「先骨架、后增量」驱动：init 阶段即落盘一版合法 partial result.json，之后
evidence / validate / finalize 只做增量填充；任何一步异常都保留已落盘的部分结果。

canonical result.json 不含墙钟：wall-clock 写入独立的 work/run_record.json，
因此同一输入两次运行，result.json 的 canonical 内容字节一致（finalize 时以
determinism.content_sha 密封，validate 时复核）。

典型调用（脚本路径一律相对 Skill 根目录）：
  python scripts/main.py --phase init     --input /input --output /app/output --work /app/work
  python scripts/main.py --phase evidence --input /input --output /app/output --work /app/work
  python scripts/main.py --phase validate --input /input --output /app/output --work /app/work \
      --pptx /app/output/deck.pptx --pdf /app/output/deck.pdf --png /app/output/s1.png
  python scripts/main.py --phase finalize --input /input --output /app/output --work /app/work

退出码：0=成功；1=失败但已尽力落盘部分结果；2=参数错误。重复运行幂等。
"""
from __future__ import annotations

import argparse
import os
import re
import sys

HERE = os.path.dirname(os.path.abspath(__file__))
if HERE not in sys.path:
    sys.path.insert(0, HERE)

import core_impl as core  # noqa: E402

CANONICAL = {
    "presentation": {"pptx_path": None, "pdf_path": None, "png_paths": [],
                     "slide_count": None, "page_plan": []},
    "evidence_map": {"schema": "evidence-map/v2", "pages": []},
    "render_record": {"source_files": [], "template_file": None, "layouts_used": [],
                      "fonts": [], "exports": [], "integrity": None, "media": [],
                      "checks": []},
}
LIST_KEYS = ("sources", "uncertainty", "pending_human", "errors",
             "degradations", "change_log")


# --------------------------------------------------------------------------- #
# 通用辅助
# --------------------------------------------------------------------------- #
def _load_result(output_dir):
    obj, _err = core.read_json_robust(os.path.join(output_dir, "result.json"))
    return obj if isinstance(obj, dict) else {}


def _save_result(output_dir, obj):
    return core.write_json(os.path.join(output_dir, "result.json"), obj)


def _append_once(items, entry, key=("phase", "detail")):
    for old in items:
        if all(old.get(k) == entry.get(k) for k in key):
            return
    items.append(entry)


def _merge_list(dst, src):
    out = list(dst or [])
    for item in src or []:
        if item not in out:
            out.append(item)
    return out


def _case_id(input_dir, inv):
    if inv.get("case_json"):
        obj, _ = core.read_json_robust(inv["case_json"])
        if isinstance(obj, dict):
            for k in ("case_id", "id", "armiId"):
                if obj.get(k):
                    return str(obj[k])
    if inv.get("task_md"):
        text, _ = core.read_text_robust(inv["task_md"])
        if text:
            m = re.search(r"challenge[_ -]?id[:：]\s*[`\"']?([A-Za-z0-9._-]+)", text)
            if m:
                return m.group(1)
    return "unknown_case"


def _log(result, phase, detail, status=None):
    items = result.setdefault("change_log", [])
    entry = {"step": len(items) + 1, "phase": phase, "detail": detail}
    if status:
        entry["status"] = status
    _append_once(items, entry, key=("phase", "detail"))
    return result


# --------------------------------------------------------------------------- #
# 阶段实现
# --------------------------------------------------------------------------- #
def _do_init(input_dir, output_dir, work_dir):
    os.makedirs(work_dir, exist_ok=True)
    os.makedirs(output_dir, exist_ok=True)
    result = _load_result(output_dir)
    inv = core.discover_input(input_dir)
    case_id = _case_id(input_dir, inv)

    result.setdefault("case_id", case_id)
    result.setdefault("status", "in_progress")
    result.setdefault("runtime", {})
    result["runtime"].setdefault("phase_order", [])
    result["runtime"].setdefault("request_budget", 64)
    result["runtime"].setdefault("time_budget_seconds", 900)

    # 契约：case.json 的 output_contract 优先，否则用规范三字段。
    contract = {}
    if inv.get("case_json"):
        case_obj, cerr = core.read_json_robust(inv["case_json"])
        if isinstance(case_obj, dict):
            oc = case_obj.get("output_contract")
            if isinstance(oc, dict):
                contract = oc
        else:
            _append_once(result.setdefault("errors", []),
                         {"code": "bad_case_json",
                          "detail": "%s: %s" % (inv["case_json"], cerr or "unparsable")})
            _append_once(result.setdefault("degradations", []),
                         {"code": "bad_case_json",
                          "detail": "falling back to canonical contract"})
    if not contract:
        contract = CANONICAL
    for key in contract:
        if key not in result:
            result[key] = None

    # 规范三字段补齐（null 填充骨架，已有内容保留）。
    for key, skeleton in CANONICAL.items():
        if result.get(key) is None:
            result[key] = json_copy(skeleton)
        elif key in ("evidence_map", "render_record") and isinstance(result[key], dict):
            for sub, default in skeleton.items():
                result[key].setdefault(sub, default)
        elif key == "presentation" and isinstance(result[key], dict):
            for sub, default in skeleton.items():
                result[key].setdefault(sub, default)

    # sources（稳定：case.json -> task.md -> materials 排序序）。
    sources = []
    if inv.get("case_json"):
        sources.append({"rel": "case.json", "path": inv["case_json"], "kind": "data"})
    if inv.get("task_md"):
        sources.append({"rel": "task.md", "path": inv["task_md"], "kind": "markdown"})
    sources += [{"rel": m["rel"], "path": m["path"], "kind": m["kind"],
                 "size_bytes": m["size_bytes"], "sha256": m["sha256"]}
                for m in inv["materials"]]
    result["sources"] = sources

    for k in ("uncertainty", "pending_human", "errors", "degradations"):
        result.setdefault(k, [])
    result.setdefault("change_log", [])

    # 无任何输入时如实标注 insufficient_evidence，不编造。
    if not inv.get("case_json") and not inv.get("task_md") and not inv.get("materials"):
        result["status"] = "insufficient_evidence"
        _append_once(result.setdefault("uncertainty", []),
                     {"code": "no_input",
                      "detail": "no case.json / task.md / materials found under %s" % input_dir})

    if inv["errors"]:
        for e in inv["errors"]:
            _append_once(result.setdefault("errors", []), e)

    result = _log(result, "init", "落盘合法 partial 骨架与输入清单")
    _save_result(output_dir, result)

    core.write_json(os.path.join(work_dir, "input_inventory.json"), inv)

    # build_manifest：输入内容哈希清单，用于检测输入变化与复现。
    manifest = {
        "schema": "build-manifest/v1",
        "case_id": case_id,
        "files": [{"rel": m["rel"], "sha256": m["sha256"],
                   "size_bytes": m["size_bytes"]}
                  for m in inv["materials"]],
    }
    if inv.get("case_json"):
        h, size = core.sha256_file(inv["case_json"])
        manifest["files"].append({"rel": "case.json", "sha256": h, "size_bytes": size})
    if inv.get("task_md"):
        h, size = core.sha256_file(inv["task_md"])
        manifest["files"].append({"rel": "task.md", "sha256": h, "size_bytes": size})
    manifest["files"] = sorted(manifest["files"], key=lambda x: x["rel"])
    core.write_json(os.path.join(work_dir, "build_manifest.json"), manifest)
    return 0


def _do_evidence(input_dir, output_dir, work_dir):
    os.makedirs(work_dir, exist_ok=True)
    os.makedirs(output_dir, exist_ok=True)
    result = _load_result(output_dir)
    em = result.setdefault("evidence_map", {})
    em.setdefault("schema", "evidence-map/v2")
    em.setdefault("pages", [])

    # 1) 收集提取文本（work/extracted/*.txt），稳定排序，构建按文件名关键词匹配的索引。
    extracted = {}
    ext_dir = os.path.join(work_dir, "extracted")
    if os.path.isdir(ext_dir):
        for fn in sorted(os.listdir(ext_dir)):
            fp = os.path.join(ext_dir, fn)
            if not fn.lower().endswith(".txt"):
                continue
            text, _err = core.read_text_robust(fp)
            if text is not None:
                extracted[fn] = text

    # 2) 若存在 work/evidence_draft.json（Agent 写的 claim+quote 草稿），并入 result。
    draft = None
    draft_path = os.path.join(work_dir, "evidence_draft.json")
    if os.path.isfile(draft_path):
        draft, _err = core.read_json_robust(draft_path)
        if isinstance(draft, dict) and isinstance(draft.get("pages"), list):
            pages = draft["pages"]
            if not em["pages"]:
                em["pages"] = json_copy(pages)
            result = _log(result, "evidence", "并入 evidence_draft.json")

    # 3) 对每条 evidence 的 quote 做确定性定位，补齐 locator/verbatim/confidence。
    pending = []
    resolved = 0
    for page in em["pages"]:
        for claim in page.get("claims", []):
            for ev in claim.get("evidence", []):
                quote = ev.get("quote")
                if not quote:
                    ev.setdefault("found", False)
                    continue
                old_loc = ev.get("locator") if isinstance(ev.get("locator"), dict) else {}
                source = old_loc.get("source")
                text = None
                if source:
                    for fn, t in extracted.items():
                        if _source_matches(fn, source):
                            text = t
                            break
                if text is None and extracted:
                    text = max(extracted.values(), key=len)  # 确定性回退：最长文本
                if text is None:
                    pending.append({"claim_id": claim.get("claim_id"),
                                    "quote": quote,
                                    "detail": "no extracted text available"})
                    ev.setdefault("found", False)
                    continue
                loc = core.locate_evidence(text, quote)
                # 组织为嵌套 locator（source/page/line_start/line_end/char_start/char_end）。
                ev["locator"] = {
                    "source": source or "work/extracted/*.txt",
                    "page": old_loc.get("page"),
                    "line_start": loc.get("line_start"),
                    "line_end": loc.get("line_end"),
                    "char_start": loc.get("char_start"),
                    "char_end": loc.get("char_end"),
                }
                ev["quote"] = quote
                ev["verbatim"] = loc["verbatim"]
                ev["found"] = loc["found"]
                ev["matcher"] = loc["matcher"]
                ev["confidence"] = loc["confidence"]
                ev["score"] = loc["score"]
                if loc["found"]:
                    resolved += 1
                else:
                    pending.append({"claim_id": claim.get("claim_id"),
                                    "quote": quote, "detail": "quote not located"})

    em.setdefault("stats", {})
    em["stats"]["resolved"] = resolved
    em["stats"]["pending"] = len(pending)
    for p in pending:
        _append_once(result.setdefault("pending_human", []), p)
    if pending:
        _append_once(result.setdefault("uncertainty", []),
                     {"code": "evidence_unlocated", "detail": "%d quotes pending" % len(pending)})

    result = _log(result, "evidence", "确定性证据定位：%d resolved / %d pending" % (resolved, len(pending)))
    _save_result(output_dir, result)
    return 0


def _source_matches(filename, source):
    """按文件名关键词确定性匹配：忽略扩展与大小写。"""
    a = os.path.splitext(filename)[0].lower()
    b = os.path.splitext(os.path.basename(source))[0].lower()
    if a == b:
        return True
    return (a and b) and (a in b or b in a)


def _do_validate(input_dir, output_dir, work_dir, artifacts):
    os.makedirs(work_dir, exist_ok=True)
    os.makedirs(output_dir, exist_ok=True)
    result = _load_result(output_dir)
    rr = result.setdefault("render_record", {})
    checks = rr.setdefault("checks", [])

    # 1) 产物魔数与 pptx 结构。
    magic_checks = []
    pptx = artifacts.get("pptx")
    pdf = artifacts.get("pdf")
    pngs = artifacts.get("pngs") or []
    if pptx:
        magic_checks.append(core.check_magic(pptx))
        integ = core.pptx_integrity(pptx)
        rr["integrity"] = integ
        checks.append({"code": "pptx_integrity", "slide_count": integ.get("slide_count"),
                       "slide_layout_map": integ.get("slide_layout_map"),
                       "layout_master_map": integ.get("layout_master_map"),
                       "integrity_ok": integ.get("integrity_ok"),
                       "errors": integ.get("errors")})
        rr["overflow_scan"] = core.pptx_overflow_scan(pptx)
    if pdf:
        magic_checks.append(core.check_magic(pdf))
    for p in pngs:
        magic_checks.append(core.check_magic(p))
    if magic_checks:
        checks.append({"code": "magic", "items": magic_checks})

    # 2) 确定性密封复核（未密封时给出预期哈希，不判失败）。
    det = result.get("determinism")
    if isinstance(det, dict):
        ok, stored, recomputed = core.determinism_verify(result)
    else:
        obj2 = dict(result)
        obj2.pop("determinism", None)
        recomputed = core.content_sha(obj2)
        ok, stored = None, None
    checks.append({"code": "determinism", "verified": ok,
                   "stored_sha": stored, "recomputed_sha": recomputed})

    # 3) 页面计划与证据映射的契约完整性检查。
    n_pages = len(result.get("evidence_map", {}).get("pages", []))
    n_plan = len(result.get("presentation", {}).get("page_plan", []))
    checks.append({"code": "contract", "evidence_pages": n_pages,
                   "page_plan_entries": n_plan})

    result = _log(result, "validate", "魔数/pptx 继承链/确定性密封复核完成")
    _save_result(output_dir, result)
    return 0


def _do_finalize(input_dir, output_dir, work_dir):
    os.makedirs(work_dir, exist_ok=True)
    os.makedirs(output_dir, exist_ok=True)
    result = _load_result(output_dir)
    result = _log(result, "finalize", "确定性密封与 run_record 落盘")
    result, sha = core.determinism_seal(result)
    _save_result(output_dir, result)

    run_record = {
        "schema": "run-record/v1",
        "case_id": result.get("case_id"),
        "content_sha": sha,
        "started_at": core.now_iso(),
        "python": sys.version.split()[0],
        "platform": sys.platform,
    }
    core.write_json(os.path.join(work_dir, "run_record.json"), run_record)
    return 0


def json_copy(obj):
    """确定性深拷贝（经 JSON 往返），避免共享可变引用。"""
    import json as _json
    return _json.loads(_json.dumps(obj, ensure_ascii=False))


# --------------------------------------------------------------------------- #
# 调度
# --------------------------------------------------------------------------- #
def run_phase(phase, input_dir, output_dir, work_dir, artifacts=None):
    artifacts = artifacts or {}
    try:
        if phase == "init":
            code = _do_init(input_dir, output_dir, work_dir)
        elif phase == "evidence":
            code = _do_evidence(input_dir, output_dir, work_dir)
        elif phase == "validate":
            code = _do_validate(input_dir, output_dir, work_dir, artifacts)
        elif phase == "finalize":
            code = _do_finalize(input_dir, output_dir, work_dir)
        else:
            return 2
        return code
    except Exception as e:  # 尽力落盘：异常不向上抛，保留部分结果。
        result = _load_result(output_dir)
        _append_once(result.setdefault("errors", []),
                     {"code": "phase_exception", "phase": phase, "detail": str(e)})
        result["status"] = "partial"
        result = _log(result, phase, "异常：%s" % e, status="partial")
        try:
            _save_result(output_dir, result)
        except OSError:
            pass
        return 1


def main(argv=None):
    p = argparse.ArgumentParser(description="确定性学术 PPT 编排入口")
    p.add_argument("--phase", choices=["init", "evidence", "validate", "finalize"],
                   default="init", help="阶段；缺省 init（安全落骨架）")
    p.add_argument("--input", default="/input")
    p.add_argument("--output", default="/app/output")
    p.add_argument("--work", default="/app/work")
    p.add_argument("--pptx", default=None)
    p.add_argument("--pdf", default=None)
    p.add_argument("--png", default=None, nargs="*")
    args = p.parse_args(argv)
    artifacts = {"pptx": args.pptx, "pdf": args.pdf, "pngs": args.png}
    return run_phase(args.phase, args.input, args.output, args.work, artifacts)


if __name__ == "__main__":
    sys.exit(main())
