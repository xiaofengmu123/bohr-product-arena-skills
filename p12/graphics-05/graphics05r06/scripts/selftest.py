#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""selftest.py — XRD 图稿自查与修复 Skill 自测。

在临时目录构造一个合成案例（含 case.json + task.md + 一份两列 XRD 数据），
走通 scaffold → inspect → check → render → export → validate → merge 全链路，
断言：
  1) 每步退出码为 0；
  2) result.json 可解析、含 case_id/status 且 status 合法；
  3) figure.svg 可被 XML 解析；
  4) 重复运行 scaffold 的确定性（忽略时间戳后字节一致）。

退出码 0 为通过，非 0 为失败并打印具体断言错误。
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

TASK = """# XRD 图稿自查与修复（自测）

检查横坐标是否为 2θ、纵坐标是否为强度，主峰标注 (hkl)，修复后输出 SVG 与 PNG。
"""

XY = """# 2theta  intensity
20.0  120
25.0  340
27.45 1000
30.0  460
36.09 680
40.0  210
"""


def run(*args):
    return subprocess.run([sys.executable, "-B", MAIN] + list(args),
                          capture_output=True, text=True, timeout=120)


def step(name, args):
    r = run(*args)
    if r.returncode != 0:
        raise AssertionError("%s 退出码 %d: %s" % (name, r.returncode, r.stderr or r.stdout))
    return r


def main():
    base = tempfile.mkdtemp(prefix="xrd-selftest-")
    ind, out, work = os.path.join(base, "input"), os.path.join(base, "output"), os.path.join(base, "work")
    os.makedirs(ind)
    with open(os.path.join(ind, "case.json"), "w", encoding="utf-8") as fh:
        json.dump(CASE, fh)
    with open(os.path.join(ind, "task.md"), "w", encoding="utf-8") as fh:
        fh.write(TASK)
    with open(os.path.join(ind, "sample.xy"), "w", encoding="utf-8") as fh:
        fh.write(XY)

    step("scaffold", ["scaffold", "--input", ind, "--out", out, "--work", work])
    r1 = json.loads(open(os.path.join(out, "result.json"), encoding="utf-8").read())
    assert r1["case_id"] == "xrd-selftest-001", "case_id 回填错误"
    assert r1["status"] in ("partial", "complete", "failed")
    assert "output_contract_filled" in r1, "output_contract 未回填"

    step("inspect", ["inspect", "--input", ind, "--out", out, "--work", work])
    model_path = os.path.join(work, "figure_model.json")
    assert os.path.exists(model_path), "figure_model.json 未生成"
    model = json.loads(open(model_path, encoding="utf-8").read())
    assert model["series"][0]["point_count"] == 6, "数据表未解析成 6 个点"

    step("check", ["check", "--model", model_path, "--out", work])
    fnd_path = os.path.join(work, "findings.json")
    findings = json.loads(open(fnd_path, encoding="utf-8").read())
    assert isinstance(findings, list), "findings 应为列表"

    svg_path = os.path.join(out, "figure.svg")
    step("render", ["render", "--model", model_path, "--svg", svg_path])
    ET.parse(svg_path)  # 解析失败会抛异常

    step("export", ["export", "--svg", svg_path, "--out", out, "--work", work])

    step("merge", ["merge", "--result", os.path.join(out, "result.json"), "--work", work,
                   "--output-dir", out])
    r2 = json.loads(open(os.path.join(out, "result.json"), encoding="utf-8").read())
    assert r2["status"] in ("partial", "complete", "failed"), "终态 status 非法"

    step("validate", ["validate", "--result", os.path.join(out, "result.json"),
                      "--output-dir", out])
    vr = json.loads(step("validate", ["validate", "--result",
                                      os.path.join(out, "result.json"),
                                      "--output-dir", out]).stdout)
    assert vr.get("ok") is True, "validate 未通过: %s" % vr.get("errors")

    # 确定性：重跑 scaffold 后（去掉时间戳）应一致
    import core as C  # noqa: F401
    step("scaffold-2", ["scaffold", "--input", ind, "--out", out, "--work", work])
    def strip_time(o):
        if isinstance(o, dict):
            return {k: strip_time(v) for k, v in o.items() if k not in ("started_at", "time", "generated_at")}
        if isinstance(o, list):
            return [strip_time(x) for x in o]
        return o
    a = json.loads(open(os.path.join(out, "result.json"), encoding="utf-8").read())
    step("scaffold-3", ["scaffold", "--input", ind, "--out", out, "--work", work])
    b = json.loads(open(os.path.join(out, "result.json"), encoding="utf-8").read())
    assert strip_time(a) == strip_time(b), "重复运行 scaffold 结果不一致"

    print("selftest OK: case_id=%s status=%s findings=%d" %
          (r2["case_id"], r2["status"], len(r2.get("findings", []))))
    return 0


if __name__ == "__main__":
    try:
        sys.exit(main())
    except AssertionError as exc:
        print("selftest FAILED: %s" % exc, file=sys.stderr)
        sys.exit(1)
