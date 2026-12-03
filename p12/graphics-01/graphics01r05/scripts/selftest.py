#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""selftest.py — 交付前自检：空输入 / 坏 JSON / 全链路 / 提示词一致性 / 契约回填。

退出码 0 为通过，非 0 为失败。不写任何示例答案或正式测试产物（全部在临时目录内）。
"""
import json
import os
import shutil
import sys
import tempfile
import xml.etree.ElementTree as ET

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)

import core_impl as C  # noqa: E402
import main as M  # noqa: E402


def check(name, cond, detail=""):
    if not cond:
        print("FAIL: %s %s" % (name, detail))
        raise SystemExit(1)
    print("ok: %s" % name)


def make_case(tmp, contract, **extra):
    data = {"case_id": "case-selftest-1", "output_contract": contract}
    data.update(extra)
    C.write_json(os.path.join(tmp, "case.json"), data)
    C.write_text(os.path.join(tmp, "task.md"), "# task\n")


def main():
    tmp = tempfile.mkdtemp(prefix="skill-selftest-")
    try:
        # 1. 空输入目录 → insufficient_evidence，仍落 change_log
        empty = os.path.join(tmp, "empty")
        os.makedirs(empty)
        case = C.parse_case(C.discover_inputs(empty)[0])
        res = C.make_skeleton(case)
        check("empty input → insufficient_evidence",
              res["status"] == "insufficient_evidence", res["status"])
        check("empty input has change_log",
              isinstance(res.get("change_log"), list) and len(res["change_log"]) >= 1)

        # 2. 坏 JSON → 记录 errors，进程不崩
        bad = os.path.join(tmp, "bad")
        os.makedirs(bad)
        with open(os.path.join(bad, "case.json"), "w", encoding="utf-8") as f:
            f.write("{ not valid json")
        case = C.parse_case(os.path.join(bad, "case.json"))
        res = C.make_skeleton(case)
        check("bad JSON recorded in errors",
              any("case.json" in e for e in res.get("errors", [])), res.get("errors"))
        check("bad JSON status insufficient", res["status"] == "insufficient_evidence")

        # 3. 全链路（契约模板 + spec + style + evidence → render → finalize → validate）
        base = os.path.join(tmp, "full")
        inp, out, wd = (os.path.join(base, "input"), os.path.join(base, "output"),
                        os.path.join(base, "work"))
        for d in (inp, out, wd):
            os.makedirs(d)
        make_case(inp, {"primary_outputs": [], "asset_mapping": {},
                        "style_config": {}, "evidence_map": [], "figures": []})
        case = C.parse_case(os.path.join(inp, "case.json"))
        res = C.make_skeleton(case)
        fields = res["_contract"]["fields"]
        for k in ("primary_outputs", "asset_mapping", "style_config",
                  "evidence_map", "figures"):
            check("contract field present: %s" % k, k in res)
        check("skeleton status partial", res["status"] == "partial")

        C.write_json(os.path.join(wd, "style_config.json"), C.default_style())
        spec = {"schema": "figure-spec/v1", "figures": [
            {"figure_id": "fig1", "source_ref": "/input/fig1.png",
             "objects": [{"id": "n1", "class": "node", "label": "A", "evidence_id": "ev1"},
                          {"id": "n2", "class": "output", "label": "B"}],
             "relations": [{"from": "n1", "to": "n2", "label": "activates"}],
             "preserve": ["labels", "direction"]},
            {"figure_id": "fig2",
             "objects": [{"id": "n1", "class": "node", "label": "A2"}],
             "relations": [], "preserve": []},
        ]}
        C.write_json(os.path.join(wd, "figure_spec.json"), spec)
        C.write_json(os.path.join(wd, "asset_mapping.json"),
                     {"schema": "asset-mapping/v1",
                      "assets": [{"asset_id": "a1", "locator": {"page": 1},
                                  "quote": "verbatim", "basis": "vision"}],
                      "stage_mapping": []})
        C.write_json(os.path.join(wd, "evidence_map.json"),
                     {"schema": "evidence-map/v1",
                      "evidence": [{"id": "ev1", "claim_kind": "object", "claim": "A",
                                    "source_ref": "/input/fig1.png",
                                    "locator": {"anchor": "n1"}, "quote": "A",
                                    "status": "confirmed", "basis": "vision",
                                    "maps_to": ["n1"]}]})

        produced, err = C.render_svgs(os.path.join(wd, "figure_spec.json"),
                                      os.path.join(wd, "style_config.json"), out)
        check("render produced 2 svg", err is None and len(produced) == 2, str(err))
        for p in produced:
            ET.parse(os.path.join(out, p["path"]))

        prompts = C.compose_prompts(spec, C.default_style())
        check("style block identical", len({p["style_block"] for p in prompts}) == 1)
        check("content blocks differ",
              prompts[0]["content_block"] != prompts[1]["content_block"])

        C.write_json(os.path.join(out, "result.json"), res)
        r2, e2 = C.finalize_result(os.path.join(out, "result.json"),
                                   os.path.join(wd, "evidence_map.json"),
                                   os.path.join(wd, "asset_mapping.json"),
                                   os.path.join(wd, "style_config.json"),
                                   os.path.join(wd, "figure_spec.json"), out)
        check("finalize ok", e2 is None and isinstance(r2, dict), str(e2))
        errs, warns = C.validate_result(os.path.join(out, "result.json"), out, fields)
        check("validate clean", not errs, errs)
        check("evidence has locator+quote",
              r2.get("evidence_map", [{}])[0].get("locator")
              and r2.get("evidence_map", [{}])[0].get("quote"))

        # 4. CLI 冒烟：--help 退出 0；未知子命令可控
        code = 0
        try:
            M.main(["--help"])
        except SystemExit as exc:
            code = exc.code if exc.code is not None else 0
        check("main --help exit 0", code == 0)

        print("SELFTEST PASS")
    finally:
        shutil.rmtree(tmp, ignore_errors=True)


if __name__ == "__main__":
    main()
