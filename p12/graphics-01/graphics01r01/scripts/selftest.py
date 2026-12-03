#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""selftest.py — series-figure-unifier 自检。

覆盖：骨架落盘、空输入降级、坏 JSON 降级、抽取、prompt 组装、合并、校验。
只用 Python 标准库；退出码 0 为通过。交付前必须运行。
"""
import json
import os
import sys
import tempfile
import types

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)

import core_impl as C  # noqa: E402
import main as M  # noqa: E402


def _ns(**kw):
    kw.setdefault("input", "/input")
    kw.setdefault("out", "/app/output")
    kw.setdefault("work", "/app/work")
    return types.SimpleNamespace(**kw)


def _check(cond, msg):
    if not cond:
        print("[FAIL] %s" % msg)
        sys.exit(1)
    print("[ ok ] %s" % msg)


def main():
    base = tempfile.mkdtemp(prefix="series-figure-selftest-")
    inp = os.path.join(base, "input")
    out = os.path.join(base, "output")
    work = os.path.join(base, "work")
    os.makedirs(inp, exist_ok=True)

    # --- 1) 空输入降级 ---
    rc = M.cmd_scaffold(_ns(input=inp, out=out, work=work))
    _check(rc == 0, "空输入 scaffold 退出码 0")
    res = C.load_json(os.path.join(out, "result.json"))
    _check(isinstance(res, dict) and res.get("case_id") == "unknown",
           "空输入 case_id=unknown")
    _check(res.get("status") == "partial" and res.get("uncertainty"),
           "空输入 status=partial 且 uncertainty 非空")

    # --- 2) 坏 JSON 降级 ---
    with open(os.path.join(inp, "case.json"), "w", encoding="utf-8") as f:
        f.write("{ this is not valid json ")
    rc = M.cmd_scaffold(_ns(input=inp, out=out, work=work))
    _check(rc == 0, "坏 JSON scaffold 不崩溃且退出码 0")

    # --- 3) 正常 fixture ---
    contract = {"figures": [], "asset_mapping": [], "style_config_path": "style_spec.json"}
    case = {
        "case_id": "case-demo-001",
        "output_contract": contract,
        "figures": [{"id": "fig_1", "description": "信号通路示意",
                     "objects": ["受体", "激酶"], "preserve": ["方向", "节点数"]}],
        "objects": {"o1": {"label": "受体"}, "o2": {"label": "激酶"}},
        "assets": {"a1": {"path": "assets/a1.png"}},
    }
    with open(os.path.join(inp, "case.json"), "w", encoding="utf-8") as f:
        json.dump(case, f, ensure_ascii=False)
    with open(os.path.join(inp, "task.md"), "w", encoding="utf-8") as f:
        f.write("# 测试任务\n\n统一配色与字体。\n")
    # 一个假素材图
    os.makedirs(os.path.join(inp, "assets"), exist_ok=True)
    with open(os.path.join(inp, "assets", "a1.png"), "wb") as f:
        f.write(b"fake-png")

    M.cmd_scaffold(_ns(input=inp, out=out, work=work))
    res = C.load_json(os.path.join(out, "result.json"))
    _check(res.get("case_id") == "case-demo-001", "正常 case_id 正确")
    for k in contract:
        _check(k in res, "result 回填 output_contract 字段: %s" % k)

    M.cmd_extract(_ns(input=inp, out=out, work=work))
    report = C.load_json(os.path.join(work, "extraction_report.json"))
    _check(isinstance(report, dict) and report.get("images"),
           "extract 产出图像清单")

    spec = {
        "schema_version": "1.0.0",
        "style": {"palette": ["#1f77b4", "#d62728"], "font": "Arial",
                  "icon_style": "线性图标", "rendering": "扁平无阴影",
                  "summary": {"palette": ["#1f77b4"], "font": "Arial"}},
        "objects": {"o1": {"label": "受体", "source_ref": "case.json"},
                    "o2": {"label": "激酶", "source_ref": "case.json"}},
        "asset_mapping": [{"object_id": "o1", "asset_ref": "assets/a1.png",
                           "used_in": ["fig_1"], "evidence_id": "ev_002",
                           "status": "confirmed"}],
        "figures": [{"id": "fig_1", "description": "信号通路示意",
                     "objects": ["受体", "激酶"], "preserve": ["方向", "节点数"],
                     "reference_image": "ref.png"}],
    }
    spec_path = os.path.join(work, "style_spec.json")
    C.save_json(spec_path, spec)
    prompts = C.build_prompts(spec)
    _check(len(prompts["figures"]) == 1 and prompts["style_block"],
           "prompt 组装含风格块与逐图内容")

    evidence = [
        {"id": "ev_001", "claim_kind": "object", "claim": "对象 o1 为受体",
         "source_ref": "case.json", "basis": "text",
         "locator": {"path": "objects.o1", "line": 1, "anchor": "objects"},
         "quote": "受体", "status": "confirmed", "maps_to": ["style_spec.objects.o1"],
         "conflict_with": [], "notes": ""},
        {"id": "ev_002", "claim_kind": "asset_mapping",
         "claim": "o1 使用素材 assets/a1.png", "source_ref": "case.json",
         "basis": "text", "locator": {"path": "assets.a1"},
         "quote": "assets/a1.png", "status": "confirmed",
         "maps_to": ["style_spec.asset_mapping[0]"], "conflict_with": [], "notes": ""},
    ]
    ev_path = os.path.join(work, "evidence_map.json")
    C.save_json(ev_path, evidence)

    # 生成一个假的图稿文件，使 validate 的产物检查通过
    os.makedirs(os.path.join(out, "figures"), exist_ok=True)
    with open(os.path.join(out, "figures", "fig_1.png"), "wb") as f:
        f.write(b"fake-figure")

    M.cmd_merge(_ns(result=os.path.join(out, "result.json"), spec=spec_path,
                    evidence=ev_path, output_dir=out))
    res = C.load_json(os.path.join(out, "result.json"))
    _check(len(res.get("evidence_map", [])) == 2, "merge 写入 evidence_map")
    _check(len(res.get("asset_mapping", [])) == 1, "merge 写入 asset_mapping")
    _check(res.get("style_config", {}).get("path") == "style_spec.json",
           "merge 写入 style_config 引用")

    # 让 result 的 figures 指向真实文件，验证 validate 全绿
    res["figures"] = [{"id": "fig_1", "path": "figures/fig_1.png",
                       "format": "png", "evidence_ids": ["ev_001"]}]
    res["style_config"]["path"] = "style_spec.json"
    C.save_json(os.path.join(out, "result.json"), res)
    errors, warnings = C.validate_result(os.path.join(out, "result.json"), out)
    _check(not errors, "validate 无错误（errors=%s）" % errors)

    # --- 4) 缺 locator/quote 应被校验捕获 ---
    bad = dict(res)
    bad["evidence_map"] = [{"id": "ev_x", "claim": "无定位"}]
    C.save_json(os.path.join(out, "result.json"), bad)
    errors, _ = C.validate_result(os.path.join(out, "result.json"), out)
    _check(any("locator" in e for e in errors), "validate 捕获缺 locator")

    print("\nselftest OK  temp=%s" % base)
    return 0


if __name__ == "__main__":
    sys.exit(main())
