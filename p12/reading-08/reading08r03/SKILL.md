---
name: nanopublication-reader
description: 科研论文原子断言拆解、证据绑定、来源追溯与确定性导出的阅读 Skill。把段落结论拆成单主体+单关系+单客体的可判断断言，为每条绑定最小逐字证据与原文 locator，核验 quote 是否真实存在于原文，并输出可机器读取、可复现的 result.json。当需要从科研材料抽取可核验断言/证据/来源并结构化导出时使用。
version: 1.0.0
---

# Nanopublication 阅读：拆得细、对得上、追得回、读得懂、可复现

## 1. 角色与何时使用

本 Skill 把科研材料加工成「原子断言 + 最小证据 + 可回溯来源 + 确定性导出」，聚焦四个目标：**拆得细、对得上、追得回、读得懂**，并额外保证**同一输入两次运行结果字节级一致（可复现）**。

- 使用：`task.md`/`case.json` 要求科研阅读、解析、问答、翻译、提取、核验或知识结构化，且结论必须回到原文证据。
- 不使用：一次性脚本、无材料的空输入、纯闲聊问答。

铁律：**每条结论都要能指回原文；「未报告」≠「不存在」；缺材料如实标注，绝不编造数值、DOI、引用、运行分数或软件状态。**

## 2. 输入契约（先发现，再假设）

运行时固定存在：

- `/input/case.json`：任务说明，可能含 `output_contract`（输出字段契约）与评分范围。
- `/input/task.md`：题面与评分口径。
- `/input/` 下其余文件：论文 PDF、`materials/` 文本、表格、公式等，**文件名不固定，必须扫描发现**。

工作区 `/app/work/`；最终产物 `/app/output/`。脚本缺省参数即这三处（`--input /input --output /app/output --work /app/work`）。

约束：UTF-8-sig 容错读取；单文件 >2MB 跳过并记录；坏 JSON/坏编码/坏 PDF 降级不崩溃；`output_contract` 字段**原样回填全部键**，不改名、不删未知键；冲突来源全部保留并标 `source_conflict`。

## 3. 输出契约

必须产出 `/app/output/result.json`，顶层结构：

```json
{
  "case_id": "string（必填）",
  "<output_contract 每个字段>": "按契约回填，缺值 null/[]",
  "assertions": ["原子断言"],
  "evidence_map": ["assertion_id → 证据"],
  "answer_summary": "人类可读摘要",
  "status": "ok | partial | insufficient_evidence | input_error",
  "sources": ["来源元数据"],
  "uncertainty": ["不确定项与缺口"],
  "errors": [], "degradations": [], "pending_human": [],
  "change_log": [{"seq": 0, "step": "...", "action": "...", "note": "..."}],
  "runtime": {"run_id": "...", "tool_version": "...", "input_file_count": 0}
}
```

- 契约字段缺失时回退标准结构：顶层 `assertions`、`evidence_map`、`answer_summary`（始终产出）。
- 每条断言必须含 `assertion_id`、`text`、`subject`/`relation`/`object`、`scope`、`source_id`、`evidence`（`quote` 逐字 + `locator` + `evidence_type` + `quote_verified`）、`support_level`、`confidence`。
- `relation`/`support_level`/`evidence_type` 使用受控词表，字段定义见 `references/field-dictionary.md`。
- `quote_verified` 由 `finalize` 自动核验 quote 是否为 locator 指向原文的子串；为 false 时保留断言并进入 `uncertainty`。
- 额外产出可编辑报告 `/app/output/report.md`（结论摘要、证据强度、缺口清单）。
- 主产物必须合法 JSON 且可被下游程序直接解析。

## 4. 执行流程（总预算 900 秒、64 次模型请求）

分六步。**前 3 分钟（T+180s 内）必须先落盘一版合法 result.json 骨架，之后只做增量改进。**

| 步 | 时间 | 动作 | 输入→输出 |
|---|---|---|---|
| 0 启动 | T+0–60s | 读 `/input/case.json`、`/input/task.md`；跑 `discover` + `skeleton` | → `/app/output/result.json`（骨架，status=partial） |
| 1 索引 | T+60–150s | 跑 `index` 建证据语料（pdftotext 优先，stdlib 回退） | → `/app/work/evidence_corpus.jsonl`（每条含 locator+全文） |
| 2 预抽取 | T+150–240s | 跑 `extract` 得逐句候选（缩写感知分句） | → `/app/work/candidates.jsonl`（candidate_id+locator+句子） |
| 3 抽取 | T+240–600s | 读语料与候选，按段落拆断言、绑证据、写来源；分块处理，≤40 次请求；断言逐条写入 `/app/work/assertions.jsonl`，契约字段写 `/app/work/answer.json` | → 待合并断言 |
| 4 合并 | T+600–720s | 跑 `finalize`：确定性哈希 id、quote 核验、去重合并、排序 | → 回填 result.json 的 assertions/sources/uncertainty |
| 5 质检 | T+720–840s | 跑 `validate` 查字段/受控词/locator 存在性/来源链接 | → 修正后再次 `finalize`，写 report.md |
| 6 封存 | T+840–900s | 跑 `validate` 终检、更新 change_log、定 status | → 最终 `/app/output/result.json` |

要点：每请求尽量成批产出多条断言（1 段→若干断言+证据，不逐条请求）；证据语料已由脚本切成稳定 locator，直接引用 `file#p页.par段` 或 `file#L行号`，不要重读整篇 PDF。可选跑 `selftest.py` 验证机械自检项（不消耗案例请求）。

## 5. 自检清单（逐条勾选，对应评分维度）

完整清单见 `references/checklist.md`，摘要如下：

- [ ] 断言是「单主体+单关系+单客体」原子句，条件/限定保留在 `scope`，复合句已拆分（拆得细）。
- [ ] 每条断言有 `quote`（逐字）+ `locator`（真实存在）+ `quote_verified=true`，证据为最小充分片段（对得上）。
- [ ] 来源元数据真实：`source_id/title/authors/year/doi/version` 与材料一致，不虚构（追得回）。
- [ ] result.json 合法 JSON，含 `case_id` + 契约全部字段 + `status/sources/uncertainty/change_log`（读得懂）。
- [ ] 冲突来源并存并标 `source_conflict`；未报告项标 `not_reported`，不写「可能/大概」编造。
- [ ] 同一输入运行两次结果字节级一致（确定性；`scripts/selftest.py` 自动核验）。

## 6. 降级策略（缺数据/缺软件时如实标注，禁止编造）

- 材料为空 → `status=insufficient_evidence`，`pending_human` 列缺口，退出码 0。
- PDF 无文本层/OCR 失败 → `extraction_failed`，写 `degradations`/`index_warnings.json`，建议人工，不硬编数字。
- 契约字段未知 → 回退标准结构，并在 `change_log`/`degradations` 注明。
- 找不到支撑片段 → `support_level=unsupported` 或 `not_reported`，保留断言并说明，不删。
- 断言与证据冲突 → 两方都记录 + `source_conflict`，不静默择一。
- 坏 JSON/坏编码/超限文件 → 记录到 `errors`/`degradations`，继续处理其余材料。
- 写盘失败 → 降级为最小合法 JSON（case_id+status+errors），进程不崩溃。

## 7. 脚本调用（从 Skill 根目录，相对路径）

```bash
python3 -B scripts/main.py discover --input /input --work /app/work
python3 -B scripts/main.py skeleton --input /input --output /app/output --work /app/work
python3 -B scripts/main.py index --input /input --work /app/work
python3 -B scripts/main.py extract --input /input --work /app/work
python3 -B scripts/main.py finalize --input /input --output /app/output --work /app/work
python3 -B scripts/main.py validate --input /input --output /app/output
python3 -B scripts/selftest.py
```

所有脚本仅依赖 Python 标准库；`--help` 可查参数。退出码 0=通过，非 0=硬错误需修复。字段字典与受控词表见 `references/field-dictionary.md`，评分映射自检见 `references/checklist.md`。
