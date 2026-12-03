#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""selftest.py — sci-text-proofreader 交付前自检。

在临时目录构造最小案例，跑通 scaffold → extract → render → export →
validate → merge 全链路，校验关键产物与证据字段，最后清理临时目录。
只依赖 Python 标准库；退出码 0 为通过，非 0 为失败。
"""
import importlib.util
import json
import os
import shutil
import sys
import tempfile
import xml.etree.ElementTree as ET

HERE = os.path.dirname(os.path.abspath(__file__))
MAIN = os.path.join(HERE, "main.py")

CASE = {
    "case_id": "selftest-001",
    "output_contract": {"required_files": ["figure.svg"]},
    "glossary": {"浓度": "Concentration"},
}

SVG = """<?xml version="1.0" encoding="UTF-8"?>
<svg xmlns="http://www.w3.org/2000/svg" width="400" height="160">
  <text id="t1" x="20" y="40" font-family="Arial" font-size="12">Temperature (°C)</text>
  <text x="20" y="80" font-family="Arial" font-size="12">浓度</text>
</svg>
"""

TASK = "# selftest\n文字修正与中英双语排版自检案例。\n"


def load_main():
    spec = importlib.util.spec_from_file_location("sct_main", MAIN)
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


def svg_has_text(path, needle):
    try:
        tree = ET.parse(path)
        return needle in " ".join(t.text or "" for t in tree.getroot().iter())
    except Exception:
        return False


def svg_has_attr(path, attr):
    try:
        tree = ET.parse(path)
        return any(attr in el.attrib for el in tree.getroot().iter())
    except Exception:
        return False


def main():
    mod = load_main()
    tmp = tempfile.mkdtemp(prefix="sct-selftest-")
    inp = os.path.join(tmp, "input")
    out = os.path.join(tmp, "output")
    work = os.path.join(tmp, "work")
    os.makedirs(inp)
    os.makedirs(out)
    os.makedirs(work)
    failures = []

    def check(name, cond, detail=""):
        if cond:
            print("[PASS] %s%s" % (name, (" — " + detail) if detail else ""))
        else:
            print("[FAIL] %s%s" % (name, (" — " + detail) if detail else ""))
            failures.append(name)

    try:
        with open(os.path.join(inp, "case.json"), "w", encoding="utf-8") as f:
            json.dump(CASE, f, ensure_ascii=False)
        with open(os.path.join(inp, "task.md"), "w", encoding="utf-8") as f:
            f.write(TASK)
        with open(os.path.join(inp, "figure.svg"), "w", encoding="utf-8") as f:
            f.write(SVG)

        result_path = os.path.join(out, "result.json")

        rc = mod.run(["scaffold", "--input", inp, "--out", out, "--work", work])
        res = json.load(open(result_path, encoding="utf-8"))
        check("scaffold 退出码 0", rc == 0)
        check("scaffold 写 case_id", res.get("case_id") == "selftest-001")
        check("scaffold 回填 output_contract", "required_files" in res)
        check("scaffold 初始 status=partial", res.get("status") == "partial")

        rc = mod.run(["extract", "--input", inp, "--out", out, "--work", work])
        report = json.load(open(os.path.join(work, "extraction_report.json"),
                                encoding="utf-8"))
        plan = json.load(open(os.path.join(work, "work_plan.json"), encoding="utf-8"))
        items = report["figures"][0]["text_items"]
        check("extract 退出码 0", rc == 0)
        check("extract 抽取文字项", len(items) == 2, "items=%d" % len(items))
        check("extract 词表同源", plan.get("glossary", {}).get("浓度") == "Concentration")

        # 模拟 Agent 在抽取后填入勘误
        plan["corrections"].append({
            "id": "fix_001", "element": "text-2", "match": "浓度",
            "original": "浓度", "replacement": "浓度 Concentration",
            "kind": "bilingual", "reason": "补齐英文标签", "basis": "glossary",
            "confirmed": True,
        })
        with open(os.path.join(work, "work_plan.json"), "w", encoding="utf-8") as f:
            json.dump(plan, f, ensure_ascii=False)

        out_svg = os.path.join(out, "figure.svg")
        rc = mod.run(["render", "--plan", os.path.join(work, "work_plan.json"),
                      "--svg", out_svg])
        check("render 退出码 0", rc == 0)
        check("render 写入双语文本", svg_has_text(out_svg, "浓度 Concentration"))
        check("render 写入证据互指", svg_has_attr(out_svg, "data-evidence-id"))

        rc = mod.run(["export", "--svg", out_svg, "--out", out, "--work", work])
        recs = json.load(open(os.path.join(work, "export_records.json"),
                              encoding="utf-8"))
        check("export 退出码 0", rc == 0)
        check("export 记录 PNG/PDF", len(recs.get("records", [])) == 2)
        check("export 失败也如实记录", all("status" in r for r in recs["records"]))

        rc = mod.run(["merge", "--result", result_path,
                      "--plan", os.path.join(work, "work_plan.json"),
                      "--work", work, "--out", out])
        res = json.load(open(result_path, encoding="utf-8"))
        check("merge 退出码 0", rc == 0)
        check("merge 折叠 evidence_map", len(res.get("evidence_map", [])) == 1)
        check("evidence 含 locator+quote",
              bool(res["evidence_map"][0].get("locator"))
              and bool(res["evidence_map"][0].get("quote")))
        check("merge 写 editable_source_files",
              any(f.get("path") == "figure.svg"
                  for f in res.get("editable_source_files", [])))

        rc = mod.run(["validate", "--result", result_path, "--output-dir", out])
        check("validate 退出码 0", rc == 0)

        rc = mod.run([])
        check("无子命令退出码 0（打印帮助）", rc == 0)
    except Exception as e:  # noqa: BLE001
        check("整体无异常", False, repr(e))
    finally:
        shutil.rmtree(tmp, ignore_errors=True)

    if failures:
        print("\nFAIL: failed checks -> " + ", ".join(failures))
    else:
        print("\nPASS: all checks passed")
    return 0 if not failures else 1


if __name__ == "__main__":
    sys.exit(main())
