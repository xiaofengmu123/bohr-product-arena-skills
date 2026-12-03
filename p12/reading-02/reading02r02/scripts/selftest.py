#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""selftest.py — verify a produced result.json and run built-in self-tests.

Two modes:
  --verify : check /app/output/result.json against /input/case.json and the
             output contract; exit 0 only when the deliverable is well-formed.
  --selftest (default) : run deterministic built-in tests for bootstrap,
             calibration, and verification; exit 0 only when all pass.

Pure standard library. Run from the scripts/ directory so `import bootstrap`
and `import calibrate` resolve (they live in the same folder).

Usage:
    python3 -B scripts/selftest.py --verify --input /input/case.json --output /app/output/result.json
    python3 -B scripts/selftest.py            # built-in self-tests
"""

import argparse
import json
import os
import sys
import tempfile

import bootstrap
import calibrate

STATUSES = ("ok", "partial", "insufficient_evidence", "input_error")
REQUIRED_RESULT_KEYS = (
    "case_id", "status", "sources", "uncertainty", "pending_human", "change_log"
)
UNCERTAINTY_KEYS = ("not_reported", "conflicts", "low_confidence")


def _read_json(path):
    with open(path, "rb") as fh:
        data = fh.read()
    text = bootstrap._decode_text(data)
    return json.loads(text)


def contract_fields(case):
    return bootstrap.contract_fields(case.get("output_contract"))


def verify_result(case_path, result_path):
    """Return (ok, errors) for a result.json against a case.json."""
    errors = []
    if not os.path.isfile(result_path):
        return False, ["result_json_missing:" + result_path]
    try:
        result = _read_json(result_path)
    except Exception as exc:  # noqa: BLE001
        return False, ["result_json_parse_failed:" + type(exc).__name__]
    if not isinstance(result, dict):
        return False, ["result_not_object"]

    for key in REQUIRED_RESULT_KEYS:
        if key not in result:
            errors.append("missing_required_key:" + key)
    if result.get("status") not in STATUSES:
        errors.append("bad_status:" + str(result.get("status")))
    if not isinstance(result.get("sources"), list):
        errors.append("sources_not_list")
    else:
        for i, s in enumerate(result["sources"]):
            if not isinstance(s, dict) or "locator" not in s or "quote" not in s:
                errors.append("bad_source_item:%d" % i)
    unc = result.get("uncertainty")
    if not isinstance(unc, dict):
        errors.append("uncertainty_not_object")
    else:
        for k in UNCERTAINTY_KEYS:
            if k not in unc or not isinstance(unc[k], list):
                errors.append("uncertainty_missing_list:" + k)
    if not isinstance(result.get("pending_human"), list):
        errors.append("pending_human_not_list")
    if not isinstance(result.get("change_log"), list):
        errors.append("change_log_not_list")

    # Output contract fields must all be present (value may be null).
    if os.path.isfile(case_path):
        try:
            case = _read_json(case_path)
            for field in contract_fields(case):
                if field not in result:
                    errors.append("missing_contract_field:" + field)
        except Exception as exc:  # noqa: BLE001
            errors.append("case_json_unreadable:" + type(exc).__name__)
    else:
        errors.append("case_json_missing:" + case_path)
    return (len(errors) == 0), errors


# --------------------------------------------------------------------------
# Built-in self-tests (deterministic).
# --------------------------------------------------------------------------

def _test(name, fn):
    try:
        fn()
        return (name, True, "pass")
    except AssertionError as exc:
        return (name, False, "assert: " + str(exc))
    except Exception as exc:  # noqa: BLE001
        return (name, False, type(exc).__name__ + ": " + str(exc))


def _write(root, rel, content, binary=False):
    path = os.path.join(root, rel)
    os.makedirs(os.path.dirname(path) or root, exist_ok=True)
    mode = "wb" if binary else "w"
    with open(path, mode, encoding=None if binary else "utf-8") as fh:
        fh.write(content)
    return path


def _make_case(root, case_obj, extra=None):
    _write(root, "case.json", json.dumps(case_obj))
    _write(root, "task.md", "# task\n")
    if extra:
        for rel, content in extra.items():
            _write(root, rel, content, binary=True)


def _test_bootstrap_minimal():
    with tempfile.TemporaryDirectory() as d:
        _make_case(d, {"case_id": "c1", "output_contract": {"chart_type": "line", "data": "..."}},
                   {"materials/fig1.png": b"\x89PNG\r\n\x1a\n" + b"\x00" * 64,
                    "materials/table.csv": b"a,b\n1,2\n"})
        manifest, errors, _ = bootstrap.discover(d)
        assert manifest["case_id"] == "c1", manifest["case_id"]
        assert not manifest["contract_missing"]
        assert manifest["images"] == ["materials/fig1.png"], manifest["images"]
        assert manifest["tables"] == ["materials/table.csv"]
        res = bootstrap.build_skeleton(manifest, errors, [])
        assert res["status"] == "partial", res["status"]
        for field in ("chart_type", "data", "answer"):
            assert field in res, field
        assert res["chart_type"] is None and res["data"] is None


def _test_bootstrap_empty():
    with tempfile.TemporaryDirectory() as d:
        manifest, errors, _ = bootstrap.discover(d)
        res = bootstrap.build_skeleton(manifest, errors, [])
        assert res["status"] == "input_error", res["status"]
        assert res["case_id"] == "unknown"
        assert res["answer"] is None


def _test_bootstrap_bad_json():
    with tempfile.TemporaryDirectory() as d:
        _write(d, "case.json", "{not valid json")
        manifest, errors, _ = bootstrap.discover(d)
        assert manifest["case_file"] == "case.json"
        res = bootstrap.build_skeleton(manifest, errors, [])
        assert res["status"] == "input_error", res["status"]
        assert any(e.startswith("case_json_parse_failed") for e in res["errors"])


def _test_bootstrap_no_material():
    with tempfile.TemporaryDirectory() as d:
        _make_case(d, {"case_id": "c2", "output_contract": {"answer": None}})
        manifest, errors, _ = bootstrap.discover(d)
        res = bootstrap.build_skeleton(manifest, errors, [])
        assert res["status"] == "insufficient_evidence", res["status"]


def _test_calibrate_linear():
    out = calibrate.calibrate({"scale": "linear", "ticks": [[0, 0], [100, 100]], "points": [50]})
    assert out["ok"], out
    assert abs(out["points"][0]["value"] - 50.0) < 1e-6, out
    assert abs(out["tick_residual_rms"]) < 1e-9


def _test_calibrate_inverted():
    out = calibrate.calibrate({"scale": "linear", "ticks": [[0, 10], [100, 0]], "points": [50]})
    assert out["ok"] and abs(out["points"][0]["value"] - 5.0) < 1e-6, out


def _test_calibrate_log():
    out = calibrate.calibrate({"scale": "log10", "ticks": [[0, 1], [100, 100]], "points": [50]})
    assert out["ok"], out
    assert abs(out["points"][0]["value"] - 10.0) < 1e-6, out


def _test_calibrate_auto_log():
    out = calibrate.calibrate({"scale": "auto", "ticks": [[0, 1], [100, 1000]], "points": [50]})
    assert out["ok"] and out["scale"] == "log10", out
    assert abs(out["points"][0]["value"] - 10 ** 1.5) < 1e-6, out


def _test_calibrate_scalebar():
    out = calibrate.calibrate({"scale": "scalebar", "pixel_length": 100,
                               "real_length": 50, "unit": "um", "points": [200]})
    assert out["ok"] and out["points"][0]["value"] == 100.0, out


def _test_verify_good():
    with tempfile.TemporaryDirectory() as d:
        _make_case(d, {"case_id": "c3", "output_contract": {"answer": None}})
        good = {
            "case_id": "c3", "status": "partial", "answer": "x",
            "figures": [], "tables": [], "sources": [{"locator": "fig1.A.xaxis", "quote": "Time (min)"}],
            "uncertainty": {"not_reported": [], "conflicts": [], "low_confidence": []},
            "pending_human": [], "change_log": [{"t": "t0", "action": "x", "detail": "y"}],
        }
        _write(d, "result.json", json.dumps(good))
        ok, errors = verify_result(os.path.join(d, "case.json"), os.path.join(d, "result.json"))
        assert ok, errors


def _test_verify_bad():
    with tempfile.TemporaryDirectory() as d:
        _make_case(d, {"case_id": "c4", "output_contract": {"answer": None, "extra": None}})
        bad = {"case_id": "c4", "status": "weird", "answer": "x", "sources": [{"quote": "q"}]}
        _write(d, "result.json", json.dumps(bad))
        ok, errors = verify_result(os.path.join(d, "case.json"), os.path.join(d, "result.json"))
        assert not ok
        joined = " ".join(errors)
        assert "bad_status" in joined
        assert "missing_required_key:uncertainty" in joined
        assert "missing_contract_field:extra" in joined
        assert "bad_source_item:0" in joined


SELFTESTS = [
    ("bootstrap_minimal", _test_bootstrap_minimal),
    ("bootstrap_empty", _test_bootstrap_empty),
    ("bootstrap_bad_json", _test_bootstrap_bad_json),
    ("bootstrap_no_material", _test_bootstrap_no_material),
    ("calibrate_linear", _test_calibrate_linear),
    ("calibrate_inverted", _test_calibrate_inverted),
    ("calibrate_log", _test_calibrate_log),
    ("calibrate_auto_log", _test_calibrate_auto_log),
    ("calibrate_scalebar", _test_calibrate_scalebar),
    ("verify_good", _test_verify_good),
    ("verify_bad", _test_verify_bad),
]


def run_selftest():
    results = [_test(name, fn) for name, fn in SELFTESTS]
    failed = [r for r in results if not r[1]]
    for name, ok, detail in results:
        print("%-24s %s  %s" % (name, "PASS" if ok else "FAIL", detail))
    print("summary: %d/%d passed" % (len(results) - len(failed), len(results)))
    return 1 if failed else 0


def main(argv=None):
    ap = argparse.ArgumentParser(description="Verify result.json and run self-tests.")
    ap.add_argument("--verify", action="store_true", help="verify result.json against case.json")
    ap.add_argument("--selftest", action="store_true", help="run built-in self-tests (default)")
    ap.add_argument("--input", default="/input/case.json", help="case.json path (with --verify)")
    ap.add_argument("--output", default="/app/output/result.json", help="result.json path (with --verify)")
    args = ap.parse_args(argv)

    if args.verify:
        ok, errors = verify_result(args.input, args.output)
        for e in errors:
            print("verify_error: " + e)
        print("verify: %s" % ("ok" if ok else "failed"))
        return 0 if ok else 1
    return run_selftest()


if __name__ == "__main__":
    sys.exit(main())
