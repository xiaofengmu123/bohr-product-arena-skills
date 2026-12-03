#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""selftest.py — 交付前自检：校验 result.json 契约完整性 + 证据溯源 + 运行稳定性。

用法:
  python3 -B scripts/selftest.py --input /input/case.json --output /app/output/result.json
  python3 -B scripts/selftest.py --self-test      # 用临时骨架验证降级路径

退出码: 0 = 全部通过；1 = 存在未通过项。只检查结构契约与证据形态，不判定公式科学含义。
"""
import argparse
import json
import os
import shutil
import sys
import tempfile

ALLOWED_STATUS = ("ok", "partial", "insufficient_evidence", "input_error")
UNCERTAINTY_KEYS = ("not_reported", "conflicts", "low_confidence")


def load_json(path):
    try:
        with open(path, "r", encoding="utf-8-sig") as f:
            return json.load(f), None
    except (OSError, ValueError) as e:
        return None, str(e)


def contract_fields_from_case(case_path):
    if not case_path or not os.path.isfile(case_path):
        return ["answer"], None
    case, err = load_json(case_path)
    if err or not isinstance(case, dict):
        return ["answer"], err
    oc = case.get("output_contract")
    if oc is None:
        return ["answer"], None
    if isinstance(oc, dict):
        return sorted(str(k) for k in oc.keys()), None
    if isinstance(oc, list):
        out = []
        for x in oc:
            if isinstance(x, str):
                out.append(x)
            elif isinstance(x, dict):
                out.append(str(x.get("name") or x.get("field") or "answer"))
        return out or ["answer"], None
    if isinstance(oc, str):
        return [oc], None
    return ["answer"], None


def check_result(result, fields, case_id_hint):
    checks = []

    def add(name, ok, detail=""):
        checks.append({"item": name, "pass": bool(ok), "detail": detail})

    if not isinstance(result, dict):
        add("result_is_object", False, "result.json 顶层不是对象")
        return checks, False

    add("case_id_present", bool(result.get("case_id")), str(result.get("case_id")))
    add("case_id_is_str", isinstance(result.get("case_id"), str), type(result.get("case_id")).__name__)
    add("status_present", bool(result.get("status")), str(result.get("status")))
    add("status_valid", result.get("status") in ALLOWED_STATUS, str(result.get("status")))

    missing_fields = [f for f in fields if f not in result]
    add("all_contract_fields", not missing_fields, "缺 %s" % missing_fields if missing_fields else "齐全")

    src = result.get("sources")
    add("sources_is_list", isinstance(src, list), type(src).__name__)
    if isinstance(src, list):
        bad_src = [i for i, s in enumerate(src) if not isinstance(s, dict) or not s.get("locator") or not s.get("quote")]
        add("sources_have_locator_quote", not bad_src, "缺 locator/quote 项: %s" % (bad_src[:5] if bad_src else "无"))

    unc = result.get("uncertainty")
    add("uncertainty_is_object", isinstance(unc, dict), type(unc).__name__)
    if isinstance(unc, dict):
        missing_u = [k for k in UNCERTAINTY_KEYS if k not in unc]
        add("uncertainty_keys", not missing_u, "缺 %s" % missing_u if missing_u else "齐全")
        add("uncertainty_values_are_lists", all(isinstance(unc.get(k), list) for k in UNCERTAINTY_KEYS if k in unc), "")

    cl = result.get("change_log")
    add("change_log_is_list", isinstance(cl, list), type(cl).__name__)
    add("change_log_nonempty", bool(cl), "条数 %d" % (len(cl) if isinstance(cl, list) else 0))

    add("pending_human_is_list", isinstance(result.get("pending_human"), list), type(result.get("pending_human")).__name__)

    # 状态一致性：ok 时至少一个契约字段有实际值，避免“全 null 假 ok”
    if result.get("status") == "ok":
        filled = [f for f in fields if f in result and result[f] not in (None, [], "")]
        add("ok_has_filled_fields", bool(filled), "已填字段 %s" % (filled[:6] if filled else "无"))

    # 证据密度：非 trivial 数值结论应伴随来源
    if isinstance(src, list) and result.get("status") == "ok":
        add("ok_has_sources", bool(src), "sources 条数 %d" % len(src))

    return checks, all(c["pass"] for c in checks)


def run_self_test():
    """在临时目录构造骨架，验证契约检查与降级路径。"""
    tmp = tempfile.mkdtemp(prefix="selftest_")
    passed = True
    try:
        out_dir = os.path.join(tmp, "output")
        os.makedirs(out_dir, exist_ok=True)
        skeleton = {
            "case_id": "self-test-case",
            "status": "partial",
            "answer": None,
            "sources": [],
            "uncertainty": {"not_reported": ["demo"], "conflicts": [], "low_confidence": []},
            "pending_human": [],
            "change_log": [{"at": "2026-01-01T00:00:00Z", "stage": "0", "action": "skeleton"}],
        }
        path = os.path.join(out_dir, "result.json")
        with open(path, "w", encoding="utf-8") as f:
            json.dump(skeleton, f, ensure_ascii=False, indent=2)
        checks, ok = check_result(skeleton, ["answer"], "self-test-case")
        print("self-test checks:")
        for c in checks:
            print("  [%s] %s %s" % ("PASS" if c["pass"] else "FAIL", c["item"], c["detail"]))
        passed = ok
        # 坏 JSON 降级
        bad = os.path.join(out_dir, "bad.json")
        with open(bad, "w", encoding="utf-8") as f:
            f.write("{not valid json")
        _, err = load_json(bad)
        print("  [PASS] bad_json_detected (%s)" % err if err else "  [FAIL] bad_json_not_detected")
        passed = passed and err is not None
    finally:
        shutil.rmtree(tmp, ignore_errors=True)
    return 0 if passed else 1


def main(argv=None):
    ap = argparse.ArgumentParser(
        description="校验 result.json 契约与证据形态（交付前自检）",
        epilog="示例: python3 -B scripts/selftest.py --input /input/case.json --output /app/output/result.json",
    )
    ap.add_argument("--input", default="/input/case.json", help="case.json 路径")
    ap.add_argument("--output", default="/app/output/result.json", help="result.json 路径")
    ap.add_argument("--self-test", action="store_true", help="运行降级路径自检")
    args = ap.parse_args(argv)

    if args.self_test:
        return run_self_test()

    result, err = load_json(args.output)
    if err is not None or result is None:
        print("[FAIL] result.json 不可读: %s" % err)
        return 1

    fields, case_err = contract_fields_from_case(args.input)
    if case_err:
        print("[WARN] case.json 不可读（%s），按缺省契约 [answer] 校验" % case_err)

    checks, ok = check_result(result, fields, os.path.basename(args.input))
    n_pass = sum(1 for c in checks if c["pass"])
    print("selftest 结果: %d/%d 通过" % (n_pass, len(checks)))
    for c in checks:
        print("  [%s] %s %s" % ("PASS" if c["pass"] else "FAIL", c["item"], c["detail"]))
    return 0 if ok else 1


if __name__ == "__main__":
    sys.exit(main())
