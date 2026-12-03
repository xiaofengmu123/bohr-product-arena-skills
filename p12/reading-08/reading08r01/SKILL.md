---
name: nanopublication-evidence-chain
description: 科研论文断言拆解、证据链绑定与逐字溯源 Skill。把段落结论拆成单主体-单关系-单客体的原子断言，为每条绑定最小充分证据（逐字 quote + locator + char_offsets + 内容哈希），输出可机器读取的 result.json、证据语料与可读报告；强调「每条结论都能逐字回到原文并可哈希复核」。当需要从科研材料抽取可核验断言/证据/来源并结构化导出时使用。
version: 1.0.0
---

# Nanopublication：断言拆解 + 证据链溯源

## 1. 角色与何时使用

本 Skill 把科研阅读结论加工成「原子断言 + 最小证据 + 可哈希溯源链」的可机器读取结构，四个目标：**拆得细、对得上、追得回、读得懂**。

- 使用：`task.md`/`case.json` 要求科研阅读、解析、问答、翻译、提取、核验或知识结构化，且结论需回到原文证据。
- 不使用：一次性脚本、无材料的空输入、纯闲聊问答。

铁律：每条结论都能指回原文的逐字片段；「未报告」≠「不存在」；缺材料如实标注，**绝不编造数值、DOI、引用或软件状态**。

## 2. 输入契约（先发现，再假设）

运行时固定存在，**文件名不固定，必须扫描发现**：

- `/input/case.json`：任务说明，可能含 `output_contract`（输出字段契约）。
- `/input/task.md`：题面与评分口径。
- `/input/` 下其余文件：论文 PDF、`materials/` 文本、表格、公式、图片等。

工作区 `/app/work/`；最终产物 `/app/output/`。脚本缺省参数即这三处（`--input /input --output /app/output --work /app/work`）。

约束：UTF-8-sig 容错读取；单文件 >2MB 跳过并记录；坏 JSON/坏编码降级不崩溃；`output_contract` 字段**原样回填全部键**，不改名、不删未知键；冲突来源全部保留并标 `source_conflict`。

## 3. 输出契约

必须产出 `/app/output/result.json`（合法 JSON，可被下游直接解析）：

```json
{
  "case_id": "必填",
  "<output_contract 每个字段>": "按契约回填，缺值 null/[]",
  "answer_summary": "人类可读摘要",
  "assertions": ["原子断言：text/subject/relation_type/object/scope + 内联 evidence[{quote,...}]；evidence_ids 由脚本回填"],
  "evidence_map": ["validate --fix 生成的去重证据注册表：quote/locator/char_offsets/quote_sha256/evidence_type/support_role/minimal_sufficient/assertion_ids/..."],
  "sources": ["来源元数据：source_id/file/file_sha256/title/authors/year/doi/version/..."],
  "uncertainty": ["不确定项与缺口"],
  "pending_human": ["需人工接管项"],
  "status": "ok | partial | insufficient_evidence | input_error",
  "change_log": [{"ts": "...", "step": "...", "action": "...", "note": "..."}],
  "errors": [], "degradations": [], "runtime": {"wall_seconds_budget": 900, "request_budget": 64}
}
```

- 契约字段缺失时回退标准结构（顶层 `assertions`/`evidence_map`/`answer_summary`），并记 `output_contract_missing`。
- 断言内联 `evidence`（quote 逐字）为模型侧输入；`evidence_map`/`evidence_ids`/哈希/偏移由 `validate --fix` 确定性生成并去重、建立反向引用。
- 字段定义、受控词表与自检清单见 `references/field-dictionary.md`；最小调用示例与 20 条断言样例见 `references/examples.md`。
- 额外产出可编辑报告 `/app/output/report.md`（结论摘要、证据强度、缺口清单）。

## 4. 执行流程（总预算 900 秒、64 次模型请求）

**前 3 分钟（T+180s 内）必须先落盘一版合法 result.json 骨架，之后只做增量改进**。每步先跑脚本，再让模型处理内容。

| 步 | 时间 | 动作 | 输入→输出 |
|---|---|---|---|
| 0 启动 | T+0–60s | `discover` + `skeleton` | → `/app/output/result.json`（status=partial，先保命） |
| 1 索引 | T+60–150s | `index` 建证据语料（locator+哈希+偏移）；`lookup` 反查引文 | → `/app/work/evidence_corpus.jsonl`、`sources.json` |
| 2 抽取 | T+150–600s | 分块读材料，拆断言、绑证据、写来源；≤40 次请求，每请求成批产出 | → 回填 assertions/evidence_map/sources |
| 3 质检 | T+600–840s | `validate` 核验；去重、合并、补缺口、查冲突；写 report.md | → 修正 result.json |
| 4 封存 | T+840–900s | `validate --fix` 终检、回填确定性 ID/哈希/偏移、定 status | → 最终 result.json |

要点：证据语料已由脚本切成稳定 locator，直接引用 `file#p页.par段` 或 `file#par段`，不要重读整篇 PDF；引文逐字取自语料，locator/偏移/哈希交给 `lookup` 与 `validate --fix` 回填，模型不手算偏移。

## 5. 自检清单（逐条勾选，对应评分维度）

- [ ] 断言是「单主体+单关系+单客体」原子句，复合句已拆分，条件/限定保留在 `scope`（拆得细）。
- [ ] 每条断言内联 `evidence` 含 `quote`（逐字），`validate --fix` 后回填 `evidence_ids`+`locator`+`char_offsets` 且无 `quote_not_found`（对得上）。
- [ ] 证据为最小充分片段（`minimal_sufficient` + `minimality_note`），区分 primary/corroborating（对得上）。
- [ ] `quote_sha256`/`file_sha256` 已回填，可哈希复核；来源元数据真实（title/authors/year/doi/version），不虚构（追得回）。
- [ ] result.json 合法 JSON，含 `case_id` + 契约全部字段 + `status/sources/uncertainty/change_log`（读得懂）。
- [ ] 冲突来源并存并标 `source_conflict`；未报告项标 `not_reported`，不写「可能/大概」编造。
- [ ] 运行两次断言/证据 ID 一致（确定性；无随机、报告可复现）。

## 6. 降级策略（缺数据/缺软件如实标注 limitations，禁止编造）

- 材料为空 → `status=insufficient_evidence`，`pending_human` 列缺口，退出码 0。
- PDF 无文本层/OCR 失败 → `extraction=failed:*`，写 `degradations`，建议人工或平台 OCR，不硬编数字。
- PDF 提取：`index` 依次尝试 work/ 下预提取文本层、`pdftotext`、同目录 `.txt` 兜底；当 `pdftotext` 不可用时，用平台 pdf-text-tool/ocr-tool 把文本写到 `/app/work/<pdf名>.txt` 后重跑 `index`（不要写进 `/input`，以免被重复索引）。
- 契约字段未知 → 回退标准结构，在 `change_log`/`degradations` 注明。
- 找不到支撑片段 → `support_level=unsupported` 或 `not_reported`，保留断言并说明，不删。
- 断言与证据冲突 → 双方都记录 + `source_conflict`，不静默择一。
- 坏 JSON/坏编码 → 记录到 `errors`/`degradations`，继续处理其余材料。
- 写盘失败 → 降级为最小合法 JSON（case_id+status+errors），进程不崩溃。

## 7. 脚本调用（从 Skill 根目录，相对路径）

```bash
python3 -B scripts/main.py --help
python3 -B scripts/main.py discover --input /input --work /app/work
python3 -B scripts/main.py skeleton --input /input --output /app/output --work /app/work
python3 -B scripts/main.py index --input /input --work /app/work
python3 -B scripts/main.py lookup --query "逐字引文" --input /input --work /app/work
python3 -B scripts/main.py validate --input /input --output /app/output --work /app/work --fix
python3 -B scripts/selftest.py
```

所有脚本仅依赖标准库；`--help` 可查参数；退出码 0=通过，非 0=硬错误需修复。字段字典与自检见 `references/field-dictionary.md`，最小调用示例见 `references/examples.md`。

## 8. 边界与示例标注

- 只解决「断言拆解 + 证据绑定 + 来源回溯 + 结构化导出」这一明确子场景，不做通用大而全系统。
- 任何示意输出必须标注「示例」，不冒充正式案例结果；不预写正式测试答案。
- 报告 `report.md` 为可编辑交付物，与 result.json 一致；result.json 为唯一机器可读主产物。
