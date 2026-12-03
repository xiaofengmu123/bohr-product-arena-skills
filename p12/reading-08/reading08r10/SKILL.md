---
name: nanopub-reader
description: 科研材料断言拆解、证据绑定与来源追溯流水线。将段落结论拆成单主体-单关系-单客体的原子断言，为每条断言绑定最小逐字证据与稳定 locator，输出可机器读取的 result.json、证据索引与可读报告。当需要从科研论文/材料抽取可核验断言、证据与来源并结构化导出时使用。
version: 2.0.0
---

# Nanopublication 阅读流水线：断言拆解、证据绑定、来源追溯

## 1. 角色与何时使用

把科研材料加工成「原子断言 + 最小逐字证据 + 可回溯来源」的可机器读取结构，聚焦四个目标：**拆得细、对得上、追得回、读得懂**。

- 使用：`/input/task.md` 或 `case.json` 要求科研阅读、解析、问答、翻译、提取、核验或知识结构化，且结论必须回到原文证据。
- 不使用：一次性脚本、无材料的空输入、与原文证据无关的纯闲聊。

铁律：每条结论都能指回原文；「未报告」≠「不存在」；材料缺失或冲突如实标注，绝不编造数值、DOI、引用或软件状态。

## 2. 输入契约（先发现，再假设）

运行时固定存在：

- `/input/case.json`：任务说明，可能含 `output_contract`（输出字段契约）与评分范围。
- `/input/task.md`：题面与评分口径。
- `/input/` 下其余文件：论文 PDF、`materials/` 文本、表格、公式等，**文件名不固定，必须扫描发现**。

工作区 `/app/work/`；最终产物 `/app/output/`。脚本缺省参数即这三处（`--input /input --output /app/output --work /app/work`）。

约束：UTF-8-sig 容错读取；单文件 >2MB 跳过并记录；坏 JSON/坏编码降级不崩溃；`output_contract` 字段**原样回填全部键**，不改名、不删未知键；冲突来源全部保留并标 `source_conflict`。

## 3. 架构：plan 中间表示（与单文件脚手架的差异）

- `work/plan.json` 把契约解析与断言 schema 解耦：无论契约是否给定，主产物都同时包含契约字段与标准主结构 `assertions / evidence_map / answer_summary`，不因契约而丢失富结构。
- 证据定位在脚本内完成：给定逐字 `quote`，`index` 语料反向检索并回填 `locator`，`locator_verified` 标记引文是否真实落在原文。
- 校验分两阶段：`extract` 做内容级 lint（原子性、词表、置信度一致性），`validate` 做契约级硬校验；质量告警不误判为硬错误。

## 4. 输出契约

必须产出 `/app/output/result.json`，结构：

```json
{
  "case_id": "string（必填）",
  "<output_contract 每个字段>": "按契约回填，缺值 null/[]",
  "assertions": ["原子断言数组（总是输出）"],
  "evidence_map": ["断言→证据的紧凑索引（总是输出）"],
  "answer_summary": "人类可读摘要",
  "status": "ok | partial | insufficient_evidence | input_error",
  "sources": ["来源元数据"],
  "uncertainty": ["不确定项与冲突"],
  "change_log": [{"ts": "...", "step": "...", "action": "...", "note": "..."}],
  "errors": [], "degradations": [], "pending_human": []
}
```

- 每条断言必含 `assertion_id`、`text`、`subject`、`relation`、`object`、`scope`、`relation_type`（受控词表）、`support_level`、`confidence`、`evidence`（`quote` 逐字 + `locator` + `evidence_type` + `locator_verified`）、`source_id`。
- `relation_type` 受控词表、`support_level`、`confidence` 分级见 `references/field-dictionary.md`。
- 额外产出可编辑报告 `/app/output/report.md`（结论摘要、证据强度、缺口清单）。
- 主产物必须合法 JSON，可被下游直接 `json.load`。

## 5. 执行流程（总预算 900 秒、64 次模型请求）

**T+180s 内必须先落盘一版合法 `result.json` 骨架（status=partial），之后只做增量改进。**

| 步 | 命令 | 输入 → 输出 | 说明 |
|---|---|---|---|
| 0 发现 | `discover` | `/input` → `work/input_manifest.json` | 扫描文件，识别材料 |
| 1 计划 | `plan` | case.json → `work/plan.json` | 解析契约，确定 schema |
| 2 骨架 | `skeleton` | plan → `result.json`（partial） | **前 3 分钟内落盘** |
| 3 索引 | `index` | 材料 → `work/evidence_corpus.jsonl` | 稳定 locator + 全文 |
| 4 抽取 | `extract` | 断言池 → 回填 assertions | 规范化 + 证据定位 + 去重 + 冲突 |
| 5 校验 | `validate` | result.json → 契约硬校验 | 报错写入 errors |
| 6 封存 | `finalize` | result.json → status + report.md | 判定状态、写摘要 |

要点：抽取时按段落成批产出断言（1 段→若干断言+证据，不逐条请求）；证据语料已由脚本切成稳定 locator，直接引用 `file#p页.par段`，不要重读整篇 PDF；抽取结果写入 `work/assertion_pool.jsonl`（每行一条 JSON）后调用 `extract` 合并。

## 6. 自检清单（逐条勾选，对应评分维度）

- [ ] 断言是「单主体+单关系+单客体」原子句，条件/限定保留在 `scope`，复合句已拆分（拆得细）。
- [ ] 每条断言都有 `evidence.quote`（逐字）+ `locator`（真实存在），证据为最小充分片段（对得上）。
- [ ] 来源元数据真实：`source_id/title/authors/year/doi/version` 与材料一致，不虚构（追得回）。
- [ ] `result.json` 合法，含 `case_id` + 契约全部字段 + `assertions/evidence_map` + `status/sources/uncertainty/change_log`（读得懂）。
- [ ] 冲突来源并存并标 `source_conflict`；未报告项标 `not_reported`，不写「可能/大概」编造。
- [ ] 运行两次结果一致（确定性：除 `change_log.ts` 时间戳外逐字节一致）。

## 7. 降级策略（缺数据/缺软件如实标注，不编造）

- 材料为空 → `status=insufficient_evidence`，`pending_human` 列缺口，退出码 0。
- PDF 无文本层 / `pdftotext` 失败 → `extraction_failed` 写入 `degradations`，建议人工或改用平台 OCR/pdf-text 工具，不硬编数字。
- 契约字段未知 → 仍输出标准主结构，并在 `change_log`/`degradations` 注明。
- 找不到支撑片段 → `support_level=unsupported` 或 `not_reported`，保留断言并说明，不删。
- 断言与证据冲突 → 两方都记录 + `source_conflict`，不静默择一。
- 写盘失败 → 降级为最小合法 JSON（case_id+status+errors），进程不崩溃。

## 8. 脚本调用（从 Skill 根目录，相对路径）

```bash
python3 -B scripts/main.py discover --input /input --work /app/work
python3 -B scripts/main.py plan     --input /input --work /app/work
python3 -B scripts/main.py skeleton --output /app/output --work /app/work
python3 -B scripts/main.py index    --input /input --work /app/work
python3 -B scripts/main.py extract  --work /app/work --output /app/output
python3 -B scripts/main.py validate --output /app/output --work /app/work
python3 -B scripts/main.py finalize --output /app/output --work /app/work
python3 -B scripts/selftest.py      # 交付前自检，退出码 0=通过
```

所有脚本仅依赖标准库，`--help` 可查参数；退出码 0=通过，非 0=硬错误需修复。字段字典见 `references/field-dictionary.md`，评分映射自检见 `references/checklist.md`。
