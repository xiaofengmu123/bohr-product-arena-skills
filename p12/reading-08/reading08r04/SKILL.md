---
name: nanopub-evidence-auditor
description: 科研论文“原子断言 + 最小证据 + 可回溯来源 + 显式不确定性”提取与审计 Skill。把段落拆成各自可判真的断言，为每条绑定逐字证据与原文定位，并显式记录 limitations/uncertainty、冲突与缺口，输出可机器读取的 result.json、校验报告与可读报告。当需要从科研材料抽取可核验断言/证据/来源并结构化导出时使用。
version: 1.0.0
---

# Nanopublication 证据审计：拆得细、对得上、追得回、读得懂

## 1. 角色与何时使用

本 Skill 把科研材料加工成“原子断言 + 最小证据 + 可回溯来源 + 显式不确定性”的可机器读取结构。四个硬目标：**拆得细、对得上、追得回、读得懂**，并额外强调第五点：**边界诚实**——凡是未报告、证据不足、来源冲突、无法核验的信息，必须显式写入 `uncertainty` / `limitations`，绝不写成事实。

- 使用：`case.json`/`task.md` 要求科研阅读、解析、问答、翻译、提取、核验或知识结构化，且要回到原文证据。
- 不使用：一次性脚本、无材料的空输入、纯闲聊。

铁律：**每条结论都能指回原文；「未报告」≠「不存在」；材料缺什么就在 `limitations`/`uncertainty` 写什么，不编造数值、DOI、作者、年份或引用。**

## 2. 输入契约（先发现，再假设）

运行时固定存在：

- `/input/case.json`：任务说明、可能含 `output_contract`（输出字段契约）与材料清单。
- `/input/task.md`：题面与评分口径。
- `/input/` 下其余文件：论文 PDF、`materials/` 文本、表格等，**文件名不固定，必须扫描发现**。

工作区 `/app/work/`；最终产物 `/app/output/`。脚本缺省参数即这三处（`--input /input --output /app/output --work /app/work`）。

约束：UTF-8-sig 容错读取；单文件 >2MB 跳过并记录；坏 JSON/坏编码降级不崩溃；`output_contract` 字段**原样回填全部键**，不改名、不删未知键；冲突来源全部保留并标 `source_conflict`。

## 3. 输出契约

必须产出 `/app/output/result.json`，结构：

```json
{
  "case_id": "string（必填）",
  "<output_contract 每个字段>": "按契约回填，缺值 null/[]/{}",
  "assertions": ["原子断言（契约未指定断言字段时作为主产物）"],
  "status": "ok | partial | insufficient_evidence | input_error",
  "sources": ["来源元数据，每条含 source_id"],
  "uncertainty": ["不确定项，每条含 type 标记"],
  "limitations": ["本 Skill/本轮运行的已知局限"],
  "change_log": [{"ts": "...", "step": "...", "action": "...", "note": "..."}],
  "errors": [], "degradations": [], "pending_human": [], "runtime": {}
}
```

- 契约字段缺失时，回退标准结构 `assertions`、`evidence_map`、`answer_summary`（见 `references/field-dictionary.md`）。
- 每条断言必须含 `assertion_id`、`text`、主体/关系/对象、`scope`、`relation`（受控词表）、`evidence`（`quote` 逐字 + `locator` + `evidence_type`）、`support_level`、`confidence`（含 `level/score/basis`）、`source`。
- 额外产出可编辑报告 `/app/output/report.md`（结论摘要、证据强度、缺口与局限清单）。
- 主产物必须合法 JSON 且可被下游程序直接解析；字段语义、词表、置信度判据见 `references/field-dictionary.md`。

## 4. 执行流程（总预算 900 秒、64 次模型请求）

分五步。**前 3 分钟（T+180s 内）必须先落盘一版合法 result.json 骨架，之后只做增量改进。**

| 步 | 时间 | 动作 | 输入→输出 |
|---|---|---|---|
| 0 启动 | T+0–60s | 读 `/input/case.json`、`/input/task.md`；跑 `discover` + `skeleton` | → `/app/output/result.json`（骨架，status=partial） |
| 1 索引 | T+60–150s | 跑 `index` 建证据语料 | → `/app/work/evidence_corpus.jsonl`（每条含 locator + 全文） |
| 2 抽取 | T+150–600s | 按段落拆断言、绑证据、写来源；分块处理材料，≤40 次请求，每批用 `merge` 合入 | → 回填 assertions/sources/uncertainty/limitations |
| 3 质检 | T+600–840s | 去重、合并、补缺口、查冲突；跑 `validate` | → 修正 result.json，写 report.md |
| 4 封存 | T+840–900s | 终检、更新 change_log、定 status | → 最终 `/app/output/result.json` |

要点：每请求尽量成批产出多条断言（1 段→若干断言+证据，不逐条请求）；证据语料已切成稳定 locator（`file#p页.par段` 或 `file#par段`），直接引用，不要重读整篇 PDF。每次 `merge` 后确认 result.json 仍可 `json.load`。

## 5. 抽取与判真规则（本版核心）

1. **原子性**：一条断言 = 单主体 + 单关系 + 单客体；并列/因果/让步/比较多臂一律拆分，条件放 `scope`。
2. **最小充分证据**：`quote` 逐字复制且只取足以支撑该断言的最小片段；`evidence_type` 标 `direct/indirect/contextual/none`。
3. **边界诚实（降级与不确定性）**：材料未报告 → `support_level=not_reported`，并在 `uncertainty` 记 `not_reported`；证据不足 → `insufficient_evidence`；两来源不一致 → 两方都保留 + `source_conflict`；需外推 → `extrapolation`；图表无法核验 → `unverifiable`。每类缺口同步进 `limitations`，**不写“可能/大概”式编造**。
4. **来源真实**：`source` 指向 `sources` 中的 `source_id`；元数据只写材料里真实出现的字段，缺失标 `null`。

## 6. 自检清单（逐条勾选，对应评分维度）

- [ ] 断言为单主体+单关系+单客体原子句，条件/限定在 `scope`，复合句已拆分（拆得细）。
- [ ] 每条断言有逐字 `quote` + 可回溯 `locator`，证据为最小充分片段（对得上）。
- [ ] `support_level`/`confidence` 与证据强度一致；`not_reported` 未写成事实。
- [ ] 来源元数据真实；冲突并存并标 `source_conflict`（追得回）。
- [ ] result.json 合法，含 `case_id` + 契约全部字段 + `status/sources/uncertainty/limitations/change_log`（读得懂）。
- [ ] `limitations`/`uncertainty` 显式记录缺口，未编造数值、DOI、引用、分数或软件状态。
- [ ] 运行两次结果一致（确定性；脚本无随机、报告可复现）。

完整清单与降级场景映射见 `references/checklist.md`。

## 7. 降级策略（缺数据/缺软件时如实标注，禁止编造）

- 材料为空 → `status=insufficient_evidence`，`pending_human` 列缺口，退出码 0。
- PDF 无文本层/OCR 失败 → `extraction_failed`，写 `degradations` 并建议人工，不硬编数字。
- 契约字段未知 → 回退标准结构，`change_log`/`degradations` 注明。
- 找不到支撑片段 → `support_level=unsupported` 或 `not_reported`，保留断言并说明，不删。
- 断言与证据冲突 → 两方都记录 + `source_conflict`，不静默择一。
- 写盘失败 → 降级为最小合法 JSON（case_id+status+errors），进程不崩溃。

## 8. 脚本调用（从 Skill 根目录，相对路径）

```bash
python3 -B scripts/main.py discover --input /input --work /app/work
python3 -B scripts/main.py skeleton --input /input --output /app/output
python3 -B scripts/main.py index --input /input --work /app/work
python3 -B scripts/main.py merge --partial /app/work/batch.json --output /app/output
python3 -B scripts/main.py validate --input /input --output /app/output --work /app/work
python3 -B scripts/main.py selftest
```

所有脚本仅依赖标准库，`--help` 可查参数；退出码 0=通过，非 0=硬错误需修复。字段字典与受控词表见 `references/field-dictionary.md`，自检清单与降级场景见 `references/checklist.md`。
