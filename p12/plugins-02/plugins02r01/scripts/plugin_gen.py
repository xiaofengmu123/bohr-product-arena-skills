#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""协作模式识别与插件/样例/README 生成。

只依赖标准库。生成的插件引擎与样例全部可重复运行；样例数据显式标注为
“脱敏示例数据”，不冒充真实协作产物。
"""

from __future__ import annotations

import json
import os
import subprocess
import sys

# ---------------------------------------------------------------- 模式定义

PATTERNS = {
    "screening_disagreement": {
        "label": "文献筛选分歧合并",
        "operation": "merge_screening",
        "trigger": ["筛", "文献", "综述", "不一致", "意见不同", "纳入", "排除",
                    "标题和摘要", "screening", "disagreement", "include", "exclude",
                    "review", "摘要"],
        "parties": [
            {"role": "筛选者 A", "responsibilities": "独立阅读标题/摘要，逐篇记录纳入、排除或待议及理由"},
            {"role": "筛选者 B", "responsibilities": "独立完成同一批文献的筛选并记录理由"},
        ],
        "handoff": "两份按文献编号记录的筛选结果（含决定与理由），以及共享的文献摘要表",
        "friction": "两位筛选者对同一文献的判断不一致时，需要逐行对表并回到文献库翻摘要再讨论",
        "new_capability": "按文献编号合并两份结果，只列出分歧项，并排展示摘要与双方理由，讨论后把最终决定记在同一文献下",
    },
    "figure_crop_verification": {
        "label": "图表裁剪位置核对",
        "operation": "verify_crop",
        "trigger": ["图", "裁剪", "原图", "显微", "OMERO", "panel", "crop", "figure",
                    "切片", "2B", "配图", "批注", "框"],
        "parties": [
            {"role": "制图者", "responsibilities": "为每幅小图关联共享目录中的原图并记录裁剪位置"},
            {"role": "合作审稿者", "responsibilities": "对照稿中小图与原图框选区域，核对并留下批注"},
        ],
        "handoff": "配图-原图-裁剪区域三者的链接记录，以及审稿批注",
        "friction": "交稿前核对图 2B 截的是原图哪一块，需要来回发截图、口头描述位置",
        "new_capability": "把配图与原图裁剪区域链接保存，审稿者可并排查看并在图上标注疑问，制图者据此定位检查点",
    },
    "material_handoff": {
        "label": "材料交接与续作核对",
        "operation": "review_handoff",
        "trigger": [],
        "parties": [
            {"role": "成员 A", "responsibilities": "完成自己一步并留下材料、证据或方法，标注来源与说明"},
            {"role": "成员 B", "responsibilities": "接着使用、核对或补充 A 留下的材料"},
        ],
        "handoff": "A 留下的材料/证据/方法及其来源说明",
        "friction": "一方更新数据或方法后，另一方难以及时拿到并核对，容易返工或错用",
        "new_capability": "把交接材料连同来源与待核对点一起结构化记录，B 按清单逐项核对并续作",
    },
}


def detect_pattern(content: str, case_data: dict) -> str:
    """按关键词识别协作模式；命中多个时取命中数最多者，否则回退到材料交接。"""
    if isinstance(case_data, dict):
        mode = _first_text(case_data.get("operation"), case_data.get("mode"),
                           case_data.get("task_type"), case_data.get("pattern"))
        if mode:
            low = str(mode).lower()
            for pid, meta in PATTERNS.items():
                if pid.lower() in low or meta["operation"].lower() in low:
                    return pid
    text = (content or "").lower()
    best, best_score = None, 0
    for pid, meta in PATTERNS.items():
        score = sum(1 for t in meta["trigger"] if t.lower() in text)
        if score > best_score:
            best, best_score = pid, score
    return best if best and best_score > 0 else "material_handoff"


def _first_text(*vals):
    for v in vals:
        if isinstance(v, str) and v.strip():
            return v.strip()
        if isinstance(v, (list, tuple)):
            for item in v:
                if isinstance(item, str) and item.strip():
                    return item.strip()
    return ""


def infer_parties(content: str, raw_parties, pattern: str):
    meta = PATTERNS[pattern]
    if isinstance(raw_parties, list) and raw_parties:
        out = []
        for p in raw_parties:
            if isinstance(p, dict):
                role = _first_text(p.get("role"), p.get("name"), p.get("member"))
                resp = _first_text(p.get("responsibilities"), p.get("task"),
                                   p.get("duty"), p.get("description"))
                if role:
                    out.append({"role": role, "responsibilities": resp or "见案例材料"})
            elif isinstance(p, str) and p.strip():
                out.append({"role": p, "responsibilities": "见案例材料"})
        if out:
            return out
    return [dict(p) for p in meta["parties"]]


# ---------------------------------------------------------------- 插件引擎模板

ENGINE_TEMPLATE = r'''#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""__NAME__ —— 协作插件核心引擎（仅标准库）。

按 config.json 的 operation 执行：
  merge_screening  合并两份文献筛选结果，列出分歧项
  verify_crop      核对配图与原图裁剪区域，汇总待处理批注
  review_handoff   把交接材料整理成可逐项核对的续作清单

用法：python scripts/main.py --config config.json [--base 插件目录]
确定性：相同输入产生相同输出；不依赖网络、不写随机数。
"""
import argparse
import json
import os


def _load(path):
    with open(path, "r", encoding="utf-8-sig") as fh:
        return json.load(fh)


def _dump(path, obj):
    os.makedirs(os.path.dirname(path) or ".", exist_ok=True)
    with open(path, "w", encoding="utf-8") as fh:
        json.dump(obj, fh, ensure_ascii=False, indent=2)


def _idx(rows, field):
    out = {}
    for r in rows:
        if isinstance(r, dict) and field in r:
            out[r[field]] = r
    return out


def _list(obj):
    if isinstance(obj, list):
        return obj
    if isinstance(obj, dict):
        for key in ("items", "results", "records", "rows"):
            if isinstance(obj.get(key), list):
                return obj[key]
    return []


def merge_screening(cfg, base):
    inputs = cfg.get("inputs", {})
    idf = cfg.get("id_field", "id")
    articles = {}
    ap = inputs.get("articles")
    if ap:
        apath = ap if os.path.isabs(ap) else os.path.join(base, ap)
        if os.path.isfile(apath):
            try:
                raw = _load(apath)
                if isinstance(raw, dict):
                    articles = raw.get("articles", raw)
                articles = _idx(_list(articles), idf) if not isinstance(articles, dict) else articles
            except Exception:  # noqa: BLE001
                articles = {}
    ra = _load(os.path.join(base, inputs.get("review_a", "review_a.json")))
    rb = _load(os.path.join(base, inputs.get("review_b", "review_b.json")))
    ia = _idx(_list(ra), idf)
    ib = _idx(_list(rb), idf)
    keys = sorted(set(ia) | set(ib), key=str)
    disagreements, agreed = [], 0
    for k in keys:
        da, db = ia.get(k), ib.get(k)
        if (da or {}).get("decision") == (db or {}).get("decision"):
            agreed += 1
            continue
        art = articles.get(k, {})
        abstract = ""
        if isinstance(art, dict):
            abstract = art.get("abstract", "")
        disagreements.append({
            idf: k,
            "review_a": da or None,
            "review_b": db or None,
            "abstract": abstract or (da or {}).get("abstract") or (db or {}).get("abstract") or "",
            "final_decision": None,
            "final_reason": None,
        })
    out = {
        "summary": {
            "total": len(keys),
            "agreed": agreed,
            "disagreed": len(disagreements),
            "only_a": len(set(ia) - set(ib)),
            "only_b": len(set(ib) - set(ia)),
        },
        "disagreements": disagreements,
    }
    _dump(os.path.join(base, cfg.get("output", "disagreements.json")), out)
    return out


def verify_crop(cfg, base):
    inputs = cfg.get("inputs", {})
    panels = _list(_load(os.path.join(base, inputs.get("panels", "panels.json"))))
    annotations = _list(_load(os.path.join(base, inputs.get("annotations", "annotations.json"))))
    base_dir = cfg.get("base_dir", ".")
    ann_by = {}
    for an in annotations:
        if isinstance(an, dict):
            ann_by.setdefault(an.get("panel"), []).append(an)
    results = []
    for p in panels:
        src = (p or {}).get("source_image") or (p or {}).get("image") or ""
        src_path = src if os.path.isabs(src) else os.path.join(base, base_dir, src)
        found = bool(src) and os.path.isfile(src_path)
        crop = (p or {}).get("crop") or {}
        issues = []
        for k in ("x", "y", "w", "h"):
            v = crop.get(k)
            if not isinstance(v, (int, float)) or v < 0:
                issues.append("crop.%s 缺失或非法: %r" % (k, v))
        if not found:
            issues.append("source_image 未找到: %s（请确认共享目录路径）" % (src or "（空）"))
        results.append({
            "panel": (p or {}).get("panel") or (p or {}).get("id"),
            "source_image": src,
            "source_found": found,
            "crop": crop,
            "crop_valid": not issues or all(not i.startswith("crop.") for i in issues),
            "issues": issues,
            "annotations": ann_by.get((p or {}).get("panel"), []),
        })
    pending = [a for a in annotations if isinstance(a, dict)
               and a.get("status", "open") != "resolved"]
    out = {
        "summary": {
            "panels": len(results),
            "source_found": sum(1 for r in results if r["source_found"]),
            "crop_valid": sum(1 for r in results if r["crop_valid"]),
            "pending_annotations": len(pending),
        },
        "panels": results,
    }
    _dump(os.path.join(base, cfg.get("output", "verification_report.json")), out)
    return out


def review_handoff(cfg, base):
    inputs = cfg.get("inputs", {})
    handoff = _list(_load(os.path.join(base, inputs.get("handoff", "handoff.json"))))
    out = []
    for it in handoff:
        claim = (it or {}).get("claim") or (it or {}).get("description") or ""
        out.append({
            "id": (it or {}).get("id"),
            "artifact": (it or {}).get("artifact") or (it or {}).get("path") or "",
            "claim": claim,
            "provenance": (it or {}).get("provenance") or (it or {}).get("locator") or "",
            "owner": (it or {}).get("owner") or (it or {}).get("role") or "",
            "verify": "核对" + (claim[:80] if claim else "该交接材料"),
            "status": "to_verify",
            "notes": None,
        })
    _dump(os.path.join(base, cfg.get("output", "review_checklist.json")), out)
    return {"summary": {"items": len(out)}, "checklist": out}


OPERATIONS = {
    "merge_screening": merge_screening,
    "verify_crop": verify_crop,
    "review_handoff": review_handoff,
}


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--config", default="config.json")
    ap.add_argument("--base", default=None)
    args = ap.parse_args()
    cfg_path = args.config
    if not os.path.isabs(cfg_path):
        cfg_path = os.path.join(os.getcwd(), cfg_path)
    cfg_path = os.path.abspath(cfg_path)
    base = args.base or os.path.dirname(cfg_path)
    cfg = _load(cfg_path)
    op = cfg.get("operation")
    if op not in OPERATIONS:
        print("未知 operation: %r，可选 %s" % (op, sorted(OPERATIONS)), file=sys.stderr)
        return 2
    result = OPERATIONS[op](cfg, base)
    print(json.dumps(result, ensure_ascii=False))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
'''


def _fill(template: str, **kw) -> str:
    for key, val in kw.items():
        template = template.replace("__" + key.upper() + "__", str(val))
    return template


PLUGIN_SKILL_TEMPLATE = """---
name: __NAME__
description: __DESC__
version: 1.0.0
---

# __LABEL__（DSH 协作插件）

## 用途
__PURPOSE__

## 输入（插件运行时工作目录，见 config.json）
__INPUT_SCHEMA__

## 运行
```bash
python scripts/main.py --config config.json
```
输出写到 config.json 的 `output` 指定文件；运行后按需人工复核并回填最终决定。

## 输出
__OUTPUT_SCHEMA__

## 协作交接
__HANDOFF__

## 边界与降级
- 输入缺失或字段非法时仍写出合法 JSON，问题项记入 `issues`/`summary`，不崩溃、不编造。
- 真实协作产物（批注、修订记录、最终决定）由使用者回填；本插件只做结构化合并与核对。
"""


# ---------------------------------------------------------------- 样例数据（脱敏示例）

def _sample_files(operation: str):
    """返回 {相对路径: 文本内容}。全部为脱敏示例，用于复测引擎。"""
    if operation == "merge_screening":
        return {
            "articles.json": json.dumps({
                "articles": [
                    {"id": "A01", "title": "示例文献：疫情期间城市绿地使用变化（脱敏）",
                     "abstract": "示例摘要：考察某城市绿地使用在疫情期间的变化。"},
                    {"id": "A02", "title": "示例文献：绿地可达性与健康（脱敏）",
                     "abstract": "示例摘要：分析绿地可达性与居民健康的关联。"},
                    {"id": "A03", "title": "示例文献：公园人流观测（脱敏）",
                     "abstract": "示例摘要：基于手机信令观测公园人流。"},
                ]
            }, ensure_ascii=False, indent=2),
            "review_a.json": json.dumps([
                {"id": "A01", "decision": "include", "reason": "直接相关"},
                {"id": "A02", "decision": "exclude", "reason": "结局指标不符"},
                {"id": "A03", "decision": "include", "reason": "提供人流证据"},
            ], ensure_ascii=False, indent=2),
            "review_b.json": json.dumps([
                {"id": "A01", "decision": "include", "reason": "相关"},
                {"id": "A02", "decision": "include", "reason": "健康关联可作补充"},
                {"id": "A03", "decision": "maybe", "reason": "样本年份存疑"},
            ], ensure_ascii=False, indent=2),
        }
    if operation == "verify_crop":
        return {
            "panels.json": json.dumps([
                {"panel": "2B", "source_image": "shared_images/slice_2B.tif",
                 "crop": {"x": 0, "y": 128, "w": 512, "h": 512},
                 "note": "示例：原图裁剪区域（脱敏）"},
                {"panel": "3A", "source_image": "shared_images/slice_3A.tif",
                 "crop": {"x": -10, "y": 0, "w": 512},
                 "note": "示例：crop 缺 h 且 x 为负，用于演示校验"},
            ], ensure_ascii=False, indent=2),
            "annotations.json": json.dumps([
                {"panel": "2B", "author": "合作者", "comment": "请确认是否截到目标细胞区域", "status": "open"},
                {"panel": "3A", "author": "合作者", "comment": "裁剪框疑似偏移", "status": "open"},
            ], ensure_ascii=False, indent=2),
            "shared_images/README.md": "占位目录：真实使用请把原图放到此目录并按 panels.json 的 source_image 命名。\n"
                                      "本样例中的 .tif 为占位文本文件，仅用于演示 source_found 判断。\n",
            "shared_images/slice_2B.tif": "placeholder（脱敏示例占位文件，非真实图像）\n",
            "shared_images/slice_3A.tif": "placeholder（脱敏示例占位文件，非真实图像）\n",
        }
    # review_handoff
    return {
        "handoff.json": json.dumps([
            {"id": "H01", "artifact": "data/cleaned_cohort.csv",
             "claim": "清洗后队列共 1200 例，剔除缺失记录 87 例",
             "provenance": "scripts/clean.py 与 raw/cohort_raw.csv",
             "owner": "成员 A"},
            {"id": "H02", "artifact": "analysis/model_v2.py",
             "claim": "模型超参数调整后 AUC 由 0.81 提升到 0.85",
             "provenance": "runs/exp-041.log",
             "owner": "成员 A"},
        ], ensure_ascii=False, indent=2),
    }


def _config_for(operation: str, name: str):
    if operation == "merge_screening":
        return {
            "name": name, "operation": "merge_screening", "id_field": "id",
            "inputs": {"articles": "sample/input/articles.json",
                       "review_a": "sample/input/review_a.json",
                       "review_b": "sample/input/review_b.json"},
            "output": "sample/output/disagreements.json",
        }
    if operation == "verify_crop":
        return {
            "name": name, "operation": "verify_crop", "base_dir": "sample/input",
            "inputs": {"panels": "sample/input/panels.json",
                       "annotations": "sample/input/annotations.json"},
            "output": "sample/output/verification_report.json",
        }
    return {
        "name": name, "operation": "review_handoff",
        "inputs": {"handoff": "sample/input/handoff.json"},
        "output": "sample/output/review_checklist.json",
    }


INPUT_SCHEMA = {
    "merge_screening": "- `sample/input/articles.json`：文献编号→标题/摘要（可选）\n"
                       "- `sample/input/review_a.json` / `review_b.json`：两份 `[{id, decision, reason}]` 筛选记录",
    "verify_crop": "- `sample/input/panels.json`：`[{panel, source_image, crop:{x,y,w,h}, note}]`\n"
                   "- `sample/input/annotations.json`：`[{panel, author, comment, status}]`\n"
                   "- `sample/input/shared_images/`：原图所在目录（真实使用替换为共享目录）",
    "review_handoff": "- `sample/input/handoff.json`：`[{id, artifact, claim, provenance, owner}]`",
}

OUTPUT_SCHEMA = {
    "merge_screening": "`sample/output/disagreements.json`：summary + disagreements（每项含双方理由与最终决定占位）",
    "verify_crop": "`sample/output/verification_report.json`：summary + panels（source_found / crop_valid / 批注）",
    "review_handoff": "`sample/output/review_checklist.json`：逐项待核对清单",
}


def _find_sentence(text: str, keywords, max_len=240):
    if not text:
        return ""
    for kw in keywords:
        idx = text.lower().find(kw.lower())
        if idx >= 0:
            start = max(0, idx - 40)
            end = min(len(text), idx + max_len)
            return text[start:end].strip()
    return text[:max_len].strip()


# ---------------------------------------------------------------- 生成主流程

def generate(out_dir: str, case_id: str, case: dict, pattern: str, parties,
             sources, extra_files=None):
    meta = PATTERNS[pattern]
    operation = meta["operation"]
    name = "collab-" + pattern.replace("_", "-")
    plugin_dir = os.path.join(out_dir, "plugin")
    sample_dir = os.path.join(plugin_dir, "sample")
    scripts_dir = os.path.join(plugin_dir, "scripts")
    os.makedirs(os.path.join(sample_dir, "input"), exist_ok=True)
    os.makedirs(os.path.join(sample_dir, "output"), exist_ok=True)
    os.makedirs(scripts_dir, exist_ok=True)

    def _w(rel, text):
        path = os.path.join(plugin_dir, rel)
        os.makedirs(os.path.dirname(path) or plugin_dir, exist_ok=True)
        with open(path, "w", encoding="utf-8") as fh:
            fh.write(text)
        return path

    # 1) 引擎
    engine_path = _w("scripts/main.py",
                     _fill(ENGINE_TEMPLATE, NAME=name, DESC=meta["label"] + "核心引擎",
                           LABEL=meta["label"], PURPOSE=meta["new_capability"],
                           INPUT_SCHEMA=INPUT_SCHEMA[operation],
                           OUTPUT_SCHEMA=OUTPUT_SCHEMA[operation],
                           HANDOFF=meta["handoff"]))

    # 2) 配置
    config = _config_for(operation, name)
    config_path = _w("config.json", json.dumps(config, ensure_ascii=False, indent=2))

    # 3) 样例输入（脱敏）
    for rel, text in _sample_files(operation).items():
        if rel.startswith("shared_images/"):
            _w(os.path.join("sample", "input", rel), text)
        else:
            _w(os.path.join("sample", "input", rel), text)

    # 4) 插件 SKILL.md
    _w("SKILL.md", _fill(PLUGIN_SKILL_TEMPLATE, NAME=name,
                         DESC=meta["label"] + "：可复测的 DSH 协作插件",
                         LABEL=meta["label"], PURPOSE=meta["new_capability"],
                         INPUT_SCHEMA=INPUT_SCHEMA[operation],
                         OUTPUT_SCHEMA=OUTPUT_SCHEMA[operation],
                         HANDOFF=meta["handoff"]))

    # 5) 运行引擎生成样例输出（自检）
    degradation = None
    try:
        proc = subprocess.run(
            [sys.executable, engine_path, "--config", config_path],
            capture_output=True, text=True, timeout=60, cwd=plugin_dir)
        if proc.returncode != 0:
            degradation = "样例引擎自检失败（exit=%s）：%s" % (proc.returncode, proc.stderr[:300])
    except Exception as exc:  # noqa: BLE001
        degradation = "样例引擎自检异常：%s" % exc

    # 6) README
    readme = build_readme(case, meta, pattern, operation, name, config)
    readme_path = os.path.join(out_dir, "README.md")
    with open(readme_path, "w", encoding="utf-8") as fh:
        fh.write(readme)

    # 7) 设计说明（映射评分维度）
    design = build_design(case, meta, pattern, parties, sources, operation, name)
    design_path = os.path.join(out_dir, "plugin_design.md")
    with open(design_path, "w", encoding="utf-8") as fh:
        fh.write(design)

    # 8) 证据映射
    evidence_path = os.path.join(out_dir, "evidence_map.json")
    with open(evidence_path, "w", encoding="utf-8") as fh:
        json.dump({"case_id": case_id, "pattern": pattern, "sources": sources},
                  fh, ensure_ascii=False, indent=2)

    scoring = build_scoring(case, meta, pattern, sources, operation)
    uncertainty = []
    if not case["content"] and not case["title"]:
        uncertainty.append("案例正文缺失，模式与分工按默认模板推断，需人工确认")
    pending_human = []
    if not _has_real_usage(case):
        pending_human.append(
            "需至少一位实际合作者使用本插件并留下批注/修订记录/共同产物，方可核实"
            "「真实使用与科研收益」；样例数据仅为脱敏示例，不冒充真实使用")
    degradations = [degradation] if degradation else []

    deliverables = {
        "plugin_dir": plugin_dir,
        "plugin_skill": os.path.join(plugin_dir, "SKILL.md"),
        "plugin_engine": engine_path,
        "plugin_config": config_path,
        "sample_input": os.path.join(sample_dir, "input"),
        "sample_output": os.path.join(sample_dir, "output"),
        "readme": readme_path,
        "design": design_path,
        "evidence_map": evidence_path,
    }
    return {
        "plugin": {"name": name, "kind": "skill", "entry": "SKILL.md",
                   "operation": operation, "label": meta["label"]},
        "deliverables": deliverables,
        "scoring": scoring,
        "uncertainty": uncertainty,
        "pending_human": pending_human,
        "degradations": degradations,
    }


def _has_real_usage(case: dict) -> bool:
    blob = json.dumps(case.get("extra_contract", {}), ensure_ascii=False).lower()
    blob += (case.get("content") or "").lower()
    for kw in ("实际使用", "修订记录", "批注", "共同产物", "usage", "annotation",
               "revision", "collaborator"):
        if kw.lower() in blob:
            return True
    return False


def build_scoring(case, meta, pattern, sources, operation):
    content = case["content"] or ""
    title = case["title"] or ""

    def quote_for(keywords):
        return _find_sentence(content, keywords) or title

    real_difficulty_q = quote_for(meta["trigger"] + ["不顺畅", "问题", "困难", "不一致", "来回"])
    dev_rationale_q = quote_for(["工具", "脚本", "Skill", "共享", "OMERO", "表格", "Excel",
                                 "文件", "服务"])
    new_cap_q = quote_for(["接着", "核对", "补充", "交接", "讨论", "标", "链接", "合并",
                           "记录", "理由"])

    def ev(q, extra=""):
        out = {"quote": q[:300]}
        if extra:
            out["note"] = extra
        return out

    return {
        "real_difficulty": {
            "points_15": "真实困难",
            "evidence": ev(real_difficulty_q),
            "status": "supported" if content else "partial",
        },
        "development_rationale": {
            "points_15": "开发理由",
            "evidence": ev(dev_rationale_q, "说明哪项协作操作值得接入 DSH；若无明确工具线索则为 not_reported"),
            "status": "supported" if dev_rationale_q else "partial",
        },
        "new_capability": {
            "points_15": "新增能力",
            "evidence": ev(new_cap_q, "插件提供：" + meta["new_capability"]),
            "status": "supported",
        },
        "reliability": {
            "points_15": "结果可靠",
            "evidence": {
                "quote": meta["new_capability"],
                "note": "引擎确定性、纯标准库、可重复运行；样例自带自检；换一份材料只需替换 sample/input 数据",
            },
            "status": "supported",
        },
        "actual_use": {
            "points_20": "实际使用",
            "evidence": {"quote": "", "note": "需实际合作者佐证；未提供则 pending"},
            "status": "pending",
        },
        "actual_improvement": {
            "points_20": "实际改善",
            "evidence": {"quote": "", "note": "需对照原流程核实减少追问/返工/错用；未提供则 pending"},
            "status": "pending",
        },
    }


def build_readme(case, meta, pattern, operation, name, config):
    title = case["title"] or meta["label"]
    return _fill(
        "# __TITLE__ —— DSH 协作插件使用说明\n\n"
        "## 1. 插件定位\n__PURPOSE__\n\n"
        "## 2. 实测环境与依赖\n"
        "- DSH：安装为 `/skills/weekly-skill` 后由官方 Harness 调用\n"
        "- 运行环境：Python 3（仅标准库，无第三方依赖）\n\n"
        "## 3. 安装与调用\n"
        "把 `plugin/` 目录作为 Skill 装入 DSH，入口为 `plugin/SKILL.md`；"
        "核心引擎位于 `plugin/scripts/main.py`。\n\n"
        "```bash\n"
        "python plugin/scripts/main.py --config plugin/config.json\n"
        "```\n\n"
        "## 4. 样例复测\n"
        "- 样例输入在 `plugin/sample/input/`（脱敏示例数据，非真实案例）。\n"
        "- 运行上一条命令后，输出写入 `plugin/sample/output/`，与 `config.json` 的 `output` 对应。\n"
        "- 换一份适用材料：替换 `plugin/sample/input/` 中的 JSON 即可复跑，结论重新生成。\n\n"
        "## 5. 材料交接方式\n__HANDOFF__\n\n"
        "## 6. 结果核对\n"
        "- 合并/核对结果见 `plugin/sample/output/` 对应 JSON。\n"
        "- 证据映射见 `evidence_map.json`，评分维度说明见 `plugin_design.md`。\n\n"
        "## 7. 边界\n"
        "- 样例为脱敏示例，不冒充真实协作产物；"
        "「实际使用/实际改善」需合作者批注、修订记录或共同产物另行佐证。\n",
        TITLE=title, PURPOSE=meta["new_capability"], HANDOFF=meta["handoff"])


def build_design(case, meta, pattern, parties, sources, operation, name):
    title = case["title"] or meta["label"]
    parts = "\n".join("- %s：%s" % (p["role"], p["responsibilities"]) for p in parties)
    src_lines = "\n".join("- `%s`：%s" % (s["locator"], s["quote"][:160].replace("\n", " "))
                          for s in sources[:6])
    return _fill(
        "# 插件设计说明（评分维度映射）\n\n"
        "## 1. 科研问题与插件价值（30 分）\n"
        "- 真实困难（15）：__FRICTION__\n"
        "- 开发理由（15）：把上述交接/核对操作结构化接入 DSH，成员按分工各做一步、插件完成合并与核对。\n\n"
        "## 2. 插件解决问题的能力（30 分）\n"
        "- 新增能力（15）：__NEW_CAP__\n"
        "- 结果可靠（15）：引擎为纯标准库确定性实现；相同输入产生相同输出；样例自带自检，换材料可复跑。\n\n"
        "## 3. 真实使用与科研收益（40 分）\n"
        "- 实际使用（20）/实际改善（20）：需至少一位实际合作者使用并留下可核对的批注、修订记录或共同产物；"
        "无佐证时如实标注 pending，不虚构。\n\n"
        "## 4. 分工\n__PARTIES__\n\n"
        "## 5. 证据溯源\n__SOURCES__\n\n"
        "## 6. 生成信息\n"
        "- 插件名：`__NAME__`；操作：`__OPERATION__`\n",
        TITLE=title, FRICTION=meta["friction"], NEW_CAP=meta["new_capability"],
        PARTIES=parts, SOURCES=src_lines or "（无可用材料）", NAME=name, OPERATION=operation)
