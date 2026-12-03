#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""main.py — slides-01 阶段门控流水线 CLI（纯标准库）。

阶段：init → ingest → plan → validate → render → verify → finalize。
每阶段读写 /app/work 检查点，可重入；finalize 无条件尝试落盘 result.json。
退出码：0=成功/已落盘；1=业务失败（已写 errors）；2=未捕获异常。
"""

from __future__ import annotations

import argparse
import json
import shutil
import subprocess
import sys
import time
from pathlib import Path
from typing import Any, Dict, List, Optional, Tuple

import deck as DK
import render as RD

try:
    sys.stdout.reconfigure(encoding="utf-8", errors="replace")
    sys.stderr.reconfigure(encoding="utf-8", errors="replace")
except (AttributeError, ValueError):
    pass

STARTED_AT = time.time()

DEFAULT_INPUT = Path("/input")
DEFAULT_OUTPUT = Path("/app/output")
DEFAULT_WORK = Path("/app/work")

STAGES = ("init", "ingest", "plan", "validate", "render", "verify", "finalize")


# ---- 小工具 ----

def _p(dest: Optional[str], default: Path) -> Path:
    if not dest:
        return default
    p = Path(dest)
    return p if p.is_absolute() else Path.cwd() / p


def _load_case(root: Path) -> Tuple[Any, List[str]]:
    case, err = DK.read_json(root / "case.json")
    if err:
        return {}, [f"case.json unavailable: {err}"]
    if not isinstance(case, dict):
        return {}, ["case.json 不是 JSON 对象"]
    return case, []


def _write_json(path: Path, obj: Any) -> bool:
    try:
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(json.dumps(obj, ensure_ascii=False, indent=2), encoding="utf-8")
        return True
    except OSError as e:
        print(f"[error] write {path}: {e}", file=sys.stderr)
        return False


def _checkpoint(work: Path, stage: str) -> None:
    (work / f".stage.{stage}.ok").write_text(f"{time.time()}\n", encoding="utf-8")


def _done(work: Path, stage: str) -> bool:
    return (work / f".stage.{stage}.ok").exists()


def _find_template(root: Path) -> Optional[Path]:
    for p in sorted(root.rglob("*.pptx")):
        if "output" not in p.parts and "work" not in p.parts:
            return p
    return None


# ---- 阶段实现 ----

def stage_init(args) -> int:
    input_root = _p(getattr(args, "input", None), DEFAULT_INPUT)
    output = _p(getattr(args, "output", None), DEFAULT_OUTPUT)
    work = _p(getattr(args, "work", None), DEFAULT_WORK)
    case, errs = _load_case(input_root)
    init_status = "input_error" if errs else "partial"
    result = DK.scaffold_result(case, status=init_status)
    for e in errs:
        result.setdefault("errors", []).append(e)
    result["change_log"].append({"stage": "init", "note": "scaffold 落盘 result 骨架",
                                 "seconds": round(time.time() - STARTED_AT, 1)})
    output.mkdir(parents=True, exist_ok=True)
    work.mkdir(parents=True, exist_ok=True)
    ok = _write_json(output / "result.json", result)
    case_id, keys, degraded = DK.discover_contract(case)
    manifest = {
        "case_id": case_id, "contract_keys": keys, "contract_degraded": degraded,
        "materials": DK.inventory_input(input_root), "errors": errs,
    }
    _write_json(work / "case_manifest.json", manifest)
    _checkpoint(work, "init")
    print(json.dumps({"ok": ok, "case_id": case_id, "status": result.get("status"),
                      "contract_keys": keys,
                      "result": str(output / "result.json")}, ensure_ascii=False))
    return 0 if ok else 1


def stage_ingest(args) -> int:
    input_root = _p(getattr(args, "input", None), DEFAULT_INPUT)
    work = _p(getattr(args, "work", None), DEFAULT_WORK)
    work.mkdir(parents=True, exist_ok=True)
    manifest_path = work / "case_manifest.json"
    manifest, err = DK.read_json(manifest_path)
    if err or not isinstance(manifest, dict):
        manifest = {"materials": DK.inventory_input(input_root)}
    extracted_dir = work / "extracted"
    extracted_dir.mkdir(parents=True, exist_ok=True)
    degs: List[str] = []
    extracted: Dict[str, str] = {}
    for it in manifest.get("materials") or []:
        if it.get("kind") == "pdf" and not it.get("oversize"):
            src = input_root / it["path"]
            dst = extracted_dir / (it["path"].replace("/", "__") + ".txt")
            pdftotext = shutil.which("pdftotext")
            if pdftotext and not dst.exists():
                try:
                    subprocess.run([pdftotext, str(src), str(dst)],
                                   check=False, timeout=120,
                                   stdout=subprocess.DEVNULL,
                                   stderr=subprocess.DEVNULL)
                except (OSError, subprocess.SubprocessError) as e:
                    degs.append(f"pdftotext {it['path']}: {e}")
            if not dst.exists():
                degs.append(f"{it['path']} 未本地抽取，需平台 pdf-text-tool 抽真实文本")
            else:
                extracted[it["path"]] = str(dst)
        elif it.get("kind") == "text" and not it.get("oversize"):
            text, err = DK.read_text(input_root / it["path"])
            if err:
                degs.append(f"{it['path']}: {err}")
            else:
                extracted[it["path"]] = "inline:" + it["path"]
    manifest["extracted"] = extracted
    manifest["degradations"] = degs
    _write_json(manifest_path, manifest)
    _checkpoint(work, "ingest")
    print(json.dumps({"ok": True, "extracted": extracted, "degradations": degs},
                     ensure_ascii=False))
    return 0


def stage_plan(args) -> int:
    input_root = _p(getattr(args, "input", None), DEFAULT_INPUT)
    work = _p(getattr(args, "work", None), DEFAULT_WORK)
    work.mkdir(parents=True, exist_ok=True)
    deck_path = work / "deck.json"
    if deck_path.exists():
        deck, err = DK.read_json(deck_path)
        if err is None and isinstance(deck, dict) and deck.get("slides"):
            print(json.dumps({"ok": True, "exists": True, "slides": len(deck["slides"])},
                             ensure_ascii=False))
            return 0
    case, _ = _load_case(input_root)
    case_id, _, _ = DK.discover_contract(case)
    tpl = _find_template(input_root)
    skeleton = {
        "schema": DK.SCHEMA_VERSION,
        "meta": {"case_id": case_id, "audience": "", "duration_min": 0,
                 "page_budget": 0, "template": (tpl.name if tpl else "")},
        "spine": [],
        "slides": [],
        "evidence_flat": [],
        "uncertainty": [],
        "pending_human": [],
    }
    ok = _write_json(deck_path, skeleton)
    _checkpoint(work, "plan")
    print(json.dumps({"ok": ok, "deck": str(deck_path),
                      "template": (tpl.name if tpl else None)}, ensure_ascii=False))
    return 0 if ok else 1


def stage_validate(args) -> int:
    work = _p(getattr(args, "work", None), DEFAULT_WORK)
    output = _p(getattr(args, "output", None), DEFAULT_OUTPUT)
    deck, err = DK.read_json(work / "deck.json")
    if err or not isinstance(deck, dict):
        print(json.dumps({"ok": False, "errors": [err or "deck.json 缺失/非对象"]},
                         ensure_ascii=False))
        return 1
    findings = DK.validate_deck(deck)
    result_path = output / "result.json"
    if result_path.is_file():
        res, rerr = DK.read_json(result_path)
        if rerr is None and isinstance(res, dict):
            keys = res.get("_contract_keys") or _keys_from_result(res)
            findings += DK.validate_result(res, keys)
    _write_json(work / "deck_findings.json", {"findings": findings})
    errors = [f for f in findings if f["level"] == "error"]
    print(json.dumps({"ok": not errors, "errors": len(errors),
                      "warnings": len(findings) - len(errors),
                      "findings": findings}, ensure_ascii=False, indent=2))
    return 0 if not errors else 1


def _keys_from_result(result: Dict[str, Any]) -> List[str]:
    keys = list(result.keys())
    for k in ("status", "sources", "uncertainty", "pending_human", "change_log",
              "runtime", "errors", "degradations", "evidence_map", "artifacts", "_envelope"):
        if k in keys:
            keys.remove(k)
    return keys


def stage_render(args) -> int:
    input_root = _p(getattr(args, "input", None), DEFAULT_INPUT)
    output = _p(getattr(args, "output", None), DEFAULT_OUTPUT)
    work = _p(getattr(args, "work", None), DEFAULT_WORK)
    deck, err = DK.read_json(work / "deck.json")
    if err or not isinstance(deck, dict):
        print(json.dumps({"ok": False, "errors": [err or "deck.json 缺失"]}, ensure_ascii=False))
        return 1
    findings = DK.validate_deck(deck)
    errors = [f for f in findings if f["level"] == "error"]
    if errors:
        print(json.dumps({"ok": False, "errors": errors}, ensure_ascii=False, indent=2))
        return 1
    preflight = DK.preflight(deck)
    _write_json(work / "layout_preflight.json", {"preflight": preflight})
    tpl = _find_template(input_root)
    out_path = output / "presentation.pptx"
    output.mkdir(parents=True, exist_ok=True)
    try:
        renderer = RD.DeckRenderer(template_path=tpl)
        ok, err2, info = renderer.build(deck, out_path)
    except ValueError as e:
        ok, err2, info = False, str(e), {}
    if not ok:
        print(json.dumps({"ok": False, "errors": [err2]}, ensure_ascii=False))
        return 1
    vok, verr, count = RD.verify_pptx(out_path)
    _write_json(work / "render_info.json", {"info": info, "verify": {"ok": vok, "err": verr,
                                                                     "slides": count}})
    _checkpoint(work, "render")
    print(json.dumps({"ok": vok, "slides": count, "inherited_template": info.get("inherited_template"),
                      "template": (tpl.name if tpl else None), "pptx_validate": verr,
                      "output": str(out_path)}, ensure_ascii=False))
    return 0 if vok else 1


def stage_verify(args) -> int:
    output = _p(getattr(args, "output", None), DEFAULT_OUTPUT)
    work = _p(getattr(args, "work", None), DEFAULT_WORK)
    pptx = output / "presentation.pptx"
    if not pptx.is_file():
        print(json.dumps({"ok": False, "errors": ["presentation.pptx 不存在"]}, ensure_ascii=False))
        return 1
    pdf = output / "presentation.pdf"
    res = RD.verify_deck(pptx, pdf if pdf.is_file() else None)
    _write_json(work / "verify.json", res)
    _checkpoint(work, "verify")
    print(json.dumps(res, ensure_ascii=False))
    return 0 if (res.get("pptx_ok") and res.get("pdf_match") is not False) else 1


def stage_finalize(args) -> int:
    input_root = _p(getattr(args, "input", None), DEFAULT_INPUT)
    output = _p(getattr(args, "output", None), DEFAULT_OUTPUT)
    work = _p(getattr(args, "work", None), DEFAULT_WORK)
    output.mkdir(parents=True, exist_ok=True)
    case, case_errs = _load_case(input_root)
    case_ok = bool(case)
    case_id, keys, _ = DK.discover_contract(case)

    result_path = output / "result.json"
    if result_path.is_file():
        result, err = DK.read_json(result_path)
        result = result if isinstance(result, dict) else DK.scaffold_result(case)
    else:
        result = DK.scaffold_result(case, status="partial")

    deck, derr = DK.read_json(work / "deck.json")
    deck = deck if isinstance(deck, dict) else None
    findings = DK.validate_deck(deck) if deck else []
    errors = [f for f in findings if f["level"] == "error"]
    warnings = [f for f in findings if f["level"] == "warning"]

    verify = None
    vread, _ = DK.read_json(work / "verify.json")
    if isinstance(vread, dict):
        verify = vread
    render_info, _ = DK.read_json(work / "render_info.json")
    if not isinstance(render_info, dict):
        render_info = {}

    status = _compute_status(case_ok, deck, errors, verify)

    pptx = output / "presentation.pptx"
    pdf = output / "presentation.pdf"
    contract_fill = {
        "case_id": case_id,
        "status": status,
        "editable_source": "presentation.pptx" if pptx.is_file() else None,
        "export_artifact": "presentation.pdf" if pdf.is_file() else None,
        "content_map": _content_map(deck),
        "compliance_checks": _compliance_checks(deck, findings, verify, render_info),
        "exceptions": _degradations(case_errs, deck, verify, render_info),
    }
    for k, v in contract_fill.items():
        if k in result:
            result[k] = v

    srcs = _sources(deck)
    contract_key_set = set(keys)
    for k, v in (
        ("status", status), ("sources", srcs),
        ("uncertainty", (deck or {}).get("uncertainty") or []),
        ("pending_human", (deck or {}).get("pending_human") or []),
        ("evidence_map", _evidence_map(deck)),
        ("runtime", {"python": "stdlib", "schema": DK.SCHEMA_VERSION,
                     "seconds": round(time.time() - STARTED_AT, 1)}),
        ("artifacts", {"editable_source": "presentation.pptx" if pptx.is_file() else None,
                       "export_artifact": "presentation.pdf" if pdf.is_file() else None,
                       "report": "report.md"}),
    ):
        DK._set_envelope(result, k, v, contract_keys=contract_key_set)

    result["change_log"].append({"stage": "finalize", "status": status,
                                 "slides": len((deck or {}).get("slides") or []),
                                 "seconds": round(time.time() - STARTED_AT, 1)})
    for e in case_errs:
        if e not in result.setdefault("errors", []):
            result["errors"].append(e)
    degs = _degradations(case_errs, deck, verify, render_info)
    if degs:
        result.setdefault("degradations", []).extend([d for d in degs if d not in
                                                      result["degradations"]])

    ok = _write_json(result_path, result)
    report = _build_report(result, deck, findings, verify, render_info)
    try:
        (output / "report.md").write_text(report, encoding="utf-8")
    except OSError as e:
        print(f"[error] report.md: {e}", file=sys.stderr)
    _checkpoint(work, "finalize")
    print(json.dumps({"ok": ok, "case_id": case_id, "status": status,
                      "slides": len((deck or {}).get("slides") or []),
                      "result": str(result_path)}, ensure_ascii=False))
    return 0 if ok else 1


# ---- 状态 / 内容聚合 ----

def _compute_status(case_ok: bool, deck: Optional[Dict[str, Any]],
                    errors: List[Dict[str, str]], verify: Optional[Dict[str, Any]]) -> str:
    if not case_ok:
        return "input_error"
    if not deck or not (deck.get("slides") or []):
        return "insufficient_evidence"
    if errors:
        hard = {f["code"] for f in errors}
        if hard & {"deck.slides_empty", "slide.no_evidence", "evidence.missing",
                   "slide.claim", "slide.role"}:
            return "insufficient_evidence"
        return "partial"
    if not verify or not verify.get("pptx_ok"):
        return "partial"
    if verify.get("pdf_match") is False:
        return "partial"
    return "ok"


def _content_map(deck: Optional[Dict[str, Any]]) -> List[Dict[str, Any]]:
    out = []
    for s in (deck or {}).get("slides") or []:
        out.append({
            "index": s.get("index"), "role": s.get("role"),
            "title": s.get("title") or s.get("claim"), "claim": s.get("claim"),
            "points": s.get("points") or [],
            "figure_refs": s.get("figure_refs") or [],
            "speaker_notes": s.get("speaker_notes") or "",
            "evidence_refs": [e.get("source_id") if isinstance(e, dict) else e
                              for e in (s.get("evidence") or [])],
        })
    return out


def _evidence_map(deck: Optional[Dict[str, Any]]) -> List[Dict[str, Any]]:
    out = []
    flat = (deck or {}).get("evidence_flat") or []
    flat_by_id = {e["id"]: e for e in flat if isinstance(e, dict) and e.get("id")}
    for s in (deck or {}).get("slides") or []:
        evs = []
        for e in (s.get("evidence") or []):
            if isinstance(e, str):
                e = flat_by_id.get(e, {})
            if isinstance(e, dict):
                evs.append({k: e.get(k) for k in
                            ("id", "source_id", "locator", "quote", "kind", "fidelity",
                             "uncertain", "source_conflict", "conflict_note")})
        out.append({
            "page_id": s.get("index"), "role": s.get("role"), "claim": s.get("claim"),
            "numeric_inference": bool(s.get("numeric_inference")),
            "evidence": evs,
        })
    return out


def _sources(deck: Optional[Dict[str, Any]]) -> List[str]:
    seen = []
    for s in (deck or {}).get("slides") or []:
        for e in (s.get("evidence") or []):
            if isinstance(e, dict) and e.get("source_id") and e["source_id"] not in seen:
                seen.append(e["source_id"])
    return seen


def _compliance_checks(deck: Optional[Dict[str, Any]], findings: List[Dict[str, str]],
                       verify: Optional[Dict[str, Any]], render_info: Dict[str, Any]) -> List[Dict[str, Any]]:
    errs = [f for f in findings if f["level"] == "error"]
    warns = [f for f in findings if f["level"] == "warning"]
    checks = [
        {"name": "deck_schema", "passed": bool(deck and deck.get("schema") == DK.SCHEMA_VERSION)},
        {"name": "every_slide_evidence", "passed": not any(
            f["code"] == "slide.no_evidence" for f in errs)},
        {"name": "numeric_verbatim", "passed": not any(
            f["code"] == "slide.numeric_unbacked" for f in errs)},
        {"name": "role_in_set", "passed": not any(f["code"] == "slide.role" for f in errs)},
        {"name": "pptx_valid", "passed": bool(verify and verify.get("pptx_ok"))},
        {"name": "pdf_page_match", "passed": bool(verify and verify.get("pdf_match") is True)},
        {"name": "template_inherited",
         "passed": bool(render_info.get("info", {}).get("inherited_template"))},
        {"name": "layout_preflight_clean", "passed": len(warns) == 0},
    ]
    return checks


def _degradations(case_errs: List[str], deck: Optional[Dict[str, Any]],
                  verify: Optional[Dict[str, Any]], render_info: Dict[str, Any]) -> List[str]:
    degs: List[str] = list(case_errs)
    if not render_info.get("info", {}).get("inherited_template"):
        degs.append("未提供模板：使用内置最小 16:9 deck（字体/配色为主题默认），模板继承项为否")
    if verify is not None and not verify.get("pptx_ok"):
        degs.append(f"pptx 校验未通过：{verify.get('pptx_error')}")
    if verify is not None and verify.get("pdf_pages") in (None, -1):
        degs.append("未提供 presentation.pdf：PDF 页数一致性未核验，需平台 office-renderer 导出")
    elif verify is not None and verify.get("pdf_match") is False:
        degs.append(f"PDF 页数 {verify.get('pdf_pages')} ≠ pptx 页数 {verify.get('slides')}")
    return degs


def _build_report(result: Dict[str, Any], deck: Optional[Dict[str, Any]],
                  findings: List[Dict[str, str]], verify: Optional[Dict[str, Any]],
                  render_info: Dict[str, Any]) -> str:
    lines = [
        "# slides-01 运行报告", "",
        f"- case_id: `{result.get('case_id')}`",
        f"- status: `{result.get('status')}`",
        f"- schema: `{DK.SCHEMA_VERSION}`",
        f"- slides: {len((deck or {}).get('slides') or [])}",
        f"- 模板继承: {bool(render_info.get('info', {}).get('inherited_template'))}",
        f"- 运行秒数: {result.get('runtime', {}).get('seconds')}",
        "",
        "## 方法",
        "流水线 init→ingest→plan→validate→render→verify→finalize；deck.json 是唯一内容源。",
        "证据逐字命中检查：claim 数字/单位必须出现在 quote，否则标 numeric_inference。",
        "版面预检在渲染前完成（估算，容量假设见 layout_preflight.json）。",
        "",
        "## 校验",
    ]
    errs = [f for f in findings if f["level"] == "error"]
    warns = [f for f in findings if f["level"] == "warning"]
    lines.append(f"- errors: {len(errs)}；warnings: {len(warns)}")
    for f in errs[:20]:
        lines.append(f"  - [{f['code']}] {f['message']}")
    lines += ["", "## 限制 / 降级", ""]
    for d in result.get("degradations") or []:
        lines.append(f"- {d}")
    if (deck or {}).get("uncertainty"):
        lines += ["", "## 不确定性", ""]
        for u in deck["uncertainty"]:
            lines.append(f"- {u}")
    if (deck or {}).get("pending_human"):
        lines += ["", "## 待人工", ""]
        for p in deck["pending_human"]:
            lines.append(f"- {p}")
    lines += ["", "## 复跑", "",
              "```bash", "python3 -B scripts/main.py run --input /input --output /app/output --work /app/work",
              "python3 -B scripts/main.py self-test", "```", ""]
    return "\n".join(lines)


# ---- run：阶段门控流水线 ----

def cmd_run(args) -> int:
    resume = bool(getattr(args, "resume", False))
    force = bool(getattr(args, "force", False))
    final_rc = 0
    for stage in STAGES:
        if resume and not force and _done(_p(getattr(args, "work", None), DEFAULT_WORK), stage):
            print(f"[skip] {stage}")
            continue
        fn = STAGE_FN[stage]
        try:
            rc = fn(args)
        except Exception as e:  # noqa: BLE001 —— 任何阶段异常都不阻断 finalize 落盘
            print(f"[exception] {stage}: {e}", file=sys.stderr)
            rc = 2
        if stage == "finalize":
            final_rc = rc
        elif rc not in (0,):
            print(f"[stage] {stage} -> rc={rc}（继续，finalize 仍会落盘）")
    return final_rc


STAGE_FN = {
    "init": stage_init, "ingest": stage_ingest, "plan": stage_plan,
    "validate": stage_validate, "render": stage_render, "verify": stage_verify,
    "finalize": stage_finalize,
}


# ---- self-test：内置自检（合成演示输入，非正式案例） ----

def cmd_self_test(args) -> int:
    import tempfile

    checks: List[Tuple[str, bool, str]] = []
    def chk(name: str, cond: bool, note: str = "") -> None:
        checks.append((name, bool(cond), note))

    with tempfile.TemporaryDirectory(prefix="slides01_selftest_") as td:
        root = Path(td)
        inp = root / "input"; out = root / "output"; work = root / "work"
        (inp / "materials").mkdir(parents=True)
        (inp / "case.json").write_text(json.dumps({
            "case_id": "selftest-case",
            "output_contract": {
                "editable_source": {"type": "string"},
                "export_artifact": {"type": "string"},
                "content_map": {"type": "array"},
                "compliance_checks": {"type": "array"},
                "exceptions": {"type": "array"},
            },
        }, ensure_ascii=False), encoding="utf-8")
        (inp / "task.md").write_text(
            "# 自检演示任务（合成，非正式案例）\n听众 15 分钟，页数上限 4。\n", encoding="utf-8")
        demo_txt = ("Demo material: the method improved accuracy to 95.2% "
                    "with a runtime of 120 ms. Figure 3 shows the comparison.")
        (inp / "materials" / "demo.txt").write_text(demo_txt, encoding="utf-8")

        a = argparse.Namespace(input=str(inp), output=str(out), work=str(work))

        stage_init(a)
        chk("init.scaffold", (out / "result.json").is_file(), "result 骨架已落盘")
        r0, _ = DK.read_json(out / "result.json")
        chk("init.contract_keys",
            all(k in (r0 or {}) for k in ("case_id", "editable_source", "export_artifact",
                                          "content_map", "compliance_checks", "exceptions",
                                          "status", "sources", "uncertainty", "change_log")),
            "契约键 + 信封字段齐备")

        stage_plan(a)
        deck_path = work / "deck.json"
        deck, _ = DK.read_json(deck_path)
        deck["spine"] = [
            {"seq": 1, "role": "problem", "claim": "Accuracy needs improvement."},
            {"seq": 2, "role": "result", "claim": "Method reached 95.2% accuracy in 120 ms."},
            {"seq": 3, "role": "conclusion", "claim": "The method improves accuracy."},
        ]
        deck["slides"] = [
            {"index": 1, "role": "title", "claim": "Demo Title",
             "points": [], "evidence": [{
                 "source_id": "materials/demo.txt", "locator": "§1",
                 "quote": demo_txt, "kind": "text", "fidelity": "verbatim"}]},
            {"index": 2, "role": "problem", "claim": "Accuracy needs improvement.",
             "points": ["Baseline accuracy is lower"], "evidence": [{
                 "source_id": "materials/demo.txt", "locator": "§1",
                 "quote": demo_txt, "kind": "text", "fidelity": "verbatim"}]},
            {"index": 3, "role": "result", "claim": "Method reached 95.2% accuracy in 120 ms.",
             "points": ["95.2% accuracy", "120 ms runtime"], "figure_refs": ["Figure 3"],
             "speaker_notes": "强调：这是合成演示数据，仅用于自检。", "evidence": [{
                 "source_id": "materials/demo.txt", "locator": "§1 Fig 3",
                 "quote": "the method improved accuracy to 95.2% with a runtime of 120 ms",
                 "kind": "figure", "fidelity": "verbatim"}]},
        ]
        _write_json(deck_path, deck)
        findings = DK.validate_deck(deck)
        chk("validate.no_errors", not any(f["level"] == "error" for f in findings),
            str([f["code"] for f in findings if f["level"] == "error"]))

        stage_render(a)
        pptx = out / "presentation.pptx"
        vok, verr, count = RD.verify_pptx(pptx)
        chk("render.pptx_valid", vok and pptx.is_file(), verr or "")
        chk("render.slide_count", count == 3, f"slides={count}")

        # 合成 PDF（3 页），仅用于测试页数核验，非正式产物。
        pdf_bytes = b"%PDF-1.4\n"
        for i in range(1, 4):
            pdf_bytes += (f"1 0 obj\n<< /Type /Page /Parent 4 0 R >>\nendobj\n".encode())
        pdf_bytes += b"%%EOF\n"
        (out / "presentation.pdf").write_bytes(pdf_bytes)
        stage_verify(a)
        vres, _ = DK.read_json(work / "verify.json")
        chk("verify.pdf_match", (vres or {}).get("pdf_match") is True,
            f"pages={ (vres or {}).get('pdf_pages') }")

        stage_finalize(a)
        r1, _ = DK.read_json(out / "result.json")
        chk("finalize.status", (r1 or {}).get("status") in ("ok", "partial"),
            f"status={ (r1 or {}).get('status') }")
        chk("finalize.evidence_map", len((r1 or {}).get("evidence_map") or []) == 3,
            "每页一条 evidence_map 条目")
        chk("finalize.report", (out / "report.md").is_file(), "report.md 已生成")

        # 降级：空输入目录 → 仍写 result.json，input_error。
        empty = root / "empty_in"; empty.mkdir()
        empty_out = root / "empty_out"; empty_work = root / "empty_work"
        b = argparse.Namespace(input=str(empty), output=str(empty_out),
                               work=str(empty_work))
        stage_init(b)
        r2, _ = DK.read_json(empty_out / "result.json")
        chk("degrade.empty_input", (empty_out / "result.json").is_file()
            and (r2 or {}).get("status") == "input_error",
            f"status={ (r2 or {}).get('status') }")

    passed = sum(1 for _, ok, _ in checks if ok)
    total = len(checks)
    print(f"self-test: {passed}/{total} passed")
    for name, ok, note in checks:
        print(f"  [{'PASS' if ok else 'FAIL'}] {name}" + (f" — {note}" if note else ""))
    return 0 if passed == total else 1


# ---- CLI ----

def build_parser() -> argparse.ArgumentParser:
    p = argparse.ArgumentParser(
        prog="main.py",
        description="slides-01 阶段门控流水线（论文→学术 PPT，纯标准库）")
    common = argparse.ArgumentParser(add_help=False)
    common.add_argument("--input", help="输入目录（默认 /input）")
    common.add_argument("--output", help="输出目录（默认 /app/output）")
    common.add_argument("--work", help="工作目录（默认 /app/work）")
    sub = p.add_subparsers(dest="cmd")

    for name in ("init", "ingest", "plan", "validate", "render", "verify", "finalize"):
        sub.add_parser(name, help=f"执行 {name} 阶段", parents=[common])
    r = sub.add_parser("run", help="按序执行全部阶段", parents=[common])
    r.add_argument("--resume", action="store_true", help="跳过已有检查点的阶段")
    r.add_argument("--force", action="store_true", help="忽略检查点全量重跑")
    sub.add_parser("self-test", help="运行内置自检（合成演示输入）")
    return p


def main(argv: Optional[List[str]] = None) -> int:
    parser = build_parser()
    args = parser.parse_args(argv)
    if not getattr(args, "cmd", None):
        parser.print_help()
        return 0
    fn = {"run": cmd_run, "self-test": cmd_self_test, **STAGE_FN}.get(args.cmd)
    if fn is None:
        parser.print_help()
        return 2
    try:
        return fn(args)
    except Exception as e:  # noqa: BLE001
        print(f"unhandled: {e}", file=sys.stderr)
        return 2


if __name__ == "__main__":
    sys.exit(main())
