#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""selftest.py — self-check for series-figure-style-engine.

Exit code 0 means all checks passed. All checks run in temporary directories;
no committed artifact is written, and no model request is issued.

Covered dimensions (mirrors SKILL.md §5 checklist):
  - empty input / bad JSON / bad encoding degrade to exit-0 with errors
  - contract echo: every output_contract key is present in result.json
  - determinism: same spec+style -> byte-identical SVG; fingerprint ignores
    runtime timestamps only
  - SVG well-formed and evidence entries carry locator + quote
  - full pipeline (scaffold -> init -> render -> finalize -> validate) is valid
"""

import json
import os
import shutil
import sys
import tempfile
import xml.etree.ElementTree as ET

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)

import core as C  # noqa: E402


_FAILED = []


def check(name, fn):
    try:
        fn()
        print(f"[ok] {name}")
        return True
    except Exception as exc:
        _FAILED.append(name)
        print(f"[FAIL] {name}: {exc}")
        return False


def write(path, content, encoding="utf-8"):
    os.makedirs(os.path.dirname(path), exist_ok=True)
    with open(path, "w", encoding=encoding) as fh:
        fh.write(content)


def test_empty_input():
    tmp = tempfile.mkdtemp()
    try:
        inp = os.path.join(tmp, "input")
        out = os.path.join(tmp, "output")
        work = os.path.join(tmp, "work")
        os.makedirs(inp)
        case_path, task_path, materials, warnings = C.discover_inputs(inp)
        assert materials == [] and warnings, "expected warnings for empty input"
        summary, cwarn = C.scan_case(case_path)
        res = C.make_skeleton(summary, C.now_iso(), has_case=False)
        assert res["status"] == "insufficient_evidence"
        assert res["case_id"] == "unknown"
        assert res["errors"] == []
        for w in warnings + cwarn:
            res["errors"].append(w)
        C.write_json(os.path.join(out, "result.json"), res)
        loaded, _ = C.read_json_safe(os.path.join(out, "result.json"))
        assert loaded["status"] == "insufficient_evidence"
        assert loaded["errors"], "expected recorded errors for empty input"
    finally:
        shutil.rmtree(tmp, ignore_errors=True)


def test_bad_json():
    tmp = tempfile.mkdtemp()
    try:
        inp = os.path.join(tmp, "input")
        os.makedirs(inp)
        write(os.path.join(inp, "case.json"), "{ this is not json")
        case_path, _task, _mats, warnings = C.discover_inputs(inp)
        summary, cwarn = C.scan_case(case_path)
        assert cwarn, "expected bad-JSON warning"
        res = C.make_skeleton(summary, C.now_iso(), has_case=True)
        for w in warnings + cwarn:
            res["errors"].append(w)
        assert res["status"] == "partial"
        assert res["errors"], "expected recorded bad-JSON error"
    finally:
        shutil.rmtree(tmp, ignore_errors=True)


def test_bad_encoding():
    tmp = tempfile.mkdtemp()
    try:
        path = os.path.join(tmp, "case.json")
        # Real latin-1 byte \xe9 (é), invalid as UTF-8; must fall back and parse.
        payload = b'{"case_id": "caf\xe9", "ok": true}'
        with open(path, "wb") as fh:
            fh.write(payload)
        data, warns = C.read_json_safe(path)
        assert isinstance(data, dict), "latin-1 fallback should still parse"
        assert warns, "expected encoding warning"
        assert data.get("case_id") == "café"
    finally:
        shutil.rmtree(tmp, ignore_errors=True)


def test_contract_echo():
    summary = {"case_id": "case-x",
               "output_contract": {"fields": [
                   {"name": "figures"}, {"name": "primary_outputs"},
                   {"name": "style_config"}]},
               "case": {}}
    res = C.make_skeleton(summary, "2026-01-01T00:00:00+00:00", has_case=True)
    for key in ("figures", "primary_outputs", "style_config"):
        assert key in res, f"contract key not echoed: {key}"
    assert res["runtime"]["case_keys"] == ["figures", "primary_outputs",
                                           "style_config"]


def test_svg_determinism():
    tmp = tempfile.mkdtemp()
    try:
        spec = {"schema": C.SCHEMA_SPEC, "figures": [{
            "figure_id": "fig1", "source_ref": "/input/fig1.png",
            "viewbox": {"w": 400, "h": 300},
            "nodes": [
                {"id": "n1", "object_class": "cell", "x": 40, "y": 120,
                 "w": 80, "h": 60, "label": "Cell A", "evidence_ids": ["ev_1"]},
                {"id": "n2", "object_class": "cell", "x": 280, "y": 120,
                 "w": 80, "h": 60, "label": "Cell B", "evidence_ids": ["ev_1"]},
            ],
            "edges": [
                {"id": "e1", "from": "n1", "to": "n2", "direction": "forward",
                 "label": "activates", "evidence_ids": ["ev_2"]},
            ],
        }]}
        spec_path = os.path.join(tmp, "spec.json")
        C.write_json(spec_path, spec)
        style_path = os.path.join(tmp, "style.json")
        C.write_json(style_path, C.default_style())
        out1 = os.path.join(tmp, "o1")
        out2 = os.path.join(tmp, "o2")
        C.render_svgs(spec_path, style_path, out1)
        C.render_svgs(spec_path, style_path, out2)
        with open(os.path.join(out1, "fig1.svg"), "rb") as fh:
            bytes1 = fh.read()
        with open(os.path.join(out2, "fig1.svg"), "rb") as fh:
            bytes2 = fh.read()
        assert bytes1 == bytes2, "SVG must be byte-identical across runs"
        ET.parse(os.path.join(out1, "fig1.svg"))
    finally:
        shutil.rmtree(tmp, ignore_errors=True)


def test_fingerprint_ignores_runtime():
    summary = {"case_id": "case-x", "output_contract": None, "case": {}}
    a = C.make_skeleton(summary, "2026-01-01T00:00:00+00:00", has_case=True)
    b = C.make_skeleton(summary, "2026-01-02T00:00:00+00:00", has_case=True)
    assert C.fingerprint(a) == C.fingerprint(b), \
        "fingerprint must ignore runtime timestamps"


def test_evidence_validation():
    tmp = tempfile.mkdtemp()
    try:
        out = os.path.join(tmp, "out")
        os.makedirs(out)
        res = {
            "case_id": "case-x", "status": "partial",
            "primary_outputs": [], "evidence_map": [
                {"id": "ev_1", "claim": "x", "locator": {"page": 1},
                 "quote": "Cell A", "status": "confirmed"},
            ],
        }
        C.write_json(os.path.join(out, "result.json"), res)
        errors, _ = C.validate_result(os.path.join(out, "result.json"), out, [])
        assert not errors, f"unexpected validation errors: {errors}"
        bad = dict(res)
        bad["evidence_map"] = [{"id": "ev_2", "claim": "y"}]
        C.write_json(os.path.join(out, "result.json"), bad)
        errors, _ = C.validate_result(os.path.join(out, "result.json"), out, [])
        assert any("locator" in e or "quote" in e for e in errors)
    finally:
        shutil.rmtree(tmp, ignore_errors=True)


def test_full_pipeline():
    tmp = tempfile.mkdtemp()
    try:
        inp, out, work = (os.path.join(tmp, "input"), os.path.join(tmp, "output"),
                          os.path.join(tmp, "work"))
        os.makedirs(inp)
        write(os.path.join(inp, "case.json"), json.dumps({
            "case_id": "case-full",
            "output_contract": {"fields": [{"name": "figures"},
                                           {"name": "asset_mapping"},
                                           {"name": "style_config"}]},
        }))
        write(os.path.join(inp, "task.md"), "# task\n")
        case_path, _task, _mats, _w = C.discover_inputs(inp)
        summary, _cw = C.scan_case(case_path)
        res = C.make_skeleton(summary, C.now_iso(), has_case=True)
        C.write_json(os.path.join(out, "result.json"), res)

        style_path = os.path.join(work, "style_config.json")
        assets_path = os.path.join(work, "asset_mapping.json")
        C.write_json(style_path, C.default_style())
        C.write_json(assets_path, {"schema": C.SCHEMA_ASSET, "assets": [],
                                   "stage_mapping": []})
        spec = {"schema": C.SCHEMA_SPEC, "figures": [{
            "figure_id": "fig1", "source_ref": "/input/fig1.png",
            "viewbox": {"w": 400, "h": 300},
            "nodes": [{"id": "n1", "object_class": "cell", "x": 60, "y": 120,
                       "w": 80, "h": 60, "label": "Cell A"}],
            "edges": [],
        }]}
        spec_path = os.path.join(work, "figure_spec.json")
        C.write_json(spec_path, spec)
        C.render_svgs(spec_path, style_path, out)
        # Write a PNG preview (real runtime: produced by the image model).
        with open(os.path.join(out, "fig1.png"), "wb") as fh:
            fh.write(b"\x89PNG\r\n\x1a\n" + b"\x00" * 16)
        C.finalize_result(os.path.join(out, "result.json"), "", assets_path,
                          style_path, spec_path, out,
                          C.contract_keys(summary.get("output_contract")))
        errors, _ = C.validate_result(os.path.join(out, "result.json"), out,
                                      C.contract_keys(summary.get("output_contract")))
        assert not errors, f"pipeline validation failed: {errors}"
        loaded, _ = C.read_json_safe(os.path.join(out, "result.json"))
        assert loaded["status"] == "complete"
    finally:
        shutil.rmtree(tmp, ignore_errors=True)


def test_missing_png_downgrades():
    tmp = tempfile.mkdtemp()
    try:
        inp, out, work = (os.path.join(tmp, "input"), os.path.join(tmp, "output"),
                          os.path.join(tmp, "work"))
        os.makedirs(inp)
        write(os.path.join(inp, "case.json"), json.dumps({
            "case_id": "case-no-png", "output_contract": None}))
        case_path, _t, _m, _w = C.discover_inputs(inp)
        summary, _cw = C.scan_case(case_path)
        res = C.make_skeleton(summary, C.now_iso(), has_case=True)
        C.write_json(os.path.join(out, "result.json"), res)
        style_path = os.path.join(work, "style_config.json")
        C.write_json(style_path, C.default_style())
        spec = {"schema": C.SCHEMA_SPEC, "figures": [{
            "figure_id": "fig1", "source_ref": "/input/fig1.png",
            "viewbox": {"w": 200, "h": 150},
            "nodes": [{"id": "n1", "object_class": "cell", "x": 40, "y": 60,
                       "w": 60, "h": 40, "label": "Cell A"}], "edges": []}]}
        spec_path = os.path.join(work, "figure_spec.json")
        C.write_json(spec_path, spec)
        C.render_svgs(spec_path, style_path, out)
        # No PNG file -> status must stay partial and record the gap.
        C.finalize_result(os.path.join(out, "result.json"), "", "", style_path,
                          spec_path, out, [])
        loaded, _ = C.read_json_safe(os.path.join(out, "result.json"))
        assert loaded["status"] == "partial"
        assert any("missing SVG or PNG" in u for u in loaded.get("uncertainty", []))
    finally:
        shutil.rmtree(tmp, ignore_errors=True)


def main():
    check("empty input degrades to insufficient_evidence", test_empty_input)
    check("bad JSON recorded without crash", test_bad_json)
    check("bad encoding falls back and warns", test_bad_encoding)
    check("output_contract keys echoed", test_contract_echo)
    check("SVG rendering deterministic and well-formed", test_svg_determinism)
    check("fingerprint ignores runtime timestamps", test_fingerprint_ignores_runtime)
    check("evidence locator+quote validation", test_evidence_validation)
    check("full pipeline yields valid complete result", test_full_pipeline)
    check("missing PNG preview downgrades to partial", test_missing_png_downgrades)
    if _FAILED:
        print(f"\nselftest FAILED: {len(_FAILED)} check(s): {_FAILED}")
        return 1
    print("\nselftest PASSED: all checks ok")
    return 0


if __name__ == "__main__":
    sys.exit(main())
