#!/usr/bin/env python3
"""Self-test for sci-chart-reading scripts.

Runs deterministic checks (stdlib only) on the three degradation scenarios and
on the calibration/digitization/table helpers. All data here is synthetic and
clearly marked; this script never reads or writes the real /input, /app/output,
or any formal case output.

Usage:
    python3 -B scripts/selftest.py

Exit code 0 means all checks passed.
"""
from __future__ import annotations

import json
import os
import sys
import tempfile

# Import sibling modules (script dir is on sys.path when run directly).
import main as main_mod
import chartparse as cp


def _write(path: str, text: str) -> None:
    os.makedirs(os.path.dirname(path) or ".", exist_ok=True)
    with open(path, "w", encoding="utf-8") as fh:
        fh.write(text)


def _read(path: str) -> str:
    with open(path, "r", encoding="utf-8") as fh:
        return fh.read()


def _read_json(path: str):
    return json.loads(_read(path))


PASS = 0
FAIL = 0


def check(name: str, cond: bool, detail: str = "") -> None:
    global PASS, FAIL
    if cond:
        PASS += 1
        print(f"  ok   {name}")
    else:
        FAIL += 1
        print(f"  FAIL {name}  {detail}")


def test_scenario_empty() -> None:
    print("[scenario] empty input directory")
    with tempfile.TemporaryDirectory() as base:
        inp = os.path.join(base, "input")
        out = os.path.join(base, "output")
        work = os.path.join(base, "work")
        os.makedirs(inp)
        res = main_mod.bootstrap(inp, out, work)
        check("status=insufficient_evidence", res["status"] == "insufficient_evidence", res["status"])
        check("case_id empty string", res["case_id"] == "")
        check("result.json exists", os.path.isfile(os.path.join(out, "result.json")))
        check("manifest exists", os.path.isfile(os.path.join(work, "manifest.json")))


def test_scenario_missing_case() -> None:
    print("[scenario] input with material but no case.json")
    with tempfile.TemporaryDirectory() as base:
        inp = os.path.join(base, "input")
        out = os.path.join(base, "output")
        work = os.path.join(base, "work")
        os.makedirs(inp)
        _write(os.path.join(inp, "paper.pdf"), "%PDF-1.4\nsynthetic")
        res = main_mod.bootstrap(inp, out, work)
        check("status=input_error", res["status"] == "input_error", res["status"])
        check("answer default field present", "answer" in res)


def test_scenario_bad_json() -> None:
    print("[scenario] malformed case.json")
    with tempfile.TemporaryDirectory() as base:
        inp = os.path.join(base, "input")
        out = os.path.join(base, "output")
        work = os.path.join(base, "work")
        os.makedirs(inp)
        _write(os.path.join(inp, "case.json"), "{ not valid json")
        _write(os.path.join(inp, "fig.png"), "\x89PNG\r\n\x1a\nsynthetic")
        res = main_mod.bootstrap(inp, out, work)
        check("status=input_error", res["status"] == "input_error", res["status"])
        check("result is legal JSON", _read_json(os.path.join(out, "result.json")) is not None)


def test_scenario_normal() -> None:
    print("[scenario] valid case.json with output_contract")
    with tempfile.TemporaryDirectory() as base:
        inp = os.path.join(base, "input")
        out = os.path.join(base, "output")
        work = os.path.join(base, "work")
        os.makedirs(inp)
        case = {
            "case_id": "case-synth-001",
            "output_contract": {
                "answer": {"type": "object"},
                "series_data": {"type": "array"},
                "axis_type": "string",
                "unknown_extra_key": {"type": "string"},
            },
        }
        _write(os.path.join(inp, "case.json"), json.dumps(case, ensure_ascii=False))
        _write(os.path.join(inp, "task.md"), "# synthetic task")
        _write(os.path.join(inp, "fig.png"), "\x89PNG\r\n\x1a\nsynthetic")
        res = main_mod.bootstrap(inp, out, work)
        check("status=partial", res["status"] == "partial", res["status"])
        check("case_id preserved", res["case_id"] == "case-synth-001")
        check("answer present", "answer" in res and res["answer"] is None)
        check("series_data default []", res.get("series_data") == [])
        check("unknown_extra_key preserved", res.get("unknown_extra_key") is None)
        check("axis_type present", res.get("axis_type") is None)
        # verify mode against the skeleton
        ok, problems = main_mod.verify(os.path.join(out, "result.json"), os.path.join(inp, "case.json"))
        check("verify passes on skeleton", ok, "; ".join(problems))


def test_chartparse_helpers() -> None:
    print("[helpers] chartparse determinism")
    check("parse 12.5 mV", cp.parse_number("12.5 mV")["value"] == 12.5 and cp.parse_number("12.5 mV")["prefix"] == "m")
    check("parse 1.25e-3", abs(cp.parse_number("1.25e-3")["value"] - 0.00125) < 1e-12)
    check("parse 1,234 unitless", cp.parse_number("1,234")["value"] == 1234.0)

    cal = cp.calibrate([(10, 0), (110, 1)], "linear")
    check("linear pixel->value mid", abs(cal["pixel_to_value"](60) - 0.5) < 1e-9)
    check("linear value->pixel mid", abs(cal["value_to_pixel"](0.5) - 60) < 1e-9)

    log_cal = cp.calibrate([(10, 1), (110, 1000)], "log10")
    check("log10 pixel->value mid", abs(log_cal["pixel_to_value"](60) - math10_mid()) < 1e-6)

    pts = cp.digitize([(60, 50)], cp.calibrate([(10, 0), (110, 1)]), cp.calibrate([(5, 0), (95, 1)]))
    check("digitize roundtrip", abs(pts[0]["x"] - 0.5) < 1e-3 and abs(pts[0]["y"] - 0.5) < 1e-3)

    blocks = [
        {"page": "1", "x0": 0, "top": 0, "x1": 10, "bottom": 5, "text": "A"},
        {"page": "1", "x0": 20, "top": 0, "x1": 30, "bottom": 5, "text": "B"},
        {"page": "1", "x0": 0, "top": 10, "x1": 10, "bottom": 15, "text": "1"},
        {"page": "1", "x0": 20, "top": 10, "x1": 30, "bottom": 15, "text": "2"},
    ]
    grid = cp.blocks_to_grid(blocks, page="1")
    check("table grid 2x2", grid["row_count"] == 2 and grid["col_count"] == 2, str(grid))
    check("table row order", grid["rows"][0] == ["A", "B"] and grid["rows"][1] == ["1", "2"])

    clusters = cp.cluster_subplots([
        {"page": "1", "x0": 0, "top": 0, "x1": 10, "bottom": 10},
        {"page": "1", "x0": 9, "top": 0, "x1": 19, "bottom": 10},
        {"page": "1", "x0": 0, "top": 20, "x1": 10, "bottom": 30},
    ], page="1", gap=2.0)
    check("subplot clustering", len(clusters) == 2, str(clusters))


def math10_mid() -> float:
    # midpoint of log10(1)=0 and log10(1000)=3 at pixel 60 -> 10^1.5
    return 10.0 ** 1.5


def main() -> int:
    print("sci-chart-reading selftest (synthetic data only)")
    test_scenario_empty()
    test_scenario_missing_case()
    test_scenario_bad_json()
    test_scenario_normal()
    test_chartparse_helpers()
    print(f"\nselftest: {PASS} passed, {FAIL} failed")
    return 0 if FAIL == 0 else 1


if __name__ == "__main__":
    sys.exit(main())
