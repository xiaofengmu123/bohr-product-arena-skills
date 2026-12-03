---
name: nanopub-budgeted-extractor
description: 科研论文断言拆解、证据绑定与来源追溯 Skill；采用阶段化时间预算与增量落盘，把段落结论拆成原子断言，逐条绑定最小证据片段与原文位置，输出可机器读取的 result.json、证据语料与可读报告。当需要从科研材料抽取可核验断言/证据/来源并结构化导出时使用。
version: 1.0.0
---

# Nanopub 断言抽取：预算驱动 + 增量落盘

## 1. 角色与何时使用

本 Skill 把科研结论加工成「原子断言 + 最小证据 + 可回溯来源」的可机器读取结构，聚焦四个目标：**拆得细、对得上、追得回、读得懂**。本版核心设计取舍是**阶段化时间预算与早落盘**：脚本在启动即写盘合法 partial 结果，此后只做增量改进，任何中断都保留可解析产物。

- 使用：`task.md` / `case.json` 要求科研阅读、解析、问答、翻译、提取、核验或知识结构化，且要回到原文证据。
- 不使用：一次性脚本、无材料的空输入、纯闲聊问答。

铁律：**每条结论都要能指回原文；「未报告」≠「不存在」；缺材料如实标注，绝不编造数值、DOI、引用或软件状态。**

## 2. 输入契约（先发现，再假设）

运行时固定存在：

- `/input/case.json`：任务说明，可能含 `output_contract`（输出字段契约）、材料与评分范围。
- `/input/task.md`：题面与评分口径。
- `/input/` 下其余文件：论文 PDF、`materials/` 文本、表格、公式等，**文件名不固定，必须扫描发现**。

工作区 `/app/work/`；最终产物 `/app/output/`。脚本缺省参数即这三处。

约束：UTF-8-sig 容错读取；单文件 >2MB 跳过并记录；坏 JSON/坏编码降级不崩溃；`output_contract` 字段**原样回填全部键**，不改名、不删未知键；冲突来源全部保留并标 `source_conflict`。

## 3. 输出契约

必须产出 `/app/output/result.json`，结构为：

```json
{
  "case_id": "string（必填）",
  "<output_contract 每个字段>": "按契约回填，缺值 null/[]",
  "status": "ok | partial | insufficient_evidence | input_error",
  "sources": ["来源元数据"],
  "uncertainty": ["不确定项与缺口"],
  "pending_human": ["需人工接管"],
  "errors": [], "degradations": [], "runtime": {},
  "change_log": [{"ts": "...", "step": "...", "action": "...", "note": "..."}]
}
```

- 契约字段缺失时，回退标准断言结构（见 `references/field-dictionary.md`）：顶层 `assertions`、`evidence_map`、`answer_summary`。
- 每条断言含 `assertion_id`、`text`、主体/关系/对象、`scope`、`relation_type`（受控词表）、`evidence`（`quote` 逐字 + `locator` + `evidence_type`）、`support_level`、`confidence`、`source`；字段定义与受控词表见 `references/field-dictionary.md`。
- 额外产出可编辑报告 `/app/output/report.md`（结论摘要、证据强度、缺口清单）。
- 主产物必须合法 JSON 且可被下游程序直接解析。

## 4. 执行流程（总预算 900 秒、64 次模型请求）

先跑 `discover` 与 `skeleton`：**T+0 即落盘 partial result.json 与阶段预算表**，这是硬闸门；此后只做增量 `merge`。预算表在 `/app/work/budget.json`，每进入一个阶段先登记 `phase` 留痕。

| 步 | 时间 | 动作 | 输入→输出 |
|---|---|---|---|
| 0 启动 | T+0–60s | 读 case.json、task.md；`discover`+`skeleton` | → `/app/output/result.json`（partial）+ `work/budget.json` |
| 1 索引 | T+60–150s | `index` 建证据语料 | → `work/evidence_corpus.jsonl`（每条含 locator+全文） |
| 2 抽取 | T+150–600s | 按段落拆断言、绑证据、写来源；分块产出，≤40 请求 | → 每批 `merge --batch` 回填 assertions/sources |
| 3 质检 | T+600–840s | 去重、补缺口、查冲突；`validate --strict` | → 修正 result.json，写 report.md |
| 4 封存 | T+840–900s | 终检、更新 change_log、`finalize` 定 status | → 最终 `/app/output/result.json` |

要点：

- 每请求成批产出多条断言（1 段→若干断言+证据，不逐条请求）；每批写成 `/app/work/batchN.json` 后立即 `merge`，不攒到最后一次性写。
- 证据语料已由脚本切成稳定 locator，直接引用 `file#p页.par段` 或 `file#par段`，不要重读整篇 PDF。
- `merge` 自动逐字核验 quote 是否命中 locator 所指片段，命中回填 `evidence.verified=true`+`span`；未命中标 `verified=false` 并进 `uncertainty`，不删断言。
- 两次运行结果一致：断言 ID 用内容哈希、语料排序固定、无随机。

## 5. 自检清单（逐条勾选，对应评分维度）

- [ ] 断言是「单主体+单关系+单对象」原子句，条件/限定保留在 `scope`，复合句已拆分（拆得细）。
- [ ] 每条断言都有 `quote`（逐字）+ `locator`（可回到原文页/段），证据为最小充分片段（对得上）。
- [ ] 来源元数据真实：`source_id/title/authors/year/doi/version` 与材料一致，不虚构（追得回）。
- [ ] result.json 为合法 JSON，含 `case_id` + 契约全部字段 + `status/sources/uncertainty/change_log`（读得懂）。
- [ ] 冲突来源并存并标 `source_conflict`；未报告项标 `not_reported`，未写「可能/大概」编造。
- [ ] `validate --strict` 通过，`scripts/selftest.py` 全绿（确定性、可复现）。

完整清单见 `references/checklist.md`。

## 6. 降级策略（缺数据/缺软件时如实标注，禁止编造）

- 材料为空 → `status=insufficient_evidence`，`pending_human` 列缺口，退出码 0。
- PDF 无文本层/`pdftotext` 失败 → 写 `degradations`，指示用平台 `pdf-text-tool` 提取到 `work/` 后重跑 `index`，不硬编数字。
- 契约字段未知 → 回退标准结构，并在 `change_log`/`degradations` 注明。
- 找不到支撑片段 → `support_level=unsupported` 或 `not_reported`，保留断言并说明，不删。
- 断言与证据冲突 → 两方都记录 + `source_conflict`，不静默择一。
- 写盘失败 → 降级为最小合法 JSON（case_id+status+errors），进程不崩溃。

## 7. 脚本调用（从 Skill 根目录，相对路径）

```bash
python3 -B scripts/main.py discover --input /input --work /app/work
python3 -B scripts/main.py skeleton --input /input --output /app/output --work /app/work
python3 -B scripts/main.py index --input /input --work /app/work
python3 -B scripts/main.py phase extract --note "开始分批抽取"
python3 -B scripts/main.py merge --batch /app/work/batch1.json --input /input --output /app/output --work /app/work
python3 -B scripts/main.py finalize --input /input --output /app/output --work /app/work
python3 -B scripts/main.py validate --strict --input /input --output /app/output --work /app/work
python3 -B scripts/selftest.py
```

所有脚本仅依赖标准库，`--help` 可查参数；退出码 0=通过，非 0=硬错误需修复。

## 8. 最小调用示例（示例，非正式案例结果）

输入 `case.json` 含 `output_contract: {"assertions":"array","answer_summary":"string"}`，材料为 `paper.txt`。依次执行第 7 节命令后，`result.json` 示意（节选，标注为示例）：

```json
{
  "case_id": "demo-1",
  "status": "ok",
  "assertions": [{
    "assertion_id": "A-1a2b3c4d",
    "text": "The proposed model reaches 0.91 F1 score.",
    "subject": "proposed model", "relation_type": "quantitative",
    "object": "0.91 F1", "scope": "held-out samples",
    "support_level": "fully_supported",
    "evidence": {"quote": "The proposed model reaches 0.91 F1 score.",
                 "locator": "paper.txt#par3", "evidence_type": "direct_quote",
                 "verified": true, "span": [10, 54], "match_mode": "verbatim"},
    "confidence": 0.95, "confidence_basis": "verbatim_quote", "source": "S1"
  }],
  "answer_summary": "（示例）模型达到 0.91 F1。",
  "sources": [{"source_id": "S1", "title": "示例论文", "authors": ["作者"], "year": 2026, "doi": null, "file": "paper.txt", "type": "paper"}],
  "uncertainty": [], "pending_human": [], "change_log": [], "errors": [], "degradations": []
}
```

字段字典与规则见 `references/field-dictionary.md`，评分映射自检见 `references/checklist.md`。
