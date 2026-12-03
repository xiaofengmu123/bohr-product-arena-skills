---
name: nanopub-assertion-extractor
description: 科研论文「断言拆解 + 证据绑定 + 来源追溯」Skill。把段落结论拆成单主体-单关系-单客体的原子断言，逐条绑定最小逐字证据与可回溯 locator，输出可机器读取的 result.json、证据索引、可读报告与量化质检指标。用于科研材料的知识结构化、问答、核验、翻译与提取任务。
version: 1.1.0
---

# 科研断言抽取与证据追溯（Nanopublication）

## 1. 角色与何时使用

本 Skill 聚焦 Nanopublication 的「拆得细、对得上、追得回、读得懂」四目标，把科研结论加工成可复核的原子断言。

- **使用**：`task.md`/`case.json` 要求对论文段落做断言拆分、证据绑定、来源元数据、质量检查、结果复核导出。
- **不使用**：一次性脚本、空输入、纯闲聊。

铁律：每条结论必须能指回原文；「未报告」≠「不存在」；缺材料如实标注，绝不编造数值、DOI、引用。

## 2. 输入契约（先发现，再假设）

运行时固定存在 `/input/case.json`（任务说明、`output_contract`）、`/input/task.md`（题面与评分口径）；`/input/` 下其余材料（PDF、`materials/`、表格等）**文件名不固定，必须扫描发现**。工作区 `/app/work/`，产物 `/app/output/`。

读取规则：UTF-8-sig 容错；单文件 >2MB 跳过记录；坏 JSON/坏编码降级不崩溃；`output_contract` 字段**原样回填全部键**（不改名、不删未知键）；冲突来源全保留并标 `source_conflict`。

## 3. 输出契约

必须产出 `/app/output/result.json`：

```json
{
  "case_id": "string（必填）",
  "<output_contract 每个字段>": "按契约回填，缺值 null/[]",
  "status": "ok|partial|insufficient_evidence|input_error",
  "sources": [], "uncertainty": [], "pending_human": [],
  "errors": [], "degradations": [], "quality_metrics": {},
  "change_log": [{"ts": "...", "step": "...", "action": "...", "note": "..."}]
}
```

- 契约字段缺失时，回退标准断言结构（见 `references/field-dictionary.md`）：顶层 `assertions`、`evidence_map`、`answer_summary`。
- 每条断言必含 `assertion_id/text/subject/predicate/object/scope/relation_type/polarity/evidence{quote,locator,evidence_type}/support_level/confidence/source`。
- 额外产出 `/app/output/report.md`（结论摘要、证据强度、缺口清单）；质检脚本把 `quality_metrics` 写回 result.json，使增益可量化复核。

## 4. 执行流程（总预算 900 秒 / 64 次模型请求）

**前 3 分钟（T+180s 内）必须先落盘合法 result.json 骨架，之后只做增量改进。**

| 步 | 时间 | 评分锚点 | 动作 | 输入→输出 |
|---|---|---|---|---|
| 0 启动 | T+0–60s | 可靠体验·调用 | 读 case.json/task.md；`discover`+`skeleton` | → `/app/output/result.json`（partial） |
| 1 索引 | T+60–150s | 效率增益 | `index` 建证据语料，切稳定 locator | → `/app/work/evidence_corpus.jsonl` |
| 2 抽取 | T+150–600s | 实际效果 | 按段落批产断言+证据+来源（≤40 请求） | → 回填 assertions/sources |
| 3 质检 | T+600–840s | 创新·质量 | 去重合并、查冲突、补缺口；`validate.py` | → 修正 + 写 quality_metrics |
| 4 封存 | T+840–900s | 完整可核验 | 写 report.md、更新 change_log、定 status | → 最终 result.json |

要点：每请求成批产出（1 段→若干断言+证据），不逐条请求；证据语料已由脚本切好 locator（`file#p页.par段`），直接引用，不重读整篇 PDF。

## 5. 评分维度对齐（本版核心设计）

每个评分维度都落到「流程步 + 输出字段 + 自检项 + 脚本门禁」四层。完整映射见 `references/scoring-map.md`，速查如下：

| 维度(分) | 落点 |
|---|---|
| 实际效果 40 | 步2 拆断言+绑证据；断言原子性→`assertions[]`；逐字+locator→`evidence`；来源→`sources` |
| 使用增益 25 | 步0–1 脚本化；`quality_metrics`（断言数/绑定率/原子率/来源完整率）量化增益可复核 |
| 创新增益 15 | 步3 受控词表+粒度判据+去重合并规则，`validate.py` 可复现判定 |
| 可靠体验 10 | 步0 骨架先落盘；步3 门禁；降级策略覆盖空输入/坏JSON/无文本层/冲突 |
| 生态贡献 10 | field-dictionary/scoring-map 词表规则齐备；selftest.py 可独立复用 |

## 6. 自检清单（交付前逐条勾选）

- [ ] 断言为「单主体+单关系+单客体」，复合句已拆分，条件/量词保留在 `scope`（拆得细·40）
- [ ] 每条断言有逐字 `quote` + 真实 `locator`，证据为最小充分片段（对得上·40）
- [ ] 来源元数据真实（title/authors/year/doi/version），与材料一致不虚构（追得回·40）
- [ ] result.json 合法且含 case_id+契约全字段+status/sources/uncertainty/change_log（读得懂·40）
- [ ] `quality_metrics` 已由 validate.py 写入且可复现（增益可验证·25）
- [ ] 冲突并存标 `source_conflict`；未报告标 `not_reported`，不写「可能/大概」编造（可靠·10）
- [ ] `selftest.py` 全过：空输入/坏JSON/缺契约/无文本层均合法降级（可靠·10）
- [ ] 重复运行两次结果一致（确定性·可靠·10）

## 7. 降级策略（缺数据/缺软件如实标注，禁止编造）

- 材料为空 → `status=insufficient_evidence`，`pending_human` 列缺口，退出码 0。
- PDF 无文本层/OCR 失败 → 记 `extraction_failed`，写 `degradations`，建议人工，不硬编数字。
- 契约字段未知 → 回退标准结构，`change_log`/`degradations` 注明。
- 找不到支撑片段 → `support_level=unsupported` 或 `not_reported`，保留断言并说明，不删。
- 断言与证据冲突 → 两方都记录 + `source_conflict`，不静默择一。
- 写盘失败 → 降级为最小合法 JSON（case_id+status+errors），进程不崩溃。

## 8. 脚本调用（从 Skill 根目录，相对路径）

```bash
python3 -B scripts/main.py discover --input /input --work /app/work
python3 -B scripts/main.py skeleton --input /input --output /app/output --work /app/work
python3 -B scripts/main.py index --input /input --work /app/work
python3 -B scripts/validate.py --input /input --output /app/output --work /app/work
python3 -B scripts/selftest.py --skill-root .
```

仅依赖标准库，`--help` 可查参数；退出码 0=通过，非 0=硬错误。字段字典见 `references/field-dictionary.md`，评分映射见 `references/scoring-map.md`。
