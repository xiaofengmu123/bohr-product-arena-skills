# 中间产物字段规范（artifact schema）

本文件定义六类中间产物的字段与数据流，是“中间表示与可复核”设计的可执行规范。所有字段值均须能回到 `evidence_map.json` 中的逐字证据。

## 0. 数据流

```text
plan.json ──► parameter_table.json ─┐
             environment_snapshot.json ─┼─► comparison_table.json ─► attribution.json ─► 结论(grade+conclusion)
                                      │
evidence_map.json ◄──────────────────┘（贯穿全程，used_by 反指使用者）
```

- 先写 `plan.json`（计划、最小复现路径、材料清单、事前容差），再执行，最后组装 `result.json`。
- 每一步只往对应中间产物 append 内容，不重写已完成部分；每次改动写 `change_log`。
- `result.json.artifacts` 是这些中间产物的组装视图；`result.json.sources` 是 `evidence_map` 的扁平证据列表。

## 1. plan.json（复现计划）

```json
{
  "case_id": "…",
  "scope": "参数/代码/指标验算与差异归因",
  "research_question": "…",
  "declared_tolerance": {"abs": null, "rel": 0.01},
  "minimal_path": [
    {"step": 1, "action": "…", "depends_on": [], "status": "done|todo|blocked"}
  ],
  "materials": [
    {"item": "code_repo", "kind": "code", "source": "https://…", "version": "commit abc1234",
     "status": "located|missing|needs_application|unverified", "locator": "…", "quote": "…"}
  ],
  "missing": [],
  "change_log": []
}
```

- `declared_tolerance` 必须在执行前声明；比较阶段不得事后改口径。
- `materials[].kind` 建议取 `paper / code / data / dependency / license / eval_script / log`。
- 缺项显式写入 `missing`，不得默默跳过。

## 2. parameter_table.json（参数复原表，列表）

每项：

```json
{
  "name": "lr",
  "paper_value": "1e-3", "paper_locator": "materials/paper.pdf#p4", "paper_quote": "learning rate 1e-3",
  "code_default": "1e-4", "code_locator": "repo/config.py#L12", "code_quote": "lr=1e-4",
  "chosen_value": "1e-3",
  "basis": "paper_explicit",
  "conflict": {"kind": "paper_vs_code", "paper": "1e-3", "code": "1e-4"},
  "note": "…"
}
```

- `basis ∈ {paper_explicit, code_inferred, self_set, not_reported}`。
- `self_set` 必须在 `note` 写明设定理由；`not_reported` 不猜测补齐。
- 论文与代码默认值不一致时，`conflict.kind=paper_vs_code` 且两者原值都要保留。

## 3. environment_snapshot.json（环境快照，对象）

```json
{
  "os": "…", "python": "…", "hardware": "…",
  "dependencies": [{"name": "torch", "version": "2.1.0", "source": "requirements.txt", "required_by_paper": true}],
  "random_seed": 42,
  "system_settings": {},
  "inconsistencies": [{"item": "torch version", "paper": "1.13", "actual": "2.1.0", "note": "…"}],
  "reproducible_as": "…"
}
```

- `inconsistencies` 记录与论文声明不一致之处，不静默改写。
- 环境按论文复原，而非按仓库默认值或本机习惯随手设置。

## 4. comparison_table.json（结果对比表，列表）

每项：

```json
{
  "metric": "test_acc",
  "paper_value": 0.85, "paper_locator": "materials/paper.pdf#p6.tbl2", "paper_quote": "85.0%",
  "reproduced_value": 0.847,
  "abs_tol": null, "rel_tol": 0.01,
  "deviation_abs": -0.003, "deviation_rel": -0.003529,
  "within_tolerance": true,
  "comparison_basis": "same_data_same_eval",
  "difference_kind": "numeric_fluctuation",
  "evidence": [{"locator": "…", "quote": "…"}]
}
```

- `comparison_basis ∈ {same_data_same_eval, same_data_diff_eval, diff_data_same_eval, diff_data_diff_eval, unreported}`，明确口径与统计方式。
- `difference_kind ∈ {numeric_fluctuation, methodical, unreported}`，区分随机波动与方法性差异。
- 偏差可由 `python3 scripts/main.py util compare` 确定性计算，避免手算错误。

## 5. attribution.json（差异归因表，列表）

每项：

```json
{
  "metric": "test_acc",
  "deviation_abs": -0.003,
  "cause": "numeric_fluctuation",
  "reason": "随机种子不同导致 0.3pp 波动，在容差内",
  "confidence": "high|medium|low",
  "evidence": [{"locator": "…", "quote": "…"}]
}
```

- `cause ∈ {environment, data, implementation, paper_insufficient, eval_script, numeric_fluctuation, unknown}`。
- 无法归因就写 `unknown` 并降 `confidence`，不强行下结论。

## 6. evidence_map.json（证据仓库，对象含 records 列表）

每条：

```json
{"id": "ev-001", "locator": "materials/paper.pdf#p4.col1.b7", "quote": "learning rate 1e-3",
 "kind": "text|table|figure|formula|code|log", "used_by": ["param:lr", "metric:test_acc"]}
```

- `used_by` 反指该证据支撑了哪些参数/指标，使每个数值都能回到原文。
- 逐字 `quote` 必须与材料原文一致；无法逐字摘录时标 `low_confidence` 并在 `quote` 写近似原文。

## 7. 校验与确定性

- `python3 scripts/main.py verify --output /app/output` 校验 result.json 契约，退出码 0/1。
- 校验规则：`case_id/status/reproduction/artifacts/sources/uncertainty/change_log` 齐备；`status` 与 `grade` 在枚举内；`evidence_map` 每条含 `id/locator/quote` 且 id 唯一；`sources` 每条含 `locator/quote`。
- `content_hash()` 只对排除 `runtime/change_log` 后的确定性子集取哈希，用于验证同输入两次运行一致。
