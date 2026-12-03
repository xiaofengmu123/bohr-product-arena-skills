---
name: nanopub-ir-audit
description: 科研论文断言拆解、证据绑定与来源追溯 Skill。引入 plan.json / figure_model.json / evidence_corpus.jsonl / assertions 批次等结构化中间表示，把段落结论拆成原子断言、绑定最小逐字证据与原文位置，并确定性合并为可机器读取的 result.json、证据索引与可复核报告。当需要从科研材料抽取可核验断言/证据/来源并结构化导出时使用。
version: 2.0.0
---

# Nanopublication：中间表示驱动的断言拆解与证据追溯

## 1. 角色与何时使用

本 Skill 把科研材料加工成「原子断言 + 最小证据 + 可回溯来源」的可机器读取结构，聚焦四个目标：**拆得细、对得上、追得回、读得懂**。设计取舍：所有推理先写入 `work/` 下结构化中间产物，再经脚本确定性合并，任意最终字段可沿 `result.json → 中间产物 → locator → 原文` 反向复核。

- 使用：`task.md` / `case.json` 要求科研阅读、问答、翻译、提取、核验或知识结构化，且需回到原文证据。
- 不使用：一次性脚本、无材料空输入、纯闲聊。

铁律：**每条结论都指回原文；「未报告」≠「不存在」；缺材料如实标注，绝不编造数值、DOI、引用或软件状态。**

## 2. 输入契约（先发现，再假设）

运行时固定存在：

- `/input/case.json`：任务说明，可能含 `output_contract`（输出字段契约）、材料与评分范围。
- `/input/task.md`：题面与评分口径。
- `/input/` 下其余文件：论文 PDF、`materials/` 文本、表格、公式等，**文件名不固定，必须扫描发现**。

工作区 `/app/work/`；最终产物 `/app/output/`。脚本缺省参数即这三处，可用 `--input/--output/--work` 覆盖。脚本仅依赖 Python 标准库；PDF 文本经 `pdftotext`、页面渲染经 `pdftoppm`（若运行时提供，见 resources.yaml），不可用时降级并记录，不崩溃。

约束：UTF-8-sig 容错读取；单文件 >2MB 跳过并记录；坏 JSON/坏编码降级不崩溃；`output_contract` 字段**原样回填全部键**，不改名、不删未知键；冲突来源全部保留并标 `source_conflict`。

## 3. 输出契约

必须产出 `/app/output/result.json`，结构为：

```json
{
  "case_id": "string（必填）",
  "<output_contract 每个字段>": "按契约回填，缺值 null/[]/{}",
  "assertions": ["原子断言"],
  "evidence_map": ["断言到证据映射"],
  "answer_summary": "string",
  "status": "ok | partial | insufficient_evidence | input_error",
  "sources": ["来源元数据"],
  "uncertainty": ["不确定项与缺口"],
  "pending_human": ["需人工接管位置"],
  "change_log": [{"seq": 1, "ts": "...", "step": "...", "action": "...", "note": "..."}],
  "errors": [], "degradations": [], "runtime": {}
}
```

- 契约字段缺失时回退标准结构（`references/field-dictionary.md`）：`assertions` / `evidence_map` / `answer_summary`。
- 每条断言字段与受控词表见 `references/field-dictionary.md`；必含 `assertion_id`、`text`、主体/关系/对象、`scope`、`relation_type`（受控词）、`evidence`（`quote` 逐字 + `locator` + `evidence_type`）、`support_level`、`confidence`、`source`。
- 额外产出可编辑报告 `/app/output/report.md`（结论摘要、证据强度、缺口清单）。
- 主产物必须合法 JSON，可被下游直接解析。

## 4. 执行流程（总预算 900 秒、64 次模型请求，每响应 ≤16384 token）

分六步。**前 3 分钟（T+180s 内）必须先经 `skeleton` 落盘一版合法 result.json，之后只做增量改进**；推理结果写入中间产物，最后由 `assemble` 合并，不直接手改 result.json。

| 步 | 时间 | 动作（脚本相对路径） | 输入→输出 |
|---|---|---|---|
| 0 启动 | T+0–60s | `scripts/main.py discover` → `skeleton` | `/input` → `result.json`(partial) + `plan.json` |
| 1 索引 | T+60–150s | `scripts/main.py index` → `figure-model` | 材料 → `evidence_corpus.jsonl` + `figure_model.json` |
| 2 抽取 | T+150–600s | 按段落拆断言、绑证据、写来源；≤40 次请求，成批产出 | 写入 `work/assertions/*.jsonl`、`work/sources.json` |
| 3 合并 | T+600–760s | `scripts/main.py assemble` | 中间产物 → 回填 result.json |
| 4 质检 | T+760–840s | `scripts/main.py validate`；补缺口、查冲突、去重 | → 修正中间产物，再 assemble |
| 5 封存 | T+840–900s | `scripts/main.py report`；终检、改 status | → `/app/output/result.json` + `report.md` |

要点：每请求尽量成批产出多条断言（1 段→若干断言+证据，不逐条请求）；证据语料已由脚本切成稳定 locator（`文件#p页.par段`），直接引用，不要重读整篇 PDF；图/表/公式证据先查 `figure_model.json` 的 `figure_id` 与渲染图路径。

## 5. 自检清单（逐条勾选，对应评分维度）

- [ ] 断言是「单主体+单关系+单客体」原子句，条件/限定保留在 `scope`，复合句已拆分（拆得细）。
- [ ] 每条断言都有 `quote`（逐字）+ `locator`（回到原文页/段），证据为最小充分片段（对得上）。
- [ ] 来源元数据真实：`source_id/title/authors/year/doi/version` 与材料一致，不虚构（追得回）。
- [ ] result.json 为合法 JSON，含 `case_id` + 契约全部字段 + `status/sources/uncertainty/change_log`（读得懂）。
- [ ] 冲突来源并存并标 `source_conflict`；未报告项标 `not_reported`，不写「可能/大概」编造。
- [ ] 中间产物齐备且可回放：`plan.json`、`figure_model.json`、`assertions/*.jsonl` 均落盘（中间表示与可复核）。
- [ ] 同输入两次运行结果一致（脚本确定性：无随机、时间戳取输入 mtime）。

完整映射见 `references/checklist.md`。

## 6. 降级策略（缺数据/缺软件时如实标注，禁止编造）

- 材料为空 → `status=insufficient_evidence`，`pending_human` 列缺口，退出码 0。
- PDF 无文本层 / `pdftotext` 缺失 → 记入 `degradations`（`pdf_text_unavailable`），建议 OCR 工具，不硬编数字。
- 契约字段未知 → 回退标准结构，并在 `change_log`/`degradations` 注明。
- 找不到支撑片段 → `support_level=unsupported` 或 `not_reported`，保留断言并说明，不删。
- 断言与证据冲突 → 两方都记录 + `source_conflict`，不静默择一。
- 写盘失败 → 降级为最小合法 JSON（case_id+status+errors），进程不崩溃。

## 7. 脚本调用（从 Skill 根目录，相对路径）

```bash
python3 -B scripts/main.py --help
python3 -B scripts/main.py discover --input /input --work /app/work
python3 -B scripts/main.py skeleton --input /input --output /app/output --work /app/work
python3 -B scripts/main.py index --input /input --work /app/work
python3 -B scripts/main.py figure-model --input /input --work /app/work
python3 -B scripts/main.py assemble --input /input --output /app/output --work /app/work
python3 -B scripts/main.py validate --input /input --output /app/output --work /app/work
python3 -B scripts/main.py report --input /input --output /app/output --work /app/work
python3 -B scripts/selftest.py
```

退出码 0=通过，非 0=硬错误需修复。字段字典与规则见 `references/field-dictionary.md`，评分映射自检见 `references/checklist.md`。

## 8. 最小调用示例（示例，非正式案例结果）

假设 `/input/case.json` 含 `output_contract: {"findings": "array", "summary": "string"}`，`/input/paper.pdf` 为材料。先执行：

```bash
python3 -B scripts/main.py run          # 落盘 result.json 骨架 + plan.json + 证据语料 + figure_model.json
```

随后按第 4 节把断言分批写入 `work/assertions/b01.jsonl`（每行一个断言对象）、`work/sources.json`、`work/answer.json`，再：

```bash
python3 -B scripts/main.py assemble     # 确定性合并中间产物
python3 -B scripts/main.py validate     # 校验契约与证据 locator
python3 -B scripts/main.py report       # 生成 report.md
```

示意 `result.json` 片段（**示例，非正式案例结果**）：

```json
{
  "case_id": "demo-000",
  "findings": [],
  "summary": "示例：从材料抽取 N 条断言，见 assertions 字段。",
  "status": "partial",
  "sources": [],
  "uncertainty": ["示例缺口，非真实结果"],
  "change_log": [{"seq": 1, "ts": "1970-01-01T00:00:00Z", "step": "skeleton", "action": "partial_skeleton_written", "note": "示例"}]
}
```

示意输出必须标注为示例，不冒充正式案例结果；正式运行时 `findings`、`sources`、`uncertainty` 由真实材料回填。
