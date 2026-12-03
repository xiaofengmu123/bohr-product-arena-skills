---
name: nanopublication-robust
description: 科研论文断言拆解、证据绑定与来源追溯 Skill。把段落结论拆成原子断言，为每条绑定最小证据片段与稳定 locator，输出可机器读取的 result.json、证据语料与可读报告；以鲁棒性为第一设计目标，空输入/坏 JSON/缺参数/超大文件/扫描版 PDF 均优雅降级。当需要从科研材料抽取可核验断言/证据/来源并结构化导出时使用。
version: 2.0.0
---

# Nanopublication：断言拆解、证据绑定、来源追溯（鲁棒版）

## 1. 角色与何时使用

本 Skill 把科研结论加工成「原子断言 + 最小证据 + 可回溯来源」的可机器读取结构，四个目标：**拆得细、对得上、追得回、读得懂**。

- 使用：`task.md` / `case.json` 要求科研阅读、解析、问答、翻译、提取、核验或知识结构化，且结论要回到原文证据。
- 不使用：一次性脚本、无材料的空输入、纯闲聊问答。

铁律：**每条结论都能指回原文；「未报告」≠「不存在」；缺材料如实标注，绝不编造数值、DOI 或引用。**

## 2. 输入契约（先发现，再假设）

运行时固定存在：

- `/input/case.json`：任务说明，可能含 `output_contract`（输出字段契约）、材料与评分范围。
- `/input/task.md`：题面与评分口径。
- `/input/` 下其余文件：论文 PDF、`materials/` 文本、表格、公式等，**文件名不固定，必须扫描发现**；PDF 若存在 `.parser/<stem>.jsonl` 预解析文本则优先使用，否则调用 `pdftotext`。

工作区 `/app/work/`；最终产物 `/app/output/`。脚本缺省参数即这三处（`--input /input --output /app/output --work /app/work`）。

约束：UTF-8-sig 容错读取；单文件 >2MB 跳过并记录；坏 JSON/坏编码降级不崩溃；`output_contract` 字段**原样回填全部键**，不改名、不删未知键；冲突来源全部保留并标 `source_conflict`。

## 3. 输出契约

必须产出 `/app/output/result.json`，结构（契约字段以实际 `output_contract` 为准，缺省回退标准断言结构）：

```json
{
  "case_id": "string（必填）",
  "<output_contract 每个字段>": "按契约回填，缺值 null/[]",
  "status": "ok | partial | insufficient_evidence | input_error",
  "sources": ["来源元数据"],
  "uncertainty": ["不确定项与缺口"],
  "pending_human": ["需人工接管项"],
  "errors": [], "degradations": [],
  "change_log": [{"ts": "T+000s（预算偏移，确定性）", "step": "", "action": "", "note": ""}],
  "runtime": {"version": "", "started_at": "", "finished_at": ""}
}
```

- 契约缺失时回退标准结构：顶层 `assertions`、`evidence_map`、`answer_summary`（定义见 `references/field-dictionary.md`）。
- 每条断言必含：`assertion_id`、`text`、`subject`/`predicate`/`object`、`scope`、`relation_type`（受控词表）、`support_level`、`confidence`、`source_id`、`evidence`（`quote` 逐字 + `locator` + `evidence_type`）。
- 额外产出可编辑报告 `/app/output/report.md`（结论摘要、证据强度、缺口清单）。
- 主产物必须合法 JSON 且可被下游直接 `json.load`；写盘原子化，进程永不因写盘失败而裸崩。

## 4. 执行流程（总预算 900 秒、64 次模型请求、单响应 ≤16384 tokens）

分六步，每步明确输入输出。**前 3 分钟（T+180s 内）必须先落盘一版合法 result.json 骨架，之后只做增量改进**；`run` 子命令一键完成发现→骨架→索引→校验，秒级兜底。

| 步 | 时间 | 动作 | 输入 → 输出 |
|---|---|---|---|
| 0 启动 | T+0–60s | 读 `/input/case.json`、`/input/task.md`；跑 `discover`+`skeleton` | → `/app/output/result.json`（骨架，status=partial） |
| 1 索引 | T+60–150s | 跑 `index` 建证据语料 | → `/app/work/evidence_corpus.jsonl`（每条含 locator+全文+char 偏移） |
| 2 抽取 | T+150–600s | 按段落拆断言、绑证据、写来源；分块处理材料，≤40 次请求 | → 回填 result.json 的 assertions/sources |
| 3 质检 | T+600–840s | 去重、合并、补缺口、查冲突；跑 `validate` | → 修正 result.json，写 report.md |
| 4 封存 | T+840–900s | 终检、更新 change_log、定 status | → 最终 `/app/output/result.json` |

要点：每请求尽量成批产出多条断言（1 段→若干断言+证据，不逐条请求）；证据语料已切成稳定 locator，直接引用 `file#p页.par段`，不要重读整篇 PDF。

## 5. 自检清单（逐条勾选，对应评分维度）

- [ ] 断言是「单主体+单关系+单客体」原子句，条件/限定保留在 `scope`，复合句已拆分（拆得细）。
- [ ] 每条断言都有 `quote`（逐字）+ `locator`（可回到原文页/段），证据为最小充分片段（对得上）。
- [ ] 来源元数据真实：`source_id/title/authors/year/doi/version` 与材料一致，不虚构（追得回）。
- [ ] result.json 为合法 JSON，含 `case_id` + 契约全部字段 + `status/sources/uncertainty/change_log`（读得懂）。
- [ ] 冲突来源并存并标 `source_conflict`；未报告项标 `not_reported`，未写「可能/大概」编造。
- [ ] `python3 -B scripts/selftest.py` 全 PASS（含空输入/坏 JSON/缺契约/超大文件/PDF 无文本层）。
- [ ] 运行两次主产物字节一致（确定性；唯一预期差异为 `runtime` 墙钟字段）。

## 6. 降级策略（缺数据/缺软件时如实标注，禁止编造）

- case.json 缺失/坏 JSON → `status=input_error`，`errors` 记录原因，退出码 0。
- case.json 存在但材料为空 → Agent 在抽取步判 `status=insufficient_evidence`，`pending_human` 列缺口，退出码 0。
- 缺 `output_contract` 或缺 `case_id` → 软降级：回退标准结构 / `case_id=unknown`，`status=partial` + `degradations` 注明。
- PDF 无文本层/OCR 失败/`pdftotext` 缺失 → 写 `degradations`（reason=`pdf_no_text_layer`/`pdftotext_missing`），建议人工，不硬编数字。
- 契约字段未知 → 回退标准结构，并在 `change_log`/`degradations` 注明。
- 找不到支撑片段 → `support_level=unsupported` 或 `not_reported`，保留断言并说明，不删。
- 断言与证据冲突 → 两方都记录 + `source_conflict`，不静默择一。
- 写盘失败/结果坏 JSON → `validate` 自动写最小合法 JSON（case_id+status+errors），进程不崩溃。
- `status` 诚实：材料不足就 `insufficient_evidence`，拒答/输入异常就 `input_error`。

## 7. 脚本调用（从 Skill 根目录，相对路径）

```bash
python3 -B scripts/main.py --help
python3 -B scripts/main.py run --input /input --output /app/output --work /app/work
python3 -B scripts/main.py discover --input /input --work /app/work
python3 -B scripts/main.py skeleton --input /input --output /app/output --work /app/work
python3 -B scripts/main.py index --input /input --work /app/work
python3 -B scripts/main.py validate --input /input --output /app/output
python3 -B scripts/selftest.py
```

所有脚本仅依赖标准库，`--help` 可查参数；退出码 0=通过，非 0=硬错误需修复。字段字典与受控词表见 `references/field-dictionary.md`，评分映射自检见 `references/checklist.md`。
