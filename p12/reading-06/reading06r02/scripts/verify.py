#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""verify.py — 阶段 3：校验 result.json 是否符合输出契约，兼作自检脚本。

校验项：文件存在与合法 JSON、case_id、status 枚举、output_contract 全部字段、
sources 结构（locator+quote）、uncertainty 三数组、pending_human、change_log。

用法：
    python3 -B scripts/verify.py --input /input/case.json --output /app/output/result.json
    python3 -B scripts/verify.py --selftest
退出码：0 = 无 FAIL（可交付）；1 = 存在 FAIL（必须修复）。
"""
import argparse
import json
import sys
import tempfile
from pathlib import Path

STATUS_ENUM = ("ok", "partial", "insufficient_evidence", "input_error")
UNCERTAINTY_KEYS = ("not_reported", "conflicts", "low_confidence")


def load_json(path):
    p = Path(path)
    if not p.exists():
        return None, "missing"
    try:
        return json.loads(p.read_text(encoding="utf-8-sig")), None
    except (ValueError, UnicodeDecodeError) as exc:
        return None, "bad_json:" + type(exc).__name__


def contract_fields(case):
    """与 bootstrap.contract_from 保持一致：缺省 ['answer']。"""
    if not isinstance(case, dict):
        return ["answer"]
    oc = case.get("output_contract")
    if oc is None:
        return ["answer"]
    if isinstance(oc, dict):
        return [str(k) for k in oc.keys()]
    if isinstance(oc, list):
        fields = []
        for item in oc:
            if isinstance(item, str):
                fields.append(item)
            elif isinstance(item, dict):
                if "name" in item:
                    fields.append(str(item["name"]))
                else:
                    fields.extend(str(k) for k in item.keys())
            else:
                fields.append(str(item))
        return fields
    return ["answer"]


def check(input_path, output_path):
    """返回 [(level, message)]；level ∈ {PASS, FAIL, WARN}。"""
    case, case_err = load_json(input_path) if Path(input_path).exists() else (None, "missing")
    result, res_err = load_json(output_path)
    report = []

    def add(level, msg):
        report.append((level, msg))

    if res_err:
        add("FAIL", "result.json 不可读: " + res_err)
        return report
    if not isinstance(result, dict):
        add("FAIL", "result.json 顶层必须是对象")
        return report
    r = result

    # case_id
    cid = r.get("case_id")
    if not isinstance(cid, str) or not cid.strip():
        add("FAIL", "case_id 缺失或为空字符串")
    elif cid == "unknown":
        add("WARN", "case_id=unknown（仅 input_error 场景可接受）")

    # status
    st = r.get("status")
    if st not in STATUS_ENUM:
        add("FAIL", "status 必须属于 %s，当前为 %r" % (STATUS_ENUM, st))

    # output_contract 字段
    for f in contract_fields(case):
        if f not in r:
            add("FAIL", "缺少 output_contract 字段: " + f)
        elif r[f] is None:
            add("WARN", "字段 %s 仍为 null（尚未填值）" % f)

    # sources
    src = r.get("sources")
    if not isinstance(src, list):
        add("FAIL", "sources 必须是数组")
    else:
        for i, s in enumerate(src):
            if not isinstance(s, dict):
                add("FAIL", "sources[%d] 必须是对象" % i)
                continue
            for key in ("locator", "quote"):
                v = s.get(key)
                if not isinstance(v, str) or not v.strip():
                    add("WARN", "sources[%d].%s 缺失或为空" % (i, key))

    # uncertainty
    unc = r.get("uncertainty")
    if not isinstance(unc, dict):
        add("FAIL", "uncertainty 必须是对象")
    else:
        for k in UNCERTAINTY_KEYS:
            if k not in unc or not isinstance(unc[k], list):
                add("FAIL", "uncertainty.%s 缺失或不是数组" % k)

    # pending_human / change_log
    if not isinstance(r.get("pending_human"), list):
        add("WARN", "pending_human 缺失或不是数组")
    cl = r.get("change_log")
    if not isinstance(cl, list):
        add("FAIL", "change_log 缺失或不是数组")
    elif not cl:
        add("WARN", "change_log 为空（建议至少记录一次落盘）")

    # 非 ok 状态建议写 limitations
    if st in ("partial", "insufficient_evidence", "input_error") and not r.get("limitations"):
        add("WARN", "非 ok 状态建议填写 limitations，说明缺口")

    return report


def print_report(report):
    for level, msg in report:
        print("[%s] %s" % (level, msg))
    fails = [m for lvl, m in report if lvl == "FAIL"]
    warns = [m for lvl, m in report if lvl == "WARN"]
    print("verify: %d FAIL, %d WARN" % (len(fails), len(warns)))
    return 0 if not fails else 1


class _Args:
    def __init__(self, input_path, output_path):
        self.input = input_path
        self.output = output_path


def selftest():
    """内部自检：好结果应无 FAIL，坏结果/缺字段应报 FAIL。"""
    ok = True
    tmp = tempfile.TemporaryDirectory()
    root = Path(tmp.name)
    case = root / "case.json"
    res = root / "result.json"
    case.write_text(json.dumps({
        "case_id": "t1", "output_contract": ["answer", "params"],
    }), encoding="utf-8")

    def run(label, payload, expect_fail):
        nonlocal ok
        res.write_text(payload, encoding="utf-8")
        report = check(str(case), str(res))
        fails = [m for lvl, m in report if lvl == "FAIL"]
        has_fail = bool(fails)
        passed = (has_fail == expect_fail)
        ok = ok and passed
        print("selftest[%s]: %s %s" % (
            label, "PASS" if passed else "FAIL", fails if not passed else ""))

    good = json.dumps({
        "case_id": "t1", "status": "partial",
        "answer": "x", "params": [],
        "sources": [{"locator": "p1.c1", "quote": "abc"}],
        "uncertainty": {"not_reported": [], "conflicts": [], "low_confidence": []},
        "pending_human": [], "change_log": [{"at": "t", "action": "boot"}],
        "limitations": ["x"],
    })
    run("good", good, expect_fail=False)
    run("bad_json", "{bad json", expect_fail=True)
    run("missing_fields", json.dumps({"case_id": "t1", "status": "partial"}),
        expect_fail=True)
    run("bad_status", json.dumps({
        "case_id": "t1", "status": "weird", "answer": "x",
        "sources": [], "uncertainty": {"not_reported": [], "conflicts": [],
                                       "low_confidence": []},
        "pending_human": [], "change_log": [{}],
    }), expect_fail=True)
    tmp.cleanup()
    print("selftest: %s" % ("PASS" if ok else "FAIL"))
    return 0 if ok else 1


def main(argv=None):
    ap = argparse.ArgumentParser(
        description="校验 result.json 是否符合输出契约")
    ap.add_argument("--input", default="/input/case.json",
                    help="case.json 路径（默认 /input/case.json）")
    ap.add_argument("--output", default="/app/output/result.json",
                    help="result.json 路径（默认 /app/output/result.json）")
    ap.add_argument("--selftest", action="store_true", help="运行内部自检")
    args = ap.parse_args(argv)
    if args.selftest:
        return selftest()
    return print_report(check(args.input, args.output))


if __name__ == "__main__":
    sys.exit(main())
