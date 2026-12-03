---
name: sci-deep-research-ir
description: 深度研究 Agent 方法论与可复核运行骨架（中间表示强化版）：把科研问题拆解为带依赖与检索动作的子问题，多步调用检索/解析工具收集证据，产出 plan.json / figure_model.json / evidence_cards.jsonl / trace.jsonl 等结构化中间表示，由确定性脚本组装出每条结论都能逐字回源（locator + quote）的综述/筛选/趋势/选题评估结论。当需要多源文献综合、证据回链、冲突处理与不确定性说明的深度研究任务时使用。
version: 3.0.0
---

# 深度研究 Agent Skill（中间表示与可复核版）

## 1. 角色与何时使用

把多步推进的科研问题做成“可复核、可复跑”的研究任务：问题拆解 → 检索计划 → 工具调用 → 证据综合 → 有边界结论。本版核心取舍是**结构化中间表示**：每步产出机器可读、可被下一步直接消费、可被脚本确定性校验的 `plan.json` / `figure_model.json` / `evidence_cards.jsonl` / `trace.jsonl`，而不是只写散文笔记。

**使用**：多源文献综述、系统筛选、趋势分析、选题评估等深度研究任务。
**不使用**：单篇逐句精读、文献元数据与事实的方法学审查、全文翻译/润色、一次性脚本问答。

## 2. 输入契约

- 运行时原始输入在 `/input/case.json` 与 `/input/task.md`；材料与工件由平台按题面提供，PDF 解析拿到的是真实 PDF（无预抽取答案层）。
- **先发现再假设**：扫描 `/input`（含子目录）识别 `case.json`、`task.md` 与材料（`.pdf/.md/.txt/.csv/.json/.jsonl/.xml/.html/.tex/.bib`、图片、Office 等），不假设固定文件名/键名。
- 文本按 `utf-8-sig` → `utf-8` → `gb18030` 顺序读取，最后以 `utf-8` + `replace` 兜底；单文件 >2MB 截断并记入 `degradations`。
- 坏 JSON、坏编码、缺文件均不崩溃：记入 `errors`/`degradations`，继续处理其余材料。
- 若 `case.json` 含 `output_contract`（或 `output_schema`/`result_schema`/`outputContract`），其全部字段必须**原样回填**到 `result.json`，缺值给 `null`/`[]`/`""`/`0`，不改名、不删未知键。

## 3. 输出契约

主产物写到 `/app/output/`，核心是 `/app/output/result.json`：

```json
{
  "case_id": "…",
  "status": "ok | partial | insufficient_evidence | input_error",
  "research_product": {"type": "synthesis|screening|trend|proposal",
    "question": "研究问题", "summary": "综合结论",
    "conclusions": [{"id": "C1", "text": "结论句", "evidence_ids": ["E1"],
      "strength": "established|inferred|conjectural"}]},
  "evidence_matrix": [{"id": "E1", "subquestion": "SQ1", "source": "materials/a.pdf",
    "locator": {"unit_type": "page|section|table|para|figure", "unit_id": "p3 §2.2"},
    "quote": "逐字引用", "claim": "支持的论断",
    "judgment": "supports|partial|unsupported|conflicts|extraction_failed",
    "reason": "理由", "conclusion_ids": ["C1"]}],
  "uncertainty": {"conflicts": [], "biases": [], "gaps": [], "undetermined": []},
  "sources": [], "change_log": [], "limitations": [], "errors": [],
  "degradations": [], "pending_human": [], "runtime_seconds": 0
}
```

- `case_id` 取 `case.json` 的 `case_id/caseId/id/armiId`（缺则空串）。
- 除题目 `output_contract` 全部字段外，**必须**再加 `status`、`sources`、`uncertainty`、`change_log`。
- **证据溯源硬要求**：`evidence_matrix` 每行必须带 `locator`（含 `unit_type` 与 `unit_id`）与逐字 `quote`；每条结论的 `evidence_ids` 必须命中证据矩阵。
- 配套产物：`report.md`（人类可读）、`evidence_map.json`（结论/子问题/来源索引 + 逐字回源校验）、以及从 work 复制的中间表示（见 §4）。
- `status` 要诚实：材料不足就 `insufficient_evidence`，部分完成就 `partial`，不编造结论冒充 `ok`。

## 4. 中间表示（本版核心，详见 references/intermediate-representations.md）

模型把实质内容写进 `/app/work/` 的四个结构，由脚本确定性组装，避免手改 JSON 出错：

| 文件 | 内容 | 作用 |
|---|---|---|
| `plan.json` | 拆解（facets + 子问题 + 依赖）与检索计划（顺序/来源范围/停止条件） | 取代散文 decomposition/search_plan，可机器校验 |
| `figure_model.json` | 图/表/数值的结构化抽取，均带 `source + locator` | 图元与数值逐字回源 |
| `evidence_cards.jsonl` | 追加式证据卡（`locator + quote + claim + judgment`） | 证据的唯一事实源，逐条累积 |
| `trace.jsonl` | 每步工具调用的参数、结果摘要、失败重试 | 结论“来自哪一步”可复跑 |

`finalize` 读这些 IR：`evidence_matrix` 为空时从证据卡重建，`sources` 由证据卡去重生成，`evidence_map.json` 由脚本生成并做逐字回源校验。

## 5. 执行流程（总预算 900 秒 / 64 次模型请求，16384 tokens/响应）

**铁律：前 3 分钟必须先落盘一版合法结果骨架，之后只做增量改进，禁止清空重建。**

| 阶段 | 时间窗 | 请求预算 | 输入 → 输出 |
|---|---|---|---|
| P0 骨架 | 0–3 min | ~4 | 读 `case.json/task.md` + 扫描材料 → `main.py skeleton` 落盘 result.json（status=partial）+ `run_state.json`，再 `main.py plan` 落盘四个中间表示空骨架 |
| P1 拆解 | 3–12 min | ~8 | 读材料与题面 → 填 `plan.json`（SQ1..SQn、依赖边、检索动作与停止条件） |
| P2 检索取证 | 12–35 min | ~32 | 执行 search/fetch/PDF 解析/表格抽取 → 逐条追加 `evidence_cards.jsonl` 与 `trace.jsonl`，图/表填 `figure_model.json` |
| P3 综合 | 35–50 min | ~10 | 对齐字段、处理冲突、写结论与缺口 → `main.py merge --payload /app/work/payload.json` |
| P4 收尾 | 50–60 min | ~6 | `main.py finalize` + `main.py selfcheck` → 补缺口、修 validation 错误 |

预留 ~4 次请求作失败重试缓冲。中途任何异常都保留已落盘的 partial 结果。

## 6. 脚本调用（相对路径，仅标准库）

```bash
python3 -B scripts/main.py discover                       # 输入清单
python3 -B scripts/main.py skeleton                       # 早期骨架 + run_state
python3 -B scripts/main.py plan                           # 中间表示空骨架
python3 -B scripts/main.py merge --payload /app/work/payload.json
python3 -B scripts/main.py finalize                       # 组装 + report + evidence_map + 复制 IR
python3 -B scripts/main.py selfcheck                      # 校验 + 自检清单
python3 -B scripts/selftest.py                            # 空目录/坏JSON/正常路径烟雾测试
# 通用参数（缺省指向运行时路径）：--input /input --output /app/output --work /app/work
```

命令在 Skill 根目录（SKILL.md 所在目录）执行；脚本用 `os.path.dirname(__file__)` 定位并导入 `core_impl`，不依赖当前工作目录。

## 7. 自检清单（对应评分维度，逐条勾选；完整版见 references/checklist.md）

- [ ] 问题拆解：`plan.json` 含 ≥2 个可独立检索子问题并标注依赖与 `facet`（实际效果：拆解/检索覆盖）。
- [ ] 检索计划：`plan.json` 写清顺序、来源范围、停止条件，无重复查同一批文献（使用增益：效率）。
- [ ] 证据回链：每条结论 `evidence_ids` 命中 `evidence_matrix`，每行有 `locator + quote`（实际效果：可核验）。
- [ ] 逐字回源：`selfcheck` 的 `quote_integrity_verified` 为 PASS，`evidence_map.json` 的 `quote_integrity` 全部 verified（证据溯源）。
- [ ] 冲突证据：`uncertainty.conflicts` 逐条并列 `source_a/source_b/issue/resolution`，未静默择一（实际效果：冲突证据）。
- [ ] 综合结论：`research_product.conclusions` 非空且与研究问题、证据范围一致（实际效果：综合结论）。
- [ ] 研究空白：`uncertainty.gaps`/`pending_human` 显式写出“缺什么”，不用套话（实际效果：研究空白）。
- [ ] 中间表示：四个 IR 由 `finalize` 复制到 `/app/output/`，可独立复核（创新增益）。
- [ ] 完整合法：`main.py selfcheck` 输出 `结论: PASS`；`result.json` 可被 `json.load` 解析（可靠体验）。
- [ ] 异常处理：空输入/坏 JSON/坏编码/PDF 解析失败均记录到 `errors`/`degradations` 且退出码 0（可靠体验）。

## 8. 降级策略

- 缺数据/材料不足 → `status=insufficient_evidence`，`pending_human` 列出缺口，不编造。
- PDF 无文本层/低质量图 → `judgment=extraction_failed` 或 `figure_model.extractions[].note="extraction_failed"`，建议 OCR 或人工，不硬读像素值。
- 缺软件/缺权限 → 记录到 `limitations`/`errors`，降级为最小合法产物，进程不崩溃。
- 冲突无法裁定 → 并列记录 + 标 `undetermined`，不强行取一方。
- quote 无法回源 → `evidence_map.json` 该条 `verified=false` 并记入 `quote_integrity.failed`，结论强度降为 `inferred/conjectural`。
- 重复运行 → 固定证据 id、确定性布局，同一输入两次运行结果一致。

## 9. 边界

- 一个 Skill 只解决“深度研究”这一件事；不代写不存在的实验/数据；不生成虚假参考文献。
- 不预置正式测试用例答案、不伪造 benchmark 分数；真实分数与运行痕迹由平台记录。
- 文献结论只做“材料内是否有支持”的判定，不越界判定其真伪。
