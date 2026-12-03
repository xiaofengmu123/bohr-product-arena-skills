#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""selftest.py — XRD 图稿自查与修复 Skill 自测（评分维度对齐版）。

在临时目录构造合成案例（case.json + task.md + 一份两列 XRD 数据），走通
scaffold → inspect → check → render → export → validate → merge → validate 全链路，
并额外覆盖空输入与坏 JSON 两种降级场景。断言：
  1) 每步退出码为 0；
  2) result.json 可解析、case_id/status 合法、output_contract 回填；
  3) figure.svg 可被 XML 解析且含 data-evidence-id；
  4) 终态 rubric_coverage 覆盖全部 machine 可核子项（18/18）；
  5) 重复运行 scaffold 的确定性（忽略时间戳后字节一致）。

退出码 0 为通过。
"""
import json
import os
import subprocess
import sys
import tempfile
import xml.etree.ElementTree as ET

HERE = os.path.dirname(os.path.abspath(__file__))
MAIN = os.path.join(HERE, "main.py")

CASE = {
    "case_id": "xrd-selftest-001",
    "output_contract": {
        "required_files": ["figure.svg"],
        "report": {"format": "json", "fields": ["case_id", "status", "findings"]},
    },
    "materials": ["sample.xy"],
}

TASK = "# XRD 图稿自查与修复（自测）\n\n检查横坐标为 2θ、纵坐标为强度，修复后输出 SVG 与 PNG。\n"

XY = """# 2theta  intensity
20.0  120
25.0  340
27.45 1000
30.0  460
36.09 680
40.0  210
"""

EVIDENCE = [
    {
        "id": "ev_001", "claim_kind": "series", "claim": "sample.xy 为衍射曲线数据",
        "source_ref": "sample.xy",
        "locator": {"file": "sample.xy", "line": 4, "anchor": "第 4 行"},
        "quote": "27.45 1000", "status": "confirmed", "basis": "data",
        "maps_to": ["s1"], "notes": "",
    },
    {
        "id": "ev_002", "claim_kind": "axis", "claim": "横坐标为 2θ（度）",
        "source_ref": "task.md",
        "locator": {"file": "task.md", "anchor": "题面"},
        "quote": "2θ", "status": "confirmed", "basis": "text",
        "maps_to": ["axes.x"], "notes": "",
    },
]


def run(*args):
    return subprocess.run([sys.executable, "-B", MAIN] + list(args),
                          capture_output=True, text=True, timeout=120)


def step(name, args):
    r = run(*args)
    if r.returncode != 0:
        raise AssertionError("%s 退出码 %d: %s" % (name, r.returncode, r.stderr or r.stdout))
    return r


def setup(base):
    ind, out, work = (os.path.join(base, "input"), os.path.join(base, "output"),
                      os.path.join(base, "work"))
    os.makedirs(ind)
    with open(os.path.join(ind, "case.json"), "w", encoding="utf-8") as fh:
        json.dump(CASE, fh)
    with open(os.path.join(ind, "task.md"), "w", encoding="utf-8") as fh:
        fh.write(TASK)
    with open(os.path.join(ind, "sample.xy"), "w", encoding="utf-8") as fh:
        fh.write(XY)
    return ind, out, work


def main():
    base = tempfile.mkdtemp(prefix="xrd-selftest-")
    ind, out, work = setup(base)

    # 1. 正常合成案例全链路
    step("scaffold", ["scaffold", "--input", ind, "--out", out, "--work", work])
    r1 = json.loads(open(os.path.join(out, "result.json"), encoding="utf-8").read())
    assert r1["case_id"] == "xrd-selftest-001", "case_id 回填错误"
    assert r1["status"] == "partial", "初始 status 应为 partial"
    assert "output_contract_filled" in r1, "output_contract 未回填"
    assert "rubric" in r1, "rubric 未写入骨架"

    step("inspect", ["inspect", "--input", ind, "--out", out, "--work", work])
    model_path = os.path.join(work, "figure_model.json")
    assert os.path.exists(model_path), "figure_model.json 未生成"
    model = json.loads(open(model_path, encoding="utf-8").read())
    assert model["series"][0]["point_count"] == 6, "数据表未解析成 6 个点"
    # 补证据回指：把 evidence_id 写进 series，使 SVG 带 data-evidence-id
    model["series"][0]["evidence_id"] = "ev_001"
    with open(model_path, "w", encoding="utf-8") as fh:
        json.dump(model, fh, ensure_ascii=False, indent=2)
    with open(os.path.join(work, "evidence_map.json"), "w", encoding="utf-8") as fh:
        json.dump(EVIDENCE, fh, ensure_ascii=False, indent=2)

    step("check", ["check", "--model", model_path, "--out", work])
    fnd = json.loads(open(os.path.join(work, "findings.json"), encoding="utf-8").read())
    assert isinstance(fnd, list) and len(fnd) > 0, "findings 应为非空列表"
    assert all(f["severity"] != "error" for f in fnd), "正确模型不应产生 error 级 finding"

    svg_path = os.path.join(out, "figure.svg")
    step("render", ["render", "--model", model_path, "--svg", svg_path, "--work", work])
    ET.parse(svg_path)
    assert "data-evidence-id" in open(svg_path, encoding="utf-8").read(), "SVG 缺 data-evidence-id"

    step("export", ["export", "--svg", svg_path, "--out", out, "--work", work])

    step("validate", ["validate", "--result", os.path.join(out, "result.json"),
                      "--output-dir", out, "--work", work])
    step("merge", ["merge", "--result", os.path.join(out, "result.json"),
                   "--work", work, "--output-dir", out])
    r2 = json.loads(open(os.path.join(out, "result.json"), encoding="utf-8").read())
    assert r2["status"] == "complete", "终态 status 应为 complete，实际 %s" % r2["status"]
    vr = json.loads(step("validate", ["validate", "--result", os.path.join(out, "result.json"),
                                      "--output-dir", out, "--work", work]).stdout)
    assert vr.get("ok") is True, "validate 未通过: %s" % vr.get("errors")

    total = sum(d["total"] for d in r2["rubric_coverage"])
    covered = sum(d["covered"] for d in r2["rubric_coverage"])
    assert total == 18, "评分维度子项总数应为 18，实际 %d" % total
    assert covered == total, "rubric_coverage 未全覆盖: %d/%d" % (covered, total)
    assert r2["runtime"]["validation"]["ran"] is True, "validate 运行结果未记录"

    # 2. 空输入目录降级
    empty = os.path.join(base, "empty-in")
    os.makedirs(empty)
    r = step("scaffold-empty", ["scaffold", "--input", empty, "--out",
                                os.path.join(base, "empty-out"), "--work", os.path.join(base, "empty-work")])
    re_ = json.loads(open(os.path.join(base, "empty-out", "result.json"), encoding="utf-8").read())
    assert re_["case_id"] == "unknown", "空输入 case_id 应为 unknown"
    assert re_["status"] == "partial", "空输入仍应落 partial 骨架"

    # 3. 坏 JSON 降级
    bad = os.path.join(base, "bad-in")
    os.makedirs(bad)
    with open(os.path.join(bad, "case.json"), "w", encoding="utf-8") as fh:
        fh.write("{ not valid json ")
    step("scaffold-bad", ["scaffold", "--input", bad, "--out",
                          os.path.join(base, "bad-out"), "--work", os.path.join(base, "bad-work")])
    rb = json.loads(open(os.path.join(base, "bad-out", "result.json"), encoding="utf-8").read())
    assert rb["case_id"] == "unknown", "坏 JSON case_id 应为 unknown"

    # 4. 确定性：重跑 scaffold 两次，忽略时间戳后一致
    step("scaffold-d1", ["scaffold", "--input", ind, "--out", out, "--work", work])
    a = json.loads(open(os.path.join(out, "result.json"), encoding="utf-8").read())
    step("scaffold-d2", ["scaffold", "--input", ind, "--out", out, "--work", work])
    b = json.loads(open(os.path.join(out, "result.json"), encoding="utf-8").read())

    def strip_time(o):
        if isinstance(o, dict):
            return {k: strip_time(v) for k, v in o.items()
                    if k not in ("started_at", "time", "generated_at", "at")}
        if isinstance(o, list):
            return [strip_time(x) for x in o]
        return o

    assert strip_time(a) == strip_time(b), "重复运行 scaffold 结果不一致"

    print("selftest OK: status=%s rubric=%d/%d determinism=ok" % (r2["status"], covered, total))
    return 0


if __name__ == "__main__":
    try:
        sys.exit(main())
    except AssertionError as exc:
        print("selftest FAILED: %s" % exc, file=sys.stderr)
        sys.exit(1)
