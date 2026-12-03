---
name: sci-research-evidence-v2
description: 深度研究 Agent 方法论与可复核运行骨架（证据溯源强化·二级定位版）。把科研问题拆成带依赖与并行组的子问题，制定有停止条件与饱和判定的检索计划，多步调用检索/解析工具并记录调用痕迹，最终形成每条结论都回链到 locator（含字符区间）+ 逐字 quote 的综合结论，并做逐字回源校验、冲突证据并列与研究空白说明。适用于多源文献综述、系统筛选、趋势分析、选题评估等深度研究任务。
version: 2.1.0
---

# 深度研究 Agent Skill（证据溯源强化·二级定位版）

## 1. 角色与何时使用

把多步推进的科研问题做成"可复核的研究任务"：问题拆解 → 检索计划 → 工具调用 → 证据综合 → 有边界结论。**本版设计取舍是证据溯源强化 + 二级定位**：每条结论带 `locator + 逐字 quote`，locator 从"页/节"细化到"页/节 + 字符区间 + quote_hash"，`evidence_map.json` 对每条 quote 做逐字回源校验并记录匹配偏移。

**使用**：多源文献综述、系统筛选、趋势分析、选题评估等深度研究任务。
**不使用**：单篇逐句精读、文献元数据与事实的方法学审查、全文翻译/润色、一次性脚本问答。

## 2. 输入契约

- 运行时原始输入在 `/input/case.json` 与 `/input/task.md`；材料与工件由平台按题面提供，PDF 解析拿到的是真实 PDF（无预抽取答案层）。
- **先发现再假设**：不假设固定文件名/键名。先扫描 `/input`（含子目录）识别 `case.json`、`task.md` 与材料（`.pdf/.md/.txt/.csv/.json/.jsonl/.xml/.html/.tex/.bib`、图片、Office 等）。
- `python3 -B scripts/main.py discover` 列出输入清单。文本按 `utf-8-sig` 优先、`gb18030`/`latin-1` 降级读取；单文件 >2MB 截断并记入 `degradations`。
- 坏 JSON、坏编码、缺文件都不崩溃：记入 `errors`/`degradations`，继续处理其余材料。
- 若 `case.json` 含 `output_contract`（或 `output_schema`/`result_schema`/`outputContract` 等别名），其全部字段必须**原样回填**到 `result.json`，缺值按字段类型给 `null`/`[]`/`{}`，不改名、不删未知键。

## 3. 输出契约

主产物写到 `/app/output/`，核心是 `/app/output/result.json`：

```json
{
  "case_id": "…",
  "status": "ok | partial | insufficient_evidence | input_error",
  "research_product": {
    "type": "synthesis|screening|trend|proposal",
    "question": "研究问题", "summary": "综合结论",
    "conclusions": [{"id": "C1", "text": "结论句", "evidence_ids": ["E1"],
      "strength": "established|inferred|conjectural"}]
  },
  "subquestions": [{"id": "SQ1", "question": "子问题", "dependencies": [],
      "parallel_group": "g1"}],
  "evidence_matrix": [{
    "id": "E1", "subquestion": "SQ1", "source": "materials/a.pdf",
    "locator": {"unit_type": "page|section|table|para", "unit_id": "p3 §2.2",
      "char_start": 120, "char_end": 340, "quote_hash": "sha256:…"},
    "quote": "逐字引用", "claim": "支持的论断",
    "judgment": "supports|partial|unsupported|conflicts|extraction_failed",
    "reason": "理由", "conclusion_ids": ["C1"]
  }],
  "uncertainty": {"conflicts": [{"source_a": "…", "source_b": "…", "issue": "…",
      "resolution": "…", "status": "resolved|unresolved", "evidence_ids": ["E1","E2"]}],
    "biases": [], "gaps": [], "undetermined": []},
  "sources": [], "change_log": [], "limitations": [], "errors": [],
  "degradations": [], "pending_human": [], "runtime_seconds": 0
}
```

- `case_id` 取 `case.json` 的 `case_id/caseId/id/armiId/challenge_id`（缺则空串）。
- 除题目 `output_contract` 全部字段外，**必须**再加 `status`、`sources`、`uncertainty`、`change_log`（脚本自动补齐）。
- **证据溯源硬要求**：`evidence_matrix` 每行带 `locator`（含 `unit_type`/`unit_id`，鼓励补 `char_start`/`char_end`/`quote_hash`）与逐字 `quote`；每条结论 `evidence_ids` 命中证据矩阵。
- 配套可复核产物：`report.md`、`evidence_map.json`（逐条证据 + 结论索引 + 子问题索引 + 来源索引 + 逐字回源校验）、`selfcheck.md`、`decomposition.md`、`search_plan.md`、`tool_calls.jsonl`。
- `status` 要诚实：材料不足 `insufficient_evidence`、部分完成 `partial`，不编造结论冒充 `ok`。

## 4. 执行流程（总预算 900 秒 / 64 次模型请求，16384 tokens/响应）

**铁律：前 3 分钟必须先落盘一版合法结果骨架，之后只做增量改进，禁止清空重建。**

| 阶段 | 时间窗 | 请求预算 | 输入 → 输出 |
|---|---|---|---|
| P0 骨架 | 0–3 min | ~4 | 读 `case.json/task.md` + 扫描材料 → `main.py skeleton` 落盘 result.json(status=partial) + run_state.json |
| P1 拆解 | 3–12 min | ~8 | 读材料与题面 → 写 `/app/work/decomposition.md`（SQ1..SQn + 依赖边 + 并行组）与 `search_plan.md`（顺序/来源范围/停止条件/饱和判定） |
| P2 检索取证 | 12–35 min | ~32 | 调用 search/fetch/pdftotext/表格抽取 → 逐条追加 `/app/work/evidence_cards.jsonl`（locator+quote+字符区间+quote_hash）与 `/app/work/tool_calls.jsonl`；PDF 抽取文本落 `/app/work/extracted/` |
| P3 综合 | 35–50 min | ~10 | 对齐字段、处理冲突、写结论与缺口 → `main.py merge` 更新 result.json |
| P4 收尾 | 50–60 min | ~6 | `main.py finalize` + `main.py selfcheck` → 补缺口、修 validation 错误 |

预留 ~4 次请求作失败重试缓冲。中途任何异常都保留已落盘的 partial 结果。

## 5. 脚本调用（相对路径，仅标准库）

```bash
python3 -B scripts/main.py discover                       # 输入清单
python3 -B scripts/main.py skeleton                       # 早期骨架 + run_state
python3 -B scripts/main.py merge --payload /app/work/payload.json
python3 -B scripts/main.py finalize                       # 汇总 + report.md + evidence_map.json
python3 -B scripts/main.py selfcheck                      # 校验 + 自检清单
python3 -B scripts/selftest.py                            # 空目录/坏JSON/正常路径烟雾测试
# 通用参数（缺省指向运行时路径）：--input /input --output /app/output --work /app/work
```

模型产出的实质内容写进 `/app/work/`（decomposition.md、search_plan.md、evidence_cards.jsonl、tool_calls.jsonl、payload.json），由脚本确定性组装，避免手工改 JSON 出错。

命令在 Skill 根目录（SKILL.md 所在目录）执行；脚本用 `os.path.dirname(__file__)` 定位自身并导入 `core_impl`，不依赖当前工作目录。

## 6. 自检清单（对应评分维度，逐条勾选）

- [ ] 问题拆解：`decomposition.md` 含 ≥2 个可独立检索子问题、标注依赖边与并行组（实际效果：拆解/检索覆盖）。
- [ ] 检索计划：`search_plan.md` 写清顺序、来源范围、停止条件与饱和判定，无重复查同一批文献（使用增益：效率）。
- [ ] 证据回链：每条结论 `evidence_ids` 命中 `evidence_matrix`，每行有 `locator + quote` 且逐字取自材料（实际效果：可核验/证据回链）。
- [ ] 逐字回源：`selfcheck` 的 V9 对每条 quote 做逐字回源校验，`evidence_map.json` 的 `quote_integrity` 全部 verified；失败时结论强度自动降级（证据溯源强化）。
- [ ] 冲突证据：`uncertainty.conflicts` 逐条并列 `source_a/source_b/issue/resolution/status`，未静默择一（实际效果：冲突证据）。
- [ ] 综合结论：`research_product.conclusions` 非空且与研究问题、证据范围一致（实际效果：综合结论）。
- [ ] 研究空白：`uncertainty.gaps`/`pending_human` 显式写出"缺什么"，不用套话（实际效果：研究空白）。
- [ ] 完整合法：`main.py selfcheck` 输出 `结论: PASS`；`result.json` 可被 `json.load` 解析（可靠体验：运行稳定）。
- [ ] 异常处理：空输入/坏 JSON/坏编码/PDF 解析失败均记录到 `errors`/`degradations` 且退出码 0（可靠体验：异常处理）。

## 7. 降级策略

- 缺数据/材料不足 → `status=insufficient_evidence`，`pending_human` 列出缺口，不编造。
- PDF 无文本层/低质量图 → `judgment=extraction_failed`，建议 OCR 或人工，不硬读像素值。
- 缺软件/缺权限 → 记录到 `limitations`/`errors`，降级为最小合法产物，进程不崩溃。
- 冲突无法裁定 → 并列记录 + 标 `undetermined`，不强行取一方。
- quote 无法回源 → `evidence_map.json` 该条 `verified=false` 并记入 `quote_integrity.failed`，结论强度降为 `inferred/conjectural`。
- 重复运行 → 固定证据 id、确定性布局，同一输入两次运行内容一致（仅时间戳字段变化）。

## 8. 最小调用示例（示意输出，非正式案例）

```bash
python3 -B scripts/main.py skeleton
# 落盘 /app/output/result.json（status=partial）+ /app/work/run_state.json
python3 -B scripts/main.py merge --payload /app/work/payload.json
python3 -B scripts/main.py finalize
python3 -B scripts/main.py selfcheck
# 示意输出：
# [PASS] V1 result.json 可解析
# [PASS] V2 case_id 字段存在
# ...
# 结论: PASS
```

## 9. 边界

- 一个 Skill 只解决"深度研究"这一件事；不代写不存在的实验/数据；不生成虚假参考文献。
- 不预置正式测试用例答案、不伪造 benchmark 分数；真实分数与运行痕迹由平台记录。
- 文献结论只做"材料内是否有支持"的判定，不越界判定其真伪。
