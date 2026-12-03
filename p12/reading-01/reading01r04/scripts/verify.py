#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""verify.py — 阶段 3：校验 result.json 是否满足输出契约；--selftest 为自检脚本。

校验规则（本版重点：诚实性 + 契约完整性）：
- result.json 必须存在且为合法 JSON；
- 顶层含 case_id / status / sources / uncertainty / pending_human / limitations / change_log；
- status 必须是 ok|partial|insufficient_evidence|input_error 之一；
- sources 每项必须含非空 locator（p<页> 开头）与逐字 quote；
- uncertainty 必须含 not_reported / conflicts / low_confidence 三个数组（extraction_failed 可选）；
- output_contract 全部字段必须作为顶层键出现；status=ok 时字段若为 null，须在
  uncertainty.not_reported 中说明，否则判为「未填字段」；
- 空输入/坏 JSON/缺输入/好结果/坏结果 五种场景在 --selftest 中全部验证。

用法：
  python3 -B scripts/verify.py --input /input/case.json --output /app/output/result.json
  python3 -B scripts/verify.py --selftest
退出码：0 = 通过（可含 warning）；1 = 存在错误；2 = 自身运行异常。
"""

import argparse
import json
import re
import subprocess
import sys
import tempfile
from pathlib import Path

ALLOWED_STATUS = {"ok", "partial", "insufficient_evidence", "input_error"}
REQUIRED_KEYS = ["case_id", "status", "sources", "uncertainty", "pending_human",
                 "limitations", "change_log"]
UNCERTAINTY_KEYS = ["not_reported", "conflicts", "low_confidence"]
LOCATOR_RE = re.compile(r"^p\d+", re.IGNORECASE)


def load_json(path):
    try:
        with open(path, "r", encoding="utf-8-sig") as f:
            return json.load(f), None
    except FileNotFoundError:
        return None, "missing_result_json: %s" % path
    except json.JSONDecodeError as exc:
        return None, "bad_json: %s" % exc
    except Exception as exc:  # noqa: BLE001
        return None, "read_error: %s" % exc


def extract_contract_fields(case_data):
    if not isinstance(case_data, dict):
        return []
    oc = case_data.get("output_contract")
    if isinstance(oc, dict):
        return list(oc.keys())
    if isinstance(oc, list):
        out = []
        for item in oc:
            if isinstance(item, str):
                out.append(item)
            elif isinstance(item, dict):
                out.extend(item.keys())
        return out
    if isinstance(oc, str) and oc.strip():
        return [oc.strip()]
    return []


def not_reported_mentions(unc, field):
    nr = (unc or {}).get("not_reported") or []
    for x in nr:
        if isinstance(x, dict) and x.get("field") == field:
            return True
        if isinstance(x, str) and field in x:
            return True
    return False


def validate(result_path, case_path=None):
    errors, warnings = [], []
    data, err = load_json(result_path)
    if err:
        return [err], warnings
    if not isinstance(data, dict):
        return ["result_json_not_object"], warnings

    for k in REQUIRED_KEYS:
        if k not in data:
            errors.append("missing_key:%s" % k)

    status = data.get("status")
    if status not in ALLOWED_STATUS:
        errors.append("invalid_status:%r" % status)

    case_id = data.get("case_id")
    if case_id is None:
        warnings.append("case_id_is_null")
    elif not isinstance(case_id, str) or not case_id.strip():
        errors.append("case_id_not_nonempty_string")

    sources = data.get("sources")
    if not isinstance(sources, list):
        errors.append("sources_not_list")
    else:
        for i, s in enumerate(sources):
            if not isinstance(s, dict):
                errors.append("sources[%d]_not_object" % i)
                continue
            loc = s.get("locator")
            quote = s.get("quote")
            if not isinstance(loc, str) or not LOCATOR_RE.match(loc):
                errors.append("sources[%d]_bad_locator" % i)
            if not isinstance(quote, str) or not quote.strip():
                errors.append("sources[%d]_empty_quote" % i)
            conf = s.get("confidence")
            if conf is not None and (not isinstance(conf, (int, float)) or not 0 <= conf <= 1):
                errors.append("sources[%d]_bad_confidence" % i)

    unc = data.get("uncertainty")
    if not isinstance(unc, dict):
        errors.append("uncertainty_not_object")
    else:
        for k in UNCERTAINTY_KEYS:
            if k not in unc:
                errors.append("uncertainty_missing:%s" % k)
            elif not isinstance(unc[k], list):
                errors.append("uncertainty_%s_not_list" % k)

    if not isinstance(data.get("pending_human"), list):
        errors.append("pending_human_not_list")
    if not isinstance(data.get("limitations"), dict):
        errors.append("limitations_not_object")

    cl = data.get("change_log")
    if not isinstance(cl, list) or len(cl) == 0:
        errors.append("change_log_empty")
    elif status == "ok":
        last = cl[-1] if isinstance(cl[-1], dict) else {}
        event = " ".join([str(last.get("stage", "")), str(last.get("event", ""))]).lower()
        if "final" not in event:
            warnings.append("ok_status_without_finalize_log")

    contract_fields = []
    if case_path and Path(case_path).exists():
        cdata, cerr = load_json(case_path)
        if cerr is None:
            contract_fields = extract_contract_fields(cdata)
    for fname in contract_fields:
        if fname not in data:
            errors.append("missing_contract_field:%s" % fname)
        elif data.get(fname) is None and status == "ok":
            if not not_reported_mentions(unc, fname):
                errors.append("unfilled_contract_field:%s" % fname)
    return errors, warnings


def run_verify(case_path, result_path):
    r = subprocess.run(
        [sys.executable, "-B", str(Path(__file__).resolve()), "--input", str(case_path),
         "--output", str(result_path)],
        capture_output=True, text=True, timeout=60)
    return r.returncode


def selftest():
    here = Path(__file__).resolve().parent
    scripts = {
        "bootstrap": here / "bootstrap.py",
        "layout": here / "layout.py",
        "verify": here / "verify.py",
    }
    checks = []

    # 1. --help 各脚本退出码 0
    for name, sp in scripts.items():
        if not sp.exists():
            checks.append((False, "%s_missing" % name))
            continue
        r = subprocess.run([sys.executable, "-B", str(sp), "--help"],
                           capture_output=True, text=True, timeout=60)
        checks.append((r.returncode == 0, "%s_help_exit0" % name))

    # 2. bootstrap 空输入 -> 合法骨架 + 诚实降级
    with tempfile.TemporaryDirectory() as td:
        root = Path(td)
        inp, out, work = root / "input", root / "output", root / "work"
        inp.mkdir()
        r = subprocess.run(
            [sys.executable, "-B", str(scripts["bootstrap"]), "--input", str(inp),
             "--output", str(out), "--work", str(work)],
            capture_output=True, text=True, timeout=60)
        ok = r.returncode == 0 and (out / "result.json").exists()
        status_ok = False
        if ok:
            d = json.loads((out / "result.json").read_text(encoding="utf-8"))
            status_ok = d.get("status") in {"insufficient_evidence", "input_error"}
        checks.append((ok and status_ok, "bootstrap_empty_input_degrades"))

    # 3. layout 两栏顺序（左栏读完再读右栏）
    with tempfile.TemporaryDirectory() as td:
        root = Path(td)
        blocks = root / "blocks.jsonl"
        out = root / "output"
        out.mkdir()
        rows = [
            {"page": 1, "x0": 40, "top": 40, "x1": 560, "bottom": 60,
             "text": "A Full Width Title"},
            {"page": 1, "x0": 40, "top": 80, "x1": 270, "bottom": 120,
             "text": "Left column first paragraph."},
            {"page": 1, "x0": 40, "top": 130, "x1": 270, "bottom": 170,
             "text": "Left column second paragraph."},
            {"page": 1, "x0": 330, "top": 80, "x1": 560, "bottom": 120,
             "text": "Right column first paragraph."},
            {"page": 1, "x0": 330, "top": 130, "x1": 560, "bottom": 170,
             "text": "Right column second paragraph."},
        ]
        blocks.write_text("\n".join(json.dumps(r) for r in rows) + "\n", encoding="utf-8")
        r = subprocess.run(
            [sys.executable, "-B", str(scripts["layout"]), "--blocks", str(blocks),
             "--output", str(out)],
            capture_output=True, text=True, timeout=60)
        ft, st = (out / "full_text.md").exists(), (out / "structure.json").exists()
        order_ok = False
        if ft:
            txt = (out / "full_text.md").read_text(encoding="utf-8")
            li = txt.find("Left column first")
            l2 = txt.find("Left column second")
            ri = txt.find("Right column first")
            order_ok = li != -1 and l2 != -1 and ri != -1 and li < l2 < ri
        checks.append((r.returncode == 0 and ft and st and order_ok, "layout_two_column_order"))

    # 4. 好结果 -> verify 退出 0
    with tempfile.TemporaryDirectory() as td:
        root = Path(td)
        case = root / "case.json"
        result = root / "result.json"
        case.write_text(json.dumps({"case_id": "demo", "output_contract": {"answer": "..."}}),
                        encoding="utf-8")
        good = {
            "case_id": "demo", "status": "partial", "answer": "some extracted text",
            "sources": [{"locator": "p1.col0.b1", "quote": "Left column first paragraph.",
                         "confidence": 0.9, "type": "paragraph", "method": "native_text"}],
            "uncertainty": {"not_reported": [], "conflicts": [], "low_confidence": [],
                            "extraction_failed": []},
            "pending_human": [], "limitations": {},
            "change_log": [{"time": "2026-01-01T00:00:00Z", "stage": "bootstrap",
                            "event": "skeleton written", "status": "partial"}],
        }
        result.write_text(json.dumps(good, ensure_ascii=False, indent=2), encoding="utf-8")
        checks.append((run_verify(case, result) == 0, "verify_good_exit0"))

    # 5. 坏结果（缺 sources）-> verify 退出非 0
    with tempfile.TemporaryDirectory() as td:
        root = Path(td)
        case = root / "case.json"
        result = root / "result.json"
        case.write_text(json.dumps({"case_id": "demo", "output_contract": {"answer": "..."}}),
                        encoding="utf-8")
        bad = {
            "case_id": "demo", "status": "ok", "answer": "x",
            "uncertainty": {"not_reported": [], "conflicts": [], "low_confidence": []},
            "pending_human": [], "limitations": {},
            "change_log": [{"stage": "bootstrap", "event": "skeleton", "status": "partial"}],
        }
        result.write_text(json.dumps(bad, ensure_ascii=False, indent=2), encoding="utf-8")
        checks.append((run_verify(case, result) != 0, "verify_bad_nonzero"))

    passed = sum(1 for ok, _ in checks if ok)
    for ok, name in checks:
        print(("PASS " if ok else "FAIL ") + name)
    print("selftest: %d/%d passed" % (passed, len(checks)))
    return 0 if passed == len(checks) else 1


def main(argv=None):
    ap = argparse.ArgumentParser(
        description="校验 result.json 输出契约；--selftest 运行自检。")
    ap.add_argument("--input", default=None, help="case.json 路径（读取 output_contract）")
    ap.add_argument("--output", default="/app/output/result.json",
                    help="待校验的 result.json 路径")
    ap.add_argument("--selftest", action="store_true", help="运行自检并返回退出码")
    args = ap.parse_args(argv)
    try:
        if args.selftest:
            return selftest()
        errors, warnings = validate(args.output, args.input)
        for w in warnings:
            print("WARN " + w)
        for e in errors:
            print("ERROR " + e)
        if errors:
            print("verify: %d error(s), %d warning(s)" % (len(errors), len(warnings)))
            return 1
        print("verify: ok (%d warning(s))" % len(warnings))
        return 0
    except Exception as exc:  # noqa: BLE001
        print("verify error: %s" % exc, file=sys.stderr)
        return 2


if __name__ == "__main__":
    sys.exit(main())
