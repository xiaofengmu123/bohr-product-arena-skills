---
name: nanopub-lite
description: 科研论文断言拆解、证据绑定与来源追溯的轻量 Skill。把段落结论拆成单主体—单关系—单对象的原子断言，每条绑定最小证据片段与原文定位，输出可机器读取的 result.json、证据索引与可读报告。当需要从科研材料抽取可核验断言、绑定证据与来源并结构化导出时使用。
version: 1.0.0
---

# Nanopub Lite：断言拆解 · 证据绑定 · 来源追溯

## 1. 角色与何时使用

把科研材料加工成「原子断言 + 最小证据 + 可回溯来源」的机器可读结构，追求**拆得细、对得上、追得回、读得懂**。聚焦断言拆解与证据绑定一个子问题，不实现完整 Nanopublication 系统。

- 使用：`/input/case.json` + `/input/task.md` 要求科研阅读、解析、问答、翻译、提取、核验或知识结构化，且结论需回到原文证据。
- 不使用：一次性脚本、无材料的空输入、与科研材料无关的闲聊。

铁律：**每条结论都要能指回原文**；「未报告」≠「不存在」；缺材料如实标注，绝不编造数值、DOI、引用或分数。

## 2. 输入契约（先发现，再假设）

运行时固定存在 `/input/case.json`（任务说明、可能含 `output_contract` 与评分范围）与 `/input/task.md`（题面与评分口径）；`/input/` 下其余文件为论文 PDF、`materials/` 文本、表格、公式等，**文件名不固定，必须扫描发现**。工作区 `/app/work/`，最终产物 `/app/output/`。

约束：UTF-8-sig 容错读取；单文件 >2MB 跳过并记录；坏 JSON/坏编码降级不崩溃；`output_contract` 字段**原样回填全部键**，不改名、不删未知键；冲突来源全部保留并标 `source_conflict`。

## 3. 输出契约

必须产出 `/app/output/result.json`：

```json
{
  "case_id": "必填",
  "<output_contract 每个字段>": "按契约回填，缺值 null/[]",
  "status": "ok | partial | insufficient_evidence | input_error",
  "sources": [],
  "uncertainty": [],
  "errors": [],
  "degradations": [],
  "pending_human": [],
  "change_log": [{"ts": "", "step": "", "action": "", "note": ""}]
}
```

- 契约字段缺失时回退标准结构（见 `references/field-dictionary.md`）：顶层 `assertions`、`evidence_map`、`answer_summary`。
- 每条断言含 `assertion_id/text/subject/relation/object/scope/relation_type/evidence/support_level/confidence/source`；`evidence` 含 `quote`（逐字）+`locator`+`evidence_type`。
- 额外产出可编辑报告 `/app/output/report.md`（结论摘要、证据强度、缺口清单）。
- 主产物必须合法 JSON，可被下游程序直接 `json.load`。

## 4. 执行流程（总预算 900 秒、64 次模型请求）

分五步，每步明确输入输出。**前 3 分钟（T+180s 内）必须先落盘一版合法 result.json 骨架（status=partial），之后只做增量改进**；任何中途异常都保留可解析产物。

| 步 | 时间 | 动作 | 输入→输出 |
|---|---|---|---|
| 0 启动 | T+0–60s | 读 case.json/task.md；跑 `discover`+`skeleton` | → result.json 骨架 |
| 1 索引 | T+60–150s | 跑 `index` 建证据语料 | → work/evidence_corpus.jsonl |
| 2 抽取 | T+150–600s | 按段落拆断言、绑证据、写来源，≤40 次请求，成批产出 | → 回填 assertions/sources |
| 3 质检 | T+600–840s | 去重、合并、补缺口、查冲突；跑 `validate` | → 修正并写 report.md |
| 4 封存 | T+840–900s | 终检、更新 change_log、定 status | → 最终 result.json |

要点：每请求成批产出多条断言（1 段→若干断言+证据，不逐条请求）；证据语料已由脚本切成稳定 locator，直接引用 `file#p页.par段`，不要重读整篇 PDF。

## 5. 抽取规则（原子断言 + 最小证据）

- 拆得细：单主体+单关系+单对象的原子句；复合句拆为并列子句；条件/限定/量词保留在 `scope`，不并入断言本身。
- 对得上：`evidence.quote` 必须逐字取自原文，`locator` 指向真实页/段/行/表/图；证据取最小充分片段（支持该断言的最短原文），多余上下文不放。
- 追得回：`source` 元数据（title/authors/year/doi/version）只写材料中出现的值；来源缺失写 `not_reported`。
- 关系与强度用受控词表（见 `references/field-dictionary.md`），不用自由文本堆砌。
- 冲突来源并存并标 `source_conflict`/`conflicted`；找不到支撑片段保留断言并标 `unsupported`/`not_reported`，不删除。

## 6. 自检清单（逐条勾选，对应评分维度）

- [ ] 断言为原子句，复合句已拆分，条件/限定在 `scope`（拆得细）。
- [ ] 每条断言有逐字 `quote` + 真实 `locator`，证据为最小充分片段（对得上）。
- [ ] 来源元数据与材料一致，不虚构 DOI/年份/版本（追得回）。
- [ ] result.json 合法，含 case_id+契约全部字段+status/sources/uncertainty/change_log（读得懂）。
- [ ] 冲突并存标 `source_conflict`；未报告标 `not_reported`，不写「可能/大概」编造。
- [ ] 运行两次结果一致（除 change_log 时间戳外；无随机、可复现）。

## 7. 降级策略（缺数据/缺软件如实标注 limitations）

- 材料为空 → `status=insufficient_evidence`，`pending_human` 列缺口，退出码 0。
- PDF 无文本层/OCR 失败 → 写 `degradations`，建议人工，不硬编数字。
- 契约字段未知 → 回退标准结构，并在 `change_log`/`degradations` 注明。
- 找不到支撑片段 → `support_level=unsupported`/`not_reported`，保留断言并说明，不删除。
- 断言与证据冲突 → 双方都记录 + `source_conflict`。
- 写盘失败 → 降级为最小合法 JSON（case_id+status+errors），进程不崩溃。

## 8. 脚本调用（从 Skill 根目录，相对路径）

```bash
python3 -B scripts/main.py discover  --input /input --work /app/work
python3 -B scripts/main.py skeleton  --input /input --output /app/output --work /app/work
python3 -B scripts/main.py index     --input /input --work /app/work
python3 -B scripts/main.py validate  --input /input --output /app/output --work /app/work
python3 -B scripts/selftest.py
```

全部脚本仅依赖标准库，`--help` 查参数；退出码 0=通过，非 0=需修复的硬错误。字段字典与受控词表见 `references/field-dictionary.md`，评分映射与降级矩阵见 `references/checklist.md`。
