#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""selftest.py — 自检（纯标准库，纯临时目录运行，不产生正式测试产物）。

覆盖四类健壮性断言，对应 SKILL.md 第 5 节的自检清单：
  1. 空输入目录 -> 合法 partial 结果（insufficient_evidence），exit 0；
  2. 坏 JSON / 坏编码 -> 记入 errors/degradations，继续处理其余材料；
  3. 合成最小案例 -> init/evidence/validate/finalize 全链路可跑，证据定位正确；
  4. 重复运行幂等 -> 关键字段稳定、change_log 去重。

运行：python scripts/selftest.py   （exit 0 = 通过）
"""
from __future__ import annotations

import importlib.util
import json
import os
import shutil
import sys
import tempfile
import traceback

HERE = os.path.dirname(os.path.abspath(__file__))
if HERE not in sys.path:
    sys.path.insert(0, HERE)

import core_impl as core  # noqa: E402


def _load_main():
    spec = importlib.util.spec_from_file_location(
        "main_under_test", os.path.join(HERE, "main.py"))
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


MAIN = _load_main()
PASS = []
FAIL = []


def check(name, cond, detail=""):
    if cond:
        PASS.append(name)
        print("  [PASS] %s %s" % (name, detail))
    else:
        FAIL.append(name)
        print("  [FAIL] %s %s" % (name, detail))


def run_case(case):
    """构造临时输入，执行 main.py 的 all 流程，返回 (result, dirs)。"""
    base = tempfile.mkdtemp(prefix="selftest_")
    inp = os.path.join(base, "input")
    out = os.path.join(base, "output")
    work = os.path.join(base, "work")
    case(inp)
    rc = MAIN.main(["--input", inp, "--output", out, "--work", work])
    result, _err = core.read_json_robust(os.path.join(out, "result.json"))
    return rc, result, {"base": base, "input": inp, "output": out, "work": work}


def case_empty(inp):
    os.makedirs(inp, exist_ok=True)


def case_bad_json(inp):
    os.makedirs(inp, exist_ok=True)
    with open(os.path.join(inp, "case.json"), "w", encoding="utf-8") as fh:
        fh.write('{"case_id": "c1", "broken": ')  # 截断的坏 JSON
    with open(os.path.join(inp, "task.md"), "w", encoding="utf-8") as fh:
        fh.write("challenge_id: `ppt-selftest`\n")


def case_minimal(inp):
    os.makedirs(inp, exist_ok=True)
    os.makedirs(os.path.join(inp, "materials"), exist_ok=True)
    with open(os.path.join(inp, "case.json"), "w", encoding="utf-8") as fh:
        json.dump({"case_id": "syn-001",
                   "output_contract": {"presentation": {}, "evidence_map": {},
                                       "render_record": {}}}, fh, ensure_ascii=False)
    with open(os.path.join(inp, "task.md"), "w", encoding="utf-8") as fh:
        fh.write("# 任务\nchallenge_id: `ppt-selftest`\n")
    paper = ("研究方法采用随机对照试验，共纳入 120 名受试者。\n"
             "结果显示干预组较对照组显著改善（p=0.03）。\n"
             "局限性在于随访时间仅 6 个月。\n")
    with open(os.path.join(inp, "materials", "paper.txt"), "w", encoding="utf-8") as fh:
        fh.write(paper)
    return paper


def run_minimal_and_prepare(work, paper):
    """在最小案例基础上写 page_plan.json 与 extracted 文本，用于 evidence 阶段。"""
    os.makedirs(os.path.join(work, "extracted"), exist_ok=True)
    with open(os.path.join(work, "extracted", "paper.txt"), "w", encoding="utf-8") as fh:
        fh.write(paper)
    plan = {"pages": [{
        "index": 1, "title": "方法", "layout": "Title and Content",
        "refs": ["fig:1"], "text_boxes": [{
            "text": "研究方法采用随机对照试验，共纳入 120 名受试者。",
            "chars_per_line": 30, "box_lines": 2, "min_font_pt": 12}],
        "claims": [{
            "claim_id": "p1c1", "claim": "研究为随机对照试验，纳入 120 人",
            "type": "method", "status": "verified", "source": "paper.txt",
            "evidence": [{
                "locator": {"source": "paper.txt"},
                "quote": "研究方法采用随机对照试验，共纳入 120 名受试者。",
                "verbatim": True, "confidence": "high", "matcher": "manual", "score": 1.0,
            }],
        }],
    }]}
    with open(os.path.join(work, "page_plan.json"), "w", encoding="utf-8") as fh:
        json.dump(plan, fh, ensure_ascii=False)
    return plan


def main():
    print("== selftest: academic-slides-timed-budget ==")

    # 1. 空输入
    rc, res, dirs = run_case(case_empty)
    check("empty_input_exit0", rc == 0, "rc=%s" % rc)
    check("empty_input_status", res.get("status") == "insufficient_evidence",
          "status=%s" % res.get("status"))
    check("empty_input_has_caseid", bool(res.get("case_id")), "case_id=%s" % res.get("case_id"))
    shutil.rmtree(dirs["base"], ignore_errors=True)

    # 2. 坏 JSON
    rc, res, dirs = run_case(case_bad_json)
    check("bad_json_exit0", rc == 0, "rc=%s" % rc)
    check("bad_json_errors", any(e.get("code") == "bad_case_json" for e in res.get("errors", [])),
          "errors=%s" % res.get("errors"))
    check("bad_json_caseid_fallback", res.get("case_id") == "ppt-selftest",
          "case_id=%s" % res.get("case_id"))
    shutil.rmtree(dirs["base"], ignore_errors=True)

    # 3. 合成最小案例全链路
    paper = None
    def make_min(inp):
        nonlocal paper
        paper = case_minimal(inp)
    rc, res, dirs = run_case(make_min)
    run_minimal_and_prepare(dirs["work"], paper)
    # 单独再跑 evidence/validate/finalize，补上证据与校验。
    MAIN.main(["--input", dirs["input"], "--output", dirs["output"], "--work", dirs["work"],
               "--phase", "evidence"])
    MAIN.main(["--input", dirs["input"], "--output", dirs["output"], "--work", dirs["work"],
               "--phase", "finalize"])
    res2, _ = core.read_json_robust(os.path.join(dirs["output"], "result.json"))
    check("minimal_contract_fields", all(k in res2 for k in
          ("case_id", "status", "presentation", "evidence_map", "render_record",
           "sources", "uncertainty", "pending_human", "change_log", "runtime")))
    check("minimal_evidence_pages", len(res2.get("evidence_map", {}).get("pages", [])) == 1,
          "pages=%s" % len(res2.get("evidence_map", {}).get("pages", [])))
    ev = res2["evidence_map"]["pages"][0]["claims"][0]["evidence"][0]
    check("minimal_evidence_quote", ev.get("quote") ==
          "研究方法采用随机对照试验，共纳入 120 名受试者。", "quote=%s" % ev.get("quote"))
    check("minimal_budget_present", "budget" in res2.get("runtime", {}),
          "budget keys=%s" % list((res2.get("runtime", {}).get("budget") or {}).keys()))
    check("minimal_checkpoints", len(res2.get("runtime", {}).get("checkpoints", [])) >= 2)
    shutil.rmtree(dirs["base"], ignore_errors=True)

    # 4. 幂等：init 连续跑两次，关键字段稳定、change_log 去重。
    base = tempfile.mkdtemp(prefix="selftest_idem_")
    inp = os.path.join(base, "input"); out = os.path.join(base, "output"); work = os.path.join(base, "work")
    os.makedirs(inp, exist_ok=True)
    MAIN.main(["--input", inp, "--output", out, "--work", work, "--phase", "init"])
    res_a, _ = core.read_json_robust(os.path.join(out, "result.json"))
    MAIN.main(["--input", inp, "--output", out, "--work", work, "--phase", "init"])
    res_b, _ = core.read_json_robust(os.path.join(out, "result.json"))
    check("idempotent_caseid", res_a.get("case_id") == res_b.get("case_id"))
    check("idempotent_changelog_dedup", res_a.get("change_log") == res_b.get("change_log"),
          "init 两遍 change_log 应完全一致（去重）")
    check("idempotent_sources", res_a.get("sources") == res_b.get("sources"))
    shutil.rmtree(base, ignore_errors=True)

    # 5. 核心函数单元断言。
    loc, lerr = core.find_quote("第一行\n第二行 数值 123", "第二行 数值 123")
    check("find_quote_ok", lerr is None and loc["line_start"] == 2, "loc=%s err=%s" % (loc, lerr))
    _, lerr2 = core.find_quote("abc", "不存在的内容")
    check("find_quote_miss", lerr2 == "not_found", "err=%s" % lerr2)
    kind, ok, _ = core.magic_check(__file__)
    check("magic_unknown_py", kind is None and ok is False, "kind=%s ok=%s" % (kind, ok))
    rep, oerr = core.overflow_heuristic("短文本", 30, 4)
    check("overflow_false", oerr is None and rep["overflow"] is False)

    print("\n== 结果：%d 通过 / %d 失败 ==" % (len(PASS), len(FAIL)))
    if FAIL:
        print("失败项：%s" % ", ".join(FAIL))
        return 1
    print("selftest 全部通过，退出码 0。")
    return 0


if __name__ == "__main__":
    try:
        sys.exit(main())
    except Exception:  # noqa: BLE001
        traceback.print_exc()
        sys.exit(1)
