---
name: deep-research-robust-evidence
description: 深度研究 Agent 方法论与可复核运行骨架（鲁棒性强化版）。把科研问题拆成有依赖关系的可检索子问题，制定检索计划，多步调用检索/解析工具取证，形成每条结论都能用 locator+逐字 quote 回链到材料段落的综述/筛选/趋势/选题评估结论；并以原子化落盘、编码降级、超大文件截断、坏 JSON 自愈、幂等骨架等手段保证空输入/坏输入/写盘失败时也留下合法 partial 产物。当需要多源文献综合、证据回链、冲突证据处理与不确定性边界说明的深度研究任务时使用。
version: 3.0.0
---

# 深度研究 Agent Skill（鲁棒性强化版）

## 1. 角色与何时使用

把多步推进的科研问题做成"可复核的研究任务"：问题拆解 → 检索计划 → 多步取证 → 证据综合 → 有边界结论。**本版核心取舍是运行鲁棒性**：任何中断、坏输入、坏编码、超大文件、写盘失败都只降级不崩溃，且每一步都在磁盘上留有可恢复的合法 partial 产物。

**使用**：多源文献综述、系统筛选、趋势分析、选题评估等深度研究任务。
**不使用**：单篇逐句精读、文献元数据与事实的方法学审查、全文翻译/润色、一次性脚本问答。

## 2. 输入契约

- 运行时原始输入在 `/input/case.json` 与 `/input/task.md`；材料与工件由平台按题面提供，PDF 解析拿到的是真实 PDF（没有预抽取答案层）。
- **先发现再假设**：不假设固定文件名/键名。用 `discover` 扫描 `/input`（含子目录）识别 `case.json`、`task.md` 与材料（`.pdf/.md/.txt/.csv/.json/.jsonl/.xml/.html/.tex/.bib`、图片、Office 等）。
- 文本按 `utf-8-sig → utf-8 → gb18030 → latin-1` 顺序降级读取；单文件 >2MB 截断并记入 `degradations`（注明原始字节数与截断点）。
- 坏 JSON、坏编码、缺文件、超大文件、符号链接都不崩溃：记入 `errors`/`degradations`，继续处理其余材料，退出码仍为 0。
- 若 `case.json` 含 `output_contract`（或 `output_schema`/`result_schema`/`outputContract`），其全部字段必须**原样回填**到 `result.json`：缺值给 `null`/`[]`，不改名、不删未知键。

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
    "locator": {"unit_type": "page|section|table|para", "unit_id": "p3 §2.2"},
    "quote": "逐字引用", "claim": "支持的论断",
    "judgment": "supports|partial|unsupported|conflicts|extraction_failed",
    "reason": "理由", "conclusion_ids": ["C1"]}],
  "uncertainty": {"conflicts": [], "biases": [], "gaps": [], "undetermined": []},
  "sources": [], "pending_human": [], "change_log": [],
  "limitations": [], "errors": [], "degradations": [], "runtime_seconds": 0
}
```

- `case_id` 取 `case.json` 的 `case_id/caseId/id/armiId`（缺则空串）。
- 除题目 `output_contract` 全部字段外，**必须**再加 `status`、`sources`、`uncertainty`、`change_log`；同名冲突时核心字段优先。
- **证据溯源硬要求**：`evidence_matrix` 每行带 `locator`（含 `unit_type` 与 `unit_id`）与逐字 `quote`；每条结论的 `evidence_ids` 命中证据矩阵；`quote` 必须逐字取自材料。
- 配套可复核产物：`report.md`（人类可读摘要）、`evidence_map.json`（结论/子问题/来源索引 + quote 逐字回源校验）、`selfcheck.md`（自检报告）、`decomposition.md`、`search_plan.md`、`run_trace.jsonl`（工具调用记录）。
- `status` 要诚实：材料不足就 `insufficient_evidence`，部分完成就 `partial`，不编造结论冒充 `ok`。

## 4. 执行流程（总预算 900 秒 / 64 次模型请求，16384 tokens/响应）

**铁律：前 3 分钟必须先落盘一版合法结果骨架，之后只做增量改进，禁止清空重建。**

| 阶段 | 时间窗 | 请求预算 | 输入 → 输出 |
|---|---|---|---|
| P0 骨架 | 0–3 min | ~4 | 读 `case.json/task.md` + `discover` 扫描材料 → `skeleton` 落盘 result.json（status=partial）+ run_state.json |
| P1 拆解 | 3–12 min | ~8 | 读材料与题面 → 写 `/app/work/decomposition.md`（子问题 SQ1..SQn + 依赖边）与 `search_plan.md`（顺序/来源范围/停止条件） |
| P2 检索取证 | 12–35 min | ~32 | 执行 search/fetch/PDF 解析/表格抽取，每次调用用 `trace` 追加参数与返回 → 逐条追加 `/app/work/evidence_cards.jsonl`（含 locator+quote） |
| P3 综合 | 35–50 min | ~10 | 对齐字段、处理冲突、写结论与缺口 → `merge` 更新 result.json |
| P4 收尾 | 50–60 min | ~6 | `finalize` + `selfcheck` → 补缺口、修 validation 错误 |

预留 ~4 次请求作失败重试缓冲。中途任何异常都保留已落盘的 partial 结果；`skeleton` 遇到已存在的合法 result.json 时**拒绝覆盖**，只做修复式重建。

## 5. 脚本调用（相对路径，仅标准库）

```bash
python3 -B scripts/main.py discover                       # 输入清单
python3 -B scripts/main.py skeleton                       # 早期骨架 + run_state（幂等）
python3 -B scripts/main.py merge --payload /app/work/payload.json
python3 -B scripts/main.py finalize                       # 汇总 + report.md + evidence_map.json + 拷贝工作笔记
python3 -B scripts/main.py selfcheck                      # 校验 + 自检清单（结论: PASS/FAIL）
python3 -B scripts/main.py trace --kind search --step SQ1 --action search --trace-input "…" --trace-result "…" --status ok
python3 -B scripts/selftest.py                            # 空目录/坏JSON/坏编码/超大文件/正常路径烟雾测试
# 通用参数（缺省指向运行时路径）：--input /input --output /app/output --work /app/work
```

模型产出的实质内容写进 `/app/work/`（decomposition.md、search_plan.md、evidence_cards.jsonl、payload.json、run_trace.jsonl），由脚本确定性组装，避免手工改 JSON 出错。

命令在 Skill 根目录（SKILL.md 所在目录）执行；脚本内部用 `os.path.dirname(__file__)` 定位自身并导入 `core_impl`，不依赖当前工作目录。所有 JSON 写入均为**原子写**（临时文件 + `os.replace`），写盘失败降级到最小合法产物并记入 `errors`，不崩溃。

## 6. 自检清单（对应评分维度，逐条勾选）

- [ ] 问题拆解：`decomposition.md` 含 ≥2 个可独立检索子问题并标注依赖（实际效果：拆解/检索覆盖）。
- [ ] 检索计划：`search_plan.md` 写清顺序、来源范围、停止条件，无重复查同一批文献（使用增益：效率）。
- [ ] 工具调用记录：`run_trace.jsonl` 逐条含 kind/step/action/input/result/status（实际效果：可复跑）。
- [ ] 证据回链：每条结论 `evidence_ids` 命中 `evidence_matrix`，每行有 `locator + quote` 且逐字取自材料（实际效果：可核验）。
- [ ] 逐字回源：`selfcheck` 的 V14 对每条 quote 读真实源文件做逐字校验，`evidence_map.json` 的 `quote_integrity.failed` 为 0（证据溯源强化）。
- [ ] 冲突证据：`uncertainty.conflicts` 逐条并列 `source_a/source_b/issue/resolution`，未静默择一（实际效果：冲突证据）。
- [ ] 综合结论：`research_product.conclusions` 非空且与研究问题、证据范围一致（实际效果：综合结论）。
- [ ] 研究空白：`uncertainty.gaps`/`pending_human` 显式写出"缺什么"，不用套话（实际效果：研究空白）。
- [ ] 完整合法：`main.py selfcheck` 输出 `结论: PASS`；`result.json` 可被 `json.load` 解析（可靠体验：运行稳定）。
- [ ] 异常处理：空输入/坏 JSON/坏编码/超大文件/缺参数/写盘失败均记录且退出码 0，`selftest.py` 全 PASS（可靠体验：异常处理）。

## 7. 降级策略（鲁棒性强化）

- 空输入/缺材料 → `status=insufficient_evidence`，`pending_human` 列出缺口，不编造；退出码 0。
- 坏 JSON/坏编码 → 记入 `errors`/`degradations`，其余材料继续处理；case.json 不可解析时 `status=input_error`。
- 超大文件（>2MB）→ 按字节上限截断读取，`degradations` 注明原始大小；不整文件读入内存。
- PDF 无文本层/低质量图 → `judgment=extraction_failed`，`pending_human` 建议 OCR 或人工，不硬读像素值。
- 缺软件（如 `pdftotext` 不存在）→ `evidence_map` 该条 `quote_integrity=unverifiable` 并记入 `limitations`，不崩溃。
- 写盘失败 → 捕获并降级为最小合法产物，记入 `errors`；绝不覆盖已有的合法 result.json。
- 冲突无法裁定 → 并列记录 + 标 `undetermined`，不强行取一方。
- quote 无法回源 → `evidence_map.json` 该条 `verified=false`/`failed` 记入 `quote_integrity.failed`，结论强度降为 `inferred/conjectural`。
- 重复运行 → 固定证据 id、确定性布局、幂等 skeleton，同一输入两次运行结果一致。

## 8. 边界

- 一个 Skill 只解决"深度研究"这一件事；不代写不存在的实验/数据；不生成虚假参考文献。
- 不预置正式测试用例答案、不伪造 benchmark 分数；真实分数与运行痕迹由平台记录。
- 文献结论只做"材料内是否有支持"的判定，不越界判定其真伪。
