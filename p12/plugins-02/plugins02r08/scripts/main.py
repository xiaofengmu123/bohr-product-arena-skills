#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""科研协作插件生成器（DSH Skill 主体）。

从 /input 中发现案例材料，识别协作类型，生成：
  - /app/output/result.json（含 case_id、状态、契约字段、证据映射）
  - /app/output/plugin/（可被 DSH 加载的插件本体）
  - /app/output/README.md、sample/、evidence_map.json

只依赖 Python 标准库；默认参数指向 /input、/app/output、/app/work。
确定性：同一输入重复运行，产物一致（不覆盖已存在的产物，除非 --overwrite）。
"""

import argparse
import hashlib
import json
import os
import re
import sys
import time

for _s in (sys.stdout, sys.stderr):
    try:
        _s.reconfigure(encoding="utf-8", errors="replace")
    except Exception:  # noqa: BLE001
        pass

DEFAULT_INPUT = "/input"
DEFAULT_OUTPUT = "/app/output"
DEFAULT_WORK = "/app/work"
MAX_FILE_BYTES = 2 * 1024 * 1024  # 2MB

VALID_STATUS = ("ok", "partial", "insufficient_evidence", "input_error")


# --------------------------------------------------------------------------- #
# 基础工具
# --------------------------------------------------------------------------- #
def utc_now():
    return time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime())


def log(msg):
    print("[collab-plugin] %s" % msg, file=sys.stderr)


def read_text(path, errors):
    """按多种编码读取文本，容错降级；失败返回 None。"""
    if not os.path.isfile(path):
        return None
    if os.path.getsize(path) > MAX_FILE_BYTES:
        errors.append({"file": os.path.basename(path), "issue": "size>2MB skipped"})
        return None
    for enc in ("utf-8-sig", "utf-8", "gb18030", "latin-1"):
        try:
            with open(path, "r", encoding=enc) as f:
                return f.read()
        except (UnicodeDecodeError, ValueError):
            continue
    errors.append({"file": os.path.basename(path), "issue": "unreadable encoding"})
    return None


def write_text(path, content):
    os.makedirs(os.path.dirname(path) or ".", exist_ok=True)
    with open(path, "w", encoding="utf-8") as f:
        f.write(content)
    return path


def write_json(path, obj):
    write_text(path, json.dumps(obj, ensure_ascii=False, indent=2) + "\n")


def load_json_tolerant(path, errors):
    """解析 JSON，坏 JSON 降级为部分提取，不崩溃。"""
    raw = read_text(path, errors)
    if raw is None:
        return None, raw
    try:
        return json.loads(raw), raw
    except Exception as e:  # noqa: BLE001
        errors.append({"file": os.path.basename(path), "issue": "bad JSON: %s" % e})
        return salvage_json(raw), raw


def salvage_json(raw):
    """从坏 JSON 文本中尽力提取 id/title/描述字段。"""
    obj = {"_salvaged": True}
    for key, pat in (
        ("id", r'"id"\s*:\s*"([^"]+)"'),
        ("challenge_id", r'"challenge_id"\s*:\s*"([^"]+)"'),
        ("armiId", r'"armiId"\s*:\s*"([^"]+)"'),
        ("title", r'"title"\s*:\s*"([^"]+)"'),
        ("abstract", r'"abstract"\s*:\s*"([^"]+)"'),
    ):
        m = re.search(pat, raw)
        if m:
            obj[key] = m.group(1)
    m = re.search(r'"content"\s*:\s*"(.*)"', raw, re.S)
    if m:
        obj["content"] = m.group(1)
    return obj


# --------------------------------------------------------------------------- #
# 输入发现
# --------------------------------------------------------------------------- #
def discover(input_dir, errors):
    """扫描输入目录，返回文件清单（相对路径）。"""
    found = []
    if not os.path.isdir(input_dir):
        return found
    for root, _dirs, files in os.walk(input_dir):
        for name in sorted(files):
            abs_path = os.path.join(root, name)
            rel = os.path.relpath(abs_path, input_dir).replace("\\", "/")
            low = name.lower()
            if low == "case.json":
                kind = "case"
            elif low == "task.md" or low.endswith("task.md"):
                kind = "task"
            elif low in ("notes.md", "readme.md", "materials.md"):
                kind = "note"
            elif "/materials/" in "/" + rel or rel.startswith("materials/"):
                kind = "material"
            else:
                kind = "unknown"
            found.append({"rel": rel, "abs": abs_path, "name": name, "kind": kind})
    return found


def extract_case(case_obj, raw_text):
    """从 case 对象/原文中提取稳定字段。"""
    if not isinstance(case_obj, dict):
        case_obj = {}
    desc_candidates = []
    for key in ("content", "description", "abstract", "summary", "scenario", "text"):
        v = case_obj.get(key)
        if isinstance(v, str) and v.strip():
            desc_candidates.append(v.strip())
    if not desc_candidates and raw_text:
        desc_candidates.append(raw_text.strip())

    case_id = (
        case_obj.get("case_id")
        or case_obj.get("id")
        or case_obj.get("challenge_id")
        or case_obj.get("armiId")
        or (case_obj.get("_salvaged") and (case_obj.get("id") or case_obj.get("challenge_id")))
        or "unknown"
    )
    title = (
        case_obj.get("title")
        or case_obj.get("name")
        or (desc_candidates[0][:80] if desc_candidates else "unknown")
    )
    return {
        "case_id": str(case_id),
        "title": str(title),
        "description": desc_candidates[0] if desc_candidates else "",
        "extra_contract": case_obj.get("output_contract"),
    }


def detect_type(text):
    """按关键词识别协作类型。"""
    t = text.lower()
    lit = ("文献", "筛选", "综述", "标题", "摘要", "纳入", "排除", "一致性", "讨论")
    fig = ("图", "显微", "切片", "裁剪", "配图", "omero", "原图", "标注", "审稿", "panel")
    data = ("数据", "交接", "版本", "csv", "共享", "同步", "协议", "记录")
    if any(k in t for k in fig):
        return "figure_verification"
    if any(k in t for k in lit):
        return "literature_screening"
    if any(k in t for k in data):
        return "data_handoff"
    return "generic"


def extract_quotes(text, max_n=6):
    """从描述文本中抽取候选证据行。"""
    lines = [ln.strip() for ln in re.split(r"[\n。；;]+", text) if ln.strip()]
    quotes = []
    for i, ln in enumerate(lines[:max_n]):
        if len(ln) > 6:
            quotes.append({"locator": "case.json#content", "quote": ln[:500]})
    return quotes


# --------------------------------------------------------------------------- #
# result.json 契约
# --------------------------------------------------------------------------- #
def build_result(facts, start_ts, errors, degradations):
    if not facts["description"]:
        status = "insufficient_evidence"
    elif facts["read_error"]:
        status = "input_error"
    else:
        status = "partial"
    result = {
        "case_id": facts["case_id"],
        "status": status,
        "title": facts["title"],
        "scenario_type": facts["scenario_type"],
        "summary": (facts["description"][:600] if facts["description"] else ""),
        "problem_analysis": {
            "roles": [],
            "handoff_pain": "",
            "research_impact": "",
            "development_rationale": "",
            "evidence": facts["quotes"],
        },
        "plugin": {
            "name": "collab-plugin",
            "type": facts["scenario_type"],
            "description": "",
            "added_capability": "",
            "reliability": "",
            "files": [],
            "workflow": "",
        },
        "real_use": {
            "collaborator_evidence": "not_reported",
            "measured_improvement": "not_reported",
            "cost_accounting": "not_reported",
        },
        "sources": facts["quotes"],
        "uncertainty": [],
        "change_log": [
            {"time": utc_now(), "action": "skeleton_written_by_main.py"}
        ],
        "errors": errors,
        "degradations": degradations,
        "pending_human": [],
        "limitations": [],
        "runtime": {
            "start_utc": start_ts,
            "end_utc": utc_now(),
            "elapsed_s": round(time.time() - start_epoch, 2),
            "model_requests": None,
        },
    }
    # 原样回填 output_contract 键
    if isinstance(facts["extra_contract"], dict):
        for k, v in facts["extra_contract"].items():
            result.setdefault(k, v if v is not None else None)
    return result


# --------------------------------------------------------------------------- #
# 插件配方（生成 plugin/ 插件本体）
# --------------------------------------------------------------------------- #
def recipe_literature(facts):
    """文献筛选合并插件：合并两位独立筛选者结果，只列意见不同的文献。"""
    skill = """---
name: literature-screening-merge
description: 合并两位独立研究者的文献筛选结果，按文献编号找出纳入/排除意见不一致的条目，供逐条对照摘要与理由并记录最终决定。当需要复核双人独立筛选的一致性时使用。
version: 1.0.0
---

# 文献筛选合并插件

## 用途
两位成员各自用 CSV 记录 `id,decision,reason`（decision 为 include/exclude），
本插件按文献编号合并两份结果，只列出意见不同的文章，并生成讨论与最终决定记录。

## 输入
- `sample/reviewer_a.csv`、`sample/reviewer_b.csv`：两位筛选者的记录。
- 可选 `sample/abstracts.csv`：`id,title,abstract`，用于逐条对照摘要。

## 调用
`python3 -B scripts/main.py --a reviewer_a.csv --b reviewer_b.csv --out merged/`

## 输出
- `merged/disagreements.csv`：意见不一致的条目（并排列出双方理由）。
- `merged/decisions.csv`：讨论后的最终决定（初始为空，供成员补写）。
"""
    script = """#!/usr/bin/env python3
# -*- coding: utf-8 -*-
import argparse, csv, os, sys

def read_rows(path):
    with open(path, newline='', encoding='utf-8-sig') as f:
        return {r.get('id', '').strip(): r for r in csv.DictReader(f)}

def main():
    p = argparse.ArgumentParser()
    p.add_argument('--a', required=True)
    p.add_argument('--b', required=True)
    p.add_argument('--out', default='merged')
    args = p.parse_args()
    os.makedirs(args.out, exist_ok=True)
    a, b = read_rows(args.a), read_rows(args.b)
    ids = sorted(set(a) | set(b))
    with open(os.path.join(args.out, 'disagreements.csv'), 'w', newline='', encoding='utf-8') as f:
        w = csv.writer(f)
        w.writerow(['id', 'decision_a', 'reason_a', 'decision_b', 'reason_b'])
        n = 0
        for i in ids:
            da = (a.get(i) or {}).get('decision', '').strip()
            db = (b.get(i) or {}).get('decision', '').strip()
            if da != db or (not a.get(i)) or (not b.get(i)):
                w.writerow([i, da, (a.get(i) or {}).get('reason', ''),
                            db, (b.get(i) or {}).get('reason', '')])
                n += 1
    with open(os.path.join(args.out, 'decisions.csv'), 'w', newline='', encoding='utf-8') as f:
        w = csv.writer(f); w.writerow(['id', 'final_decision', 'discussion_note'])
    print('disagreements: %d / total %d' % (n, len(ids)))

if __name__ == '__main__':
    main()
"""
    sample_a = "id,decision,reason\n1,include,讨论疫情期间绿地使用\n2,exclude,不相关\n3,include,方法可靠\n"
    sample_b = "id,decision,reason\n1,include,与综述主题相符\n2,include,或可保留\n3,exclude,样本量不足\n"
    readme = """# 文献筛选合并插件使用说明

## 安装
在 DeepSeek Harness 中安装本目录（含 SKILL.md 与 scripts/）。

## 用法
1. 两位成员分别填写 `sample/reviewer_a.csv`、`sample/reviewer_b.csv`。
2. 运行 `python3 -B scripts/main.py --a sample/reviewer_a.csv --b sample/reviewer_b.csv --out merged/`。
3. 查看 `merged/disagreements.csv`，对照摘要讨论后在 `merged/decisions.csv` 记录最终决定。

> 说明：`sample/` 内为脱敏样例，仅供复测；请替换为真实筛选记录。
"""
    return {
        "plugin/SKILL.md": skill,
        "plugin/scripts/main.py": script,
        "README.md": readme,
        "sample/reviewer_a.csv": sample_a,
        "sample/reviewer_b.csv": sample_b,
    }


def recipe_figure(facts):
    """配图核对插件：把论文小图与原图裁剪区域关联，供合作者核对。"""
    skill = """---
name: figure-verification
description: 把论文配图的小图与共享目录中的原始图、裁剪区域关联，合作者可并排核对“小图截自原图哪一块”，并在图上留批注。当需要复核显微图/配图与原始数据的对应关系时使用。
version: 1.0.0
---

# 配图核对插件

## 用途
制图成员为每幅小图填写 manifest，关联原图与裁剪位置（bbox），合作者据此核对。

## 输入
`sample/manifest.json`：数组，每项 `panel,source_image,crop:[x,y,w,h],note`。

## 调用
`python3 -B scripts/main.py --manifest sample/manifest.json --out verify/`

## 输出
`verify/verification_record.json`：面板→原图→裁剪区域→核对批注的映射。
"""
    script = """#!/usr/bin/env python3
# -*- coding: utf-8 -*-
import argparse, json, os

def main():
    p = argparse.ArgumentParser()
    p.add_argument('--manifest', required=True)
    p.add_argument('--out', default='verify')
    args = p.parse_args()
    with open(args.manifest, encoding='utf-8-sig') as f:
        items = json.load(f)
    record = []
    for it in items:
        record.append({
            'panel': it.get('panel'),
            'source_image': it.get('source_image'),
            'crop': it.get('crop', []),
            'note': it.get('note', ''),
            'annotation': it.get('annotation', None),
            'checked': False,
        })
    os.makedirs(args.out, exist_ok=True)
    with open(os.path.join(args.out, 'verification_record.json'), 'w', encoding='utf-8') as f:
        json.dump({'panels': record}, f, ensure_ascii=False, indent=2)
    print('panels: %d' % len(record))

if __name__ == '__main__':
    main()
"""
    sample = """[
  {"panel": "图2B", "source_image": "shared/raw/fig2_slice.tif", "crop": [120, 80, 400, 300], "note": "裁剪自左上角区域", "annotation": null}
]
"""
    readme = """# 配图核对插件使用说明

## 安装
在 DeepSeek Harness 中安装本目录。

## 用法
1. 制图成员在 `sample/manifest.json` 中填写每幅小图与原图、裁剪区域的关联。
2. 运行 `python3 -B scripts/main.py --manifest sample/manifest.json --out verify/`。
3. 合作者打开 `verify/verification_record.json` 核对，并在 `annotation` 字段留批注。

> 说明：`sample/` 内为脱敏样例；真实原图路径请按共享目录填写。
"""
    return {
        "plugin/SKILL.md": skill,
        "plugin/scripts/main.py": script,
        "README.md": readme,
        "sample/manifest.json": sample,
    }


def recipe_data_handoff(facts):
    """数据/任务交接插件：记录交接链、版本与贡献。"""
    skill = """---
name: data-handoff-log
description: 记录科研协作中的先后交接：谁在何时产出/修改了什么、下一位成员如何接着使用与核对。当双方先后处理材料、通过文件交接时使用。
version: 1.0.0
---

# 数据交接插件

## 用途
用 JSON 交接单记录每一步的产出者、时间、文件、方法与待办，保证贡献可核对。

## 调用
`python3 -B scripts/main.py --log sample/handoff.json --out handoff/`

## 输出
`handoff/provenance.json`：按时间排序的贡献链与待办。
"""
    script = """#!/usr/bin/env python3
# -*- coding: utf-8 -*-
import argparse, json, os

def main():
    p = argparse.ArgumentParser()
    p.add_argument('--log', required=True)
    p.add_argument('--out', default='handoff')
    args = p.parse_args()
    with open(args.log, encoding='utf-8-sig') as f:
        entries = json.load(f)
    entries = sorted(entries, key=lambda e: e.get('time', ''))
    os.makedirs(args.out, exist_ok=True)
    with open(os.path.join(args.out, 'provenance.json'), 'w', encoding='utf-8') as f:
        json.dump({'chain': entries, 'pending': [e for e in entries if e.get('todo')]},
                  f, ensure_ascii=False, indent=2)
    print('entries: %d' % len(entries))

if __name__ == '__main__':
    main()
"""
    sample = """[
  {"time": "2026-01-01", "who": "成员A", "action": "清洗数据", "file": "data_v1.csv", "method": "去除缺失", "todo": "成员B复核"}
]
"""
    readme = """# 数据交接插件使用说明

## 安装
在 DeepSeek Harness 中安装本目录。

## 用法
成员在 `sample/handoff.json` 追加自己的交接条目，运行脚本生成按时间排序的贡献链与待办。

> 说明：`sample/` 内为脱敏样例。
"""
    return {
        "plugin/SKILL.md": skill,
        "plugin/scripts/main.py": script,
        "README.md": readme,
        "sample/handoff.json": sample,
    }


def recipe_generic(facts):
    """通用协作插件：交接单 + 待办 + 贡献记录。"""
    return recipe_data_handoff(facts)


RECIPES = {
    "literature_screening": recipe_literature,
    "figure_verification": recipe_figure,
    "data_handoff": recipe_data_handoff,
    "generic": recipe_generic,
}


# --------------------------------------------------------------------------- #
# 主流程
# --------------------------------------------------------------------------- #
def write_artifact(root, rel, content, overwrite, kept):
    path = os.path.join(root, rel)
    if os.path.exists(path) and not overwrite:
        kept.append(rel)
        return path
    write_text(path, content)
    return path


def main():
    global start_epoch
    start_epoch = time.time()
    start_ts = utc_now()
    ap = argparse.ArgumentParser(description="科研协作插件生成器")
    ap.add_argument("--input", default=DEFAULT_INPUT)
    ap.add_argument("--output", default=DEFAULT_OUTPUT)
    ap.add_argument("--work", default=DEFAULT_WORK)
    ap.add_argument("--overwrite", action="store_true", help="覆盖已存在的产物")
    args = ap.parse_args()

    os.makedirs(args.output, exist_ok=True)
    os.makedirs(args.work, exist_ok=True)

    errors, degradations = [], []
    files = discover(args.input, errors)

    case_obj, case_raw, task_text = None, None, None
    case_path = next((f["abs"] for f in files if f["kind"] == "case"), None)
    task_path = next((f["abs"] for f in files if f["kind"] == "task"), None)

    read_error = False
    if case_path:
        case_obj, case_raw = load_json_tolerant(case_path, errors)
    else:
        read_error = True
        degradations.append("no case.json found in input")
    if task_path:
        task_text = read_text(task_path, errors)

    # 辅助材料合并进描述，用于类型识别
    aux = []
    for f in files:
        if f["kind"] in ("note", "material", "unknown"):
            t = read_text(f["abs"], errors)
            if t:
                aux.append(t[:2000])
    combined_desc = " ".join([case_raw or "", task_text or ""] + aux)
    if not combined_desc.strip() and case_obj:
        combined_desc = json.dumps(case_obj, ensure_ascii=False)

    info = extract_case(case_obj, case_raw)
    scenario_type = detect_type(combined_desc)
    quotes = extract_quotes(info["description"] or task_text or "", max_n=6)

    facts = {
        "case_id": info["case_id"],
        "title": info["title"],
        "description": info["description"] or (task_text or "")[:4000],
        "scenario_type": scenario_type,
        "extra_contract": info["extra_contract"],
        "quotes": quotes,
        "read_error": read_error,
        "files": [f["rel"] for f in files],
    }

    # 1) 先落盘骨架 result.json（任何异常都不影响此步）
    result = build_result(facts, start_ts, errors, degradations)
    result_path = write_artifact(args.output, "result.json",
                                 json.dumps(result, ensure_ascii=False, indent=2) + "\n",
                                 args.overwrite, [])
    # 2) 生成插件本体（recipe）
    recipe = RECIPES[scenario_type](facts)
    kept = []
    plugin_files = []
    for rel, content in recipe.items():
        write_artifact(args.output, rel, content, args.overwrite, kept)
        plugin_files.append(rel)
    # 3) 证据映射
    evidence_map = {
        "case_id": facts["case_id"],
        "scenario_type": scenario_type,
        "mapping": [
            {"output": "problem_analysis.evidence", "source": q["locator"], "quote": q["quote"]}
            for q in quotes
        ],
    }
    write_artifact(args.output, "evidence_map.json",
                   json.dumps(evidence_map, ensure_ascii=False, indent=2) + "\n",
                   args.overwrite, kept)
    # 4) 事实快照（供 Agent 增量改进）
    write_json(os.path.join(args.work, "facts.json"), facts)

    # 回填产物文件清单到 result（若刚生成则更新）
    try:
        with open(result_path, encoding="utf-8") as f:
            cur = json.load(f)
        cur["plugin"]["files"] = plugin_files
        write_json(result_path, cur)
    except Exception as e:  # noqa: BLE001
        errors.append({"issue": "update result files failed: %s" % e})

    log("status=%s type=%s files=%d kept=%d" %
        (result["status"], scenario_type, len(files), len(kept)))
    print(json.dumps({
        "case_id": facts["case_id"],
        "status": result["status"],
        "scenario_type": scenario_type,
        "result": os.path.join(args.output, "result.json"),
        "plugin_files": plugin_files,
        "errors": errors,
    }, ensure_ascii=False, indent=2))


if __name__ == "__main__":
    main()
